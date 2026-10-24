"""Classify what the browser shows after opening a profile."""

from dataclasses import dataclass

from . import texts
from .counts import parse_count

OK, LOADING, PRIVATE, NOT_FOUND = "ok", "loading", "private", "not_found"
LOGGED_OUT, CHECKPOINT, BLOCKED = "logged_out", "checkpoint", "blocked"
# States that end the whole run.
FATAL = frozenset({LOGGED_OUT, CHECKPOINT, BLOCKED})

STOP_MESSAGES = {
    LOGGED_OUT: "Logged out – log in again in Firefox and restart",
    CHECKPOINT: "Checkpoint / challenge – resolve it in Firefox by hand",
    BLOCKED: "Instagram is throttling or blocking actions – wait several hours before the next run",
    "user": "Stopped by user",
}


class BrowseStop(Exception):
    """Ends the run (``args[0]`` is one of FATAL or "user")."""

    @property
    def reason(self) -> str:
        return self.args[0]

    def __str__(self) -> str:
        return STOP_MESSAGES.get(self.reason, self.reason)


@dataclass
class ProfileInfo:
    """Raw facts read from the page (see ``page.PROFILE_JS``)."""

    url: str
    has_header: bool = False
    followers_link: bool = False
    following_link: bool = False
    followers_text: str | None = None
    followers_title: str | None = None
    following_text: str | None = None
    private_notice: bool = False     # "Dieses Profil ist privat" notice shown
    main_text: str = ""
    dialog_text: str = ""

    def followers_count(self) -> tuple[int | None, bool]:
        if self.followers_title:
            value, _ = parse_count(self.followers_title)
            if value is not None:
                return value, True
        return parse_count(self.followers_text)

    def following_count(self) -> tuple[int | None, bool]:
        return parse_count(self.following_text)


def url_state(url: str) -> str | None:
    if "/accounts/login" in url:
        return LOGGED_OUT
    if "/challenge" in url or "/checkpoint" in url:
        return CHECKPOINT
    return None


def classify(info: ProfileInfo) -> str:
    fatal = url_state(info.url)
    if fatal:
        return fatal
    if texts.contains_any(info.dialog_text, texts.BLOCKED):
        return BLOCKED
    if info.private_notice:
        return PRIVATE
    has_links = info.followers_link or info.following_link
    if not has_links and texts.contains_any(info.main_text, texts.NOT_FOUND):
        return NOT_FOUND
    if has_links:
        return OK
    if info.has_header:
        # Header without list links: private (or a profile that hides the lists).
        return PRIVATE if texts.contains_any(info.main_text, texts.PRIVATE) else OK
    return LOADING
