"""``har-analyzer media``: save the images and videos of the dataset's posts as files.

Works from the ``media`` table: every post is opened by its page URL
``https://www.instagram.com/<owner>/<p|reel>/<code>/`` (owner = the owner's username) to get
current, signed CDN URLs, then the files are downloaded.

1. Direct: the page is requested without a browser and the media JSON in it is used. Instagram
   mostly answers logged-out requests with an empty page shell; after a few such pages this step
   is skipped for the rest of the run.
2. Browser (``capture``): the remaining posts are opened in the logged-in Firefox via Selenium.
3. HAR (``--from-har``): what is still missing is rebuilt from the HAR files (``har``).

Files go to ``data/media/<owner>/<date>_<code>[_<n>].<ext>`` (``_<n>`` = carousel item);
``downloads.csv`` there lists the result of every item. Existing files are not fetched again.
"""

import csv
import logging
import os
import random
import time
import urllib.error
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ..browse import state as st
from ..browse.keepawake import keep_awake
from ..common.db import connect
from ..config import Paths
from . import har
from .capture import BrowserCapture, media_from_html
from .files import USER_AGENT, Item, Muxer, existing, items_from_media, safe_name, save_item

log = logging.getLogger(__name__)

BASE_URL = "https://www.instagram.com"
REPORT_FIELDS = ("media_pk", "position", "code", "owner", "url", "status", "file", "note")
DIRECT_GIVE_UP = 5               # consecutive post pages without media before step 1 is skipped


@dataclass
class MediaOptions:
    codes: list[str] | None = None          # shortcodes, post URLs or media_pks
    owners: list[str] | None = None         # usernames: posts owned or co-authored
    kinds: list[str] | None = None          # post | reel | carousel | story
    limit: int | None = None                # newest N media
    with_comments: bool = False             # only media with comments in the dataset
    out: Path | None = None                 # default: data/media
    direct: bool = True                     # 1. read the post page without a browser
    browser: bool = True                    # 2. open the post page in the logged-in Firefox
    har: bool = False                       # 3. rebuild from the HAR files
    index: bool = True                      # index HAR files the media converter has not seen yet
    partial: bool = False                   # HAR: save videos that were only partly played
    ffmpeg: str | None = None               # default: ffmpeg on PATH
    port: int = 2828                        # Marionette port of Firefox
    geckodriver: str | None = None
    max_posts: int = 200                    # browser: posts opened per run (0 = no cap)
    post_delay: tuple[float, float] = (3, 8)    # browser: between two posts
    delay: tuple[float, float] = (0.3, 1.0)     # between two file downloads
    timeout: float = 30
    keep_awake: bool = True


@dataclass
class Post:
    media_pk: str
    code: str | None
    kind: str | None
    owner: str | None                       # username
    owner_id: str | None
    taken_at: int | None
    positions: list[int] = field(default_factory=list)   # from media_resources (last capture)

    @property
    def url(self) -> str:
        return post_url(self.owner, self.kind, self.code or self.media_pk)

    @property
    def folder(self) -> str:
        return self.owner or self.owner_id or "unknown"

    def stored_items(self) -> list[Item]:
        """Items as known from the dataset; used before the post was opened."""
        return [Item(self.media_pk, p, self.code, self.folder, self.taken_at) for p in self.positions or [0]]


def post_url(username: str | None, kind: str | None, code: str) -> str:
    section = "reel" if kind == "reel" else "p"
    return f"{BASE_URL}/{username}/{section}/{code}/" if username else f"{BASE_URL}/{section}/{code}/"


# ---------------------------------------------------------------------- selection

def _refs(codes: list[str]) -> list[str]:
    return [c.strip().rstrip("/").rsplit("/", 1)[-1] for c in codes]


