import sqlite3

import pytest
from conftest import MEDIA_PK, OWNER, SHORTCODE

from har_analyzer.analysis import config, store
from har_analyzer.cli import main


def test_config_defaults_and_partial_override(tmp_path):
    assert config.load(tmp_path)["llm"]["url"] == "http://127.0.0.1:8080"
    (tmp_path / "analysis.toml").write_text('[llm]\nurl = "http://gpu:9000"\n'
                                            '[comments.prompts.relevance_parent]\ntemplate = "S {comment}"\n',
                                            encoding="utf-8")
    cfg = config.load(tmp_path)
    assert cfg["llm"]["url"] == "http://gpu:9000"
    assert cfg["llm"]["n_predict"] == 4                              # untouched key kept
    assert cfg["comments"]["prompts"]["relevance_parent"]["template"] == "S {comment}"
    assert "{caption}" in cfg["comments"]["prompts"]["relevance"]["template"]


def test_write_default_config(tmp_path):
    path = config.write_default(tmp_path)
    assert config.load(tmp_path) == config.DEFAULTS
    with pytest.raises(SystemExit):
        config.write_default(tmp_path)
    assert path.name == "analysis.toml"


def test_store_attaches_dataset_read_only(dataset):
    with store.opened(dataset) as conn:
        assert conn.execute("SELECT COUNT(*) FROM ds.media").fetchone()[0] >= 1
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM ds.media")
        run_id = store.start_run(conn, "test", {"a": 1})
        store.finish_run(conn, run_id, {"n": 2})
        row = conn.execute("SELECT * FROM analysis_runs WHERE run_id = ?", (run_id,)).fetchone()
        assert row["finished_at"] and row["dataset_built_at"]


def test_resolve_media_and_owners(dataset):
    with store.opened(dataset) as conn:
        assert store.resolve_media(conn, [SHORTCODE, f"https://www.instagram.com/p/{SHORTCODE}/"]) == [MEDIA_PK]
        with pytest.raises(SystemExit):
            store.resolve_media(conn, ["nope"])
        assert store.resolve_owners(conn, ["@Owner_Account"]) == [OWNER]
        assert MEDIA_PK in store.media_of_owners(conn, [OWNER])


def test_report_cli(dataset, capsys):
    main(["--root", str(dataset.root), "analyze", "report"])
    assert "analysis runs" in capsys.readouterr().out
