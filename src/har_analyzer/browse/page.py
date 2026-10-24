"""Selenium page object for instagram.com (plan sections 3 and 4).

Elements are found by their text, ``href`` and ARIA roles, never by generated class names; the
few UI texts come from ``texts``. All DOM reading happens in small JS snippets that return plain
data.
"""

import json
import logging
import time

from . import texts
from .lists import ListSnapshot
from .state import ProfileInfo

log = logging.getLogger(__name__)

BASE_URL = "https://www.instagram.com"

# Shared helpers. ``owner`` is the lower-case username whose list is open.
_PRELUDE = r"""
const RESERVED = new Set(["explore", "reels", "direct", "accounts", "stories", "p", "reel", "tv"]);
const lc = (s) => (s || "").replace(/’/g, "'").toLowerCase();
const pathOf = (a) => { try { return decodeURIComponent(new URL(a.href).pathname).toLowerCase(); }
                        catch (e) { return null; } };
const isRow = (path, owner) => {
  const m = path && path.match(/^\/([^\/]+)\/$/);
  return !!m && m[1] !== owner && !RESERVED.has(m[1]);
};
const LIST_TITLES = __LIST_TITLES__;
const scrollsY = (el) => {
  const oy = getComputedStyle(el).overflowY;
  return oy === "auto" || oy === "scroll";
};
// The follow list dialog: role="dialog" with profile rows or a "Follower" / "Gefolgt" heading
// (another dialog, e.g. a block message, has neither). ``scroller`` is the element that really
// scrolls: the nearest overflowing ancestor of the rows. On the 2026-10-02 layout the element
// styled "overflow: hidden auto" has height:auto and does not overflow itself.
function findList(owner) {
  const listUrl = /^\/[^\/]+\/(followers|following)\/?$/.test(location.pathname);
  for (const dialog of document.querySelectorAll('[role="dialog"]')) {
    const rows = [...dialog.querySelectorAll("a[href]")].filter((a) => isRow(pathOf(a), owner));
    const heading = dialog.querySelector('[role="heading"], h1, h2');
    const titled = !!heading && LIST_TITLES.includes(clean(heading.innerText));
    if (!rows.length && !titled && !listUrl) continue;
    const last = rows.length ? rows[rows.length - 1] : null;
    let scroller = null;
    for (let n = last ? last.parentElement : null; n && n !== document.body; n = n.parentElement) {
      if (scrollsY(n) && n.scrollHeight > n.clientHeight + 2) { scroller = n; break; }
      if (n === dialog) break;
    }
    if (!scroller) {   // nothing overflows yet: the innermost scroll box around the rows
      for (const el of dialog.querySelectorAll("div")) {
        if (scrollsY(el) && (!last || el.contains(last))) scroller = el;
      }
    }
    return { dialog, scroller: scroller || dialog, rows: rows.length, last };
  }
  return null;
}
const STAT_WORDS = __STAT_WORDS__;
const NUM = /\d[\d.,\s]*(?:(?:tsd|mio|mrd|k|m|b)\.?)?\s*/.source;
const STAT_RE = Object.fromEntries(Object.entries(STAT_WORDS).map(
  ([kind, words]) => [kind, new RegExp(`^${NUM}(?:${words.join("|")})$`)]));
const clean = (s) => lc(s).replace(/\s+/g, " ").trim();   // JS \s includes NBSP / NNBSP
// Profile stats row: "1.698 Beiträge" (span), "2,9 Mio. Follower" and "1.220 Gefolgt" (links with
// href="#"; plain spans on private profiles). The mutual-followers link ("a, b + 17 weitere
// Personen sind Follower", href /<owner>/followers/mutualOnly) does not match and is never used.
function findStats(owner) {
  const root = document.body;
  const stat = (el, link) => ({ el, link, text: el.innerText,
                                title: (el.querySelector("[title]") || el).getAttribute("title") });
  const found = {};
  for (const el of root.querySelectorAll("a, span")) {
    if (el.closest('[role="dialog"]')) continue;
    const text = clean(el.innerText);
    if (!text || text.length > 40) continue;
    for (const [kind, re] of Object.entries(STAT_RE)) {
      if (found[kind] || !re.test(text)) continue;
      const a = el.closest("a");
      const link = !!a && !/mutual/i.test(a.getAttribute("href") || "");
      found[kind] = stat(link ? a : el, link);
    }
  }
  // Older layout: real links to /<owner>/followers/ and /<owner>/following/.
  for (const kind of ["followers", "following"]) {
    if (found[kind] && found[kind].link) continue;
    const a = [...root.querySelectorAll("a[href]")].find((x) => pathOf(x) === `/${owner}/${kind}/`);
    if (a) found[kind] = stat(a, true);
  }
  return found;
}
""".replace("__STAT_WORDS__", json.dumps(texts.STAT_WORDS, ensure_ascii=False)) \
   .replace("__LIST_TITLES__", json.dumps(texts.LIST_TITLES, ensure_ascii=False))

