"""Report of calls no rule matched, used to discover new endpoints and extend the ruleset."""

import json
from collections import defaultdict

from ..common.db import connect
from ..common.jsonutil import key_tree
from ..config import Paths
from ..frames.store import iter_frame_rows, row_to_frame
from .engine import UNMATCHED, decide


def unknown_calls(paths: Paths) -> dict[str, dict]:
    conn = connect(paths.frames_db)
    found: dict[str, dict] = defaultdict(lambda: {"count": 0, "api_kind": "", "sample": None})
    for row in iter_frame_rows(conn):
        frame = row_to_frame(row)
        if decide(frame).rule_id != UNMATCHED:
            continue
        item = found[frame.api_name]
        item["count"] += 1
        item["api_kind"] = frame.api_kind
        if item["sample"] is None:
            item["sample"] = {"path": frame.path, "variables": frame.variables,
                              "response_keys": key_tree(frame.response)}
    conn.close()
    return dict(sorted(found.items(), key=lambda kv: -kv[1]["count"]))


def print_unknown(paths: Paths, samples: bool = False) -> None:
    unknown = unknown_calls(paths)
    if not unknown:
        print("All ingested calls are covered by a keep or drop rule.")
        return
    print(f"{len(unknown)} api names without a rule:")
    for name, item in unknown.items():
        print(f"  {item['count']:4d}  {item['api_kind']:<12} {name}")
        if samples:
            print("        " + json.dumps(item["sample"], ensure_ascii=False)[:1500])


def print_summary(paths: Paths) -> None:
    conn = connect(paths.filtered_db)
    rows = conn.execute("""
        SELECT rule_id, action, api_name, COUNT(*) FROM filter_decisions
        GROUP BY 1, 2, 3 ORDER BY action DESC, rule_id, 4 DESC""").fetchall()
    current = None
    for rule_id, action, api_name, n in rows:
        if (rule_id, action) != current:
            current = (rule_id, action)
            print(f"{action.upper():4} {rule_id}")
        print(f"       {n:4d}  {api_name}")
    conn.close()
