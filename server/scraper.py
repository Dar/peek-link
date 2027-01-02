"""Controlled retrieval and text extraction."""

import ipaddress
import json
import socket
import time
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

import permissions
from permissions import PreviewError


TIMEOUT_SECONDS = 10
TOTAL_SECONDS = 20
MAX_PAGE_BYTES = 5_000_000
MAX_ROBOTS_BYTES = 500_000
MAX_REDIRECTS = 3

CHALLENGE_TITLES = ("just a moment", "attention required", "are you a robot")


def is_public(address):
    return ipaddress.ip_address(address.split("%")[0]).is_global


def private_address_error():
    return PreviewError("INVALID_URL", "Private addresses are not allowed", 400)


def validate_url(url):
    parsed = urlsplit(url)

    try:
        addresses = socket.getaddrinfo(parsed.hostname, None)
    except (OSError, UnicodeError):
        raise PreviewError("FETCH_FAILED", "The site could not be found", 502)

    for address in addresses:
        if not is_public(address[4][0]):
            raise private_address_error()


# validate_url looks the name up before connecting, and the answer can change
# in between (DNS rebinding). These check the address actually connected to,
# before any request is sent.
class PublicOnly:
    def _new_conn(self):
        sock = super()._new_conn()

        if not is_public(sock.getpeername()[0]):
            sock.close()
            raise private_address_error()

        return sock


class PublicHTTPConnection(PublicOnly, HTTPConnection):
    pass


class PublicHTTPSConnection(PublicOnly, HTTPSConnection):
    pass


class PublicHTTPPool(HTTPConnectionPool):
    ConnectionCls = PublicHTTPConnection


class PublicHTTPSPool(HTTPSConnectionPool):
    ConnectionCls = PublicHTTPSConnection


class PublicAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {
            "http": PublicHTTPPool,
            "https": PublicHTTPSPool,
        }


def open_url(url):
    """One GET request, without following redirects."""
    session = requests.Session()
    session.trust_env = False
    session.mount("http://", PublicAdapter())
    session.mount("https://", PublicAdapter())

    return session.get(
        url,
        headers={"User-Agent": permissions.user_agent()},
        timeout=TIMEOUT_SECONDS,
        allow_redirects=False,
        stream=True,
    )


def read_body(response, limit, deadline):
    content = bytearray()

    for chunk in response.iter_content(8192):
        content.extend(chunk)

        if len(content) > limit:
            raise PreviewError("UNSUPPORTED_CONTENT", "The page is too large", 415)

        if time.monotonic() > deadline:
            raise PreviewError("FETCH_FAILED", "The site took too long", 504)

    return bytes(content)


def fetch_robots(robots_url):
    validate_url(robots_url)

    with open_url(robots_url) as response:
        if response.status_code != 200:
            raise PreviewError("ROBOTS_UNAVAILABLE", "No robots.txt")

        deadline = time.monotonic() + TOTAL_SECONDS
        body = read_body(response, MAX_ROBOTS_BYTES, deadline)

    return body.decode("utf-8", errors="replace")


def check_status(response, host):
    status = response.status_code

    if status == 429:
        permissions.defer_host(host, response.headers.get("Retry-After"))
        raise PreviewError(
            "RATE_LIMITED", "The site asked PeekLink to slow down", 429
        )

    challenged = "cf-mitigated" in response.headers

    if status in (401, 402, 403) or challenged:
        raise PreviewError(
            "ACCESS_RESTRICTED", f"The site restricts access (HTTP {status})"
        )

    if status != 200:
        raise PreviewError(
            "FETCH_FAILED", f"The page could not be loaded (HTTP {status})", 502
        )


