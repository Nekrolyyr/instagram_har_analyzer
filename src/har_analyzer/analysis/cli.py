"""``har-analyzer analyze <subcommand>``: argument parsing for the analysis module."""

import argparse
from pathlib import Path

from ..config import Paths


def _report(args, paths: Paths) -> None:
    from . import report

    report.run(paths, limit=args.runs)


def add_parser(sub) -> None:
    p = sub.add_parser("analyze", help="analyses on the dataset: comments (LLM), communities, activation")
    asub = p.add_subparsers(dest="analysis", required=True)

    a = asub.add_parser("report", help="overview of the analysis results (data/04_analysis.sqlite)")
    a.add_argument("--runs", type=int, default=10, help="number of recent runs to list (default: 10)")
    a.set_defaults(func=_report)
