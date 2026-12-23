import sys
from pathlib import Path

import pandas as pd
import json
import matplotlib.pyplot as plt
import seaborn as sns
from datetime import timedelta

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import resolve_dataset, PROCESSED_DIR, OUTPUTS_DIR


def identify_yara_bursts(jsonl_path, threshold_min=60, min_commits=3):
    """Mark maintenance bursts (>=3 commits within 60 minutes)."""
    # load jsonl
    records = []
    with open(jsonl_path, 'r', encoding='utf-8') as f:
        for line in f:
            records.append(json.loads(line))
    df = pd.DataFrame(records)

    # 2. Preprocessing
    df['Timestamp'] = pd.to_datetime(df['Timestamp'])
    df = df.sort_values(by=['RuleName', 'Timestamp'])

    # delta_t within rule
    df['delta_t'] = df.groupby('RuleName')['Timestamp'].diff()

    # candidate if neighbor within threshold
    is_near_prev = df['delta_t'] <= timedelta(minutes=threshold_min)
    is_near_next = df.groupby('RuleName')['delta_t'].shift(-1) <= timedelta(minutes=threshold_min)
    df['is_candidate'] = is_near_prev | is_near_next

    # 5. Segmentation en blocs contigus
    df['rule_changed'] = df['RuleName'] != df['RuleName'].shift(1)
    df['block_id'] = (df['is_candidate'] != df['is_candidate'].shift(1) | df['rule_changed']).cumsum()

    # burst = 3+ consecutive candidates
    burst_sizes = df[df['is_candidate']].groupby('block_id')['block_id'].transform('count')
    df['is_burst'] = df['is_candidate'] & (burst_sizes >= min_commits)

    # drop non-burst block ids
    df.loc[~df['is_burst'], 'block_id'] = -1

    return df


def generate_burst_visualizations(df, n_rules=15):
    """Print burst stats; optional timeline PDF."""
    # summary stats
    total_commits = len(df)
    burst_commits = df['is_burst'].sum()
    n_bursts = df[df['is_burst']]['block_id'].nunique()

    print("--- maintenance burst summary ---")
    print(f"Transitions: {total_commits}")
    print(f"In burst: {burst_commits} ({burst_commits / total_commits:.1%})")
    print(f"Burst sessions: {n_bursts}")

    # --- Visualisation (Strip Plot) ---
    # plot busiest rules only
    top_rules = df['RuleName'].value_counts().nlargest(n_rules).index
    plot_df = df[df['RuleName'].isin(top_rules)].copy()

    # days since first commit on rule
    plot_df['DaysSinceStart'] = plot_df.groupby('RuleName')['Timestamp'].transform(lambda x: (x - x.min()).dt.days)

    plt.figure(figsize=(14, 8))
    sns.set_style("whitegrid")

    # gray=routine, red=burst
    sns.stripplot(
        data=plot_df,
        x='DaysSinceStart',
        y='RuleName',
        hue='is_burst',
        palette={True: '#e74c3c', False: '#bdc3c7'},
        alpha=0.7,
        s=7,
        jitter=0.2
    )

    plt.title("YARA maintenance timeline", fontsize=14)
    plt.xlabel("Days since first commit on rule", fontsize=12)
    plt.ylabel(f"Top {n_rules} rules by commit count", fontsize=12)

    # legend
    handles, labels = plt.gca().get_legend_handles_labels()
    plt.legend(handles, ['Routine', 'Burst'], title="Maintenance regime")

    plt.tight_layout()
    plt.savefig("YARA_Maintenance_Timeline.pdf")
    print("Wrote YARA_Maintenance_Timeline.pdf")


# ---
if __name__ == "__main__":
    path = resolve_dataset("rules_metrics_deltas_fixed.jsonl")
    results_df = identify_yara_bursts(path)
    generate_burst_visualizations(results_df)

    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    results_df.to_csv(PROCESSED_DIR / "yara_maintenance_bursts_identified.csv", index=False)