"""Recompute the RQ3 exact-vs-quasi shared-addition split that the paper reports
(395 eligible commits, 106 whose largest shared addition is an exact copy).

The IOC-propagation table (``rq2_ioc_propagation_dedup.py``) already reports the eligible
count, the shared count, and how many of those commits have an EXACT match as their LARGEST
group. This script adds the more permissive count that the table does not print:
how many eligible commits contain an exact-match group ANYWHERE among their shared
groups, whether or not it is the largest one. A commit whose largest group is near-identical
(quasi) can still contain a smaller exact-match group, so "any exact" is always >= "largest
exact".

Reuses ``rq2_ioc_propagation_dedup.load_commits`` and ``find_shared_strings`` unchanged (same
commit grouping, same 0.90 Levenshtein-ratio threshold) over the deduplicated revision base
(``dedup_common.iter_dedup_records``, 804,476 keys).

Usage
-----
    python scripts/rerun/rq3_exact_groups.py
    python scripts/rerun/rq3_exact_groups.py --self-test
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dedup_common import iter_dedup_records, load_dedup_keys  # noqa: E402
from utils.paths import RULES_EVOLUTION_JSONL, RULE_REVISION_INDEX_DEDUP_JSONL, RERUN_DIR  # noqa: E402
import rq2_ioc_propagation_dedup as ioc  # noqa: E402

logger = logging.getLogger(__name__)

EXPECTED_ELIGIBLE = 395
EXPECTED_SHARED = 145
EXPECTED_LARGEST_EXACT = 106
EXPECTED_ANY_EXACT = 127


def compute_exact_group_counts(commits: dict, sim_threshold: float = 0.90) -> dict[str, int]:
    """For each eligible commit, find its shared-addition groups and classify it by whether
    its LARGEST group is exact and whether ANY of its groups is exact."""
    eligible = len(commits)
    shared = 0
    largest_exact = 0
    any_exact = 0
    for _, rules in commits.items():
        groups = ioc.find_shared_strings(rules, sim_threshold)
        if not groups:
            continue
        shared += 1
        if groups[0]["match_type"] == "exact":
            largest_exact += 1
        if any(g["match_type"] == "exact" for g in groups):
            any_exact += 1
    return {
        "eligible": eligible,
        "shared": shared,
        "largest_exact": largest_exact,
        "any_exact": any_exact,
    }


def self_test() -> None:
    """A commit whose largest group is quasi (3 near-identical strings) but which also carries
    a smaller EXACT pair must count toward ``any_exact`` and not toward ``largest_exact``, the
    distinction this script exists to surface. A second commit with only an exact largest
    group checks the ordinary case, and a third with no shared strings at all must not inflate
    either ``shared`` or either exact count."""
    # 20-char near-duplicates (one substitution each) so the Levenshtein ratio (~0.95) clears
    # the 0.90 quasi threshold; a 6-char exact pair stays a smaller, second-ranked group.
    base = "AAAAAAAAAAAAAAAAAAAA"
    commits = {
        "sha_mixed": [
            {"repo": "r", "rule": "a", "added_strings": [{"value": base, "type": "text", "modifiers": ()}]},
            {"repo": "r", "rule": "b", "added_strings": [{"value": base[:-1] + "B", "type": "text", "modifiers": ()}]},
            {"repo": "r", "rule": "c", "added_strings": [{"value": base[:-1] + "C", "type": "text", "modifiers": ()}]},
            {"repo": "r", "rule": "d", "added_strings": [{"value": "ZZZZZZ", "type": "text", "modifiers": ()}]},
            {"repo": "r", "rule": "e", "added_strings": [{"value": "ZZZZZZ", "type": "text", "modifiers": ()}]},
        ],
        "sha_exact_only": [
            {"repo": "r", "rule": "f", "added_strings": [{"value": "MMMMMM", "type": "text", "modifiers": ()}]},
            {"repo": "r", "rule": "g", "added_strings": [{"value": "MMMMMM", "type": "text", "modifiers": ()}]},
        ],
        "sha_no_shared": [
            {"repo": "r", "rule": "h", "added_strings": [{"value": "UNIQUE1", "type": "text", "modifiers": ()}]},
            {"repo": "r", "rule": "i", "added_strings": [{"value": "UNIQUE2", "type": "text", "modifiers": ()}]},
        ],
    }
    result = compute_exact_group_counts(commits)
    assert result["eligible"] == 3, result
    assert result["shared"] == 2, result  # sha_no_shared has no group at all
    # sha_mixed: largest group is the 3-string quasi cluster (near-duplicate 20-char strings),
    # so its largest group is NOT exact, but the 2-string ZZZZZZ pair IS an exact group -> any_exact.
    # sha_exact_only: its only (and therefore largest) group is exact.
    assert result["largest_exact"] == 1, result  # sha_exact_only only
    assert result["any_exact"] == 2, result  # sha_mixed (via ZZZZZZ) + sha_exact_only

    logger.info("self-test passed: a commit whose largest shared group is quasi but which also "
                "carries a smaller exact group counts toward any_exact and not largest_exact, "
                "and a commit with no shared strings inflates neither shared nor exact counts")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--evolution", type=Path, default=RULES_EVOLUTION_JSONL,
                         help="rules_dataset_evolution.jsonl")
    parser.add_argument("--dedup-index", type=Path, default=RULE_REVISION_INDEX_DEDUP_JSONL,
                         help="rule_revision_index_dedup.jsonl (804,476 deduplicated revisions)")
    parser.add_argument("--sim-threshold", type=float, default=0.90,
                         help="Levenshtein-ratio threshold for a quasi (near-identical) match")
    parser.add_argument("--progress-log", type=Path, default=RERUN_DIR / "rq3_exact_groups_progress.json",
                         help="progress file for the dedup-filtering stream")
    parser.add_argument("--output", type=Path, default=RERUN_DIR / "rq3_exact_groups.json",
                         help="where to write the full result as JSON, in addition to stdout")
    parser.add_argument("--log-level", default="INFO")
    parser.add_argument("--self-test", action="store_true", help="run the self-test and exit")
    args = parser.parse_args()
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.self_test:
        self_test()
        return

    keys = load_dedup_keys(args.dedup_index)
    records = iter_dedup_records(args.evolution, keys, progress_path=args.progress_log)
    commits, records_seen = ioc.load_commits(records)
    result = compute_exact_group_counts(commits, args.sim_threshold)
    result["dedup_records_seen"] = records_seen
    print(json.dumps(result, indent=2))

    controls = {
        "eligible_395": result["eligible"] == EXPECTED_ELIGIBLE,
        "shared_145": result["shared"] == EXPECTED_SHARED,
        "largest_exact_106": result["largest_exact"] == EXPECTED_LARGEST_EXACT,
        "any_exact_127": result["any_exact"] == EXPECTED_ANY_EXACT,
    }
    for name, ok in controls.items():
        if not ok:
            logger.warning("control %s failed (got %s)", name, result)
    result["controls"] = controls

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(result, handle, indent=2)


if __name__ == "__main__":
    main()
