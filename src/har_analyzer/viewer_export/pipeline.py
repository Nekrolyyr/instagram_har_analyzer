"""Build the ``.netview`` bundle: graph → absorption → communities → sentiment / overlap → layout →
clouds → activation times → media reach → SQLite file."""

import copy
import logging
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ..analysis import config as analysis_config
from ..analysis import store
from ..config import Paths
from ..restructure import whitelist
from ..restructure.export import Pseudonymizer
from . import (SCHEMA_VERSION, absorb, anonymize, clouds, communities, graph, media_files, overlap, reach, sentiment,
               thumbnails, timing)
from .bundle import BundleWriter, blob, read_previous
from .communities import UNCLUSTERED
from .layout import macro
from .layout.run import layout

log = logging.getLogger(__name__)

WHITELIST, INFLUENCER, VERIFIED, PRIVATE, HAS_ABSORBED, NO_COMMUNITY = (1 << i for i in range(6))
FLAG_BITS = {"whitelist": WHITELIST, "influencer": INFLUENCER, "verified": VERIFIED, "private": PRIVATE,
             "has_absorbed": HAS_ABSORBED, "unclustered": NO_COMMUNITY}
COLOURS = {"background": "#14101c", "whitelist": "#ff2a2a", "influencer": "#ff5fc8", "other": "#f2f0f5",
           "positive": "#3ddc84", "negative": "#ff4d4d"}
USER_COLUMNS = ("user_id", "username", "full_name", "biography", "is_verified", "is_private", "follower_count",
                "following_count", "media_count", "profile_fetched")


@dataclass
class ViewerOptions:
    out: Path | None = None
    community_run: int | None = None
    run_communities: bool = False
    influencer_min: int | None = None
    seed: int | None = None
    reuse_layout: Path | None = None
    pseudonymize: bool = False
    anonymize: bool = True
    anonymize_below: int | None = None
    no_text: bool = False
    thumbnails: bool = True
    media_files: bool = True


def _config(paths: Paths, opts: ViewerOptions) -> dict:
    cfg = copy.deepcopy(analysis_config.load(paths.root)["viewer"])
    if opts.influencer_min is not None:
        cfg["influencer_min"] = opts.influencer_min
    if opts.seed is not None:
        cfg["seed"] = opts.seed
    if opts.anonymize_below is not None:
        cfg["anonymize_below"] = opts.anonymize_below
    return cfg


def _known_names(conn) -> dict[str, str]:
    """Lower-case username (current or earlier) → user_id."""
    names = {}
    for name, user_id in conn.execute("SELECT lower(username), user_id FROM ds.username_history "
                                      "UNION ALL SELECT lower(username), user_id FROM ds.users"):
        if name:
            names[name] = user_id
    return names


def _whitelist_ids(conn, paths: Paths) -> set[str]:
    names = whitelist.load(paths.whitelist) or []
    ids = set()
    for name in names:
        ids |= {r[0] for r in conn.execute(
            "SELECT user_id FROM ds.users WHERE lower(username) = ? "
            "UNION SELECT user_id FROM ds.username_history WHERE lower(username) = ?", (name, name))}
    return ids


def _keep_colours(comms: list, visible_users: list[str], previous: dict) -> None:
    """Give a community the colour of the earlier community it overlaps most (Jaccard >= 0.3)."""
    taken = set()
    for c in comms:
        users = {visible_users[i] for i in c.members}
        best, best_j = None, 0.3
        for pid, (colour, members) in previous.items():
            if pid in taken:
                continue
            j = len(users & members) / len(users | members)
            if j >= best_j:
                best, best_j = pid, j
        if best is not None:
            taken.add(best)
            c.colour = previous[best][0]


