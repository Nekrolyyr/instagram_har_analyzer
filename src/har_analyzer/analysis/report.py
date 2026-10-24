"""``analyze report``: overview of the analysis database and run-to-run history."""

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


def print_comment_scores(conn) -> None:
    """Counts and score distribution per dimension for the most recently used prompt of each dimension."""
    rows = conn.execute("""
        SELECT p.dimension, p.prompt_hash, r.status, r.score, COUNT(*) AS n
          FROM prompts p JOIN comment_ratings r ON r.prompt_hash = p.prompt_hash
         WHERE p.last_used_at = (SELECT MAX(last_used_at) FROM prompts q WHERE q.dimension = p.dimension)
         GROUP BY 1, 2, 3, 4""").fetchall()
    if not rows:
        return
    total = conn.execute("SELECT COUNT(*) FROM ds.comments WHERE text IS NOT NULL").fetchone()[0]
    print(f"\nComment ratings (current prompts; {total:,} comments in the dataset)")
    for dim in ("sentiment", "relevance", "relevance_parent", "stance_parent"):
        mine = [r for r in rows if r["dimension"] == dim]
        if not mine:
            continue
        status = {st: sum(r["n"] for r in mine if r["status"] == st) for st in ("ok", "error", "skipped")}
        ok = [r for r in mine if r["status"] == "ok"]
        n_ok = sum(r["n"] for r in ok)
        mean = sum(r["score"] * r["n"] for r in ok) / n_ok if n_ok else None
        dist = {v: sum(r["n"] for r in ok if round(r["score"]) == v) for v in range(-5, 6)}
        bar = " ".join(f"{v:+d}:{dist[v]}" for v in range(-5, 6) if dist[v])   # rounded scores
        print(f"  {dim:<17} ok {status['ok']:>6,}  error {status['error']:>5,}  skipped {status['skipped']:>5,}  "
              f"mean {'-' if mean is None else f'{mean:+.2f}'}  prompt {mine[0]['prompt_hash']}")
        if bar:
            print(f"  {'':<17} {bar}")


def activation_history(conn, definition: str) -> list[dict]:
    """Whole-set metrics of every finished activation run with this seed definition, oldest first."""
    runs = conn.execute("""SELECT DISTINCT r.run_id, r.started_at, r.dataset_built_at FROM analysis_runs r
                            JOIN activation_seeds s USING (run_id)
                           WHERE r.kind = 'activation' AND r.finished_at IS NOT NULL AND s.seed_definition = ?
                           ORDER BY r.run_id""", (definition,)).fetchall()
    history = []
    for r in runs:
        metrics = dict(conn.execute("SELECT metric, value FROM activation_results WHERE run_id = ? AND seed = '*'",
                                    (r["run_id"],)).fetchall())
        history.append({"run_id": r["run_id"], "started_at": r["started_at"],
                        "dataset_built_at": r["dataset_built_at"], "metrics": metrics})
    return history


def print_activation_history(conn, definition: str) -> None:
    from .activation import METRICS

    history = activation_history(conn, definition)
    if not history:
        print(f"No activation runs for {definition}")
        return
    print(f"Activation history - {definition} ({len(history)} runs)")
    print("  " + f"{'metric':<28}" + "".join(f"{'#' + str(h['run_id']):>14}" for h in history) + f"{'change':>14}")
    for key in METRICS:
        values = [h["metrics"].get(key) for h in history]
        cells = "".join(f"{'-' if v is None else f'{v:,.4g}':>14}" for v in values)
        first, last = values[0], values[-1]
        change = f"{last - first:+,.4g}" if first is not None and last is not None and len(values) > 1 else ""
        print(f"  {key:<28}{cells}{change:>14}")
    print("  (coverage rows show how much of the change comes from newly collected follow lists)")


def run(paths: Paths, limit: int = 10, history: str | None = None, media=None, owners=None,
        all_media: bool = False) -> None:
    with store.opened(paths) as conn:
        if history == "activation":
            from .activation import resolve_seeds

            definition, _ = resolve_seeds(conn, media, owners, all_media)
            print_activation_history(conn, definition)
            return
        print_runs(conn, limit)
        print_comment_scores(conn)
