"""``har-analyzer browse``: visit targets.json profiles and their follow lists (plan sections 3-5)."""

import json
import logging
import os
import random
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from ..config import Paths
from . import state as st
from .keepawake import keep_awake
from .lists import ListResult, StopRules, collect_list, randomized_target
from .progress import Progress

log = logging.getLogger(__name__)


@dataclass
class BrowseOptions:
    targets: Path | None = None            # default: data/targets.json
    followers: int = 50                   # about this many followers per profile (0 = skip the list)
    following: int = 100
    limit: int | None = None               # targets taken from the file (after skipping finished ones)
    max_profiles: int = 150                # hard cap per run (0 = no cap)
    port: int = 2828
    geckodriver: str | None = None
    dry_run: bool = False                  # open profiles only, report state and counts
    see_more: bool = False                 # click a "Mehr anzeigen" button when a list stalls
    settle_delay: tuple[float, float] = (2, 4)          # after the profile has loaded
    list_delay: tuple[float, float] = (2, 6)            # between the two lists
    profile_delay: tuple[float, float] = (0, 2)       # between profiles
    load_timeout: float = 20
    base_url: str = "https://www.instagram.com"
    keep_awake: bool = True                # stop Windows from sleeping during the run


class Pacer:
    """Sleeps that can be replaced in tests."""

    def __init__(self, rng: random.Random | None = None, sleep=time.sleep, clock=time.monotonic):
        self.rng = rng or random.Random()
        self.sleep = sleep
        self.clock = clock

    def pause(self, bounds: tuple[float, float], label: str = "") -> None:
        seconds = self.rng.uniform(*bounds)
        if label:
            log.info("%s: waiting %.0f s", label, seconds)
        self.sleep(seconds)


def wait_for_profile(page, pacer: Pacer, timeout: float) -> tuple[str, st.ProfileInfo]:
    end = pacer.clock() + timeout
    while True:
        info = page.profile_info()
        state = st.classify(info)
        if state != st.LOADING or pacer.clock() >= end:
            return state, info
        pacer.sleep(1.0)


def visit(page, target: dict, opts: BrowseOptions, pacer: Pacer) -> dict:
    """Open one profile and its lists. Returns the progress record; raises BrowseStop."""
    username = target["username"]
    page.open_profile(username)
    state, info = wait_for_profile(page, pacer, opts.load_timeout)
    if state == st.LOADING:
        log.info("@%s: profile did not load – reloading once", username)
        page.reload()
        state, info = wait_for_profile(page, pacer, opts.load_timeout)
    if state in st.FATAL:
        raise st.BrowseStop(state)
    if state == st.LOADING:
        return {"status": "error", "error": "profile did not load"}
    if state in (st.PRIVATE, st.NOT_FOUND):
        return {"status": state}

    followers_count, followers_exact = info.followers_count()
    following_count, following_exact = info.following_count()
    record = {"status": "dry_run" if opts.dry_run else "done",
              "followers_count": followers_count, "following_count": following_count, "lists": {}}
    if opts.dry_run:
        return record

    pacer.pause(opts.settle_delay)
    plan = [("followers", opts.followers, info.followers_link, followers_count, followers_exact),
            ("following", opts.following, info.following_link, following_count, following_exact)]
    opened_one = False
    for kind, wanted, has_link, count, exact in plan:
        if wanted <= 0:
            continue
        if not has_link:
            record["lists"][kind] = {"reason": "no_link"}
            continue
        if count == 0:
            record["lists"][kind] = {"reason": "empty"}
            continue
        if opened_one:
            pacer.pause(opts.list_delay)
        rules = StopRules(target=randomized_target(wanted, pacer.rng), count=count, count_exact=exact)
        result: ListResult = collect_list(page, kind, rules, sleep=pacer.sleep, clock=pacer.clock,
                                          rng=pacer.rng, click_see_more=opts.see_more)
        opened_one = True
        record["lists"][kind] = {k: v for k, v in asdict(result).items() if k not in ("kind", "extra")}
    return record


