import sys
from pathlib import Path

import json
from collections import Counter
import pandas as pd
import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import resolve_dataset

INPUT_FILE = resolve_dataset("rules_dataset_evolution.jsonl")

def classify_string(s):
    stype = s.get("type", "text")
    modifiers = s.get("modifiers", [])

    if stype == "byte":        # ← plyara uses type 'byte' for hex literals
        return "Hex Pattern"
    if stype == "regex":
        return "Regex"
    if "wide" in modifiers and "ascii" in modifiers:
        return "Text (wide+ascii)"
    if "wide" in modifiers:
        return "Text (wide)"
    if "nocase" in modifiers:
        return "Text (nocase)"
    return "Text (plain)"


def analyze_added_strings(file_path):
    print(" Profiling added strings...")
    type_counter = Counter()
    modifier_counter = Counter()
    total_additions = 0

    with open(file_path, 'r', encoding='utf-8') as f:
        for line in f:
            try:
                row = json.loads(line)
                parent_strings = row.get("RawParent", {}).get("strings", [])
                child_strings = row.get("RawChild", {}).get("strings", [])

                # Index par nom pour comparer
                parent_names = {s["name"] for s in parent_strings}
                child_names = {s["name"] for s in child_strings}

                # added string names
                added_names = child_names - parent_names
                added_strings = [s for s in child_strings if s["name"] in added_names]

                for s in added_strings:
                    total_additions += 1
                    type_counter[classify_string(s)] += 1
                    # per-modifier counts
                    for mod in s.get("modifiers", []):
                        modifier_counter[mod] += 1
                    if not s.get("modifiers"):
                        modifier_counter["(none)"] += 1

            except:
                continue

    print(f" {total_additions} string additions counted.")
    return type_counter, modifier_counter, total_additions


def plot_results(type_counter, modifier_counter, total):
    fig, axes = plt.subplots(1, 2, figsize=(14, 5))

    # plot: string types
    types = pd.Series(type_counter).sort_values(ascending=True)
    types_pct = types / total * 100

    types_pct.plot(kind='barh', ax=axes[0], color='#6C5B7B', edgecolor='black')
    axes[0].set_title("Types of Added Strings", pad=12)
    axes[0].set_xlabel("% of Added Strings")
    for i, v in enumerate(types_pct):
        axes[0].text(v + 0.3, i, f"{v:.1f}%", va='center')
    axes[0].set_xlim(0, types_pct.max() * 1.2)

    # plot: modifiers
    mods = pd.Series(modifier_counter).sort_values(ascending=True)
    mods_pct = mods / total * 100

    mods_pct.plot(kind='barh', ax=axes[1], color='#355C7D', edgecolor='black')
    axes[1].set_title("Modifiers on Added Strings", pad=12)
    axes[1].set_xlabel("% of Added Strings")
    for i, v in enumerate(mods_pct):
        axes[1].text(v + 0.3, i, f"{v:.1f}%", va='center')
    axes[1].set_xlim(0, mods_pct.max() * 1.2)

    plt.suptitle(f"Profile of IOC Additions (n={total:,} strings)", fontsize=14, y=1.02)
    plt.tight_layout()
    plt.savefig("RQ_StringAdditions_Profile.pdf", format="pdf", bbox_inches='tight')
    plt.close()
    print(" Wrote RQ_StringAdditions_Profile.pdf")


if __name__ == "__main__":
    type_counter, modifier_counter, total = analyze_added_strings(INPUT_FILE)

    print("\n Distribution des types :")
    for k, v in type_counter.most_common():
        print(f"  {k}: {v} ({v/total*100:.1f}%)")

    print("\n Distribution des modifiers :")
    for k, v in modifier_counter.most_common():
        print(f"  {k}: {v} ({v/total*100:.1f}%)")

    plot_results(type_counter, modifier_counter, total)