PROFILE_JS = r"""
const owner = arguments[0].toLowerCase();
const stats = findStats(owner);
const main = document.querySelector("main") || document.body;
const dialogs = [...document.querySelectorAll('[role="dialog"]')];
const { followers, following } = stats;
// Private notice: a span whose whole text is "Dieses Profil ist privat" (next to a lock icon).
const privateNotice = [...main.querySelectorAll("span, h2")].some(
  (el) => !el.closest('[role="dialog"]') && arguments[1].includes(clean(el.innerText)));
return {
  url: location.href,
  has_header: !!(stats.posts || followers || following),
  followers_link: !!(followers && followers.link),
  following_link: !!(following && following.link),
  followers_text: followers ? followers.text : null,
  followers_title: followers ? followers.title : null,
  following_text: following ? following.text : null,
  private_notice: privateNotice,
  main_text: (main.innerText || "").slice(0, 5000),
  dialog_text: dialogs.map((d) => d.innerText || "").join(" | ").slice(0, 3000),
};
"""

LINK_JS = r"""
const stat = findStats(arguments[0].toLowerCase())[arguments[1]];
return stat && stat.link ? stat.el : null;
"""

LIST_JS = r"""
const [owner, endTexts, seeMoreTexts, loadingLabels, blockedTexts] = arguments;
const dialogs = [...document.querySelectorAll('[role="dialog"]')];
const blocked = dialogs.some((d) => blockedTexts.some((t) => lc(d.innerText).includes(t)));
const list = findList(owner.toLowerCase());
if (!list) {
  return { open: false, rows: [], spinner: false, end_marker: false, at_bottom: false,
           see_more: false, blocked, url: location.href };
}
const { dialog, scroller } = list;
let marker = null;
for (const el of dialog.querySelectorAll("span, div, h1, h2, h3, h4")) {
  const t = lc(el.innerText).trim();
  if (t.length < 60 && endTexts.some((e) => t === e || t.startsWith(e))) { marker = el; break; }
}
const rows = new Set();
for (const a of dialog.querySelectorAll("a[href]")) {
  const p = pathOf(a);
  if (!isRow(p, owner.toLowerCase())) continue;
  if (marker && (marker.compareDocumentPosition(a) & Node.DOCUMENT_POSITION_FOLLOWING)) continue;
  rows.add(p);
}
const spinner = !!dialog.querySelector('[role="progressbar"], [data-visualcompletion="loading-state"]')
  || [...dialog.querySelectorAll("svg[aria-label]")].some(
       (s) => loadingLabels.some((l) => lc(s.getAttribute("aria-label")).includes(l)));
const seeMore = [...dialog.querySelectorAll('button, [role="button"]')].some(
  (b) => seeMoreTexts.includes(lc(b.innerText).trim()));
return {
  open: true, rows: [...rows], spinner, end_marker: !!marker,
  at_bottom: scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 8,
  see_more: seeMore, blocked, url: location.href,
};
"""

