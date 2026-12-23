"""RQ2 crystallization re-run on the deduplicated revision base.

Differs from ``scripts/analysis/rq2_crystallization_pelt.py`` in two ways:

1. ``rq2_crystallization_pelt.py`` leaves ``ruptures.Pelt`` at its library-default
   ``jump=5``, which quantises every changepoint to a multiple of 5 and is the origin of
   the reported ``tau = 5``. This run uses ``jump=1``.
2. ``rq2_crystallization_pelt.py`` computes over 1,366,512 rule-level records of which
   41.1% are duplicate rows sharing the same (RepoName, RuleName, CommitSha).
   This run filters to the 804,476-revision dedup index
   (data/processed/rule_revision_index_dedup.jsonl, package-relative; rebuild via scripts/pipeline/build_dedup_index.py)
   before building lineages.

Also extends the Mann-Whitney comparison from 2 metrics (Halstead Volume,
McCabe Complexity) to the 4 structural dimensions the paper's prose
claims significance for (Halstead Volume V, string count Ns, McCabe
Complexity M, atom density RDA), with Bonferroni correction k=4,
alpha' = 0.0125.

Adds a ``--tau`` override so the position-1-vs-mature split can be forced to a specific value
(for example tau=1, the PELT transition) instead of recomputing the median PELT changepoint
on this file's own lineage population. ``--tau`` skips the PELT changepoint computation
entirely (it is not needed once tau is fixed) and reuses the cached filtered dataframe, so a
``--tau`` rerun is fast.

Also adds, per metric: a rank-biserial effect size, which arm has the larger median, and
whether the metric is independent of the signal PELT was run on (``Abs_Delta_V`` is the
changepoint signal itself; the other three are not).

Usage:
    python rq2_crystallization_pelt_dedup.py
    python rq2_crystallization_pelt_dedup.py --tau 1 --unfiltered-split
    python rq2_crystallization_pelt_dedup.py --self-test
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import ruptures as rpt
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dedup_common import EXPECTED_DEDUP_COUNT, PACKAGE_ROOT, iter_dedup_records, load_dedup_keys  # noqa: E402
from utils.paths import resolve_dataset  # noqa: E402


def _relpath(path: Path) -> str:
    """Package-relative, forward-slashed path for a JSON output field -- never an absolute
    local path, which would leak the machine's directory layout (see anonymity_scan.py)."""
    try:
        return path.resolve().relative_to(PACKAGE_ROOT).as_posix()
    except ValueError:
        return path.as_posix()

logger = logging.getLogger(__name__)

INPUT_FILE = resolve_dataset("rules_metrics_deltas_fixed.jsonl")

METRICS = {
    "Abs_Delta_V": "Halstead Volume (V)",
    "Abs_Delta_Ns": "String Count (Ns)",
    "Abs_Delta_M": "McCabe Complexity (M)",
    "Abs_Delta_RDA": "Atom Density (RDA)",
}
# The PELT changepoint is computed on the |Delta_V| signal (see compute_changepoints). Ns,
# M and RDA are independent measurements of the split it induces; V is not, because V
# defines the split.
TAU_SIGNAL_METRIC = "Abs_Delta_V"
BONFERRONI_K = 4
ALPHA = 0.05
ALPHA_ADJ = ALPHA / BONFERRONI_K
MIN_LINEAGE_LEN = 6
PEN = 2.0


def load_filtered_dataframe(input_path: Path, dedup_keys: set[str], progress_path: Path) -> tuple[pd.DataFrame, int]:
    rows = []
    for record in iter_dedup_records(input_path, dedup_keys, progress_path=progress_path):
        deltas = record.get("Deltas", {}) or {}
        rows.append({
            "RepoName": record.get("RepoName"),
            "RuleName": record.get("RuleName"),
            "CommitSha": record.get("CommitSha"),
            "Timestamp": record.get("Timestamp"),
            "Delta_V": deltas.get("Delta_V", 0.0),
            "Abs_Delta_V": abs(deltas.get("Delta_V", 0.0) or 0.0),
            "Abs_Delta_Ns": abs(deltas.get("Delta_Ns", 0) or 0),
            "Abs_Delta_M": abs(deltas.get("Delta_M", 0) or 0),
            "Abs_Delta_RDA": abs(deltas.get("Delta_RDA", 0.0) or 0.0),
        })
    df = pd.DataFrame(rows)
    return df, len(df)


