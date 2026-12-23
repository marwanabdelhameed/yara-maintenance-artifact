import sys
from pathlib import Path

import json
import pandas as pd
from mlxtend.preprocessing import TransactionEncoder
from mlxtend.frequent_patterns import fpgrowth

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import resolve_dataset, OUTPUTS_DIR

INPUT_FILE = resolve_dataset("rules_metrics_deltas_fixed.jsonl")
OUTPUT_PAIRS_FILE = OUTPUTS_DIR / "yara_frequent_pairs.csv"
OUTPUT_TRIPLETS_FILE = OUTPUTS_DIR / "yara_frequent_triplets.csv"

MIN_OCCURRENCES = 2
MAX_ITEMS_PER_COMMIT = 200


def prepare_transactions(file_path):
    print(" Building FP-Growth transactions...")
    commit_data = {}

    with open(file_path, 'r', encoding='utf-8') as f:
        for line in f:
            try:
                row = json.loads(line)
                sha = row.get('CommitSha')
                if not sha: continue

                if sha not in commit_data:
                    commit_data[sha] = set()

                if 'AST_Deltas' in row and isinstance(row['AST_Deltas'], dict):
                    for node, changed in row['AST_Deltas'].items():
                        if changed: commit_data[sha].add(f"AST_{node}_Modified")

                if 'Meta_Deltas' in row and isinstance(row['Meta_Deltas'], dict):
                    meta = row['Meta_Deltas']
                    if meta.get('tags_added') or meta.get('tags_removed'):
                        commit_data[sha].add("Meta_Tags_Changed")
                    if meta.get('meta_modified') or meta.get('meta_added'):
                        commit_data[sha].add("Meta_Key_Modified")

                if 'Deltas' in row:
                    deltas = row['Deltas']
                    if abs(deltas.get('Delta_Ns', 0)) > 0:
                        commit_data[sha].add("Metric_Ns_Changed")
                    if abs(deltas.get('Delta_RDA', 0)) > 0:
                        commit_data[sha].add("Metric_RDA_Changed")
            except:
                continue

    transactions = [list(items) for items in commit_data.values()
                    if 2 <= len(items) <= MAX_ITEMS_PER_COMMIT]

    print(f" {len(transactions)} multi-item commits.")
    return transactions


def run_mining(transactions):
    if not transactions:
        return pd.DataFrame(), pd.DataFrame()

    min_support = MIN_OCCURRENCES / len(transactions)
    print(f" FP-Growth (support min: {min_support:.4f})...")

    te = TransactionEncoder()
    te_ary = te.fit(transactions).transform(transactions, sparse=True)
    df_sparse = pd.DataFrame.sparse.from_spmatrix(te_ary, columns=te.columns_)

    frequent_itemsets = fpgrowth(df_sparse, min_support=min_support, use_colnames=True)

    if frequent_itemsets.empty:
        print("️ No frequent itemsets.")
        return pd.DataFrame(), pd.DataFrame()

    # Ajout du compte absolu
    n = len(transactions)
    frequent_itemsets['count'] = (frequent_itemsets['support'] * n).round().astype(int)
    frequent_itemsets['itemset_size'] = frequent_itemsets['itemsets'].apply(len)
    frequent_itemsets['itemsets'] = frequent_itemsets['itemsets'].apply(sorted)

    # split pairs vs triplets
    pairs = (frequent_itemsets[frequent_itemsets['itemset_size'] == 2]
             .sort_values('count', ascending=False)
             .reset_index(drop=True))

    triplets = (frequent_itemsets[frequent_itemsets['itemset_size'] == 3]
                .sort_values('count', ascending=False)
                .reset_index(drop=True))

    return pairs, triplets


def print_top(df, label, n=10):
    print(f"\n Top {n} {label} :")
    if df.empty:
        print("  (none)")
        return
    print(df[['itemsets', 'count', 'support']].head(n).to_string(index=False))


if __name__ == "__main__":
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    txs = prepare_transactions(str(INPUT_FILE))
    pairs, triplets = run_mining(txs)

    if not pairs.empty:
        pairs.to_csv(OUTPUT_PAIRS_FILE, index=False)
        print(f" {len(pairs)} pairs -> {OUTPUT_PAIRS_FILE}")

    if not triplets.empty:
        triplets.to_csv(OUTPUT_TRIPLETS_FILE, index=False)
        print(f" {len(triplets)} triplets -> {OUTPUT_TRIPLETS_FILE}")

    print_top(pairs, "frequent pairs")
    print_top(triplets, "frequent triplets")