def _summary(username: str, record: dict) -> str:
    if record["status"] not in ("done", "dry_run"):
        return f"@{username}: {record['status']}" + (f" ({record['error']})" if record.get("error") else "")
    parts = [f"followers {record['followers_count']}", f"following {record['following_count']}"]
    for kind, res in record["lists"].items():
        seen = f"{res['seen']} seen, " if "seen" in res else ""
        parts.append(f"{kind}: {seen}{res['reason']}")
    return f"@{username}: " + " | ".join(parts)


def load_queue(path: Path, progress: Progress, limit: int | None) -> list[dict]:
    if not path.exists():
        raise SystemExit(f"{path} not found – run 'har-analyzer targets' first")
    doc = json.loads(path.read_text(encoding="utf-8"))
    queue = [t for t in doc.get("targets", []) if t.get("username") and not progress.is_finished(t["user_id"])]
    return queue[:limit] if limit else queue


def prune_targets(path: Path, progress: Progress) -> int:
    """Remove targets that are finished (done / private / not found) from the target file.

    Everything else in the file (queries, options, ...) is kept; targets with an error stay so
    the next run retries them. Returns the number of removed targets.
    """
    doc = json.loads(path.read_text(encoding="utf-8"))
    targets = doc.get("targets", [])
    remaining = [t for t in targets if not progress.is_finished(t.get("user_id"))]
    removed = len(targets) - len(remaining)
    if removed:
        doc["targets"] = remaining
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    return removed


def run(paths: Paths, opts: BrowseOptions, page=None, pacer: Pacer | None = None) -> int:
    pacer = pacer or Pacer()
    progress = Progress(paths.data / "browse_progress.json")
    targets_path = opts.targets or paths.data / "targets.json"
    queue = load_queue(targets_path, progress, opts.limit)
    if opts.max_profiles:
        queue = queue[:opts.max_profiles]
    try:
        if not queue:
            log.info("no open targets – every target in the file is in %s", progress.path)
            return 0
        log.info("%d targets queued (followers ~%d, following ~%d per profile%s)", len(queue),
                 opts.followers, opts.following, ", dry run" if opts.dry_run else "")
        with keep_awake(opts.keep_awake):
            return _run_queue(queue, opts, progress, pacer, page)
    finally:
        if not opts.dry_run:
            removed = prune_targets(targets_path, progress)
            log.info("%d scraped profiles removed from %s", removed, targets_path)


def _run_queue(queue: list[dict], opts: BrowseOptions, progress: Progress, pacer: Pacer, page) -> int:
    """Visit every target without stopping for input; only a blocking state ends the run early."""
    from . import driver as drv
    from .page import InstagramPage

    driver = None
    if page is None:
        driver = drv.connect(opts.port, opts.geckodriver)
        page = InstagramPage(driver, opts.base_url)
        page.open_own_tab()
    code = 0
    try:
        for i, target in enumerate(queue, 1):
            log.info("[%d/%d] @%s (score %s)", i, len(queue), target["username"], target.get("score"))
            try:
                record = visit(page, target, opts, pacer)
            except st.BrowseStop:
                raise
            except Exception as e:  # one broken profile must not end the run
                if driver is not None and not _alive(driver):
                    raise SystemExit("Firefox is gone – stopping") from e
                log.exception("@%s: unexpected error", target["username"])
                record = {"status": "error", "error": f"{type(e).__name__}: {e}"}
            if not opts.dry_run:
                progress.record(target["user_id"], target["username"], record)
            log.info(_summary(target["username"], record))
            if i < len(queue):
                pacer.pause(opts.profile_delay, "next profile")
    except st.BrowseStop as e:
        log.error("STOPPED: %s", e)
        code = 2
    except KeyboardInterrupt:
        log.warning("interrupted – progress up to the last finished profile is saved")
        code = 130
    finally:
        log.info("Save the HAR in Network Logger now, move it into source/ and run 'har-analyzer run-all'.")
        if driver is not None:
            drv.disconnect(driver)
    return code


def _alive(driver) -> bool:
    try:
        driver.current_window_handle
        return True
    except Exception:
        return False
