import sys
from pathlib import Path

import json
import pandas as pd
import numpy as np
import Levenshtein
from datetime import timedelta

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import resolve_dataset

# Edit-distance tiers (300-commit calibration, kappa=0.64)
T_TRIVIAL  = 20
T_MODERATE = 419


def raw_rule_to_str(raw: dict) -> str:
    parts = []
    for s in raw.get("strings", []):
        mods = " ".join(s.get("modifiers", []))
        parts.append(f"{s['name']} = {s['value']} {mods}".strip())
    parts.append(" ".join(raw.get("condition_terms", [])))
    for m in sorted(raw.get("metadata", []), key=lambda x: list(x.keys())[0]):
        for k, v in m.items():
            parts.append(f"{k} = {v}")
    return "\n".join(parts)


def classify_distance(d: int) -> str:
    if d <= T_TRIVIAL:  return "Trivial"
    if d <= T_MODERATE: return "Moderate"
    return "Significant"


def generate_latex_table(metrics_file, evolution_file):
    # edit distances
    print(" Computing edit distances...")
    edit_distances = {}
    with open(evolution_file, "r", encoding="utf-8") as f:
        for line in f:
            try:
                row = json.loads(line)
                key = (row.get("RepoName"), row.get("RuleName"), row.get("CommitSha"))
                edit_distances[key] = Levenshtein.distance(
                    raw_rule_to_str(row["RawParent"]),
                    raw_rule_to_str(row["RawChild"])
                )
            except:
                continue
    print(f" {len(edit_distances):,} distances indexed.")

    # burst flags
    print(" Loading rows for burst table...")
    records = []
    with open(metrics_file, "r", encoding="utf-8") as f:
        for line in f:
            try:
                record = json.loads(line)
                key  = (record.get("RepoName"), record.get("RuleName"), record.get("CommitSha"))
                dist = edit_distances.get(key)
                if dist is None:
                    continue
                records.append({
                    'RuleName':  record.get("RuleName"),
                    'Timestamp': pd.to_datetime(record['Timestamp']),
                    'edit_dist': dist,
                })
            except:
                continue

    df = pd.DataFrame(records).sort_values(['RuleName', 'Timestamp'])
    df['Tier'] = df['edit_dist'].apply(classify_distance)

    # --- 3. Bursts ---
    df['dt'] = df.groupby('RuleName')['Timestamp'].diff()
    threshold    = timedelta(minutes=60)
    is_near_prev = df['dt'] <= threshold
    is_near_next = df.groupby('RuleName')['dt'].shift(-1) <= threshold
    df['is_candidate'] = is_near_prev | is_near_next
    df['block_id']     = (df['is_candidate'] != df['is_candidate'].shift(1)).cumsum()
    burst_sizes        = df[df['is_candidate']].groupby('block_id')['block_id'].transform('count')
    df['is_burst']     = df['is_candidate'] & (burst_sizes >= 3)

    # aggregate table
    order  = ["Trivial", "Moderate", "Significant"]
    ranges = {
        "Trivial":     f"$d \\le {T_TRIVIAL}$",
        "Moderate":    f"${T_TRIVIAL} < d \\le {T_MODERATE}$",
        "Significant": f"$d > {T_MODERATE}$",
    }

    n               = len(df)
    median_dist     = df['edit_dist'].median()
    total_burst_pct = df['is_burst'].mean() * 100

    stats = []
    for tier in order:
        subset    = df[df['Tier'] == tier]
        freq      = len(subset) / n * 100
        burst_pct = subset['is_burst'].mean() * 100
        stats.append((tier, freq, burst_pct))

    # --- 5. LaTeX ---
    print("\n" + "=" * 60)
    print("\\begin{table}[ht]")
    print("\\centering")
    print("\\caption{Distribution of commit triviality and burst frequency")
    print("based on edit distance $d$ (chars). Thresholds calibrated on")
    print(f"300 annotated commits (Cohen's $\\kappa = 0.64$):")
    print(f"trivial $\\le {T_TRIVIAL}$, significant $> {T_MODERATE}$.}}")
    print("\\label{tab:magnitude_burst_dist}")
    print("\\begin{tabular}{llrr}")
    print("\\hline")
    print("\\textbf{Tier} & \\textbf{Edit Distance} & "
          "\\textbf{Freq. (\\%)} & \\textbf{In Burst (\\%)} \\\\ \\hline")
    for tier, freq, burst_pct in stats:
        print(f"{tier} & {ranges[tier]} & {freq:.2f}\\% & {burst_pct:.2f}\\% \\\\")
    print("\\hline")
    print(f"\\textbf{{Total}} & \\textbf{{Median $d$: {median_dist:.0f}}} & "
          f"\\textbf{{{n:,} commits}} & "
          f"\\textbf{{{total_burst_pct:.2f}\\%}} \\\\ \\hline")
    print("\\end{tabular}")
    print("\\end{table}")


if __name__ == "__main__":
    generate_latex_table(
        metrics_file=str(resolve_dataset("rules_metrics_deltas_fixed.jsonl")),
        evolution_file=str(resolve_dataset("rules_dataset_evolution.jsonl")),
    )