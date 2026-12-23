"""Per-rule dimension-count distribution re-run on the deduplicated revision
base. It reproduces the "97.5% of rule-level updates modify a single dimension"
figure from ``scripts/analysis/rq2_cochange_surface.py``.

Dimensions tracked (matching that script):
  Meta_Key_Modified, Meta_Tags_Changed, Metric_Ns_Changed, Metric_M_Changed,
  Metric_RDA_Changed, AST_Nodes_Changed (falls back to Meta_Only when none touched).

Applied after filtering ``rules_metrics_deltas_fixed.jsonl`` to the
804,476-revision dedup index
(data/processed/rule_revision_index_dedup.jsonl, package-relative; rebuild via scripts/pipeline/build_dedup_index.py).
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dedup_common import EXPECTED_DEDUP_COUNT, iter_dedup_records, load_dedup_keys  # noqa: E402
from utils.paths import resolve_dataset  # noqa: E402

logger = logging.getLogger(__name__)

INPUT_FILE = resolve_dataset("rules_metrics_deltas_fixed.jsonl")


def get_dimensions_touched(record: dict) -> frozenset[str]:
    dims: set[str] = set()
    deltas = record.get("Deltas", {})

    if deltas.get("Delta_Ns", 0) != 0:
        dims.add("Ns_Changed")
    if deltas.get("Delta_M", 0) != 0:
        dims.add("M_Changed")
    if abs(deltas.get("Delta_RDA", 0)) > 1e-9:
        dims.add("RDA_Changed")

    ast = record.get("AST_Node_Mutations", {})
    if ast and any(v != 0 for v in ast.values()):
        dims.add("AST_Nodes_Changed")

    if record.get("Meta_Keys_Added") or record.get("Meta_Keys_Modified") or record.get("Meta_Keys_Removed"):
        dims.add("Meta_Key_Modified")
    if record.get("Tags_Added") or record.get("Tags_Removed"):
        dims.add("Meta_Tags_Changed")

    if not dims:
        dims.add("Meta_Only")

    return frozenset(dims)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=INPUT_FILE)
    parser.add_argument("--dedup-index", type=Path, default=None)
    parser.add_argument("--output", type=Path,
                         default=(Path(__file__).resolve().parents[2] / "outputs" / "rerun" / "cochange_surface_dedup.json"))
    parser.add_argument("--progress-file", type=Path,
                         default=(Path(__file__).resolve().parents[2] / "outputs" / "rerun" / "cochange_surface_dedup_progress.json"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    start = time.time()

    dedup_kwargs = {} if args.dedup_index is None else {"dedup_path": args.dedup_index}
    dedup_keys = load_dedup_keys(**dedup_kwargs)
    logger.info("loaded %d dedup keys", len(dedup_keys))

    n_dims_counts: Counter = Counter()
    combo_counts: Counter = Counter()
    records_seen = 0

    for record in iter_dedup_records(args.input, dedup_keys, progress_path=args.progress_file):
        records_seen += 1
        dims = get_dimensions_touched(record)
        n_dims_counts[len(dims)] += 1
        combo_counts[dims] += 1

    logger.info("kept %d records (expected %d)", records_seen, EXPECTED_DEDUP_COUNT)

    total = records_seen
    single_dim = n_dims_counts.get(1, 0)
    meta_only = combo_counts.get(frozenset({"Meta_Only"}), 0)

    distribution = {str(k): {"count": v, "pct": round(v / total * 100, 2)} for k, v in sorted(n_dims_counts.items())}
    top_combos = [
        {"dims": " + ".join(sorted(combo)) if combo else "(none)", "count": count,
         "pct": round(count / total * 100, 2)}
        for combo, count in combo_counts.most_common(10)
    ]

    output = {
        "input": str(args.input),
        "records_kept": records_seen,
        "expected_dedup_count": EXPECTED_DEDUP_COUNT,
        "count_matches_expected": records_seen == EXPECTED_DEDUP_COUNT,
        "n_updates": total,
        "single_dimension_count": single_dim,
        "single_dimension_pct": round(single_dim / total * 100, 1),
        "meta_only_count": meta_only,
        "meta_only_pct": round(meta_only / total * 100, 1),
        "n_dims_distribution": distribution,
        "top_10_combinations": top_combos,
        "wall_time_seconds": time.time() - start,
    }
    with args.output.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(output, handle, indent=2)
    logger.info("single-dimension share: %.1f%% (wall time %.1fs)",
                output["single_dimension_pct"], output["wall_time_seconds"])


if __name__ == "__main__":
    main()
