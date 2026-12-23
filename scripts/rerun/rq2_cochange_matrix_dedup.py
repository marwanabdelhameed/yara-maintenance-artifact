"""Table 7 (conditional co-occurrence matrix) re-run on the deduplicated
revision base.

Same dimension classification as ``scripts/analysis/rq2_cochange_matrix.py``
(AST, M, Meta, Ns, RDA), applied after filtering
``rules_metrics_deltas_fixed.jsonl`` to the 804,476-revision dedup index
(data/processed/rule_revision_index_dedup.jsonl, package-relative; rebuild via scripts/pipeline/build_dedup_index.py).
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections import defaultdict
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dedup_common import EXPECTED_DEDUP_COUNT, iter_dedup_records, load_dedup_keys  # noqa: E402
from utils.paths import resolve_dataset  # noqa: E402

logger = logging.getLogger(__name__)

INPUT_FILE = resolve_dataset("rules_metrics_deltas_fixed.jsonl")
DIMS = ["AST", "M", "Meta", "Ns", "RDA"]


def dimensions_touched(record: dict) -> set[str]:
    dims: set[str] = set()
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
            meta.get(k) for k in ("tags_added", "tags_removed", "meta_added", "meta_removed", "meta_modified")
        )
        if meta_changed:
            dims.add("Meta")

    if not dims:
        dims.add("Meta")

    return dims


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=INPUT_FILE)
    parser.add_argument("--dedup-index", type=Path, default=None)
    parser.add_argument("--output-csv", type=Path,
                         default=(Path(__file__).resolve().parents[2] / "outputs" / "rerun" / "cochange_matrix_dedup.csv"))
    parser.add_argument("--output-json", type=Path,
                         default=(Path(__file__).resolve().parents[2] / "outputs" / "rerun" / "cochange_matrix_dedup.json"))
    parser.add_argument("--progress-file", type=Path,
                         default=(Path(__file__).resolve().parents[2] / "outputs" / "rerun" / "cochange_matrix_dedup_progress.json"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    args.output_csv.parent.mkdir(parents=True, exist_ok=True)
    start = time.time()

    dedup_kwargs = {} if args.dedup_index is None else {"dedup_path": args.dedup_index}
    dedup_keys = load_dedup_keys(**dedup_kwargs)
    logger.info("loaded %d dedup keys", len(dedup_keys))

    counts: dict = defaultdict(lambda: defaultdict(int))
    row_totals: dict = defaultdict(int)
    records_seen = 0

    for record in iter_dedup_records(args.input, dedup_keys, progress_path=args.progress_file):
        records_seen += 1
        touched = dimensions_touched(record)
        for row in touched:
            row_totals[row] += 1
            for col in touched:
                counts[row][col] += 1

    logger.info("kept %d records (expected %d)", records_seen, EXPECTED_DEDUP_COUNT)

    matrix = pd.DataFrame(0.0, index=DIMS, columns=DIMS)
    for row in DIMS:
        total = row_totals.get(row, 0)
        if total == 0:
            continue
        for col in DIMS:
            matrix.loc[row, col] = counts[row].get(col, 0) / total

    matrix.to_csv(args.output_csv)
    print(matrix.round(3).to_string())

    output = {
        "input": str(args.input),
        "records_kept": records_seen,
        "expected_dedup_count": EXPECTED_DEDUP_COUNT,
        "count_matches_expected": records_seen == EXPECTED_DEDUP_COUNT,
        "row_totals": dict(row_totals),
        "matrix": matrix.round(6).to_dict(orient="index"),
        "wall_time_seconds": time.time() - start,
    }
    with args.output_json.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(output, handle, indent=2)
    logger.info("wrote %s and %s (wall time %.1fs)", args.output_csv, args.output_json, output["wall_time_seconds"])


if __name__ == "__main__":
    main()
