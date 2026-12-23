"""RQ1 high-level anatomy figure (fig 'RQ1_Fig1_HighLevel_Anatomy.pdf'),
regenerated on the deduplicated 804,476-revision base with the text-aware v2
classifier that the paper's Table II and abstract report, instead of the
count-based v1 classifier in `rq1_anatomy.py::classify_yara_anatomy`.

The original script classifies a revision from counts of
strings/conditions/AST nodes (v1). The paper reports the "text-aware" v2
classifier (`classify_change_type_v2` in `scripts/utils/anatomy.py`, run over
the whole corpus by `scripts/pipeline/classify_text_aware.py`), which
compares parsed string values and condition text between revisions rather
than counting them. Rerunning `rq1_anatomy.py` unmodified would reproduce the
v1 shares (82.9% metadata-only on the dedup base), which differ from the v2
share of 66.0%. This script instead reads the already-computed v1 x v2
cross-tab (`outputs/rerun/change_type_v2_crosstab.csv`, package-relative,
written by `scripts/pipeline/classify_text_aware.py`) and reports the v2
category totals, excluding the "not_in_metrics" v1 row (84,737 revisions
absent from `rules_metrics_deltas_fixed.jsonl`, not part of the 804,476-
revision population that every table and figure in the paper reports over).

Positive control: the five category counts must sum to 804,476 and
equal 531253 / 120320 / 90026 / 52348 / 10529 (Meta&Tags / Condition /
Strings / Cosmetic / Strings&Condition), the reference values reported in the
paper's Table II (66.0% / 15.0% / 11.2% / 6.5% / 1.3%).
"""
from __future__ import annotations

import argparse
import csv
import logging
import sys
from pathlib import Path

import matplotlib.pyplot as plt

sys.path.insert(0, str(Path(__file__).resolve().parent))
from style import apply_style  # noqa: E402

logger = logging.getLogger(__name__)

# Package-relative: scripts/rerun/figures/rq1_anatomy_v2_dedup.py -> parents[3] is the package root.
PACKAGE_ROOT = Path(__file__).resolve().parents[3]
CROSSTAB_PATH = PACKAGE_ROOT / "outputs" / "rerun" / "change_type_v2_crosstab.csv"
OUTPUT_PATH = PACKAGE_ROOT / "figures" / "RQ1_Fig1_HighLevel_Anatomy.pdf"
EXPECTED_TOTAL = 804_476

V2_COLUMNS = ["metadata_only", "condition_only", "strings_only", "cosmetic_only", "strings_and_condition"]
LABELS = {
    "metadata_only": "Meta & Tags Only\n(Context & References)",
    "condition_only": "Condition Section Only\n(Logic & Thresholds)",
    "strings_only": "Strings Section Only\n(IOCs Updates)",
    "cosmetic_only": "Cosmetic Only\n(Whitespace/Comments)",
    "strings_and_condition": "Strings & Condition\n(Co-evolution)",
}
EXPECTED_COUNTS = {
    "metadata_only": 531_253,
    "condition_only": 120_320,
    "strings_only": 90_026,
    "cosmetic_only": 52_348,
    "strings_and_condition": 10_529,
}
COLORS = {
    "metadata_only": "#cccccc",
    "condition_only": "#1f77b4",
    "strings_only": "#ff7f0e",
    "cosmetic_only": "#9467bd",
    "strings_and_condition": "#2ca02c",
}


def load_v2_totals(crosstab_path: Path) -> dict[str, int]:
    totals = {col: 0 for col in V2_COLUMNS}
    with crosstab_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            if row["v1"] == "not_in_metrics":
                continue
            for col in V2_COLUMNS:
                totals[col] += int(row[col])
    return totals


def plot_anatomy_bar_chart(totals: dict[str, int], out_path: Path) -> None:
    total_n = sum(totals.values())
    ordered = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
    labels = [LABELS[key] for key, _ in ordered]
    pcts = [100.0 * value / total_n for _key, value in ordered]
    colors = [COLORS[key] for key, _ in ordered]

    plt.figure(figsize=(10, 6))
    ax = plt.barh(labels, pcts, color=colors, edgecolor="black", linewidth=1.2)
    plt.gca().invert_yaxis()
    plt.xlabel("Proportion of Revisions (%)")
    plt.ylabel("YARA Rule Section Modified")
    for i, v in enumerate(pcts):
        plt.text(v + 1, i, f"{v:.1f}%", color="black", va="center", fontweight="bold")
    plt.xlim(0, max(pcts) * 1.15)
    plt.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    plt.savefig(out_path, format="pdf")
    plt.close()
    logger.info("wrote %s", out_path)
    del ax


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crosstab", type=Path, default=CROSSTAB_PATH)
    parser.add_argument("--output", type=Path, default=OUTPUT_PATH)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    apply_style()

    totals = load_v2_totals(args.crosstab)
    total_n = sum(totals.values())
    print(f"CONTROL: v2-classified population (excluding not_in_metrics) = {total_n} (expected {EXPECTED_TOTAL})")
    assert total_n == EXPECTED_TOTAL, f"population mismatch: got {total_n}, expected {EXPECTED_TOTAL}"
    for key, expected in EXPECTED_COUNTS.items():
        print(f"  {key}: {totals[key]} (expected {expected}, {'match' if totals[key] == expected else 'MISMATCH'})")
        assert totals[key] == expected, f"{key} mismatch: got {totals[key]}, expected {expected}"

    plot_anatomy_bar_chart(totals, args.output)
    print("All five v2 category counts match the reference values reported in the paper's Table II.")


if __name__ == "__main__":
    main()
