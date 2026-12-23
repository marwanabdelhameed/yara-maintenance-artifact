"""Score test of "position 1 is no more likely to change" with commit and repository clustering.

Cluster = the commit of the lineage's first revision (rules edited together by one commit share it)
or the repository. The output holds the p-values per measure and population.

Usage:
  python scripts/rerun/commit_cluster_test.py --rows outputs/rerun/position_test_rows.csv \
      --out outputs/rerun/commit_cluster_test.json
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

import numpy as np
import pandas as pd
from scipy import stats

logger = logging.getLogger("commit_cluster_test")
MEASURES = ("Abs_Delta_V", "Abs_Delta_M")
POPULATIONS = ("pooled", "aggregator", "program_generated", "hand_maintained_excl_infection_scanner")
DATASETS = ("real", "null", "planted")


def lineage_scores(d: pd.DataFrame, ycol: str) -> pd.DataFrame:
    """One row per informative lineage: position-1 outcome y1, share p = s/n, score y1 - p, variance p(1-p), clusters."""
    g = d.groupby("lineage")[ycol].agg(s="sum", n="size")
    first = d[d["is_pos1"] == 1].set_index("lineage")[[ycol, "commit", "repo"]]
    first.columns = ["y1", "commit1", "repo"]
    g = g.join(first)
    g = g[(g["s"] > 0) & (g["s"] < g["n"])].copy()
    g["p"] = g["s"] / g["n"]
    g["score"] = g["y1"] - g["p"]
    g["var"] = g["p"] * (1 - g["p"])
    return g


def cluster_z(g: pd.DataFrame, key: str) -> tuple[float, float, int]:
    """Cluster-robust z for U = sum score; returns (z, two-sided p, number of clusters)."""
    u = g["score"].sum()
    cs = g.groupby(key)["score"].sum()
    se = float(np.sqrt((cs ** 2).sum()))
    k = int(cs.size)
    z = u / se if se > 0 else float("nan")
    if key == "repo":
        p = float(2 * stats.t.sf(abs(z), df=max(k - 1, 1)))
    else:
        p = float(2 * stats.norm.sf(abs(z)))
    return float(z), p, k


def analyse(d: pd.DataFrame, ycol: str) -> dict:
    g = lineage_scores(d, ycol)
    if len(g) < 3:
        return {"n_lineages": int(len(g)), "note": "fewer than 3 informative lineages"}
    u = float(g["score"].sum())
    se_ind = float(np.sqrt(g["var"].sum()))
    z_ind = u / se_ind
    z_c, p_c, k_c = cluster_z(g, "commit1")
    z_r, p_r, k_r = cluster_z(g, "repo")
    changed = g[g["y1"] == 1]
    return {
        "n_lineages": int(len(g)), "position1_changes": int(g["y1"].sum()), "expected": float(g["p"].sum()),
        "distinct_position1_commits_among_changes": int(changed["commit1"].nunique()),
        "excess": u, "z_independent": float(z_ind), "p_independent": float(2 * stats.norm.sf(abs(z_ind))),
        "z_commit_cluster": z_c, "p_commit_cluster": p_c, "n_commit_clusters": k_c,
        "z_repo_cluster": z_r, "p_repo_cluster_t": p_r, "n_repo_clusters": k_r,
        "max_changes_in_one_commit": int(changed.groupby("commit1").size().max()) if len(changed) else 0,
    }


def per_repo_commits(d: pd.DataFrame, ycol: str) -> list[dict]:
    g = lineage_scores(d, ycol)
    ch = g[g["y1"] == 1]
    rows = []
    for repo, sub in ch.groupby("repo"):
        rows.append({"repo": repo, "position1_changes": int(len(sub)), "distinct_commits": int(sub["commit1"].nunique())})
    return rows


def sensitivity(df: pd.DataFrame, ycol: str, m: str) -> dict:
    """Pooled score test after dropping one repository (LORO) and after dropping the lineages of the largest position-1 commit."""
    out: dict = {}
    g = lineage_scores(df, ycol)
    ch = g[g["y1"] == 1]
    top = ch.groupby("commit1").size().idxmax()
    drop = g.index[g["commit1"] == top]
    out[f"real|{m}|drop_largest_position1_commit"] = {**analyse(df[~df["lineage"].isin(drop)], ycol), "dropped_commit": top, "dropped_lineages": int(len(drop))}
    for repo in sorted(g["repo"].unique()):
        out[f"real|{m}|loro:{repo}"] = analyse(df[df["repo"] != repo], ycol)
    return out


def run(rows_path: str) -> dict:
    df = pd.read_csv(rows_path)
    assert len(df) == 385718 and df["lineage"].nunique() == 15729, "unexpected input"
    out: dict = {}
    for ds in DATASETS:
        for m in MEASURES:
            ycol = f"y_{m}_{ds}"
            for pop in POPULATIONS:
                d = df if pop == "pooled" else df[df["population"] == pop]
                out[f"{ds}|{m}|{pop}"] = analyse(d, ycol)
            if ds == "real":
                out[f"real|{m}|per_repo_commits"] = per_repo_commits(df, ycol)
                out.update(sensitivity(df, ycol, m))
    return out


def self_test() -> None:
    rng = np.random.default_rng(1)
    recs = []
    lid = 0
    for k in range(400):  # 400 lineages, 8 rows each, change probability 0.3 at every position (no effect)
        y = (rng.random(8) < 0.3).astype(int)
        for pos in range(8):
            recs.append({"lineage": lid, "is_pos1": int(pos == 0), "commit": f"r:c{lid // 20}", "repo": f"r{lid % 3}", "y": int(y[pos])})
        lid += 1
    d = pd.DataFrame(recs)
    r = analyse(d, "y")
    assert r["p_independent"] > 0.001, r
    # planted: position 1 always changes
    d2 = d.copy()
    d2.loc[d2["is_pos1"] == 1, "y"] = 1
    r2 = analyse(d2, "y")
    assert r2["p_independent"] < 1e-6 and r2["p_commit_cluster"] < 0.05, r2
    # a bulk commit that moves 20 sibling lineages together must widen the commit-cluster error versus independence
    d3 = d.copy()
    sib = d3["commit"] == "r:c0"
    d3.loc[sib & (d3["is_pos1"] == 1), "y"] = 1
    r3 = analyse(d3, "y")
    assert r3["z_commit_cluster"] <= r3["z_independent"] + 1e-9, r3
    print("commit_cluster_test self-test PASSED")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows")
    ap.add_argument("--out")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO)
    if a.self_test:
        self_test()
        return 0
    res = run(a.rows)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1)
    logger.info("wrote %s", a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
