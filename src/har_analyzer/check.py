"""Regression check on real data: compare dataset table counts with a local baseline.

The baseline lives in ``data/baseline.json`` (git-ignored, because it describes private data).
The first run writes it. Later runs report every table whose count dropped, e.g. after
a parser or rule change broke an extractor.
"""

import json
import logging

from .common.db import connect
from .config import Paths
from .restructure.pipeline import TABLES

log = logging.getLogger(__name__)


def current_counts(paths: Paths) -> dict[str, int]:
    conn = connect(paths.dataset_db)
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
    conn.close()
    return counts


def run(paths: Paths, update: bool = False) -> bool:
    baseline_path = paths.data / "baseline.json"
    counts = current_counts(paths)
    if update or not baseline_path.exists():
        baseline_path.write_text(json.dumps(counts, indent=2), encoding="utf-8")
        log.info("Baseline written to %s", baseline_path)
        return True
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    ok = True
    for table, count in counts.items():
        before = baseline.get(table)
        if before is None:
            continue
        # Extract errors must not grow, data tables must not shrink. Unresolved usernames
        # naturally grow with new captures, so they are only reported.
        if table == "unresolved_usernames":
            worse = False
        elif table == "extract_errors":
            worse = count > before
        else:
            worse = count < before
        if worse:
            ok = False
        if count != before:
            (log.warning if worse else log.info)("%-22s %6d -> %6d", table, before, count)
    log.info("Regression check %s", "passed" if ok else "FAILED")
    return ok
