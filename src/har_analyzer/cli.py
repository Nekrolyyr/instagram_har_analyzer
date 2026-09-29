"""Command line interface: ``har-analyzer <stage> [options]``."""

import argparse
import sys
from pathlib import Path

from .common import log
from .config import Paths


def _ingest(args, paths: Paths) -> None:
    from .ingest import pipeline

    files = [Path(f) for f in args.files] if args.files else None
    pipeline.run(paths, files=files, force=args.force)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="har-analyzer", description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(),
                        help="project root containing source/ and data/ (default: cwd)")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("ingest", help="stage 1: HAR files -> frames")
    p.add_argument("files", nargs="*", help="HAR files (default: source/*.har)")
    p.add_argument("--force", action="store_true", help="re-ingest files already ingested")
    p.set_defaults(func=_ingest)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    log.setup(args.verbose)
    args.func(args, Paths(root=args.root.resolve()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
