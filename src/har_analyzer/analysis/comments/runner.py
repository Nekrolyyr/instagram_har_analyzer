"""``analyze comments``: rate every comment with the local LLM, one prompt per dimension.

The sentiment is not one prompt but three steps (rules, base sentiment, target; see sentiment.py).

Results are keyed by (comment, dimension, prompt hash). A re-run only sends what is missing for the
current prompts, so a run can be interrupted at any time; editing a prompt re-rates exactly the
comments rated with the old one.
"""

import json
import logging
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass

from ...config import Paths
from ...restructure import whitelist
from .. import config as analysis_config
from .. import store
from . import prompts, sentiment
from .llm import LlamaClient, LLMError, LLMUnavailable

log = logging.getLogger(__name__)

SELECT_SQL = """
SELECT c.comment_pk, c.media_pk, c.text, c.parent_comment_pk, p.text AS parent_text,
       m.caption, u.username AS poster, u.full_name AS poster_name
  FROM ds.comments c
  JOIN ds.media m ON m.media_pk = c.media_pk
  LEFT JOIN ds.users u ON u.user_id = m.owner_id
  LEFT JOIN ds.comments p ON p.comment_pk = c.parent_comment_pk
 WHERE c.text IS NOT NULL {where}
 ORDER BY c.media_pk, c.created_at, c.comment_pk
"""


@dataclass
class Task:
    row: dict
    dimension: str
    prompt_hash: str
    prompt: str | None          # None = skipped without asking the model
    skip_reason: str = ""
    labels: dict | None = None  # answer words -> score (label scoring)
    job: sentiment.Job | None = None  # sentiment: rule outcome and step prompts (prompt = all of them)


def select_comments(conn, media_pks: list[str] | None, limit: int | None) -> list[dict]:
    where, params = "", []
    if media_pks is not None:
        where = f"AND c.media_pk IN ({store.placeholders(media_pks)})"
        params = media_pks
    rows = [dict(r) for r in conn.execute(SELECT_SQL.format(where=where), params)]
    return rows[:limit] if limit else rows


def current_prompts(cfg: dict) -> dict[str, tuple[str, str]]:
    """dimension -> (template, hash) for the configured dimensions."""
    out = {}
    subject = cfg["comments"]["subject"]
    steps = sentiment.Spec.from_config(cfg)
    out["sentiment"] = (steps.describe(), prompts.prompt_hash("sentiment", steps.describe(), subject, cfg["llm"],
                                                              steps.hash_extra()))
    for dim in prompts.DIMENSIONS:
        if dim == "sentiment":
            continue
        spec = cfg["comments"]["prompts"].get(dim)
        if not spec or not spec.get("template") or spec.get("enabled") is False:
            continue
        prompts.check_template(dim, spec["template"])
        out[dim] = (spec["template"],
                    prompts.prompt_hash(dim, spec["template"], subject, cfg["llm"], spec.get("labels")))
    return out


def prompt_labels(cfg: dict) -> dict[str, dict | None]:
    """Per dimension the settings besides the template that are hashed (answer words; sentiment rules)."""
    out = {dim: (spec or {}).get("labels") for dim, spec in cfg["comments"]["prompts"].items()}
    out["sentiment"] = sentiment.Spec.from_config(cfg).hash_extra()
    return out


def build_tasks(rows: list[dict], cfg: dict, active: dict[str, tuple[str, str]], done: set[tuple]) -> list[Task]:
    subject, llm = cfg["comments"]["subject"], cfg["llm"]
    skip_empty = cfg["comments"]["skip_without_letters"]
    labels = prompt_labels(cfg)
    spec = sentiment.Spec.from_config(cfg)
    tasks = []
    for row in rows:
        for dim, (template, phash) in active.items():
            if (row["comment_pk"], dim, phash) in done:
                continue
            if dim == "sentiment":
                job = sentiment.build_job(row, spec, llm)
                every = "\n\n".join([*job.base_prompts, job.target_prompt]) if job.asks_model else None
                tasks.append(Task(row, dim, phash, every, job=job))
                continue
            if dim in prompts.PARENT_DIMENSIONS and not row["parent_comment_pk"]:
                continue                                  # top-level comment: no parent to compare with
            if skip_empty and not prompts.has_letters(row["text"]):
                tasks.append(Task(row, dim, phash, None, "no letters"))
            elif dim in prompts.PARENT_DIMENSIONS and not row["parent_text"]:
                tasks.append(Task(row, dim, phash, None, "parent comment not captured"))
            else:
                tasks.append(Task(row, dim, phash, prompts.render(template, row, subject, llm),
                                  labels=labels.get(dim)))
    return tasks


