"""
Per-commit structural dimension co-change statistics (RQ2 maintenance surface)
============================================================
For each commit, counts how many distinct structural dimensions
are touched simultaneously. This complements the FP-Growth analysis
by providing descriptive statistics on the "maintenance surface area."

Dimensions tracked (matching FP-Growth itemsets):
  - Meta_Key_Modified  (meta keys changed/added/removed)
  - Meta_Tags_Changed  (tags added/removed)
  - Metric_Ns_Changed  (string count changed)
  - Metric_M_Changed   (McCabe complexity changed)
  - Metric_RDA_Changed (Atom Density changed)
  - AST_Nodes_Changed  (any AST node mutation)

Input:  rules_metrics_deltas_fixed.jsonl
Output: console summary
"""

import sys
from pathlib import Path

import json
import numpy as np
from collections import Counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import resolve_dataset


def get_dimensions_touched(record):
    """
    Determine which structural dimensions were modified in a single rule update.
    Returns a frozenset of dimension labels.
    """
    dims = set()
    deltas = record.get("Deltas", {})

    # Metric dimensions
    if deltas.get("Delta_Ns", 0) != 0:
        dims.add("Ns_Changed")
    if deltas.get("Delta_M", 0) != 0:
        dims.add("M_Changed")
    if abs(deltas.get("Delta_RDA", 0)) > 1e-9:
        dims.add("RDA_Changed")

    # AST node mutations
    ast = record.get("AST_Node_Mutations", {})
    if ast and any(v != 0 for v in ast.values()):
        dims.add("AST_Nodes_Changed")

    # Metadata dimensions — check for meta/tag operations
    # These fields may vary by dataset; adapt field names as needed
    meta_parent = record.get("Metrics_Parent", {})
    meta_child = record.get("Metrics_Child", {})

    # If meta keys are tracked as separate fields:
    if record.get("Meta_Keys_Added") or record.get("Meta_Keys_Modified") or record.get("Meta_Keys_Removed"):
        dims.add("Meta_Key_Modified")
    if record.get("Tags_Added") or record.get("Tags_Removed"):
        dims.add("Meta_Tags_Changed")

    # Fallback: if no explicit meta fields, infer from the fact that
    # Ns/M/RDA are all zero but the record exists (= metadata-only change)
    if not dims:
        dims.add("Meta_Only")

    return frozenset(dims)


