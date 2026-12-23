"""Generate Table IV ("Share of revisions that change detection logic
... by population") from the data shipped or rebuildable in this package.

Table IV has two independent parts. The script reproduces the first part exactly and the
second part only in a count-based version.

1. **Which repository falls in which population** (aggregator / program-generated /
   hand-maintained) and **how many revisions each population holds**. This part is fully
   reproducible: the repository count and revision count per group depend only on (a) the
   deduplicated revision index (``data/processed/rule_revision_index_dedup.jsonl``, rebuild
   with ``scripts/pipeline/build_dedup_index.py`` from the shipped
   ``data/processed/rules_metrics_deltas_fixed.jsonl``, or download the pre-built file listed
   in ``DATA.md``) and (b) the classification labels for the 24 repositories that clear 100
   dedup revisions, shipped as ``data/manifests/repository_maintenance_labels.json``.

2. **What share of each population's revisions is metadata-only vs. detection-logic.** The
   paper's printed percentages (Aggregator 97.8%/1.4%, Program-generated 43.0%/45.1%, ...)
   were computed with a *text-aware* classifier that compares parsed string and condition
   *values* between a revision's parent and child rule, not just their counts
   (``scripts/utils/anatomy.py``). Its per-revision output regenerates with
   ``python scripts/pipeline/classify_text_aware.py`` (see README.md for the full command).
   A whole-corpus aggregate crosstab is also shipped
   (``outputs/rerun/change_type_v2_crosstab.csv``, used by
   ``scripts/rerun/figures/rq1_anatomy_v2_dedup.py`` for Table II), but it carries no
   per-repository breakdown, so it cannot supply Table IV's per-population percentages on its
   own. This script additionally applies the *count-based* classifier that is fully reproducible
   from shipped/rebuildable data with no regeneration step (the same one
   ``scripts/analysis/rq1_anatomy.py`` uses for the count-based version of Table II), and reports
   its percentages next to the text-aware ones for comparison. The two classifiers disagree,
   for Table II (82.9% count-based vs. 66.0% text-aware, same population); see the module-level docstring of ``rq1_anatomy.py`` for the
   count-based classifier this script reuses.

Curated input: the label for each of the 24 repositories in
``data/manifests/repository_maintenance_labels.json`` was determined by reading each repository's
public README/description and sampling its rule content, as described in the paper's
data-collection section, and is shipped here as a small manifest (repo, label, one-line public
evidence quote) the same way ``data/manifests/repository_classification.csv`` ships the
source/mirror classification.

Usage:
    python scripts/analysis/rq1_anatomy_split.py
    python scripts/analysis/rq1_anatomy_split.py --self-test
"""
from __future__ import annotations

import argparse
import json
import logging
import statistics
from collections import Counter
from pathlib import Path
from typing import Optional

logger = logging.getLogger("rq1_anatomy_split")

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
DEDUP_INDEX = PACKAGE_ROOT / "data" / "processed" / "rule_revision_index_dedup.jsonl"
LABELS_FILE = PACKAGE_ROOT / "data" / "manifests" / "repository_maintenance_labels.json"
OUTPUT_FILE = PACKAGE_ROOT / "outputs" / "rq1_anatomy_split_result.json"

MIN_REVISIONS_FOR_LABEL = 100
INFECTION_SCANNER = "cPanelPeter/infection_scanner"

LABEL_TO_GROUP = {
    "aggregator": "aggregator",
    "program-generated": "program_generated",
    "hand-maintained": "hand_maintained",
}
GROUP_ORDER = ("aggregator", "program_generated", "hand_maintained", "below_threshold")

STRING_NODES = ("StringExpression", "RegexpExpression", "HexExpression", "StringModifier")
LOGIC_NODES = (
    "AndExpression", "OrExpression", "OfExpression", "ForExpression",
    "IntLiteralExpression", "EqExpression", "GeExpression",
)

