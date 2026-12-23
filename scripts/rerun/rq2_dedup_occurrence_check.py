"""Check whether the dedup rerun's tier/burst numbers are sensitive to the
first-vs-last occurrence choice for repeated keys in the evolution file.

Reuses the already-persisted distance caches (no Levenshtein recomputation):
  evolution_edit_distances_first.csv (from rq2_dedup_tiers.py's
    internal first-occurrence logic, rebuilt here identically)
  evolution_edit_distances_last.csv (built by
    rq2_record_grain_control.py --occurrence last)

and the metrics file filtered to the 804,476 dedup keys, to get RuleName +
Timestamp per dedup key, then rejoins to the LAST-occurrence distances and
recomputes Table 5 stats for comparison against the FIRST-occurrence dedup
numbers reported in the paper.
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
from datetime import timedelta
from pathlib import Path

import pandas as pd

logger = logging.getLogger("rq2_dedup_occurrence_check")

T_TRIVIAL = 20
T_MODERATE = 419


def classify_distance(d: int) -> str:
    if d <= T_TRIVIAL:
        return "Trivial"
    if d <= T_MODERATE:
        return "Moderate"
    return "Significant"


def compute_bursts(df: pd.DataFrame) -> pd.DataFrame:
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
    stats = {
        "n": n,
        "median_edit_distance": float(df["edit_dist"].median()),
        "overall_in_burst_pct": float(df["is_burst"].mean() * 100),
        "tiers": {},
    }
    for tier in order:
        subset = df[df["Tier"] == tier]
        stats["tiers"][tier] = {
            "freq_pct": len(subset) / n * 100,
            "in_burst_pct": float(subset["is_burst"].mean() * 100) if len(subset) else float("nan"),
            "n": len(subset),
        }
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dedup-index", type=Path, required=True)
    parser.add_argument("--metrics-file", type=Path, required=True)
    parser.add_argument("--last-cache", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    logger.info("Loading dedup keys from %s", args.dedup_index)
    dedup_keys = set()
    with open(args.dedup_index, "r", encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            dedup_keys.add((row["repo"], row["rule_name"], row["commit_sha"]))
    logger.info("Loaded %d dedup keys", len(dedup_keys))

    logger.info("Loading LAST-occurrence distance cache from %s", args.last_cache)
    last_distances = {}
    with open(args.last_cache, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            key = (row["repo"], row["rule_name"], row["commit_sha"])
            last_distances[key] = int(row["edit_dist"])
    logger.info("Loaded %d cached last-occurrence distances", len(last_distances))

    logger.info("Scanning metrics file %s (first occurrence per dedup key)", args.metrics_file)
    base = {}
    with open(args.metrics_file, "r", encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            key = (row.get("RepoName"), row.get("RuleName"), row.get("CommitSha"))
            if key not in dedup_keys or key in base:
                continue
            base[key] = {"RuleName": row.get("RuleName"), "Timestamp": row["Timestamp"]}
    logger.info("Captured %d distinct base records", len(base))

    records = []
    missing = 0
    for key, row in base.items():
        d = last_distances.get(key)
        if d is None:
            missing += 1
            continue
        records.append({"RuleName": row["RuleName"], "Timestamp": row["Timestamp"], "edit_dist": d})
    logger.info("Joined %d records (missing distance for %d dedup keys)", len(records), missing)

    df = pd.DataFrame(records)
    df["Timestamp"] = pd.to_datetime(df["Timestamp"])
    df = df.sort_values(["RuleName", "Timestamp"]).reset_index(drop=True)
    df["Tier"] = df["edit_dist"].apply(classify_distance)
    df = compute_bursts(df)

    stats = table5_stats(df)
    result = {"n": len(df), "missing_distance": missing, "table5_dedup_last_occurrence": stats}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
