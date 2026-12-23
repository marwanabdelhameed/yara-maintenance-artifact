import sys
from pathlib import Path

import pandas as pd
import json
import numpy as np
import ruptures as rpt
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import resolve_dataset

INPUT_FILE = resolve_dataset("rules_metrics_deltas_fixed.jsonl")


def identify_trajectories():
    print(" PELT changepoint analysis on |dV|...")

    # load
    data = [json.loads(line) for line in open(INPUT_FILE, "r", encoding="utf-8")]
    df = pd.DataFrame(data)

    # base metric columns
    df['Delta_V'] = df['Deltas'].apply(lambda x: x.get('Delta_V', 0))
    df['Abs_Delta_V'] = df['Delta_V'].abs()
    df['Abs_Delta_M'] = df['Deltas'].apply(lambda x: x.get('Abs_Delta_M', 0))

    df = df.sort_values(by=['RepoName', 'RuleName', 'Timestamp'])
    df['Sequence_Idx'] = df.groupby(['RepoName', 'RuleName']).cumcount() + 1

    # ---------------------------------------------------------
    # 2. per-rule PELT on |dV|
    # ---------------------------------------------------------
    print("️ Fitting PELT per rule (>=6 commits)...")

    changepoints = []
    # rules with >=6 commits
    long_history_rules = df.groupby(['RepoName', 'RuleName']).filter(lambda x: len(x) >= 6)

    for (repo, rule), group in long_history_rules.groupby(['RepoName', 'RuleName']):
        # signal: |dV|
        signal = group['Abs_Delta_V'].values.reshape(-1, 1)

        try:
            # PELT L2 model
            algo = rpt.Pelt(model="l2").fit(signal)
            # penalty=2
            result = algo.predict(pen=2)

            # first changepoint before EOF
            if len(result) > 1 and result[0] < len(group):
                changepoints.append(result[0])
        except Exception:
            continue

    # global tau = median changepoint
    global_tau = int(np.median(changepoints)) if changepoints else 3
    print(f"\n Crystallization boundary:")
    print(f"   Median changepoint index: {global_tau}")
    print(f"   (from {len(changepoints)} rule trajectories)")

    # ---------------------------------------------------------
    # 3. VALIDATION STATISTIQUE (Data-Driven)
    # ---------------------------------------------------------
    # Mann-Whitney: first commit vs post-tau
    early = df[df['Sequence_Idx'] == 1].copy()
    mature = df[df['Sequence_Idx'] > global_tau].copy()

    print(f"\n---  TEST DE MANN-WHITNEY (Seuil: {global_tau}) ---")

    metrics = {
        'Abs_Delta_V': '$\Delta$ Halstead Volume (V)',
        'Abs_Delta_M': '$\Delta$ Logic Complexity (M)'
    }

    for col, label in metrics.items():
        u_stat, p_val = stats.mannwhitneyu(early[col], mature[col], alternative='two-sided')
        # Correction de Bonferroni
        p_adj = min(p_val * len(metrics), 1.0)

        print(f"{label:<30} | p-adj: {p_adj:.2e} | Significant: {p_adj < 0.05}")


if __name__ == "__main__":
    identify_trajectories()