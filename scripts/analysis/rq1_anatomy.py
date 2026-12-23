import sys
from pathlib import Path

import pandas as pd
import json
import matplotlib.pyplot as plt
import seaborn as sns

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import resolve_dataset, OUTPUTS_DIR

# --- Plot style ---
plt.rcParams.update({
    'font.size': 12,
    'axes.labelsize': 14,
    'axes.titlesize': 14,
    'figure.facecolor': 'white',
    'axes.facecolor': 'white',
})

INPUT_FILE = resolve_dataset("rules_metrics_deltas_fixed.jsonl")


def load_all_data():
    print(" Loading metrics (all transitions)...")
    data = []
    with open(INPUT_FILE, "r", encoding="utf-8") as f:
        for line in f:
            data.append(json.loads(line))

    df = pd.DataFrame(data)

    # Extractions
    df['Delta_M'] = df['Deltas'].apply(lambda x: x.get('Delta_M', 0))
    df['Delta_Ns'] = df['Deltas'].apply(lambda x: x.get('Delta_Ns', 0))
    df['Delta_RDA'] = df['Deltas'].apply(lambda x: x.get('Delta_RDA', 0))

    return df


def classify_yara_anatomy(row):
    """Label which YARA sections changed (meta, strings, condition)."""
    d_ns = abs(row.get('Delta_Ns', 0))
    d_m = abs(row.get('Delta_M', 0))
    d_rda = abs(row.get('Delta_RDA', 0))

    ast = row.get('AST_Node_Mutations', {})
    if not isinstance(ast, dict):
        ast = {}

    # strings section
    # Ns delta or string-related AST nodes
    string_nodes = ['StringExpression', 'RegexpExpression', 'HexExpression', 'StringModifier']
    has_strings = d_ns > 0 or any(ast.get(k, 0) != 0 for k in string_nodes if k in ast)

    # condition section
    # M/RDA or logic AST nodes
    logic_nodes = ['AndExpression', 'OrExpression', 'OfExpression', 'ForExpression', 'IntLiteralExpression',
                   'EqExpression', 'GeExpression']
    has_condition = d_m > 0 or d_rda > 0 or any(ast.get(k, 0) != 0 for k in logic_nodes if k in ast)

    # 3. Classification
    if has_strings and has_condition:
        return "Strings & Condition\n(Co-evolution)"
    elif has_condition:
        return "Condition Section Only\n(Logic & Thresholds)"
    elif has_strings:
        return "Strings Section Only\n(IOCs Updates)"
    else:
        # else metadata-only
        return "Meta & Tags Only\n(Context & References)"


def plot_anatomy_bar_chart(df):
    print(" Plot: high-level anatomy (RQ1 Fig. 1)...")

    df['Anatomy_Category'] = df.apply(classify_yara_anatomy, axis=1)

    # frequencies
    counts = df['Anatomy_Category'].value_counts(normalize=True) * 100

    plt.figure(figsize=(10, 6))

    # colors
    colors = ['#cccccc', '#1f77b4', '#ff7f0e', '#2ca02c']

    # horizontal bar chart
    ax = counts.plot(kind='barh', color=colors, edgecolor='black', linewidth=1.2)

    # largest bar on top
    plt.gca().invert_yaxis()

    plt.title("High-Level Anatomy of YARA Rule Maintenance", pad=20, weight='bold')
    plt.xlabel("Proportion of Commits (%)")
    plt.ylabel("YARA Rule Section Modified")

    # percent labels
    for i, v in enumerate(counts):
        ax.text(v + 1, i, f"{v:.1f}%", color='black', va='center', fontweight='bold')

    # x headroom for labels
    plt.xlim(0, max(counts) * 1.15)

    plt.tight_layout()
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    out = OUTPUTS_DIR / "RQ1_Fig1_HighLevel_Anatomy.pdf"
    plt.savefig(out, format="pdf")
    plt.close()


if __name__ == "__main__":
    df_all = load_all_data()
    plot_anatomy_bar_chart(df_all)
    print(f" Wrote {out}")