def compute_changepoints(df: pd.DataFrame, jump: int, pen: float) -> list[int]:
    changepoints = []
    long_history = df.groupby(["RepoName", "RuleName"]).filter(lambda x: len(x) >= MIN_LINEAGE_LEN)
    for (_repo, _rule), group in long_history.groupby(["RepoName", "RuleName"]):
        signal = group["Abs_Delta_V"].to_numpy().reshape(-1, 1)
        try:
            algo = rpt.Pelt(model="l2", jump=jump, min_size=1).fit(signal)
            result = algo.predict(pen=pen)
        except Exception:  # noqa: BLE001 - ruptures raises on degenerate signals
            continue
        if len(result) > 1 and result[0] < len(group):
            changepoints.append(result[0])
    return changepoints


def split_by_tau(df: pd.DataFrame, tau: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Split a dataframe carrying a ``Sequence_Idx`` column into the position-1 ("early")
    arm and the position-greater-than-tau ("mature") arm.

    Lineages are already restricted to >= MIN_LINEAGE_LEN commits upstream (see main());
    this function only applies the position split.
    """
    early = df[df["Sequence_Idx"] == 1]
    mature = df[df["Sequence_Idx"] > tau]
    return early, mature


def rank_biserial_effect_size(u_stat: float, n1: int, n2: int) -> float:
    """Rank-biserial correlation from a Mann-Whitney U statistic for sample 1 (here: the
    "early" arm, passed as scipy's ``x`` argument) against sample 2 ("mature", ``y``).
    scipy's U1 counts wins for x (pairs with x_i > y_j, ties counted as 0.5), so U1=0 when x
    is stochastically entirely smaller and U1=n1*n2 when entirely larger. r = 2*U1/(n1*n2) - 1
    maps that to [-1, 1] with positive meaning the early arm tends toward larger values and
    negative meaning the mature arm does."""
    if n1 == 0 or n2 == 0:
        return float("nan")
    return (2.0 * u_stat) / (n1 * n2) - 1.0


def compare_arms(early: pd.DataFrame, mature: pd.DataFrame, metrics: dict[str, str]) -> dict:
    results = {}
    for col, label in metrics.items():
        early_vals = early[col]
        mature_vals = mature[col]
        u_stat, p_val = stats.mannwhitneyu(early_vals, mature_vals, alternative="two-sided")
        p_adj = min(p_val * BONFERRONI_K, 1.0)
        n1, n2 = int(len(early_vals)), int(len(mature_vals))
        median_early = float(early_vals.median())
        median_mature = float(mature_vals.median())
        if median_early > median_mature:
            larger_arm = "early"
        elif median_mature > median_early:
            larger_arm = "mature"
        else:
            larger_arm = "tied"
        results[col] = {
            "label": label,
            "u_stat": float(u_stat),
            "p_raw": float(p_val),
            "p_adj": float(p_adj),
            "significant_at_alpha_adj": bool(p_adj < ALPHA),
            "median_early": median_early,
            "median_mature": median_mature,
            "n_early": n1,
            "n_mature": n2,
            "rank_biserial_effect_size": rank_biserial_effect_size(u_stat, n1, n2),
            "larger_arm": larger_arm,
            "independent_of_tau_signal": col != TAU_SIGNAL_METRIC,
        }
        logger.info(
            "%s: p_adj=%.3e significant=%s larger_arm=%s r=%.4f",
            label, p_adj, p_adj < ALPHA, larger_arm, results[col]["rank_biserial_effect_size"],
        )
    return results


def self_test() -> bool:
    """Positive/negative control on a tiny synthetic lineage: verifies split_by_tau assigns
    positions correctly and compare_arms recovers a known direction and a plausible
    rank-biserial sign."""
    ok = True

    df = pd.DataFrame({
        "RepoName": ["r"] * 8,
        "RuleName": ["a"] * 8,
        "Sequence_Idx": [1, 2, 3, 4, 5, 6, 7, 8],
        "Abs_Delta_V": [0.0, 1.0, 1.0, 2.0, 2.0, 3.0, 3.0, 4.0],
    })

    early, mature = split_by_tau(df, tau=1)
    if list(early["Abs_Delta_V"]) != [0.0]:
        logger.error("self-test FAIL: tau=1 early arm wrong: %s", list(early["Abs_Delta_V"]))
        ok = False
    if len(mature) != 7 or mature["Sequence_Idx"].min() != 2:
        logger.error("self-test FAIL: tau=1 mature arm wrong: %s", list(mature["Sequence_Idx"]))
        ok = False

    early3, mature3 = split_by_tau(df, tau=3)
    if len(early3) != 1:
        logger.error("self-test FAIL: tau=3 early arm should stay position 1 only, got %d rows", len(early3))
        ok = False
    if len(mature3) != 5 or mature3["Sequence_Idx"].min() != 4:
        logger.error("self-test FAIL: tau=3 mature arm wrong: %s", list(mature3["Sequence_Idx"]))
        ok = False

    df["Abs_Delta_Ns"] = df["Abs_Delta_V"]

    early1, mature1 = split_by_tau(df, tau=1)
    result = compare_arms(early1, mature1, {"Abs_Delta_V": "Halstead Volume (V)"})["Abs_Delta_V"]
    if result["larger_arm"] != "mature":
        logger.error("self-test FAIL: expected mature arm to have the larger median, got %s", result["larger_arm"])
        ok = False
    if not (result["rank_biserial_effect_size"] < 0):
        logger.error(
            "self-test FAIL: expected negative rank-biserial (early stochastically smaller), got %.4f",
            result["rank_biserial_effect_size"],
        )
        ok = False
    if result["independent_of_tau_signal"] is not False:
        logger.error("self-test FAIL: Abs_Delta_V must be flagged as NOT independent of the tau signal")
        ok = False

    result_ns = compare_arms(early1, mature1, {"Abs_Delta_Ns": "String Count (Ns)"})["Abs_Delta_Ns"]
    if result_ns["independent_of_tau_signal"] is not True:
        logger.error("self-test FAIL: Abs_Delta_Ns must be flagged as independent of the tau signal")
        ok = False

    result_swapped = compare_arms(mature1, early1, {"Abs_Delta_V": "Halstead Volume (V)"})["Abs_Delta_V"]
    if not (result_swapped["rank_biserial_effect_size"] > 0):
        logger.error(
            "self-test FAIL: swapping arms must flip the rank-biserial sign, got %.4f",
            result_swapped["rank_biserial_effect_size"],
        )
        ok = False

    flat = pd.DataFrame({
        "RepoName": ["r"] * 4,
        "RuleName": ["b"] * 4,
        "Sequence_Idx": [1, 2, 3, 4],
        "Abs_Delta_V": [1.0, 1.0, 1.0, 1.0],
    })
    early_flat, mature_flat = split_by_tau(flat, tau=1)
    result_flat = compare_arms(early_flat, mature_flat, {"Abs_Delta_V": "Halstead Volume (V)"})["Abs_Delta_V"]
    if result_flat["larger_arm"] != "tied":
        logger.error("self-test FAIL: identical arms must report 'tied', got %s", result_flat["larger_arm"])
        ok = False

    if ok:
        logger.info("self-test PASSED (split_by_tau, compare_arms: direction, rank-biserial sign, independence flag)")
    return ok


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", type=Path, default=INPUT_FILE)
    parser.add_argument("--dedup-index", type=Path, default=None)
    parser.add_argument("--jump", type=int, default=1, help="ruptures Pelt jump parameter (default: 1)")
    parser.add_argument("--pen", type=float, default=PEN)
    parser.add_argument(
        "--tau", type=int, default=None,
        help="Override the split boundary directly (skips PELT changepoint computation entirely).",
    )
    parser.add_argument("--output", type=Path,
                         default=(Path(__file__).resolve().parents[2] / "outputs" / "rerun" / "pelt_dedup.json"))
    parser.add_argument("--progress-file", type=Path,
                         default=(Path(__file__).resolve().parents[2] / "outputs" / "rerun" / "pelt_dedup_progress.json"))
    parser.add_argument("--cache", type=Path,
                         default=(Path(__file__).resolve().parents[2] / "outputs" / "rerun" / "pelt_dedup_filtered.parquet"),
                         help="Filtered-dataframe cache; reused across --jump/--pen/--tau re-runs.")
    parser.add_argument("--no-cache", action="store_true", help="Ignore and do not write the cache.")
    parser.add_argument(
        "--unfiltered-split", action="store_true",
        help=(
            "Split early/mature from the FULL dedup population, not just lineages with "
            ">= MIN_LINEAGE_LEN commits -- this is what scripts/analysis/rq2_crystallization_pelt.py does "
            "(it restricts only the PELT changepoint search to >=6-commit "
            "lineages; its Mann-Whitney test runs on the unfiltered df). Default (off) restricts "
            "both; pass this flag to reproduce that script's literal population instead."
        ),
    )
    parser.add_argument("--self-test", action="store_true", help="Run the split/effect-size self-test and exit.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if args.self_test:
        sys.exit(0 if self_test() else 1)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    start = time.time()

    if not args.no_cache and args.cache.exists():
        logger.info("loading cached filtered dataframe from %s", args.cache)
        df = pd.read_parquet(args.cache)
        kept = len(df)
    else:
        dedup_kwargs = {} if args.dedup_index is None else {"dedup_path": args.dedup_index}
        dedup_keys = load_dedup_keys(**dedup_kwargs)
        logger.info("loaded %d dedup keys", len(dedup_keys))

        df, kept = load_filtered_dataframe(args.input, dedup_keys, args.progress_file)
        if not args.no_cache:
            args.cache.parent.mkdir(parents=True, exist_ok=True)
            df.to_parquet(args.cache)
            logger.info("wrote cache to %s", args.cache)
    logger.info("kept %d records (expected %d)", kept, EXPECTED_DEDUP_COUNT)
    count_matches_expected = kept == EXPECTED_DEDUP_COUNT

    df = df.sort_values(by=["RepoName", "RuleName", "Timestamp"])
    df["Sequence_Idx"] = df.groupby(["RepoName", "RuleName"]).cumcount() + 1

    long_history = df.groupby(["RepoName", "RuleName"]).filter(lambda x: len(x) >= MIN_LINEAGE_LEN)

    tau_source: str
    changepoints: list[int] = []
    if args.tau is not None:
        tau = args.tau
        tau_source = "override (--tau, changepoint computation skipped)"
        logger.info("tau=%d from --tau override; PELT changepoint computation skipped", tau)
    else:
        changepoints = compute_changepoints(df, jump=args.jump, pen=args.pen)
        tau = int(np.median(changepoints)) if changepoints else 3
        tau_source = "median of PELT changepoints on this run's lineage population"
        logger.info("tau=%d from %d lineage changepoints", tau, len(changepoints))

    split_population = df if args.unfiltered_split else long_history
    early, mature = split_by_tau(split_population, tau)
    results = compare_arms(early, mature, METRICS)

    output = {
        "input": _relpath(args.input),
        "dedup_index": _relpath(args.dedup_index) if args.dedup_index else "default",
        "records_kept": kept,
        "expected_dedup_count": EXPECTED_DEDUP_COUNT,
        "count_matches_expected": count_matches_expected,
        "jump": args.jump,
        "pen": args.pen,
        "min_lineage_len": MIN_LINEAGE_LEN,
        "split_population": "unfiltered (matches the paper's own code)" if args.unfiltered_split
                             else "lineages >= MIN_LINEAGE_LEN commits only",
        "n_lineages_ge_min_len": int(long_history.groupby(["RepoName", "RuleName"]).ngroups),
        "n_lineages_with_changepoint": len(changepoints),
        "tau": tau,
        "tau_source": tau_source,
        "bonferroni_k": BONFERRONI_K,
        "alpha_adj": ALPHA_ADJ,
        "metrics": results,
        "wall_time_seconds": time.time() - start,
    }
    with args.output.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(output, handle, indent=2)
    logger.info("wrote %s (wall time %.1fs)", args.output, output["wall_time_seconds"])


if __name__ == "__main__":
    main()
