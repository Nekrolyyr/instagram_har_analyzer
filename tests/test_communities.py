import json
from pathlib import Path

import pytest
from conftest import small_dataset

from har_analyzer.analysis import communities, community_names, store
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


def test_unclustered_leaf_joins_the_community_of_its_only_neighbour(two_groups):
    result = communities.run(two_groups)                         # G follows only X1: one feature, a leaf
    assert result["absorbed"] == 1
    with store.opened(two_groups) as conn:
        rows = {r["user_id"]: r for r in conn.execute("SELECT * FROM community_membership WHERE run_id = ?",
                                                      (result["run_id"],))}
        n_absorbed = dict(conn.execute("SELECT community_id, n_absorbed FROM community_summary WHERE run_id = ?",
                                       (result["run_id"],)).fetchall())
    assert rows["G"]["community_id"] == rows["X1"]["community_id"] is not None
    assert rows["G"]["absorbed_via"] == "X1" and rows["G"]["degree"] == 0 and rows["G"]["n_features"] == 1
    assert rows["A"]["absorbed_via"] is None
    assert n_absorbed[rows["X1"]["community_id"]] == 1 and sum(n_absorbed.values()) == 1


def test_no_absorb_and_protected_leaves_stay_unclustered(two_groups):
    off = communities.run(two_groups, absorb_leaves=False)
    two_groups.whitelist.write_text("g\n", encoding="utf-8")       # whitelist accounts are never absorbed
    protected = communities.run(two_groups)
    assert off["absorbed"] == protected["absorbed"] == 0
    with store.opened(two_groups) as conn:
        assert conn.execute("SELECT COUNT(*) FROM community_membership WHERE user_id = 'G'").fetchone()[0] == 0


def test_users_with_two_features_are_clustered(tmp_path):
    users, follows = follows_graph(extra=[("H", "X1", FG), ("H", "X2", FG)])
    (tmp_path / "analysis.toml").write_text("[communities]\nmax_df = 1.0\n", encoding="utf-8")
    paths = small_dataset(Paths(root=tmp_path), users=[(u, u.lower(), None) for u in users], follows=follows)
    result = communities.run(paths)
    with store.opened(paths) as conn:
        member = dict(conn.execute("SELECT user_id, community_id FROM community_membership WHERE run_id = ?",
                                   (result["run_id"],)).fetchall())
    assert member["H"] == member["A"] is not None                # cosine 2 / sqrt(2 * 3) = 0.82
    three = communities.run(paths, min_features=3)
    with store.opened(paths) as conn:
        assert conn.execute("SELECT COUNT(*) FROM community_membership WHERE run_id = ? AND user_id = 'H'",
                            (three["run_id"],)).fetchone()[0] == 0


def test_older_analysis_database_gets_the_new_columns(two_groups):
    import sqlite3

    two_groups.analysis_db.parent.mkdir(parents=True, exist_ok=True)
    old = sqlite3.connect(two_groups.analysis_db)
    old.execute("CREATE TABLE community_membership (run_id INTEGER NOT NULL, user_id TEXT NOT NULL, community_id "
                "INTEGER, degree INTEGER, mean_similarity REAL, n_features INTEGER, PRIMARY KEY (run_id, user_id))")
    old.execute("INSERT INTO community_membership VALUES (99, 'A', 1, 2, 0.9, 3)")
    old.commit()
    old.close()
    result = communities.run(two_groups)
    with store.opened(two_groups) as conn:
        assert conn.execute("SELECT absorbed_via FROM community_membership WHERE run_id = 99 AND user_id = 'A'"
                            ).fetchone()[0] is None
        assert conn.execute("SELECT COUNT(*) FROM community_membership WHERE run_id = ? AND absorbed_via = 'X1'",
                            (result["run_id"],)).fetchone()[0] == 1


def test_threshold_sweep_does_not_store(two_groups, capsys):
    result = communities.run(two_groups, thresholds=[0.5, 0.9])
    assert [r["threshold"] for r in result["sweep"]] == [0.5, 0.9]
    assert "Threshold sweep" in capsys.readouterr().out
    with store.opened(two_groups) as conn:
        assert conn.execute("SELECT COUNT(*) FROM community_membership").fetchone()[0] == 0


# ---------------------------------------------------------------- names (LLM)
class FakeClient:
    """Answers with the next of ``answers`` (then "Group 1", "Group 2", …) and records the prompts."""

    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def health(self):
        pass

    def complete(self, prompt):
        self.prompts.append(prompt)
        return self.answers.pop(0) if self.answers else f"Group {len(self.prompts)}"


