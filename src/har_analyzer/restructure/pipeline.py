"""Stage 3 – Restructure: filtered frames -> browsable dataset in ``03_dataset.sqlite``."""

import logging
from datetime import datetime, timezone
from importlib import resources

from .. import __version__
from ..common.db import connect
from ..config import Paths
from ..frames.store import iter_frame_rows, row_to_frame
from .extractors import DEFAULT_PRIORITY, HANDLERS, PRIORITY
from .resolver import resolve_username_likes
from .writer import DatasetWriter

log = logging.getLogger(__name__)

TABLES = ("users", "media", "comments", "follows", "likes", "reposts", "media_authors",
          "media_tags", "related_accounts", "unresolved_usernames", "extract_errors")


def load_schema() -> str:
    return resources.files("har_analyzer.restructure").joinpath("schema.sql").read_text(encoding="utf-8")


def run(paths: Paths) -> dict[str, int]:
    src = connect(paths.filtered_db)
    dst = connect(paths.dataset_db)
    dst.executescript(load_schema())

    viewer_ids = {r[0] for r in src.execute(
        "SELECT DISTINCT viewer_id FROM filtered_frames WHERE viewer_id IS NOT NULL")}
    writer = DatasetWriter(dst, viewer_ids)

    rows = sorted(iter_frame_rows(src, "filtered_frames"),
                  key=lambda r: (PRIORITY.get(r["rule_id"], DEFAULT_PRIORITY), r["captured_at"]))
    for row in rows:
        frame = row_to_frame(row)
        handler = HANDLERS.get(row["rule_id"])
        if handler is None:
            writer.error(frame, row["rule_id"], "no extractor registered")
            continue
        try:
            handler(frame, writer)
        except Exception as exc:  # keep going; record for inspection
            log.debug("extractor failed for %s", frame.frame_id, exc_info=True)
            writer.error(frame, row["rule_id"], f"{type(exc).__name__}: {exc}")

    resolved, unresolved = resolve_username_likes(dst, viewer_ids)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    dst.executemany("INSERT OR REPLACE INTO build_info VALUES (?, ?)", [
        ("built_at", now), ("version", __version__), ("frames", str(len(rows))),
        ("viewer_ids_excluded", ",".join(sorted(viewer_ids))),
    ])
    dst.commit()

    counts = {t: dst.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
    log.info("Processed %d frames; top_likers resolved=%d unresolved=%d; skipped viewer edges=%d",
             len(rows), resolved, unresolved, writer.stats["skipped_viewer_edges"])
    log.info("Stage 3 done: %s", ", ".join(f"{t}={n}" for t, n in counts.items()))
    if counts["extract_errors"]:
        for rule_id, error, n in dst.execute(
                "SELECT rule_id, error, COUNT(*) FROM extract_errors GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 10"):
            log.warning("  extract error %-15s x%d: %s", rule_id, n, error)
    src.close()
    dst.close()
    return counts
