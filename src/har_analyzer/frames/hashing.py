"""Content hash used as frame primary key and for de-duplication."""

import hashlib

from ..common.jsonutil import canonical_json
from .model import Frame
from .normalize import normalize_response, normalize_variables


def compute_frame_id(frame: Frame) -> str:
    payload = {
        "api_kind": frame.api_kind,
        "api_name": frame.api_name,
        "path_template": frame.path_template,
        "target_id": frame.target_id,
        "cursor": frame.cursor,
        "variables": normalize_variables(frame.variables),
        "response": normalize_response(frame.response),
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def assign_frame_id(frame: Frame) -> Frame:
    frame.frame_id = compute_frame_id(frame)
    return frame
