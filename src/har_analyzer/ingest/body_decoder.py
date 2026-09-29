"""Decode HAR response bodies into JSON values."""

import base64
import json
from typing import Any

_XSSI_PREFIXES = ("for (;;);", ")]}'")


def decode_text(content: dict) -> str:
    text = content.get("text") or ""
    if content.get("encoding") == "base64":
        try:
            text = base64.b64decode(text).decode("utf-8", errors="replace")
        except ValueError:
            return ""
    return text


def parse_json_chunks(text: str) -> list[Any]:
    """Parse a body that may hold one JSON value or several (NDJSON / @defer / @stream)."""
    text = text.lstrip()
    for prefix in _XSSI_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix):].lstrip()
    if not text or text[0] not in "{[":
        return []
    try:
        return [json.loads(text)]
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    chunks, pos = [], 0
    while pos < len(text):
        while pos < len(text) and text[pos] in " \t\r\n":
            pos += 1
        if pos >= len(text):
            break
        try:
            value, pos = decoder.raw_decode(text, pos)
        except json.JSONDecodeError:
            break
        chunks.append(value)
    return chunks


def merge_graphql_chunks(chunks: list[Any]) -> Any:
    """Merge GraphQL incremental delivery chunks into the first (initial) payload."""
    if not chunks:
        return None
    if len(chunks) == 1:
        return chunks[0]
    base = chunks[0] if isinstance(chunks[0], dict) else {"data": chunks[0]}
    data = base.setdefault("data", {})
    for chunk in chunks[1:]:
        if not isinstance(chunk, dict):
            continue
        path = chunk.get("path") or []
        payload = chunk.get("data")
        if payload is None:
            continue
        target = data
        for part in path:
            if isinstance(target, dict) and isinstance(part, str):
                target = target.setdefault(part, {})
            elif isinstance(target, list) and isinstance(part, int) and part < len(target):
                target = target[part]
            else:
                target = None
                break
        if isinstance(target, dict) and isinstance(payload, dict):
            target.update(payload)
        else:
            base.setdefault("_deferred", []).append(chunk)
    return base
