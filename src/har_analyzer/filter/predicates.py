"""Reusable frame predicates for rules and the engine's quality gate."""

from typing import Any

from ..frames.model import Frame

_VIEWER_KEYS = frozenset({"viewer", "xdt_viewer", "extensions"})


def is_ok(frame: Frame) -> bool:
    """HTTP 200 and not a pure GraphQL error (partial errors next to data are fine)."""
    if frame.status != 200:
        return False
    resp = frame.response
    if isinstance(resp, dict) and resp.get("errors") and not resp.get("data"):
        return False
    return True


def contains_entity(value: Any, depth: int = 0) -> bool:
    """True if the payload holds at least one Instagram object (a dict with ``pk``).

    Viewer subtrees are ignored, so an empty connection plus viewer info counts as empty.
    """
    if depth > 30:
        return False
    if isinstance(value, dict):
        if "pk" in value and value["pk"] not in (None, ""):
            return True
        return any(contains_entity(v, depth + 1) for k, v in value.items() if k not in _VIEWER_KEYS)
    if isinstance(value, list):
        return any(contains_entity(v, depth + 1) for v in value)
    return False


def targets_viewer(frame: Frame) -> bool:
    return bool(frame.viewer_id and frame.target_id and frame.target_id == frame.viewer_id)
