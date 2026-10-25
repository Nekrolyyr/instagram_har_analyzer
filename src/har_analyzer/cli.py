"""Command line interface: ``har-analyzer <stage> [options]``."""

import argparse
import sys
from pathlib import Path

from .common import log
from .config import Paths


def _frames(args, paths: Paths) -> None:
    from .ingest import pipeline

    files = [Path(f) for f in args.files] if args.files else None
    pipeline.run(paths, files=files, force=args.force)


def _filter(args, paths: Paths) -> None:
    from .filter import engine, report

    engine.run(paths, rebuild=args.rebuild)
    if args.report_unknown:
        report.print_unknown(paths, samples=args.samples)


def _inspect(args, paths: Paths) -> None:
    from .filter import report

    if args.what == "unknown":
        report.print_unknown(paths, samples=args.samples)
    else:
        report.print_summary(paths)


def _restructure(args, paths: Paths) -> None:
    from .restructure import pipeline

    if args.suggest_whitelist:
        from .common.db import connect
        from .restructure import whitelist

        if not paths.dataset_db.exists():
            raise SystemExit(f"{paths.dataset_db} not found – run 'har-analyzer ingest' first")
        conn = connect(paths.dataset_db)
        print("\n".join(whitelist.suggest(conn, whitelist.load(paths.whitelist))))
        conn.close()
        return
    pipeline.run(paths, whitelist=not args.no_whitelist)


def _export(args, paths: Paths) -> None:
    if args.format == "viewer":
        from .viewer_export.pipeline import ViewerOptions, run

        run(paths, ViewerOptions(out=args.out, community_run=args.community_run, run_communities=args.run_communities,
                                 influencer_min=args.influencer_min, seed=args.seed, reuse_layout=args.reuse_layout,
                                 pseudonymize=args.pseudonymize, anonymize=not args.no_anonymize,
                                 anonymize_below=args.anonymize_below, no_text=args.no_text,
                                 thumbnails=not args.no_thumbnails, media_files=not args.no_media_files))
        return
    from .restructure import export

    export.run(paths, args.format, pseudonymize=args.pseudonymize, out_dir=args.out)


def _check(args, paths: Paths) -> None:
    from . import check

    if not check.run(paths, update=args.update):
        raise SystemExit(1)


def _delay_range(value: str) -> list[int]:
    try:
        low, _, high = value.partition("-")
        bounds = [int(low), int(high or low)]
    except ValueError:
        raise argparse.ArgumentTypeError("expected milliseconds like 500 or 500-2000") from None
    if bounds[0] < 0 or bounds[1] < bounds[0]:
        raise argparse.ArgumentTypeError("expected 0 <= MS <= MAX")
    return bounds


def _targets(args, paths: Paths) -> None:
    from . import targets

    if args.reshuffle:
        # Only the order (and an explicit --limit) applies to the existing file.
        targets.run(paths, out=args.out, reshuffle_only=True, limit=args.limit or None,
                    randomized=args.randomized)
        return
    limit = 300 if args.limit is None else args.limit
    targets.run(paths, out=args.out, limit=limit or None, min_score=args.min_score,
                include_private=not args.skip_private, posts_pages=args.posts,
                followers_pages=args.followers, following_pages=args.following,
                delay_ms=args.delay_ms, need=args.need, randomized=args.randomized,
                for_media=args.for_media, for_owners=args.for_owner)


def _browse(args, paths: Paths) -> None:
    from .browse.runner import BrowseOptions, run

    opts = BrowseOptions(targets=args.targets, followers=args.followers, following=args.following,
                         limit=args.limit or None, max_profiles=args.max_profiles,
                         port=args.marionette_port, geckodriver=args.geckodriver,
                         dry_run=args.dry_run, see_more=args.see_more,
                         keep_awake=not args.allow_sleep)
    code = run(paths, opts)
    if code:
        raise SystemExit(code)


def _media(args, paths: Paths) -> None:
    from .media.download import MediaOptions, run

    run(paths, MediaOptions(codes=args.code, owners=args.owner, kinds=args.kind, limit=args.limit or None,
                            with_comments=args.with_comments,
                            out=args.out, direct=not args.no_direct, browser=not args.no_browser,
                            har=args.from_har, index=not args.no_index, partial=args.partial,
                            ffmpeg=args.ffmpeg, port=args.marionette_port, geckodriver=args.geckodriver,
                            max_posts=args.max_posts, keep_awake=not args.allow_sleep))


