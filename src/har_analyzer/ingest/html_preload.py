"""Extract server-rendered (preloaded) API payloads embedded in Instagram HTML pages.

Pages like ``/p/{shortcode}/`` embed GraphQL results in
``<script type="application/json" data-sjs>`` blocks. Every ``xdt_api__v1__*`` root found
there becomes its own payload ``{"data": {<root>: <value>}}`` so later stages can treat it
exactly like a GraphQL response.
"""

import json
import re
from typing import Iterator

from ..common.jsonutil import canonical_json, find_keys

_SJS = re.compile(r'<script type="application/json"[^>]*data-sjs[^>]*>(.*?)</script>', re.S)
_ROOT_PREFIX = "xdt_api__v1__"
_SHORTCODE = re.compile(r"^/(?:[^/]+/)?(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)/?")


def extract_payloads(html: str) -> Iterator[tuple[str, dict]]:
    seen = set()
    for block in _SJS.findall(html):
        try:
            doc = json.loads(block)
        except json.JSONDecodeError:
            continue
        for key, value in find_keys(doc, lambda k: isinstance(k, str) and k.startswith(_ROOT_PREFIX)):
            if not value:
                continue
            payload = {"data": {key: value}}
            fingerprint = canonical_json(payload)
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            yield key, payload


def shortcode_from_path(path: str) -> str | None:
    m = _SHORTCODE.match(path)
    return m.group(1) if m else None
