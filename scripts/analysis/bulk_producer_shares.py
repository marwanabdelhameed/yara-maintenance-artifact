"""Revision-share statistics for named repositories and repository groups, computed
directly from the deduplicated revision index -- no classifier of any kind is needed,
because these are plain counts of how many of the 804,476 dedup revisions belong to a given
repository or repository group.

Reproduces three numbers the paper states in the abstract and Section III-D:

  * The two named "automated bulk producers" (roadwy/DefenderYara,
    HydraDragonAntivirus/HydraDragonPlatform) hold 232,297 of 804,476 revisions (28.9%).
  * The twelve repositories labeled program-generated or aggregator by the criterion in
    ``data/manifests/repository_maintenance_labels.json`` hold 739,341 of 804,476 (91.9%).
  * ``chainguard-dev/malcontent``, the single largest repository in the corpus, holds
    329,217 of 804,476 (40.9%) on its own.

Input: ``data/processed/rule_revision_index_dedup.jsonl`` (rebuild with
``scripts/pipeline/build_dedup_index.py`` from the shipped
``data/processed/rules_metrics_deltas_fixed.jsonl``, or download the pre-built file
``DATA.md`` lists) and ``data/manifests/repository_maintenance_labels.json`` (shipped; see
that file's role in ``scripts/analysis/rq1_anatomy_split.py``'s module docstring).

Usage:
    python scripts/analysis/bulk_producer_shares.py
    python scripts/analysis/bulk_producer_shares.py --self-test
"""
from __future__ import annotations

import argparse
import json
import logging
from collections import Counter
from pathlib import Path

logger = logging.getLogger("bulk_producer_shares")

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
DEDUP_INDEX = PACKAGE_ROOT / "data" / "processed" / "rule_revision_index_dedup.jsonl"
LABELS_FILE = PACKAGE_ROOT / "data" / "manifests" / "repository_maintenance_labels.json"
OUTPUT_FILE = PACKAGE_ROOT / "outputs" / "bulk_producer_shares_result.json"
EXPECTED_TOTAL = 804_476

NAMED_BULK_PRODUCERS = ("roadwy/DefenderYara", "HydraDragonAntivirus/HydraDragonPlatform")
LARGEST_REPOSITORY = "chainguard-dev/malcontent"

# Reference values reported in the paper's abstract and Section III-D.
PAPER_VALUES = {
    "named_bulk_producers": {"revisions": 232_297, "pct": 28.9},
    "program_generated_or_aggregator": {"repositories": 12, "revisions": 739_341, "pct": 91.9},
    "largest_repository": {"repo": LARGEST_REPOSITORY, "revisions": 329_217, "pct": 40.9},
}


def load_labels(path: Path) -> dict[str, str]:
    with path.open("r", encoding="utf-8") as handle:
        entries = json.load(handle)
    return {entry["repo"]: entry["label"] for entry in entries}


def count_revisions_per_repo(dedup_index: Path) -> tuple[Counter, int]:
    counts: Counter = Counter()
    total = 0
    with dedup_index.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            counts[record.get("repo", "")] += 1
            total += 1
    return counts, total


