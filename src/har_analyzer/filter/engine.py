"""Stage 2 – Filtering: frames -> labelled useful frames in ``02_filtered.sqlite``."""

import logging
from collections import Counter
from dataclasses import dataclass

from ..common.db import connect
from ..config import FILTER_VERSION, Paths
from ..frames.model import Frame
from ..frames.store import (create_frames_table, create_sightings_table, create_viewers_table,
                            insert_frames, iter_frame_rows, row_to_frame)
from .predicates import contains_entity, is_ok
from .rule import Rule
from .rules import ALL_RULES

log = logging.getLogger(__name__)

UNMATCHED = "UNMATCHED"


@dataclass(frozen=True)
class Decision:
    rule_id: str
    action: str       # keep | drop
    category: str
    reason: str


def decide(frame: Frame, rules: list[Rule] = ALL_RULES) -> Decision:
    for rule in rules:
        if rule.matches(frame):
            if not rule.enabled:
                return Decision(rule.id, "drop", rule.category.value, "rule disabled")
            if rule.action == "keep":
                if not is_ok(frame):
                    return Decision(rule.id, "drop", rule.category.value, "error response")
                if not contains_entity(frame.response):
                    return Decision(rule.id, "drop", rule.category.value, "empty payload")
            return Decision(rule.id, rule.action, rule.category.value, rule.label)
    return Decision(UNMATCHED, "drop", "", "no rule matched")


def init_db(conn) -> None:
    create_frames_table(conn, "filtered_frames",
                        "rule_id TEXT NOT NULL, category TEXT NOT NULL, filter_version INTEGER")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS filter_decisions (
            frame_id TEXT PRIMARY KEY,
            api_kind TEXT, api_name TEXT,
            rule_id TEXT, action TEXT, category TEXT, reason TEXT,
            filter_version INTEGER
        );
        CREATE INDEX IF NOT EXISTS ix_decisions_rule ON filter_decisions(rule_id, action);
        CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS doc_ids (
            api_name TEXT, doc_id TEXT, first_seen TEXT, PRIMARY KEY (api_name, doc_id)
        );
    """)
    conn.commit()


def _insert_filtered(conn, frame: Frame, decision: Decision) -> None:
    insert_frames(conn, [frame], table="filtered_frames", replace=True,
                  extra={"rule_id": decision.rule_id, "category": decision.category,
                         "filter_version": FILTER_VERSION})


def _track_doc_id(conn, frame: Frame) -> None:
    """Warn when a known GraphQL query shows up with a new persisted ``doc_id``.

    A new doc_id means Instagram deployed a new version of the query; its response shape
    may have changed, so the extractor for that rule should be verified.
    """
    if frame.api_kind != "graphql" or not frame.doc_id:
        return
    known = {r[0] for r in conn.execute("SELECT doc_id FROM doc_ids WHERE api_name = ?", (frame.api_name,))}
    if frame.doc_id in known:
        return
    if known:
        log.warning("doc_id drift: %s now uses doc_id %s (known: %s) – verify its extractor",
                    frame.api_name, frame.doc_id, ", ".join(sorted(known)))
    conn.execute("INSERT INTO doc_ids VALUES (?, ?, ?)", (frame.api_name, frame.doc_id, frame.captured_at))


def copy_sightings_and_viewers(src, dst) -> int:
    """Refresh stage-2 sightings (kept frames only) and viewers, so stage 3 reads stage 2 only.

    Done in full every run: a new capture can add sightings to frames filtered earlier.
    """
    create_sightings_table(dst)
    create_viewers_table(dst)
    kept = {r[0] for r in dst.execute("SELECT frame_id FROM filtered_frames")}
    dst.execute("DELETE FROM frame_sightings")
    rows = [tuple(r) for r in src.execute("SELECT * FROM frame_sightings") if r[0] in kept]
    dst.executemany("INSERT INTO frame_sightings VALUES (?,?,?,?)", rows)
    dst.execute("DELETE FROM viewers")
    dst.executemany("INSERT INTO viewers VALUES (?,?)", [tuple(r) for r in src.execute("SELECT * FROM viewers")])
    return len(rows)


def run(paths: Paths, rebuild: bool = False) -> Counter:
    src = connect(paths.frames_db)
    dst = connect(paths.filtered_db)
    init_db(dst)

    stored = dst.execute("SELECT value FROM meta WHERE key='filter_version'").fetchone()
    if stored and int(stored[0]) != FILTER_VERSION:
        log.info("Filter version changed (%s -> %s): rebuilding", stored[0], FILTER_VERSION)
        rebuild = True
    if rebuild:
        dst.executescript("DELETE FROM filtered_frames; DELETE FROM filter_decisions; DELETE FROM doc_ids;")

    done = {r[0] for r in dst.execute("SELECT frame_id FROM filter_decisions")}
    stats: Counter = Counter()
    for row in iter_frame_rows(src):
        if row["frame_id"] in done:
            stats["already_filtered"] += 1
            continue
        frame = row_to_frame(row)
        decision = decide(frame)
        dst.execute(
            "INSERT OR REPLACE INTO filter_decisions VALUES (?,?,?,?,?,?,?,?)",
            (frame.frame_id, frame.api_kind, frame.api_name, decision.rule_id, decision.action,
             decision.category, decision.reason, FILTER_VERSION),
        )
        stats[decision.action] += 1
        if decision.action == "keep":
            _insert_filtered(dst, frame, decision)
            _track_doc_id(dst, frame)
    dst.execute("INSERT OR REPLACE INTO meta VALUES ('filter_version', ?)", (str(FILTER_VERSION),))
    sightings = copy_sightings_and_viewers(src, dst)
    dst.commit()
    log.info("  %d sightings of kept frames", sightings)

    per_rule = dst.execute(
        "SELECT rule_id, action, reason, COUNT(*) FROM filter_decisions GROUP BY 1, 2, 3 ORDER BY 1"
    ).fetchall()
    for rule_id, action, reason, n in per_rule:
        log.info("  %-22s %-4s %4d  %s", rule_id, action, n, reason if action == "drop" else "")
    total = dst.execute("SELECT COUNT(*) FROM filtered_frames").fetchone()[0]
    log.info("Stage 2 done: %d new kept, %d new dropped, %d already filtered; %d frames in %s",
             stats["keep"], stats["drop"], stats["already_filtered"], total, paths.filtered_db)
    src.close()
    dst.close()
    return stats
