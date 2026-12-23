"""Five change categories of RQ1 per repository population (Table IV and the non-logic shares).

Usage:
  python scripts/rerun/category_shares_by_population.py --tables-dir outputs/rerun/analysis_tables \
      --out outputs/rerun/category_shares_by_population.json
"""
from __future__ import annotations

import argparse
import json
import logging
import statistics
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

logger = logging.getLogger("category_shares")
CATS = ("metadata_only", "cosmetic_only", "condition_only", "strings_only", "strings_and_condition")
NON_LOGIC = ("metadata_only", "cosmetic_only")
SCANNER = "cPanelPeter/infection_scanner"
PAPER = {"aggregator": 0.6, "program_generated": 32.3, "hand_maintained": 6.0, "below_threshold": 32.2}
GROUP_ROWS = ("aggregator", "program_generated", "hand_maintained", "hand_maintained_excl_infection_scanner",
              "infection_scanner", "below_threshold", "all")


def subset(b1: pd.DataFrame, group: str) -> pd.DataFrame:
    if group == "all":
        return b1
    if group == "hand_maintained_excl_infection_scanner":
        return b1[(b1["group"] == "hand_maintained") & (b1["repo"] != SCANNER)]
    if group == "infection_scanner":
        return b1[b1["repo"] == SCANNER]
    return b1[b1["group"] == group]


def spread(values: list[float]) -> dict:
    if not values:
        return {"median": None, "q1": None, "q3": None}
    q = statistics.quantiles(sorted(values), n=4, method="inclusive") if len(values) >= 2 else [values[0]] * 3
    return {"median": round(statistics.median(values), 1), "q1": round(q[0], 1), "q3": round(q[2], 1)}


def group_row(b1: pd.DataFrame, group: str) -> dict:
    s = subset(b1, group)
    n = int(s["revisions"].sum())
    row: dict = {"group": group, "repositories": int(len(s[s["revisions"] > 0])), "revisions": n,
                 "outside_base_rows": int(s["outside_base"].sum())}
    if n == 0:
        return row
    counts = {c: int(s[c].sum()) for c in CATS}
    row["counts"] = counts
    row["share_pct"] = {c: round(100.0 * v / n, 1) for c, v in counts.items()}
    row["non_logic_pct"] = round(100.0 * sum(counts[c] for c in NON_LOGIC) / n, 1)
    row["logic_pct"] = round(100.0 * (n - sum(counts[c] for c in NON_LOGIC)) / n, 1)
    live = s[s["revisions"] > 0]
    per_repo = {c: [100.0 * r[c] / r["revisions"] for _, r in live.iterrows()] for c in CATS}
    row["macro_average_pct"] = {c: round(float(np.mean(v)), 1) for c, v in per_repo.items()}
    if len(live) >= 2:
        row["per_repo_median_iqr_pct"] = {c: spread(v) for c, v in per_repo.items()}
        nl = [100.0 * sum(r[c] for c in NON_LOGIC) / r["revisions"] for _, r in live.iterrows()]
        row["per_repo_non_logic_median_iqr_pct"] = spread(nl)
    idx = float(s["index_revisions"].sum())
    if idx:
        row["proxy_counts_pct"] = round(100.0 * s["proxy_counts"].sum() / idx, 1)
        row["proxy_counts_ast_pct"] = round(100.0 * s["proxy_counts_ast"].sum() / idx, 1)
        pr = [100.0 * r["proxy_counts"] / r["index_revisions"] for _, r in live.iterrows() if r["index_revisions"]]
        row["proxy_per_repo_median_iqr_pct"] = spread(pr) if len(pr) >= 2 else None
        pa = [100.0 * r["proxy_counts_ast"] / r["index_revisions"] for _, r in live.iterrows() if r["index_revisions"]]
        row["proxy_ast_per_repo_median_iqr_pct"] = spread(pa) if len(pa) >= 2 else None
    return row


