"""Prompt rendering, prompt hashing and answer parsing for the comment rating."""

import hashlib
import json
import re

DIMENSIONS = ("sentiment", "relevance", "relevance_parent")
PLACEHOLDERS = ("subject", "poster", "poster_name", "caption", "comment", "parent_comment")
# llm settings that change the answer – part of the prompt hash
HASHED_LLM_KEYS = ("model_label", "scoring", "prompt_format", "temperature", "n_predict", "n_probs", "grammar",
                   "max_caption_chars", "max_comment_chars")

_SCORE = re.compile(r"^\s*([+-]?\d+)")
_NUMBER_TOKEN = re.compile(r"^\s*([+-]?\d+)\s*$")
_MINUS_TOKEN = re.compile(r"^\s*-$")
_SPACE = re.compile(r"\s+")
_MENTION = re.compile(r"@[\w.]+")


def clean(text: str | None, max_chars: int) -> str:
    """One line, double quotes replaced (the templates quote the text), truncated with an ellipsis."""
    text = _SPACE.sub(" ", (text or "").replace('"', "'")).strip()
    return text if len(text) <= max_chars else text[:max_chars - 1].rstrip() + "…"


def has_letters(text: str | None) -> bool:
    """False for emoji-only or @mention-only comments."""
    return any(ch.isalpha() for ch in _MENTION.sub("", text or ""))


def check_template(dimension: str, template: str) -> None:
    for name in re.findall(r"(?<!\{)\{(\w*)\}(?!\})", template):
        if name not in PLACEHOLDERS:
            raise SystemExit(f"prompt '{dimension}': unknown placeholder {{{name}}} "
                             f"(available: {', '.join('{' + p + '}' for p in PLACEHOLDERS)}; "
                             f"write {{{{ and }}}} for literal braces)")


def render(template: str, row: dict, subject: str, llm: dict) -> str:
    return llm.get("prompt_format", "{prompt}").replace("{prompt}", _fill(template, row, subject, llm))


def _fill(template: str, row: dict, subject: str, llm: dict) -> str:
    return template.format(
        subject=subject,
        poster=row.get("poster") or "unknown",
        poster_name=clean(row.get("poster_name"), 100),
        caption=clean(row.get("caption"), llm["max_caption_chars"]),
        comment=clean(row.get("text"), llm["max_comment_chars"]),
        parent_comment=clean(row.get("parent_text"), llm["max_comment_chars"]),
    )


def prompt_hash(dimension: str, template: str, subject: str, llm: dict) -> str:
    settings = {k: llm.get(k) for k in HASHED_LLM_KEYS}
    payload = json.dumps({"dimension": dimension, "template": template, "subject": subject,
                          "settings": settings}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def minus_token(probs: dict[str, float]) -> tuple[str | None, float]:
    """The most likely bare "-" token and the total probability of bare "-" tokens.

    Tokenizers that split "-5" into "-" and "5" (Qwen, Llama) need a second step for the digit."""
    minus = {t: p for t, p in probs.items() if _MINUS_TOKEN.match(t)}
    if not minus:
        return None, 0.0
    return max(minus, key=minus.get), sum(minus.values())


def expected_score(probs: dict[str, float], after_minus: dict[str, float] | None = None,
                   ) -> tuple[float | None, float]:
    """Probability-weighted mean of the answers -5 … 5 and the probability mass they carry.

    ``probs`` are the first answer token's probabilities. Single tokens like " 5" or " -5" count
    directly; a bare "-" counts with the digit distribution ``after_minus`` (second request)."""
    mass, total = 0.0, 0.0
    for token, p in probs.items():
        match = _NUMBER_TOKEN.match(token)
        if match and -5 <= int(match.group(1)) <= 5:
            mass += p
            total += p * int(match.group(1))
    _, p_minus = minus_token(probs)
    if p_minus and after_minus:
        digits = {}
        for token, p in after_minus.items():
            match = _NUMBER_TOKEN.match(token)
            if match and match.group(1).isdigit() and 1 <= int(match.group(1)) <= 5:
                digits[int(match.group(1))] = digits.get(int(match.group(1)), 0) + p
        d_mass = sum(digits.values())
        if d_mass:
            mass += p_minus
            total += p_minus * -sum(v * p for v, p in digits.items()) / d_mass
    return (round(total / mass, 3) if mass else None), mass


def parse_score(output: str) -> int | None:
    match = _SCORE.match(output or "")
    if not match:
        return None
    value = int(match.group(1))
    return value if -5 <= value <= 5 else None