def _ingest(args, paths: Paths) -> None:
    from .filter import engine
    from .ingest import pipeline as ingest
    from .restructure import pipeline as restructure

    ingest.run(paths, force=args.force)
    engine.run(paths, rebuild=args.rebuild)
    restructure.run(paths, whitelist=not args.no_whitelist)
    if args.media:
        from .media.download import MediaOptions, run as save_media

        save_media(paths, MediaOptions(browser=False, har=True))   # no browser automation in ingest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="har-analyzer", description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(),
                        help="project root containing source/ and data/ (default: cwd)")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("frames", help="stage 1: HAR files -> frames")
    p.add_argument("files", nargs="*", help="HAR files (default: source/*.har)")
    p.add_argument("--force", action="store_true", help="re-ingest files already ingested")
    p.set_defaults(func=_frames)

    p = sub.add_parser("filter", help="stage 2: frames -> useful labelled frames")
    p.add_argument("--rebuild", action="store_true", help="re-evaluate all frames (after rule changes)")
    p.add_argument("--report-unknown", action="store_true", help="list calls no rule matched")
    p.add_argument("--samples", action="store_true", help="include a response key tree per unknown call")
    p.set_defaults(func=_filter)

    p = sub.add_parser("inspect", help="show filter decisions or unknown calls")
    p.add_argument("what", choices=["rules", "unknown"])
    p.add_argument("--samples", action="store_true")
    p.set_defaults(func=_inspect)

    p = sub.add_parser("restructure", help="stage 3: filtered frames -> dataset (full rebuild)")
    p.add_argument("--no-whitelist", action="store_true",
                   help="keep the posts of all accounts (ignore post_whitelist.txt)")
    p.add_argument("--suggest-whitelist", action="store_true",
                   help="print candidate GSF accounts in post_whitelist.txt format (review before use) "
                        "instead of rebuilding")
    p.set_defaults(func=_restructure)

    p = sub.add_parser("export", help="export the dataset (csv | parquet | graphml | viewer)")
    p.add_argument("--format", choices=["csv", "parquet", "graphml", "viewer"], default="csv",
                   help="viewer: precomputed 3D network bundle for the netview web app")
    p.add_argument("--out", type=Path, help="output directory (default: data/export/<format>); "
                                            "viewer: the bundle file (default: data/export/viewer/network.netview)")
    p.add_argument("--pseudonymize", action="store_true",
                   help="replace user ids/usernames by salted hashes, drop names and bios")
    g = p.add_argument_group("viewer options")
    g.add_argument("--community-run", type=int, metavar="ID",
                   help="communities run to use (default: the latest 'analyze communities' run)")
    g.add_argument("--run-communities", action="store_true",
                   help="run 'analyze communities' with the analysis.toml settings first and use that run")
    g.add_argument("--influencer-min", type=int, metavar="N", help="followers above which an account is an "
                                                                  "influencer (default from analysis.toml: 10000)")
    g.add_argument("--seed", type=int, help="layout seed (default from analysis.toml: 42)")
    g.add_argument("--reuse-layout", type=Path, metavar="FILE.netview",
                   help="start from the positions and community colours of an earlier bundle")
    g.add_argument("--anonymize-below", type=int, metavar="N",
                   help="obfuscate ids, usernames, names and bios of accounts with fewer followers "
                        "(default from analysis.toml: 10000)")
    g.add_argument("--no-anonymize", action="store_true", help="keep the identities of small accounts")
    g.add_argument("--no-text", action="store_true", help="leave comment texts and captions out of the bundle")
    g.add_argument("--no-thumbnails", action="store_true", help="leave media thumbnails out of the bundle")
    g.add_argument("--no-media-files", action="store_true",
                   help="do not put the downloaded media next to the bundle (<bundle dir>/media/)")
    p.set_defaults(func=_export)

    p = sub.add_parser("check", help="compare dataset counts with the local baseline (data/baseline.json)")
    p.add_argument("--update", action="store_true", help="overwrite the baseline with the current counts")
    p.set_defaults(func=_check)

    p = sub.add_parser("targets", help="write data/targets.json for the in-browser profile collector")
    p.add_argument("--limit", type=int,
                   help="max. number of users (0 = all, default: 300; with --reshuffle: keep all)")
    p.add_argument("--min-score", type=int, default=1,
                   help="skip users that appear less often in the dataset (default: 1)")
    p.add_argument("--skip-private", action="store_true", help="leave out accounts known to be private")
    p.add_argument("--posts", type=int, default=1, metavar="PAGES",
                   help="posts pages (12 each) to fetch per public profile (default: 1, 0 = none)")
    p.add_argument("--followers", type=int, default=1, metavar="PAGES",
                   help="follower list pages (12 users each) per visible profile (default: 1, 0 = none)")
    p.add_argument("--following", type=int, default=1, metavar="PAGES",
                   help="following list pages (12 users each) per visible profile (default: 1, 0 = none)")
    p.add_argument("--delay-ms", type=_delay_range, metavar="MS[-MAX]",
                   help="pause between two users in ms, fixed or a random range like 500-2000 "
                        "(default: 500; can also be changed in the collector panel)")
    p.add_argument("--need", choices=["profile", "follows"], default="profile",
                   help="profile: users without a full profile (console collector, default); "
                        "follows: users whose follower/following lists were never captured (browse)")
    p.add_argument("--out", type=Path, help="output file (default: data/targets.json)")
    p.add_argument("--reshuffle", action="store_true",
                   help="only reorder the targets already in the output file, without selecting new "
                        "ones from the database (all other selection options are ignored)")
    p.add_argument("--for-media", nargs="+", metavar="CODE",
                   help="only users who liked / commented on / reposted these posts (shortcode, URL or "
                        "media_pk) – e.g. with --need follows to improve 'analyze activation' coverage")
    p.add_argument("--for-owner", nargs="+", metavar="USERNAME",
                   help="only users who interacted with any post of these accounts")
    p.add_argument("--randomized", action="store_true",
                   help="random order weighted by score (higher scores tend to come first) instead "
                        "of strict score ranking; applied to all candidates before --limit")
    p.set_defaults(func=_targets)

    p = sub.add_parser("browse", help="open targets.json profiles and their follow lists in the running "
                                      "Firefox (started with -marionette); Network Logger records the HAR")
    p.add_argument("--targets", type=Path, help="target file (default: data/targets.json)")
    p.add_argument("--followers", type=int, default=100, metavar="N",
                   help="scroll the follower list until about N users were seen (default: 100, 0 = skip)")
    p.add_argument("--following", type=int, default=100, metavar="N",
                   help="same for the following (\"gefolgt\") list (default: 100, 0 = skip)")
    p.add_argument("--limit", type=int, default=0, help="max. number of targets (0 = all)")
    p.add_argument("--max-profiles", type=int, default=150, help="hard cap per run (default: 150, 0 = no cap)")
    p.add_argument("--marionette-port", type=int, default=2828)
    p.add_argument("--geckodriver", help="path to geckodriver (default: downloaded by Selenium Manager)")
    p.add_argument("--dry-run", action="store_true", help="open the profiles only and report state and counts")
    p.add_argument("--see-more", action="store_true",
                   help="click a 'Mehr anzeigen' button when a follower list stops loading")
    p.add_argument("--allow-sleep", action="store_true",
                   help="let Windows sleep / turn off the display during the run (default: kept awake)")
    p.set_defaults(func=_browse)

    from .analysis.cli import add_parser as add_analysis_parser
    add_analysis_parser(sub)

    p = sub.add_parser("media", help="save the images and videos of the dataset's posts to data/media/: opens "
                                     "https://www.instagram.com/<owner>/<p|reel>/<code>/ directly, else in the "
                                     "running Firefox (started with -marionette)")
    p.add_argument("--code", nargs="+", metavar="CODE", help="only these posts (shortcode, URL or media_pk)")
    p.add_argument("--owner", nargs="+", metavar="USERNAME", help="only posts owned or co-authored by these accounts")
    p.add_argument("--kind", nargs="+", choices=["post", "reel", "carousel", "story"])
    p.add_argument("--limit", type=int, default=0, help="only the newest N media (0 = all)")
    p.add_argument("--with-comments", action="store_true",
                   help="only posts whose comments are in the dataset")
    p.add_argument("--out", type=Path, help="output directory (default: data/media)")
    p.add_argument("--no-direct", action="store_true", help="skip the request of the post page without a browser")
    p.add_argument("--no-browser", action="store_true", help="do not open the post pages in Firefox")
    p.add_argument("--max-posts", type=int, default=200,
                   help="posts opened in the browser per run (default: 200, 0 = no cap)")
    p.add_argument("--marionette-port", type=int, default=2828)
    p.add_argument("--geckodriver", help="path to geckodriver (default: downloaded by Selenium Manager)")
    p.add_argument("--allow-sleep", action="store_true", help="let Windows sleep during the browser run")
    p.add_argument("--from-har", action="store_true",
                   help="rebuild what is still missing from the HAR files (videos that were played)")
    p.add_argument("--no-index", action="store_true",
                   help="with --from-har: do not index HAR files the media converter has not seen yet")
    p.add_argument("--partial", action="store_true",
                   help="with --from-har: also save videos that were only partly played during the capture")
    p.add_argument("--ffmpeg", help="path to ffmpeg, used to mux DASH video + audio (default: ffmpeg on PATH)")
    p.set_defaults(func=_media)

    p = sub.add_parser("ingest", help="run all stages: frames, filter and restructure")
    p.add_argument("--force", action="store_true", help="re-ingest files already ingested")
    p.add_argument("--rebuild", action="store_true", help="re-filter all frames")
    p.add_argument("--no-whitelist", action="store_true",
                   help="keep the posts of all accounts (ignore post_whitelist.txt)")
    p.add_argument("--media", action="store_true",
                   help="afterwards save the media files without the browser "
                        "(= har-analyzer media --no-browser --from-har)")
    p.set_defaults(func=_ingest)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    log.setup(args.verbose)
    args.func(args, Paths(root=args.root.resolve()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
