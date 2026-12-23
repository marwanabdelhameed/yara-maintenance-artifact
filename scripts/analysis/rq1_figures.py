import sys
from pathlib import Path

import pandas as pd
import json
import matplotlib.pyplot as plt
import seaborn as sns
import numpy as np
from collections import Counter
import re

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import resolve_dataset

# --- Plot style ---
plt.rcParams.update({
    'font.size': 11,
    'axes.labelsize': 14,
    'axes.titlesize': 14,
    'legend.fontsize': 11,
    'figure.facecolor': 'white',
    'axes.facecolor': 'white',
})

INPUT_FILE = resolve_dataset("rules_metrics_deltas_fixed.jsonl")


def load_and_prep_data():
    print(" Loading metrics...")
    data = []
    with open(INPUT_FILE, "r", encoding="utf-8") as f:
        for line in f:
            try:
                data.append(json.loads(line))
            except json.JSONDecodeError:
                pass

    df = pd.DataFrame(data)
    df['Timestamp'] = pd.to_datetime(df['Timestamp'], utc=True)

    # base metric columns
    df['Delta_M'] = df['Deltas'].apply(lambda x: x.get('Delta_M', 0) if isinstance(x, dict) else 0)
    df['Delta_V'] = df['Deltas'].apply(lambda x: x.get('Delta_V', 0) if isinstance(x, dict) else 0)
    df['Delta_Ns'] = df['Deltas'].apply(lambda x: x.get('Delta_Ns', 0) if isinstance(x, dict) else 0)
    df['Delta_RDA'] = df['Deltas'].apply(lambda x: x.get('Delta_RDA', 0) if isinstance(x, dict) else 0)

    df['Abs_Delta_M'] = df['Deltas'].apply(lambda x: x.get('Abs_Delta_M', 0) if isinstance(x, dict) else 0)
    df['Abs_Delta_V'] = df['Deltas'].apply(lambda x: x.get('Abs_Delta_V', 0) if isinstance(x, dict) else 0)
    df['Abs_Delta_Ns'] = df['Delta_Ns'].abs()
    df['Abs_Delta_RDA'] = df['Delta_RDA'].abs()

    # logical mutations only (for early RQ1 plots)
    df_mut = df[
        (df['Abs_Delta_M'] > 0) | (df['Abs_Delta_V'] > 0) | (df['Abs_Delta_Ns'] > 0) | (df['Abs_Delta_RDA'] > 0)
        ].copy()

    # per-rule sequence index
    df_mut = df_mut.sort_values(by=['RepoName', 'RuleName', 'Timestamp'])
    df_mut['Sequence_Idx'] = df_mut.groupby(['RepoName', 'RuleName']).cumcount() + 1

    return df, df_mut


def classify_changeset(row):
    ast = row.get('AST_Node_Mutations', {})
    delta_ns = row['Delta_Ns']
    delta_rda = row['Delta_RDA']

    has_add = delta_ns > 0 or any(v > 0 for v in ast.values())
    has_rem = delta_ns < 0 or any(v < 0 for v in ast.values())
    has_mod = delta_rda != 0 or (not has_add and not has_rem)

    if has_add and has_mod and has_rem: return "addition + modification + removal"
    if has_add and has_rem: return "addition + removal"
    if has_mod and has_rem: return "modification + removal"
    if has_add and has_mod: return "modification + addition"
    if has_rem: return "only removal"
    if has_add: return "only addition"
    return "only modification"


CATEGORIES = [
    "addition + modification + removal", "addition + removal", "modification + removal",
    "modification + addition", "only removal", "only addition", "only modification"
]
COLORS = ["#d3d3d3", "#ffdab9", "#90ee90", "#dda0dd", "#ffffe0", "#add8e6", "#f1948a"]