SCROLLER_JS = r"""
const list = findList(arguments[0].toLowerCase());
return list ? list.scroller : null;
"""

# [scroller, scrollTop] of the open list, or null.
SCROLL_STATE_JS = r"""
const list = findList(arguments[0].toLowerCase());
return list ? [list.scroller, list.scroller.scrollTop] : null;
"""

# Fallback scrolling done entirely in the page, so no element reference can go stale while
# Instagram re-renders the list: scroll the list box by dy; if it did not move, bring the last
# row into view (makes the "Wird geladen" spinner visible). Returns the method used or null.
SCROLL_FALLBACK_JS = r"""
const list = findList(arguments[0].toLowerCase());
if (!list) return null;
const s = list.scroller, before = s.scrollTop;
s.scrollBy(0, arguments[1]);
if (s.scrollTop !== before) return "scrollTop";
if (list.last) { list.last.scrollIntoView({block: "end"}); return "last row"; }
return null;
"""

SEE_MORE_JS = r"""
const texts = arguments[1];
const list = findList(arguments[0].toLowerCase());
if (!list) return null;
return [...list.dialog.querySelectorAll('button, [role="button"]')].find(
  (b) => texts.includes(lc(b.innerText).trim())) || null;
"""

CLOSE_JS = r"""
const labels = arguments[0];
for (const d of document.querySelectorAll('[role="dialog"]')) {
  for (const s of d.querySelectorAll("svg[aria-label]")) {
    if (labels.includes(lc(s.getAttribute("aria-label")))) {
      return s.closest('button, [role="button"]') || s;
    }
  }
}
return null;
"""


def _first_line(error: Exception) -> str:
    text = getattr(error, "msg", None) or str(error)
    return text.strip().splitlines()[0] if text.strip() else type(error).__name__


