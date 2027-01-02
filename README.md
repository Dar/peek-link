# PeekLink
### Video Demo:  <https://www.youtube.com/watch?v=FAKE_VIDEO_ID>
### Description:
I've built PeekLink, a Chrome extension that saves reading time when researching long articles.
The idea is that when there's an embedded link in an article pointing to another external or internal url - that PeekLink would get that url and parse the article contents and provide a summarized version so a reader has context of what that link's article contains without a reader having to go back & forth, having to read another long article.

I've been working with JavaScript and CSS for many years, and I used that knowledge to create the front end, writing the extension's JavaScript and CSS myself. I used Claude Code to design and build the Python and Flask server, giving it specific instructions on URL and text parsing, excerpt length, permissions and allowed sites. The server blocks pages that are paywalled, disallowed by robots.txt or rate limited.

## How it works

1. Hovering over a link inside a paragraph shows a small PeekLink button.
2. Clicking the button sends the link address and its surrounding paragraph to a local Flask server.
3. The server checks that it is allowed to retrieve the page, extracts the article text and asks Claude to summarize it and explain how it relates to the paragraph.
4. The popup shows the title, the AI summary, why it is linked, the license, the source and a link to the full article.

The summary is AI-generated and can contain mistakes. The article text and the paragraph around the link are sent to the Anthropic API.

## Files

### Extension

- **`manifest.json`**: Configures the extension (Manifest V3). It registers the service worker, injects the content script and stylesheet into web pages, and requests access to `localhost:5000` only.
- **`content.js`**: Runs inside the web page. It decides which links qualify (web links inside a paragraph, not same-page anchors or downloads), shows and positions the button and card, collects up to 1,000 characters of the surrounding paragraph, and renders the loading, result and error states.
- **`content.css`**: Styles the button and card. Selectors begin with `#pl-popup` and inherited styles are reset, so the host page's CSS is less likely to distort the popup.
- **`background.js`**: The service worker. It receives the request from `content.js`, sends it to the Flask server and returns the result or error.


### Server (`server/`)

- **`app.py`**: The Flask application. It validates the request, calls the scraper and summarizer and returns either the result or an error code with a readable message.
- **`permissions.py`**: Decides whether a URL may be retrieved. It checks the approved site list and `robots.txt`, and limits how often each site is requested.
- **`site_policies.json`**: The reviewed sites. Our World in Data, Wikipedia articles and arXiv abstracts are approved for testing; Pew Research and SAGE are denied, with the reason recorded.
- **`scraper.py`**: Downloads the page with time, size and redirect limits, blocks private network addresses, detects common paywalls and bot checks, and extracts the title and text with BeautifulSoup.
- **`summarizer.py`**: Sends the article and surrounding paragraph to Claude and returns a summary and its relevance.
- **`test_permissions.py`**: Unit tests for the permission checks, network safety, content limits and error codes. Network access is simulated.
- **`requirements.txt`**: The Python packages the server needs.



## Design choices

**A button on hover, not an automatic preview.** Fetching on hover would send requests for links the reader only passed over. Nothing leaves the browser until the button is clicked.

**A service worker between the page and the server.** A content script's requests are subject to the rules of the page it runs on. The service worker uses the extension's own permission, so the request works from any site.

**A Python server, not scraping in the browser.** The permission checks, rate limits and extraction stay in one place, where they can be tested.

**Default deny.** Only reviewed sites are retrieved. A permissive `robots.txt` is not enough: Pew Research allows its fact sheet pages there, but its terms prohibit scraping, so it is denied. If `robots.txt` cannot be read, the page is not fetched. The cost is that PeekLink works on very few sites.

**Refusing instead of waiting.** When a site was requested too recently, the reader gets a "please wait" message rather than a popup that appears to hang.

**AI summaries instead of extracted sentences.** Picking sentences by word frequency produced fragments that did not describe the article. Claude gives a readable summary and can explain why a link matters, but it needs an API key, costs money per click and can be wrong, so the popup says it is AI-generated.

**Checking for private addresses twice.** The server checks the address before connecting and again once connected, because a domain name can resolve differently between the two.

## Running it

*Refer to the [video URL](https://www.youtube.com/watch?v=FAKE_VIDEO_ID) for a live demo.*

1. In `server/`, create a virtual environment and install the packages:

   ```
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. Add `ANTHROPIC_API_KEY=<your key>` to `server/.env`. Keys are created at <https://platform.claude.com>.
3. To preview Wikipedia links, add `PEEKLINK_CONTACT=<your contact - email will work>` to `server/.env`.
4. Start the server: `.venv\Scripts\python.exe app.py`
5. Open `chrome://extensions`, turn on Developer mode, choose **Load unpacked** and select the project folder.