def main():
    INPUT_FILE = resolve_dataset("rules_metrics_deltas_fixed.jsonl")

    print(f" Loading {INPUT_FILE}...")
    records = []
    with open(INPUT_FILE, "r", encoding="utf-8") as f:
        for line in f:
            records.append(json.loads(line))
    print(f"   Total records: {len(records)}")

    # ─── Per-rule: dimensions touched ────────────────────────────────────
    print("\n Computing per-rule dimension profiles...")
    rule_dims = []
    for r in records:
        dims = get_dimensions_touched(r)
        rule_dims.append({
            "CommitSha": r["CommitSha"],
            "RuleName": r["RuleName"],
            "dims": dims,
            "n_dims": len(dims),
        })

    # ─── Per-commit: aggregate dimensions across all rules in commit ─────
    print(" Aggregating per-commit...")
    from collections import defaultdict
    commit_data = defaultdict(lambda: {"dims": set(), "n_rules": 0})

    for rd in rule_dims:
        sha = rd["CommitSha"]
        commit_data[sha]["dims"].update(rd["dims"])
        commit_data[sha]["n_rules"] += 1

    commit_stats = []
    for sha, info in commit_data.items():
        commit_stats.append({
            "CommitSha": sha,
            "n_rules": info["n_rules"],
            "n_dimensions": len(info["dims"]),
            "dimensions": frozenset(info["dims"]),
        })

    # ─── Stats: per-rule level ───────────────────────────────────────────
    per_rule_counts = [rd["n_dims"] for rd in rule_dims]
    print(f"\n{'='*65}")
    print("PER-RULE: Dimensions modified simultaneously")
    print(f"{'='*65}")
    print(f"  N updates:  {len(per_rule_counts)}")
    print(f"  Mean:       {np.mean(per_rule_counts):.2f}")
    print(f"  Median:     {np.median(per_rule_counts):.1f}")
    print(f"  Std:        {np.std(per_rule_counts):.2f}")
    print(f"  Min:        {min(per_rule_counts)}")
    print(f"  Max:        {max(per_rule_counts)}")
    print(f"  Q1 (25%):   {np.percentile(per_rule_counts, 25):.1f}")
    print(f"  Q3 (75%):   {np.percentile(per_rule_counts, 75):.1f}")

    print(f"\n  Distribution:")
    for ndim in sorted(set(per_rule_counts)):
        count = per_rule_counts.count(ndim)
        pct = count / len(per_rule_counts) * 100
        print(f"    {ndim} dimension(s): {count:6d} ({pct:5.1f}%)")

    # Most common dimension combinations (per rule)
    rule_combos = Counter(rd["dims"] for rd in rule_dims)
    print(f"\n  Top 10 dimension combinations (per rule):")
    for combo, count in rule_combos.most_common(10):
        pct = count / len(rule_dims) * 100
        label = " + ".join(sorted(combo)) if combo else "(none)"
        print(f"    {label:55s}: {count:6d} ({pct:5.1f}%)")

    # ─── Stats: per-commit level (filtered 2-100 rules) ─────────────────
    filtered = [c for c in commit_stats if 2 <= c["n_rules"] <= 100]
    if filtered:
        per_commit_dims = [c["n_dimensions"] for c in filtered]
        per_commit_rules = [c["n_rules"] for c in filtered]

        print(f"\n{'='*65}")
        print(f"PER-COMMIT (2-100 rules): Dimensions modified simultaneously")
        print(f"{'='*65}")
        print(f"  N commits:  {len(filtered)}")

        print(f"\n  Rules per commit:")
        print(f"    Mean:     {np.mean(per_commit_rules):.2f}")
        print(f"    Median:   {np.median(per_commit_rules):.1f}")
        print(f"    Std:      {np.std(per_commit_rules):.2f}")
        print(f"    Min:      {min(per_commit_rules)}")
        print(f"    Max:      {max(per_commit_rules)}")

        print(f"\n  Dimensions per commit:")
        print(f"    Mean:     {np.mean(per_commit_dims):.2f}")
        print(f"    Median:   {np.median(per_commit_dims):.1f}")
        print(f"    Std:      {np.std(per_commit_dims):.2f}")
        print(f"    Min:      {min(per_commit_dims)}")
        print(f"    Max:      {max(per_commit_dims)}")

        print(f"\n  Distribution:")
        for ndim in sorted(set(per_commit_dims)):
            count = per_commit_dims.count(ndim)
            pct = count / len(per_commit_dims) * 100
            print(f"    {ndim} dimension(s): {count:4d} ({pct:5.1f}%)")

        # Most common per-commit combos
        commit_combos = Counter(c["dimensions"] for c in filtered)
        print(f"\n  Top 10 dimension combinations (per commit):")
        for combo, count in commit_combos.most_common(10):
            pct = count / len(filtered) * 100
            label = " + ".join(sorted(combo)) if combo else "(none)"
            print(f"    {label:55s}: {count:4d} ({pct:5.1f}%)")

    # ─── Co-occurrence matrix ────────────────────────────────────────────
    all_dims = sorted(set(d for rd in rule_dims for d in rd["dims"]))
    if len(all_dims) > 1:
        print(f"\n{'='*65}")
        print("CO-OCCURRENCE MATRIX (per rule): P(dim_j | dim_i)")
        print(f"{'='*65}")

        # Count co-occurrences
        dim_counts = Counter()
        pair_counts = Counter()
        for rd in rule_dims:
            for d in rd["dims"]:
                dim_counts[d] += 1
            for d1 in rd["dims"]:
                for d2 in rd["dims"]:
                    if d1 != d2:
                        pair_counts[(d1, d2)] += 1

        # Print matrix
        header = f"{'':25s}" + "".join(f"{d[:12]:>13s}" for d in all_dims)
        print(header)
        for d1 in all_dims:
            row = f"{d1:25s}"
            for d2 in all_dims:
                if d1 == d2:
                    row += f"{'---':>13s}"
                else:
                    if dim_counts[d1] > 0:
                        prob = pair_counts[(d1, d2)] / dim_counts[d1]
                        row += f"{prob:>13.3f}"
                    else:
                        row += f"{'0':>13s}"
            print(row)

    print(f"\n{'='*65}")
    print("Done.")


if __name__ == "__main__":
    main()