class InstagramPage:
    """One browser tab of the user's Firefox, opened for the automation."""

    def __init__(self, driver, base_url: str = BASE_URL):
        self.driver = driver
        self.base_url = base_url.rstrip("/")
        self.handle = None
        self.username = None

    # ------------------------------------------------------------------ basics

    def open_own_tab(self) -> None:
        self.driver.switch_to.new_window("tab")
        self.handle = self.driver.current_window_handle

    def _js(self, script: str, *args):
        if self.handle and self.driver.current_window_handle != self.handle:
            self.driver.switch_to.window(self.handle)
        return self.driver.execute_script(_PRELUDE + script, *args)

    def _wait(self, predicate, timeout: float, interval: float = 0.5):
        end = time.monotonic() + timeout
        while True:
            value = predicate()
            if value or time.monotonic() >= end:
                return value
            time.sleep(interval)

    # ------------------------------------------------------------------ profile

    def open_profile(self, username: str) -> None:
        self.username = username
        self._js("return 1")                 # make sure our tab is active
        self.driver.get(f"{self.base_url}/{username}/")

    def reload(self) -> None:
        self.driver.refresh()

    def profile_info(self) -> ProfileInfo:
        return ProfileInfo(**self._js(PROFILE_JS, self.username, list(texts.PRIVATE_NOTICE)))

    # ------------------------------------------------------------------ lists

    def open_list(self, kind: str) -> bool:
        """Click the "Follower" / "Gefolgt" entry of the stats row and wait for the list dialog.

        Tries a native WebDriver click, then a pointer click, then a JS click; each failure (e.g.
        "element click intercepted") is logged and the next method is tried.
        """
        from selenium.webdriver.common.action_chains import ActionChains

        clicks = (
            ("click", lambda el: el.click()),
            ("pointer click", lambda el: ActionChains(self.driver).move_to_element(el).pause(0.3).click().perform()),
            ("JS click", lambda el: self.driver.execute_script("arguments[0].click()", el)),
        )
        for method, click in clicks:
            link = self._js(LINK_JS, self.username, kind)
            if link is None:
                log.info("@%s: no clickable %s entry found in the profile header", self.username, kind)
                return False
            try:
                self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'})", link)
                time.sleep(0.4)
                click(link)
            except Exception as e:
                log.info("@%s: %s on %s failed: %s", self.username, method, kind, _first_line(e))
                continue
            if self._wait(self._list_open, 8):
                log.info("@%s: %s list opened (%s)", self.username, kind, method)
                return True
            log.info("@%s: %s list did not open after %s", self.username, kind, method)
        log.info("@%s: opening %s via its URL", self.username, kind)
        self.driver.get(f"{self.base_url}/{self.username}/{kind}/")
        return bool(self._wait(self._list_open, 15))

    def _list_open(self) -> bool:
        return self._js(SCROLLER_JS, self.username) is not None

    def list_snapshot(self) -> ListSnapshot:
        raw = self._js(LIST_JS, self.username, list(texts.SUGGESTIONS), list(texts.SEE_MORE),
                       list(texts.LOADING_LABELS), list(texts.BLOCKED))
        return ListSnapshot(open=raw["open"], rows=frozenset(raw["rows"]), spinner=raw["spinner"],
                            end_marker=raw["end_marker"], at_bottom=raw["at_bottom"],
                            see_more=raw["see_more"], blocked=raw["blocked"], url=raw["url"])

    def scroll_list(self, dy: int) -> None:
        """Scroll the open list down so Instagram loads the next page (12 users).

        Mouse wheel over the list first; if the list did not move, scroll it in the page (see
        ``SCROLL_FALLBACK_JS``). Element references are never reused after the list may have been
        re-rendered; a stale reference only means this step falls back or is retried next step.
        """
        from selenium.common.exceptions import StaleElementReferenceException
        from selenium.webdriver.common.action_chains import ActionChains
        from selenium.webdriver.common.actions.wheel_input import ScrollOrigin

        state = self._js(SCROLL_STATE_JS, self.username)
        if state is None:
            return
        scroller, before = state
        try:
            ActionChains(self.driver).scroll_from_origin(ScrollOrigin.from_element(scroller), 0, dy).perform()
        except StaleElementReferenceException:
            log.debug("@%s: list re-rendered before the wheel scroll", self.username)
        except Exception as e:
            log.debug("wheel scroll failed: %s", _first_line(e))
        time.sleep(0.3)
        after = self._js(SCROLL_STATE_JS, self.username)
        if after is not None and after[1] != before:
            return
        method = self._js(SCROLL_FALLBACK_JS, self.username, dy)
        if method:
            log.debug("@%s: list scrolled via %s", self.username, method)

    def click_see_more(self) -> bool:
        button = self._js(SEE_MORE_JS, self.username, list(texts.SEE_MORE))
        if button is None:
            return False
        try:
            button.click()
        except Exception as e:  # stale or covered: the stall rule handles it on the next step
            log.info("@%s: click on 'see more' failed: %s", self.username, _first_line(e))
            return False
        return True

    def close_list(self) -> None:
        from selenium.webdriver.common.action_chains import ActionChains
        from selenium.webdriver.common.keys import Keys

        try:
            ActionChains(self.driver).send_keys(Keys.ESCAPE).perform()
            if self._wait(lambda: not self._list_open(), 3):
                return
            button = self._js(CLOSE_JS, list(texts.CLOSE_LABELS))
            if button is not None:
                button.click()
                if self._wait(lambda: not self._list_open(), 3):
                    return
        except Exception as e:
            log.debug("closing the list failed: %s", e)
        log.info("@%s: list dialog did not close – reloading the profile", self.username)
        self.driver.get(f"{self.base_url}/{self.username}/")
