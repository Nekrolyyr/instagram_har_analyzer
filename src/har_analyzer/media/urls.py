"""CDN media URLs: stable keys, expiry and the resources of a media object.

Signed CDN URLs (``oh=``, ``oe=``, ``_nc_*``) change on every fetch and from edge to edge
(``instagram.fach1-1.fna.fbcdn.net`` vs ``scontent-ams2-1.cdninstagram.com``), so a file is
identified by its *key*: the URL path plus the ``stp`` size/format parameter. The same image path
is served in several sizes that only differ in ``stp``; DASH tracks have their own path.
"""

import xml.etree.ElementTree as ET
from urllib.parse import parse_qs, urlsplit

CDN_HOSTS = ("fbcdn.net", "cdninstagram.com")
_DASH_NS = "{urn:mpeg:dash:schema:mpd:2011}"


def is_cdn_url(url: str | None) -> bool:
    host = urlsplit(url or "").hostname or ""
    return host.endswith(CDN_HOSTS) and not host.startswith("static.")


def cdn_key(url: str) -> str:
    parts = urlsplit(url)
    stp = parse_qs(parts.query).get("stp")
    return f"{parts.path}?stp={stp[0]}" if stp else parts.path


def expires_at(url: str) -> int | None:
    """Unix time after which the signature is rejected ("URL signature expired"), from ``oe=``."""
    oe = parse_qs(urlsplit(url).query).get("oe")
    try:
        return int(oe[0], 16) if oe else None
    except ValueError:
        return None


def _int(value) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def parse_dash(manifest: str | None) -> list[dict]:
    """Representations of a ``video_dash_manifest``: role dash_video / dash_audio with size info."""
    if not manifest:
        return []
    try:
        root = ET.fromstring(manifest)
    except ET.ParseError:
        return []
    out = []
    for aset in root.iter(f"{_DASH_NS}AdaptationSet"):
        for rep in aset.iter(f"{_DASH_NS}Representation"):
            base = rep.find(f"{_DASH_NS}BaseURL")
            if base is None or not (base.text or "").strip():
                continue
            kind = aset.get("contentType") or (rep.get("mimeType") or aset.get("mimeType") or "").split("/")[0]
            if kind not in ("video", "audio"):
                continue
            out.append({"role": f"dash_{kind}", "url": base.text.strip(),
                        "width": _int(rep.get("width")), "height": _int(rep.get("height")),
                        "bandwidth": _int(rep.get("bandwidth")),
                        "content_length": _int(rep.get("FBContentLength"))})
    return out


def _own_resources(obj: dict) -> list[dict]:
    found = []
    for c in (obj.get("image_versions2") or {}).get("candidates") or []:
        if isinstance(c, dict) and c.get("url"):
            found.append({"role": "image", "url": c["url"], "width": _int(c.get("width")),
                          "height": _int(c.get("height"))})
    for v in obj.get("video_versions") or []:
        if isinstance(v, dict) and v.get("url"):
            found.append({"role": "video", "url": v["url"], "width": _int(v.get("width")),
                          "height": _int(v.get("height"))})
    dash = parse_dash(obj.get("video_dash_manifest"))
    # On the web, video_versions mostly point to a DASH video track (no sound); only keep the
    # ones that are a real progressive file.
    dash_keys = {cdn_key(r["url"]) for r in dash}
    found = [r for r in found if r["role"] != "video" or cdn_key(r["url"]) not in dash_keys]
    return found + dash


def media_resources(obj: dict) -> list[dict]:
    """All files of a media object. ``position`` 0 is the post itself, 1..n the carousel items.

    Every resource gets ``cdn_key`` and ``expires_at``; resources with the same key are merged.
    """
    children = [c for c in obj.get("carousel_media") or [] if isinstance(c, dict)]
    items = list(enumerate(children, 1)) if children else [(0, obj)]
    out, seen = [], set()
    for position, item in items:
        for res in _own_resources(item):
            if not is_cdn_url(res["url"]):
                continue
            key = cdn_key(res["url"])
            if (position, res["role"], key) in seen:
                continue
            seen.add((position, res["role"], key))
            out.append({"position": position, **res, "cdn_key": key, "expires_at": expires_at(res["url"])})
    return out