def run(b1: pd.DataFrame, check: bool = True) -> dict:
    rows = [group_row(b1, g) for g in GROUP_ROWS]
    by = {r["group"]: r for r in rows}
    ctl = {"total_804476": by["all"]["revisions"] == 804_476,
           "group_sums": [by[g]["revisions"] for g in ("aggregator", "program_generated", "hand_maintained", "below_threshold")]
           == [332_849, 406_492, 64_072, 1_063],
           "non_logic_72_5": by["all"].get("non_logic_pct") == 72.5,
           "proxy_vs_paper": {g: {"paper": v, "counts": by[g].get("proxy_counts_pct"),
                                  "counts_ast": by[g].get("proxy_counts_ast_pct")} for g, v in PAPER.items()}}
    return {"rows": rows, "controls": ctl}


def to_markdown(res: dict) -> str:
    cols = ["metadata_only", "cosmetic_only", "condition_only", "strings_only", "strings_and_condition"]
    lines = ["| group | repos | revisions | metadata | cosmetic | condition | strings | both | non-logic | outside base | proxy (counts) | proxy (counts+AST) |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in res["rows"]:
        sh = r.get("share_pct", {})
        lines.append(f"| {r['group']} | {r['repositories']} | {r['revisions']:,} | "
                     + " | ".join(f"{sh.get(c, '')}" for c in cols)
                     + f" | {r.get('non_logic_pct', '')} | {r['outside_base_rows']:,} | {r.get('proxy_counts_pct', '')} | {r.get('proxy_counts_ast_pct', '')} |")
    return "\n".join(lines)


def self_test() -> bool:
    ok = True
    rows = [("agg/a", "aggregator", 100, 90, 5, 3, 1, 1, 7), ("hand/h1", "hand_maintained", 10, 2, 0, 4, 4, 0, 0),
            ("hand/h2", "hand_maintained", 10, 8, 0, 1, 1, 0, 3), (SCANNER, "hand_maintained", 20, 0, 0, 0, 20, 0, 0),
            ("low/l", "below_threshold", 4, 1, 1, 1, 1, 0, 2)]
    df = pd.DataFrame(rows, columns=["repo", "group", "revisions", "metadata_only", "cosmetic_only", "condition_only",
                                     "strings_only", "strings_and_condition", "outside_base"])
    df["proxy_counts"] = 0
    df["proxy_counts_ast"] = 0
    df["index_revisions"] = df["revisions"]
    res = run(df)
    by = {r["group"]: r for r in res["rows"]}
    if by["hand_maintained"]["revisions"] != 40 or by["hand_maintained_excl_infection_scanner"]["revisions"] != 20:
        logger.error("self-test FAIL: scanner exclusion"); ok = False
    if by["hand_maintained_excl_infection_scanner"]["non_logic_pct"] != 50.0:  # (2+8)/20
        logger.error("self-test FAIL: non-logic share %s", by["hand_maintained_excl_infection_scanner"].get("non_logic_pct")); ok = False
    if "per_repo_median_iqr_pct" in by["aggregator"]:
        logger.error("self-test FAIL: a one-repository group must not print per-repository spread"); ok = False
    if by["all"]["revisions"] != 144 or by["all"]["outside_base_rows"] != 12:
        logger.error("self-test FAIL: totals"); ok = False
    if res["controls"]["total_804476"]:
        logger.error("self-test FAIL: the production control must fail on toy data"); ok = False
    if ok:
        logger.info("category_shares_by_population self-test PASSED")
    return ok


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tables-dir", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if a.self_test:
        sys.exit(0 if self_test() else 1)
    b1 = pd.read_csv(a.tables_dir / "per_repo_rq1_counts.csv")
    res = run(b1)
    res["dedup_index"] = json.loads((a.tables_dir / "dedup_copies_check.json").read_text())["base_copy"]
    res["dedup_key_count"] = json.loads((a.tables_dir / "base_tables_manifest.json").read_text())["dedup_key_count"]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=2), encoding="utf-8")
    a.out.with_suffix(".md").write_text(to_markdown(res), encoding="utf-8")
    logger.info("controls %s", res["controls"])


if __name__ == "__main__":
    main()
