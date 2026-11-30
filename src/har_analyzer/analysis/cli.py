"""``har-analyzer analyze <subcommand>``: argument parsing for the analysis module."""

import argparse
from pathlib import Path

from ..config import Paths
from . import store


def _report(args, paths: Paths) -> None:
    from . import report

    if args.agreement:
        from .comments import validation

        with store.opened(paths) as conn:
            validation.print_agreement(validation.agreement(conn, args.agreement))
        return
    report.run(paths, limit=args.runs, history=args.history, media=args.media, owners=args.owner,
               all_media=args.all)


def _activation(args, paths: Paths) -> None:
    from . import activation

    if not (args.media or args.owner or args.all):
        raise SystemExit("give --media CODE…, --owner USERNAME… or --all")
    activation.run(paths, media=args.media, owners=args.owner, all_media=args.all, per_post=args.per_post,
                   out=args.out, graphml=args.graphml)


def _comments(args, paths: Paths) -> None:
    from . import config

    if args.write_config:
        print(f"Written: {config.write_default(paths.root)}")
        return
    from .comments import runner

    if args.export_sample:
        from .comments import validation

        with store.opened(paths) as conn:
            n = validation.export_sample(conn, args.export_sample, args.sample)
        print(f"{n} comments written to {args.export_sample} – fill in the human_* columns (-5 … 5), then run "
              f"'har-analyzer analyze report --agreement {args.export_sample}'")
        return
    if args.media and args.owner:
        raise SystemExit("give either --media or --owner")
    result = runner.run(paths, media=args.media, owners=args.owner, limit=args.limit or None, redo=args.redo,
                        retry_errors=args.retry_errors, dry=args.dry_run)
    if result.get("interrupted"):
        raise SystemExit(1)


def _communities(args, paths: Paths) -> None:
    from . import communities

    result = communities.run(paths, thresholds=args.threshold, method=args.method, min_features=args.min_features,
                             max_df=args.max_df, graphml=args.graphml,
                             absorb_leaves=False if args.no_absorb else None)
    if args.name and "run_id" in result:
        from . import community_names

        community_names.run(paths, run_id=result["run_id"])


def _name_communities(args, paths: Paths) -> None:
    from . import community_names

    community_names.run(paths, run_id=args.run, redo=args.redo, dry=args.dry_run)


def _export_graph(args, paths: Paths) -> None:
    from . import comment_graph

    comment_graph.run(paths, media=args.media, owners=args.owner, all_media=args.all, aggregate=args.aggregate,
                      include_unrated=args.include_unrated, pseudonymize=args.pseudonymize, out=args.out)


def _thresholds(value: str) -> list[float]:
    try:
        values = [float(v) for v in value.split(",") if v.strip()]
    except ValueError:
        raise argparse.ArgumentTypeError("expected a number like 0.5 or a list like 0.3,0.4,0.5") from None
    if not values or any(not 0 < v <= 1 for v in values):
        raise argparse.ArgumentTypeError("thresholds must be in (0, 1]")
    return values


def _seed_arguments(p) -> None:
    g = p.add_mutually_exclusive_group()
    g.add_argument("--media", nargs="+", metavar="CODE", help="posts by shortcode, URL or media_pk")
    g.add_argument("--owner", nargs="+", metavar="USERNAME", help="all posts of these accounts")
    g.add_argument("--all", action="store_true", help="all posts in the dataset")


def add_parser(sub) -> None:
    p = sub.add_parser("analyze", help="analyses on the dataset: comments (LLM), communities (named by the LLM), activation")
    asub = p.add_subparsers(dest="analysis", required=True)

    a = asub.add_parser("report", help="overview of the analysis results (data/04_analysis.sqlite)")
    a.add_argument("--runs", type=int, default=10, help="number of recent runs to list (default: 10)")
    a.add_argument("--history", choices=["activation"],
                   help="compare all runs with the same seeds (give the same --media/--owner/--all)")
    a.add_argument("--agreement", type=Path, metavar="CSV",
                   help="compare a hand-labelled --export-sample file with the current model scores")
    _seed_arguments(a)
    a.set_defaults(func=_report)

    a = asub.add_parser("comments", help="rate comments with the local LLM (sentiment towards the GSF, relevance)")
    a.add_argument("--media", nargs="+", metavar="CODE", help="only comments under these posts")
    a.add_argument("--owner", nargs="+", metavar="USERNAME", help="only comments under posts of these accounts")
    a.add_argument("--limit", type=int, default=0, help="max. number of comments (trial runs; 0 = all)")
    a.add_argument("--redo", action="store_true", help="rate again even if a result for the current prompt exists")
    a.add_argument("--retry-errors", action="store_true", help="send ratings that failed before again")
    a.add_argument("--dry-run", action="store_true",
                   help="print the first rendered prompts without calling the model")
    a.add_argument("--export-sample", type=Path, metavar="CSV",
                   help="write a stratified sample for hand labelling instead of rating (see --sample)")
    a.add_argument("--sample", type=int, default=150, help="sample size for --export-sample (default: 150)")
    a.add_argument("--write-config", action="store_true",
                   help="write analysis.toml with the default settings and prompts, then stop")
    a.set_defaults(func=_comments)

    a = asub.add_parser("communities", help="communities of users with similar local networks (cosine)")
    a.add_argument("--threshold", type=_thresholds, metavar="T[,T…]",
                   help="cosine threshold (default from analysis.toml: 0.5); a list prints a sweep table instead")
    a.add_argument("--method", choices=["louvain", "components"], help="clustering of the similarity graph")
    a.add_argument("--min-features", type=int, help="users with fewer features are left out (default: 2)")
    a.add_argument("--no-absorb", action="store_true",
                   help="do not add unclustered leaves (one linked account) to the community of that account")
    a.add_argument("--max-df", type=float, help="drop features shared by more than this share of users (0.05)")
    a.add_argument("--graphml", type=Path, help="write the similarity graph with a community attribute")
    a.add_argument("--name", action="store_true",
                   help="then let the LLM name the communities (as 'analyze name-communities')")
    a.set_defaults(func=_communities)

    a = asub.add_parser("name-communities", help="name the communities of a run with the local LLM")
    a.add_argument("--run", type=int, help="communities run id (default: the latest)")
    a.add_argument("--redo", action="store_true", help="name all communities again, also those with a name")
    a.add_argument("--dry-run", action="store_true", help="print the first rendered prompts without calling the model")
    a.set_defaults(func=_name_communities)

    a = asub.add_parser("export-graph", help="GraphML: posts, comment edges weighted by sentiment to their "
                                             "authors, follows between the commenters")
    _seed_arguments(a)
    a.add_argument("--aggregate", action="store_true",
                   help="one edge per user and post (mean sentiment, comment count) instead of one per comment")
    a.add_argument("--include-unrated", action="store_true",
                   help="also comments without a sentiment score (weight 0, rated=false)")
    a.add_argument("--pseudonymize", action="store_true", help="hash user ids and usernames, drop full names")
    a.add_argument("--out", type=Path, help="output file (default: data/export/comment_graph/comment_graph.graphml)")
    a.set_defaults(func=_export_graph)

    a = asub.add_parser("activation", help="post activation: owner audience, primary and secondary exposure")
    _seed_arguments(a)
    a.add_argument("--per-post", action="store_true",
                   help="also one result per post, plus pairwise overlaps (up to 100 posts)")
    a.add_argument("--out", type=Path, help="write the result as JSON")
    a.add_argument("--graphml", type=Path, help="write the exposure subgraph (levels as node attributes)")
    a.set_defaults(func=_activation)