def select_posts(conn, opts: MediaOptions) -> list[Post]:
    where, params = [], []
    if opts.codes:
        refs = _refs(opts.codes)
        marks = ",".join("?" * len(refs))
        where.append(f"(m.code IN ({marks}) OR m.media_pk IN ({marks}))")
        params += refs * 2
    if opts.owners:
        names = [n.strip().lstrip("@").lower() for n in opts.owners]
        marks = ",".join("?" * len(names))
        where.append(f"m.media_pk IN (SELECT a.media_pk FROM media_authors a JOIN users au USING (user_id) "
                     f"WHERE lower(au.username) IN ({marks}))")
        params += names
    if opts.with_comments:
        where.append("m.media_pk IN (SELECT media_pk FROM comments)")
    if opts.kinds:
        where.append(f"m.kind IN ({','.join('?' * len(opts.kinds))})")
        params += opts.kinds
    rows = conn.execute(
        "SELECT m.media_pk, m.code, m.kind, m.owner_id, m.taken_at, u.username "
        "FROM media m LEFT JOIN users u ON u.user_id = m.owner_id"
        + (" WHERE " + " AND ".join(where) if where else "")
        + " ORDER BY m.taken_at DESC, m.media_pk" + (f" LIMIT {int(opts.limit)}" if opts.limit else ""),
        params).fetchall()
    if opts.codes:
        known = {r["code"] for r in rows} | {r["media_pk"] for r in rows}
        unknown = [c for c in _refs(opts.codes) if c not in known]
        if unknown:
            raise SystemExit(f"media not in the dataset: {', '.join(unknown)}")
    has_resources = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'media_resources'").fetchone()
    posts = []
    for r in rows:
        positions = [p for (p,) in conn.execute(
            "SELECT DISTINCT position FROM media_resources WHERE media_pk = ? ORDER BY position",
            (r["media_pk"],))] if has_resources else []
        posts.append(Post(r["media_pk"], r["code"], r["kind"], r["username"], r["owner_id"], r["taken_at"],
                          positions))
    return posts


# ---------------------------------------------------------------------- report

