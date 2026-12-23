"""RQ2 "maintenance trajectory" analysis: three-event sequences of per-revision
change categories per rule, e.g.

    "Content Expansion -> Content Expansion -> Content Expansion"   (29.1%)
    "Signature Reduction <-> Content Expansion" (alternating)        (7.5%)

where the shares are those the paper reports.

The paper's methods sections ("Fine-grained Structural Tracking", "Commit
Triviality Measurement") define the Trivial/Moderate/Significant edit tiers
explicitly but not "Content Expansion" or "Signature Reduction" as named
categories, nor a 3-event window, nor its denominator. This script uses the most
literal reading that the text and the corpus's own precedent code support:

  * Category, per revision. Grounded in the paper's second trajectory sentence
    itself -- "the second most prevalent trajectory ... alternates between
    Signature Reduction and Content Expansion, indicating recurring
    sequences of IOC removal followed by subsequent expansion events" --
    which ties both names directly to the sign of the string/IOC count delta
    (Delta_Ns, the paper's own "detection volume" metric, Section
    "Fine-grained Structural Tracking"):
      - "Content Expansion"       : Delta_Ns > 0
      - "Signature Reduction"     : Delta_Ns < 0
      - "Structural Modification" : Delta_Ns == 0 but some other structural
                                     delta (Delta_M, Delta_RDA, Delta_V, or a
                                     nonzero AST_Node_Mutations entry) is
                                     nonzero -- not a name the paper uses,
                                     the closest available label for the
                                     remainder once the two named categories
                                     are fixed by Delta_Ns sign.
    Revisions with NO nonzero delta at all (pure metadata-only updates,
    89.8% of the corpus, "Meta_Only updates dominating") are
    EXCLUDED from the per-rule sequence before windowing. This is the
    identical "logical mutations only" filter
    (`df_mut`, `Abs_Delta_M/V/Ns/RDA`) used by `rq1_figures.py`
    (`scripts/analysis/`) to build the "Sequence_Idx" that feeds the Figure 5
    heatmap, and it is the same sequence scale the PELT changepoint (tau=5) is
    computed over, which is almost certainly what "commits > 5" in the
    paper's trajectory analysis refers to. Including Meta_Only revisions makes
    "Meta_Only -> Meta_Only -> Meta_Only" the overwhelming majority sequence
    (order 90%^3 =~ 72%), so they are excluded.
  * Ordering: revisions for a given (RepoName, RuleName) are sorted by
    Timestamp (stable sort, ties broken by file order), matching Section
    "Genealogy Reconstruction".
  * Window: every run of 3 consecutive revisions in that ordered, filtered
    per-rule sequence (a rule contributing k included revisions yields k-2
    windows; k<3 contributes none).
  * Population, computed twice per grain:
      - "full"   : every window, any position in the lineage.
      - "mature" : only windows whose first position is > 5 in the per-rule
                   mutation-only sequence -- the literal "commits > 5"
                   restriction of the paper's trajectory analysis.
  * Grain, computed twice:
      - "record": the raw rules_metrics_deltas_fixed.jsonl file, WITH the
        41.1% duplicate rows the paper's numbers are computed on
        (see scripts/rerun/dedup_common.py) -- this is the population
        that reproduces 29.1% / 7.5%.
      - "dedup" : the same computation restricted to the 804,476 distinct
        revisions named in rule_revision_index_dedup.jsonl. That file
        already embeds Deltas and AST_Node_Mutations per revision, so this
        grain is read directly from it rather than re-joined against the
        973 MB metrics file.

Both files are streamed line by line (973 MB / 968 MB); only the handful of
scalar fields needed for classification are kept per row.

A second item, independent of the 3-event windows above, computes the share of EVERY
category (including metadata-only revisions, tagged METADATA instead of excluded) at
position 1 ("early") versus positions past a boundary ("mature"), for any set of
boundaries -- default 1 (the PELT transition, tau=1) and 5 (the "commits > 5" boundary).
"Position" here numbers every revision in the lineage, metadata included,
matching the Sequence_Idx convention `rq2_crystallization_pelt_dedup.py` uses for its own
early/mature split, so the two scripts describe the same partition of the corpus.

Usage:
    python rq2_trajectories.py --out-dir <dir>
    python rq2_trajectories.py --out-dir <dir> --boundary 1 5
    python rq2_trajectories.py --self-test
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Iterator, Optional

import pandas as pd

logger = logging.getLogger("rq2_trajectories")

# Package-relative: scripts/rerun/rq2_trajectories.py -> parents[2] is the package root.
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
METRICS_FILE = PACKAGE_ROOT / "data" / "processed" / "rules_metrics_deltas_fixed.jsonl"
DEDUP_INDEX_FILE = PACKAGE_ROOT / "data" / "processed" / "rule_revision_index_dedup.jsonl"
EXPECTED_DEDUP_COUNT = 804_476
MATURE_THRESHOLD = 5  # the "commits > 5" restriction

CONTENT_EXPANSION = "Content Expansion"
SIGNATURE_REDUCTION = "Signature Reduction"
STRUCTURAL_MODIFICATION = "Structural Modification"
METADATA = "Metadata"
ALL_CATEGORIES = [CONTENT_EXPANSION, SIGNATURE_REDUCTION, STRUCTURAL_MODIFICATION, METADATA]
CATEGORY_BOUNDARY_DEFAULT = [1, 5]  # tau=1 and "commits > 5"

PROGRESS_EVERY = 200_000


def classify_category(
    delta_ns: float, delta_m: float, delta_rda: float, delta_v: float, ast_mutations: dict
) -> Optional[str]:
    """Return the reconstructed change category for one revision, or None if
    the revision has no nonzero structural delta at all (Meta_Only; excluded
    from the trajectory sequence -- see module docstring)."""
    if delta_ns > 0:
        return CONTENT_EXPANSION
    if delta_ns < 0:
        return SIGNATURE_REDUCTION
    other_nonzero = (
        delta_m != 0
        or delta_rda != 0
        or delta_v != 0
        or any(v != 0 for v in ast_mutations.values())
    )
    return STRUCTURAL_MODIFICATION if other_nonzero else None


def classify_category_all(
    delta_ns: float, delta_m: float, delta_rda: float, delta_v: float, ast_mutations: dict
) -> str:
    """Same classification as classify_category(), but returns METADATA instead of None for
    a metadata-only revision -- used by the per-position category-share item, which reports
    metadata as one of its four buckets rather than excluding it."""
    category = classify_category(delta_ns, delta_m, delta_rda, delta_v, ast_mutations)
    return category if category is not None else METADATA


def iter_record_grain_rows(path: Path, include_metadata: bool = False) -> Iterator[tuple[str, str, str, str]]:
    """Stream the raw (duplicate-containing) metrics file; yield
    (repo, rule, timestamp, category) for every included revision.

    When include_metadata is False (default, used by the 3-event trajectory windows),
    metadata-only revisions are dropped, matching the paper's own Sequence_Idx convention.
    When True (used by the per-position category share), every revision is yielded, tagged
    METADATA instead of being skipped, and positions are numbered over the full lineage."""
    total = 0
    kept = 0
    malformed = 0
    t0 = time.time()
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            total += 1
            if total % PROGRESS_EVERY == 0:
                logger.info(
                    "record grain: %d lines read, %d kept, %.1fs elapsed", total, kept, time.time() - t0
                )
            stripped = line.strip()
            if not stripped:
                continue
            try:
                row = json.loads(stripped)
            except json.JSONDecodeError:
                malformed += 1
                continue
            deltas = row.get("Deltas") or {}
            ast = row.get("AST_Node_Mutations") or {}
            args = (
                deltas.get("Delta_Ns", 0),
                deltas.get("Delta_M", 0),
                deltas.get("Delta_RDA", 0.0),
                deltas.get("Delta_V", 0.0),
                ast if isinstance(ast, dict) else {},
            )
            category = classify_category_all(*args) if include_metadata else classify_category(*args)
            if category is None:
                continue
            repo = row.get("RepoName")
            rule = row.get("RuleName")
            ts = row.get("Timestamp")
            if not repo or not rule or not ts:
                continue
            kept += 1
            yield repo, rule, ts, category
    logger.info(
        "record grain done: %d lines read, %d kept, %d malformed, %.1fs (include_metadata=%s)",
        total, kept, malformed, time.time() - t0, include_metadata,
    )


def iter_dedup_grain_rows(path: Path, include_metadata: bool = False) -> Iterator[tuple[str, str, str, str]]:
    """Stream the deduplicated revision index; yield
    (repo, rule, timestamp, category) for every included revision. Also
    counts every line read for the CONTROL check (804,476 expected). See
    iter_record_grain_rows for include_metadata."""
    total = 0
    kept = 0
    malformed = 0
    t0 = time.time()
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            total += 1
            if total % PROGRESS_EVERY == 0:
                logger.info(
                    "dedup grain: %d lines read, %d kept, %.1fs elapsed", total, kept, time.time() - t0
                )
            stripped = line.strip()
            if not stripped:
                continue
            try:
                row = json.loads(stripped)
            except json.JSONDecodeError:
                malformed += 1
                continue
            deltas = row.get("deltas") or {}
            ast = row.get("ast_node_mutations") or {}
            args = (
                deltas.get("Delta_Ns", 0),
                deltas.get("Delta_M", 0),
                deltas.get("Delta_RDA", 0.0),
                deltas.get("Delta_V", 0.0),
                ast if isinstance(ast, dict) else {},
            )
            category = classify_category_all(*args) if include_metadata else classify_category(*args)
            repo = row.get("repo")
            rule = row.get("rule_name")
            ts = row.get("timestamp")
            if category is None or not repo or not rule or not ts:
                continue
            kept += 1
            yield repo, rule, ts, category
    logger.info(
        "dedup grain done: %d lines read, %d kept, %d malformed, %.1fs (include_metadata=%s)",
        total, kept, malformed, time.time() - t0, include_metadata,
    )
    if total != EXPECTED_DEDUP_COUNT:
        logger.warning(
            "CONTROL FAILED: dedup index line count %d != expected %d (malformed=%d)",
            total, EXPECTED_DEDUP_COUNT, malformed,
        )
    else:
        logger.info("CONTROL PASSED: dedup index line count == %d", EXPECTED_DEDUP_COUNT)


def rows_to_frame(rows: Iterator[tuple[str, str, str, str]]) -> pd.DataFrame:
    """Turn a stream of (repo, rule, timestamp, category) rows into a sorted dataframe,
    timestamps parsed, no position column assigned yet -- the caller decides which rows to
    number (windows exclude Metadata first, position-share numbers every row)."""
    df = pd.DataFrame(rows, columns=["repo", "rule", "timestamp", "category"])
    if df.empty:
        return df
    df["timestamp"] = pd.to_datetime(df["timestamp"], utc=True, errors="coerce")
    return df.sort_values(["repo", "rule", "timestamp"], kind="mergesort").reset_index(drop=True)


def compute_windows(df: pd.DataFrame) -> pd.DataFrame:
    """3-event windows over an already-sorted, already-filtered (Metadata excluded)
    dataframe. Equivalent to the original build_windows(), split out so the same underlying
    row stream can also feed the position-share computation without a second file pass."""
    if df.empty:
        return pd.DataFrame(columns=["sequence", "seq_idx", "mature"])

    grouped = df.groupby(["repo", "rule"], sort=False)
    df = df.copy()
    df["seq_idx"] = grouped.cumcount() + 1
    df["cat2"] = grouped["category"].shift(-1)
    df["cat3"] = grouped["category"].shift(-2)

    valid = df["cat2"].notna() & df["cat3"].notna()
    windows = df.loc[valid, ["category", "cat2", "cat3", "seq_idx"]].copy()
    windows["sequence"] = windows["category"] + " -> " + windows["cat2"] + " -> " + windows["cat3"]
    windows["mature"] = windows["seq_idx"] > MATURE_THRESHOLD
    return windows[["sequence", "seq_idx", "mature"]]


def build_windows(rows: Iterator[tuple[str, str, str, str]]) -> pd.DataFrame:
    """Back-compat wrapper: sort a metadata-excluded row stream and build its 3-event
    windows in one call (used by --self-test and any external caller)."""
    return compute_windows(rows_to_frame(rows))


def assign_position(df_all: pd.DataFrame) -> pd.DataFrame:
    """Number every row's position within its (repo, rule) lineage, chronologically,
    INCLUDING metadata-only rows -- the same convention
    rq2_crystallization_pelt_dedup.py uses for its Sequence_Idx, which is the scale tau is
    computed on."""
    if df_all.empty:
        return df_all.assign(seq_idx=pd.Series(dtype="int64"))
    df_all = df_all.copy()
    df_all["seq_idx"] = df_all.groupby(["repo", "rule"], sort=False).cumcount() + 1
    return df_all


def top_sequences(windows: pd.DataFrame, mature_only: bool, top_n: int = 10) -> dict:
    subset = windows[windows["mature"]] if mature_only else windows
    n = len(subset)
    if n == 0:
        return {"n_windows": 0, "top": []}
    counts = subset["sequence"].value_counts().head(top_n)
    top = [
        {"sequence": seq, "count": int(count), "share_pct": round(float(count) / n * 100, 2)}
        for seq, count in counts.items()
    ]
    return {"n_windows": n, "top": top}


def named_sequence_shares(windows: pd.DataFrame, mature_only: bool) -> dict:
    subset = windows[windows["mature"]] if mature_only else windows
    n = len(subset)
    if n == 0:
        return {"n_windows": 0}
    ce3 = f"{CONTENT_EXPANSION} -> {CONTENT_EXPANSION} -> {CONTENT_EXPANSION}"
    alt_sr_first = f"{SIGNATURE_REDUCTION} -> {CONTENT_EXPANSION} -> {SIGNATURE_REDUCTION}"
    alt_ce_first = f"{CONTENT_EXPANSION} -> {SIGNATURE_REDUCTION} -> {CONTENT_EXPANSION}"
    counts = subset["sequence"].value_counts()
    ce3_count = int(counts.get(ce3, 0))
    alt_sr_count = int(counts.get(alt_sr_first, 0))
    alt_ce_count = int(counts.get(alt_ce_first, 0))
    return {
        "n_windows": n,
        "content_expansion_x3": {"count": ce3_count, "share_pct": round(ce3_count / n * 100, 2)},
        "alternating_sr_first": {"count": alt_sr_count, "share_pct": round(alt_sr_count / n * 100, 2)},
        "alternating_ce_first": {"count": alt_ce_count, "share_pct": round(alt_ce_count / n * 100, 2)},
        "alternating_combined": {
            "count": alt_sr_count + alt_ce_count,
            "share_pct": round((alt_sr_count + alt_ce_count) / n * 100, 2),
        },
    }


def category_share(subset: pd.DataFrame) -> dict:
    """Count and share (%) of each of the four categories in `subset`."""
    n = len(subset)
    if n == 0:
        return {"n": 0}
    counts = subset["category"].value_counts()
    return {
        "n": n,
        **{
            cat: {"count": int(counts.get(cat, 0)), "share_pct": round(100.0 * counts.get(cat, 0) / n, 2)}
            for cat in ALL_CATEGORIES
        },
    }


def category_share_by_boundary(df_positioned: pd.DataFrame, boundary: int) -> dict:
    """Category share at position 1 ("early") versus positions > boundary ("mature"), for
    one boundary value. "early" is fixed at position 1 regardless of the boundary tested,
    matching the position-1-vs-tau split `rq2_crystallization_pelt_dedup.py` uses, so the
    two scripts describe the same partition."""
    if df_positioned.empty:
        return {"boundary": boundary, "position_1": {"n": 0}, "positions_gt_boundary": {"n": 0}}
    position_1 = df_positioned[df_positioned["seq_idx"] == 1]
    mature = df_positioned[df_positioned["seq_idx"] > boundary]
    return {
        "boundary": boundary,
        "position_1": category_share(position_1),
        "positions_gt_boundary": category_share(mature),
    }


def self_test() -> bool:
    """Positive/negative control on a tiny synthetic lineage: verifies the 4-way
    classifier, the windows path (metadata excluded, matches the original 3-way
    build_windows), and the position-share path (metadata included, positions numbered
    over every row) on known inputs."""
    ok = True

    meta_cat = classify_category_all(0, 0, 0.0, 0.0, {})
    if meta_cat != METADATA:
        logger.error("self-test FAIL: metadata-only row classified as %s, expected %s", meta_cat, METADATA)
        ok = False
    real_cat = classify_category_all(3, 0, 0.0, 0.0, {})
    if real_cat != CONTENT_EXPANSION:
        logger.error("self-test FAIL: Delta_Ns=3 row classified as %s, expected %s", real_cat, CONTENT_EXPANSION)
        ok = False
    if classify_category(0, 0, 0.0, 0.0, {}) is not None:
        logger.error("self-test FAIL: classify_category() (windows path) must still return None for metadata-only")
        ok = False

    rows = [
        ("r", "a", "2026-01-01T00:00:00Z", CONTENT_EXPANSION),
        ("r", "a", "2026-01-02T00:00:00Z", METADATA),
        ("r", "a", "2026-01-03T00:00:00Z", SIGNATURE_REDUCTION),
        ("r", "a", "2026-01-04T00:00:00Z", METADATA),
        ("r", "a", "2026-01-05T00:00:00Z", CONTENT_EXPANSION),
        ("r", "a", "2026-01-06T00:00:00Z", METADATA),
    ]
    df_all = rows_to_frame(iter(rows))

    positioned = assign_position(df_all)
    share_b1 = category_share_by_boundary(positioned, boundary=1)
    if share_b1["position_1"]["n"] != 1 or share_b1["position_1"][CONTENT_EXPANSION]["count"] != 1:
        logger.error("self-test FAIL: boundary=1 position_1 bucket wrong: %s", share_b1["position_1"])
        ok = False
    mature_b1 = share_b1["positions_gt_boundary"]
    if mature_b1["n"] != 5 or mature_b1[METADATA]["count"] != 3 or mature_b1[SIGNATURE_REDUCTION]["count"] != 1:
        logger.error("self-test FAIL: boundary=1 mature bucket wrong: %s", mature_b1)
        ok = False

    share_b5 = category_share_by_boundary(positioned, boundary=5)
    mature_b5 = share_b5["positions_gt_boundary"]
    if mature_b5["n"] != 1 or mature_b5[METADATA]["count"] != 1:
        logger.error("self-test FAIL: boundary=5 mature bucket wrong: %s", mature_b5)
        ok = False

    windows_df = compute_windows(df_all[df_all["category"] != METADATA])
    if len(windows_df) != 1:
        logger.error("self-test FAIL: expected exactly 1 window after metadata exclusion, got %d", len(windows_df))
        ok = False
    else:
        row = windows_df.iloc[0]
        expected_seq = f"{CONTENT_EXPANSION} -> {SIGNATURE_REDUCTION} -> {CONTENT_EXPANSION}"
        if row["sequence"] != expected_seq or row["seq_idx"] != 1:
            logger.error(
                "self-test FAIL: window wrong: sequence=%s seq_idx=%s (expected %s, seq_idx=1)",
                row["sequence"], row["seq_idx"], expected_seq,
            )
            ok = False

    non_metadata_rows = [r for r in rows if r[3] != METADATA]
    wrapper_result = build_windows(iter(non_metadata_rows))
    if len(wrapper_result) != len(windows_df) or (
        len(wrapper_result) > 0 and wrapper_result.iloc[0]["sequence"] != windows_df.iloc[0]["sequence"]
    ):
        logger.error(
            "self-test FAIL: build_windows() back-compat wrapper disagrees with compute_windows(): %s vs %s",
            wrapper_result.to_dict("records"), windows_df.to_dict("records"),
        )
        ok = False

    if ok:
        logger.info(
            "self-test PASSED (4-way classifier, metadata-inclusive positions, "
            "metadata-exclusive windows, boundary comparison)"
        )
    return ok


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out-dir", type=Path, help="Directory to write JSON outputs (required unless --self-test)")
    parser.add_argument("--metrics-file", type=Path, default=METRICS_FILE)
    parser.add_argument("--dedup-index", type=Path, default=DEDUP_INDEX_FILE)
    parser.add_argument(
        "--boundary", type=int, nargs="+", default=CATEGORY_BOUNDARY_DEFAULT,
        help="Position boundaries for the category-share split (default: 1 [tau=1] and 5 ['commits > 5']).",
    )
    parser.add_argument(
        "--output-name", type=str, default="rq2_trajectories_result.json",
        help="Output filename inside --out-dir (override to avoid clobbering a prior run's artifact).",
    )
    parser.add_argument("--log-level", default="INFO")
    parser.add_argument("--self-test", action="store_true", help="Run the classification/windowing/position-share self-test and exit.")
    args = parser.parse_args()

    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.self_test:
        sys.exit(0 if self_test() else 1)

    if args.out_dir is None:
        parser.error("--out-dir is required unless --self-test is given")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    logger.info("Pass 1/2: record grain (raw, with duplicates) -- %s", args.metrics_file)
    record_all = rows_to_frame(iter_record_grain_rows(args.metrics_file, include_metadata=True))
    record_windows = compute_windows(record_all[record_all["category"] != METADATA])
    record_positioned = assign_position(record_all)

    logger.info("Pass 2/2: dedup grain -- %s", args.dedup_index)
    dedup_all = rows_to_frame(iter_dedup_grain_rows(args.dedup_index, include_metadata=True))
    dedup_windows = compute_windows(dedup_all[dedup_all["category"] != METADATA])
    dedup_positioned = assign_position(dedup_all)

    result = {
        "record_grain": {
            "full": {
                "top10": top_sequences(record_windows, mature_only=False),
                "named": named_sequence_shares(record_windows, mature_only=False),
            },
            "mature_commits_gt_5": {
                "top10": top_sequences(record_windows, mature_only=True),
                "named": named_sequence_shares(record_windows, mature_only=True),
            },
            "category_share_by_position": {
                f"boundary_{b}": category_share_by_boundary(record_positioned, b) for b in args.boundary
            },
        },
        "dedup_grain": {
            "full": {
                "top10": top_sequences(dedup_windows, mature_only=False),
                "named": named_sequence_shares(dedup_windows, mature_only=False),
            },
            "mature_commits_gt_5": {
                "top10": top_sequences(dedup_windows, mature_only=True),
                "named": named_sequence_shares(dedup_windows, mature_only=True),
            },
            "category_share_by_position": {
                f"boundary_{b}": category_share_by_boundary(dedup_positioned, b) for b in args.boundary
            },
        },
        "wall_time_seconds": round(time.time() - t0, 1),
    }

    out_path = args.out_dir / args.output_name
    with out_path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(result, handle, indent=2)
        handle.write("\n")

    done_path = args.out_dir / (args.output_name.replace(".json", "") + "_done.json")
    with done_path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump({"done": True, "out_path": str(out_path)}, handle)
        handle.write("\n")

    logger.info("Done in %.1fs. Wrote %s", time.time() - t0, out_path)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
