import json
import random

import pytest

from conftest import FAN, OWNER, VIEWER, rest_entry, user, write_har

from har_analyzer import targets
from har_analyzer.browse import lists, runner
from har_analyzer.browse import state as st
from har_analyzer.browse.counts import parse_count
from har_analyzer.browse.lists import ListProgress, ListSnapshot, StopRules, collect_list
from har_analyzer.browse.progress import Progress
from har_analyzer.filter import engine
from har_analyzer.ingest import pipeline as ingest
from har_analyzer.restructure import pipeline as restructure


# ---------------------------------------------------------------- counts

@pytest.mark.parametrize("text, expected", [
    ("987 Follower", (987, True)),
    ("1.234 Follower", (1234, True)),
    ("1,234 followers", (1234, True)),
    ("12,3 Tsd. Follower", (12300, False)),
    ("1,2 Mio. Follower", (1200000, False)),
    ("1.2M followers", (1200000, False)),
    ("12.3K followers", (12300, False)),
    ("12 Tsd.", (12000, False)),
    ("345 gefolgt", (345, True)),
    ("1.234 Beiträge", (1234, True)),       # "B" of "Beiträge" is not "billion"
    ("Follower", (None, False)),
    (None, (None, False)),
])
def test_parse_count(text, expected):
    assert parse_count(text) == expected


def test_followers_title_is_exact():
    info = st.ProfileInfo(url="u", followers_text="12,3 Tsd. Follower", followers_title="12.345")
    assert info.followers_count() == (12345, True)


# ---------------------------------------------------------------- page state

def info(**kw):
    return st.ProfileInfo(**{"url": "https://www.instagram.com/x/", **kw})


@pytest.mark.parametrize("kw, expected", [
    ({"url": "https://www.instagram.com/accounts/login/?next=/x/"}, st.LOGGED_OUT),
    ({"url": "https://www.instagram.com/challenge/abc/"}, st.CHECKPOINT),
    ({"has_header": True, "followers_link": True, "dialog_text": "Versuche es später noch einmal"}, st.BLOCKED),
    ({"main_text": "Diese Seite ist leider nicht verfügbar."}, st.NOT_FOUND),
    ({"main_text": "Sorry, this page isn’t available."}, st.NOT_FOUND),
    ({"has_header": True, "main_text": "Dieses Konto ist privat"}, st.PRIVATE),
    ({"has_header": True, "followers_link": True, "following_link": True}, st.OK),
    ({"has_header": True, "followers_link": True, "main_text": "Dieses Konto ist privat"}, st.OK),  # followed
    ({"has_header": True, "private_notice": True}, st.PRIVATE),
    ({"has_header": True, "followers_link": True, "following_link": True, "private_notice": True}, st.PRIVATE),
    ({"has_header": True}, st.OK),
    ({}, st.LOADING),
])
def test_classify(kw, expected):
    assert st.classify(info(**kw)) == expected


# ---------------------------------------------------------------- stop rules

def snap(n, **kw):
    return ListSnapshot(open=True, rows=frozenset(f"/u{i}/" for i in range(n)), **kw)


def test_stop_at_target():
    p = ListProgress(StopRules(target=100), now=0)
    assert p.update(snap(96), 1) is None
    assert p.update(snap(108), 2) == lists.TARGET


def test_stop_at_exact_count_but_not_at_abbreviated_count():
    assert ListProgress(StopRules(target=100, count=40, count_exact=True), 0).update(snap(40), 1) == lists.COUNT
    assert ListProgress(StopRules(target=100, count=40, count_exact=False), 0).update(snap(40), 1) is None


def test_stop_at_suggestions_marker():
    assert ListProgress(StopRules(target=100, count=200), 0).update(snap(30, end_marker=True), 1) == lists.END


def test_stall_needs_steps_time_bottom_and_no_spinner():
    p = ListProgress(StopRules(target=100, stall_steps=3, stall_seconds=8), now=0)
    p.update(snap(24, at_bottom=True), 0)
    for _ in range(3):
        p.stepped()
    assert p.update(snap(24, at_bottom=True), 5) is None                 # not long enough
    assert p.update(snap(24, at_bottom=True, spinner=True), 9) is None   # still loading
    assert p.update(snap(24, at_bottom=False), 9) is None                # not at the end
    assert p.update(snap(24, at_bottom=True), 9) == lists.STALL


