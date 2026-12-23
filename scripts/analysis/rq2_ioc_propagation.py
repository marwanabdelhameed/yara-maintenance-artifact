"""
Find detection strings added in parallel across rules in the same commit.
Writes added_string_analysis.csv and shared_strings_global.csv.
"""

import sys
from pathlib import Path

import json
from collections import defaultdict, Counter
from itertools import combinations

import pandas as pd
from tqdm import tqdm
from Levenshtein import ratio as lev_ratio

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import resolve_dataset, OUTPUTS_DIR


# ---------------------------------------------------------------------------
# string adds per commit
# child \ parent on string values
# ---------------------------------------------------------------------------

def extract_added_strings(parent: dict, child: dict) -> list:
    """String literals present in child but not parent."""
    def to_set(raw: dict) -> dict:
        """Map normalized string value -> plyara dict."""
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


def load_commits(dataset_path: str) -> dict:
    """Group evolution rows by commit; keep commits with 2-100 rules."""
    commit_groups = defaultdict(list)

    with open(dataset_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue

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
        # need >=2 rules with adds
        and sum(1 for r in rules if r["added_strings"]) >= 2
    }

    print(f"[load] {len(commit_groups)} commits totaux")
    print(f"[filter] {len(filtered)} commits with 2-100 rules and string adds")
    return filtered


# ---------------------------------------------------------------------------
# shared adds within commit
# near-dup via Levenshtein ratio
# ---------------------------------------------------------------------------

def find_shared_strings(rules: list, sim_threshold: float = 0.90) -> list:
    """Find string adds shared across rules in one commit."""
    # value -> rules that added it
    # D'abord les correspondances exactes
    exact_index = defaultdict(list)
    for r in rules:
        for s in r["added_strings"]:
            exact_index[s["value"]].append({
                "rule": r["rule"],
                "repo": r["repo"],
                "string": s,
            })

    shared_groups = []

    # Exact matches (sim = 1.0)
    for val, rule_list in exact_index.items():
        if len(rule_list) >= 2:
            shared_groups.append({
                "representative": val,
                "sim": 1.0,
                "n_rules": len(rule_list),
                "rules": [r["rule"] for r in rule_list],
                "repos": list(set(r["repo"] for r in rule_list)),
                "string_type": rule_list[0]["string"]["type"],
                "match_type": "exact",
            })

    # near-duplicates (not already in an exact group)
    # skip values already in exact groups
    # cap pairwise work
    all_added = []
    for r in rules:
        for s in r["added_strings"]:
            # Ignorer les strings trop courtes (bruit)
            if len(s["value"]) >= 6:
                all_added.append({
                    "rule": r["rule"],
                    "repo": r["repo"],
                    "string": s,
                })

    # cluster by similarity
    used = set()
    for i, a in enumerate(all_added):
        if i in used:
            continue
        group = [a]
        group_indices = [i]
        for j, b in enumerate(all_added[i+1:], start=i+1):
            if j in used:
                continue
            if a["rule"] == b["rule"]:
                continue
            sim = lev_ratio(a["string"]["value"], b["string"]["value"])
            if sim >= sim_threshold and sim < 1.0:  # exact match already counted
                group.append(b)
                group_indices.append(j)

        if len(group) >= 2:
            for idx in group_indices:
                used.add(idx)
            shared_groups.append({
                "representative": a["string"]["value"],
                "sim": round(
                    sum(lev_ratio(group[0]["string"]["value"], g["string"]["value"])
                        for g in group) / len(group), 4
                ),
                "n_rules": len(group),
                "rules": [g["rule"] for g in group],
                "repos": list(set(g["repo"] for g in group)),
                "string_type": a["string"]["type"],
                "match_type": "quasi",
            })

    # sort by rule coverage
    shared_groups.sort(key=lambda x: x["n_rules"], reverse=True)
    return shared_groups


# ---------------------------------------------------------------------------
# 3. Analyse globale
# ---------------------------------------------------------------------------

