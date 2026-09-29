"""Turn a raw HAR entry into Frame metadata: api kind/name, target id, cursor, variables."""

import json
import re
from urllib.parse import parse_qs, urlsplit

GRAPHQL_PATHS = frozenset({"/graphql/query", "/graphql/query/", "/api/graphql", "/api/graphql/"})

# Numeric ids ("123") and composite media ids ("123_456") inside REST paths.
_ID_SEGMENT = re.compile(r"^\d+(?:_\d+)?$")

# Variable keys (in priority order) that name the object a GraphQL call is about.
_TARGET_KEYS = (
    "id", "user_id", "target_user_id", "userID", "igid", "target_id", "media_id",
    "shortcode", "username", "reel_ids_arr",
)
_CURSOR_KEYS = ("after", "max_id", "min_id", "cursor")


def _flat_qs(qs: str) -> dict:
    return {k: v[0] if len(v) == 1 else v for k, v in parse_qs(qs, keep_blank_values=True).items()}


def _post_params(request: dict) -> dict:
    post = request.get("postData") or {}
    if post.get("params"):
        return {p.get("name"): p.get("value") for p in post["params"] if p.get("name")}
    text = post.get("text") or ""
    if not text:
        return {}
    if text.lstrip().startswith("{"):
        try:
            value = json.loads(text)
            return value if isinstance(value, dict) else {}
        except json.JSONDecodeError:
            return {}
    return _flat_qs(text)


def _header(request: dict, name: str) -> str | None:
    for h in request.get("headers") or []:
        if h.get("name", "").lower() == name:
            return h.get("value")
    return None


def _json_or_empty(value) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _scalar_id(value) -> str | None:
    if isinstance(value, list):
        value = value[0] if len(value) == 1 else None
    if isinstance(value, (str, int)) and str(value):
        return str(value)
    return None


def target_from_variables(variables: dict) -> str | None:
    for scope in (variables, variables.get("data") if isinstance(variables.get("data"), dict) else {}):
        for key in _TARGET_KEYS:
            value = _scalar_id(scope.get(key))
            if value:
                return value
    return None


def cursor_from(mapping: dict) -> str | None:
    for key in _CURSOR_KEYS:
        value = mapping.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def path_template(path: str) -> tuple[str, str | None]:
    """``/api/v1/media/123/likers/`` -> (``/api/v1/media/{id}/likers/``, ``123``)."""
    target = None
    parts = []
    for seg in path.split("/"):
        if _ID_SEGMENT.match(seg):
            target = target or seg
            parts.append("{id}")
        else:
            parts.append(seg)
    return "/".join(parts), target


def classify(entry: dict) -> dict | None:
    """Return frame metadata for an entry, or ``None`` if it is not an API/HTML call."""
    request = entry["request"]
    url = urlsplit(request["url"])
    query = _flat_qs(url.query)
    mime = ((entry.get("response") or {}).get("content") or {}).get("mimeType") or ""
    base = {
        "method": request.get("method", "GET").upper(),
        "host": url.hostname or "",
        "path": url.path,
        "query_params": query,
    }

    if url.path in GRAPHQL_PATHS:
        params = _post_params(request) or query
        name = params.get("fb_api_req_friendly_name") or _header(request, "x-fb-friendly-name") or "unknown"
        variables = _json_or_empty(params.get("variables"))
        return {
            **base,
            "api_kind": "graphql",
            "api_name": name,
            "path_template": url.path.rstrip("/"),
            "doc_id": params.get("doc_id") or params.get("query_hash"),
            "variables": variables,
            "target_id": target_from_variables(variables),
            "cursor": cursor_from(variables),
        }

    if url.path.startswith("/api/v1/"):
        template, target = path_template(url.path)
        body = _post_params(request)
        return {
            **base,
            "api_kind": "rest",
            "api_name": template,
            "path_template": template,
            "variables": body,
            "target_id": target,
            "cursor": cursor_from(query) or cursor_from(body),
        }

    if "text/html" in mime:
        return {**base, "api_kind": "html_preload", "path_template": url.path, "variables": {}}

    return None
