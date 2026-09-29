"""The Data Frame: one useful network call with its decoded response."""

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Frame:
    api_kind: str                    # "graphql" | "rest" | "html_preload"
    api_name: str                    # GraphQL friendly name, REST path template or HTML root key
    method: str
    host: str
    path: str
    path_template: str
    status: int
    mime_type: str
    response: Any                    # decoded JSON
    captured_at: str                 # ISO timestamp (HAR startedDateTime)
    source_file: str
    source_entry_index: int
    doc_id: str | None = None
    target_id: str | None = None
    query_params: dict = field(default_factory=dict)
    variables: dict = field(default_factory=dict)
    cursor: str | None = None
    viewer_id: str | None = None
    response_size: int = 0
    ingest_version: int = 0
    frame_id: str = ""               # sha256, set by hashing.assign_frame_id

    # Columns persisted in SQLite, in order (response is stored compressed).
    COLUMNS = (
        "frame_id", "api_kind", "api_name", "doc_id", "method", "host", "path", "path_template",
        "target_id", "query_params", "variables", "cursor", "status", "mime_type", "response",
        "response_size", "viewer_id", "captured_at", "source_file", "source_entry_index",
        "ingest_version",
    )