def _done(conn, active: dict, redo: bool, retry_errors: bool) -> set[tuple]:
    if redo:
        return set()
    hashes = [h for _, h in active.values()]
    if not hashes:
        return set()
    status_filter = "AND status != 'error'" if retry_errors else ""
    return {(r[0], r[1], r[2]) for r in conn.execute(
        f"SELECT comment_pk, dimension, prompt_hash FROM comment_ratings "
        f"WHERE prompt_hash IN ({store.placeholders(hashes)}) {status_filter}", hashes)}


def _register_prompts(conn, active: dict, cfg: dict) -> None:
    now = store.now()
    labels = prompt_labels(cfg)
    for dim, (template, phash) in active.items():
        settings = json.dumps({**{k: cfg["llm"].get(k) for k in prompts.HASHED_LLM_KEYS},
                               "labels": labels.get(dim)}, ensure_ascii=False)
        conn.execute("INSERT OR IGNORE INTO prompts VALUES (?, ?, ?, ?, ?, ?)",
                     (phash, dim, template, settings, now, now))
        conn.execute("UPDATE prompts SET last_used_at = ? WHERE prompt_hash = ?", (now, phash))
    conn.commit()


def _rate(client: LlamaClient, task: Task, llm: dict,
          spec: sentiment.Spec) -> tuple[Task, float | None, str, str, int]:
    start = time.perf_counter()
    elapsed = lambda: int((time.perf_counter() - start) * 1000)  # noqa: E731
    if task.job is not None:
        score, status, raw = sentiment.rate(client, task.job, spec, llm)
        return task, score, status, raw, elapsed()
    try:
        if task.labels:
            probs = client.first_token_probs(task.prompt, llm["n_probs"])
            score, mass = prompts.label_score(probs, task.labels)
            top = dict(sorted(probs.items(), key=lambda kv: -kv[1])[:8])
            raw = json.dumps({"label_mass": round(mass, 4),
                              "top": {k: round(v, 4) for k, v in top.items()}}, ensure_ascii=False)
            ok = score is not None and mass >= llm["min_number_mass"]
            return task, score if ok else None, "ok" if ok else "error", raw, elapsed()
        if llm.get("scoring") == "expected":
            probs = client.first_token_probs(task.prompt, llm["n_probs"])
            after_sign = {sign: client.first_token_probs(task.prompt + token, llm["n_probs"])
                          for sign, (token, p) in prompts.sign_tokens(probs).items() if p >= 0.01}
            score, mass = prompts.expected_score(probs, after_sign)
            top = dict(sorted(probs.items(), key=lambda kv: -kv[1])[:8])
            raw = json.dumps({"number_mass": round(mass, 4),
                              "top": {k: round(v, 4) for k, v in top.items()}}, ensure_ascii=False)
            ok = score is not None and mass >= llm["min_number_mass"]
            return task, score if ok else None, "ok" if ok else "error", raw, elapsed()
        output = client.complete(task.prompt)
    except LLMError as exc:
        return task, None, "error", str(exc), elapsed()
    score = prompts.parse_score(output)
    return task, score, "ok" if score is not None else "error", output, elapsed()


