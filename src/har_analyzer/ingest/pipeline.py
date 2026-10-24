"""Stage 1 – Ingestion: HAR files -> de-duplicated frames in ``01_frames.sqlite``."""

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from ..common.db import connect
from ..config import INGEST_VERSION, Paths
from ..frames.hashing import assign_frame_id
from ..frames.model import Frame
from ..frames.store import create_frames_table, create_sightings_table, create_viewers_table, insert_frames
from .body_decoder import decode_text, merge_graphql_chunks, parse_json_chunks
from .classifier import classify
from .har_reader import iter_entries
from .html_preload import extract_payloads, shortcode_from_path
from .media_index import MediaIndexer, create_tables as create_media_tables, is_indexed
from .prefilter import keep_entry
from .viewer import viewer_from_request, viewer_from_response, viewer_username

log = logging.getLogger(__name__)
BATCH_SIZE = 500


@dataclass
class FileStats:
    file_name: str
    entries: int = 0
    prefiltered: int = 0
    candidates: int = 0
    frames_new: int = 0
    duplicates: int = 0
    unparsable: int = 0
    media_segments: int = 0
    skipped: bool = False
    viewer_ids: set = field(default_factory=set)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def init_db(conn) -> None:
    create_frames_table(conn)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ingested_files (
            file_sha256 TEXT PRIMARY KEY,
            file_name TEXT,
            entry_count INTEGER,
            frames_added INTEGER,
            ingest_version INTEGER,
            ingested_at TEXT
        )""")
    create_sightings_table(conn)
    create_viewers_table(conn)
    create_media_tables(conn)
    conn.commit()


def record_viewer(conn, frame: Frame) -> None:
    if not frame.viewer_id:
        return
    username = viewer_username(frame.response, frame.viewer_id)
    conn.execute("INSERT INTO viewers VALUES (?, ?) ON CONFLICT(viewer_id) DO UPDATE SET "
                 "username = COALESCE(excluded.username, username)", (frame.viewer_id, username))


def entry_to_frames(entry: dict, index: int, source_file: str, viewer_hint: str | None) -> Iterator[Frame]:
    meta = classify(entry)
    if meta is None:
        return
    response = entry.get("response") or {}
    content = response.get("content") or {}
    text = decode_text(content)
    common = dict(
        status=int(response.get("status") or 0),
        mime_type=(content.get("mimeType") or "").split(";")[0],
        captured_at=entry.get("startedDateTime", ""),
        source_file=source_file,
        source_entry_index=index,
        ingest_version=INGEST_VERSION,
    )

    if meta["api_kind"] == "html_preload":
        shortcode = shortcode_from_path(meta["path"])
        for root, payload in extract_payloads(text):
            yield Frame(
                **{**meta, "api_name": f"html:{root}", "target_id": shortcode},
                response=payload,
                response_size=len(text),
                viewer_id=viewer_from_response(payload) or viewer_hint,
                **common,
            )
        return

    chunks = parse_json_chunks(text)
    if not chunks:
        return
    body = merge_graphql_chunks(chunks) if meta["api_kind"] == "graphql" else chunks[0]
    yield Frame(
        **meta,
        response=body,
        response_size=len(text),
        viewer_id=viewer_from_response(body) or viewer_hint,
        **common,
    )


def ingest_file(conn, path: Path, force: bool = False) -> FileStats:
    stats = FileStats(file_name=path.name)
    sha = file_sha256(path)
    done = conn.execute("SELECT ingest_version FROM ingested_files WHERE file_sha256=?", (sha,)).fetchone()
    if done and not force:
        if done[0] == INGEST_VERSION:
            stats.skipped = True
            log.info("%s already ingested – skipped (use --force to re-ingest)", path.name)
            return stats
        log.info("%s was ingested with version %s – re-ingesting with version %s",
                 path.name, done[0], INGEST_VERSION)

    viewer = None
    batch: list[Frame] = []
    media = None if is_indexed(conn, path) and not force else MediaIndexer(conn, path)

    def flush():
        added = insert_frames(conn, batch)
        stats.frames_new += added
        stats.duplicates += len(batch) - added
        conn.executemany(
            "INSERT OR IGNORE INTO frame_sightings VALUES (?,?,?,?)",
            [(f.frame_id, f.source_file, f.source_entry_index, f.captured_at) for f in batch],
        )
        for f in batch:
            record_viewer(conn, f)
        batch.clear()

    for index, entry in iter_entries(path):
        stats.entries += 1
        viewer = viewer_from_request(entry.get("request") or {}) or viewer
        if media is not None and media.add(index, entry):
            stats.prefiltered += 1
            continue
        if not keep_entry(entry):
            stats.prefiltered += 1
            continue
        stats.candidates += 1
        produced = False
        for frame in entry_to_frames(entry, index, path.name, viewer):
            produced = True
            if frame.viewer_id:
                stats.viewer_ids.add(frame.viewer_id)
            batch.append(assign_frame_id(frame))
        if not produced:
            stats.unparsable += 1
        if len(batch) >= BATCH_SIZE:
            flush()
    flush()
    if media is not None:
        stats.media_segments = media.finish()

    conn.execute(
        "INSERT OR REPLACE INTO ingested_files VALUES (?,?,?,?,?,?)",
        (sha, path.name, stats.entries, stats.frames_new, INGEST_VERSION,
         datetime.now(timezone.utc).isoformat(timespec="seconds")),
    )
    conn.commit()
    return stats


def run(paths: Paths, files: list[Path] | None = None, force: bool = False) -> list[FileStats]:
    files = files or sorted(paths.source.glob("*.har"))
    if not files:
        log.warning("No *.har files found in %s", paths.source)
        return []
    conn = connect(paths.frames_db)
    init_db(conn)
    results = []
    for path in files:
        log.info("Ingesting %s (%.1f MB)", path.name, path.stat().st_size / 1e6)
        stats = ingest_file(conn, path, force=force)
        if not stats.skipped:
            log.info(
                "%s: %d entries, %d prefiltered, %d candidates, %d new frames, %d duplicates, "
                "%d without usable body, %d new media segments, viewer=%s",
                stats.file_name, stats.entries, stats.prefiltered, stats.candidates,
                stats.frames_new, stats.duplicates, stats.unparsable, stats.media_segments,
                ",".join(sorted(stats.viewer_ids)) or "?",
            )
        results.append(stats)
    total = conn.execute("SELECT COUNT(*) FROM frames").fetchone()[0]
    log.info("Stage 1 done: %d frames in %s", total, paths.frames_db)
    conn.close()
    return results
