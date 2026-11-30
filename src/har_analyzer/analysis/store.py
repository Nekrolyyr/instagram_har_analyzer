"""``data/04_analysis.sqlite``: results of the analyses, with the dataset attached read-only as ``ds``."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from importlib import resources

from ..config import Paths


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(paths: Paths) -> sqlite3.Connection:
    if not paths.dataset_db.exists():
        raise SystemExit(f"{paths.dataset_db} not found – run 'har-analyzer ingest' first")
    paths.analysis_db.parent.mkdir(parents=True, exist_ok=True)
    # URI mode so the dataset can be attached read-only.
    conn = sqlite3.connect(paths.analysis_db.resolve().as_uri(), uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(resources.files("har_analyzer.analysis").joinpath("schema.sql").read_text(encoding="utf-8"))
    _add_columns(conn)
    conn.execute("ATTACH DATABASE ? AS ds", (paths.dataset_db.resolve().as_uri() + "?mode=ro",))
    return conn


# Columns added after a table was first created: CREATE TABLE IF NOT EXISTS leaves older databases without them.
ADDED_COLUMNS = {
    "community_membership": {"absorbed_via": "TEXT"},
    "community_summary": {"n_absorbed": "INTEGER"},
}


def _add_columns(conn: sqlite3.Connection) -> None:
    for table, columns in ADDED_COLUMNS.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, kind in columns.items():
            if name not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
    conn.commit()


def build_info(conn: sqlite3.Connection) -> dict[str, str]:
    return dict(conn.execute("SELECT key, value FROM ds.build_info").fetchall())


def start_run(conn: sqlite3.Connection, kind: str, params: dict) -> int:
    info = build_info(conn)
    cur = conn.execute(
        "INSERT INTO analysis_runs (kind, started_at, params, dataset_built_at, whitelist_sha256) "
        "VALUES (?, ?, ?, ?, ?)",
        (kind, now(), json.dumps(params, ensure_ascii=False, default=str), info.get("built_at"),
         info.get("whitelist_sha256")))
    conn.commit()
    return cur.lastrowid


def finish_run(conn: sqlite3.Connection, run_id: int, summary: dict) -> None:
    conn.execute("UPDATE analysis_runs SET finished_at = ?, summary = ? WHERE run_id = ?",
                 (now(), json.dumps(summary, ensure_ascii=False, default=str), run_id))
    conn.commit()


@contextmanager
def opened(paths: Paths):
    conn = connect(paths)
    try:
        yield conn
    finally:
        conn.close()


def placeholders(values) -> str:
    return ",".join("?" * len(values))


def resolve_media(conn: sqlite3.Connection, refs: list[str]) -> list[str]:
    """Shortcodes, post URLs or media_pks -> media_pks. Unknown references stop with an error."""
    pks, unknown = [], []
    for ref in refs:
        ref = ref.strip().rstrip("/")
        if "/" in ref:                                # https://www.instagram.com/p/CODE/
            ref = ref.rsplit("/", 1)[-1]
        row = conn.execute("SELECT media_pk FROM ds.media WHERE code = ? OR media_pk = ?", (ref, ref)).fetchone()
        if row:
            pks.append(row[0])
        else:
            unknown.append(ref)
    if unknown:
        raise SystemExit(f"media not in the dataset: {', '.join(unknown)}")
    return list(dict.fromkeys(pks))


def resolve_owners(conn: sqlite3.Connection, usernames: list[str]) -> list[str]:
    ids, unknown = [], []
    for name in usernames:
        name = name.strip().lstrip("@").lower()
        row = conn.execute("SELECT user_id FROM ds.users WHERE lower(username) = ?", (name,)).fetchone()
        if row:
            ids.append(row[0])
        else:
            unknown.append(name)
    if unknown:
        raise SystemExit(f"users not in the dataset: {', '.join(unknown)}")
    return list(dict.fromkeys(ids))


def media_of_owners(conn: sqlite3.Connection, owner_ids: list[str]) -> list[str]:
    """Media owned or co-authored by the given users."""
    marks = placeholders(owner_ids)
    return [r[0] for r in conn.execute(
        f"SELECT media_pk FROM ds.media WHERE owner_id IN ({marks}) "
        f"UNION SELECT media_pk FROM ds.media_authors WHERE user_id IN ({marks}) ORDER BY 1",
        owner_ids + owner_ids)]
