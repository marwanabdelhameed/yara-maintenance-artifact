"""Re-derive Table I's repository/commit counts from the data shipped in this package.

Every number comes from files in this package (`data/manifests/`,
`data/processed/yara_history_fast.csv`, and the deduplicated revision index -- rebuild it
first with `scripts/pipeline/build_dedup_index.py` if
`data/processed/rule_revision_index_dedup.jsonl` does not exist yet).

Reference counts the script compares its output against:
    collected repositories        403
    source repositories           340
    active source repositories    125
    commits fetched              9,148 (from 339 of the 340 source repositories)
    commits changing >=1 rule    2,397 (not reported in the paper)

Usage (from the package root):
    python scripts/analysis/corpus_counts.py
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_DIR = PACKAGE_ROOT / "data" / "manifests"
CLASSIFICATION_CSV = MANIFEST_DIR / "repository_classification.csv"
SOURCE_LIST = MANIFEST_DIR / "source_repositories.txt"
HISTORY_CSV = PACKAGE_ROOT / "data" / "processed" / "yara_history_fast.csv"
DEDUP_INDEX = PACKAGE_ROOT / "data" / "processed" / "rule_revision_index_dedup.jsonl"


def load_classification_names(path: Path) -> set[str]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return {row["full_name"] for row in rows}


def load_source_repositories(path: Path) -> list[str]:
    with path.open("r", encoding="utf-8") as handle:
        return [line.strip() for line in handle if line.strip()]


def load_history(path: Path) -> tuple[set[str], set[str]]:
    """Return (distinct commit SHAs, distinct repos) from the commit-history CSV."""
    shas: set[str] = set()
    repos: set[str] = set()
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            shas.add(row["sha"])
            repos.add(row["repo"])
    return shas, repos


def load_dedup_index(path: Path) -> tuple[set[str], set[str]]:
    """Return (distinct repos, distinct commit SHAs) from the deduplicated revision index."""
    repos: set[str] = set()
    commits: set[str] = set()
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            repos.add(record["repo"])
            commits.add(record["commit_sha"])
    return repos, commits


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()
    logging.basicConfig(level=args.log_level, format="%(message)s")

    if not DEDUP_INDEX.exists():
        raise FileNotFoundError(
            f"{DEDUP_INDEX} not found. Run `python scripts/pipeline/build_dedup_index.py` first "
            "(it rebuilds this file from the shipped rules_metrics_deltas_fixed.jsonl)."
        )

    classification_names = load_classification_names(CLASSIFICATION_CSV)
    source_repos = load_source_repositories(SOURCE_LIST)
    source_set = set(source_repos)
    collected = classification_names | source_set

    history_shas, history_repos = load_history(HISTORY_CSV)
    dedup_repos, dedup_commits = load_dedup_index(DEDUP_INDEX)
    active_source_repos = dedup_repos & source_set

    print(f"Classification manifest: {len(classification_names)} distinct repository names "
          f"({CLASSIFICATION_CSV.name})")
    print(f"Source repository list: {len(source_repos)} lines, {len(source_set)} distinct "
          f"({SOURCE_LIST.name})")
    print(f"Collected repositories (union of the two lists above): {len(collected)}")
    print(f"Commits fetched (distinct SHA in {HISTORY_CSV.name}): {len(history_shas)}")
    print(f"Repositories with >=1 fetched commit: {len(history_repos)} "
          f"({len(history_repos & source_set)} of them are source repositories)")
    print(f"Active source repositories (source repos with >=1 distinct revision in "
          f"{DEDUP_INDEX.name}): {len(active_source_repos)}")
    print(f"Commits changing >=1 rule (distinct commit_sha in {DEDUP_INDEX.name}): "
          f"{len(dedup_commits)}")

    expected = {
        "collected": 403,
        "source": 340,
        "active_source": 125,
        "commits_fetched": 9148,
        "commits_changing_rule": 2397,
    }
    observed = {
        "collected": len(collected),
        "source": len(source_set),
        "active_source": len(active_source_repos),
        "commits_fetched": len(history_shas),
        "commits_changing_rule": len(dedup_commits),
    }
    print()
    for key, expected_value in expected.items():
        status = "OK" if observed[key] == expected_value else "MISMATCH"
        print(f"[{status}] {key}: paper reports {expected_value}, computed {observed[key]}")


if __name__ == "__main__":
    main()