def plot_changeset_size(df_mut):
    print(" Plot: changeset size histogram...")

    def count_total_changes(row):
        ast = row.get('AST_Node_Mutations', {})
        total = sum(abs(v) for v in ast.values()) + abs(row['Delta_Ns'])
        return total if total > 0 else 1

    df_mut['Total_Changes'] = df_mut.apply(count_total_changes, axis=1)
    df_mut['Changeset_Bin'] = df_mut['Total_Changes'].apply(lambda x: str(int(x)) if x < 10 else "10-max")

    counts = df_mut['Changeset_Bin'].value_counts(normalize=True)
    order = [str(i) for i in range(1, 10)] + ["10-max"]
    counts = counts.reindex(order).fillna(0)

    plt.figure(figsize=(8, 5))
    plt.bar(counts.index, counts.values, width=0.8, color='#1f77b4', edgecolor='white')
    plt.ylabel('Proportion of changesets')
    plt.xlabel('Number of changes in changeset')
    plt.title('Proportion of changesets in function of number of changes.', pad=20)
    plt.tight_layout()
    plt.savefig("RQ1_Changeset_Size_Histogram.pdf", format="pdf")
    plt.close()


def plot_stacked_area_evolution(df_mut):
    print(" Plot: stacked area (macro churn)...")
    df_mut['Change_Category'] = df_mut.apply(classify_changeset, axis=1)
    df_mut['Month'] = df_mut['Timestamp'].dt.to_period('M')
    monthly_counts = df_mut.groupby(['Month', 'Change_Category']).size().unstack(fill_value=0)
    monthly_counts = monthly_counts.resample('M').sum().fillna(0)
    monthly_props = monthly_counts.div(monthly_counts.sum(axis=1), axis=0).fillna(0)
    monthly_props_smoothed = monthly_props.rolling(window=6, min_periods=1, center=True).mean()
    monthly_props_smoothed = monthly_props_smoothed.div(monthly_props_smoothed.sum(axis=1), axis=0).fillna(0)
    monthly_props_smoothed.index = monthly_props_smoothed.index.to_timestamp()

    for cat in CATEGORIES:
        if cat not in monthly_props_smoothed.columns:
            monthly_props_smoothed[cat] = 0
    monthly_props_smoothed = monthly_props_smoothed[CATEGORIES]

    plt.figure(figsize=(10, 6))
    plt.stackplot(monthly_props_smoothed.index, monthly_props_smoothed.T, labels=CATEGORIES, colors=COLORS)
    plt.ylim(0, 1.0)
    plt.xlim(pd.Timestamp('2016-01-01'), df_mut['Timestamp'].max().tz_localize(None))
    plt.ylabel('Proportion of changesets')
    plt.legend(loc='upper center', bbox_to_anchor=(0.5, -0.1), ncol=2, frameon=True)
    plt.tight_layout()
    plt.savefig("RQ1_Stacked_Area_Evolution.pdf", format="pdf")
    plt.close()


def plot_deep_mutation_heatmap(df_mut):
    print(" Plot: sequence heatmap (Fig. 5)...")
    ast_counter = Counter()
    for ast_dict in df_mut['AST_Node_Mutations'].dropna():
        if isinstance(ast_dict, dict):
            for node, delta in ast_dict.items():
                if delta != 0: ast_counter[node] += 1
    top_ast_nodes = [node for node, count in ast_counter.most_common(10)]

    df_plot = df_mut.copy()
    df_plot['Seq_Bin'] = df_plot['Sequence_Idx'].apply(lambda x: str(x) if x < 10 else "10-max")

    rename_map = {'Delta_Ns': 'Metric: Detection Vol (Ns)',
                  'Delta_M': 'Metric: Logic Complexity (M)',
                  'Delta_RDA': 'Metric: Atom Density (RDA)'}

    analysis_cols = ['Delta_Ns', 'Delta_M', 'Delta_RDA']
    for node in top_ast_nodes:
        col_name = f'AST: {node}'
        df_plot[col_name] = df_plot['AST_Node_Mutations'].apply(
            lambda x: x.get(node, 0) if isinstance(x, dict) else 0
        )
        analysis_cols.append(col_name)

    order = [str(i) for i in range(1, 10)] + ["10-max"]

    color_data = df_plot.groupby('Seq_Bin')[analysis_cols].agg(lambda x: np.mean(np.sign(x)) * 100).reindex(order).T
    freq_data = df_plot.groupby('Seq_Bin')[analysis_cols].agg(lambda x: (np.count_nonzero(x) / len(x)) * 100).reindex(
        order).T

    color_data.index = [rename_map.get(c, c) for c in color_data.index]
    freq_data.index = [rename_map.get(c, c) for c in freq_data.index]

    plt.figure(figsize=(14, 9))
    sns.heatmap(color_data, annot=freq_data, fmt=".1f", cmap="RdBu_r", vmin=-100, vmax=100, center=0,
                cbar_kws={'label': 'Direction Index (Blue=Removals | Red=Additions)'},
                linewidths=0.5, linecolor='lightgray')

    plt.title("Deep Structural Impact: Color=Net Direction | Text=% Frequency of Change", pad=25)
    plt.xlabel("Maintenance Event Sequence (nth commit on the rule)")
    plt.ylabel("Impacted Metrics & Top AST Nodes")
    plt.tight_layout()
    plt.savefig("RQ1_Sequence_Deep_Structural_Impact.pdf", format="pdf")
    plt.close()


