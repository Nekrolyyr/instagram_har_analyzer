"""Media converter: index the image/video bodies in HAR files (``media_segments``).

The prefilter drops media for the frames, but the signed CDN URLs in the dataset expire about a
day after the capture, so the HAR bodies are often the only copy left. Network Logger stores
video bodies (base64) but not image bodies. Videos arrive as DASH byte ranges – separate video and
audio tracks, requested as ``?bytestart=&byteend=`` (or a ``Range`` header) and repeated while a
reel loops. Each distinct range is indexed once with its HAR file and entry index; the bytes stay
in the HAR and are read back by ``har-analyzer media`` (``media.download``) only for the media in
the dataset.
"""

import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ..media.urls import cdn_key, is_cdn_url
from .har_reader import iter_entries

log = logging.getLogger(__name__)

MEDIA_MIME_PREFIXES = ("image/", "video/", "audio/")
_CONTENT_RANGE = re.compile(r"bytes\s+(\d+)-(\d+)/(\d+|\*)")
_RANGE = re.compile(r"bytes=(\d+)-(\d*)")


def create_tables(conn) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS media_segments (
            cdn_key TEXT NOT NULL,           -- media.urls.cdn_key: URL path (+ stp)
            byte_start INTEGER NOT NULL,
            byte_end INTEGER NOT NULL,       -- inclusive
            total_size INTEGER,              -- size of the whole file, if the response tells it
            mime_type TEXT,
            source_file TEXT NOT NULL,       -- HAR file name in source/
            source_entry_index INTEGER NOT NULL,
            PRIMARY KEY (cdn_key, byte_start, byte_end)
        );
        CREATE TABLE IF NOT EXISTS media_indexed_files (
            file_name TEXT NOT NULL,
            file_size INTEGER NOT NULL,
            segments INTEGER,
            indexed_at TEXT,
            PRIMARY KEY (file_name, file_size)
        );
    """)


def _header(headers: list | None, name: str) -> str | None:
    for h in headers or []:
        if (h.get("name") or "").lower() == name:
            return h.get("value")
    return None


def segment_of(entry: dict) -> dict | None:
    """The indexed facts of one HAR entry, or None if it is not a CDN media body."""
    request = entry.get("request") or {}
    response = entry.get("response") or {}
    content = response.get("content") or {}
    url = request.get("url") or ""
    mime = (content.get("mimeType") or "").split(";")[0].lower()
    if response.get("status") not in (200, 206) or not mime.startswith(MEDIA_MIME_PREFIXES):
        return None
    # Binary bodies are only intact when base64-encoded.
    if content.get("encoding") != "base64" or not content.get("text") or not is_cdn_url(url):
        return None
    size = len(content["text"]) * 3 // 4 - content["text"][-2:].count("=")
    if size <= 0:
        return None
    start, total = 0, None
    cr = _CONTENT_RANGE.match(_header(response.get("headers"), "content-range") or "")
    query = parse_qs(urlsplit(url).query)
    if cr:
        start, total = int(cr.group(1)), None if cr.group(3) == "*" else int(cr.group(3))
    elif "bytestart" in query:
        start = int(query["bytestart"][0])
    elif (m := _RANGE.match(_header(request.get("headers"), "range") or "")) and response.get("status") == 206:
        start = int(m.group(1))
    elif response.get("status") == 200:
        total = size                     # the whole file
    return {"cdn_key": cdn_key(url), "byte_start": start, "byte_end": start + size - 1,
            "total_size": total, "mime_type": mime}


class MediaIndexer:
    """Collects the segments of one HAR file; ``add`` is called for every entry."""

    def __init__(self, conn, path: Path):
        self.conn = conn
        self.path = path
        self.rows: list[tuple] = []
        self.count = 0

    def add(self, index: int, entry: dict) -> bool:
        seg = segment_of(entry)
        if seg is None:
            return False
        self.rows.append((seg["cdn_key"], seg["byte_start"], seg["byte_end"], seg["total_size"],
                          seg["mime_type"], self.path.name, index))
        if len(self.rows) >= 500:
            self.flush()
        return True

    def flush(self) -> None:
        if self.rows:
            cur = self.conn.executemany("INSERT OR IGNORE INTO media_segments VALUES (?,?,?,?,?,?,?)", self.rows)
            self.count += cur.rowcount
            self.rows.clear()

    def finish(self) -> int:
        self.flush()
        self.conn.execute("INSERT OR REPLACE INTO media_indexed_files VALUES (?,?,?,?)",
                          (self.path.name, self.path.stat().st_size, self.count,
                           datetime.now(timezone.utc).isoformat(timespec="seconds")))
        self.conn.commit()
        return self.count


def is_indexed(conn, path: Path) -> bool:
    return conn.execute("SELECT 1 FROM media_indexed_files WHERE file_name = ? AND file_size = ?",
                        (path.name, path.stat().st_size)).fetchone() is not None


def index_file(conn, path: Path) -> int:
    """Media-only pass over a HAR whose frames were ingested before the media index existed."""
    indexer = MediaIndexer(conn, path)
    for index, entry in iter_entries(path):
        indexer.add(index, entry)
    return indexer.finish()


def index_missing(conn, files: list[Path]) -> int:
    create_tables(conn)
    todo = [p for p in files if not is_indexed(conn, p)]
    added = 0
    for i, path in enumerate(todo, 1):
        log.info("[%d/%d] indexing media in %s (%.1f GB)", i, len(todo), path.name, path.stat().st_size / 1e9)
        n = index_file(conn, path)
        log.info("%s: %d new media segments", path.name, n)
        added += n
    return added
