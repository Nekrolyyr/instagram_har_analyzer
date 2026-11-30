"""Sentiment towards the GSF in three steps (``[comments.sentiment]``, ANALYSIS_PLAN.md §5.8).

0. Rules (rules.py): emoji-only and @mention-only comments get a score without the model.
1. Base sentiment: five questions about the comment, each answered 1 / 0 / -1 (probability-weighted),
   summed to -5 … 5. They ask about the comment, not about the flotilla.
2. Target: whom the comment is about or said to – the flotilla, politicians, Israel, another outside
   group or another group on the flotilla's side – with the bios of the tagged accounts. For the
   targets set to flip, the sign of the base sentiment is reversed: hostility towards Israel or
   towards politicians who do nothing is support for the flotilla. With ``flip_mode = "soft"`` the
   base is multiplied by P(keep) - P(flip) over the target answers, so an unsure target pulls the
   score towards 0 instead of to the opposite sign.

A single question ("attitude towards the flotilla?") mixed the two up: comments attacking Israel came
out hostile, and the model did not see that "@auswaertigesamt …" speaks to the German foreign office.
"""

import json
from dataclasses import dataclass

from .. import store
from . import prompts, rules
from .llm import LlamaClient, LLMError

TARGETS = (("A", "gsf"), ("B", "politicians"), ("C", "israel"), ("D", "outside"), ("E", "support"))
MAX_TAGGED = 6
MAX_BIO_CHARS = 160


@dataclass
class Spec:
    context: str
    base_template: str
    questions: list[str]
    target_template: str
    flip: dict[str, bool]
    soft_flip: bool
    rules: dict

    @classmethod
    def from_config(cls, cfg: dict) -> "Spec":
        s = cfg["comments"]["sentiment"]
        if len(s["questions"]) != 5:
            raise SystemExit("[comments.sentiment] questions: give exactly five questions (the sum is -5 … 5)")
        prompts.check_template("sentiment base_template", s["base_template"], prompts.BASE_PLACEHOLDERS)
        prompts.check_template("sentiment target_template", s["target_template"], prompts.TARGET_PLACEHOLDERS)
        unknown = set(s["flip"]) - {key for _, key in TARGETS}
        if unknown:
            raise SystemExit(f"[comments.sentiment.flip]: unknown target {', '.join(sorted(unknown))} "
                             f"(targets: {', '.join(key for _, key in TARGETS)})")
        if s["flip_mode"] not in ("soft", "hard"):
            raise SystemExit(f"[comments.sentiment] flip_mode: 'soft' or 'hard', not {s['flip_mode']!r}")
        return cls(s["context"], s["base_template"], list(s["questions"]), s["target_template"],
                   {key: bool(s["flip"].get(key, False)) for _, key in TARGETS}, s["flip_mode"] == "soft",
                   dict(s["rules"]))

    def describe(self) -> str:
        """Everything that changes the result – stored as the prompt 'template' and hashed."""
        return json.dumps({"context": self.context, "base_template": self.base_template,
                           "questions": self.questions, "target_template": self.target_template,
                           "flip": self.flip, "soft_flip": self.soft_flip}, ensure_ascii=False, indent=1)

    def hash_extra(self) -> dict:
        return {"rules": self.rules, "rules_version": rules.RULES_VERSION}


@dataclass
class Job:
    outcome: rules.Outcome | None
    base_prompts: list[str]           # step 1; empty when a rule fixed the base sentiment
    target_prompt: str | None = None  # step 2; None = a rule scored or skipped the comment

    @property
    def asks_model(self) -> bool:
        return self.target_prompt is not None


# ---------------------------------------------------------------- tagged accounts
USER_SQL = """SELECT lower(username) AS username, full_name, category, biography, is_verified, follower_count
                FROM ds.users WHERE lower(username) IN ({marks})"""


def attach_tagged(conn, rows: list[dict], sources: set[str], rules_cfg: dict) -> None:
    """Adds ``row["tagged"]``: the accounts @mentioned in the comment, with their profile and kind."""
    names = sorted({n for r in rows for n in rules.tagged_usernames(r["text"])})
    users = {}
    for i in range(0, len(names), 500):
        chunk = names[i:i + 500]
        sql = USER_SQL.format(marks=store.placeholders(chunk))
        users.update({u["username"]: dict(u) for u in conn.execute(sql, chunk)})
    for row in rows:
        row["tagged"] = [{"username": n, **(users.get(n) or {}),
                          "kind": rules.account_kind(n, users.get(n), sources, rules_cfg)}
                         for n in rules.tagged_usernames(row["text"])]