# Table IV as reported in the paper: population -> (repositories, revisions).
# Revision and repository counts depend only on the dedup index + labels, not on classifier
# choice, so these are checked for an exact match; the metadata/detection-logic percentages
# printed alongside them in the paper use the external text-aware classifier (see module
# docstring) and are reported as "not independently reproducible from this package" instead.
PAPER_TABLE_IV = {
    "aggregator": {"repositories": 2, "revisions": 332_849, "metadata_only_pct": 97.8, "detection_logic_pct": 1.4},
    "program_generated": {"repositories": 10, "revisions": 406_492, "metadata_only_pct": 43.0, "detection_logic_pct": 45.1},
    "hand_maintained": {"repositories": 12, "revisions": 64_072, "metadata_only_pct": 47.7, "detection_logic_pct": 50.3},
    "infection_scanner": {"repositories": 1, "revisions": 26_034, "metadata_only_pct": 0.0, "detection_logic_pct": 100.0},
    "hand_maintained_excl_infection_scanner": {"repositories": 11, "revisions": 38_038, "metadata_only_pct": 80.3, "detection_logic_pct": 16.2},
    "below_threshold": {"repositories": 101, "revisions": 1_063, "metadata_only_pct": 34.8, "detection_logic_pct": 43.5},
}
PAPER_HAND_MAINTAINED_MEDIAN_PCT = 58.7  # per-repository median, 12 hand-maintained repositories


def classify_revision_v1(deltas: dict, ast_mutations: dict) -> str:
    """Count-based classifier: metadata_only / strings_only / condition_only /
    strings_and_condition. Mirrors ``classify_yara_anatomy`` in
    ``scripts/analysis/rq1_anatomy.py`` (same four categories, same field names), operating on
    one already-parsed revision record instead of a dataframe row."""
    d_ns = abs(deltas.get("Delta_Ns", 0) or 0)
    d_m = abs(deltas.get("Delta_M", 0) or 0)
    d_rda = abs(deltas.get("Delta_RDA", 0) or 0)
    ast_mutations = ast_mutations or {}

    has_strings = d_ns > 0 or any(ast_mutations.get(k, 0) != 0 for k in STRING_NODES if k in ast_mutations)
    has_condition = d_m > 0 or d_rda > 0 or any(ast_mutations.get(k, 0) != 0 for k in LOGIC_NODES if k in ast_mutations)

    if has_strings and has_condition:
        return "strings_and_condition"
    if has_condition:
        return "condition_only"
    if has_strings:
        return "strings_only"
    return "metadata_only"


DETECTION_LOGIC_CATEGORIES = ("strings_only", "condition_only", "strings_and_condition")


def load_labels(path: Path) -> dict[str, str]:
    with path.open("r", encoding="utf-8") as handle:
        entries = json.load(handle)
    return {entry["repo"]: entry["label"] for entry in entries}


def label_group(repo: str, labels: dict[str, str]) -> str:
    return LABEL_TO_GROUP.get(labels.get(repo, ""), "below_threshold")


def stream_repo_category_counts(dedup_index: Path) -> tuple[dict[str, Counter], int]:
    """One pass over the dedup index: per-repository v1-category tallies, and the total
    revision count read (checked against the known population size)."""
    repo_counts: dict[str, Counter] = {}
    total = 0
    with dedup_index.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            total += 1
            repo = record.get("repo", "")
            category = classify_revision_v1(record.get("deltas", {}) or {}, record.get("ast_node_mutations", {}) or {})
            repo_counts.setdefault(repo, Counter())[category] += 1
    return repo_counts, total


def summarize(name: str, counts: Counter) -> dict:
    n = sum(counts.values())
    metadata_only = counts.get("metadata_only", 0)
    detection_logic = sum(counts.get(c, 0) for c in DETECTION_LOGIC_CATEGORIES)
    return {
        "population": name,
        "revisions": n,
        "metadata_only_pct_v1_count_based": round(100.0 * metadata_only / n, 1) if n else None,
        "detection_logic_pct_v1_count_based": round(100.0 * detection_logic / n, 1) if n else None,
        "by_category": dict(counts),
    }


