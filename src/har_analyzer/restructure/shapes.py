"""Parsers for Instagram object shapes (XDTUserDict, XDTMediaDict, XDTCommentDict).

The same shapes appear in many different queries, so parsing by shape instead of by
endpoint keeps the extractors small and robust against renamed queries.
"""

from typing import Any, Callable, Iterator


def _id(value: Any) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


def _bool(value: Any) -> int | None:
    return None if value is None else int(bool(value))


def _int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ users

def is_user(obj: Any) -> bool:
    return isinstance(obj, dict) and bool(obj.get("pk") or obj.get("id")) and bool(obj.get("username")) \
        and "code" not in obj and "text" not in obj


def parse_user(obj: dict) -> dict | None:
    if not isinstance(obj, dict):
        return None
    user_id = _id(obj.get("pk") or obj.get("pk_id") or obj.get("id"))
    if not user_id or not user_id.isdigit():
        return None
    return {
        "user_id": user_id,
        "username": obj.get("username"),
        "full_name": obj.get("full_name"),
        "biography": obj.get("biography"),
        "external_url": obj.get("external_url"),
        "is_verified": _bool(obj.get("is_verified")),
        "is_private": _bool(obj.get("is_private")),
        "account_type": _int(obj.get("account_type")),
        "category": obj.get("category") or None,
        "follower_count": _int(obj.get("follower_count")),
        "following_count": _int(obj.get("following_count")),
        "media_count": _int(obj.get("media_count")),
        "fbid_v2": _id(obj.get("fbid_v2")),
    }


# ------------------------------------------------------------------ media

def is_media(obj: Any) -> bool:
    return isinstance(obj, dict) and bool(obj.get("code")) and bool(obj.get("pk") or obj.get("id")) \
        and any(k in obj for k in ("user", "owner", "taken_at", "media_type"))


def media_pk_of(value: Any) -> str | None:
    """Canonical media key: ``pk``. ``"123_456"`` (pk_ownerId) is reduced to ``"123"``."""
    value = _id(value)
    return value.split("_")[0] if value else None


def media_kind(product_type: str | None, media_type: int | None) -> str:
    if product_type == "clips":
        return "reel"
    if product_type == "story":
        return "story"
    if product_type == "carousel_container" or media_type == 8:
        return "carousel"
    return "post"


def media_owner(obj: dict) -> dict | None:
    for key in ("user", "owner"):
        user = parse_user(obj.get(key)) if isinstance(obj.get(key), dict) else None
        if user:
            return user
    owner_id = obj.get("owner_id")
    if isinstance(owner_id, dict):
        owner_id = owner_id.get("pk") or owner_id.get("id")
    if not owner_id and isinstance(obj.get("id"), str) and "_" in obj["id"]:
        owner_id = obj["id"].split("_", 1)[1]
    owner_id = _id(owner_id)
    return {"user_id": owner_id} if owner_id and owner_id.isdigit() else None


def parse_media(obj: dict) -> dict | None:
    pk = media_pk_of(obj.get("pk") or obj.get("id"))
    if not pk:
        return None
    owner = media_owner(obj)
    caption = obj.get("caption") if isinstance(obj.get("caption"), dict) else {}
    location = obj.get("location") if isinstance(obj.get("location"), dict) else {}
    product_type = obj.get("product_type")
    media_type = _int(obj.get("media_type"))
    return {
        "media_pk": pk,
        "code": obj.get("code"),
        "owner_id": owner["user_id"] if owner else None,
        "kind": media_kind(product_type, media_type),
        "product_type": product_type,
        "media_type": media_type,
        "taken_at": _int(obj.get("taken_at")),
        "caption": caption.get("text"),
        "caption_created_at": _int(caption.get("created_at_utc") or caption.get("created_at")),
        "caption_is_edited": _bool(obj.get("caption_is_edited")),
        "like_count": _int(obj.get("like_count")),
        "comment_count": _int(obj.get("comment_count")),
        "repost_count": _int(obj.get("media_repost_count")),
        "view_count": _int(obj.get("view_count") or obj.get("play_count")),
        "location_pk": _id(location.get("pk")),
        "location_name": location.get("name"),
        "lat": location.get("lat"),
        "lng": location.get("lng"),
    }


# ------------------------------------------------------------------ comments

def parse_comment(obj: dict, media_pk: str | None, parent_pk: str | None = None) -> dict | None:
    pk = _id(obj.get("pk") or obj.get("id"))
    user = parse_user(obj.get("user")) if isinstance(obj.get("user"), dict) else None
    if not pk or not user:
        return None
    return {
        "comment_pk": pk,
        "media_pk": media_pk_of(obj.get("media_id")) or media_pk,
        "user": user,
        "parent_comment_pk": _id(obj.get("parent_comment_id")) or parent_pk,
        "text": obj.get("text"),
        "created_at": _int(obj.get("created_at")),
        "like_count": _int(obj.get("comment_like_count")),
        "child_comment_count": _int(obj.get("child_comment_count")),
        "is_edited": _bool(obj.get("is_edited")),
    }


# ------------------------------------------------------------------ traversal

def walk(obj: Any, match: Callable[[Any], bool], skip_keys: frozenset = frozenset(),
         _depth: int = 0) -> Iterator[dict]:
    """Yield outermost dicts matching ``match``; subtrees under ``skip_keys`` are ignored."""
    if _depth > 40:
        return
    if isinstance(obj, dict):
        if match(obj):
            yield obj
            return
        for key, value in obj.items():
            if key not in skip_keys:
                yield from walk(value, match, skip_keys, _depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            yield from walk(item, match, skip_keys, _depth + 1)


def walk_all(obj: Any, match: Callable[[Any], bool], skip_keys: frozenset = frozenset(),
             _depth: int = 0) -> Iterator[dict]:
    """Like :func:`walk` but also descends into matched dicts (finds nested matches)."""
    if _depth > 40:
        return
    if isinstance(obj, dict):
        if match(obj):
            yield obj
        for key, value in obj.items():
            if key not in skip_keys:
                yield from walk_all(value, match, skip_keys, _depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            yield from walk_all(item, match, skip_keys, _depth + 1)
