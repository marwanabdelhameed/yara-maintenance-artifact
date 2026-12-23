"""Table 8 (mass-propagated IOCs) re-run on the deduplicated revision base.

Same commit-level shared-string logic as ``scripts/analysis/rq2_ioc_propagation.py``
(exact and near-duplicate string adds shared across rules in one commit),
applied after filtering ``rules_dataset_evolution.jsonl`` to the
804,476-revision dedup index
(data/processed/rule_revision_index_dedup.jsonl, package-relative; rebuild via scripts/pipeline/build_dedup_index.py).
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd
from Levenshtein import ratio as lev_ratio
from tqdm import tqdm

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dedup_common import EXPECTED_DEDUP_COUNT, PACKAGE_ROOT, iter_dedup_records, load_dedup_keys  # noqa: E402
from utils.paths import OUTPUTS_DIR, resolve_dataset  # noqa: E402


def _relpath(path: Path) -> str:
    """Package-relative, forward-slashed path for a JSON output field, never an absolute
    local path, which would leak the machine's directory layout."""
    try:
        return path.resolve().relative_to(PACKAGE_ROOT).as_posix()
    except ValueError:
        return path.as_posix()

logger = logging.getLogger(__name__)

INPUT_FILE = resolve_dataset("rules_dataset_evolution.jsonl")


def extract_added_strings(parent: dict, child: dict) -> list[dict]:
    """String literals present in child but not parent."""
    def to_set(raw: dict) -> dict:
        index = {}
        for s in raw.get("strings", []) or []:
            val = (s.get("value", "") or "").strip()
            if val:
                index[val] = s
        return index

    parent_strings = to_set(parent)
    child_strings = to_set(child)

    added = []
    for val, s in child_strings.items():
        if val not in parent_strings:
            added.append({
                "value": val,
                "type": s.get("type", ""),
                "modifiers": tuple(sorted(s.get("modifiers", []) or [])),
            })
    return added


def load_commits(records) -> tuple[dict, int]:
    """Group dedup-filtered evolution rows by commit; keep commits with 2-100 rules."""
    commit_groups: dict = defaultdict(list)
    records_seen = 0

    for rec in records:
        records_seen += 1
        sha = rec.get("CommitSha", "")
        parent = rec.get("RawParent", {}) or {}
        child = rec.get("RawChild", {}) or {}

        added = extract_added_strings(parent, child)

        commit_groups[sha].append({
            "repo": rec.get("RepoName", ""),
            "rule": rec.get("RuleName", ""),
            "added_strings": added,
        })

    filtered = {
        sha: rules
        for sha, rules in commit_groups.items()
        if 2 <= len(rules) <= 100
        and sum(1 for r in rules if r["added_strings"]) >= 2
    }

    logger.info("%d commits total, %d after 2-100 rules + >=2 string-add filter", len(commit_groups), len(filtered))
    return filtered, records_seen


def find_shared_strings(rules: list, sim_threshold: float = 0.90) -> list[dict]:
    """Find string adds shared across rules in one commit."""
    exact_index: dict = defaultdict(list)
    for r in rules:
        for s in r["added_strings"]:
            exact_index[s["value"]].append({
                "rule": r["rule"],
                "repo": r["repo"],
                "string": s,
            })

    shared_groups = []

    for val, rule_list in exact_index.items():
        if len(rule_list) >= 2:
            shared_groups.append({
                "representative": val,
                "sim": 1.0,
                "n_rules": len(rule_list),
                "rules": [r["rule"] for r in rule_list],
                "repos": list({r["repo"] for r in rule_list}),
                "string_type": rule_list[0]["string"]["type"],
                "match_type": "exact",
            })

    all_added = []
    for r in rules:
        for s in r["added_strings"]:
            if len(s["value"]) >= 6:
                all_added.append({
                    "rule": r["rule"],
                    "repo": r["repo"],
                    "string": s,
                })

    used = set()
    for i, a in enumerate(all_added):
        if i in used:
            continue
        group = [a]
        group_indices = [i]
        for j, b in enumerate(all_added[i + 1:], start=i + 1):
            if j in used:
                continue
            if a["rule"] == b["rule"]:
                continue
            sim = lev_ratio(a["string"]["value"], b["string"]["value"])
            if sim >= sim_threshold and sim < 1.0:
                group.append(b)
                group_indices.append(j)

        if len(group) >= 2:
            for idx in group_indices:
                used.add(idx)
            shared_groups.append({
                "representative": a["string"]["value"],
                "sim": round(
                    sum(lev_ratio(group[0]["string"]["value"], g["string"]["value"]) for g in group) / len(group), 4
                ),
                "n_rules": len(group),
                "rules": [g["rule"] for g in group],
                "repos": list({g["repo"] for g in group}),
                "string_type": a["string"]["type"],
                "match_type": "quasi",
            })

    shared_groups.sort(key=lambda x: x["n_rules"], reverse=True)
    return shared_groups


