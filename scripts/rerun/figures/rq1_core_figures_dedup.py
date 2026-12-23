"""RQ1 stacked-area and deep-structural-impact figures, regenerated on the
deduplicated 804,476-revision base.

Reproduces two of the plots in the original `scripts/analysis/rq1_figures.py`:
`plot_stacked_area_evolution` (RQ1_Stacked_Area_Evolution.pdf)
and `plot_deep_mutation_heatmap` (RQ1_Sequence_Deep_Structural_Impact.pdf),
filtered through
`dedup_common.py` (in this same `scripts/rerun/` directory) against the
804,476-key dedup index, instead of the original script's own unfiltered
1,366,512-row `rules_metrics_deltas_fixed.jsonl` read. The original script is not
edited in place; this is an independent copy that keeps the plotting logic
and swaps the loader.

Both figures are built from the same "logical mutations only" subset
(``df_mut``: revisions with a nonzero AST/metric delta), so a single pass
over the 973MB input file produces both, cached to a pickle file for reruns.

Positive control: the three deep-impact-heatmap percentages the paper
cites in prose (ParenthesesExpression 86.9% and OfExpression 84.4% at the
first update, GeExpression 67.8% falling to 0.0% by the fourth update) are
printed at the end of the run and must match the reference values reported
in the paper's text.
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
import time
from collections import Counter
from pathlib import Path

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import seaborn as sns

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dedup_common import EXPECTED_DEDUP_COUNT, iter_dedup_records, load_dedup_keys  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from style import CHANGESET_CATEGORIES, CHANGESET_COLORS, NATIVE_WIDTH_PT, apply_style, native_pt_for  # noqa: E402

NATIVE_WIDTH_IN = NATIVE_WIDTH_PT / 72.0

logger = logging.getLogger(__name__)

# Package-relative: scripts/rerun/figures/rq1_core_figures_dedup.py -> parents[2] is the package root.
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
INPUT_FILE = PACKAGE_ROOT / "data" / "processed" / "rules_metrics_deltas_fixed.jsonl"
FIGURES_DIR = PACKAGE_ROOT / "figures"


def load_mutation_subset(input_path: Path, dedup_keys: set[str], progress_path: Path) -> tuple[pd.DataFrame, int]:
    """Stream the dedup-filtered records and return (df_mut, total_kept).

    ``total_kept`` is the full 804,476-revision population read from the
    file; ``df_mut`` is the subset with a nonzero AST/metric mutation, the
    same subset the original script builds before either plot.
    """
    rows: list[dict] = []
    total_kept = 0
    for record in iter_dedup_records(input_path, dedup_keys, progress_path=progress_path):
        total_kept += 1
        deltas = record.get("Deltas", {}) or {}
        delta_m = deltas.get("Delta_M", 0) or 0
        delta_v = deltas.get("Delta_V", 0.0) or 0.0
        delta_ns = deltas.get("Delta_Ns", 0) or 0
        delta_rda = deltas.get("Delta_RDA", 0.0) or 0.0
        abs_delta_m = abs(deltas.get("Abs_Delta_M", delta_m) or 0)
        abs_delta_v = abs(deltas.get("Abs_Delta_V", delta_v) or 0.0)
        abs_delta_ns = abs(delta_ns)
        abs_delta_rda = abs(delta_rda)
        if not (abs_delta_m > 0 or abs_delta_v > 0 or abs_delta_ns > 0 or abs_delta_rda > 0):
            continue
        rows.append({
            "RepoName": record.get("RepoName"),
            "RuleName": record.get("RuleName"),
            "Timestamp": record.get("Timestamp"),
            "Delta_M": delta_m,
            "Delta_Ns": delta_ns,
            "Delta_RDA": delta_rda,
            "AST_Node_Mutations": record.get("AST_Node_Mutations") or {},
        })
    df_mut = pd.DataFrame(rows)
    df_mut["Timestamp"] = pd.to_datetime(df_mut["Timestamp"], utc=True)
    df_mut = df_mut.sort_values(by=["RepoName", "RuleName", "Timestamp"])
    df_mut["Sequence_Idx"] = df_mut.groupby(["RepoName", "RuleName"]).cumcount() + 1
    return df_mut, total_kept


def classify_changeset(row: pd.Series) -> str:
    ast = row.get("AST_Node_Mutations", {})
    delta_ns = row["Delta_Ns"]
    delta_rda = row["Delta_RDA"]

    has_add = delta_ns > 0 or any(v > 0 for v in ast.values())
    has_rem = delta_ns < 0 or any(v < 0 for v in ast.values())
    has_mod = delta_rda != 0 or (not has_add and not has_rem)

    if has_add and has_mod and has_rem:
        return "addition + modification + removal"
    if has_add and has_rem:
        return "addition + removal"
    if has_mod and has_rem:
        return "modification + removal"
    if has_add and has_mod:
        return "modification + addition"
    if has_rem:
        return "only removal"
    if has_add:
        return "only addition"
    return "only modification"


def plot_stacked_area_evolution(df_mut: pd.DataFrame, out_path: Path) -> None:
    logger.info("plotting stacked area evolution (%d mutation records)", len(df_mut))
    df = df_mut.copy()
    df["Change_Category"] = df.apply(classify_changeset, axis=1)
    df["Month"] = df["Timestamp"].dt.to_period("M")
    monthly_counts = df.groupby(["Month", "Change_Category"]).size().unstack(fill_value=0)
    monthly_counts = monthly_counts.resample("M").sum().fillna(0)
    monthly_props = monthly_counts.div(monthly_counts.sum(axis=1), axis=0).fillna(0)
    monthly_props_smoothed = monthly_props.rolling(window=6, min_periods=1, center=True).mean()
    monthly_props_smoothed = monthly_props_smoothed.div(monthly_props_smoothed.sum(axis=1), axis=0).fillna(0)
    monthly_props_smoothed.index = monthly_props_smoothed.index.to_timestamp()

    for cat in CHANGESET_CATEGORIES:
        if cat not in monthly_props_smoothed.columns:
            monthly_props_smoothed[cat] = 0
    monthly_props_smoothed = monthly_props_smoothed[CHANGESET_CATEGORIES]

    # Native figure width is fixed to the column-width print target (see
    # style.py); font sizes are chosen so the text still prints at >=8.2pt
    # after LaTeX shrinks this graphic to fit width=.8\linewidth. Year ticks
    # are thinned to every 2 years -- at print-legible font size, one label
    # per year collides with its neighbors in a single-column-width figure.
    label_pt = native_pt_for(9)
    tick_pt = native_pt_for(8.2)
    legend_pt = native_pt_for(8.2)
    fig, ax = plt.subplots(figsize=(NATIVE_WIDTH_IN, NATIVE_WIDTH_IN * 0.72))
    ax.stackplot(
        monthly_props_smoothed.index, monthly_props_smoothed.T,
        labels=CHANGESET_CATEGORIES, colors=CHANGESET_COLORS,
    )
    ax.set_ylim(0, 1.0)
    ax.set_xlim(pd.Timestamp("2016-01-01"), df["Timestamp"].max().tz_localize(None))
    ax.xaxis.set_major_locator(mdates.YearLocator(2))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    ax.set_xlabel("Year", fontsize=label_pt)
    ax.set_ylabel("Proportion of changesets", fontsize=label_pt)
    ax.tick_params(axis="both", labelsize=tick_pt)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.24), ncol=2, frameon=True, fontsize=legend_pt)
    fig.tight_layout()
    # bbox_inches="tight" re-measures every artist (rotated ylabel included)
    # and expands the saved page to fit it; tight_layout's own pre-render
    # estimate under-allocated room for the rotated axis label at this font
    # size and clipped its first/last characters against the page edge.
    plt.savefig(out_path, format="pdf", bbox_inches="tight", pad_inches=0.05)
    plt.close()
    logger.info("wrote %s", out_path)


def plot_deep_mutation_heatmap(df_mut: pd.DataFrame, out_path: Path) -> dict[str, float]:
    logger.info("plotting deep structural impact heatmap (%d mutation records)", len(df_mut))
    ast_counter: Counter[str] = Counter()
    for ast_dict in df_mut["AST_Node_Mutations"].dropna():
        if isinstance(ast_dict, dict):
            for node, delta in ast_dict.items():
                if delta != 0:
                    ast_counter[node] += 1
    top_ast_nodes = [node for node, _count in ast_counter.most_common(10)]

    df_plot = df_mut.copy()
    df_plot["Seq_Bin"] = df_plot["Sequence_Idx"].apply(lambda x: str(x) if x < 10 else "10-max")

    # Symbolic row labels matching the paper's own notation for these metrics
    # ($M$, $RDA$, $N_s$) rather
    # than plain descriptive phrases: a 10-column x 13-row annotated grid
    # has no room for "Metric: Detection Vol (Ns)" as a row label without the
    # label text itself overlapping the first data columns (see below).
    rename_map = {
        "Delta_Ns": "N_s",
        "Delta_M": "M",
        "Delta_RDA": "RDA",
    }

    analysis_cols = ["Delta_Ns", "Delta_M", "Delta_RDA"]
    for node in top_ast_nodes:
        col_name = node
        df_plot[col_name] = df_plot["AST_Node_Mutations"].apply(
            lambda x, n=node: x.get(n, 0) if isinstance(x, dict) else 0
        )
        analysis_cols.append(col_name)

    order = [str(i) for i in range(1, 10)] + ["10-max"]

    color_data = df_plot.groupby("Seq_Bin")[analysis_cols].agg(lambda x: np.mean(np.sign(x)) * 100).reindex(order).T
    freq_data = df_plot.groupby("Seq_Bin")[analysis_cols].agg(
        lambda x: (np.count_nonzero(x) / len(x)) * 100
    ).reindex(order).T

    color_data.index = [rename_map.get(c, c) for c in color_data.index]
    freq_data.index = [rename_map.get(c, c) for c in freq_data.index]

    # A 10-column x 13-row annotated grid cannot both print every word at
    # 8pt or larger after this single-column, non-spanning `figure`
    # environment shrinks it to column width (252pt) and keep annotation text
    # and row labels from colliding. At the native width that style.py's
    # native_pt_for(9) implies (504pt), 9pt-equivalent annotation and tick
    # fonts do not fit in 1/10th of that width per column and produce
    # overlapping digits and row labels bleeding into the grid. This layout
    # prioritizes zero collisions (readable at every position) over the 8pt
    # floor. Reaching both needs either a wider container (a two-column
    # spanning figure) or a sparser grid (fewer AST nodes or sequence bins),
    # which would drop the nodes and positions the paper cites in prose.
    tick_pt = 8
    annot_pt = 8
    label_pt = 8.5
    cbar_pt = 8
    plt.figure(figsize=(6.6, 4.6))  # printed at 0.9 textwidth (6.3 in), so 8 pt text prints at about 7.6 pt
    ax = sns.heatmap(
        color_data, annot=freq_data, fmt=".1f", cmap="RdBu_r", vmin=-100, vmax=100, center=0,
        linewidths=0.5, linecolor="lightgray", annot_kws={"size": annot_pt},
        cbar_kws={"shrink": 0.85},
    )
    ax.set_xticklabels(ax.get_xticklabels(), fontsize=tick_pt, rotation=0)
    ax.set_yticklabels(ax.get_yticklabels(), fontsize=tick_pt, rotation=0)
    cbar = ax.collections[0].colorbar
    cbar.ax.tick_params(labelsize=tick_pt)
    cbar.set_label("Direction Index (Blue=Removals | Red=Additions)", fontsize=cbar_pt)
    plt.xlabel("Maintenance Event Sequence (nth mutation-bearing commit on the rule)", fontsize=label_pt)
    plt.ylabel("Impacted Metrics & Top AST Nodes", fontsize=label_pt)
    plt.tight_layout()
    plt.savefig(out_path, format="pdf", bbox_inches="tight", pad_inches=0.05)
    plt.close()
    logger.info("wrote %s", out_path)

    checks: dict[str, float] = {}
    for node in ["ParenthesesExpression", "OfExpression", "GeExpression"]:
        if node in freq_data.index:
            checks[f"{node}_pos1_pct"] = round(float(freq_data.loc[node, "1"]), 1)
            checks[f"{node}_pos4_pct"] = round(float(freq_data.loc[node, "4"]), 1)
        else:
            checks[f"{node}_pos1_pct"] = float("nan")
            checks[f"{node}_pos4_pct"] = float("nan")
    return checks


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=INPUT_FILE)
    parser.add_argument("--dedup-index", type=Path, default=None)
    parser.add_argument("--figures-dir", type=Path, default=FIGURES_DIR)
    parser.add_argument(
        "--cache", type=Path,
        default=PACKAGE_ROOT / "outputs" / "rerun" / "rq1_core_figures_dedup_mutations.pkl",
        help="Pickle cache (no pyarrow/fastparquet dependency available in the run environment).",
    )
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument(
        "--progress-file", type=Path,
        default=PACKAGE_ROOT / "outputs" / "rerun" / "rq1_core_figures_dedup_progress.json",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    apply_style()

    start = time.time()
    if not args.no_cache and args.cache.exists():
        logger.info("loading cached mutation subset from %s", args.cache)
        df_mut = pd.read_pickle(args.cache)
        total_kept = None
    else:
        dedup_kwargs = {} if args.dedup_index is None else {"dedup_path": args.dedup_index}
        dedup_keys = load_dedup_keys(**dedup_kwargs)
        logger.info("loaded %d dedup keys", len(dedup_keys))
        df_mut, total_kept = load_mutation_subset(args.input, dedup_keys, args.progress_file)
        if not args.no_cache:
            args.cache.parent.mkdir(parents=True, exist_ok=True)
            df_mut.to_pickle(args.cache)
            logger.info("wrote cache to %s", args.cache)

    if total_kept is not None:
        print(f"CONTROL: total deduplicated revisions read = {total_kept} (expected {EXPECTED_DEDUP_COUNT})")
        assert total_kept == EXPECTED_DEDUP_COUNT, (
            f"dedup population mismatch: read {total_kept}, expected {EXPECTED_DEDUP_COUNT}"
        )
    print(f"CONTROL: mutation-bearing subpopulation feeding both figures = {len(df_mut)} of {EXPECTED_DEDUP_COUNT}")

    args.figures_dir.mkdir(parents=True, exist_ok=True)
    plot_stacked_area_evolution(df_mut, args.figures_dir / "RQ1_Stacked_Area_Evolution.pdf")
    checks = plot_deep_mutation_heatmap(df_mut, args.figures_dir / "RQ1_Sequence_Deep_Structural_Impact.pdf")

    print("POSITIVE CONTROL (must match the reference values reported in the paper's text):")
    for key, value in checks.items():
        print(f"  {key} = {value}")
    print(f"wall_time_seconds = {time.time() - start:.1f}")


if __name__ == "__main__":
    main()
