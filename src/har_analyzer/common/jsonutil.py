"""JSON helpers: canonical serialisation, compression and safe path access."""

import json
import zlib
from typing import Any, Iterator


def canonical_json(obj: Any) -> str:
    """Deterministic JSON string (sorted keys, no whitespace) used for hashing."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def dumps(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def compress(obj: Any) -> bytes:
    return zlib.compress(dumps(obj).encode("utf-8"), level=6)


def decompress(blob: bytes) -> Any:
    return json.loads(zlib.decompress(blob).decode("utf-8"))


def get_path(obj: Any, path: str, default: Any = None) -> Any:
    """Resolve a dotted path like ``data.user.pk``. Returns ``default`` on any miss."""
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return default
        if cur is None:
            return default
    return cur


def iter_path(obj: Any, path: str) -> Iterator[Any]:
    """Resolve a path where ``[]`` expands lists, e.g. ``data.conn.edges[].node``."""
    parts = path.split(".")

    def walk(cur: Any, i: int) -> Iterator[Any]:
        if cur is None:
            return
        if i == len(parts):
            yield cur
            return
        part = parts[i]
        expand = part.endswith("[]")
        key = part[:-2] if expand else part
        if key:
            if not isinstance(cur, dict):
                return
            cur = cur.get(key)
        if expand:
            if isinstance(cur, list):
                for item in cur:
                    yield from walk(item, i + 1)
        else:
            yield from walk(cur, i + 1)

    yield from walk(obj, 0)


def find_keys(obj: Any, predicate, _depth: int = 0, max_depth: int = 40) -> Iterator[tuple[str, Any]]:
    """Depth-first search yielding ``(key, value)`` for every dict key matching ``predicate``."""
    if _depth > max_depth:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if predicate(k):
                yield k, v
            else:
                yield from find_keys(v, predicate, _depth + 1, max_depth)
    elif isinstance(obj, list):
        for item in obj:
            yield from find_keys(item, predicate, _depth + 1, max_depth)


def key_tree(obj: Any, depth: int = 0, max_depth: int = 4, max_keys: int = 15) -> Any:
    """Compact structural summary of a JSON value (for the unknown-call report)."""
    if depth >= max_depth:
        return "…"
    if isinstance(obj, dict):
        return {k: key_tree(v, depth + 1, max_depth, max_keys) for k, v in list(obj.items())[:max_keys]}
    if isinstance(obj, list):
        return [key_tree(obj[0], depth + 1, max_depth, max_keys)] if obj else []
    return type(obj).__name__
