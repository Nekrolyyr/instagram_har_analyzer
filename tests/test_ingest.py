import base64
import json
import sqlite3

from conftest import OWNER, VIEWER, graphql_entry, sample_entries, write_har

from har_analyzer.frames.hashing import compute_frame_id
from har_analyzer.frames.store import row_to_frame
from har_analyzer.ingest import pipeline
from har_analyzer.ingest.body_decoder import decode_text, merge_graphql_chunks, parse_json_chunks
from har_analyzer.ingest.classifier import classify, path_template
from har_analyzer.ingest.pipeline import entry_to_frames


def test_decode_base64_and_xssi_prefix():
    text = decode_text({"encoding": "base64", "text": base64.b64encode(b'for (;;);{"a":1}').decode()})
    assert parse_json_chunks(text) == [{"a": 1}]


def test_parse_ndjson_and_merge_deferred():
    chunks = parse_json_chunks('{"data":{"x":{"a":1}}}\n{"path":["x"],"data":{"b":2},"label":"L"}')
    assert len(chunks) == 2
    assert merge_graphql_chunks(chunks)["data"]["x"] == {"a": 1, "b": 2}


def test_parse_non_json_returns_empty():
    assert parse_json_chunks("<html>") == []


def test_path_template():
    assert path_template("/api/v1/media/123_456/comments/") == ("/api/v1/media/{id}/comments/", "123_456")
    assert path_template("/api/v1/friendships/42/followers/") == ("/api/v1/friendships/{id}/followers/", "42")


def test_classify_graphql_extracts_name_target_and_cursor():
    entry = graphql_entry("SomeQuery", {"data": {"target_user_id": "77"}, "after": "CUR"}, {"data": {}})
    meta = classify(entry)
    assert meta["api_kind"] == "graphql"
    assert meta["api_name"] == "SomeQuery"
    assert meta["target_id"] == "77"
    assert meta["cursor"] == "CUR"


def test_hash_ignores_volatile_parts():
    resp_a = {"data": {"user": {"pk": "1", "profile_pic_url": "https://x.fbcdn.net/a.jpg?oh=1"}},
              "extensions": {"server_metadata": {"t": 1}}}
    resp_b = {"data": {"user": {"pk": "1", "profile_pic_url": "https://x.fbcdn.net/a.jpg?oh=2"}},
              "extensions": {"server_metadata": {"t": 2}}}
    a = next(entry_to_frames(graphql_entry("Q", {"id": "1", "__relay_internal__pv__A": True}, resp_a), 0, "a", None))
    b = next(entry_to_frames(graphql_entry("Q", {"id": "1", "__relay_internal__pv__A": False}, resp_b,
                                           ts="2026-09-30T00:00:00Z"), 5, "b", None))
    assert compute_frame_id(a) == compute_frame_id(b)
    b.response["data"]["user"]["pk"] = "2"
    assert compute_frame_id(a) != compute_frame_id(b)


def test_pipeline_prefilters_dedups_and_never_stores_secrets(project):
    stats = pipeline.run(project)[0]
    assert stats.entries == len(sample_entries())
    assert stats.prefiltered == 3            # image, js, /ajax/bz
    assert stats.viewer_ids == {VIEWER}
    conn = sqlite3.connect(project.frames_db)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM frames").fetchall()
    kinds = {r["api_kind"] for r in rows}
    assert kinds == {"graphql", "rest", "html_preload"}
    for r in rows:
        frame = row_to_frame(r)
        assert "SECRET" not in json.dumps(frame.variables) + json.dumps(frame.query_params)
    profile = [row_to_frame(r) for r in rows if r["api_name"] == "PolarisProfilePageContentQuery"][0]
    assert profile.target_id == OWNER
    assert profile.viewer_id == VIEWER

    # Second run: file skipped; forced run: all frames are duplicates.
    assert pipeline.run(project)[0].skipped
    forced = pipeline.run(project, force=True)[0]
    assert forced.frames_new == 0 and forced.duplicates > 0


def test_same_data_in_second_file_is_deduplicated(project):
    pipeline.run(project)
    write_har(project.source / "session2.har", sample_entries()[3:5])
    second = [s for s in pipeline.run(project) if s.file_name == "session2.har"][0]
    assert second.frames_new == 0 and second.duplicates == 2