def test_growth_resets_stall():
    p = ListProgress(StopRules(target=100, stall_steps=1, stall_seconds=1), now=0)
    p.stepped()
    assert p.update(snap(12, at_bottom=True), 5) is None
    p.stepped()
    assert p.update(snap(12, at_bottom=True), 7) == lists.STALL


def test_caps():
    p = ListProgress(StopRules(target=100, max_steps=2, max_seconds=1000), now=0)
    p.stepped(), p.stepped()
    assert p.update(snap(1), 1) == lists.CAP_STEPS
    p = ListProgress(StopRules(target=100, max_steps=99, max_seconds=60), now=0)
    assert p.update(snap(1), 61) == lists.CAP_TIME


def test_randomized_target():
    rng = random.Random(1)
    values = {lists.randomized_target(100, rng) for _ in range(200)}
    assert min(values) >= 95 and max(values) <= 110 and len(values) > 5
    assert lists.randomized_target(0, rng) == 0


# ---------------------------------------------------------------- fake browser

class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class FakePage:
    """A profile whose lists load 12 rows per scroll, like Instagram's dialog."""

    def __init__(self, profiles: dict, limit_rows: int | None = None, suggestions: bool = True):
        self.profiles = profiles            # username -> dict(state=..., followers=n, following=n)
        self.limit_rows = limit_rows        # big accounts: list stops growing here
        self.suggestions = suggestions
        self.username = None
        self.kind = None
        self.loaded = 0
        self.log = []
        self.blocked_after = None

    def open_profile(self, username):
        self.username = username
        self.log.append(("open", username))

    def reload(self):
        self.log.append(("reload", self.username))

    def profile_info(self):
        p = self.profiles[self.username]
        if p.get("state") == "private":
            return info(has_header=True, main_text="Dieses Konto ist privat")
        if p.get("state") == "missing":
            return info(main_text="Diese Seite ist leider nicht verfügbar")
        if p.get("state") == "login":
            return info(url="https://www.instagram.com/accounts/login/")
        return info(has_header=True, followers_link=True, following_link=True,
                    followers_text=f"{p['followers']} Follower", following_text=f"{p['following']} gefolgt")

    def open_list(self, kind):
        self.kind, self.loaded = kind, 12
        self.log.append(("list", kind))
        return True

    def _total(self):
        total = self.profiles[self.username][self.kind]
        return min(total, self.limit_rows) if self.limit_rows else total

    def list_snapshot(self):
        total = self._total()
        n = min(self.loaded, total)
        end = self.suggestions and n >= total and total == self.profiles[self.username][self.kind]
        blocked = self.blocked_after is not None and n >= self.blocked_after
        return ListSnapshot(open=True, rows=frozenset(f"/{self.kind}{i}/" for i in range(n)),
                            end_marker=end, at_bottom=n >= total, blocked=blocked,
                            url=f"https://www.instagram.com/{self.username}/{self.kind}/")

    def scroll_list(self, dy):
        self.loaded += 12

    def click_see_more(self):
        return False

    def close_list(self):
        self.log.append(("close", self.kind))
        self.kind = None


def run_list(page, kind, rules):
    clock = Clock()
    return collect_list(page, kind, rules, sleep=clock.sleep, clock=clock, rng=random.Random(0))


def test_collect_list_scrolls_to_target():
    page = FakePage({"a": {"followers": 5000, "following": 10}})
    page.username = "a"
    result = run_list(page, "followers", StopRules(target=100, count=5000, count_exact=True))
    assert (result.reason, result.seen) == (lists.TARGET, 108)
    assert page.log[-1] == ("close", "followers")


def test_collect_list_small_list_stops_at_count():
    page = FakePage({"a": {"followers": 30, "following": 10}}, suggestions=False)
    page.username = "a"
    result = run_list(page, "followers", StopRules(target=100, count=30, count_exact=True))
    assert (result.reason, result.seen) == (lists.COUNT, 30)


def test_collect_list_big_account_shows_only_first_rows_stalls():
    page = FakePage({"a": {"followers": 50000, "following": 10}}, limit_rows=24)
    page.username = "a"
    result = run_list(page, "followers", StopRules(target=100, count=50000, count_exact=False))
    assert (result.reason, result.seen) == (lists.STALL, 24)


