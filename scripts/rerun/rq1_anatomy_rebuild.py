"""Rebuild the RQ1 anatomy table (the paper's Table II) from the PER-REVISION v2 output.

The shipped figure script `rq1_anatomy_v2_dedup.py` reads only the 5-row
cross-tab `outputs/rerun/change_type_v2_crosstab.csv`; this script re-derives the
same five shares from the per-revision file written by
`scripts/pipeline/classify_text_aware.py`, so the table has a second witness
that does not depend on the cross-tab.

Chain:
  classifier  scripts/utils/anatomy.py::classify_change_type_v2
  driver      scripts/pipeline/classify_text_aware.py (writes both files below)
  per-rev     data/processed/change_type_v2.jsonl   (one row per distinct
              repo::rule::sha key of rules_dataset_evolution.jsonl; not
              shipped -- see DATA.md and regenerate with the driver above)
  aggregate   outputs/rerun/change_type_v2_crosstab.csv -> rerun/figures/rq1_anatomy_v2_dedup.py

Population: rows whose change_type_v1 != "not_in_metrics" (keys present in
rules_metrics_deltas_fixed.jsonl), which must number 804,476. With --dedup-index
the script also checks that this key set equals the revision_id set of
rule_revision_index_dedup.jsonl.

Controls: population total must equal --expected-total; the five counts must
equal the cross-tab's column sums (exit 1 otherwise).
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import OUTPUTS_DIR, PROCESSED_DIR  # noqa: E402

logger = logging.getLogger(__name__)

CATS = ["metadata_only", "cosmetic_only", "condition_only", "strings_only", "strings_and_condition"]
PAPER = {"metadata_only": 66.0, "cosmetic_only": 6.5, "condition_only": 15.0,
         "strings_only": 11.2, "strings_and_condition": 1.3}


def crosstab_totals(path: Path) -> Counter:
    tot: Counter = Counter()
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            if row["v1"] != "not_in_metrics":
                for c in CATS:
                    tot[c] += int(row[c])
    return tot


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--per-revision", type=Path, default=PROCESSED_DIR / "change_type_v2.jsonl")
    ap.add_argument("--crosstab", type=Path, default=OUTPUTS_DIR / "rerun" / "change_type_v2_crosstab.csv")
    ap.add_argument("--dedup-index", type=Path, default=None,
                    help="optional rule_revision_index_dedup.jsonl; checks key-set equality")
    ap.add_argument("--expected-total", type=int, default=804_476)
    ap.add_argument("--out-json", type=Path, default=None)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    counts: Counter = Counter()
    flags: Counter = Counter()
    rows = excluded = 0
    keys: set[str] = set()
    with args.per_revision.open(encoding="utf-8") as fh:
        for line in fh:
            rec = json.loads(line)
            rows += 1
            if rec["change_type_v1"] == "not_in_metrics":
                excluded += 1
                continue
            counts[rec["change_type_v2"]] += 1
            if args.dedup_index:
                keys.add(rec["revision_id"])
            if rec["change_type_v2"] == "cosmetic_only":
                for f in rec.get("flags") or ["no_flag"]:
                    flags[f] += 1
    total = sum(counts.values())
    print(f"per-revision rows {rows:,}; excluded not_in_metrics {excluded:,}; population {total:,}")
    ok = total == args.expected_total
    ct = crosstab_totals(args.crosstab)
    print(f"{'category':24s}{'count':>10s}{'rebuilt %':>11s}{'paper %':>9s}{'crosstab':>10s}")
    for c in CATS:
        pct = 100 * counts[c] / total
        match = counts[c] == ct[c] and round(pct, 1) == PAPER[c]
        ok &= match
        print(f"{c:24s}{counts[c]:>10,d}{pct:>10.1f}%{PAPER[c]:>8.1f}%{ct[c]:>10,d}  {'OK' if match else 'MISMATCH'}")
    nonlogic = 100 * (counts["metadata_only"] + counts["cosmetic_only"]) / total
    print(f"non-logic (metadata+cosmetic) = {nonlogic:.2f}% (paper 72.5%)")
    ok &= round(nonlogic, 1) == 72.5
    print(f"cosmetic_only flags: {dict(flags)}")
    if args.dedup_index:
        idx = set()
        with args.dedup_index.open(encoding="utf-8") as fh:
            for line in fh:
                idx.add(json.loads(line)["revision_id"])
        same = idx == keys
        print(f"dedup index keys {len(idx):,}; equal to per-revision population key set: {same}")
        ok &= same
    if args.out_json:
        args.out_json.write_text(json.dumps({"population": total, "counts": dict(counts),
                                             "nonlogic_pct": nonlogic, "cosmetic_flags": dict(flags)}, indent=2),
                                  encoding="utf-8", newline="\n")
    print("ALL CONTROLS PASS" if ok else "CONTROL FAILURE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
