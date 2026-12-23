"""RQ1 metadata-operations figure ('RQ1_Fig4_Metadata_Details.pdf'),
regenerated on the deduplicated 804,476-revision base.

Mirrors the original `rq1_figures.py::plot_metadata_breakdown` operation-counter
and top-metadata-key logic, but reads
`data/processed/rule_revision_index_dedup.jsonl (package-relative; rebuild first with scripts/pipeline/build_dedup_index.py)`
directly (804,476 rows, one row per distinct revision, each already carrying
a `meta_deltas` field) instead of streaming the record-grain
`rules_metrics_deltas_fixed.jsonl` (1,366,512 rows, 41.1% duplicate) through
`dedup_common.py`'s key filter -- the two are equivalent populations here
because the dedup index's `meta_deltas` field was extracted per revision,
same as the metrics file's `Meta_Deltas`, so joining `dedup_common` against
it would filter the exact same set. Reading the index directly avoids an
11-minute pass over the 973MB metrics file for a plot that only needs
`meta_deltas`.

Left subplot: frequency of the five metadata/tag operation types
(the paper's Table III). Right subplot: the ten most-modified metadata
keys (the paper's Table IV), ten rather than the original fifteen, to
match that table.

Positive control: both subplots' counts must equal the reference values
reported in the paper's Tables III and IV (Meta Key Modified 636,502; Added 36,185; Removed 12,136;
Tags Added 1,593; Tags Removed 1,036; and the ten keys source_url 303,488
through malpedia_rule_date 17,280).
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from collections import Counter
from pathlib import Path

import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parent))
from style import apply_style  # noqa: E402

logger = logging.getLogger(__name__)

# Package-relative: scripts/rerun/figures/rq1_meta_details_dedup.py -> parents[2] is the package root.
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
DEDUP_INDEX_PATH = PACKAGE_ROOT / "data" / "processed" / "rule_revision_index_dedup.jsonl"
OUTPUT_PATH = PACKAGE_ROOT / "figures" / "RQ1_Fig4_Metadata_Details.pdf"
EXPECTED_COUNT = 804_476
TOP_N_KEYS = 10

EXPECTED_OPERATIONS = {
    "Meta Key Modified": 636_502,
    "Meta Key Added": 36_185,
    "Meta Key Removed": 12_136,
    "Tags Added": 1_593,
    "Tags Removed": 1_036,
}
EXPECTED_TOP_KEYS = {
    "source_url": 303_488, "license_url": 298_479, "description": 130_628, "aliases": 102_148,
    "date": 39_976, "reference": 31_988, "objfiles": 26_672, "logic_hash": 24_137,
    "id": 18_378, "malpedia_rule_date": 17_280,
}


def clean_key(raw_key: str) -> str:
    """Group numbered/sample variants of a metadata key ('hash_1' -> 'hash')."""
    key = str(raw_key).lower().strip()
    key = re.sub(r"[\d_]+$", "", key)
    key = re.sub(r"_sample$", "", key)
    return key


def load_metadata_counts(dedup_index_path: Path) -> tuple[Counter, Counter, int]:
    operation_counter: Counter[str] = Counter()
    meta_keys_counter: Counter[str] = Counter()
    n = 0
    with dedup_index_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            n += 1
            meta_deltas = record.get("meta_deltas", {})
            if not isinstance(meta_deltas, dict):
                continue
            tags_added = meta_deltas.get("tags_added", [])
            tags_removed = meta_deltas.get("tags_removed", [])
            meta_added = meta_deltas.get("meta_added", [])
            meta_removed = meta_deltas.get("meta_removed", [])
            meta_modified = meta_deltas.get("meta_modified", [])

            if tags_added:
                operation_counter["Tags Added"] += 1
            if tags_removed:
                operation_counter["Tags Removed"] += 1
            if meta_added:
                operation_counter["Meta Key Added"] += 1
            if meta_removed:
                operation_counter["Meta Key Removed"] += 1
            if meta_modified:
                operation_counter["Meta Key Modified"] += 1

            for key in meta_added + meta_removed + meta_modified:
                meta_keys_counter[clean_key(key)] += 1
    return operation_counter, meta_keys_counter, n


def plot_metadata_breakdown(operation_counter: Counter, meta_keys_counter: Counter, out_path: Path) -> None:
    top_keys = meta_keys_counter.most_common(TOP_N_KEYS)
    keys = [k for k, _v in top_keys]
    counts = [v for _k, v in top_keys]

    fig, axes = plt.subplots(1, 2, figsize=(14, 6))

    op_labels = list(operation_counter.keys())
    op_counts = list(operation_counter.values())
    if op_counts:
        op_counts, op_labels = zip(*sorted(zip(op_counts, op_labels)))
        axes[0].barh(op_labels, op_counts, color="#3498db", edgecolor="black")
        axes[0].set_title("Frequency of Metadata & Tag Operations", weight="bold")
        axes[0].set_xlabel("Number of Revisions")
        for i, v in enumerate(op_counts):
            axes[0].text(v + (max(op_counts) * 0.01), i, f"{v:,}", va="center")

    if counts:
        keys = list(reversed(keys))
        counts = list(reversed(counts))
        axes[1].barh(keys, counts, color="#2ecc71", edgecolor="black")
        axes[1].set_title(f"Top {TOP_N_KEYS} Most Altered Metadata Keys", weight="bold")
        axes[1].set_xlabel("Total Modifications (Add/Rem/Mod)")
        for i, v in enumerate(counts):
            axes[1].text(v + (max(counts) * 0.01), i, f"{v:,}", va="center")

    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, format="pdf")
    plt.close()
    logger.info("wrote %s", out_path)
    del fig


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dedup-index", type=Path, default=DEDUP_INDEX_PATH)
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    apply_style()

    operation_counter, meta_keys_counter, n = load_metadata_counts(args.dedup_index)
    print(f"CONTROL: distinct revisions read = {n} (expected {EXPECTED_COUNT})")
    assert n == EXPECTED_COUNT, f"population mismatch: read {n}, expected {EXPECTED_COUNT}"

    print("Operation counts (Table III):")
    for key, expected in EXPECTED_OPERATIONS.items():
        got = operation_counter[key]
        print(f"  {key}: {got} (expected {expected}, {'match' if got == expected else 'MISMATCH'})")
        assert got == expected, f"{key} mismatch: got {got}, expected {expected}"

    top_keys = dict(meta_keys_counter.most_common(TOP_N_KEYS))
    print(f"Top {TOP_N_KEYS} metadata keys (Table IV):")
    for key, expected in EXPECTED_TOP_KEYS.items():
        got = top_keys.get(key)
        print(f"  {key}: {got} (expected {expected}, {'match' if got == expected else 'MISMATCH'})")
        assert got == expected, f"{key} mismatch: got {got}, expected {expected}"

    plot_metadata_breakdown(operation_counter, meta_keys_counter, args.output)
    print("All operation counts and top-10 key counts match the reference values reported in the paper's Tables III and IV.")


if __name__ == "__main__":
    main()
