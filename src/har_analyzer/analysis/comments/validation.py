"""Validation of the LLM ratings against hand labels (ANALYSIS_PLAN.md §5.6).

1. ``analyze comments --sample 150 --export-sample label_sample.csv`` writes a sample stratified by
   script (Arabic / Latin / other) and post, without the model's scores (blind labelling).
2. Fill in the ``human_*`` columns (-5 … 5, empty = not labelled).
3. ``analyze report --agreement label_sample.csv`` compares them with the current prompts' scores.
"""

import csv
import random
from collections import defaultdict, deque
from pathlib import Path

from . import prompts
from .runner import select_comments

HUMAN_COLUMNS = {"sentiment": "human_sentiment", "relevance": "human_relevance",
                 "relevance_parent": "human_relevance_parent"}
CLASSES = ("-", "0", "+")


def script_of(text: str | None) -> str:
    counts = defaultdict(int)
    for ch in text or "":
        if not ch.isalpha():
            continue
        cp = ord(ch)
        if 0x0600 <= cp <= 0x06FF or 0x0750 <= cp <= 0x077F or 0xFB50 <= cp <= 0xFDFF or 0xFE70 <= cp <= 0xFEFF:
            counts["arabic"] += 1
        elif cp < 0x0250 or 0x1E00 <= cp <= 0x1EFF:
            counts["latin"] += 1
        else:
            counts["other"] += 1
    return max(counts, key=counts.get) if counts else "none"


def stratified_sample(rows: list[dict], n: int, seed: int = 7) -> list[dict]:
    """Round robin over (script, post) groups so that small languages and posts are represented."""
    rng = random.Random(seed)
    groups = defaultdict(list)
    for row in rows:
        if prompts.has_letters(row["text"]):
            groups[(script_of(row["text"]), row["media_pk"])].append(row)
    keys = sorted(groups)
    rng.shuffle(keys)
    by_script = defaultdict(deque)                # script -> rotating queue of its posts' comments
    for key in keys:
        rng.shuffle(groups[key])
        by_script[key[0]].append(groups[key])
    sample = []
    while len(sample) < n and by_script:
        for script in sorted(by_script):
            queue = by_script[script]
            group = queue.popleft()
            sample.append(group.pop())
            if group:
                queue.append(group)
            if not queue:
                del by_script[script]
            if len(sample) >= n:
                break
    return sample


def export_sample(conn, path: Path, n: int, max_chars: int = 300) -> int:
    rows = stratified_sample(select_comments(conn, None, None), n)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:     # utf-8-sig: opens correctly in Excel
        writer = csv.writer(fh)
        writer.writerow(["comment_pk", "script", "poster", "caption", "parent_comment", "comment",
                         *HUMAN_COLUMNS.values()])
        for r in rows:
            writer.writerow([r["comment_pk"], script_of(r["text"]), r["poster"] or "",
                             prompts.clean(r["caption"], max_chars), prompts.clean(r["parent_text"], max_chars),
                             prompts.clean(r["text"], max_chars), "", "", ""])
    return len(rows)


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(a: list[float], b: list[float]) -> float | None:
    if len(a) < 3:
        return None
    ra, rb = _ranks(a), _ranks(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    var = (sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb)) ** 0.5
    return cov / var if var else None


def _cls(v: int) -> str:
    return "-" if v < 0 else "+" if v > 0 else "0"


def agreement(conn, path: Path) -> dict[str, dict]:
    model = {r["comment_pk"]: dict(r) for r in conn.execute("SELECT * FROM v_comment_scores")}
    pairs = defaultdict(list)
    with path.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            for dim, col in HUMAN_COLUMNS.items():
                human = (row.get(col) or "").strip()
                score = model.get(row["comment_pk"], {}).get(dim)
                if human and score is not None:
                    pairs[dim].append((int(human), score))
    result = {}
    for dim, values in pairs.items():
        humans, scores = [h for h, _ in values], [s for _, s in values]
        confusion = {h: {m: 0 for m in CLASSES} for h in CLASSES}
        for h, s in values:
            confusion[_cls(h)][_cls(s)] += 1
        result[dim] = {
            "n": len(values),
            "mae": sum(abs(h - s) for h, s in values) / len(values),
            "exact": sum(h == s for h, s in values) / len(values),
            "class_agreement": sum(_cls(h) == _cls(s) for h, s in values) / len(values),
            "spearman": spearman(humans, scores),
            "confusion": confusion,
        }
    return result


def print_agreement(result: dict[str, dict]) -> None:
    if not result:
        print("No labelled comments with a model score for the current prompts.")
        return
    for dim, r in result.items():
        rho = "-" if r["spearman"] is None else f"{r['spearman']:.2f}"
        print(f"{dim}: n={r['n']}  MAE={r['mae']:.2f}  exact={r['exact']:.0%}  "
              f"same class={r['class_agreement']:.0%}  Spearman={rho}")
        print("    human \\ model     -     0     +")
        for h in CLASSES:
            print(f"    {h:>13} " + "".join(f"{r['confusion'][h][m]:>6}" for m in CLASSES))
        if r["n"] < 30:
            print("    (fewer than 30 labelled comments – numbers are not reliable yet)")
