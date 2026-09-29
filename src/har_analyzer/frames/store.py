"""Persistence of frames in SQLite (shared by the stage 1 and stage 2 databases)."""

import json
import sqlite3
from typing import Iterable, Iterator

from ..common.jsonutil import compress, decompress, dumps
from .model import Frame

FRAME_COLUMNS_SQL = """
    frame_id TEXT PRIMARY KEY,
    api_kind TEXT NOT NULL,
    api_name TEXT NOT NULL,
    doc_id TEXT,
    method TEXT,
    host TEXT,
    path TEXT,
    path_template TEXT,
    target_id TEXT,
    query_params TEXT,
    variables TEXT,
    cursor TEXT,
    status INTEGER,
    mime_type TEXT,
    response BLOB,
    response_size INTEGER,
    viewer_id TEXT,
    captured_at TEXT,
    source_file TEXT,
    source_entry_index INTEGER,
    ingest_version INTEGER
"""


def create_frames_table(conn: sqlite3.Connection, table: str = "frames", extra_columns: str = "") -> None:
    extra = f",\n{extra_columns}" if extra_columns else ""
    conn.executescript(f"""
        CREATE TABLE IF NOT EXISTS {table} ({FRAME_COLUMNS_SQL}{extra});
        CREATE INDEX IF NOT EXISTS ix_{table}_api ON {table}(api_kind, api_name);
        CREATE INDEX IF NOT EXISTS ix_{table}_target ON {table}(target_id);
        CREATE INDEX IF NOT EXISTS ix_{table}_captured ON {table}(captured_at);
    """)


def create_sightings_table(conn: sqlite3.Connection) -> None:
    """Every time a frame's content was seen – duplicates included (frames stay de-duplicated)."""
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS frame_sightings (
            frame_id TEXT NOT NULL,
            source_file TEXT NOT NULL,
            source_entry_index INTEGER NOT NULL,
            captured_at TEXT,
            PRIMARY KEY (frame_id, source_file, source_entry_index)
        );
        CREATE INDEX IF NOT EXISTS ix_sightings_captured ON frame_sightings(captured_at);
    """)


def create_viewers_table(conn: sqlite3.Connection) -> None:
    """Logged-in user(s) of the captures: id and username, used only for exclusion."""
    conn.execute("CREATE TABLE IF NOT EXISTS viewers (viewer_id TEXT PRIMARY KEY, username TEXT)")


def frame_to_row(frame: Frame) -> tuple:
    return (
        frame.frame_id, frame.api_kind, frame.api_name, frame.doc_id, frame.method, frame.host,
        frame.path, frame.path_template, frame.target_id, dumps(frame.query_params),
        dumps(frame.variables), frame.cursor, frame.status, frame.mime_type,
        compress(frame.response), frame.response_size, frame.viewer_id, frame.captured_at,
        frame.source_file, frame.source_entry_index, frame.ingest_version,
    )


def row_to_frame(row: sqlite3.Row) -> Frame:
    return Frame(
        frame_id=row["frame_id"], api_kind=row["api_kind"], api_name=row["api_name"],
        doc_id=row["doc_id"], method=row["method"], host=row["host"], path=row["path"],
        path_template=row["path_template"], target_id=row["target_id"],
        query_params=json.loads(row["query_params"] or "{}"),
        variables=json.loads(row["variables"] or "{}"), cursor=row["cursor"],
        status=row["status"], mime_type=row["mime_type"], response=decompress(row["response"]),
        response_size=row["response_size"], viewer_id=row["viewer_id"],
        captured_at=row["captured_at"], source_file=row["source_file"],
        source_entry_index=row["source_entry_index"], ingest_version=row["ingest_version"],
    )


def insert_frames(conn: sqlite3.Connection, frames: Iterable[Frame], table: str = "frames",
                  extra: dict | None = None, replace: bool = False) -> int:
    """Insert frames (plus constant ``extra`` columns). Returns the number of new rows."""
    extra = extra or {}
    columns = Frame.COLUMNS + tuple(extra)
    placeholders = ",".join("?" * len(columns))
    verb = "INSERT OR REPLACE" if replace else "INSERT OR IGNORE"
    before = conn.total_changes
    conn.executemany(
        f"{verb} INTO {table} ({','.join(columns)}) VALUES ({placeholders})",
        (frame_to_row(f) + tuple(extra.values()) for f in frames),
    )
    return conn.total_changes - before


def iter_frame_rows(conn: sqlite3.Connection, table: str = "frames", where: str = "",
                    params: tuple = ()) -> Iterator[sqlite3.Row]:
    sql = f"SELECT * FROM {table}"
    if where:
        sql += f" WHERE {where}"
    sql += " ORDER BY captured_at, source_file, source_entry_index"
    yield from conn.execute(sql, params)
