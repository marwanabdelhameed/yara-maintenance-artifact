"""Rerun of RQ2 Table 5 (triviality tiers x burst) and the edit-distance
distribution figure summary stats, restricted to the deduplicated revision
base used in this replication package.

The original Table 5 and edit-distance figure scripts read 1,366,512 rule-level
records from ``rules_metrics_deltas_fixed.jsonl``, of which 41.1% are duplicates
of the same (repo, rule_name, commit_sha) revision. This script reruns the same
two analyses restricted to the 804,476 distinct revisions named in
``rule_revision_index_dedup.jsonl`` (first-record-wins over the same file).

Adapted from, but not editing in place:
  scripts/analysis/rq2_magnitude_burst_table.py
  scripts/analysis/rq2_edit_distance.py

Usage:
    python rq2_dedup_tiers.py --out-dir <dir>
"""
from __future__ import annotations

import argparse
import json
import logging
import time
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Optional

import pandas as pd
import Levenshtein

logger = logging.getLogger("rq2_dedup_tiers")

# Package-relative: scripts/rerun/rq2_dedup_tiers.py -> parents[2] is the package root.
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
DEDUP_INDEX = PACKAGE_ROOT / "data" / "processed" / "rule_revision_index_dedup.jsonl"
METRICS_FILE = PACKAGE_ROOT / "data" / "processed" / "rules_metrics_deltas_fixed.jsonl"
EVOLUTION_FILE = PACKAGE_ROOT / "data" / "processed" / "rules_dataset_evolution.jsonl"

# Edit-distance tiers (300-commit calibration, kappa=0.64), the same thresholds
# as scripts/analysis/rq2_edit_distance.py.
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


def load_dedup_keys(index_path: Path) -> set[RevisionKey]:
    logger.info("Loading dedup index from %s", index_path)
    keys: set[RevisionKey] = set()
    with open(index_path, "r", encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            keys.add((row["repo"], row["rule_name"], row["commit_sha"]))
    logger.info("Loaded %d distinct dedup keys", len(keys))
    return keys


@dataclass
class MetricsRow:
    rule_name: Optional[str]
    timestamp: str


def load_metrics_first_occurrence(
    metrics_path: Path, dedup_keys: set[RevisionKey]
) -> dict[RevisionKey, MetricsRow]:
    logger.info("Scanning metrics file %s (first occurrence per dedup key)", metrics_path)
    base: dict[RevisionKey, MetricsRow] = {}
    total = 0
    matched_raw = 0
    with open(metrics_path, "r", encoding="utf-8") as f:
        for line in f:
            total += 1
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            key: RevisionKey = (row.get("RepoName"), row.get("RuleName"), row.get("CommitSha"))
            if key not in dedup_keys:
                continue
            matched_raw += 1
            if key in base:
                continue
            base[key] = MetricsRow(rule_name=row.get("RuleName"), timestamp=row["Timestamp"])
    logger.info(
        "Metrics file: %d total rows, %d rows matched a dedup key (raw, with duplicates), "
        "%d distinct keys captured",
        total,
        matched_raw,
        len(base),
    )
    return base


def load_edit_distances_first_occurrence(
    evolution_path: Path, dedup_keys: set[RevisionKey]
) -> dict[RevisionKey, int]:
    logger.info("Scanning evolution file %s (first occurrence per dedup key)", evolution_path)
    distances: dict[RevisionKey, int] = {}
    total = 0
    matched_raw = 0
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
            if key not in dedup_keys:
                continue
            matched_raw += 1
            if key in distances:
                continue
            distances[key] = Levenshtein.distance(
                raw_rule_to_str(row["RawParent"]), raw_rule_to_str(row["RawChild"])
            )
    logger.info(
        "Evolution file: %d total rows, %d rows matched a dedup key (raw, with duplicates), "
        "%d distinct distances captured in %.1fs",
        total,
        matched_raw,
        len(distances),
        time.time() - t_start,
    )
    return distances


def build_joined_frame(
    base: dict[RevisionKey, MetricsRow], distances: dict[RevisionKey, int]
) -> pd.DataFrame:
    records = []
    missing_distance = 0
    for key, row in base.items():
        d = distances.get(key)
        if d is None:
            missing_distance += 1
            continue
        records.append({"RuleName": row.rule_name, "Timestamp": row.timestamp, "edit_dist": d})
    if missing_distance:
        logger.warning(
            "%d dedup keys present in metrics file had no matching evolution-file distance",
            missing_distance,
        )
    df = pd.DataFrame(records)
    df["Timestamp"] = pd.to_datetime(df["Timestamp"])
    df = df.sort_values(["RuleName", "Timestamp"]).reset_index(drop=True)
    df["Tier"] = df["edit_dist"].apply(classify_distance)
    return df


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


def figure_stats(distances: dict[RevisionKey, int]) -> dict:
    s = pd.Series(list(distances.values()), dtype="float64")
    n = int(s.shape[0])
    return {
        "n": n,
        "median": float(s.median()),
        "q1": float(s.quantile(0.25)),
        "q3": float(s.quantile(0.75)),
        "share_le_20_pct": float((s <= T_TRIVIAL).mean() * 100),
        "share_gt_419_pct": float((s > T_MODERATE).mean() * 100),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True, help="Directory to write JSON outputs")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()

    logging.basicConfig(
        level=args.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    args.out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    dedup_keys = load_dedup_keys(DEDUP_INDEX)
    control_count = len(dedup_keys)
    logger.info("CONTROL: dedup index distinct key count = %d (expected 804476)", control_count)

    base = load_metrics_first_occurrence(METRICS_FILE, dedup_keys)
    distances = load_edit_distances_first_occurrence(EVOLUTION_FILE, dedup_keys)

    df = build_joined_frame(base, distances)
    df = compute_bursts(df)

    t5 = table5_stats(df)
    fig = figure_stats(distances)

    elapsed = time.time() - t0
    result = {
        "control_dedup_index_keys": control_count,
        "metrics_distinct_keys_captured": len(base),
        "evolution_distinct_keys_captured": len(distances),
        "table5": t5,
        "figure": fig,
        "wall_time_seconds": elapsed,
    }

    out_path = args.out_dir / "rq2_dedup_tiers_result.json"
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(result, f, indent=2)
        f.write("\n")

    df.to_csv(args.out_dir / "rq2_dedup_joined_records.csv", index=False)

    logger.info("Done in %.1fs. Wrote %s", elapsed, out_path)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