def test_parse_strips_prefixes_quotes_and_long_answers():
    assert community_names.parse('Name: "Italian Pro-Palestine Activists".\nThey are…', 40) == \
        "Italian Pro-Palestine Activists"
    assert community_names.parse("\n**Gaza Medics**", 40) == "Gaza Medics"
    assert community_names.parse("Journalists covering the Middle East and North Africa", 30) == \
        "Journalists covering the"
    assert community_names.parse("  ...  ", 40) is None
    assert community_names.parse("Mostly Italian unions. Name: Italian Labour Activists", 40) == \
        "Italian Labour Activists"
    assert community_names.parse("Polish groups, named below.\n\n**Name:** Polish Solidarity", 40) == \
        "Polish Solidarity"


def test_names_are_stored_distinct_and_skipped_on_the_next_run(two_groups):
    result = communities.run(two_groups)
    with store.opened(two_groups) as conn:
        conn.execute("ATTACH DATABASE ? AS w", (str(two_groups.dataset_db),))
        conn.execute("UPDATE w.users SET biography = 'Photographer in Rome', category = 'Artist' WHERE user_id = 'A'")
        conn.commit()
    client = FakeClient("Name: Roman Photographers", "roman photographers")
    out = community_names.run(two_groups, client=client)
    assert out == {"run_id": result["run_id"], "named": 4, "errors": 0, "skipped": 0}
    assert "@a | - | Artist | Photographer in Rome" in client.prompts[0]
    assert "follows @x1" in client.prompts[0] or "follows @y1" in client.prompts[0]
    assert "Names already given" not in client.prompts[0]
    assert "Roman Photographers" in client.prompts[1]              # the second prompt lists the first name
    with store.opened(two_groups) as conn:
        names = community_names.names(conn, result["run_id"])
    assert names[1] == "Roman Photographers"
    assert names[2] == "roman photographers (2)"                     # repeated name made distinct
    again = FakeClient()
    assert community_names.run(two_groups, client=again)["skipped"] == 4 and not again.prompts


def test_only_the_last_names_are_listed():
    from har_analyzer.analysis import config

    cfg = config.load(Path("does-not-exist"))
    cfg["communities"]["naming"]["max_taken"] = 2
    prompt = community_names.render(cfg, [], [], ["First", "Second", "Third"])
    assert "Second; Third" in prompt and "First" not in prompt


def test_unusable_answer_is_an_error_and_retried(two_groups):
    communities.run(two_groups)
    assert community_names.run(two_groups, client=FakeClient("Hikers", "..."))["errors"] == 1
    retry = FakeClient("Climbers")
    assert community_names.run(two_groups, client=retry)["named"] == 1
    assert "Hikers" in retry.prompts[0]


@pytest.fixture
def commented(tmp_path):
    """A, B, C and D follow X1-X2; A, B, C praise O's posts P1 and P2, D insults them."""
    follows = [(u, x, FG) for u in "ABCD" for x in ("X1", "X2")]
    comments = [(f"{u}{p}", p, u, None, "text") for u in "ABCD" for p in ("P1", "P2")]
    paths = small_dataset(Paths(root=tmp_path), users=[(u, u.lower(), None) for u in ("A", "B", "C", "D", "O")],
                          media=[("P1", "p1", "O", ""), ("P2", "p2", "O", "")], follows=follows, comments=comments)
    with store.opened(paths) as conn:
        conn.execute("INSERT INTO prompts VALUES ('h', 'sentiment', 't', '{}', 'x', 'x')")
        conn.executemany("INSERT INTO comment_ratings VALUES (?, 'sentiment', 'h', ?, 'ok', '', 0, 1)",
                         [(c[0], -5.0 if c[2] == "D" else 4.0) for c in comments])
        conn.commit()
    return paths


def test_hostile_comments_push_apart(commented):
    def cosine(k):
        with store.opened(commented) as conn:
            users = communities.load_features(conn, WEIGHTS, k)
        vectors, _, _ = communities.vectorize(users, 1.0, 1)
        return {(a, b): s for a, b, s in communities.similar_pairs(vectors, -1.0)}

    plain, weighted = cosine(0.0), cosine(2.0)
    assert plain[("A", "D")] == pytest.approx(plain[("A", "B")])     # comments count alike
    assert weighted[("A", "B")] == pytest.approx(1.0)
    assert weighted[("A", "D")] < 0.5 * plain[("A", "D")]             # the insults pull D away


def test_hostile_leaf_is_not_absorbed():
    users = {"L1": {"w:H": 1.5}, "L2": {"w:H": -1.0}, "L3": {"o:H": 1.0}}
    assert communities.hostile_leaves(users, {"L1": "H", "L2": "H", "L3": "H"}) == {"L2"}
