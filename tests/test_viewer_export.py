import math
import sqlite3

import numpy as np
import pytest
from conftest import small_dataset

from har_analyzer.analysis import store
from har_analyzer.config import Paths
from har_analyzer.viewer_export import absorb, anonymize, graph, reach, sentiment, thumbnails, timing
from har_analyzer.viewer_export.communities import UNCLUSTERED, palette
from har_analyzer.viewer_export.layout import fa3d, macro, no_overlap
from har_analyzer.viewer_export.pipeline import ViewerOptions, run

FG = "following_list"
T0 = 1_790_000_000


def _graph(pairs, n=None) -> graph.UserGraph:
    ids = [f"u{i}" for i in range(n or 1 + max(max(p[:2]) for p in pairs))]
    links, nbrs = {}, [set() for _ in ids]
    for a, b, *t in pairs:
        key = (min(a, b), max(a, b))
        links[key] = graph.Link(types=graph.FOLLOW, direction=graph.FORWARD, counts={"follow": 1},
                                t_lb=t[0] if t else None)
        nbrs[a].add(b)
        nbrs[b].add(a)
    return graph.UserGraph(ids, {u: i for i, u in enumerate(ids)}, links, nbrs)


# ---------------------------------------------------------------- absorption
def test_leaves_are_absorbed_into_their_only_neighbour():
    g = _graph([(0, 1), (0, 2), (0, 3), (1, 2)])         # 3 is a leaf of 0
    a = absorb.absorb(g, protected=set(), followers={})
    assert a.host == {3: 0}
    assert a.visible == [0, 1, 2]
    assert a.node_of[3] == a.node_of[0]


def test_protected_leaves_stay_and_absorption_runs_once():
    g = _graph([(0, 1), (1, 2), (2, 3)])                 # chain: only the ends are leaves
    a = absorb.absorb(g, protected={3}, followers={})
    assert a.host == {0: 1}                              # 3 is protected, 1 is not absorbed in a second pass
    assert a.absorbed == {1: [0]}


def test_isolated_pair_keeps_the_user_with_more_followers():
    g = _graph([(0, 1)])
    a = absorb.absorb(g, protected=set(), followers={0: 5, 1: 50})
    assert a.host == {0: 1}
    assert a.visible == [1]


# ---------------------------------------------------------------- time
def test_activation_is_exact_or_one_hop_derived():
    # 0 has an exact time; 1 is its neighbour (derived); 2 is two hops away (none)
    g = _graph([(0, 1), (1, 2)])
    t, kind = timing.activation(g, {"u0": T0})
    assert list(kind) == [timing.EXACT, timing.DERIVED, timing.NONE]
    assert t[1] == T0 and math.isinf(t[2])


def test_derived_time_respects_the_link_lower_bound():
    g = _graph([(0, 1, T0 + 500), (0, 2)])               # 1 liked a post published at T0 + 500
    t, _ = timing.activation(g, {"u0": T0})
    assert t[1] == T0 + 500 and t[2] == T0


def test_histogram_counts_days():
    rows = timing.histogram(np.array([0.0, 10.0, 86400 * 2, math.inf]),
                            np.array([timing.EXACT, timing.DERIVED, timing.EXACT, timing.NONE]))
    assert [(e, d) for _, e, d in rows] == [(1, 1), (0, 0), (1, 0)]


# ---------------------------------------------------------------- layout
def test_forceatlas2_is_deterministic_and_separates_components():
    rng = np.random.default_rng(1)
    pos = rng.normal(size=(8, 3))
    src = np.array([0, 1, 2, 4, 5, 6])
    dst = np.array([1, 2, 3, 5, 6, 7])
    w = np.ones(6)
    a = fa3d.forceatlas2(pos, src, dst, w, 200)
    b = fa3d.forceatlas2(pos, src, dst, w, 200)
    assert np.allclose(a, b)
    within = np.linalg.norm(a[0] - a[1])
    assert within < np.linalg.norm(a[0:4].mean(0) - a[4:8].mean(0))


def test_fixed_nodes_do_not_move():
    pos = np.array([[0.0, 0, 0], [1, 0, 0], [5, 5, 5]])
    out = fa3d.forceatlas2(pos, np.array([0]), np.array([1]), np.ones(1), 20, fixed=np.array([True, False, True]))
    assert np.allclose(out[[0, 2]], pos[[0, 2]])