def quantile_summary(values: list[float]) -> dict:
    if not values:
        return {"n": 0, "median": None, "q1": None, "q3": None}
    ordered = sorted(values)
    if len(ordered) >= 2:
        q1, _, q3 = statistics.quantiles(ordered, n=4, method="inclusive")
    else:
        q1 = q3 = ordered[0]
    return {"n": len(ordered), "median": round(statistics.median(ordered), 1), "q1": round(q1, 1), "q3": round(q3, 1)}


def detection_logic_pct(counts: Counter) -> Optional[float]:
    n = sum(counts.values())
    if n == 0:
        return None
    return 100.0 * sum(counts.get(c, 0) for c in DETECTION_LOGIC_CATEGORIES) / n


def metadata_only_pct(counts: Counter) -> Optional[float]:
    n = sum(counts.values())
    if n == 0:
        return None
    return 100.0 * counts.get("metadata_only", 0) / n


def build_result(dedup_index: Path, labels_path: Path) -> dict:
    labels = load_labels(labels_path)
    repo_counts, total = stream_repo_category_counts(dedup_index)
    logger.info("streamed %d revisions across %d repositories", total, len(repo_counts))

    groups: dict[str, Counter] = {name: Counter() for name in GROUP_ORDER}
    for repo, counts in repo_counts.items():
        groups[label_group(repo, labels)].update(counts)

    infection_scanner_counts = repo_counts.get(INFECTION_SCANNER, Counter())
    hand_excl = Counter(groups["hand_maintained"])
    hand_excl.subtract(infection_scanner_counts)
    hand_excl = Counter({k: v for k, v in hand_excl.items() if v > 0})

    hand_repos = [r for r in repo_counts if label_group(r, labels) == "hand_maintained"]
    hand_metadata_shares = [s for r in hand_repos if (s := metadata_only_pct(repo_counts[r])) is not None]
    hand_detection_shares = [s for r in hand_repos if (s := detection_logic_pct(repo_counts[r])) is not None]
    exceed_50 = sum(1 for s in hand_detection_shares if s > 50.0)

    below_repos = [r for r in repo_counts if label_group(r, labels) == "below_threshold"]

    result_groups = {name: summarize(name, groups[name]) for name in GROUP_ORDER}
    result_groups["infection_scanner"] = summarize("infection_scanner", infection_scanner_counts)
    result_groups["hand_maintained_excl_infection_scanner"] = summarize(
        "hand_maintained_excl_infection_scanner", hand_excl
    )

    comparison = {}
    for name, paper_cell in PAPER_TABLE_IV.items():
        got = result_groups[name]
        comparison[name] = {
            "revisions_match": got["revisions"] == paper_cell["revisions"],
            "revisions_paper": paper_cell["revisions"],
            "revisions_computed": got["revisions"],
            "metadata_only_pct_paper_v2_text_aware": paper_cell["metadata_only_pct"],
            "metadata_only_pct_computed_v1_count_based": got["metadata_only_pct_v1_count_based"],
            "note": (
                "revision counts are a direct, exact reproduction; percentages differ because the "
                "paper's Table IV uses a text-aware classifier whose per-revision output is not "
                "shipped in this package (see module docstring)"
            ),
        }

    return {
        "total_revisions_streamed": total,
        "expected_total_revisions": 804_476,
        "total_matches_expected": total == 804_476,
        "repository_count_by_group": {
            name: len([r for r in repo_counts if label_group(r, labels) == name]) for name in GROUP_ORDER
        },
        "below_threshold_repositories": len(below_repos),
        "groups": result_groups,
        "hand_maintained_metadata_only_quartiles": quantile_summary(hand_metadata_shares),
        "hand_maintained_detection_logic_quartiles": quantile_summary(hand_detection_shares),
        "hand_maintained_exceed_50pct_detection_logic": exceed_50,
        "hand_maintained_median_metadata_only_pct_computed_v1": quantile_summary(hand_metadata_shares)["median"],
        "hand_maintained_median_metadata_only_pct_paper_v2": PAPER_HAND_MAINTAINED_MEDIAN_PCT,
        "comparison_against_table_iv": comparison,
    }


