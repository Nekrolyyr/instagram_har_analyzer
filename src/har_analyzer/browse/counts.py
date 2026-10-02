"""Parse follower / following counts as Instagram displays them ("1.234", "12,3 Tsd.", "1.2M")."""

import re

_SUFFIX = {"tsd": 1_000, "k": 1_000, "mio": 1_000_000, "m": 1_000_000, "mrd": 1_000_000_000,
           "b": 1_000_000_000}
_NUMBER = re.compile(r"(\d[\d.,\s\u00a0\u202f]*)(tsd|mio|mrd|k|m|b)?(?![a-zäöüß])", re.IGNORECASE)
_SPACES = re.compile(r"[\s\u00a0\u202f]")


def parse_count(text: str | None) -> tuple[int | None, bool]:
    """Return ``(value, exact)``. Abbreviated counts ("12,3 Tsd.") are lower bounds (exact=False)."""
    if not text:
        return None, False
    m = _NUMBER.search(text)
    if not m:
        return None, False
    digits = _SPACES.sub("", m.group(1)).rstrip(".,")
    suffix = (m.group(2) or "").lower()
    if not suffix:
        return int(re.sub(r"[.,]", "", digits)), True
    # With a suffix the last separator followed by 1-2 digits is the decimal mark (de "," / en ".").
    last = max(digits.rfind("."), digits.rfind(","))
    if last >= 0 and 1 <= len(digits) - last - 1 <= 2:
        whole, frac = re.sub(r"[.,]", "", digits[:last]), digits[last + 1:]
        value = float(f"{whole}.{frac}")
    else:
        value = float(re.sub(r"[.,]", "", digits))
    return int(round(value * _SUFFIX[suffix])), False