def test_overlap_removal_leaves_no_overlap():
    rng = np.random.default_rng(3)
    pos = rng.normal(size=(200, 3)) * 2
    radius = rng.uniform(0.5, 2.0, size=200)
    out, left = no_overlap.remove(pos, radius, 0.2)
    assert left == 0
    assert len(no_overlap.overlapping_pairs(out, radius, 0.2)) == 0


def test_macro_places_overlapping_communities_closer():
    radius = np.ones(3)
    ov = {(0, 1): type("O", (), {"overlap": 0.6})()}
    x = macro.place(radius, ov, {}, [None] * 3, push=1.0, pull=0.4, axis=0.0, seed=1, steps=1500)
    d01 = np.linalg.norm(x[0] - x[1])
    assert d01 < 1.2                                    # target (1 + 1) * (1 - 0.6) = 0.8
    assert np.linalg.norm(x[0] - x[2]) > d01 and np.linalg.norm(x[1] - x[2]) > d01


def test_macro_keeps_hostile_communities_apart():
    radius = np.ones(2)
    ov = {(0, 1): type("O", (), {"overlap": 0.5})()}
    calm = macro.place(radius, ov, {}, [None, None], push=1.0, pull=0.0, axis=0.0, seed=1, steps=1500)
    hostile = macro.place(radius, ov, {(0, 1): -5.0}, [None, None], push=1.0, pull=0.0, axis=0.0, seed=1,
                          steps=1500)
    assert np.linalg.norm(hostile[0] - hostile[1]) > 1.5 * np.linalg.norm(calm[0] - calm[1])