def load_report(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as fh:
        return {(r["media_pk"], r["position"]): r for r in csv.DictReader(fh)}


def save_report(path: Path, rows: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, REPORT_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(sorted(rows.values(), key=lambda r: (r["owner"], r["file"] or "", r["media_pk"])))
    os.replace(tmp, path)


# ---------------------------------------------------------------------- run

def fetch_page(url: str, timeout: float) -> str:
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "de,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


class Run:
    def __init__(self, paths: Paths, opts: MediaOptions, rng: random.Random, sleep=time.sleep):
        self.paths = paths
        self.opts = opts
        self.rng = rng
        self.sleep = sleep
        self.root = opts.out or paths.data / "media"
        self.report_path = self.root / "downloads.csv"
        self.report = load_report(self.report_path)
        self.muxer = Muxer(opts.ffmpeg)
        self.counts: dict[str, int] = defaultdict(int)
        self.notes: dict[str, str] = {}          # media_pk -> why it is still missing
        self.recorded: set[tuple[str, str]] = set()   # items with a result in this run

    def pause(self, bounds=None) -> None:
        self.sleep(self.rng.uniform(*(bounds or self.opts.delay)))

    def record(self, item: Item, status: str, file: Path | None, note: str = "", url: str = "") -> None:
        self.counts[status] += 1
        self.recorded.add((item.media_pk, str(item.position)))
        old = self.report.get((item.media_pk, str(item.position)), {})
        self.report[(item.media_pk, str(item.position))] = {
            "media_pk": item.media_pk, "position": str(item.position), "code": item.code or "",
            "owner": item.owner, "url": url or old.get("url", ""), "status": status,
            "file": str(file.relative_to(self.root)) if file else "", "note": note}

    def done(self, post: Post) -> bool:
        """All items known for the post exist already (they are reported as before)."""
        out_dir = self.root / safe_name(post.folder)
        items = post.stored_items()
        found = [existing(out_dir, item) for item in items]
        if not all(found):
            return False
        for item, file in zip(items, found):
            old = self.report.get((item.media_pk, str(item.position)), {})
            self.record(item, old.get("status") or "exists", file, old.get("note", ""), post.url)
        return True

    def save_post(self, post: Post, obj: dict, method: str) -> bool:
        """Download every item of a post from the URLs in ``obj``. True if all were saved."""
        out_dir = self.root / safe_name(post.folder)
        items = items_from_media(obj, post.media_pk, post.code, post.folder, post.taken_at)
        if not items:
            self.notes[post.media_pk] = "no media URLs in the answer"
            return False
        ok = True
        for item in items:
            found = existing(out_dir, item)
            if found:
                self.record(item, self.report.get((item.media_pk, str(item.position)), {}).get("status") or "exists",
                            found, url=post.url)
                continue
            file, note = save_item(item, out_dir, self.muxer, self.opts.timeout, self.pause)
            if file:
                log.info("%s: saved (%s)%s", file.name, method, f" – {note}" if note else "")
                self.record(item, method, file, note, post.url)
            else:
                ok = False
                self.record(item, "missing", None, f"{method}: {note}", post.url)
        return ok

    # ------------------------------------------------------------------ steps

    def direct(self, posts: list[Post]) -> list[Post]:
        remaining, misses = [], 0
        for i, post in enumerate(posts):
            if misses >= DIRECT_GIVE_UP:
                log.info("post pages contain no media without login – opening the remaining %d posts "
                         "in the browser", len(posts) - i)
                return remaining + posts[i:]
            try:
                obj = media_from_html(fetch_page(post.url, self.opts.timeout), post.code)
            except (urllib.error.URLError, OSError) as e:
                obj, self.notes[post.media_pk] = None, f"direct: {e}"
            self.pause()
            if obj is None:
                misses += 1
                self.notes.setdefault(post.media_pk, "direct: no media in the page (login required)")
                remaining.append(post)
                continue
            misses = 0
            if not self.save_post(post, obj, "direct"):
                remaining.append(post)
        return remaining

    def browser(self, posts: list[Post]) -> list[Post]:
        cap = self.opts.max_posts
        if cap and len(posts) > cap:
            log.info("opening %d of %d posts in the browser (--max-posts); run again for the rest", cap, len(posts))
        todo, rest = (posts[:cap], posts[cap:]) if cap else (posts, [])
        for post in rest:
            self.notes[post.media_pk] = "browser: not reached (--max-posts)"
        capture = BrowserCapture(self.opts.port, self.opts.geckodriver, sleep=self.sleep)
        capture.start()
        remaining = []
        try:
            for i, post in enumerate(todo, 1):
                log.info("[%d/%d] %s", i, len(todo), post.url)
                try:
                    obj, note = capture.media(post.url, post.media_pk, post.code)
                except st.BrowseStop as e:
                    log.error("STOPPED: %s", e)
                    for p in todo[i - 1:]:
                        self.notes[p.media_pk] = f"browser: run stopped ({e})"
                    return remaining + todo[i - 1:] + rest
                except Exception as e:  # one broken page must not end the run
                    log.exception("%s: unexpected error", post.url)
                    obj, note = None, f"{type(e).__name__}: {e}"
                if obj is None:
                    self.notes[post.media_pk] = f"browser: {note}"
                    remaining.append(post)
                elif not self.save_post(post, obj, "browser"):
                    remaining.append(post)
                if i < len(todo):
                    self.pause(self.opts.post_delay)
        finally:
            capture.close()
        return remaining + rest

    def from_har(self, posts: list[Post]) -> list[Post]:
        conn = connect(self.paths.dataset_db)
        items = []
        for post in posts:
            for item in post.stored_items():
                item.resources = [dict(r) for r in conn.execute(
                    "SELECT * FROM media_resources WHERE media_pk = ? AND position = ?",
                    (item.media_pk, item.position))]
                if not existing(self.root / safe_name(post.folder), item):
                    items.append(item)
        conn.close()
        rebuilt = set()

        def record(item, status, file, note=""):
            if file:
                rebuilt.add(item.media_pk)
                self.record(item, status, file, note)
            else:
                self.notes[item.media_pk] = "; ".join(x for x in (self.notes.get(item.media_pk), f"HAR: {note}") if x)

        har.rebuild(self.paths, items, self.root, self.muxer, record, partial=self.opts.partial,
                    index=self.opts.index)
        return [p for p in posts if p.media_pk not in rebuilt]

    def missing(self, posts: list[Post]) -> None:
        for post in posts:
            out_dir = self.root / safe_name(post.folder)
            for item in post.stored_items():
                if (item.media_pk, str(item.position)) in self.recorded or existing(out_dir, item):
                    continue
                self.record(item, "missing", None, self.notes.get(post.media_pk, ""), post.url)


def run(paths: Paths, opts: MediaOptions, rng: random.Random | None = None, sleep=time.sleep) -> dict[str, int]:
    if not paths.dataset_db.exists():
        raise SystemExit(f"{paths.dataset_db} not found – run 'har-analyzer ingest' first")
    conn = connect(paths.dataset_db)
    posts = select_posts(conn, opts)
    conn.close()
    r = Run(paths, opts, rng or random.Random(), sleep)
    log.info("%d posts selected", len(posts))
    try:
        todo = [p for p in posts if not r.done(p)]
        log.info("%d posts already saved, %d to fetch", len(posts) - len(todo), len(todo))
        with keep_awake(opts.keep_awake and bool(todo)):
            if todo and opts.direct:
                todo = r.direct(todo)
            if todo and opts.browser:
                todo = r.browser(todo)
            if todo and opts.har:
                todo = r.from_har(todo)
        r.missing(todo)
    except KeyboardInterrupt:
        log.warning("interrupted – files saved so far are kept")
    finally:
        save_report(r.report_path, r.report)
    log.info("Media done: %s – details in %s",
             ", ".join(f"{k}={v}" for k, v in sorted(r.counts.items())) or "nothing to do", r.report_path)
    return dict(r.counts)
