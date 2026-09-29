"""Detect the logged-in user (viewer) of a capture.

Only the numeric id and the username are kept; they are needed to exclude the viewer's
own interactions (and @mentions of the viewer) from the dataset.
"""

from http.cookies import SimpleCookie

from ..common.jsonutil import get_path


def viewer_from_request(request: dict) -> str | None:
    for cookie in request.get("cookies") or []:
        if cookie.get("name") == "ds_user_id" and cookie.get("value"):
            return str(cookie["value"])
    for header in request.get("headers") or []:
        if header.get("name", "").lower() == "cookie":
            jar = SimpleCookie()
            try:
                jar.load(header.get("value", ""))
            except Exception:
                continue
            if "ds_user_id" in jar:
                return jar["ds_user_id"].value
    return None


def viewer_from_response(response) -> str | None:
    for path in ("data.viewer.user.id", "data.xdt_viewer.user.id", "data.viewer.user.pk"):
        value = get_path(response, path)
        if value:
            return str(value)
    return None


def viewer_username(response, viewer_id: str | None) -> str | None:
    """Username of the viewer if the response reveals it (viewer block or own profile)."""
    if not viewer_id:
        return None
    for path in ("data.viewer.user", "data.xdt_viewer.user", "data.user"):
        user = get_path(response, path)
        if isinstance(user, dict) and user.get("username") \
                and str(user.get("pk") or user.get("id") or "") == viewer_id:
            return user["username"]
    return None