def test_collect_list_block_message_stops_run_and_closes_list():
    page = FakePage({"a": {"followers": 500, "following": 10}})
    page.username = "a"
    page.blocked_after = 36
    with pytest.raises(st.BrowseStop) as e:
        run_list(page, "followers", StopRules(target=100))
    assert e.value.reason == st.BLOCKED
    assert page.log[-1] == ("close", "followers")


def fast_opts(**kw):
    return runner.BrowseOptions(settle_delay=(0, 0), list_delay=(0, 0), profile_delay=(0, 0),
                                load_timeout=2, keep_awake=False, **kw)


def pacer():
    clock = Clock()
    return runner.Pacer(random.Random(0), sleep=clock.sleep, clock=clock)


def test_visit_followers_then_following():
    page = FakePage({"a": {"followers": 500, "following": 40}})
    record = runner.visit(page, {"username": "a"}, fast_opts(), pacer())
    assert record["status"] == "done"
    assert [e for e in page.log if e[0] == "list"] == [("list", "followers"), ("list", "following")]
    assert record["lists"]["followers"]["reason"] == lists.TARGET
    assert record["lists"]["following"]["seen"] == 40


def test_visit_private_missing_and_empty_lists():
    page = FakePage({"p": {"state": "private"}, "m": {"state": "missing"},
                     "e": {"followers": 0, "following": 3}})
    assert runner.visit(page, {"username": "p"}, fast_opts(), pacer())["status"] == st.PRIVATE
    assert runner.visit(page, {"username": "m"}, fast_opts(), pacer())["status"] == st.NOT_FOUND
    record = runner.visit(page, {"username": "e"}, fast_opts(), pacer())
    assert record["lists"]["followers"] == {"reason": "empty"}
    assert record["lists"]["following"]["seen"] == 3


def test_visit_logged_out_stops():
    page = FakePage({"x": {"state": "login"}})
    with pytest.raises(st.BrowseStop):
        runner.visit(page, {"username": "x"}, fast_opts(), pacer())


def test_visit_dry_run_opens_no_lists():
    page = FakePage({"a": {"followers": 500, "following": 40}})
    record = runner.visit(page, {"username": "a"}, fast_opts(dry_run=True), pacer())
    assert record == {"status": "dry_run", "followers_count": 500, "following_count": 40, "lists": {}}
    assert not [e for e in page.log if e[0] == "list"]


def test_run_records_progress_and_resumes(tmp_path):
    from har_analyzer.config import Paths

    paths = Paths(root=tmp_path)
    paths.data.mkdir()
    (paths.data / "targets.json").write_text(json.dumps({"targets": [
        {"user_id": "1", "username": "a", "score": 3}, {"user_id": "2", "username": "p", "score": 2},
        {"user_id": "3", "username": "x", "score": 1}]}), encoding="utf-8")
    page = FakePage({"a": {"followers": 20, "following": 5}, "p": {"state": "private"},
                     "x": {"state": "login"}})
    assert runner.run(paths, fast_opts(), page=page, pacer=pacer()) == 2      # stopped at "x"
    progress = Progress(paths.data / "browse_progress.json")
    assert progress.users["1"]["status"] == "done" and progress.users["2"]["status"] == "private"
    assert "3" not in progress.users
    queue = runner.load_queue(paths.data / "targets.json", progress, None)
    assert [t["username"] for t in queue] == ["x"]
    # finished targets were removed from the file; the stopped one ("x") is still there
    doc = json.loads((paths.data / "targets.json").read_text(encoding="utf-8"))
    assert [t["username"] for t in doc["targets"]] == ["x"]


def test_prune_keeps_errors_and_other_keys_and_dry_run_keeps_all(tmp_path):
    from har_analyzer.config import Paths

    paths = Paths(root=tmp_path)
    paths.data.mkdir()
    path = paths.data / "targets.json"
    path.write_text(json.dumps({"need": "follows", "targets": [
        {"user_id": "1", "username": "a"}, {"user_id": "2", "username": "b"}]}), encoding="utf-8")
    progress = Progress(paths.data / "browse_progress.json")
    progress.record("1", "a", {"status": "done"})
    progress.record("2", "b", {"status": "error", "error": "x"})
    assert runner.prune_targets(path, progress) == 1
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["need"] == "follows" and [t["user_id"] for t in doc["targets"]] == ["2"]

    path.write_text(json.dumps({"targets": [{"user_id": "3", "username": "c"}]}), encoding="utf-8")
    page = FakePage({"c": {"followers": 5, "following": 5}})
    assert runner.run(paths, fast_opts(dry_run=True), page=page, pacer=pacer()) == 0
    assert len(json.loads(path.read_text(encoding="utf-8"))["targets"]) == 1


