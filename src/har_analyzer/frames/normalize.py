"""Remove volatile parts of requests/responses so identical data hashes identically."""

import re
from typing import Any

from ..config import VOLATILE_RESPONSE_KEYS, VOLATILE_VARIABLE_KEYS, VOLATILE_VARIABLE_PREFIXES

# Signed CDN URLs change their query string (oh=, oe=, _nc_*) on every fetch.
_CDN_URL = re.compile(r"^(https?://[^?]*(?:fbcdn\.net|cdninstagram\.com)[^?]*)\?.*$")


def normalize_variables(variables: Any) -> Any:
    if isinstance(variables, dict):
        return {
            k: normalize_variables(v)
            for k, v in variables.items()
            if k not in VOLATILE_VARIABLE_KEYS and not k.startswith(VOLATILE_VARIABLE_PREFIXES)
        }
    if isinstance(variables, list):
        return [normalize_variables(v) for v in variables]
    return variables


def normalize_response(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: normalize_response(v) for k, v in obj.items() if k not in VOLATILE_RESPONSE_KEYS}
    if isinstance(obj, list):
        return [normalize_response(v) for v in obj]
    if isinstance(obj, str):
        m = _CDN_URL.match(obj)
        if m:
            return m.group(1)
    return obj
