"""Cheap first-pass filter: keep only Instagram application calls.

Drops media (images/audio/video), static assets, trackers/logging, ads beacons and
session/login endpoints before any response body is decoded.
"""

from urllib.parse import urlsplit

ALLOWED_HOSTS = frozenset({"www.instagram.com", "i.instagram.com", "instagram.com"})

DENIED_PATH_PREFIXES = (
    "/ajax/",                    # bz (logging), bulk-route-definitions, navigation, bootloader, qm
    "/logging_client_events",
    "/error/",
    "/video/unified_cvc/",
    "/rsrc.php/",
    "/btmanifest/",
    "/ws/",
    "/static/",
    "/www-service-worker.js",
    "/async/wbloks/",
    "/accounts/login",
    "/api/v1/web/accounts/",
    "/api/v1/web/fxcal/",        # SSO / account center
    "/api/v1/web/comet/",
    "/sync/",
    "/qp/",                      # quick promotion
)

DENIED_MIME_PREFIXES = ("image/", "video/", "audio/", "font/", "text/css", "application/wasm")


def keep_entry(entry: dict) -> bool:
    request = entry.get("request") or {}
    method = request.get("method", "GET").upper()
    if method not in ("GET", "POST"):
        return False
    url = urlsplit(request.get("url", ""))
    if url.hostname not in ALLOWED_HOSTS:
        return False
    if url.path.startswith(DENIED_PATH_PREFIXES):
        return False
    content = (entry.get("response") or {}).get("content") or {}
    mime = (content.get("mimeType") or "").lower()
    if mime.startswith(DENIED_MIME_PREFIXES):
        return False
    return bool(content.get("text"))
