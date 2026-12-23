"""Control run for the RQ2 dedup rerun: reproduce Table 5 (triviality tiers x
burst) on the RAW record grain (all 1,366,512 rows of
rules_metrics_deltas_fixed.jsonl, duplicates included, no dedup filter),
using the same per-key edit distances as the deduplicated rerun.

This script repeats the identical join, tier classification and burst
detection as rq2_dedup_tiers.py, but without the dedup filter on the metrics
side. It is therefore a control on the join, tier and burst logic itself: the
result should reproduce the 45.34/53.44/1.22% tiers and the 47.69% overall
in-burst share that the original scripts/analysis/rq2_magnitude_burst_table.py
produces at record grain. A mismatch would mean the difference between the
record-grain and deduplicated numbers is not attributable to deduplication
alone.

A duplicate metrics row shares the IDENTICAL (RepoName, RuleName, CommitSha)
key as its kept twin (verified: rq2_dedup_tiers.py found 804,476 distinct
keys as both the dedup-index population AND the evolution file's own
distinct-key count, and 1,366,512 of 1,366,512 raw metrics rows matched a
dedup key), so no new Levenshtein distance needs to be computed for a
duplicate: it gets the identical stored distance as its kept twin. The
evolution-file Levenshtein pass therefore still runs at most ONCE per
distinct key (804,476 computations, matching the dedup rerun exactly, never
recomputed per duplicate) and is cached to disk on first run so a second
invocation (e.g. this control, or a future rerun) never repeats it.

Usage:
    python rq2_record_grain_control.py --out-dir <dir> --cache-dir <dir>
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import time
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Optional

import pandas as pd
import Levenshtein

logger = logging.getLogger("rq2_record_grain_control")

# Package-relative: scripts/rerun/rq2_record_grain_control.py -> parents[2] is the package root.
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
METRICS_FILE = PACKAGE_ROOT / "data" / "processed" / "rules_metrics_deltas_fixed.jsonl"
EVOLUTION_FILE = PACKAGE_ROOT / "data" / "processed" / "rules_dataset_evolution.jsonl"

# Edit-distance tiers (300-commit calibration, kappa=0.64).
T_TRIVIAL = 20
T_MODERATE = 419

RevisionKey = tuple[Optional[str], Optional[str], Optional[str]]


def raw_rule_to_str(raw: dict) -> str:
    """Verbatim copy of the text serialization in scripts/analysis/rq2_edit_distance.py."""
    parts = []
    for s in raw.get("strings", []):
        mods = " ".join(s.get("modifiers", []))
        parts.append(f"{s['name']} = {s['value']} {mods}".strip())
    parts.append(" ".join(raw.get("condition_terms", [])))
    for m in sorted(raw.get("metadata", []), key=lambda x: list(x.keys())[0]):
        for k, v in m.items():
            parts.append(f"{k} = {v}")
    return "\n".join(parts)


def classify_distance(d: int) -> str:
    if d <= T_TRIVIAL:
        return "Trivial"
    if d <= T_MODERATE:
        return "Moderate"
    return "Significant"


def load_or_build_distance_cache(
    evolution_path: Path, cache_path: Path, occurrence: str = "first"
) -> dict[RevisionKey, int]:
    """Load the per-distinct-key edit distance cache from disk if present,
    otherwise build it (one Levenshtein computation per row; ``occurrence``
    picks whether the FIRST or LAST row for a repeated key wins, matching
    scripts/analysis/rq2_magnitude_burst_table.py's own dict-assignment
    semantics, which keeps the LAST occurrence) and persist it for reuse."""
    if cache_path.exists():
        logger.info("Loading cached edit distances from %s", cache_path)
        distances: dict[RevisionKey, int] = {}
        with open(cache_path, "r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                key = (row["repo"], row["rule_name"], row["commit_sha"])
                distances[key] = int(row["edit_dist"])
        logger.info("Loaded %d cached distances", len(distances))
        return distances

    if occurrence not in ("first", "last"):
        raise ValueError(f"occurrence must be 'first' or 'last', got {occurrence!r}")

    logger.info(
        "No cache at %s; scanning evolution file %s (%s occurrence per distinct key wins)",
        cache_path,
        evolution_path,
        occurrence,
    )
    distances = {}
    total = 0
    t_start = time.time()
    with open(evolution_path, "r", encoding="utf-8") as f:
        for line in f:
            total += 1
            if total % 200000 == 0:
                logger.info(
                    "  ... %d evolution lines scanned, %d distinct distances so far, %.1fs elapsed",
                    total,
                    len(distances),
                    time.time() - t_start,
                )
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            key: RevisionKey = (row.get("RepoName"), row.get("RuleName"), row.get("CommitSha"))
            if occurrence == "first" and key in distances:
                continue
            distances[key] = Levenshtein.distance(
                raw_rule_to_str(row["RawParent"]), raw_rule_to_str(row["RawChild"])
            )
    logger.info(
        "Evolution file: %d total rows, %d distinct distances captured in %.1fs",
        total,
        len(distances),
        time.time() - t_start,
    )

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with open(cache_path, "w", encoding="utf-8", newline="\n") as f:
        writer = csv.writer(f)
        writer.writerow(["repo", "rule_name", "commit_sha", "edit_dist"])
        for (repo, rule_name, commit_sha), d in distances.items():
            writer.writerow([repo, rule_name, commit_sha, d])
    logger.info("Persisted %d distances to %s", len(distances), cache_path)
    return distances


@dataclass
class MetricsRecord:
    rule_name: Optional[str]
    timestamp: str
    edit_dist: int


def build_record_grain_records(
    metrics_path: Path, distances: dict[RevisionKey, int]
) -> list[MetricsRecord]:
    logger.info("Scanning metrics file %s (record grain, NO dedup filter)", metrics_path)
    records: list[MetricsRecord] = []
    total = 0
    missing = 0
    with open(metrics_path, "r", encoding="utf-8") as f:
        for line in f:
            total += 1
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            key: RevisionKey = (row.get("RepoName"), row.get("RuleName"), row.get("CommitSha"))
            d = distances.get(key)
            if d is None:
                missing += 1
                continue
            records.append(
                MetricsRecord(rule_name=row.get("RuleName"), timestamp=row["Timestamp"], edit_dist=d)
            )
    logger.info(
        "Metrics file: %d total rows, %d matched a distance (record grain, duplicates included), "
        "%d rows had no matching key",
        total,
        len(records),
        missing,
    )
    return records


def compute_bursts(df: pd.DataFrame) -> pd.DataFrame:
    """Verbatim burst logic from rq2_magnitude_burst_table.py (grouped by
    RuleName only, matching that script's own choice)."""
    df = df.copy()
    df["dt"] = df.groupby("RuleName")["Timestamp"].diff()
    threshold = timedelta(minutes=60)
    is_near_prev = df["dt"] <= threshold
    is_near_next = df.groupby("RuleName")["dt"].shift(-1) <= threshold
    df["is_candidate"] = is_near_prev | is_near_next
    df["block_id"] = (df["is_candidate"] != df["is_candidate"].shift(1)).cumsum()
    burst_sizes = df[df["is_candidate"]].groupby("block_id")["block_id"].transform("count")
    df["is_burst"] = df["is_candidate"] & (burst_sizes >= 3)
    return df


def table5_stats(df: pd.DataFrame) -> dict:
    order = ["Trivial", "Moderate", "Significant"]
    n = len(df)
    median_dist = float(df["edit_dist"].median())
    total_burst_pct = float(df["is_burst"].mean() * 100)
    tiers = {}
    for tier in order:
        subset = df[df["Tier"] == tier]
        freq = len(subset) / n * 100
        burst_pct = float(subset["is_burst"].mean() * 100) if len(subset) else float("nan")
        tiers[tier] = {"freq_pct": freq, "in_burst_pct": burst_pct, "n": len(subset)}
    return {
        "n": n,
        "median_edit_distance": median_dist,
        "overall_in_burst_pct": total_burst_pct,
        "tiers": tiers,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument(
        "--cache-dir",
        type=Path,
        required=True,
        help="Directory holding/receiving the per-key edit-distance cache CSV",
    )
    parser.add_argument(
        "--occurrence",
        choices=["first", "last"],
        default="first",
        help="Which row wins when a key repeats in the evolution file; "
        "scripts/analysis/rq2_magnitude_burst_table.py uses dict assignment, which keeps the LAST row.",
    )
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()

    logging.basicConfig(
        level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    args.cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path = args.cache_dir / f"evolution_edit_distances_{args.occurrence}.csv"

    t0 = time.time()
    distances = load_or_build_distance_cache(EVOLUTION_FILE, cache_path, occurrence=args.occurrence)
    control_distinct = len(distances)

    records = build_record_grain_records(METRICS_FILE, distances)
    df = pd.DataFrame([r.__dict__ for r in records])
    df = df.rename(columns={"rule_name": "RuleName", "timestamp": "Timestamp"})
    df["Timestamp"] = pd.to_datetime(df["Timestamp"])
    df = df.sort_values(["RuleName", "Timestamp"]).reset_index(drop=True)
    df["Tier"] = df["edit_dist"].apply(classify_distance)
    df = compute_bursts(df)

    stats = table5_stats(df)
    elapsed = time.time() - t0

    result = {
        "distinct_distances_available": control_distinct,
        "record_grain_n": len(df),
        "expected_record_grain_n": 1366512,
        "table5_record_grain": stats,
        "wall_time_seconds": elapsed,
    }

    out_path = args.out_dir / f"rq2_record_grain_control_result_{args.occurrence}.json"
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(result, f, indent=2)
        f.write("\n")

    df.to_csv(args.out_dir / f"rq2_record_grain_joined_records_{args.occurrence}.csv", index=False)

    logger.info("Done in %.1fs. Wrote %s", elapsed, out_path)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
