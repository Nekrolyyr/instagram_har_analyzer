"""Scroll a follower / following dialog until enough users have been seen (plan section 4.2)."""

import logging
import random
from dataclasses import dataclass, field

from .state import BLOCKED, BrowseStop, url_state

log = logging.getLogger(__name__)

# Stop reasons, in the order the rules are checked.
TARGET, COUNT, END, STALL, CAP_STEPS, CAP_TIME = "target", "count", "end", "stall", "cap_steps", "cap_time"
NOT_OPENED, CLOSED, ERROR = "not_opened", "closed", "error"
# Consecutive failing steps (e.g. stale elements while the list re-renders) before giving up on a list.
MAX_STEP_ERRORS = 3


@dataclass(frozen=True)
class ListSnapshot:
    """What the open list dialog shows right now (see ``page.LIST_JS``)."""

    open: bool
    rows: frozenset = frozenset()   # profile paths of real entries (suggestions excluded)
    spinner: bool = False
    end_marker: bool = False        # "Vorschläge für dich" heading is visible in the list
    at_bottom: bool = False
    see_more: bool = False
    blocked: bool = False
    url: str = ""


@dataclass
class StopRules:
    target: int
    count: int | None = None        # from the profile header
    count_exact: bool = False       # False for abbreviated counts ("12,3 Tsd."): a lower bound only
    stall_steps: int = 3
    stall_seconds: float = 8.0
    max_steps: int = 40
    max_seconds: float = 180.0


def randomized_target(n: int, rng: random.Random) -> int:
    """About ``n``: 95-110 % so the number of pages varies between lists."""
    return rng.randint(max(1, round(n * 0.95)), max(1, round(n * 1.10))) if n > 0 else 0


class ListProgress:
    def __init__(self, rules: StopRules, now: float):
        self.rules = rules
        self.seen: set[str] = set()
        self.steps = 0
        self.started = now
        self._growth_step = 0
        self._growth_time = now

    def stepped(self) -> None:
        self.steps += 1

    def reset_stall(self, now: float) -> None:
        self._growth_step, self._growth_time = self.steps, now

    def update(self, snap: ListSnapshot, now: float) -> str | None:
        """Add the snapshot's rows and return a stop reason, or ``None`` to keep scrolling."""
        before = len(self.seen)
        self.seen |= snap.rows
        if len(self.seen) > before:
            self.reset_stall(now)
        r = self.rules
        if len(self.seen) >= r.target:
            return TARGET
        if r.count is not None and r.count_exact and len(self.seen) >= r.count:
            return COUNT
        if snap.end_marker:
            return END
        if (snap.at_bottom and not snap.spinner and self.steps - self._growth_step >= r.stall_steps
                and now - self._growth_time >= r.stall_seconds):
            return STALL
        if self.steps >= r.max_steps:
            return CAP_STEPS
        if now - self.started >= r.max_seconds:
            return CAP_TIME
        return None


@dataclass
class ListResult:
    kind: str
    reason: str
    seen: int = 0
    steps: int = 0
    target: int = 0
    count: int | None = None
    see_more_clicks: int = 0
    extra: dict = field(default_factory=dict)


def collect_list(page, kind: str, rules: StopRules, *, sleep, clock, rng: random.Random,
                 click_see_more: bool = False, max_see_more: int = 3) -> ListResult:
    """Open the ``kind`` ("followers" | "following") list, scroll it, close it.

    ``page`` needs ``open_list(kind) -> bool``, ``list_snapshot() -> ListSnapshot``,
    ``scroll_list(dy)``, ``click_see_more() -> bool`` and ``close_list()``.
    """
    result = ListResult(kind, NOT_OPENED, target=rules.target, count=rules.count)
    if not page.open_list(kind):
        return result
    try:
        sleep(rng.uniform(1.5, 3.0))                    # first page of the list
        progress = ListProgress(rules, clock())
        step_errors = 0
        while True:
            try:
                snap = page.list_snapshot()
            except BrowseStop:
                raise
            except Exception as e:  # transient: the list was re-rendered mid-read
                step_errors += 1
                log.warning("%s list: step failed (%d/%d): %s", kind, step_errors, MAX_STEP_ERRORS,
                            str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__)
                if step_errors >= MAX_STEP_ERRORS:
                    result.reason = ERROR
                    break
                sleep(rng.uniform(1.0, 2.0))
                continue
            fatal = url_state(snap.url) or (BLOCKED if snap.blocked else None)
            if fatal:
                raise BrowseStop(fatal)
            if not snap.open:
                result.reason = CLOSED
                break
            reason = progress.update(snap, clock())
            if (reason == STALL and click_see_more and snap.see_more
                    and result.see_more_clicks < max_see_more and page.click_see_more()):
                result.see_more_clicks += 1
                progress.reset_stall(clock())
                sleep(rng.uniform(1.5, 3.0))
                continue
            if reason:
                result.reason = reason
                break
            try:
                page.scroll_list(rng.randint(250, 600))
                step_errors = 0
            except BrowseStop:
                raise
            except Exception as e:
                step_errors += 1
                log.warning("%s list: scroll failed (%d/%d): %s", kind, step_errors, MAX_STEP_ERRORS,
                            str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__)
                if step_errors >= MAX_STEP_ERRORS:
                    result.reason = ERROR
                    break
            progress.stepped()
            sleep(rng.uniform(0.8, 2.5))
        result.seen, result.steps = len(progress.seen), progress.steps
    finally:
        try:
            page.close_list()
        except Exception as e:
            log.warning("%s list: closing failed: %s", kind, e)
    return result