def analyze_all_commits(commits: dict, sim_threshold: float = 0.90):
    commit_rows = []
    global_string_counter = Counter()  # string -> commit count
    global_string_n_rules = defaultdict(list)  # string -> liste de n_rules

    for sha, rules in tqdm(commits.items(), desc="Commits", unit="commit"):
        shared = find_shared_strings(rules, sim_threshold)

        n_rules_with_adds = sum(1 for r in rules if r["added_strings"])

        if not shared:
            commit_rows.append({
                "commit_sha": sha,
                "n_rules_total": len(rules),
                "n_rules_with_adds": n_rules_with_adds,
                "n_shared_string_groups": 0,
                "top_string": None,
                "top_string_n_rules": None,
                "top_string_coverage": None,
                "top_string_type": None,
                "top_match_type": None,
                "has_mass_propagation": False,
            })
            continue

        top = shared[0]
        coverage = top["n_rules"] / len(rules)

        # Accumulation globale
        for g in shared:
            global_string_counter[g["representative"]] += 1
            global_string_n_rules[g["representative"]].append(g["n_rules"])

        commit_rows.append({
            "commit_sha": sha,
            "n_rules_total": len(rules),
            "n_rules_with_adds": n_rules_with_adds,
            "n_shared_string_groups": len(shared),
            "top_string": top["representative"],
            "top_string_n_rules": top["n_rules"],
            "top_string_coverage": round(coverage, 4),
            "top_string_type": top["string_type"],
            "top_match_type": top["match_type"],
            # mass if shared add covers >=50% rules
            "has_mass_propagation": coverage >= 0.50,
        })

    commit_df = pd.DataFrame(commit_rows)

    # global ranking
    global_rows = []
    for string, count in global_string_counter.most_common(50):
        n_rules_list = global_string_n_rules[string]
        global_rows.append({
            "string_value": string[:120],  # truncate display
            "n_commits_propagated": count,
            "mean_n_rules_per_commit": round(
                sum(n_rules_list) / len(n_rules_list), 2
            ),
            "max_n_rules_per_commit": max(n_rules_list),
        })

    global_df = pd.DataFrame(global_rows)
    return commit_df, global_df


# ---------------------------------------------------------------------------
# 4. Main
# ---------------------------------------------------------------------------

def main():
    import argparse
    parser = argparse.ArgumentParser()
    default_dataset = str(resolve_dataset("rules_dataset_evolution.jsonl"))
    parser.add_argument("--dataset", default=default_dataset)
    parser.add_argument("--output", default=str(OUTPUTS_DIR / "added_string_analysis.csv"))
    parser.add_argument("--global-output", default=str(OUTPUTS_DIR / "shared_strings_global.csv"))
    parser.add_argument("--sim-threshold", type=float, default=0.90,
                        help="Near-duplicate similarity threshold (default 0.90)")
    args = parser.parse_args()

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    commits = load_commits(args.dataset)

    print(f"\n[analyze] Scanning for mass IOC propagation...")
    commit_df, global_df = analyze_all_commits(commits, args.sim_threshold)

    commit_df.to_csv(args.output, index=False)
    global_df.to_csv(args.global_output, index=False)

    # --- Summary statistics ---
    print("\n=== IOC propagation summary ===")
    total = len(commit_df)
    n_shared = (commit_df["n_shared_string_groups"] > 0).sum()
    n_mass = commit_df["has_mass_propagation"].sum()

    print(f"Commits with shared string adds: "
          f"{n_shared} / {total} ({n_shared/total*100:.1f}%)")
    print(f"Mass propagation commits (>=50% rules): "
          f"{n_mass} / {total} ({n_mass/total*100:.1f}%)")

    print(f"\nMedian top-string coverage: "
          f"{commit_df['top_string_coverage'].median():.4f}")
    print(f"Mean rules per propagated string: "
          f"{commit_df['top_string_n_rules'].mean():.1f}")

    print(f"\nTop-string types:")
    print(commit_df["top_string_type"].value_counts())

    print(f"\nExact vs near-duplicate:")
    print(commit_df["top_match_type"].value_counts())

    print(f"\n=== Top 20 propagated strings ===")
    print(global_df.head(20).to_string(index=False))


if __name__ == "__main__":
    main()