"""Run every offline command of har-analyzer on the synthetic dataset and write a transcript.

    python tests/synthetic/walkthrough.py OUT_DIR

builds the project in OUT_DIR (captures, whitelist, analysis.toml), starts the keyword model and runs
the steps below with ``python -m har_analyzer``. The transcript goes to OUT_DIR/walkthrough.md.
Not run: browse, targets and the collector (enrichment), and media without --no-direct --no-browser
(they contact Instagram).

tests/test_synthetic.py runs the same steps in-process and checks the results.
"""

import csv
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from synthetic import dataset, fake_llm  # noqa: E402

# Hand labels for the two comments with words (see 'analyze comments --export-sample').
HUMAN_LABELS = {dataset.C[7]: {"human_sentiment": "5", "human_relevance": "4"},
                dataset.C[8]: {"human_sentiment": "5", "human_relevance": "2"}}


def label_sample(root: Path) -> str:
    """Fill in the human_* columns of the exported sample, as a person would."""
    path = root / "data" / "label_sample.csv"
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    for row in rows:
        row.update(HUMAN_LABELS.get(row["comment_pk"], {}))
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return f"labelled {len(rows)} comments in data/label_sample.csv"


@dataclass
class Step:
    title: str
    args: list[str] = field(default_factory=list)   # har-analyzer arguments
    exit_code: int = 0
    action: Callable[[Path], str] | None = None      # a manual step instead of a command

    @property
    def command(self) -> str:
        return "har-analyzer " + " ".join(self.args) if self.args else "(by hand)"


STEPS = [
    # ---- day 1 only, stage by stage
    Step("Stage 1 with the first capture only", ["frames", "source/day1.har"]),
    Step("Stage 2", ["filter"]),
    Step("Stage 3", ["restructure"]),
    Step("First regression check writes the baseline", ["check"]),
    Step("Activation of gsf_main with the day-1 data", ["analyze", "activation", "--owner", "gsf_main"]),
    # ---- day 2: all stages at once
    Step("All stages; day1.har is skipped, day2.har is new", ["ingest"]),
    Step("Stage 1 again: nothing new", ["frames"]),
    Step("Regression check: everything grew", ["check"]),
    Step("Filter decisions per rule", ["inspect", "rules"]),
    Step("Calls no rule matched", ["inspect", "unknown", "--samples"]),
    Step("Whitelist candidates", ["restructure", "--suggest-whitelist"]),
    # ---- analyses
    Step("Prompts that would be sent", ["analyze", "comments", "--dry-run"]),
    Step("Rate the comments", ["analyze", "comments"]),
    Step("Rate again: nothing missing", ["analyze", "comments"]),
    Step("Sample for hand labelling", ["analyze", "comments", "--export-sample", "data/label_sample.csv"]),
    Step("Fill in the hand labels", action=label_sample),
    Step("Agreement with the hand labels", ["analyze", "report", "--agreement", "data/label_sample.csv"]),
    Step("Threshold sweep", ["analyze", "communities", "--threshold", "0.3,0.5,0.7,0.9"]),
    Step("Communities, connected components, no leaves",
         ["analyze", "communities", "--method", "components", "--no-absorb"]),
    Step("Communities (defaults: Louvain, leaves absorbed)",
         ["analyze", "communities", "--graphml", "data/export/similarity.graphml"]),
    Step("Naming prompts", ["analyze", "name-communities", "--dry-run"]),
    Step("Name the communities", ["analyze", "name-communities"]),
    Step("Activation of gsf_main with both captures",
         ["analyze", "activation", "--owner", "gsf_main", "--per-post", "--out", "data/export/activation.json"]),
    Step("Activation history", ["analyze", "report", "--history", "activation", "--owner", "gsf_main"]),
    Step("Activation of one post", ["analyze", "activation", "--media", dataset.P1_CODE,
                                    "--graphml", "data/export/activation.graphml"]),
    Step("Comment graph", ["analyze", "export-graph"]),
    Step("Comment graph, one edge per user and post, pseudonymised",
         ["analyze", "export-graph", "--aggregate", "--pseudonymize"]),
    Step("Analysis overview", ["analyze", "report"]),
    # ---- exports
    Step("CSV export", ["export", "--format", "csv"]),
    Step("Pseudonymised CSV export", ["export", "--format", "csv", "--pseudonymize", "--out", "data/export/csv_pseudo"]),
    Step("Parquet export", ["export", "--format", "parquet"]),
    Step("GraphML export", ["export", "--format", "graphml"]),
    Step("Media files from the HAR only", ["media", "--no-direct", "--no-browser", "--from-har"]),
    Step("Viewer bundle", ["export", "--format", "viewer"]),
    # ---- whitelist and regression check
    Step("Dataset without the whitelist", ["restructure", "--no-whitelist"]),
    Step("Baseline of the unfiltered dataset", ["check", "--update"]),
    Step("Whitelist again", ["restructure"]),
    Step("The check fails: tables shrank", ["check"], exit_code=1),
    Step("Accept the smaller dataset", ["check", "--update"]),
]

_CLOCK = re.compile(r"^\d\d:\d\d:\d\d ", re.M)


def run_command(root: Path, args: list[str]) -> tuple[int, str]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    proc = subprocess.run([sys.executable, "-m", "har_analyzer", *args], cwd=root, env=env,
                          capture_output=True, text=True, encoding="utf-8")
    return proc.returncode, _CLOCK.sub("", (proc.stdout + proc.stderr).strip("\n"))


def main(root: Path) -> int:
    server, url = fake_llm.serve()
    dataset.build(root, url)
    out = [f"# Synthetic walkthrough\n\nProject: `{root}`\n"]
    failed = 0
    for i, step in enumerate(STEPS, 1):
        if step.action:
            code, text = 0, step.action(root)
        else:
            code, text = run_command(root, step.args)
        ok = code == step.exit_code
        failed += not ok
        status = "" if ok else f"  **UNEXPECTED EXIT {code}**"
        print(f"[{i:>2}] {'ok ' if ok else 'BAD'} {step.command}")
        out.append(f"## {i}. {step.title}{status}\n\n```\n$ {step.command}\n{text}\n```\n")
    server.shutdown()
    (root / "walkthrough.md").write_text("\n".join(out), encoding="utf-8")
    print(f"Transcript: {root / 'walkthrough.md'}" + (f" – {failed} unexpected exit codes" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "synthetic_project").resolve()
    if target.exists() and any(target.iterdir()):
        raise SystemExit(f"{target} is not empty")
    sys.exit(main(target))