def test_palette_avoids_reserved_hues():
    import colorsys

    for colour in palette(40):
        r, g, b = (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
        hue = colorsys.rgb_to_hls(r, g, b)[0] * 360
        assert 20 <= hue <= 290


# ---------------------------------------------------------------- dataset based
def _dataset(tmp_path) -> Paths:
    """Owner O (whitelist) posts M1; A, B, C like it; A and B comment; D follows A; E follows D.

    Community 1 = A, B; community 2 = C, D. F is a leaf following O.
    """
    (tmp_path / "post_whitelist.txt").write_text("owner\n", encoding="utf-8")
    (tmp_path / "analysis.toml").write_text("[viewer]\nmin_community_size = 1\nsentiment_min_n = 1\n"
                                            "community_iterations = 30\nglobal_iterations = 20\n", encoding="utf-8")
    users = [("O", "owner", 50000), ("A", "a", 10), ("B", "b", 10), ("C", "c", 10), ("D", "d", 10),
             ("E", "e", 10), ("F", "f", 10), ("I", "influencer", 20000)]
    paths = small_dataset(
        Paths(root=tmp_path), users=users,
        media=[("M1", "CODE1", "O", "caption")],
        media_authors=[("M1", "O", "owner")],
        likes=[("M1", "A"), ("M1", "B"), ("M1", "C")],
        comments=[("c1", "M1", "A", None, "great"), ("c2", "M1", "B", None, "bad"), ("c3", "M1", "C", "c1", "no")],
        follows=[("D", "A", FG), ("E", "D", FG), ("F", "O", FG), ("A", "B", FG), ("C", "D", FG), ("I", "O", FG)])
    conn = sqlite3.connect(paths.dataset_db)
    conn.execute("UPDATE media SET taken_at = ?", (T0,))
    for pk, offset in (("c1", 100), ("c2", 200), ("c3", 300)):
        conn.execute("UPDATE comments SET created_at = ? WHERE comment_pk = ?", (T0 + offset, pk))
    conn.commit()
    conn.close()
    with store.opened(paths) as conn:
        run_id = store.start_run(conn, "communities", {})
        conn.executemany("INSERT INTO community_membership VALUES (?, ?, ?, 1, 1.0, 3, NULL)",
                         [(run_id, u, cid) for u, cid in (("A", 1), ("B", 1), ("C", 2), ("D", 2))])
        conn.executemany("INSERT INTO community_summary VALUES (?, ?, 2, 1.0, 1.0, NULL, '[]', ?, 0)",
                         [(run_id, 1, '["a", "b"]'), (run_id, 2, '["c", "d"]')])
        conn.execute("INSERT INTO prompts VALUES ('h1', 'sentiment', 't', '{}', '2026-01-01', '2026-01-01')")
        conn.executemany("INSERT INTO comment_ratings VALUES (?, 'sentiment', 'h1', ?, 'ok', '', 1, ?)",
                         [("c1", 4.0, run_id), ("c2", -3.0, run_id), ("c3", -5.0, run_id)])
        store.finish_run(conn, run_id, {})
    return paths


@pytest.fixture
def viewer_dataset(tmp_path) -> Paths:
    return _dataset(tmp_path)


def test_graph_links_users_through_posts(viewer_dataset):
    with store.opened(viewer_dataset) as conn:
        g = graph.build(conn)
    link = graph.link(g, g.index["A"], g.index["O"])
    assert link.types == graph.LIKE | graph.COMMENT
    assert link.t_exact == T0 + 100 and link.t_lb == T0
    reply = graph.link(g, g.index["C"], g.index["A"])
    assert reply.types & graph.REPLY


def test_reach_excludes_authors_and_adds_one_hop(viewer_dataset):
    with store.opened(viewer_dataset) as conn:
        g = graph.build(conn)
        a = absorb.absorb(g, {g.index["O"]}, {})
        r = reach.compute(conn, g, a, {"M1": {"O"}})["M1"]
    node = {g.ids[gi]: n for gi, n in a.node_of.items()}
    assert set(r.direct) == {node["A"], node["B"], node["C"]}
    assert r.direct[node["A"]] == T0                     # the like (>= publish time) precedes the comment
    assert node["D"] in r.hop and node["O"] not in r.hop  # the author passes nothing on
    assert r.absorbed_reached == 0                        # E (absorbed into D) is two hops away
    assert node["F"] not in r.hop                         # F only links to the author


def test_sentiment_matrix_uses_post_authors_and_reply_parents(viewer_dataset):
    with store.opened(viewer_dataset) as conn:
        g = graph.build(conn)
        a = absorb.absorb(g, {g.index["O"]}, {})
        node_of_user = {g.ids[gi]: n for gi, n in a.node_of.items()}
        community_of = [UNCLUSTERED] * len(a.visible)
        for u, c in (("A", 0), ("B", 0), ("C", 1), ("D", 1)):
            community_of[node_of_user[u]] = c
        result = sentiment.compute(conn, node_of_user, community_of,
                                   {"sentiment_prompt": "", "sentiment_min_n": 1})
    assert result.matrix[(1, 0)].mean == -5.0             # C replied to A
    assert (0, 1) not in result.matrix
    assert result.community[0].mean == pytest.approx(0.5)


def test_pipeline_writes_a_complete_bundle(viewer_dataset):
    out = run(viewer_dataset, ViewerOptions(thumbnails=False, anonymize=False))
    conn = sqlite3.connect(out)
    meta = dict(conn.execute("SELECT key, value FROM meta"))
    n = int(meta["node_count"])
    arrays = {name: (length, size, data) for name, length, size, data in
              conn.execute("SELECT name, length, item_size, data FROM arrays")}
    assert arrays["position"][0] == n and len(arrays["position"][2]) == n * 12
    assert arrays["adj_offsets"][0] == n + 1
    names = dict(conn.execute("SELECT username, flags FROM nodes"))
    assert "f" not in names and "e" not in names          # leaves absorbed
    assert names["owner"] & 1 and names["owner"] & 2      # whitelist and influencer
    assert names["influencer"] & 2                        # protected leaf stays visible
    assert sorted(conn.execute("SELECT username FROM absorbed")) == [("e",), ("f",)]   # leaves of D and O
    communities = conn.execute("SELECT label, is_source FROM communities ORDER BY id").fetchall()
    assert ("Source accounts", 1) in communities          # the unclustered owner
    reach_row = conn.execute("SELECT direct_count, hop_count FROM media_reach WHERE media_pk = 'M1'").fetchone()
    assert reach_row[0] == 3
    pos = np.frombuffer(arrays["position"][2], dtype="<f4").reshape(-1, 3)
    radius = np.frombuffer(arrays["radius"][2], dtype="<f4")
    assert len(no_overlap.overlapping_pairs(pos.astype(float), radius.astype(float), 0.39)) == 0
    assert conn.execute("SELECT COUNT(*) FROM timeline").fetchone()[0] >= 1
    conn.close()


def test_pipeline_exports_the_llm_names(viewer_dataset, tmp_path):
    with store.opened(viewer_dataset) as conn:
        run_id = conn.execute("SELECT MAX(run_id) FROM analysis_runs").fetchone()[0]
        conn.executemany("INSERT INTO community_names VALUES (?, ?, ?, ?, '', 'h', 'm', '2026-01-01')",
                         [(run_id, 1, "Fans of @a", "ok"), (run_id, 2, None, "error")])
        conn.commit()
    plain = sqlite3.connect(run(viewer_dataset, ViewerOptions(out=tmp_path / "p.netview", thumbnails=False,
                                                              anonymize=False)))
    rows = dict(plain.execute("SELECT source_id, name FROM communities"))
    assert rows[1] == "Fans of @a" and rows[2] is None and rows[None] is None   # source community: no name
    anon = sqlite3.connect(run(viewer_dataset, ViewerOptions(out=tmp_path / "a.netview", thumbnails=False)))
    name = anon.execute("SELECT name FROM communities WHERE source_id = 1").fetchone()[0]
    assert name.startswith("Fans of @u_")                                       # @handles anonymised
    pseudo = sqlite3.connect(run(viewer_dataset, ViewerOptions(out=tmp_path / "s.netview", thumbnails=False,
                                                               pseudonymize=True)))
    assert pseudo.execute("SELECT COUNT(name) FROM communities").fetchone()[0] == 0


def test_pipeline_is_deterministic_and_pseudonymizes(viewer_dataset, tmp_path):
    a = run(viewer_dataset, ViewerOptions(out=tmp_path / "a.netview", thumbnails=False))
    b = run(viewer_dataset, ViewerOptions(out=tmp_path / "b.netview", thumbnails=False, pseudonymize=True,
                                          no_text=True))
    pa = sqlite3.connect(a).execute("SELECT data FROM arrays WHERE name = 'position'").fetchone()[0]
    cb = sqlite3.connect(b)
    assert pa == cb.execute("SELECT data FROM arrays WHERE name = 'position'").fetchone()[0]
    assert all(u.startswith("u_") for (u,) in cb.execute("SELECT username FROM nodes"))
    assert cb.execute("SELECT COUNT(*) FROM comments WHERE text IS NOT NULL").fetchone()[0] == 0


def test_anonymizer_hides_small_and_unknown_accounts():
    users = {"S": {"follower_count": 9999}, "B": {"follower_count": 10000}, "N": {"follower_count": None}}
    anon = anonymize.Anonymizer(users, 10000, "salt", {"small": "S", "big": "B"})
    assert [anon.hides(u) for u in ("S", "B", "N", "X")] == [True, False, True, True]
    assert anon.user_id("B") == "B" and anon.user_id("S") not in ("S", None)
    assert anon.username("B", "big") == "big" and anon.username("S", "small").startswith("u_")
    text = anon.text("thanks @small, @big and @stranger. mail a@b.ch")
    assert "@small" not in text and "@big and" in text and "@stranger" not in text
    assert text.endswith(". mail a@b.ch")                      # sentence dot kept, e-mail left alone
    assert anon.handle("Small") == anon.username("S", "small")
    assert anon.media_pk("P", {"B"}) == "P" and anon.media_pk("P", {"B", "S"}) != "P"
    assert anon.media_pk("P", set()) != "P"


def test_pipeline_anonymizes_small_accounts(viewer_dataset, tmp_path, caplog):
    conn = sqlite3.connect(viewer_dataset.dataset_db)
    conn.execute("UPDATE comments SET text = 'thanks @b and @owner' WHERE comment_pk = 'c1'")
    conn.commit()
    conn.close()
    a = run(viewer_dataset, ViewerOptions(out=tmp_path / "a.netview", thumbnails=False))
    cb = sqlite3.connect(a)
    nodes = {name: (user_id, full_name) for user_id, name, full_name in
             cb.execute("SELECT user_id, username, full_name FROM nodes")}
    assert nodes["owner"][0] == "O" and nodes["influencer"][0] == "I"   # >= 10000 followers stay
    hidden = {name: v for name, v in nodes.items() if name not in ("owner", "influencer")}
    assert len(hidden) == 4 and all(name.startswith("u_") for name in hidden)
    assert not {user_id for user_id, _ in hidden.values()} & set("ABCDEF")
    assert all(full_name is None for _, full_name in hidden.values())
    assert all(u.startswith("u_") for (u,) in cb.execute("SELECT username FROM absorbed"))
    assert not {u for (u,) in cb.execute("SELECT user_id FROM comments")} & set("ABC")
    text = cb.execute("SELECT text FROM comments WHERE comment_pk = 'c1'").fetchone()[0]
    assert "@owner" in text and "@b " not in text
    assert cb.execute("SELECT code FROM media WHERE media_pk = 'M1'").fetchone()[0] == "CODE1"  # owner is public
    labels = [label for (label,) in cb.execute("SELECT label FROM communities WHERE is_source = 0")]
    assert labels and not any(name in label.split(", ") for label in labels for name in "abcd")
    assert cb.execute("SELECT value FROM meta WHERE key = 'anonymized_below'").fetchone()[0] == "10000"
    # the salt is kept, so ids are stable across exports and --reuse-layout finds every node
    caplog.set_level("INFO")
    b = run(viewer_dataset, ViewerOptions(out=tmp_path / "b.netview", thumbnails=False, reuse_layout=a))
    ids = [sorted(sqlite3.connect(p).execute("SELECT user_id FROM nodes")) for p in (a, b)]
    assert ids[0] == ids[1]
    assert f"Reusing {len(nodes)} of {len(nodes)} positions" in caplog.text


def test_pipeline_exports_media_files(viewer_dataset, tmp_path, monkeypatch):
    monkeypatch.setattr(thumbnails.shutil, "which", lambda _: None)        # no ffmpeg: video and audio stay apart
    folder = viewer_dataset.data / "media" / "owner"
    folder.mkdir(parents=True)
    for name in ("2026-01-01_CODE1_1.jpg", "2026-01-01_CODE1_2.mp4", "2026-01-01_CODE1_2.audio.m4a",
                 "2026-01-01_OTHER.jpg"):
        (folder / name).write_bytes(name.encode())
    out = run(viewer_dataset, ViewerOptions(out=tmp_path / "v" / "b.netview", thumbnails=False))
    conn = sqlite3.connect(out)
    rows = conn.execute("SELECT * FROM media_files ORDER BY position").fetchall()
    conn.close()
    assert rows == [("M1", 1, "image", "M1_1.jpg", None), ("M1", 2, "video", "M1_2.mp4", "M1_2.audio.m4a")]
    media = tmp_path / "v" / "media"
    assert sorted(p.name for p in media.iterdir()) == ["M1_1.jpg", "M1_2.audio.m4a", "M1_2.mp4"]
    assert (media / "M1_2.mp4").read_bytes() == b"2026-01-01_CODE1_2.mp4"
    run(viewer_dataset, ViewerOptions(out=tmp_path / "v" / "b.netview", thumbnails=False))   # up to date: kept
    no_files = run(viewer_dataset, ViewerOptions(out=tmp_path / "w.netview", thumbnails=False, media_files=False))
    assert sqlite3.connect(no_files).execute("SELECT COUNT(*) FROM media_files").fetchone()[0] == 0
    assert not (tmp_path / "media").exists()


def test_reuse_layout_keeps_positions(viewer_dataset, tmp_path):
    first = run(viewer_dataset, ViewerOptions(out=tmp_path / "a.netview", thumbnails=False))
    second = run(viewer_dataset, ViewerOptions(out=tmp_path / "b.netview", thumbnails=False, reuse_layout=first,
                                               seed=7))
    colours = [sqlite3.connect(p).execute("SELECT colour FROM communities ORDER BY id").fetchall()
               for p in (first, second)]
    assert colours[0] == colours[1]


def test_missing_communities_run_stops(tmp_path):
    paths = small_dataset(Paths(root=tmp_path), users=[("A", "a", 1)], follows=[("A", "B", FG)])
    with pytest.raises(SystemExit, match="analyze communities"):
        run(paths, ViewerOptions(thumbnails=False))
