"""Browser capture for ``har-analyzer media``: fresh media URLs from the logged-in Firefox.

Used when the post page cannot be read directly (Instagram serves logged-out requests a page
without the media). Selenium attaches to the Firefox started with ``-marionette`` (as for
``browse``), opens ``https://www.instagram.com/<owner>/<p|reel>/<code>/`` in its own tab and asks
the page for ``/api/v1/media/<media_pk>/info/`` – the request Instagram's web app makes itself,
with the browser's session. If that fails, the media JSON server-rendered into the page is used.
The CDN files are then downloaded outside the browser (they need no login).

Network Logger records these calls like any other browsing, so the HAR can be ingested afterwards.
"""

import json
import logging

from ..browse import driver as drv
from ..browse import state as st
from ..browse import texts
from ..restructure.shapes import is_media, walk
from ..ingest.html_preload import extract_payloads

log = logging.getLogger(__name__)

APP_ID = "936619743392459"           # Instagram web app id, also read from the page

# Same-origin request with the session cookies; returns status and body text to Python.
MEDIA_INFO_JS = r"""
const [pk, fallbackAppId, done] = [arguments[0], arguments[1], arguments[arguments.length - 1]];
const csrf = (document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/) || [])[1] || "";
const appId = (document.documentElement.innerHTML.match(/"X-IG-App-ID":"(\d+)"/) || [])[1] || fallbackAppId;
fetch(`/api/v1/media/${pk}/info/`, {
  credentials: "include",
  headers: {"X-IG-App-ID": appId, "X-CSRFToken": csrf, "X-Requested-With": "XMLHttpRequest",
            "X-ASBD-ID": "359341"},
}).then((r) => r.text().then((t) => done({status: r.status, body: t, url: location.href})))
  .catch((e) => done({status: 0, body: String(e), url: location.href}));
"""

PAGE_STATE_JS = r"""
return {url: location.href, ready: document.readyState,
        text: (document.body ? document.body.innerText : "").slice(0, 3000),
        dialogs: [...document.querySelectorAll('[role="dialog"]')].map((d) => d.innerText).join(" | ").slice(0, 2000)};
"""


def media_from_html(html: str, code: str | None) -> dict | None:
    """The media object of ``code`` from the JSON server-rendered into a post page."""
    for _, payload in extract_payloads(html or ""):
        for obj in walk(payload, is_media, frozenset({"carousel_media"})):
            if not code or obj.get("code") == code:
                return obj
    return None


def media_from_info(body: str) -> dict | None:
    try:
        doc = json.loads(body)
    except (TypeError, json.JSONDecodeError):
        return None
    items = doc.get("items") if isinstance(doc, dict) else None
    return items[0] if items and isinstance(items[0], dict) else None


def stop_reason(status: int, body: str) -> str | None:
    """A FATAL browse state when the API answer means the session must not go on."""
    text = (body or "").lower()
    if "checkpoint_required" in text or "challenge_required" in text:
        return st.CHECKPOINT
    if "login_required" in text or status == 401:
        return st.LOGGED_OUT
    if status == 429 or "feedback_required" in text or texts.contains_any(text, texts.BLOCKED):
        return st.BLOCKED
    return None


class BrowserCapture:
    """One tab of the user's Firefox, opened for the media capture."""

    def __init__(self, port: int = 2828, geckodriver: str | None = None, load_timeout: float = 20,
                 sleep=None):
        import time

        self.port = port
        self.geckodriver = geckodriver
        self.load_timeout = load_timeout
        self.sleep = sleep or time.sleep
        self.driver = None
        self.handle = None

    def start(self) -> None:
        self.driver = drv.connect(self.port, self.geckodriver)
        self.driver.switch_to.new_window("tab")
        self.handle = self.driver.current_window_handle
        self.driver.set_script_timeout(40)

    def close(self) -> None:
        if self.driver is not None:
            drv.disconnect(self.driver)
            self.driver = None

    def _page(self) -> dict:
        if self.driver.current_window_handle != self.handle:
            self.driver.switch_to.window(self.handle)
        return self.driver.execute_script(PAGE_STATE_JS)

    def _open(self, url: str) -> dict:
        self.driver.get(url)
        waited = 0.0
        while True:
            page = self._page()
            fatal = st.url_state(page["url"])
            if fatal:
                raise st.BrowseStop(fatal)
            if texts.contains_any(page["dialogs"], texts.BLOCKED):
                raise st.BrowseStop(st.BLOCKED)
            if page["ready"] == "complete" or waited >= self.load_timeout:
                return page
            self.sleep(0.5)
            waited += 0.5

    def media(self, url: str, media_pk: str, code: str | None) -> tuple[dict | None, str]:
        """Open the post page and return its media object with current URLs, or (None, why not).

        Raises ``BrowseStop`` on a logout, checkpoint or block.
        """
        page = self._open(url)
        if texts.contains_any(page["text"], texts.NOT_FOUND):
            return None, "post not available (deleted or hidden)"
        result = self.driver.execute_async_script(MEDIA_INFO_JS, media_pk, APP_ID)
        status, body = result.get("status", 0), result.get("body") or ""
        reason = stop_reason(status, body)
        if reason:
            raise st.BrowseStop(reason)
        obj = media_from_info(body) if status == 200 else None
        if obj:
            return obj, ""
        obj = media_from_html(self.driver.page_source, code)
        if obj:
            return obj, ""
        return None, f"no media in the page (media info: HTTP {status} {body[:80].strip()})"