def _store(conn, run_id: int, task: Task, score, status: str, raw: str, elapsed: int | None) -> None:
    conn.execute("INSERT OR REPLACE INTO comment_ratings VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (task.row["comment_pk"], task.dimension, task.prompt_hash, score, status, raw, elapsed, run_id))


def dry_run(rows: list[dict], cfg: dict, active: dict, n: int = 5) -> None:
    shown = 0
    for task in build_tasks(rows, cfg, active, set()):
        if task.prompt is None:
            continue
        print(f"--- {task.dimension} | comment {task.row['comment_pk']} | prompt {task.prompt_hash}")
        print(task.prompt)
        shown += 1
        if shown >= n:
            break
    if not shown:
        print("No comments to rate.")


def run(paths: Paths, media: list[str] | None = None, owners: list[str] | None = None, limit: int | None = None,
        redo: bool = False, retry_errors: bool = False, dry: bool = False, client: LlamaClient | None = None) -> dict:
    cfg = analysis_config.load(paths.root)
    active = current_prompts(cfg)
    with store.opened(paths) as conn:
        media_pks = None
        if media:
            media_pks = store.resolve_media(conn, media)
        elif owners:
            media_pks = store.media_of_owners(conn, store.resolve_owners(conn, owners))
        rows = select_comments(conn, media_pks, limit)
        spec = sentiment.Spec.from_config(cfg)
        sentiment.attach_tagged(conn, rows, set(whitelist.load(paths.whitelist) or ()), spec.rules)
        if dry:
            dry_run(rows, cfg, active)
            return {}

        tasks = build_tasks(rows, cfg, active, _done(conn, active, redo, retry_errors))
        to_ask = sum(1 for t in tasks if t.prompt is not None)
        log.info("%d comments selected, %d ratings missing (%d for the model, %d by rule or skipped)",
                 len(rows), len(tasks), to_ask, len(tasks) - to_ask)
        client = client or LlamaClient(cfg["llm"])
        if to_ask:
            try:
                client.health()
            except LLMUnavailable as exc:
                raise SystemExit(f"{exc}\nStart it first, e.g.: llama-server -m bloomz-1b7-q8_0.gguf -c 2048 "
                                 f"--parallel {cfg['llm']['parallel']} --port 8080") from None

        _register_prompts(conn, active, cfg)
        run_id = store.start_run(conn, "comments", {"llm": cfg["llm"], "subject": cfg["comments"]["subject"],
                                                    "prompts": {d: h for d, (_, h) in active.items()},
                                                    "media": media, "owners": owners, "limit": limit,
                                                    "redo": redo})
        counts = {"ok": 0, "error": 0, "skipped": 0, "rule": 0}
        for task in (t for t in tasks if t.prompt is None):
            if task.job is not None:                          # sentiment step 0: a rule scored or skipped it
                _, score, status, raw, _ = _rate(client, task, cfg["llm"], spec)
                _store(conn, run_id, task, score, status, raw, None)
                counts[status] += 1
                counts["rule"] += status == "ok"
            else:
                _store(conn, run_id, task, None, "skipped", task.skip_reason, None)
                counts["skipped"] += 1
        conn.commit()

        batch = cfg["comments"]["batch_size"]
        started, finished, interrupted = time.perf_counter(), 0, False
        queue = iter(t for t in tasks if t.prompt is not None)
        workers = max(1, cfg["llm"]["parallel"])
        try:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                pending = {pool.submit(_rate, client, t, cfg["llm"], spec)
                           for _, t in zip(range(workers * 2), queue)}
                while pending:
                    completed, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for future in completed:
                        task, score, status, raw, elapsed = future.result()
                        _store(conn, run_id, task, score, status, raw, elapsed)
                        counts[status] += 1
                        finished += 1
                        nxt = next(queue, None)
                        if nxt is not None:
                            pending.add(pool.submit(_rate, client, nxt, cfg["llm"], spec))
                        if finished % batch == 0:
                            conn.commit()
                        if finished % 100 == 0:
                            rate = finished / (time.perf_counter() - started)
                            log.info("%d / %d rated (%.1f/s, about %.0f min left; %d errors)", finished, to_ask,
                                     rate, (to_ask - finished) / rate / 60, counts["error"])
        except LLMUnavailable as exc:
            interrupted = True
            log.error("Stopped: %s – the next run continues where this one ended", exc)
        except KeyboardInterrupt:
            interrupted = True
            log.warning("Interrupted – %d ratings saved; the next run continues where this one ended", finished)
        finally:
            conn.commit()
            summary = {**counts, "comments": len(rows), "interrupted": interrupted}
            store.finish_run(conn, run_id, summary)
        log.info("Comment rating run #%d: %d ok (%d sentiment scores by rule), %d errors, %d skipped%s", run_id,
                 counts["ok"], counts["rule"], counts["error"], counts["skipped"],
                 " (interrupted)" if interrupted else "")
        return {"run_id": run_id, **summary}
