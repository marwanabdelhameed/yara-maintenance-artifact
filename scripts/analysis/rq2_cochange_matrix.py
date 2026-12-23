"""
Conditional co-occurrence matrix P(column | row) across structural dimensions (Table 6).
Dimensions: AST (any AST node mutation), M, Meta (metadata-only), Ns, RDA.
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import resolve_dataset, OUTPUTS_DIR

INPUT_FILE = resolve_dataset("rules_metrics_deltas_fixed.jsonl")
OUTPUT_CSV = OUTPUTS_DIR / "rq2_cochange_conditional_matrix.csv"

DIMS = ["AST", "M", "Meta", "Ns", "RDA"]


def dimensions_touched(record: dict) -> set[str]:
    dims = set()
    deltas = record.get("Deltas", {})

    ast = record.get("AST_Node_Mutations", {})
    if isinstance(ast, dict) and any(v != 0 for v in ast.values()):
        dims.add("AST")

    if deltas.get("Delta_M", 0) != 0:
        dims.add("M")

    if deltas.get("Delta_Ns", 0) != 0:
        dims.add("Ns")

    if abs(deltas.get("Delta_RDA", 0)) > 1e-12:
        dims.add("RDA")

    meta = record.get("Meta_Deltas", {})
    if isinstance(meta, dict):
        meta_changed = any(
            meta.get(k)
            for k in ("tags_added", "tags_removed", "meta_added", "meta_removed", "meta_modified")
        )
        if meta_changed:
            dims.add("Meta")

    if not dims:
        dims.add("Meta")

    return dims


def main():
    counts = defaultdict(lambda: defaultdict(int))
    row_totals = defaultdict(int)

    with INPUT_FILE.open(encoding="utf-8") as f:
        for line in f:
            record = json.loads(line)
            touched = dimensions_touched(record)
            for row in touched:
                row_totals[row] += 1
                for col in touched:
                    counts[row][col] += 1

    matrix = pd.DataFrame(0.0, index=DIMS, columns=DIMS)
    for row in DIMS:
        total = row_totals.get(row, 0)
        if total == 0:
            continue
        for col in DIMS:
            matrix.loc[row, col] = counts[row].get(col, 0) / total

    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    matrix.to_csv(OUTPUT_CSV)
    print(matrix.round(3).to_string())
    print(f"\nSaved: {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
