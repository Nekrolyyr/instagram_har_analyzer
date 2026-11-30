"""The ``.netview`` file: one SQLite database for the viewer (read in the browser with sql.js).

Hot data (one value per node or edge) are little-endian typed-array BLOBs in ``arrays`` and become
``Float32Array`` / ``Uint32Array`` without parsing. Detail data stay in normal tables and are queried
when a node is selected. Times in arrays are float32 seconds since ``meta.t0``; +Infinity = never.
"""

import json
import sqlite3
from pathlib import Path

import numpy as np

from . import SCHEMA_VERSION

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE arrays (name TEXT PRIMARY KEY, dtype TEXT NOT NULL, item_size INTEGER NOT NULL,
                     length INTEGER NOT NULL, data BLOB NOT NULL);
CREATE TABLE nodes (
    idx INTEGER PRIMARY KEY, user_id TEXT, username TEXT, full_name TEXT, biography TEXT,
    is_verified INTEGER, is_private INTEGER, follower_count INTEGER, following_count INTEGER,
    media_count INTEGER, profile_fetched INTEGER, community_id INTEGER, flags INTEGER,
    absorbed_count INTEGER, degree INTEGER, t_act INTEGER, t_kind INTEGER,
    sentiment_mean REAL, sentiment_n INTEGER
);
CREATE INDEX ix_nodes_username ON nodes(username);
CREATE TABLE absorbed (host_idx INTEGER, user_id TEXT, username TEXT, link_types INTEGER,
                       direction INTEGER, t_act INTEGER, t_kind INTEGER);
CREATE INDEX ix_absorbed_host ON absorbed(host_idx);
CREATE TABLE communities (
    id INTEGER PRIMARY KEY, source_id INTEGER, label TEXT, colour TEXT, is_source INTEGER,
    size INTEGER, size_with_absorbed INTEGER, cx REAL, cy REAL, cz REAL, radius REAL,
    sphere_radius REAL, ellipsoid BLOB, splats BLOB, mean_sentiment REAL, n_rated INTEGER,
    top_users TEXT, top_features TEXT,
    name TEXT                                   -- given by the LLM (NULL: the viewer names it itself)
);
CREATE TABLE community_sentiment (src INTEGER, dst INTEGER, mean REAL, n INTEGER, std REAL,
                                  PRIMARY KEY (src, dst));
CREATE TABLE community_overlap (a INTEGER, b INTEGER, overlap REAL, cross_weight REAL, jaccard REAL,
                                PRIMARY KEY (a, b));
CREATE TABLE media (
    media_pk TEXT PRIMARY KEY, code TEXT, owner_idx INTEGER, owner_username TEXT, kind TEXT,
    taken_at INTEGER, caption TEXT, like_count INTEGER, comment_count INTEGER, mean_sentiment REAL,
    n_rated INTEGER, thumbnail BLOB
);
CREATE TABLE media_files (media_pk TEXT, position INTEGER, kind TEXT, file TEXT, audio TEXT,
                          PRIMARY KEY (media_pk, position));
CREATE TABLE media_reach (
    media_pk TEXT PRIMARY KEY, direct_idx BLOB, direct_t BLOB, hop_idx BLOB, hop_t BLOB,
    direct_count INTEGER, hop_count INTEGER, absorbed_reached INTEGER
);
CREATE TABLE comments (
    comment_pk TEXT PRIMARY KEY, user_id TEXT, user_idx INTEGER, media_pk TEXT, parent_comment_pk TEXT,
    created_at INTEGER, text TEXT, sentiment REAL, relevance REAL
);
CREATE INDEX ix_comments_user ON comments(user_idx);
CREATE INDEX ix_comments_media ON comments(media_pk);
CREATE TABLE timeline (day TEXT PRIMARY KEY, exact INTEGER, derived INTEGER);
"""

DTYPES = {"f4": ("f32", 4), "u4": ("u32", 4), "u2": ("u16", 2), "u1": ("u8", 1)}


def blob(values, dtype: str) -> bytes:
    return np.ascontiguousarray(np.asarray(values), dtype=f"<{dtype}").tobytes()


class BundleWriter:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.tmp = path.with_suffix(path.suffix + ".tmp")
        self.tmp.unlink(missing_ok=True)
        self.conn = sqlite3.connect(self.tmp)
        # sql.js reads the whole file into memory: no WAL, compact pages.
        self.conn.execute("PRAGMA journal_mode=OFF")
        self.conn.execute("PRAGMA page_size=8192")
        self.conn.executescript(SCHEMA)

    def meta(self, **values) -> None:
        self.conn.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)",
                              [(k, v if isinstance(v, str) else json.dumps(v)) for k, v in values.items()])

    def array(self, name: str, values, dtype: str, item_size: int = 1) -> None:
        data = np.ascontiguousarray(np.asarray(values), dtype=f"<{dtype}")
        label, _ = DTYPES[dtype]
        self.conn.execute("INSERT INTO arrays VALUES (?, ?, ?, ?, ?)",
                          (name, label, item_size, data.size // item_size, data.tobytes()))

    def rows(self, table: str, rows) -> None:
        rows = list(rows)
        if rows:
            marks = ",".join("?" * len(rows[0]))
            self.conn.executemany(f"INSERT INTO {table} VALUES ({marks})", rows)

    def close(self) -> Path:
        self.conn.commit()
        self.conn.execute("VACUUM")
        self.conn.close()
        self.tmp.replace(self.path)
        return self.path


def read_previous(path: Path) -> tuple[dict[str, np.ndarray], dict[str, tuple[str, set[str]]]]:
    """Positions by user_id and (colour, member user_ids) per community of an earlier bundle."""
    conn = sqlite3.connect(path)
    try:
        (data,) = conn.execute("SELECT data FROM arrays WHERE name = 'position'").fetchone()
        pos = np.frombuffer(data, dtype="<f4").reshape(-1, 3)
        positions, members = {}, {}
        colours = dict(conn.execute("SELECT id, colour FROM communities"))
        for idx, user_id, cid in conn.execute("SELECT idx, user_id, community_id FROM nodes"):
            positions[user_id] = pos[idx].astype(np.float64)
            if cid is not None and cid in colours:
                members.setdefault(cid, (colours[cid], set()))[1].add(user_id)
        return positions, members
    finally:
        conn.close()