# ---------------------------------------------------------------- targets --need follows

def test_targets_need_follows(project):
    def build():
        ingest.run(project), engine.run(project), restructure.run(project)

    build()
    ids = [t["user_id"] for t in targets.build(project, limit=None, need="follows")["targets"]]
    assert OWNER not in ids          # both lists of OWNER are in the sample session
    assert FAN in ids and VIEWER not in ids

    write_har(project.source / "z_browse.har", [
        rest_entry(f"/api/v1/friendships/{FAN}/followers/?count=12", {"users": [user("100000000020", "f20")]})])
    build()
    ids = [t["user_id"] for t in targets.build(project, limit=None, need="follows")["targets"]]
    assert FAN not in ids
    assert targets.build(project, limit=None)["need"] == "profile"


# ---------------------------------------------------------------- keep awake

def test_keep_awake_sets_and_releases_state(monkeypatch):
    from har_analyzer.browse import keepawake

    calls = []
    monkeypatch.setattr(keepawake.sys, "platform", "win32")
    monkeypatch.setattr(keepawake, "_set_state", lambda flags: calls.append(flags) or True)
    with keepawake.keep_awake() as active:
        assert active
    assert calls == [keepawake.ES_CONTINUOUS | keepawake.ES_SYSTEM_REQUIRED | keepawake.ES_DISPLAY_REQUIRED,
                     keepawake.ES_CONTINUOUS]
    calls.clear()
    with keepawake.keep_awake(enabled=False) as active:
        assert not active
    assert calls == []


# ---------------------------------------------------------------- stale elements / retries

class StaleOnce(Exception):
    """Stands in for Selenium's StaleElementReferenceException."""


def test_collect_list_recovers_from_a_failing_scroll_step():
    page = FakePage({"a": {"followers": 500, "following": 10}})
    page.username = "a"
    real_scroll, calls = page.scroll_list, []

    def flaky(dy):
        calls.append(dy)
        if len(calls) == 2:
            raise StaleOnce("element is stale")
        real_scroll(dy)

    page.scroll_list = flaky
    result = run_list(page, "followers", StopRules(target=100))
    assert (result.reason, result.seen) == (lists.TARGET, 108)


def test_collect_list_gives_up_on_a_list_after_repeated_errors_but_closes_it():
    page = FakePage({"a": {"followers": 500, "following": 10}})
    page.username = "a"
    page.list_snapshot = lambda: (_ for _ in ()).throw(StaleOnce("element is stale"))
    result = run_list(page, "followers", StopRules(target=100))
    assert result.reason == lists.ERROR
    assert page.log[-1] == ("close", "followers")


def test_visit_is_done_when_one_list_errors():
    page = FakePage({"a": {"followers": 500, "following": 40}})
    real = page.list_snapshot
    page.list_snapshot = lambda: (_ for _ in ()).throw(StaleOnce("x")) if page.kind == "followers" else real()
    record = runner.visit(page, {"username": "a"}, fast_opts(), pacer())
    assert record["status"] == "done"
    assert record["lists"]["followers"]["reason"] == lists.ERROR
    assert record["lists"]["following"]["seen"] == 40


def test_second_error_marks_profile_failed_and_it_is_pruned(tmp_path):
    path = tmp_path / "targets.json"
    path.write_text(json.dumps({"targets": [{"user_id": "1", "username": "a"}]}), encoding="utf-8")
    progress = Progress(tmp_path / "browse_progress.json")
    progress.record("1", "a", {"status": "error", "error": "x"})
    assert not progress.is_finished("1") and progress.users["1"]["attempts"] == 1
    progress.record("1", "a", {"status": "error", "error": "x"})
    assert progress.users["1"]["status"] == "failed" and progress.is_finished("1")
    assert runner.prune_targets(path, progress) == 1


def test_old_error_record_without_attempts_counts_as_one_attempt(tmp_path):
    p = tmp_path / "browse_progress.json"
    p.write_text(json.dumps({"users": {"1": {"username": "a", "status": "error"}}}), encoding="utf-8")
    progress = Progress(p)
    progress.record("1", "a", {"status": "error", "error": "again"})
    assert progress.users["1"]["status"] == "failed"
