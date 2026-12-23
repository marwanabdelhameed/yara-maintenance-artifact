"""Table 6 (added-string type and modifier profile) re-run on the deduplicated
revision base.

Same classification logic as ``scripts/analysis/rq2_added_strings.py``, applied
after filtering ``rules_dataset_evolution.jsonl`` to the 804,476-revision dedup
index (data/processed/rule_revision_index_dedup.jsonl, package-relative; rebuild via scripts/pipeline/build_dedup_index.py).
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

INPUT_FILE = resolve_dataset("rules_dataset_evolution.jsonl")


def classify_string(s: dict) -> str:
    stype = s.get("type", "text")
    modifiers = s.get("modifiers", [])

    if stype == "byte":  # plyara uses type 'byte' for hex literals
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


def analyze_added_strings(records) -> tuple[Counter, Counter, int, int]:
    type_counter: Counter = Counter()
    modifier_counter: Counter = Counter()
    total_additions = 0
    records_seen = 0

    for row in records:
        records_seen += 1
        parent_strings = row.get("RawParent", {}).get("strings", []) or []
        child_strings = row.get("RawChild", {}).get("strings", []) or []

        parent_names = {s["name"] for s in parent_strings}
        child_names = {s["name"] for s in child_strings}

        added_names = child_names - parent_names
        added_strings = [s for s in child_strings if s["name"] in added_names]

        for s in added_strings:
            total_additions += 1
            type_counter[classify_string(s)] += 1
            for mod in s.get("modifiers", []):
                modifier_counter[mod] += 1
            if not s.get("modifiers"):
                modifier_counter["(none)"] += 1

    return type_counter, modifier_counter, total_additions, records_seen


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=INPUT_FILE)
    parser.add_argument("--dedup-index", type=Path, default=None)
    parser.add_argument("--output", type=Path,
                         default=(Path(__file__).resolve().parents[2] / "outputs" / "rerun" / "added_strings_dedup.json"))
    parser.add_argument("--progress-file", type=Path,
                         default=(Path(__file__).resolve().parents[2] / "outputs" / "rerun" / "added_strings_dedup_progress.json"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    start = time.time()

    dedup_kwargs = {} if args.dedup_index is None else {"dedup_path": args.dedup_index}
    dedup_keys = load_dedup_keys(**dedup_kwargs)
    logger.info("loaded %d dedup keys", len(dedup_keys))

    records = iter_dedup_records(args.input, dedup_keys, progress_path=args.progress_file)
    type_counter, modifier_counter, total, records_seen = analyze_added_strings(records)
    logger.info("kept %d records (expected %d), %d string additions", records_seen, EXPECTED_DEDUP_COUNT, total)

    output = {
        "input": str(args.input),
        "records_kept": records_seen,
        "expected_dedup_count": EXPECTED_DEDUP_COUNT,
        "count_matches_expected": records_seen == EXPECTED_DEDUP_COUNT,
        "total_additions": total,
        "string_types": {
            k: {"count": v, "pct": round(v / total * 100, 1)} for k, v in type_counter.most_common()
        },
        "modifiers": {
            k: {"count": v, "pct": round(v / total * 100, 1)} for k, v in modifier_counter.most_common()
        },
        "wall_time_seconds": time.time() - start,
    }
    with args.output.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(output, handle, indent=2)
    logger.info("wrote %s (wall time %.1fs)", args.output, output["wall_time_seconds"])


if __name__ == "__main__":
    main()