def run(paths: Paths, opts: ViewerOptions) -> Path:
    started = time.monotonic()
    cfg = _config(paths, opts)
    if opts.run_communities:
        from ..analysis import communities as community_analysis

        opts.community_run = community_analysis.run(paths)["run_id"]
    out = opts.out or paths.export / "viewer" / "network.netview"
    pseudo = Pseudonymizer() if opts.pseudonymize else None

    with store.opened(paths) as conn:
        run_id = opts.community_run or communities.latest_run(conn)
        if run_id is None:
            raise SystemExit("no communities run in data/04_analysis.sqlite – run 'har-analyzer analyze communities' "
                             "first, or pass --run-communities")
        users = {r["user_id"]: dict(r) for r in conn.execute(f"SELECT {', '.join(USER_COLUMNS)} FROM ds.users")}
        whitelist_ids = _whitelist_ids(conn, paths)
        influencer_ids = {u for u, r in users.items() if (r["follower_count"] or 0) > cfg["influencer_min"]}
        anon = None
        if opts.anonymize and not pseudo:
            anon = anonymize.Anonymizer(users, cfg["anonymize_below"],
                                        anonymize.load_salt(paths.data / "viewer_anonymize.salt"), _known_names(conn))
            log.info("Anonymising %d accounts with fewer than %d followers", len(anon.hidden), anon.below)
        hide_id = pseudo or (anon.user_id if anon else (lambda v: v))

        def hide_name(user_id, name):
            if pseudo:
                return "u_" + pseudo(name) if name else name
            return anon.username(user_id, name) if anon else name

        hide_profile = (lambda u: True) if pseudo else (anon.hides if anon else (lambda u: False))
        hide_text = anon.text if anon else (lambda v: v)

        g = graph.build(conn)
        log.info("User graph: %d users, %d linked pairs", g.n, len(g.links))
        protected_users = whitelist_ids | influencer_ids
        protected = {g.index[u] for u in protected_users if u in g.index}
        extra = sorted(u for u in protected_users if u not in g.index and u in users)
        followers = {i: users.get(u, {}).get("follower_count") or 0 for i, u in enumerate(g.ids)}
        absorption = absorb.absorb(g, protected, followers, extra_nodes=list(range(g.n, g.n + len(extra))))

        def user_of(gi: int) -> str:
            return g.ids[gi] if gi < g.n else extra[gi - g.n]

        visible_users = [user_of(gi) for gi in absorption.visible]
        n = len(visible_users)
        node_of_user = {user_of(gi): node for gi, node in absorption.node_of.items()}
        log.info("Absorption: %d visible nodes, %d leaves absorbed", n, len(absorption.host))

        whitelist_nodes = {node_of_user[u] for u in whitelist_ids
                           if u in node_of_user and not absorption.is_absorbed(g.index.get(u, -1))}
        community_of, comms = communities.assign(conn, run_id, visible_users, whitelist_nodes, cfg)
        previous_pos, previous_comms = ({}, {})
        if opts.reuse_layout:
            previous_pos, previous_comms = read_previous(opts.reuse_layout)
            _keep_colours(comms, [hide_id(u) for u in visible_users], previous_comms)

        sent = sentiment.compute(conn, node_of_user, community_of, cfg)
        community_of_g = {gi: community_of[absorption.node_of[gi]] for gi in range(g.n)
                          if community_of[absorption.node_of[gi]] != UNCLUSTERED}
        ov = overlap.compute(g, cfg["edge_weights"], community_of_g, len(comms), cfg["overlap_alpha"])

        # ---------------------------------------------------------- visible graph
        absorbed_count = np.zeros(n, dtype=np.int64)
        for h, leaves in absorption.absorbed.items():
            absorbed_count[absorption.node_of[h]] = len(leaves)
        radius = cfg["size_base"] * (1 + cfg["size_k"] * np.sqrt(absorbed_count))
        edges = [(absorption.node_of[a], absorption.node_of[b], link) for (a, b), link in g.links.items()
                 if not absorption.is_absorbed(a) and not absorption.is_absorbed(b)]
        edges.sort(key=lambda e: (e[0], e[1]))
        src = np.array([e[0] for e in edges], dtype=np.int64)
        dst = np.array([e[1] for e in edges], dtype=np.int64)
        weight = np.array([e[2].weight(cfg["edge_weights"]) for e in edges])
        community_arr = np.array(community_of, dtype=np.int64)
        members = [np.array(c.members, dtype=np.int64) for c in comms]
        mean_sent = [5.0 if c.is_source else (sent.community[c.id].mean if c.id in sent.community else None)
                     for c in comms]

        previous = None
        if previous_pos:
            previous = {i: previous_pos[hide_id(u)] for i, u in enumerate(visible_users)
                        if hide_id(u) in previous_pos}
            log.info("Reusing %d of %d positions from %s", len(previous), n, opts.reuse_layout)
        pos, centres, sphere_r = layout(src, dst, weight, radius, community_arr, members, ov,
                                        macro.symmetric_sentiment(sent.matrix), mean_sent, cfg, previous)
        community_clouds = []
        for c, m, centre, sr in zip(comms, members, centres, sphere_r):
            k = clouds.core(pos[m], centre, sr)
            community_clouds.append(clouds.build(pos[m][k], radius[m][k], cfg["cloud_splats"], cfg["seed"] + c.id))

        # ---------------------------------------------------------- time
        t_all, kind_all = timing.activation(g, timing.exact_times(conn), extra)
        t0 = timing.epoch(t_all)
        node_t = np.array([t_all[gi] for gi in absorption.visible])
        node_kind = np.array([kind_all[gi] for gi in absorption.visible], dtype=np.uint8)

        authors: dict[str, set[str]] = {}
        for media_pk, user_id in conn.execute("SELECT media_pk, user_id FROM ds.media_authors "
                                              "UNION SELECT media_pk, owner_id FROM ds.media WHERE owner_id IS NOT NULL"):
            authors.setdefault(media_pk, set()).add(user_id)
        media_reach = reach.compute(conn, g, absorption, authors)
        reach_times = [t for r in media_reach.values() for d in (r.direct, r.hop) for t in d.values()
                       if math.isfinite(t)]
        finite = t_all[np.isfinite(t_all)]
        t_max = max([float(finite.max()) if len(finite) else float(t0), *reach_times])

        # ---------------------------------------------------------- write
        writer = BundleWriter(out)
        info = store.build_info(conn)
        extent = float(np.linalg.norm(pos, axis=1).max() + radius.max()) if n else 1.0
        writer.meta(schema_version=SCHEMA_VERSION, built_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    dataset_built_at=info.get("built_at"), whitelist_sha256=info.get("whitelist_sha256"),
                    community_run_id=run_id, influencer_min=cfg["influencer_min"], t0=t0, t_min=0.0,
                    t_max=t_max - t0, node_count=n, edge_count=len(edges), pseudonymized=bool(pseudo),
                    anonymized_below=anon.below if anon else None,
                    no_text=opts.no_text, colours=COLOURS, size_base=cfg["size_base"], size_k=cfg["size_k"],
                    sentiment_prompt=sent.prompt_hash, stance_prompt=sent.stance_prompt_hash,
                    edge_types=graph.TYPE_BITS, flags=FLAG_BITS, extent=extent,
                    absorbed_total=len(absorption.host))

        flags = np.zeros(n, dtype=np.uint8)
        for i, u in enumerate(visible_users):
            r = users.get(u, {})
            f = 0
            if u in whitelist_ids:
                f |= WHITELIST
            if u in influencer_ids:
                f |= INFLUENCER
            if r.get("is_verified"):
                f |= VERIFIED
            if r.get("is_private"):
                f |= PRIVATE
            if absorbed_count[i]:
                f |= HAS_ABSORBED
            if community_of[i] == UNCLUSTERED:
                f |= NO_COMMUNITY
            flags[i] = f
        rel = lambda t: t - t0 if math.isfinite(t) else math.inf   # noqa: E731
        writer.array("position", pos.astype(np.float32).ravel(), "f4", 3)
        writer.array("radius", radius, "f4")
        writer.array("absorbed_count", absorbed_count, "u4")
        writer.array("community", community_arr, "u2")
        writer.array("flags", flags, "u1")
        writer.array("t_act", [rel(t) for t in node_t], "f4")
        writer.array("t_kind", node_kind, "u1")
        writer.array("label_priority", [users.get(u, {}).get("follower_count") or 0 for u in visible_users], "f4")
        writer.array("edge_src", src, "u4")
        writer.array("edge_dst", dst, "u4")
        writer.array("edge_types", [e[2].types for e in edges], "u1")
        writer.array("edge_dir", [e[2].direction for e in edges], "u1")
        writer.array("edge_weight", weight, "f4")
        writer.array("edge_t", [rel(e[2].t_lb) if e[2].t_lb is not None else math.nan for e in edges], "f4")
        order = np.argsort(np.concatenate([src, dst]), kind="stable")
        endpoints = np.concatenate([dst, src])[order]
        edge_ids = np.concatenate([np.arange(len(src)), np.arange(len(src))])[order]
        offsets = np.zeros(n + 1, dtype=np.int64)
        np.add.at(offsets, np.concatenate([src, dst]) + 1, 1)
        writer.array("adj_offsets", np.cumsum(offsets), "u4")
        writer.array("adj_nodes", endpoints, "u4")
        writer.array("adj_edges", edge_ids, "u4")
        absorbed_times: list[list[float]] = [[] for _ in range(n)]
        absorbed_rows = []
        for h, leaves in absorption.absorbed.items():
            host = absorption.node_of[h]
            for leaf in leaves:
                absorbed_times[host].append(rel(t_all[leaf]))
                link = graph.link(g, leaf, h)
                forward = bool(link.direction & (graph.FORWARD if leaf < h else graph.BACKWARD))
                backward = bool(link.direction & (graph.BACKWARD if leaf < h else graph.FORWARD))
                leaf_user = g.ids[leaf]
                absorbed_rows.append((host, hide_id(leaf_user),
                                      hide_name(leaf_user, users.get(leaf_user, {}).get("username")),
                                      link.types, (1 if forward else 0) | (2 if backward else 0),
                                      int(t_all[leaf]) if math.isfinite(t_all[leaf]) else None, int(kind_all[leaf])))
        offsets = np.cumsum([0] + [len(t) for t in absorbed_times])
        writer.array("absorbed_offsets", offsets, "u4")
        writer.array("absorbed_t", [t for ts in absorbed_times for t in sorted(ts)], "f4")
        writer.rows("absorbed", absorbed_rows)

        degree = [len(g.neighbours[gi]) if gi < g.n else 0 for gi in absorption.visible]
        node_rows = []
        for i, u in enumerate(visible_users):
            r = users.get(u, {"user_id": u})
            s = sent.node.get(i)
            node_rows.append((
                i, hide_id(u), hide_name(u, r.get("username")),
                None if hide_profile(u) else r.get("full_name"), None if hide_profile(u) else r.get("biography"),
                r.get("is_verified"), r.get("is_private"), r.get("follower_count"), r.get("following_count"),
                r.get("media_count"), r.get("profile_fetched"),
                None if community_of[i] == UNCLUSTERED else community_of[i], int(flags[i]), int(absorbed_count[i]),
                degree[i], int(node_t[i]) if math.isfinite(node_t[i]) else None, int(node_kind[i]),
                None if s is None else round(s.mean, 4), None if s is None else s.n))
        writer.rows("nodes", node_rows)

        def hide_media(media_pk):
            return anon.media_pk(media_pk, authors.get(media_pk, set())) if anon else media_pk

        hidden_codes = {code for media_pk, code in conn.execute("SELECT media_pk, code FROM ds.media")
                        if hide_media(media_pk) != media_pk} if anon else set()

        def hide_feature(label):   # communities.FEATURE_LABELS: "follows @name", "post CODE", …
            if label.startswith("post ") and label[5:] in hidden_codes:
                return "post of an anonymised account"
            return anon.text(label)

        comm_rows = []
        for c, cloud, centre, sr in zip(comms, community_clouds, centres, sphere_r):
            s = sent.community.get(c.id)
            label, top_users, top_features, name = c.label, c.top_users, c.top_features, c.name
            if anon:
                top_users = [anon.handle(name) for name in top_users]
                top_features = [hide_feature(f) for f in top_features]
                name = anon.text(name)
                if not c.is_source:
                    label = ", ".join(top_users[:3]) or label
            comm_rows.append((
                c.id, c.source_id, label if not pseudo or c.is_source else f"Community {c.id + 1}", c.colour,
                int(c.is_source), len(c.members), int(len(c.members) + absorbed_count[c.members].sum()),
                *map(float, cloud.centre), cloud.radius, float(sr), blob(cloud.covariance.ravel(), "f4"),
                cloud.splats.astype("<f4").tobytes(), None if s is None else round(s.mean, 4),
                None if s is None else s.n,
                None if pseudo else _json(top_users), None if pseudo else _json(top_features),
                None if pseudo else name))
        writer.rows("communities", comm_rows)
        writer.rows("community_sentiment", [(a, b, round(s.mean, 4), s.n, round(s.std, 4))
                                            for (a, b), s in sorted(sent.matrix.items())])
        writer.rows("community_overlap", [(a, b, round(o.overlap, 5), round(o.cross, 5), round(o.jaccard, 5))
                                          for (a, b), o in sorted(ov.items())])

        # ---------------------------------------------------------- media, reach, comments
        media_sent: dict[str, sentiment.Stat] = {}
        comment_rows = []
        for comment_pk, user_id, media_pk, parent, created_at, text in conn.execute(
                "SELECT comment_pk, user_id, media_pk, parent_comment_pk, created_at, text FROM ds.comments"):
            score = sent.comment_scores.get(comment_pk)
            if score is not None:
                media_sent.setdefault(media_pk, sentiment.Stat()).add(score)
            node = node_of_user.get(user_id)
            if node is None:
                continue
            comment_rows.append((comment_pk, hide_id(user_id), node, hide_media(media_pk), parent, created_at,
                                 None if opts.no_text else hide_text(text), score, sent.relevance.get(comment_pk)))
        writer.rows("comments", comment_rows)

        index = thumbnails.Index(paths.data / "media") if opts.thumbnails or opts.media_files else None
        thumbs = index if opts.thumbnails else None
        files = media_files.Exporter(index, out.parent / "media") if opts.media_files else None
        media_rows, reach_rows, file_rows = [], [], []
        for media_pk, code, owner_id, kind, taken_at, caption, likes, n_comments in conn.execute(
                "SELECT media_pk, code, owner_id, kind, taken_at, caption, like_count, comment_count FROM ds.media"):
            owner_g = g.index.get(owner_id)
            owner_idx = node_of_user.get(owner_id) if owner_g is None or not absorption.is_absorbed(owner_g) else None
            s = media_sent.get(media_pk)
            public_pk = hide_media(media_pk)
            media_rows.append((public_pk, None if public_pk != media_pk else code, owner_idx,
                               hide_name(owner_id, users.get(owner_id, {}).get("username")), kind,
                               taken_at, None if opts.no_text else hide_text(caption), likes, n_comments,
                               None if s is None else round(s.mean, 4), None if s is None else s.n,
                               thumbs.thumbnail(code, cfg["thumbnail_px"]) if thumbs else None))
            if files:
                file_rows += files.export(code, public_pk)
            r = media_reach.get(media_pk, reach.MediaReach())
            d_idx, d_t, h_idx, h_t = r.arrays(t0)
            reach_rows.append((public_pk, d_idx.tobytes(), d_t.tobytes(), h_idx.tobytes(), h_t.tobytes(),
                               len(d_idx), len(h_idx), r.absorbed_reached))
        writer.rows("media", media_rows)
        writer.rows("media_reach", reach_rows)
        writer.rows("media_files", file_rows)
        if files:
            log.info("Media files: %d of %d posts, %d files (%d written) in %s",
                     len({r[0] for r in file_rows}), len(media_rows), len(file_rows), files.written, files.dir)
        writer.rows("timeline", timing.histogram(t_all, kind_all))
        path = writer.close()

    log.info("Viewer bundle written to %s (%.1f MB, %d nodes, %d edges, %d communities, %d media, %.0fs)",
             path, path.stat().st_size / 1e6, n, len(edges), len(comms), len(media_rows), time.monotonic() - started)
    return path


def _json(value) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)