def compute(dedup_index: Path, labels_path: Path) -> dict:
    labels = load_labels(labels_path)
    repo_counts, total = count_revisions_per_repo(dedup_index)

    named_bulk = sum(repo_counts.get(r, 0) for r in NAMED_BULK_PRODUCERS)
    program_or_agg_repos = [r for r, label in labels.items() if label in ("program-generated", "aggregator")]
    program_or_agg = sum(repo_counts.get(r, 0) for r in program_or_agg_repos)
    largest = repo_counts.get(LARGEST_REPOSITORY, 0)

    result = {
        "total_revisions": total,
        "expected_total": EXPECTED_TOTAL,
        "total_matches_expected": total == EXPECTED_TOTAL,
        "named_bulk_producers": {
            "repos": list(NAMED_BULK_PRODUCERS),
            "per_repo": {r: repo_counts.get(r, 0) for r in NAMED_BULK_PRODUCERS},
            "revisions": named_bulk,
            "pct": round(100.0 * named_bulk / total, 1) if total else None,
        },
        "program_generated_or_aggregator": {
            "repository_count": len(program_or_agg_repos),
            "repositories": sorted(program_or_agg_repos),
            "revisions": program_or_agg,
            "pct": round(100.0 * program_or_agg / total, 1) if total else None,
        },
        "largest_repository": {
            "repo": LARGEST_REPOSITORY,
            "revisions": largest,
            "pct": round(100.0 * largest / total, 1) if total else None,
        },
    }

    comparison = {}
    comparison["named_bulk_producers"] = {
        "revisions_paper": PAPER_VALUES["named_bulk_producers"]["revisions"],
        "revisions_computed": named_bulk,
        "revisions_match": named_bulk == PAPER_VALUES["named_bulk_producers"]["revisions"],
        "pct_paper": PAPER_VALUES["named_bulk_producers"]["pct"],
        "pct_computed": result["named_bulk_producers"]["pct"],
    }
    comparison["program_generated_or_aggregator"] = {
        "repositories_paper": PAPER_VALUES["program_generated_or_aggregator"]["repositories"],
        "repositories_computed": len(program_or_agg_repos),
        "repositories_match": len(program_or_agg_repos) == PAPER_VALUES["program_generated_or_aggregator"]["repositories"],
        "revisions_paper": PAPER_VALUES["program_generated_or_aggregator"]["revisions"],
        "revisions_computed": program_or_agg,
        "revisions_match": program_or_agg == PAPER_VALUES["program_generated_or_aggregator"]["revisions"],
        "pct_paper": PAPER_VALUES["program_generated_or_aggregator"]["pct"],
        "pct_computed": result["program_generated_or_aggregator"]["pct"],
    }
    comparison["largest_repository"] = {
        "revisions_paper": PAPER_VALUES["largest_repository"]["revisions"],
        "revisions_computed": largest,
        "revisions_match": largest == PAPER_VALUES["largest_repository"]["revisions"],
        "pct_paper": PAPER_VALUES["largest_repository"]["pct"],
        "pct_computed": result["largest_repository"]["pct"],
    }
    result["comparison_against_paper"] = comparison
    return result


def _self_test() -> None:
    """Synthetic dedup index + labels, no file I/O: checks the three shares add up
    correctly and that a repository absent from the labels file (never reaching the
    100-revision threshold) is excluded from the program-generated/aggregator sum rather
    than silently counted."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        dedup_path = Path(tmp) / "dedup.jsonl"
        labels_path = Path(tmp) / "labels.json"

        rows = (
            [{"repo": "roadwy/DefenderYara"}] * 3
            + [{"repo": "HydraDragonAntivirus/HydraDragonPlatform"}] * 2
            + [{"repo": "chainguard-dev/malcontent"}] * 4
            + [{"repo": "agg/x"}] * 1
            + [{"repo": "below-threshold/y"}] * 1  # not in labels -- must not count
        )
        with dedup_path.open("w", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write(json.dumps(row) + "\n")

        labels = [
            {"repo": "roadwy/DefenderYara", "label": "program-generated", "evidence": "synthetic"},
            {"repo": "HydraDragonAntivirus/HydraDragonPlatform", "label": "program-generated", "evidence": "synthetic"},
            {"repo": "chainguard-dev/malcontent", "label": "aggregator", "evidence": "synthetic"},
            {"repo": "agg/x", "label": "aggregator", "evidence": "synthetic"},
        ]
        with labels_path.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(labels, handle)

        result = compute(dedup_path, labels_path)
        assert result["total_revisions"] == 11, result["total_revisions"]
        assert result["named_bulk_producers"]["revisions"] == 5, result["named_bulk_producers"]
        # program-generated/aggregator: DefenderYara(3) + HydraDragon(2) + malcontent(4) + agg/x(1) = 10;
        # below-threshold/y(1) must be excluded (negative control: it is NOT in labels.json).
        assert result["program_generated_or_aggregator"]["revisions"] == 10, result["program_generated_or_aggregator"]
        assert result["program_generated_or_aggregator"]["repository_count"] == 4
        assert result["largest_repository"]["revisions"] == 4

    print("self-test passed: bulk-producer sum, label-group sum with below-threshold exclusion, largest-repo lookup")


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

    result = compute(args.dedup_index, args.labels)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(result, handle, indent=2)
        handle.write("\n")

    print(f"CONTROL: total revisions = {result['total_revisions']} "
          f"(expected {result['expected_total']}, match={result['total_matches_expected']})")
    for key, cell in result["comparison_against_paper"].items():
        print(f"  {key}: {cell}")
    print(f"\nwrote {args.output}")


if __name__ == "__main__":
    main()
