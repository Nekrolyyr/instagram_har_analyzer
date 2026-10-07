import pytest
from conftest import small_dataset

from har_analyzer.analysis import comment_graph, store
from har_analyzer.config import Paths

nx = pytest.importorskip("networkx")


@pytest.fixture
def rated(tmp_path):
    """P1 by O (co-author C): A comments twice (+4, -2), B once (-5), D once (unrated). A follows B."""
    paths = small_dataset(
        Paths(root=tmp_path),
        users=[("O", "gsf_official", 1000), ("C", "coauthor", 10), ("A", "user_a", 5), ("B", "user_b", None),
               ("D", "user_d", None), ("X", "outsider", None)],
        media=[("P1", "code1", "O", "Caption text")],
        media_authors=[("P1", "O", "owner"), ("P1", "C", "coauthor")],
        comments=[("c1", "P1", "A", None, "great"), ("c2", "P1", "A", "c1", "hmm"), ("c3", "P1", "B", None, "bad"),
                  ("c4", "P1", "D", None, "🙏")],
        follows=[("A", "B", "following_list"), ("A", "X", "following_list"), ("O", "A", "followers_list")])
    with store.opened(paths) as conn:
        conn.execute("INSERT INTO prompts VALUES ('h', 'sentiment', 't', '{}', 'x', 'x')")
        conn.executemany("INSERT INTO comment_ratings VALUES (?, 'sentiment', 'h', ?, ?, '', 0, 1)",
                         [("c1", 4.0, "ok"), ("c2", -2.0, "ok"), ("c3", -5.0, "ok"), ("c4", None, "skipped")])
        conn.commit()
    return paths


def test_graph_per_comment(rated, tmp_path):
    g = nx.read_graphml(comment_graph.run(rated, out=tmp_path / "g.graphml"))
    post = g.nodes["m:P1"]
    assert post["type"] == "post" and post["authors"] == "gsf_official, coauthor" and post["caption"] == "Caption text"
    assert post["url"] == "https://www.instagram.com/p/code1/" and post["comments"] == 3
    assert post["mean_sentiment"] == pytest.approx(-1.0)
    assert set(g.nodes) == {"m:P1", "u:A", "u:B"}                  # D unrated, X and O did not comment
    comments = [d for _, _, d in g.edges(data=True) if d["relation"] == "comment"]
    assert sorted(d["weight"] for d in comments) == [-5.0, -2.0, 4.0]
    assert any(d["is_reply"] for d in comments)
    follows = [(u, v) for u, v, d in g.edges(data=True) if d["relation"] == "follows"]
    assert follows == [("u:A", "u:B")]                              # only between users in the graph
    assert g.nodes["u:A"]["comments"] == 2 and g.nodes["u:A"]["mean_sentiment"] == pytest.approx(1.0)


def test_graph_aggregated_unrated_and_pseudonymized(rated, tmp_path):
    g = nx.read_graphml(comment_graph.run(rated, aggregate=True, include_unrated=True, pseudonymize=True,
                                          out=tmp_path / "g.graphml"))
    comments = [d for _, _, d in g.edges(data=True) if d["relation"] == "comment"]
    assert len(comments) == 3                                       # A (2 comments merged), B, D
    assert sorted(d["comments"] for d in comments) == [1, 1, 2]
    unrated = [d for d in comments if not d["rated"]]
    assert len(unrated) == 1 and unrated[0]["weight"] == 0.0
    users = [d for _, d in g.nodes(data=True) if d["type"] == "user"]
    assert all(d["username"].startswith("u_") and "full_name" not in d for d in users)
    assert "user_a" not in (tmp_path / "g.graphml").read_text(encoding="utf-8")


def test_graph_needs_scores(tmp_path):
    paths = small_dataset(Paths(root=tmp_path), users=[("A", "a", None)], media=[("P1", "c", "A", "x")],
                          comments=[("c1", "P1", "A", None, "hi")])
    with pytest.raises(SystemExit, match="analyze comments"):
        comment_graph.run(paths)