def _self_test() -> None:
    """Synthetic positive/negative controls, no file I/O:

    1. classify_revision_v1 must return each of the four categories on a record built to
       trigger exactly that category, and metadata_only on a record with no structural signal
       (positive control for every branch, negative control for the "no delta" default).
    2. label_group must route a labeled repo to its own group and an unlabeled repo to
       below_threshold (never silently dropped).
    3. The infection_scanner-exclusion arithmetic must subtract exactly its own counts from the
       hand_maintained pool, leaving the other 11 repositories' totals untouched.
    """
    meta = classify_revision_v1({"Delta_Ns": 0, "Delta_M": 0, "Delta_RDA": 0}, {})
    assert meta == "metadata_only", meta

    strings = classify_revision_v1({"Delta_Ns": 3, "Delta_M": 0, "Delta_RDA": 0}, {})
    assert strings == "strings_only", strings

    condition = classify_revision_v1({"Delta_Ns": 0, "Delta_M": 1, "Delta_RDA": 0}, {})
    assert condition == "condition_only", condition

    both = classify_revision_v1({"Delta_Ns": 2, "Delta_M": 1, "Delta_RDA": 0}, {})
    assert both == "strings_and_condition", both

    ast_only = classify_revision_v1({"Delta_Ns": 0, "Delta_M": 0, "Delta_RDA": 0}, {"AndExpression": 1})
    assert ast_only == "condition_only", ast_only

    labels = {"agg/x": "aggregator", "hand/y": "hand-maintained"}
    assert label_group("agg/x", labels) == "aggregator"
    assert label_group("hand/y", labels) == "hand_maintained"
    assert label_group("unlabeled/z", labels) == "below_threshold"

    hand_group = Counter({"metadata_only": 10, "strings_only": 5})
    infection = Counter({"strings_only": 5})
    excl = Counter(hand_group)
    excl.subtract(infection)
    excl = Counter({k: v for k, v in excl.items() if v > 0})
    assert dict(excl) == {"metadata_only": 10}, dict(excl)

    print("self-test passed: classifier branches, label routing, infection_scanner exclusion arithmetic")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dedup-index", type=Path, default=DEDUP_INDEX)
    parser.add_argument("--labels", type=Path, default=LABELS_FILE)
    parser.add_argument("--output", type=Path, default=OUTPUT_FILE)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(message)s")

    if args.self_test:
        _self_test()
        return

    if not args.dedup_index.exists():
        raise FileNotFoundError(
            f"{args.dedup_index} not found. Rebuild it with "
            "'python scripts/pipeline/build_dedup_index.py', or download the pre-built file "
            "DATA.md lists and place it at that path."
        )

    result = build_result(args.dedup_index, args.labels)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(result, handle, indent=2)
        handle.write("\n")

    print(f"CONTROL: total revisions = {result['total_revisions_streamed']} "
          f"(expected {result['expected_total_revisions']}, match={result['total_matches_expected']})")
    for name in GROUP_ORDER:
        g = result["groups"][name]
        print(f"  {name}: {g['revisions']} revisions, "
              f"{g['metadata_only_pct_v1_count_based']}% metadata-only (v1 count-based)")
    print(f"Repository counts by group: {result['repository_count_by_group']}")
    print("\nComparison against the paper's Table IV:")
    for name, cell in result["comparison_against_table_iv"].items():
        print(f"  {name}: revisions paper={cell['revisions_paper']} computed={cell['revisions_computed']} "
              f"match={cell['revisions_match']}; metadata_only%% paper(v2)={cell['metadata_only_pct_paper_v2_text_aware']} "
              f"computed(v1)={cell['metadata_only_pct_computed_v1_count_based']}")
    print(f"\nwrote {args.output}")


if __name__ == "__main__":
    main()
