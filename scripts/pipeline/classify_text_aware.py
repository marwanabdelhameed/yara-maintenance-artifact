"""Text-aware change classification (v2) for every revision in the corpus.

Streams `rules_dataset_evolution.jsonl` (RawParent / RawChild plyara dicts),
applies `utils.anatomy.classify_change_type_v2`, and writes a sidecar

    data/processed/change_type_v2.jsonl
        {"revision_id", "repo", "rule_name", "commit_sha",
         "change_type_v1", "change_type_v2", "flags", "string_overlap"}

keyed exactly like `rule_revision_index_dedup.jsonl` (`repo::rule::sha`). The v1
label is recomputed from `rules_metrics_deltas_fixed.jsonl` with the shipped
`classify_change_type`, so the two columns are directly comparable.

Also prints the v1 x v2 cross-tab and writes it to
`outputs/change_type_v2_crosstab.csv`.

`rules_dataset_evolution.jsonl` and `rules_metrics_deltas_fixed.jsonl` are two of
the four large processed datasets this repository does not ship (see DATA.md).
If they are not present under `data/processed/`, pass `--data-dir` pointing at a
directory that holds them (a local copy of the large files).

Positive controls (abort without output if either fails):
  - a parent/child pair differing only in whitespace and a string rename must
    classify as cosmetic_only;
  - a pair differing in one string value with unchanged counts must classify
    as strings_only.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.anatomy import (  # noqa: E402
    CHANGE_COSMETIC_ONLY,
    CHANGE_STRINGS_ONLY,
    CHANGE_TYPES_V2,
    classify_change_type,
    classify_change_type_v2,
)
from utils.paths import OUTPUTS_DIR, PROCESSED_DIR  # noqa: E402


def iter_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    """Yield JSON objects from a JSONL file, skipping blank / corrupt lines."""
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def _control() -> None:
    parent = {
        "strings": [{"name": "$a", "value": "evil.exe", "type": "text", "modifiers": []},
                    {"name": "$b", "value": "{ 01 02 03 }", "type": "byte", "modifiers": []}],
        "raw_condition": "condition:\n    $a and $b and filesize < 100KB",
        "metadata": [{"author": "x"}], "tags": [],
    }
    cosmetic = {
        "strings": [{"name": "$x", "value": "evil.exe", "type": "text", "modifiers": []},
                    {"name": "$y", "value": "{01 02 03}", "type": "byte", "modifiers": []}],
        "raw_condition": "condition:\n    $x and $y and filesize < 102400",
        "metadata": [{"author": "x"}], "tags": [],
    }
    swapped = {
        "strings": [{"name": "$a", "value": "worse.exe", "type": "text", "modifiers": []},
                    {"name": "$b", "value": "{ 01 02 03 }", "type": "byte", "modifiers": []}],
        "raw_condition": "condition:\n    $a and $b and filesize < 100KB",
        "metadata": [{"author": "x"}], "tags": [],
    }
    spaced = {  # operator spacing, a comment, `any of` -> `1 of`: all cosmetic
        "strings": parent["strings"],
        "raw_condition": "condition:\n    $a and $b and filesize<102400 // reformatted",
        "metadata": [{"author": "x"}], "tags": [],
    }
    regex_a = {"strings": [{"name": "$r", "value": "/http\\:\\/\\/evil/", "type": "regex", "modifiers": []}],
               "raw_condition": "condition: any of them", "metadata": [], "tags": []}
    regex_b = {"strings": [{"name": "$r", "value": "/.{0,1000}http:\\/\\/evil.{0,1000}/", "type": "regex", "modifiers": []}],
               "raw_condition": "condition: 1 of them", "metadata": [], "tags": []}
    threshold = {**regex_a, "raw_condition": "condition: 2 of them"}
    r1 = classify_change_type_v2(parent, cosmetic)
    r2 = classify_change_type_v2(parent, swapped)
    r3 = classify_change_type_v2(parent, spaced)
    r4 = classify_change_type_v2(regex_a, regex_b)
    r5 = classify_change_type_v2(regex_a, threshold)
    if r1["change_type_v2"] != CHANGE_COSMETIC_ONLY or "string_rename_only" not in r1["flags"]:
        raise SystemExit(f"CONTROL FAILED (cosmetic rename): {r1}")
    if r2["change_type_v2"] != CHANGE_STRINGS_ONLY:
        raise SystemExit(f"CONTROL FAILED (value swap): {r2}")
    if r3["change_type_v2"] != CHANGE_COSMETIC_ONLY:
        raise SystemExit(f"CONTROL FAILED (operator spacing / comment): {r3}")
    if r4["change_type_v2"] != CHANGE_COSMETIC_ONLY:
        raise SystemExit(f"CONTROL FAILED (regex wrapper/escape equivalence): {r4}")
    if r5["change_type_v2"] != "condition_only":
        raise SystemExit(f"CONTROL FAILED (threshold edit must stay condition_only): {r5}")
    print("controls pass: rename ->", r1["change_type_v2"], "| value swap ->", r2["change_type_v2"],
          "| spacing+comment ->", r3["change_type_v2"], "| regex-equivalent ->", r4["change_type_v2"],
          "| threshold ->", r5["change_type_v2"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", type=Path, default=None,
                    help="directory holding rules_dataset_evolution.jsonl and "
                         "rules_metrics_deltas_fixed.jsonl, if not under data/processed/ "
                         "(e.g. a local copy of the large files)")
    ap.add_argument("--evolution", type=Path, default=None,
                    help="default: <data-dir or data/processed>/rules_dataset_evolution.jsonl")
    ap.add_argument("--metrics", type=Path, default=None,
                    help="default: <data-dir or data/processed>/rules_metrics_deltas_fixed.jsonl")
    ap.add_argument("--out", type=Path, default=PROCESSED_DIR / "change_type_v2.jsonl")
    ap.add_argument("--crosstab", type=Path, default=OUTPUTS_DIR / "rerun" / "change_type_v2_crosstab.csv",
                    help="default matches the shipped outputs/rerun/change_type_v2_crosstab.csv "
                         "that scripts/rerun/figures/rq1_anatomy_v2_dedup.py reads")
    args = ap.parse_args()
    source_dir = args.data_dir or PROCESSED_DIR
    evolution = args.evolution or (source_dir / "rules_dataset_evolution.jsonl")
    metrics = args.metrics or (source_dir / "rules_metrics_deltas_fixed.jsonl")
    _control()

    t0 = time.time()
    v1: dict[tuple, str] = {}
    for rec in iter_jsonl(metrics):
        key = (rec.get("RepoName"), rec.get("RuleName"), rec.get("CommitSha"))
        if key not in v1:  # first-record-wins: the convention behind rule_revision_index_dedup.jsonl
            v1[key] = classify_change_type(rec)
    print(f"v1 labels: {len(v1):,} distinct revisions  [{time.time()-t0:.0f}s]", flush=True)

    cross: dict[str, Counter] = defaultdict(Counter)
    per_repo: dict[str, Counter] = defaultdict(Counter)
    seen: set = set()
    n = 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="\n") as out:
        for row in iter_jsonl(evolution):
            key = (row.get("RepoName"), row.get("RuleName"), row.get("CommitSha"))
            if key in seen:
                continue
            seen.add(key)
            res = classify_change_type_v2(row.get("RawParent"), row.get("RawChild"))
            lab1 = v1.get(key, "not_in_metrics")
            cross[lab1][res["change_type_v2"]] += 1
            per_repo[key[0]][res["change_type_v2"]] += 1
            out.write(json.dumps({
                "revision_id": f"{key[0]}::{key[1]}::{key[2]}",
                "repo": key[0], "rule_name": key[1], "commit_sha": key[2],
                "change_type_v1": lab1, **res,
            }, ensure_ascii=False) + "\n")
            n += 1
            if n % 200_000 == 0:
                print(f"  {n:,} revisions  [{time.time()-t0:.0f}s]", flush=True)

    print(f"\nwrote {n:,} revisions -> {args.out}  [{time.time()-t0:.0f}s]")
    cols = list(CHANGE_TYPES_V2)
    print("\nv1 (rows) x v2 (cols):")
    print(f"{'v1 \\ v2':24s}" + "".join(f"{c[:20]:>22s}" for c in cols) + f"{'total':>10s}")
    args.crosstab.parent.mkdir(parents=True, exist_ok=True)
    with args.crosstab.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["v1"] + cols + ["total"])
        for lab1 in sorted(cross):
            tot = sum(cross[lab1].values())
            print(f"{lab1:24s}" + "".join(f"{cross[lab1][c]:>22,d}" for c in cols) + f"{tot:>10,d}")
            w.writerow([lab1] + [cross[lab1][c] for c in cols] + [tot])
    v2_tot = Counter()
    for c in cross.values():
        v2_tot.update(c)
    print("\nv2 totals:", {k: f"{v:,} ({100*v/n:.1f}%)" for k, v in v2_tot.most_common()})
    with (args.crosstab.parent / "change_type_v2_per_repo.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["repo"] + cols + ["total"])
        for repo, c in sorted(per_repo.items(), key=lambda kv: -sum(kv[1].values())):
            w.writerow([repo] + [c[x] for x in cols] + [sum(c.values())])


if __name__ == "__main__":
    main()
