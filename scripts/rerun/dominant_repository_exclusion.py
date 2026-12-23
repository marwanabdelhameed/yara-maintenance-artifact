"""RQ2 and RQ3 without the dominant repositories.

Regimes: E0 all repositories; E1 without malcontent; E2 without four named repositories; E3 without
the 12 aggregator and program-generated repositories; E4 = E3 without infection_scanner; E5 the 12
hand-maintained only; E5b the 11 without infection_scanner; E6 leave-one-repository-out; E7 (RQ3)
without the top 1, 3 and 5 repositories by commit count.

Usage:
  python scripts/rerun/dominant_repository_exclusion.py --tables-dir outputs/rerun/analysis_tables \
      --out outputs/rerun/dominant_repository_exclusion.json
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lineage_position_test as a2  # noqa: E402
import cluster_statistics as cs  # noqa: E402

logger = logging.getLogger("repository_exclusion")
MALCONTENT = "chainguard-dev/malcontent"
FOUR = {MALCONTENT, "deepfence/yara-rules", "roadwy/DefenderYara", "HydraDragonAntivirus/HydraDragonPlatform"}
SCANNER = a2.INFECTION_SCANNER


def regimes(b1: pd.DataFrame, commits: pd.DataFrame) -> dict[str, set[str]]:
    """Return regime name -> set of EXCLUDED repositories (E6 and E7 are built separately)."""
    repos = set(b1["repo"]) | set(commits["repo"])
    g = dict(zip(b1["repo"], b1["group"]))
    agg_prog = {r for r in repos if g.get(r) in ("aggregator", "program_generated")}
    hand = {r for r in repos if g.get(r) == "hand_maintained"}
    return {"E0": set(), "E1": {MALCONTENT}, "E2": set(FOUR), "E3": agg_prog, "E4": agg_prog | {SCANNER},
            "E5": repos - hand, "E5b": (repos - hand) | {SCANNER}}


def rq2_regime(long_df: pd.DataFrame, per_measure: dict, lin_repo: pd.Series, excluded: set[str],
               b_boot: int, b_wild: int, seed: int, full: bool = True) -> dict:
    keep = ~lin_repo.isin(excluded).to_numpy()
    codes = pd.factorize(lin_repo)[0]
    out: dict = {"lineages_kept": int(keep.sum()), "lineages_total": int(len(keep)),
                 "repositories_kept": int(lin_repo[keep].nunique())}
    kept_ids = lin_repo.index[keep]
    sub = long_df[long_df["lineage_id"].isin(kept_ids)]
    for m, (r, inf) in per_measure.items():
        entry = {"pooled_paper_statistic": a2.pooled_r(sub, m)}
        if full:
            entry["T"] = a2.analyse_T(r[keep], codes[keep], inf[keep], b_boot, b_wild, seed)
        else:
            entry["T"] = {"T": float(r[keep].mean()) if keep.any() else float("nan"), "n_lineages": int(keep.sum())}
        out[m] = entry
    return out


def rq3_arrays(commits: pd.DataFrame, y: np.ndarray, keep_mask: np.ndarray, repos: list[str]) -> tuple:
    rep_idx = pd.Categorical(commits["repo"], categories=repos).codes
    n_rep = len(repos)
    s1 = np.bincount(rep_idx[keep_mask], weights=y[keep_mask], minlength=n_rep)
    n1 = np.bincount(rep_idx[keep_mask], minlength=n_rep).astype(float)
    s0 = np.bincount(rep_idx[~keep_mask], weights=y[~keep_mask], minlength=n_rep)
    n0 = np.bincount(rep_idx[~keep_mask], minlength=n_rep).astype(float)
    return s1, n1, s0, n0


def diff_controls(commits: pd.DataFrame, keep: np.ndarray, repos: list[str], col: str, n_rep: int = 200,
                  b_wild: int = 299, seed: int = 0) -> dict:
    """Null and planted-difference controls of wcr_t_diff in the REAL layout, where every
    repository is wholly kept or wholly removed (a regime that removes one repository leaves one
    cluster in the removed arm, and the wild bootstrap is known to misbehave there).
    Null: outcomes shuffled across commits. Planted: kept commits succeed with probability 0.6,
    removed commits with 0.1, a difference of 0.5."""
    rng = np.random.default_rng(seed)
    y0 = commits[col].to_numpy(dtype=float)
    p_null, p_plant = [], []
    for i in range(n_rep):
        yn = rng.permutation(y0)
        s1, n1, s0, n0 = rq3_arrays(commits, yn, keep, repos)
        p_null.append(cs.wcr_t_diff(s1, n1, s0, n0, b=b_wild, seed=seed + i)["p"])
        yp = (rng.random(len(y0)) < np.where(keep, 0.6, 0.1)).astype(float)
        s1, n1, s0, n0 = rq3_arrays(commits, yp, keep, repos)
        p_plant.append(cs.wcr_t_diff(s1, n1, s0, n0, b=b_wild, seed=seed + 5000 + i)["p"])
    pn, pp = np.array(p_null), np.array(p_plant)
    return {"n_rep": n_rep, "null_reject_rate_0.05": float(np.mean(pn < 0.05)),
            "planted_diff_0.5_reject_rate_0.05": float(np.mean(pp < 0.05)),
            "removed_clusters": int(len({r for r, k in zip(commits["repo"], keep) if not k}))}


def rq3_regime(commits: pd.DataFrame, excluded: set[str], b_boot: int, b_wild: int, seed: int,
               controls: bool = False) -> dict:
    repos = sorted(commits["repo"].unique())
    keep = ~commits["repo"].isin(excluded).to_numpy()
    out: dict = {"eligible_commits": int(keep.sum()), "removed_commits": int((~keep).sum()),
                 "repositories_kept": int(commits.loc[keep, "repo"].nunique())}
    for name, col in (("shared", "shared"), ("mass_propagation", "has_mass_propagation")):
        y = commits[col].to_numpy(dtype=float)
        s1, n1, s0, n0 = rq3_arrays(commits, y, keep, repos)
        entry: dict = {"n": int(y[keep].sum()), "share": float(y[keep].mean()) if keep.any() else float("nan")}
        if keep.sum() >= 2:
            sm = s1[n1 > 0]
            lo, hi = cs.cluster_boot_ci(sm, n1[n1 > 0], b=b_boot, seed=seed)
            entry["ci95_cluster_boot"] = [lo, hi]
        if (~keep).any() and keep.any():
            entry["share_removed_complement"] = float(y[~keep].mean())
            d = cs.wcr_t_diff(s1, n1, s0, n0, b=b_wild, seed=seed)
            lo, hi = cs.diff_boot_ci(s1, n1, s0, n0, b=b_boot, seed=seed)
            entry["diff_vs_complement"] = {"diff": d["diff"], "p_wild_webb": d["p"], "ci95_pairs_cluster_boot": [lo, hi],
                                           "interval_contains_0": bool(lo <= 0 <= hi)}
            if controls:
                entry["diff_test_controls"] = diff_controls(commits, keep, repos, col, seed=seed)
        out[name] = entry
    return out


def loo_summary(rows: list[dict]) -> dict:
    return {k: {"min": float(min(v)), "max": float(max(v))} for k, v in rows_to_cols(rows).items()}


def rows_to_cols(rows: list[dict]) -> dict[str, list[float]]:
    cols: dict[str, list[float]] = {}
    for r in rows:
        for k, v in r.items():
            if isinstance(v, float) and np.isfinite(v):
                cols.setdefault(k, []).append(v)
    return cols


def run(tables: Path, b_boot: int, b_wild: int, seed: int) -> dict:
    long_df = pd.read_pickle(tables / "lineage_table.pkl")
    b1 = pd.read_csv(tables / "per_repo_rq1_counts.csv")
    commits = pd.read_csv(tables / "commit_table.csv")
    commits["has_mass_propagation"] = commits["has_mass_propagation"].astype(bool)
    commits["shared"] = commits["shared"].astype(bool)
    lin = long_df.drop_duplicates("lineage_id").set_index("lineage_id").sort_index()
    lin_repo = lin["RepoName"]
    per_measure = {}
    for m in a2.MEASURES:
        pl = a2.per_lineage(a2.lineage_matrices(long_df, m)).set_index("lineage_id").loc[lin.index]
        per_measure[m] = (pl["r"].to_numpy(), pl["informative"].to_numpy())
    regs = regimes(b1, commits)
    res: dict = {"regime_excluded_counts": {k: len(v) for k, v in regs.items()}, "rq2": {}, "rq3": {}}
    for name, excl in regs.items():
        res["rq2"][name] = rq2_regime(long_df, per_measure, lin_repo, excl, b_boot, b_wild, seed)
        res["rq3"][name] = rq3_regime(commits, excl, b_boot, b_wild, seed, controls=True)
        logger.info("%s done: rq2 lineages %d, rq3 commits %d", name, res["rq2"][name]["lineages_kept"],
                    res["rq3"][name]["eligible_commits"])
    # E7: RQ3 only, top-k repositories by number of commits
    ranked = commits["repo"].value_counts()
    res["rq3_E7"] = {}
    for k in (1, 3, 5):
        top = set(ranked.index[:k])
        res["rq3_E7"][f"top{k}"] = {"excluded": sorted(top), "commits_in_excluded": int(ranked.iloc[:k].sum()),
                                    **rq3_regime(commits, top, b_boot, b_wild, seed, controls=True)}
    # E6: leave one repository out, repositories with at least 100 revisions
    big = b1.loc[b1["revisions"] >= 100, "repo"].tolist()
    loo2, loo3 = [], []
    for repo in big:
        r2 = rq2_regime(long_df, per_measure, lin_repo, {repo}, b_boot, b_wild, seed, full=False)
        r3 = rq3_regime(commits, {repo}, 200, 199, seed)
        loo2.append({f"T_{m}": r2[m]["T"]["T"] for m in a2.MEASURES}
                    | {f"pooled_r_{m}": r2[m]["pooled_paper_statistic"]["r"] for m in a2.MEASURES})
        loo3.append({"shared_share": r3["shared"]["share"], "mass_share": r3["mass_propagation"]["share"]})
        res.setdefault("E6_per_repo", {})[repo] = {**loo2[-1], **loo3[-1]}
    res["E6_summary"] = {"n_repositories": len(big), "rq2": loo_summary(loo2), "rq3": loo_summary(loo3)}
    # per-repository commit counts
    res["commits_per_repo"] = commits["repo"].value_counts().to_dict()
    e0 = res["rq3"]["E0"]
    ctl = {"rq3_395_145_72": (e0["eligible_commits"], e0["shared"]["n"], e0["mass_propagation"]["n"]) == (395, 145, 72),
           "rq2_max_abs_pooled_r_below_0.013": max(abs(res["rq2"]["E0"][m]["pooled_paper_statistic"]["r"]) for m in a2.MEASURES) < 0.013}
    res["controls"] = ctl
    return res


def self_test() -> bool:
    ok = True
    rng = np.random.default_rng(3)
    # one repository holds 90% of lineages and carries a position effect; others are null
    rows, lid = [], 0
    for rep, n_lin, effect in (("big/repo", 180, True), ("o/a", 7, False), ("o/b", 7, False), ("o/c", 6, False)):
        for _ in range(n_lin):
            vals = (rng.random(7) < 0.3) * rng.integers(1, 4, 7).astype(float)
            if effect:
                vals[0] = 6.0
            for pos, v in enumerate(vals, 1):
                rows.append((rep, f"rule{lid}", lid, pos, float(v)))
            lid += 1
    df = pd.DataFrame(rows, columns=["RepoName", "RuleName", "lineage_id", "Sequence_Idx", "Abs_Delta_Ns"])
    lin_repo = df.drop_duplicates("lineage_id").set_index("lineage_id")["RepoName"]
    pl = a2.per_lineage(a2.lineage_matrices(df, "Abs_Delta_Ns")).set_index("lineage_id").loc[lin_repo.index]
    pm = {"Abs_Delta_Ns": (pl["r"].to_numpy(), pl["informative"].to_numpy())}
    full = rq2_regime(df, pm, lin_repo, set(), 999, 499, 1)["Abs_Delta_Ns"]["T"]["T"]
    cut = rq2_regime(df, pm, lin_repo, {"big/repo"}, 999, 499, 1)["Abs_Delta_Ns"]["T"]["T"]
    if not (full > 0.3 and abs(cut) < 0.2 and full > cut):
        logger.error("self-test FAIL: excluding the dominant repository must move T toward 0 (%.3f -> %.3f)", full, cut)
        ok = False
    commits = pd.DataFrame({"repo": ["x"] * 40 + ["y"] * 10, "shared": [True] * 30 + [False] * 10 + [False] * 10,
                            "has_mass_propagation": [False] * 50})
    r3 = rq3_regime(commits, {"x"}, 999, 499, 1)
    if r3["eligible_commits"] != 10 or r3["shared"]["share"] != 0.0 or abs(r3["shared"]["share_removed_complement"] - 0.75) > 1e-12:
        logger.error("self-test FAIL: rq3 regime arithmetic %s", r3); ok = False
    if r3["shared"]["diff_vs_complement"]["diff"] >= 0:
        logger.error("self-test FAIL: kept minus removed should be negative"); ok = False
    r3_none = rq3_regime(commits, set(), 99, 99, 1)
    if r3_none["eligible_commits"] != 50 or "diff_vs_complement" in r3_none["shared"]:
        logger.error("self-test FAIL: E0 has no complement"); ok = False
    if ok:
        logger.info("dominant_repository_exclusion self-test PASSED (T %.3f -> %.3f after excluding the dominant repository)", full, cut)
    return ok


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tables-dir", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--regime", default="all", help="kept for the interface; all regimes run")
    p.add_argument("--n-boot", type=int, default=10_000)
    p.add_argument("--n-wild", type=int, default=9_999)
    p.add_argument("--seed", type=int, default=20261217)
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if a.self_test:
        sys.exit(0 if self_test() else 1)
    t0 = time.time()
    res = run(a.tables_dir, a.n_boot, a.n_wild, a.seed)
    res["dedup_index"] = json.loads((a.tables_dir / "dedup_copies_check.json").read_text())["base_copy"]
    res["dedup_key_count"] = json.loads((a.tables_dir / "base_tables_manifest.json").read_text())["dedup_key_count"]
    res["wall_seconds"] = time.time() - t0
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=2, default=float), encoding="utf-8")
    logger.info("controls %s", res["controls"])


if __name__ == "__main__":
    main()