def tagged_text(tagged: list[dict]) -> str:
    if not tagged:
        return "The comment tags no accounts."
    lines = ["Accounts tagged in the comment (a comment that tags an account usually speaks to it):"]
    for a in tagged[:MAX_TAGGED]:
        about = [prompts.clean(a.get("full_name"), 80)] if a.get("full_name") else []
        about += [h for h in (rules.KIND_HINTS[a["kind"]], a.get("category"),
                              "verified" if a.get("is_verified") else "") if h]
        bio = prompts.clean(a.get("biography"), MAX_BIO_CHARS)
        lines.append(f"- @{a['username']}" + (f": {', '.join(about)}" if about else "")
                     + (f". Bio: {bio}" if bio else ""))
    if len(tagged) > MAX_TAGGED:
        lines.append(f"- and {len(tagged) - MAX_TAGGED} more")
    return "\n".join(lines)


# ---------------------------------------------------------------- prompts
def build_job(row: dict, spec: Spec, llm: dict) -> Job:
    kinds = {a["username"]: a["kind"] for a in row.get("tagged", ())}
    outcome = rules.apply(row["text"], kinds, spec.rules)
    if outcome is not None and (outcome.skip or outcome.score is not None):
        return Job(outcome, [])
    wrap = llm.get("prompt_format", "{prompt}")
    comment = prompts.clean(row["text"], llm["max_comment_chars"])
    base = [] if outcome is not None else [
        wrap.replace("{prompt}", spec.base_template.format(context=spec.context, comment=comment, question=q))
        for q in spec.questions]
    target = spec.target_template.format(
        context=spec.context, poster=row.get("poster") or "unknown",
        poster_name=prompts.clean(row.get("poster_name"), 100),
        caption=prompts.clean(row.get("caption"), llm["max_caption_chars"]), comment=comment,
        tagged=tagged_text(row.get("tagged", [])))
    return Job(outcome, base, wrap.replace("{prompt}", target))


# ---------------------------------------------------------------- rating
def _answer(client: LlamaClient, prompt: str, llm: dict) -> tuple[float | None, float]:
    """Expected value of the answer 1 / 0 / -1 and the probability mass on those answers."""
    probs = client.first_token_probs(prompt, llm["n_probs"])
    after_sign = {sign: client.first_token_probs(prompt + token, llm["n_probs"])
                  for sign, (token, p) in prompts.sign_tokens(probs).items() if p >= 0.01}
    return prompts.expected_score(probs, after_sign, max_abs=1)


def rate(client: LlamaClient | None, job: Job, spec: Spec, llm: dict) -> tuple[float | None, str, str]:
    """(score, status, raw JSON) for one comment. ``client`` is only used when the model is asked."""
    raw = {"rule": job.outcome.rule} if job.outcome else {}
    if job.outcome is not None and job.outcome.skip:
        return None, "skipped", json.dumps(raw)
    if job.outcome is not None and job.outcome.score is not None:
        return job.outcome.score, "ok", json.dumps(raw)
    try:
        if job.base_prompts:
            answers = []
            for prompt in job.base_prompts:
                value, mass = _answer(client, prompt, llm)
                if value is None or mass < llm["min_number_mass"]:
                    raw.update(answers=answers, failed_question=len(answers) + 1, number_mass=round(mass, 4))
                    return None, "error", json.dumps(raw)
                answers.append(value)
            base = sum(answers)
            raw["answers"] = answers
        else:
            base = job.outcome.base
        probs = client.first_token_probs(job.target_prompt, llm["n_probs"])
    except LLMError as exc:
        raw["error"] = str(exc)
        return None, "error", json.dumps(raw)
    raw["base"] = round(base, 3)
    p_letter, mass = prompts.option_probs(probs, tuple(letter for letter, _ in TARGETS))
    if mass < llm["min_number_mass"]:
        top = dict(sorted(probs.items(), key=lambda kv: -kv[1])[:5])
        raw.update(target_mass=round(mass, 4), top={k: round(v, 4) for k, v in top.items()})
        return None, "error", json.dumps(raw, ensure_ascii=False)
    p_target = {key: round(p_letter[letter], 4) for letter, key in TARGETS}
    target = max(p_target, key=p_target.get)
    if spec.soft_flip:
        sign = 1 - 2 * sum(p_letter[letter] for letter, key in TARGETS if spec.flip[key])
    else:
        sign = -1.0 if spec.flip[target] else 1.0
    raw.update(target=target, target_p=p_target, flip=spec.flip[target], sign=round(sign, 4))
    return round(base * sign, 3), "ok", json.dumps(raw)
