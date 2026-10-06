"""``analyze report``: overview of the analysis database."""

import json

from ..config import Paths
from . import store


def print_runs(conn, limit: int = 10) -> None:
    rows = conn.execute("SELECT run_id, kind, started_at, finished_at, summary FROM analysis_runs "
                        "ORDER BY run_id DESC LIMIT ?", (limit,)).fetchall()
    print(f"Last {len(rows)} analysis runs")
    for r in rows:
        summary = json.loads(r["summary"]) if r["summary"] else {}
        state = "" if r["finished_at"] else "  (not finished)"
        short = ", ".join(f"{k}={v}" for k, v in summary.items() if not isinstance(v, (dict, list)))
        print(f"  #{r['run_id']:<4} {r['kind']:<12} {r['started_at']}{state}  {short}")


def run(paths: Paths, limit: int = 10) -> None:
    with store.opened(paths) as conn:
        print_runs(conn, limit)
