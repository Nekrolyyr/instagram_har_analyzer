"""Prompt rendering, prompt hashing and answer parsing for the comment rating."""

import hashlib
import json
import re

DIMENSIONS = ("sentiment", "relevance", "relevance_parent", "stance_parent")
# Dimensions that compare a reply with its parent comment: only rated for replies.
PARENT_DIMENSIONS = frozenset({"relevance_parent", "stance_parent"})
PLACEHOLDERS = ("subject", "poster", "poster_name", "caption", "comment", "parent_comment")
# The sentiment steps (sentiment.py) have their own placeholders.
BASE_PLACEHOLDERS = ("context", "comment", "question")
TARGET_PLACEHOLDERS = ("context", "poster", "poster_name", "caption", "comment", "tagged")
# llm settings that change the answer – part of the prompt hash
HASHED_LLM_KEYS = ("model_label", "scoring", "prompt_format", "temperature", "n_predict", "n_probs", "grammar",
                   "max_caption_chars", "max_comment_chars")

_SCORE = re.compile(r"^\s*([+-]?\d+)")
_NUMBER_TOKEN = re.compile(r"^\s*([+-]?\d+)\s*$")
_MINUS_TOKEN = re.compile(r"^\s*-$")
_PLUS_TOKEN = re.compile(r"^\s*\+$")
_SPACE = re.compile(r"\s+")
_MENTION = re.compile(r"@[\w.]+")


def clean(text: str | None, max_chars: int) -> str:
    """One line, double quotes replaced (the templates quote the text), truncated with an ellipsis."""
    text = _SPACE.sub(" ", (text or "").replace('"', "'")).strip()
    return text if len(text) <= max_chars else text[:max_chars - 1].rstrip() + "…"


def has_letters(text: str | None) -> bool:
    """False for emoji-only or @mention-only comments."""
    return any(ch.isalpha() for ch in _MENTION.sub("", text or ""))


def check_template(dimension: str, template: str, allowed: tuple[str, ...] = PLACEHOLDERS) -> None:
    for name in re.findall(r"(?<!\{)\{(\w*)\}(?!\})", template):
        if name not in allowed:
            raise SystemExit(f"prompt '{dimension}': unknown placeholder {{{name}}} "
                             f"(available: {', '.join('{' + p + '}' for p in allowed)}; "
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


def prompt_hash(dimension: str, template: str, subject: str, llm: dict, labels: dict | None = None) -> str:
    settings = {k: llm.get(k) for k in HASHED_LLM_KEYS}
    payload = {"dimension": dimension, "template": template, "subject": subject, "settings": settings}
    if labels:
        payload["labels"] = labels
    payload = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def sign_tokens(probs: dict[str, float]) -> dict[int, tuple[str, float]]:
    """Bare sign tokens: {-1 or +1: (most likely token, total probability)}.

    Tokenizers that split "-5" / "+5" into a sign and a digit (Qwen, Llama) need a second request
    per sign to get the digit."""
    out = {}
    for sign, pattern in ((-1, _MINUS_TOKEN), (1, _PLUS_TOKEN)):
        tokens = {t: p for t, p in probs.items() if pattern.match(t)}
        if tokens:
            out[sign] = (max(tokens, key=tokens.get), sum(tokens.values()))
    return out


def _digit_mean(probs: dict[str, float], max_abs: int = 5) -> float | None:
    digits = {}
    for token, p in probs.items():
        match = _NUMBER_TOKEN.match(token)
        if match and match.group(1).isdigit() and 1 <= int(match.group(1)) <= max_abs:
            digits[int(match.group(1))] = digits.get(int(match.group(1)), 0) + p
    mass = sum(digits.values())
    return sum(v * p for v, p in digits.items()) / mass if mass else None


def expected_score(probs: dict[str, float], after_sign: dict[int, dict[str, float]] | None = None,
                   max_abs: int = 5) -> tuple[float | None, float]:
    """Probability-weighted mean of the answers -max_abs … max_abs and the probability mass they carry.

    ``probs`` are the first answer token's probabilities. Single tokens like " 5" or " -5" count
    directly; a bare sign token counts with the digit distribution after it, ``after_sign[±1]``
    (from a second request)."""
    mass, total = 0.0, 0.0
    for token, p in probs.items():
        match = _NUMBER_TOKEN.match(token)
        if match and -max_abs <= int(match.group(1)) <= max_abs:
            mass += p
            total += p * int(match.group(1))
    for sign, (_, p_sign) in sign_tokens(probs).items():
        digit = _digit_mean((after_sign or {}).get(sign) or {}, max_abs)
        if digit is not None:
            mass += p_sign
            total += p_sign * sign * digit
    return (round(total / mass, 3) if mass else None), mass


def label_score(probs: dict[str, float], labels: dict[str, float]) -> tuple[float | None, float]:
    """Expected value over answer words: ``labels`` maps a word to its score (e.g. positive = 5).

    A token counts for a word if it is a prefix of the word (at least 3 letters, as tokenizers split
    words) or starts with it. Returns the score and the probability mass on the answer words."""
    words = {w.lower(): v for w, v in labels.items()}
    mass, total = 0.0, 0.0
    for token, p in probs.items():
        t = token.strip().lower()
        if not t:
            continue
        for word, value in words.items():
            if (word.startswith(t) and len(t) >= min(3, len(word))) or t.startswith(word):
                mass += p
                total += p * value
                break
    return (round(total / mass, 3) if mass else None), mass


def option_probs(probs: dict[str, float], options: tuple[str, ...]) -> tuple[dict[str, float], float]:
    """Probability per answer option (single letters such as "A"), normalised over the options, and
    the probability mass the options carry.

    A token counts for an option if it is the option, maybe with spaces or a trailing ".", ":" or ")"."""
    found = dict.fromkeys(options, 0.0)
    for token, p in probs.items():
        t = token.strip().rstrip(".:)").upper()
        if t in found:
            found[t] += p
    mass = sum(found.values())
    return ({o: v / mass for o, v in found.items()} if mass else {}), mass


def parse_score(output: str) -> int | None:
    match = _SCORE.match(output or "")
    if not match:
        return None
    value = int(match.group(1))
    return value if -5 <= value <= 5 else None