def analyze_all_commits(commits: dict, sim_threshold: float = 0.90,
                        keep_strings: int | None = 50) -> tuple[pd.DataFrame, pd.DataFrame]:
    commit_rows = []
    global_string_counter: Counter = Counter()
    global_string_n_rules: dict = defaultdict(list)

    for sha, rules in tqdm(commits.items(), desc="Commits", unit="commit"):
        shared = find_shared_strings(rules, sim_threshold)
        n_rules_with_adds = sum(1 for r in rules if r["added_strings"])

        if not shared:
            commit_rows.append({
                "commit_sha": sha, "n_rules_total": len(rules), "n_rules_with_adds": n_rules_with_adds,
                "n_shared_string_groups": 0, "top_string": None, "top_string_n_rules": None,
                "top_string_coverage": None, "top_string_type": None, "top_match_type": None,
                "has_mass_propagation": False,
            })
            continue

        top = shared[0]
        coverage = top["n_rules"] / len(rules)

        for g in shared:
            global_string_counter[g["representative"]] += 1
            global_string_n_rules[g["representative"]].append(g["n_rules"])

        commit_rows.append({
            "commit_sha": sha, "n_rules_total": len(rules), "n_rules_with_adds": n_rules_with_adds,
            "n_shared_string_groups": len(shared), "top_string": top["representative"],
            "top_string_n_rules": top["n_rules"], "top_string_coverage": round(coverage, 4),
            "top_string_type": top["string_type"], "top_match_type": top["match_type"],
            "has_mass_propagation": coverage >= 0.50,
        })

    commit_df = pd.DataFrame(commit_rows)

    global_rows = []
    for string, count in global_string_counter.most_common(keep_strings):
        n_rules_list = global_string_n_rules[string]
        global_rows.append({
            "string_value": string[:120],
            "n_commits_propagated": count,
            "mean_n_rules_per_commit": round(sum(n_rules_list) / len(n_rules_list), 2),
            "max_n_rules_per_commit": max(n_rules_list),
        })

    global_df = pd.DataFrame(global_rows)
    return commit_df, global_df


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=INPUT_FILE)
    parser.add_argument("--dedup-index", type=Path, default=None)
    parser.add_argument("--sim-threshold", type=float, default=0.90)
    parser.add_argument("--top", type=int, default=50,
                        help="strings kept in the global table; 0 keeps every string")
    parser.add_argument("--output", type=Path,
                         default=OUTPUTS_DIR / "rerun" / "ioc_propagation_dedup.csv")
    parser.add_argument("--global-output", type=Path,
                         default=OUTPUTS_DIR / "rerun" / "shared_strings_global_dedup.csv")
    parser.add_argument("--summary-output", type=Path,
                         default=(Path(__file__).resolve().parents[2] / "outputs" / "rerun" / "ioc_propagation_dedup.json"))
    parser.add_argument("--progress-file", type=Path,
                         default=(Path(__file__).resolve().parents[2] / "outputs" / "rerun" / "ioc_propagation_dedup_progress.json"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.summary_output.parent.mkdir(parents=True, exist_ok=True)
    start = time.time()

    dedup_kwargs = {} if args.dedup_index is None else {"dedup_path": args.dedup_index}
    dedup_keys = load_dedup_keys(**dedup_kwargs)
    logger.info("loaded %d dedup keys", len(dedup_keys))

    records = iter_dedup_records(args.input, dedup_keys, progress_path=args.progress_file)
    commits, records_seen = load_commits(records)
    logger.info("kept %d records (expected %d)", records_seen, EXPECTED_DEDUP_COUNT)

    commit_df, global_df = analyze_all_commits(commits, args.sim_threshold, args.top or None)
    commit_df.to_csv(args.output, index=False)
    global_df.to_csv(args.global_output, index=False)

    total = len(commit_df)
    n_shared = int((commit_df["n_shared_string_groups"] > 0).sum())
    n_mass = int(commit_df["has_mass_propagation"].sum())
    exact_count = int((commit_df["top_match_type"] == "exact").sum())
    quasi_count = int((commit_df["top_match_type"] == "quasi").sum())
    top_type_counts = commit_df["top_string_type"].value_counts().to_dict()
    mass_rows = commit_df[commit_df["has_mass_propagation"]]
    mean_rules_mass = float(mass_rows["top_string_n_rules"].mean()) if n_mass else None

    max_string_row = None
    if not global_df.empty:
        top_row = global_df.iloc[0]
        max_string_row = {
            "string_value": top_row["string_value"],
            "n_commits_propagated": int(top_row["n_commits_propagated"]),
            "max_n_rules_per_commit": int(top_row["max_n_rules_per_commit"]),
        }
    max_rules_single_string = int(commit_df["top_string_n_rules"].max()) if total else None

    output = {
        "input": _relpath(args.input),
        "records_kept": records_seen,
        "expected_dedup_count": EXPECTED_DEDUP_COUNT,
        "count_matches_expected": records_seen == EXPECTED_DEDUP_COUNT,
        "n_commits_2_100_with_string_adds": total,
        "n_commits_shared": n_shared,
        "pct_commits_shared": round(n_shared / total * 100, 1) if total else None,
        "n_commits_mass_propagation": n_mass,
        "pct_commits_mass_propagation": round(n_mass / total * 100, 1) if total else None,
        "mean_affected_rules_per_mass_event": round(mean_rules_mass, 1) if mean_rules_mass is not None else None,
        "exact_matches": exact_count,
        "pct_exact": round(exact_count / n_shared * 100, 1) if n_shared else None,
        "quasi_matches": quasi_count,
        "pct_quasi": round(quasi_count / n_shared * 100, 1) if n_shared else None,
        "top_string_type_counts": top_type_counts,
        "top_propagated_string": max_string_row,
        "max_rules_single_string_single_commit": max_rules_single_string,
        "wall_time_seconds": time.time() - start,
    }
    with args.summary_output.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(output, handle, indent=2)
    logger.info("wrote %s (wall time %.1fs)", args.summary_output, output["wall_time_seconds"])


if __name__ == "__main__":
    main()
