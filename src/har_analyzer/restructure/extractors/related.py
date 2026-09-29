"""Related / suggested accounts of a profile (discover chaining)."""

from ...frames.model import Frame
from ..shapes import is_user, parse_user, walk
from ..writer import DatasetWriter

_SKIP = frozenset({"viewer", "xdt_viewer", "extensions"})


def extract_related(frame: Frame, w: DatasetWriter) -> None:
    for obj in walk(frame.response, is_user, _SKIP):
        w.related(frame.target_id, w.user(parse_user(obj), frame), frame)