def plot_metadata_breakdown(df_all):
    print(" Plot: metadata breakdown...")

    meta_keys_counter = Counter()
    operation_counter = Counter()

    # 1. Extraction et nettoyage
    for _, row in df_all.iterrows():
        meta_deltas = row.get('Meta_Deltas', {})
        if not isinstance(meta_deltas, dict): continue

        tags_added = meta_deltas.get('tags_added', [])
        tags_removed = meta_deltas.get('tags_removed', [])
        meta_added = meta_deltas.get('meta_added', [])
        meta_removed = meta_deltas.get('meta_removed', [])
        meta_modified = meta_deltas.get('meta_modified', [])

        # count meta/tag operations
        if tags_added: operation_counter['Tags Added'] += 1
        if tags_removed: operation_counter['Tags Removed'] += 1
        if meta_added: operation_counter['Meta Key Added'] += 1
        if meta_removed: operation_counter['Meta Key Removed'] += 1
        if meta_modified: operation_counter['Meta Key Modified'] += 1

        # Fonction pour regrouper "hash_1", "hash_2", "hash_sample3" en "hash"
        def clean_key(k):
            k = str(k).lower().strip()
            # strip trailing digits/underscores (hash12 -> hash)
            k = re.sub(r'[\d_]+$', '', k)
            # drop trailing _sample suffix
            k = re.sub(r'_sample$', '', k)
            return k

        all_meta_keys = meta_added + meta_removed + meta_modified
        for k in all_meta_keys:
            meta_keys_counter[clean_key(k)] += 1

    # plots
    top_keys = meta_keys_counter.most_common(15)
    keys = [k[0] for k in top_keys]
    counts = [k[1] for k in top_keys]

    fig, axes = plt.subplots(1, 2, figsize=(14, 6))

    # subplot: operation types
    op_labels = list(operation_counter.keys())
    op_counts = list(operation_counter.values())

    if len(op_counts) > 0:
        op_counts, op_labels = zip(*sorted(zip(op_counts, op_labels)))  # Tri croissant
        axes[0].barh(op_labels, op_counts, color='#3498db', edgecolor='black')
        axes[0].set_title('Frequency of Metadata & Tag Operations', weight='bold')
        axes[0].set_xlabel('Number of Commits')

        # bar labels
        for i, v in enumerate(op_counts):
            axes[0].text(v + (max(op_counts) * 0.01), i, str(v), va='center')

    # subplot: top meta keys
    if len(counts) > 0:
        keys.reverse()
        counts.reverse()
        axes[1].barh(keys, counts, color='#2ecc71', edgecolor='black')
        axes[1].set_title('Top 15 Most Altered Metadata Keys', weight='bold')
        axes[1].set_xlabel('Total Modifications (Add/Rem/Mod)')

        # bar labels
        for i, v in enumerate(counts):
            axes[1].text(v + (max(counts) * 0.01), i, str(v), va='center')

    plt.tight_layout()
    plt.savefig("RQ1_Fig4_Metadata_Details.pdf", format="pdf")
    plt.close()


if __name__ == "__main__":
    df_all, df_mutations = load_and_prep_data()
    plot_changeset_size(df_mutations)
    plot_stacked_area_evolution(df_mutations)
    plot_deep_mutation_heatmap(df_mutations)

    # metadata breakdown figure
    plot_metadata_breakdown(df_all)
    print(" RQ1 figures written.")