"""``analyze name-communities``: the local LLM names the communities of an ``analyze communities`` run.

The prompt shows the profiles of the members with the most similarity edges, those with a biography
first (username, full name, category, biography), and the shared features of ``community_summary``
(posts with their author and the start of the caption). Communities are named largest
first, one at a time, and every prompt lists the names given so far, so two communities do not end up
with the same name. Results go to ``community_names``; a community that already has a name is skipped
unless ``redo``.
"""

import hashlib
import json
import logging
import re

from . import config as analysis_config
from . import store
from ..config import Paths
from .comments.llm import LlamaClient, LLMError, LLMUnavailable

log = logging.getLogger(__name__)

_PREFIX = re.compile(r"^(community\s+)?name\s*:\s*", re.IGNORECASE)
_NAME = re.compile(r"(?:^|\s)\**name\**\s*:\**[ \t]*([^\n]*)", re.IGNORECASE)
_QUOTES = "\"'`*“”‘’«»"


def latest_run(conn) -> int | None:
    row = conn.execute("SELECT MAX(run_id) FROM analysis_runs WHERE kind = 'communities' "
                       "AND finished_at IS NOT NULL AND run_id IN (SELECT run_id FROM community_summary)").fetchone()
    return row[0]


def _clip(text: str | None, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def member_lines(conn, run_id: int, community_id: int, n: int, max_bio: int) -> list[str]:
    """``username | name | category | biography`` of the ``n`` members with the most similarity edges
    (absorbed leaves last, members with a biography first: most of the best connected accounts have none)."""
    rows = conn.execute("""SELECT u.username, u.full_name, u.category, u.biography
                             FROM community_membership m JOIN ds.users u ON u.user_id = m.user_id
                            WHERE m.run_id = ? AND m.community_id = ?
                            ORDER BY m.absorbed_via IS NOT NULL, COALESCE(TRIM(u.biography), '') = '',
                                     m.degree DESC, m.user_id LIMIT ?""",
                         (run_id, community_id, n)).fetchall()
    return [" | ".join([f"@{r[0]}" if r[0] else "?", _clip(r[1], 60) or "-", _clip(r[2], 40) or "-",
                        _clip(r[3], max_bio) or "-"]) for r in rows]


def describe_features(conn, features: list[str]) -> list[str]:
    """``post CODE`` (communities.FEATURE_LABELS) -> ``post by @owner: "caption…"``; other features unchanged."""
    out = []
    for f in features:
        row = conn.execute("""SELECT u.username, m.caption FROM ds.media m LEFT JOIN ds.users u ON u.user_id = m.owner_id
                               WHERE m.code = ?""", (f[5:],)).fetchone() if f.startswith("post ") else None
        if row:
            caption = _clip(row[1], 80)
            f = f"post by @{row[0] or '?'}" + (f': "{caption}"' if caption else "")
        out.append(f)
    return out


def render(cfg: dict, members: list[str], features: list[str], taken: list[str]) -> str:
    naming = cfg["communities"]["naming"]
    prompt = naming["template"].format(
        subject=cfg["comments"]["subject"], members="\n".join(members) or "-",
        features="; ".join(features) or "-",
        taken=naming["taken"].format(names="; ".join(taken[-naming["max_taken"]:])) if taken else "")
    return cfg["llm"].get("prompt_format", "{prompt}").replace("{prompt}", prompt)


def parse(answer: str, max_chars: int) -> str | None:
    """The name in the model's answer: what follows the last "Name:" (else the first non-empty line),
    without quotes, markup and full stop."""
    marked = _NAME.findall(answer)
    line = marked[-1] if marked else next((ln for ln in answer.splitlines() if ln.strip()), "")
    name = _PREFIX.sub("", line.strip().lstrip("#-• ").strip()).strip(_QUOTES).strip().rstrip(".").strip(_QUOTES)
    name = " ".join(name.split())
    if len(name) > max_chars:
        name = name[:max_chars].rsplit(" ", 1)[0].rstrip(",;:-–")
    return name if re.search(r"\w", name) else None


def prompt_hash(cfg: dict) -> str:
    naming = cfg["communities"]["naming"]
    payload = {"naming": naming, "subject": cfg["comments"]["subject"],
               "model_label": cfg["llm"].get("model_label"), "prompt_format": cfg["llm"].get("prompt_format")}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def run(paths: Paths, run_id: int | None = None, redo: bool = False, dry: bool = False,
        client: LlamaClient | None = None) -> dict:
    cfg = analysis_config.load(paths.root)
    naming = cfg["communities"]["naming"]
    with store.opened(paths) as conn:
        run_id = run_id or latest_run(conn)
        if run_id is None:
            raise SystemExit("no communities run found – run 'har-analyzer analyze communities' first")
        summaries = conn.execute("SELECT community_id, size, top_features FROM community_summary WHERE run_id = ? "
                                 "ORDER BY size DESC, community_id", (run_id,)).fetchall()
        if not summaries:
            raise SystemExit(f"run #{run_id} has no communities")
        done = dict(conn.execute("SELECT community_id, name FROM community_names "
                                 "WHERE run_id = ? AND status = 'ok'", (run_id,)).fetchall())
        if redo:
            done = {}
        taken = [done[s[0]] for s in summaries if s[0] in done]
        todo = [s for s in summaries if s[0] not in done]

        if dry:
            for cid, size, features in todo[:3]:
                members = member_lines(conn, run_id, cid, naming["members"], naming["max_bio_chars"])
                print(f"--- community #{cid} ({size} members)\n"
                      f"{render(cfg, members, describe_features(conn, json.loads(features or '[]')), taken)}\n")
            print(f"{len(todo)} of {len(summaries)} communities of run #{run_id} would be named")
            return {"run_id": run_id, "todo": len(todo)}

        client = client or LlamaClient({**cfg["llm"], "n_predict": naming["n_predict"], "grammar": ""})
        try:
            client.health()
        except LLMUnavailable as exc:
            raise SystemExit(f"{exc} – start llama-server first (see analysis.toml)") from None
        phash, model = prompt_hash(cfg), cfg["llm"].get("model_label")
        named, errors = 0, 0
        for cid, size, features in todo:
            members = member_lines(conn, run_id, cid, naming["members"], naming["max_bio_chars"])
            prompt = render(cfg, members, describe_features(conn, json.loads(features or "[]")), taken)
            try:
                raw = client.complete(prompt)
            except LLMError as exc:
                raw = f"error: {exc}"
                name = None
            else:
                name = parse(raw, naming["max_name_chars"])
            if name and name.lower() in {t.lower() for t in taken}:
                name = f"{name} ({cid})"          # the model repeated a name despite the list
            conn.execute("INSERT OR REPLACE INTO community_names VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         (run_id, cid, name, "ok" if name else "error", raw, phash, model, store.now()))
            conn.commit()
            if name:
                taken.append(name)
                named += 1
                print(f"  #{cid:<3} {size:>5} users  {name}")
            else:
                errors += 1
                log.warning("community #%d: no name in the answer %r", cid, raw[:200])
        print(f"Run #{run_id}: {named} communities named, {errors} without a name, "
              f"{len(summaries) - len(todo)} named before")
        return {"run_id": run_id, "named": named, "errors": errors, "skipped": len(summaries) - len(todo)}


def names(conn, run_id: int) -> dict[int, str]:
    """community_id -> name of a run (only usable answers)."""
    return dict(conn.execute("SELECT community_id, name FROM community_names "
                             "WHERE run_id = ? AND status = 'ok' AND name IS NOT NULL", (run_id,)).fetchall())