def fetch_html(url):
    """Return (html, final_url, policy). Every redirect is checked again."""
    deadline = time.monotonic() + TOTAL_SECONDS
    reserved = set()

    for _ in range(MAX_REDIRECTS + 1):
        # Order matters: the allowlist is checked before anything goes out
        policy = permissions.check_allowlist(url)
        validate_url(url)
        robots = permissions.check_robots(url, fetch_robots)
        host = urlsplit(url).hostname

        if host not in reserved:
            permissions.reserve_request(host, policy, robots)
            reserved.add(host)

        with open_url(url) as response:
            location = response.headers.get("Location")

            if 300 <= response.status_code < 400 and location:
                url = urljoin(url, location)
                continue

            check_status(response, host)
            content_type = response.headers.get("Content-Type", "")

            if "text/html" not in content_type.lower():
                raise PreviewError(
                    "UNSUPPORTED_CONTENT",
                    "Only web pages can be previewed, not PDFs or other files",
                    415,
                )

            return read_body(response, MAX_PAGE_BYTES, deadline), url, policy

    raise PreviewError("FETCH_FAILED", "Too many redirects", 502)


def json_ld_says_paid(data):
    if isinstance(data, list):
        return any(json_ld_says_paid(item) for item in data)

    if not isinstance(data, dict):
        return False

    if str(data.get("isAccessibleForFree", "")).lower() == "false":
        return True

    return any(json_ld_says_paid(value) for value in data.values())


def check_restrictions(soup):
    """Catches common paywall and bot-check markers. It cannot catch them all."""
    restricted = False

    for script in soup.find_all("script", type="application/ld+json"):
        try:
            restricted = restricted or json_ld_says_paid(json.loads(script.string))
        except (TypeError, ValueError):
            continue

    tier = soup.find("meta", attrs={"property": "article:content_tier"})

    if tier and tier.get("content", "").lower() in ("locked", "metered"):
        restricted = True

    title = soup.title.get_text().lower() if soup.title else ""

    if title.startswith(CHALLENGE_TITLES):
        restricted = True

    if soup.select_one(".g-recaptcha, .h-captcha, .cf-turnstile, #challenge-form"):
        restricted = True

    if restricted:
        raise PreviewError(
            "ACCESS_RESTRICTED",
            "This page appears to be behind a paywall or bot check",
        )


def paragraph_length(element):
    return sum(
        len(paragraph.get_text(" ", strip=True))
        for paragraph in element.find_all("p")
    )


def extract_article(html):
    soup = BeautifulSoup(html, "html.parser")

    # Must run before scripts are removed
    check_restrictions(soup)

    # Read the heading first: some sites put <h1> inside <header>
    heading = soup.find("h1") or soup.find("title")
    title = (
        heading.get_text(" ", strip=True) if heading else "Untitled Article"
    )

    # arXiv keeps the abstract in a blockquote, not in paragraphs
    abstract = soup.select_one("blockquote.abstract")

    if abstract:
        label = abstract.select_one(".descriptor")

        if label:
            label.decompose()

        # The page's first <h1> is the subject area, not the paper's title
        paper_title = soup.select_one("h1.title")

        if paper_title:
            heading_label = paper_title.select_one(".descriptor")

            if heading_label:
                heading_label.decompose()

            title = paper_title.get_text(" ", strip=True)

        return {"title": title, "text": abstract.get_text(" ", strip=True)}

    for element in soup.select(
        "script, style, nav, footer, aside, header, sup.reference"
    ):
        element.decompose()

    # Ad slots and teaser cards can also be <article> tags,
    # so take the one with the most paragraph text
    article = max(
        soup.find_all("article"),
        key=paragraph_length,
        default=None,
    )

    if article is None or paragraph_length(article) < 100:
        article = soup.find("main") or soup.body or soup

    clean_paragraphs = []

    for paragraph in article.find_all("p"):
        text = paragraph.get_text(" ", strip=True)

        if len(text) >= 50:
            clean_paragraphs.append(text)

    article_text = " ".join(clean_paragraphs)

    if len(article_text) < 100:
        raise PreviewError(
            "UNSUPPORTED_CONTENT", "Not enough article text was found", 415
        )

    return {"title": title, "text": article_text[:40000]}


def scrape_article(url):
    html, final_url, policy = fetch_html(url)
    article = extract_article(html)
    article["source_url"] = final_url
    article["license"] = policy["license"]

    return article
