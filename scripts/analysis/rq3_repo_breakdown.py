"""Repository-level breakdown of the RQ3 intent-annotation sample (Section III-D /
Section "Inductive Intent Classification"), reproducing:

    "the two bulk-producer repositories contribute 344 of the 384 records (89.6%)"

Input: ``data/processed/rq2_intent_classification.jsonl`` (384 records, shipped directly --
small enough to ship, per ``DATA.md``). This is a plain per-repository count, no classifier
needed: it counts how many of the 384 annotated records come from each repository.

Usage:
    python scripts/analysis/rq3_repo_breakdown.py
    python scripts/analysis/rq3_repo_breakdown.py --self-test
"""
from __future__ import annotations

import argparse
import json
import logging
from collections import Counter
from pathlib import Path

logger = logging.getLogger("rq3_repo_breakdown")

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
INTENT_FILE = PACKAGE_ROOT / "data" / "processed" / "rq2_intent_classification.jsonl"
OUTPUT_FILE = PACKAGE_ROOT / "outputs" / "rq3_repo_breakdown_result.json"

BULK_PRODUCER_REPOS = ("roadwy/DefenderYara", "HydraDragonAntivirus/HydraDragonPlatform")

# Reference values reported in the paper, Section "Inductive Intent Classification".
PAPER_VALUES = {
    "total_records": 384,
    "bulk_producer_records": 344,
    "bulk_producer_pct": 89.6,
    "per_repo": {"roadwy/DefenderYara": 246, "HydraDragonAntivirus/HydraDragonPlatform": 98},
}


def count_by_repo(path: Path) -> tuple[Counter, int]:
    counts: Counter = Counter()
    total = 0
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            repo = record.get("RepoName") or record.get("repo") or ""
            counts[repo] += 1
            total += 1
    return counts, total


def compute(path: Path) -> dict:
    counts, total = count_by_repo(path)
    bulk_total = sum(counts.get(r, 0) for r in BULK_PRODUCER_REPOS)
    pct = round(100.0 * bulk_total / total, 1) if total else None

    result = {
        "total_records": total,
        "distinct_repositories": len(counts),
        "per_repo_counts": dict(counts.most_common()),
        "bulk_producer_repos": list(BULK_PRODUCER_REPOS),
        "bulk_producer_records": bulk_total,
        "bulk_producer_pct": pct,
        "comparison_against_paper": {
            "total_records_match": total == PAPER_VALUES["total_records"],
            "bulk_producer_records_paper": PAPER_VALUES["bulk_producer_records"],
            "bulk_producer_records_computed": bulk_total,
            "bulk_producer_records_match": bulk_total == PAPER_VALUES["bulk_producer_records"],
            "bulk_producer_pct_paper": PAPER_VALUES["bulk_producer_pct"],
            "bulk_producer_pct_computed": pct,
            "per_repo_paper": PAPER_VALUES["per_repo"],
            "per_repo_computed": {r: counts.get(r, 0) for r in BULK_PRODUCER_REPOS},
        },
    }
    return result


def _self_test() -> None:
    """Synthetic 5-record sample, no file I/O: 3 records from the two bulk-producer
    repos, 2 from elsewhere. Positive control: the bulk share is counted correctly.
    Negative control: a repo not in BULK_PRODUCER_REPOS must not be counted toward it."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "sample.jsonl"
        rows = [
            {"RepoName": "roadwy/DefenderYara"},
            {"RepoName": "roadwy/DefenderYara"},
            {"RepoName": "HydraDragonAntivirus/HydraDragonPlatform"},
            {"RepoName": "some/other-repo"},
            {"RepoName": "some/other-repo"},
        ]
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write(json.dumps(row) + "\n")

        result = compute(path)
        assert result["total_records"] == 5, result["total_records"]
        assert result["bulk_producer_records"] == 3, result["bulk_producer_records"]
        assert result["bulk_producer_pct"] == 60.0, result["bulk_producer_pct"]
        assert result["per_repo_counts"]["some/other-repo"] == 2

    print("self-test passed: per-repo counting and bulk-producer share with a non-bulk-producer negative control")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, default=INTENT_FILE)
    parser.add_argument("--output", type=Path, default=OUTPUT_FILE)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(message)s")

    if args.self_test:
        _self_test()
        return

    result = compute(args.input)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(result, handle, indent=2)
        handle.write("\n")

    print(f"total records = {result['total_records']} (expected {PAPER_VALUES['total_records']})")
    print(f"bulk-producer records = {result['bulk_producer_records']} ({result['bulk_producer_pct']}%), "
          f"paper: {PAPER_VALUES['bulk_producer_records']} ({PAPER_VALUES['bulk_producer_pct']}%)")
    print(f"match: {result['comparison_against_paper']['bulk_producer_records_match']}")
    print(f"\nwrote {args.output}")


if __name__ == "__main__":
    main()
