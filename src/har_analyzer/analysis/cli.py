"""``har-analyzer analyze <subcommand>``: argument parsing for the analysis module."""

from pathlib import Path

from ..config import Paths


def _report(args, paths: Paths) -> None:
    from . import report

    report.run(paths, limit=args.runs, history=args.history, media=args.media, owners=args.owner,
               all_media=args.all)


def _activation(args, paths: Paths) -> None:
    from . import activation

    if not (args.media or args.owner or args.all):
        raise SystemExit("give --media CODE…, --owner USERNAME… or --all")
    activation.run(paths, media=args.media, owners=args.owner, all_media=args.all, per_post=args.per_post,
                   out=args.out, graphml=args.graphml)


def _seed_arguments(p) -> None:
    g = p.add_mutually_exclusive_group()
    g.add_argument("--media", nargs="+", metavar="CODE", help="posts by shortcode, URL or media_pk")
    g.add_argument("--owner", nargs="+", metavar="USERNAME", help="all posts of these accounts")
    g.add_argument("--all", action="store_true", help="all posts in the dataset")


def add_parser(sub) -> None:
    p = sub.add_parser("analyze", help="analyses on the dataset: comments (LLM), communities, activation")
    asub = p.add_subparsers(dest="analysis", required=True)

    a = asub.add_parser("report", help="overview of the analysis results (data/04_analysis.sqlite)")
    a.add_argument("--runs", type=int, default=10, help="number of recent runs to list (default: 10)")
    a.add_argument("--history", choices=["activation"],
                   help="compare all runs with the same seeds (give the same --media/--owner/--all)")
    _seed_arguments(a)
    a.set_defaults(func=_report)

    a = asub.add_parser("activation", help="post activation: owner audience, primary and secondary exposure")
    _seed_arguments(a)
    a.add_argument("--per-post", action="store_true",
                   help="also one result per post, plus pairwise overlaps (up to 100 posts)")
    a.add_argument("--out", type=Path, help="write the result as JSON")
    a.add_argument("--graphml", type=Path, help="write the exposure subgraph (levels as node attributes)")
    a.set_defaults(func=_activation)
