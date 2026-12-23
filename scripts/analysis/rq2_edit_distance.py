import sys
from pathlib import Path

import json
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import Levenshtein

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import resolve_dataset

INPUT_FILE = resolve_dataset("rules_dataset_evolution.jsonl")

# Edit-distance tiers (300-commit calibration, kappa=0.64)
T_TRIVIAL     = 20
T_MODERATE    = 419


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


def analyze_edit_distances(file_path):
    print(" Computing edit distances...")
    records = []

    with open(file_path, "r", encoding="utf-8") as f:
        for line in f:
            try:
                row = json.loads(line)
                parent_str = raw_rule_to_str(row["RawParent"])
                child_str  = raw_rule_to_str(row["RawChild"])
                dist = Levenshtein.distance(parent_str, child_str)
                records.append({
                    'edit_distance': dist,
                    'category':      classify_distance(dist),
                    'RepoName':      row.get("RepoName"),
                    'RuleName':      row.get("RuleName"),
                    'CommitSha':     row.get("CommitSha"),
                })
            except:
                continue

    df = pd.DataFrame(records)
    n  = len(df)
    order = ["Trivial", "Moderate", "Significant"]

    print(f" {n:,} transitions.")
    print(f"\n Tier distribution:")
    dist_pct = df['category'].value_counts(normalize=True).mul(100)
    for cat in order:
        print(f"  {cat:12s}: {dist_pct.get(cat, 0):.1f}%")

    print(f"\n Edit distance stats:")
    print(f"  Median: {df['edit_distance'].median():.0f} chars")
    print(f"  Moyenne : {df['edit_distance'].mean():.0f} chars")
    print(f"  P90     : {df['edit_distance'].quantile(0.90):.0f} chars")
    print(f"  P99     : {df['edit_distance'].quantile(0.99):.0f} chars")

    # --- Figure ---
    fig, axes = plt.subplots(1, 2, figsize=(14, 5))

    # plot: tier histogram
    counts = df['category'].value_counts(normalize=True).mul(100).reindex(order)
    bars = axes[0].bar(order, counts,
                       color=['#6C5B7B', '#355C7D', '#2C3E50'],
                       edgecolor='black')
    axes[0].set_title(
        f"Distribution of Commit Triviality Tiers\n"
        f"(thresholds: $d\\leq{T_TRIVIAL}$ / $d\\leq{T_MODERATE}$ chars, $\\kappa=0.64$)",
        pad=12)
    axes[0].set_ylabel("% of commits")
    for bar, v in zip(bars, counts):
        axes[0].text(bar.get_x() + bar.get_width() / 2,
                     v + 0.3, f"{v:.1f}%", ha='center', fontsize=10)

    # Plot 2 : Distribution log de la distance brute
    axes[1].hist(np.log1p(df['edit_distance']), bins=60,
                 color='#355C7D', edgecolor='black', alpha=0.8)
    axes[1].set_title("Edit Distance Distribution (log scale)", pad=12)
    axes[1].set_xlabel("log(1 + edit distance)")
    axes[1].set_ylabel("Number of commits")

    # threshold lines
    for val, label, color in [
        (np.log1p(T_TRIVIAL),  f'Trivial ≤{T_TRIVIAL}',    'green'),
        (np.log1p(T_MODERATE), f'Moderate ≤{T_MODERATE}',  'orange'),
    ]:
        axes[1].axvline(val, color=color, linestyle='--', alpha=0.8)
        axes[1].text(val + 0.05, axes[1].get_ylim()[1] * 0.85,
                     label, color=color, fontsize=8)

    for p, label in [(0.5, 'P50'), (0.90, 'P90'), (0.99, 'P99')]:
        val = np.log1p(df['edit_distance'].quantile(p))
        axes[1].axvline(val, color='red', linestyle=':', alpha=0.6)
        axes[1].text(val + 0.05, axes[1].get_ylim()[1] * 0.70,
                     label, color='red', fontsize=8)

    plt.suptitle(f"Triviality of YARA Commits (n={n:,})", fontsize=14, y=1.02)
    plt.tight_layout()
    plt.savefig("YARA_Edit_Distance.pdf", format='pdf', bbox_inches='tight')
    plt.close()
    print(" Wrote YARA_Edit_Distance.pdf")

    return df


if __name__ == "__main__":
    df = analyze_edit_distances(INPUT_FILE)