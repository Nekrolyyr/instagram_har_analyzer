import json

import pytest
from conftest import small_dataset

from har_analyzer.analysis import communities, store
from har_analyzer.config import Paths

FG = "following_list"


def follows_graph(extra=()):
    """A, B, C follow X1-X3; D, E, F follow Y1-Y3; G follows only X1."""
    rows = [(u, x, FG) for u in "ABC" for x in ("X1", "X2", "X3")]
    rows += [(u, y, FG) for u in "DEF" for y in ("Y1", "Y2", "Y3")]
    rows += [("G", "X1", FG), *extra]
    users = sorted({r[0] for r in rows} | {r[1] for r in rows})
    return users, rows


@pytest.fixture
def two_groups(tmp_path):
    users, follows = follows_graph()
    (tmp_path / "analysis.toml").write_text("[communities]\nmax_df = 1.0\n", encoding="utf-8")
    return small_dataset(Paths(root=tmp_path), users=[(u, u.lower(), None) for u in users], follows=follows)


WEIGHTS = {"follows_out": 1.0, "follows_in": 1.0, "engaged_media": 1.0, "engaged_owner": 0.5, "mentions": 0.5}


def test_vectors_cosine_and_min_features(two_groups):
    with store.opened(two_groups) as conn:
        users = communities.load_features(conn, WEIGHTS)
    vectors, _, _ = communities.vectorize(users, 1.0, 3)
    assert "G" not in vectors                                    # only one feature
    pairs = {(a, b): s for a, b, s in communities.similar_pairs(vectors, 0.1)}
    assert pairs[("A", "B")] == pytest.approx(1.0)
    assert ("A", "D") not in pairs                               # nothing shared


def test_hub_feature_is_pruned():
    users = {u: {"o:X": 1.0, "o:H": 1.0, f"o:{u}1": 1.0} for u in "ABC"}
    users.update({u: {"o:Y": 1.0, "o:H": 1.0, f"o:{u}1": 1.0} for u in "DEF"})
    users.update({f"Z{i}": {f"o:z{i}": 1.0} for i in range(4)})   # N = 10, df(o:H) = 6
    kept, _, _ = communities.vectorize(users, 1.0, 1)
    assert any({a, b} == {"A", "D"} for a, b, _ in communities.similar_pairs(kept, 0.01))
    pruned, _, hubs = communities.vectorize(users, 0.5, 1)
    assert hubs == {"o:H"}
    assert not any({a, b} == {"A", "D"} for a, b, _ in communities.similar_pairs(pruned, 0.01))


def test_louvain_and_components_agree_on_clean_groups():
    edges = [("A", "B", 1.0), ("B", "C", 0.9), ("A", "C", 0.8), ("D", "E", 1.0), ("E", "F", 0.9)]
    for method in ("components", "louvain"):
        groups, _ = communities.cluster(edges, method, seed=1)
        assert sorted(sorted(g) for g in groups) == [["A", "B", "C"], ["D", "E", "F"]]


def test_run_stores_communities_and_labels(two_groups, tmp_path):
    result = communities.run(two_groups, graphml=tmp_path / "c.graphml")
    with store.opened(two_groups) as conn:
        member = dict(conn.execute("SELECT user_id, community_id FROM community_membership WHERE run_id = ?",
                                   (result["run_id"],)).fetchall())
        summaries = conn.execute("SELECT * FROM community_summary WHERE run_id = ?", (result["run_id"],)).fetchall()
    assert member["A"] == member["B"] == member["C"] and member["A"] != member["D"]
    assert member["D"] == member["E"] == member["F"]
    labels = [label for s in summaries for label in json.loads(s["top_features"])]
    assert "follows @x1" in labels
    assert (tmp_path / "c.graphml").exists()


def test_threshold_sweep_does_not_store(two_groups, capsys):
    result = communities.run(two_groups, thresholds=[0.5, 0.9])
    assert [r["threshold"] for r in result["sweep"]] == [0.5, 0.9]
    assert "Threshold sweep" in capsys.readouterr().out
    with store.opened(two_groups) as conn:
        assert conn.execute("SELECT COUNT(*) FROM community_membership").fetchone()[0] == 0
