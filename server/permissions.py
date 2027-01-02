"""Decides whether PeekLink may retrieve a URL. Everything is denied by default."""

import json
import os
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.robotparser import RobotFileParser


POLICY_FILE = Path(__file__).with_name("site_policies.json")
ROBOTS_AGENT = "PeekLinkBot"
ROBOTS_CACHE_SECONDS = 3600

_robots_cache = {}  # origin -> (time fetched, parser)
_next_allowed = {}  # host -> earliest time of the next request


class PreviewError(Exception):
    """A refusal with a stable code and a message that is safe to show."""

    def __init__(self, code, message, http_status=403):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


def reset_state():
    _robots_cache.clear()
    _next_allowed.clear()


def load_policies():
    return json.loads(POLICY_FILE.read_text(encoding="utf-8"))


def check_allowlist(url):
    """Return the policy for this URL. Makes no network requests."""
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        raise PreviewError("INVALID_URL", "That link is not a valid URL", 400)

    if parsed.scheme not in ("http", "https") or not host:
        raise PreviewError("INVALID_URL", "Only web links can be previewed", 400)

    if parsed.username or parsed.password or port not in (None, 80, 443):
        raise PreviewError("INVALID_URL", "That link is not supported", 400)

    policy = load_policies().get(host)

    if not policy or policy.get("status") != "approved_for_testing":
        raise PreviewError(
            "DOMAIN_NOT_APPROVED", f"{host} is not on PeekLink's approved list"
        )

    path = unquote(parsed.path or "/")
    encoded = parsed.path.lower()

    # Refuse anything that could mean a different path to the server than to us
    unsafe = (
        ".." in path.split("/")
        or "\\" in path
        or any(code in encoded for code in ("%2e", "%2f", "%5c", "%25"))
    )
    approved = any(path.startswith(p) for p in policy["path_prefixes"])
    excluded = any(
        path.lower().startswith(p.lower()) for p in policy["excluded_prefixes"]
    )

    if unsafe or parsed.query or not approved or excluded:
        raise PreviewError(
            "DOMAIN_NOT_APPROVED", f"This part of {host} is not approved"
        )

    if policy.get("requires_contact") and not contact():
        raise PreviewError(
            "ACCESS_RESTRICTED",
            f"{host} needs PEEKLINK_CONTACT set in server/.env",
        )

    return policy


def contact():
    return os.environ.get("PEEKLINK_CONTACT", "").strip()


def user_agent():
    suffix = f" (+{contact()})" if contact() else ""
    return f"PeekLinkBot/0.1{suffix}"


def check_robots(url, fetch_robots):
    """
    fetch_robots(robots_url) returns the file's text, or raises if it did not
    get a 200 response. A missing or unreadable file means we do not proceed.
    """
    parsed = urlsplit(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    cached = _robots_cache.get(origin)

    if cached and time.monotonic() - cached[0] < ROBOTS_CACHE_SECONDS:
        robots = cached[1]
    else:
        try:
            text = fetch_robots(f"{origin}/robots.txt")
        except Exception:
            raise PreviewError(
                "ROBOTS_UNAVAILABLE",
                "The site's crawling rules could not be read",
            )

        robots = RobotFileParser()
        robots.parse(text.splitlines())
        _robots_cache[origin] = (time.monotonic(), robots)

    if not robots.can_fetch(ROBOTS_AGENT, url):
        raise PreviewError(
            "ROBOTS_DENIED", "The site's robots.txt does not allow this page"
        )

    return robots


def reserve_request(host, policy, robots):
    """Refuse, rather than wait, if this host was requested too recently."""
    now = time.monotonic()
    wait = _next_allowed.get(host, 0) - now

    if wait > 0:
        raise PreviewError(
            "RATE_LIMITED",
            f"Please wait {int(wait) + 1} seconds before another preview "
            f"from {host}",
            429,
        )

    delay = max(
        policy.get("min_delay_seconds", 0),
        robots.crawl_delay(ROBOTS_AGENT) or 0,
    )
    _next_allowed[host] = now + delay


def defer_host(host, retry_after):
    """Honour a 429 response. Retry-After may be missing or a date."""
    try:
        seconds = max(int(retry_after), 1)
    except (TypeError, ValueError):
        seconds = 300

    _next_allowed[host] = time.monotonic() + seconds
