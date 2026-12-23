"""RQ2 at tau=1: lineages with >= 6 revisions and rank-biserial effect sizes, position 1 vs later.

split_by_tau / compare_arms / MIN_LINEAGE_LEN imported unchanged from
scripts/rerun/rq2_crystallization_pelt_dedup.py (the script behind pelt_dedup_tau1.json).
old:  <out-dir>/old.parquet (build_keys.py), lineage (repo, rule)   -- reference values reported in the paper:
      15,729 lineages and effect sizes 0.0121/0.0116/0.0115
path: metrics rows with FilePath from the order+content join (<out-dir>/metrics_filepath.txt),
      first record per (repo, path, rule, sha), lineage (repo, path, rule).

Needs <out-dir>/old.parquet (build_keys.py) and metrics_filepath.txt (assign_paths.py).

Usage
-----
    python scripts/rerun/pathkey/rq2.py
"""
import argparse
import ast
import json
import sys
from pathlib import Path

import pandas as pd

SCRIPTS_DIR = Path(__file__).resolve().parents[2]  # scripts/rerun/pathkey/ -> scripts/
sys.path.insert(0, str(SCRIPTS_DIR)); sys.path.insert(0, str(SCRIPTS_DIR / "rerun"))
from utils.paths import PROCESSED_DIR, RERUN_DIR  # noqa: E402
import rq2_crystallization_pelt_dedup as pelt  # noqa: E402

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--data-dir", type=Path, default=PROCESSED_DIR,
                     help="directory holding rules_metrics_deltas_fixed.jsonl")
parser.add_argument("--out-dir", type=Path, default=RERUN_DIR / "pathkey",
                     help="directory holding old.parquet and metrics_filepath.txt, and where rq2.json is written")
args = parser.parse_args()

P = str(args.data_dir) + "/"
OUT = args.out_dir
OUT.mkdir(parents=True, exist_ok=True)


def as_dict(v):
    if isinstance(v, dict):
        return v
    try:
        return ast.literal_eval(v)
    except (ValueError, SyntaxError):
        return {}


def run(df, lineage):
    df = df.sort_values(by=lineage + ["Timestamp"])
    df["Sequence_Idx"] = df.groupby(lineage).cumcount() + 1
    long = df.groupby(lineage).filter(lambda x: len(x) >= pelt.MIN_LINEAGE_LEN)
    early, mature = pelt.split_by_tau(long, 1)
    r = pelt.compare_arms(early, mature, pelt.METRICS)
    return {"revisions": len(df), "lineages_ge6": int(long.groupby(lineage).ngroups),
            "n_early": len(early), "n_mature": len(mature),
            "rank_biserial": {k: round(v["rank_biserial_effect_size"], 5) for k, v in r.items()},
            "p_adj": {k: v["p_adj"] for k, v in r.items()}}


res = {"old": run(pd.read_parquet(OUT / "old.parquet"), ["RepoName", "RuleName"])}
paths = (OUT / "metrics_filepath.txt").read_text(encoding="utf-8").splitlines()
rows, seen = [], set()
with open(P + "rules_metrics_deltas_fixed.jsonl", encoding="utf-8") as fm:
    for i, lm in enumerate(fm):
        m = json.loads(lm)
        k4 = (m["RepoName"], paths[i], m["RuleName"], m["CommitSha"])
        if k4 in seen:
            continue
        seen.add(k4)
        d = as_dict(m.get("Deltas")) or {}
        rows.append({"RepoName": k4[0], "FilePath": k4[1], "RuleName": k4[2], "CommitSha": k4[3],
                     "Timestamp": m["Timestamp"],
                     "Abs_Delta_V": abs(d.get("Delta_V", 0.0) or 0.0), "Abs_Delta_Ns": abs(d.get("Delta_Ns", 0) or 0),
                     "Abs_Delta_M": abs(d.get("Delta_M", 0) or 0), "Abs_Delta_RDA": abs(d.get("Delta_RDA", 0.0) or 0.0)})
res["path"] = run(pd.DataFrame(rows), ["RepoName", "FilePath", "RuleName"])
(OUT / "rq2.json").write_text(json.dumps(res, indent=2), encoding="utf-8", newline="\n")
print(json.dumps(res, indent=1))
