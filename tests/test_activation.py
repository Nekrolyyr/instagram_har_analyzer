import json

import pytest
from conftest import small_dataset

from har_analyzer.analysis import activation, report, store
from har_analyzer.config import Paths

FL, FG = "followers_list", "following_list"


@pytest.fixture
def graph(tmp_path):
    """O owns P1 and P2 (P2 co-authored by C). P1: likes A, B; comment D. P2: like A, E.

    followers(O) = A, X1, X2, S3      followers(A) = S1, S2, B      followers(B) = S2, S3, A
    S1 follows D (from S1's following list).  Crosslinks: S1 -> S2, S2 -> S3.
    """
    users = [(u, u.lower(), c) for u, c in
             [("O", 1000), ("C", 50), ("A", 10), ("B", 5), ("D", None), ("E", 2),
              ("X1", None), ("X2", None), ("S1", None), ("S2", None), ("S3", None)]]
    follows = [("A", "O", FL), ("X1", "O", FL), ("X2", "O", FL), ("S3", "O", FL),
               ("S1", "A", FL), ("S2", "A", FL), ("B", "A", FL),
               ("S2", "B", FL), ("S3", "B", FL), ("A", "B", FL),
               ("S1", "D", FG), ("S1", "S2", FG), ("S2", "S3", FG)]
    return small_dataset(
        Paths(root=tmp_path), users=users, follows=follows,
        media=[("P1", "code1", "O", "cap"), ("P2", "code2", "O", "cap")],
        media_authors=[("P1", "O", "owner"), ("P2", "O", "owner"), ("P2", "C", "coauthor")],
        likes=[("P1", "A"), ("P1", "B"), ("P2", "A"), ("P2", "E")],
        comments=[("c1", "P1", "D", None, "hi")])


CFG = {"primary": ["likes", "comments", "reposts"], "include_mentioned": False, "owner_audience": True}


def test_levels_and_metrics_for_one_post(graph):
    with store.opened(graph) as conn:
        m, lv = activation.compute(conn, ["P1"], CFG)
    assert lv["authors"] == {"O"}
    assert lv["e0"] == {"A", "X1", "X2", "S3"}
    assert lv["e1"] == {"A", "B", "D"}
    assert lv["e2"] == {"S1", "S2", "S3"}
    assert (lv["via"]["S1"], lv["via"]["S2"], lv["via"]["S3"]) == (2, 2, 1)
    assert m["primary_in_audience"] == 1 and m["primary_outside_audience"] == 2
    assert m["primary_internal_follows"] == 2                 # A <-> B
    assert m["secondary_new_audience"] == 2                   # S3 already follows O
    assert m["crosslinks"] == 2 and m["crosslink_density"] == pytest.approx(2 / 6, abs=1e-6)
    assert m["secondary_via_2plus"] == 2
    assert m["primary_with_follower_list"] == 2               # D only appears in S1's following list
    assert m["secondary_estimated"] == 15                     # A 10 + B 5, D unknown
    assert m["primary_followers_coverage"] == pytest.approx(6 / 15, abs=1e-6)
    assert m["owner_audience"] == 4 and m["owner_audience_reported"] == 1000
    assert m["activation_users"] == len({"A", "X1", "X2", "S3", "B", "D", "S1", "S2"})


def test_coauthor_is_author_not_primary(graph):
    with store.opened(graph) as conn:
        _, lv = activation.compute(conn, ["P1", "P2"], CFG)
    assert lv["authors"] == {"O", "C"} and lv["e1"] == {"A", "B", "D", "E"}


def test_mentioned_users_optional(graph):
    with store.opened(graph) as conn:
        pass
    import sqlite3
    conn = sqlite3.connect(graph.dataset_db)
    conn.execute("INSERT INTO mentions (source_type, source_pk, media_pk, author_id, mentioned_username, "
                 "mentioned_user_id) VALUES ('comment', 'c1', 'P1', 'D', 'x2', 'X2')")
    conn.commit()
    conn.close()
    with store.opened(graph) as conn:
        assert "X2" not in activation.compute(conn, ["P1"], CFG)[1]["e1"]
        assert "X2" in activation.compute(conn, ["P1"], {**CFG, "include_mentioned": True})[1]["e1"]


def test_run_per_post_overlap_json_and_history(graph, tmp_path, capsys):
    out = tmp_path / "act.json"
    first = activation.run(graph, owners=["o"], per_post=True, out=out)
    assert first["seed_definition"] == "owner:o" and sorted(first["media"]) == ["P1", "P2"]
    pair = first["overlaps"]["P1|P2"] if "P1|P2" in first["overlaps"] else first["overlaps"]["P2|P1"]
    assert pair["jaccard_primary"] == pytest.approx(1 / 4)    # {A,B,D} vs {A,E}
    assert json.loads(out.read_text(encoding="utf-8"))["metrics"]["primary"] == 4
    activation.run(graph, owners=["@O"])
    with store.opened(graph) as conn:
        history = report.activation_history(conn, "owner:o")
        assert [h["metrics"]["primary"] for h in history] == [4, 4]
        levels = dict(conn.execute("SELECT level, COUNT(*) FROM activation_users WHERE run_id = ? GROUP BY level",
                                   (first["run_id"],)).fetchall())
        assert levels[1] == 4
    report.run(graph, history="activation", owners=["o"])
    assert "2 runs" in capsys.readouterr().out


def test_media_seed_definition_is_order_independent(graph):
    with store.opened(graph) as conn:
        assert activation.resolve_seeds(conn, ["code2", "code1"], None, False)[0] == \
               activation.resolve_seeds(conn, ["P1", "P2"], None, False)[0]


def test_graphml(graph, tmp_path):
    pytest.importorskip("networkx")
    path = tmp_path / "g.graphml"
    activation.run(graph, media=["code1"], graphml=path)
    text = path.read_text(encoding="utf-8")
    assert "secondary" in text and "primary" in text and "author" in text
