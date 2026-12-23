"""Test of lifecycle position (first revision against later ones) that respects dependence.

Per lineage (repository, rule) with k >= 6 revisions, r_i = mean over j >= 2 of sign(x_1 - x_j).
T is the mean of r_i. The p-value is a wild-cluster restricted bootstrap-t by repository. The output
also holds the share of first and of later revisions that change each measure.

Usage:
  python scripts/rerun/lineage_position_test.py --tables-dir outputs/rerun/analysis_tables \
      --out outputs/rerun/lineage_position_test.json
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
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cluster_statistics as cs  # noqa: E402

logger = logging.getLogger("lineage_position_test")
MEASURES = ("Abs_Delta_V", "Abs_Delta_Ns", "Abs_Delta_M", "Abs_Delta_RDA")
BOUNDARIES = {"vargha_delaney_0.12": 0.12, "cohen_style_0.10": 0.10, "paper_0.013": 0.013}
GROUPS = ("all", "aggregator", "program_generated", "hand_maintained",
          "hand_maintained_excl_infection_scanner", "below_threshold")
INFECTION_SCANNER = "cPanelPeter/infection_scanner"


def lineage_matrices(long_df: pd.DataFrame, measure: str) -> list[dict]:
    """Group lineages by length k. Returns one dict per k with ids and an (n, k) matrix."""
    df = long_df.sort_values(["lineage_id", "Sequence_Idx"], kind="stable")
    ids = df["lineage_id"].to_numpy()
    vals = df[measure].to_numpy(dtype=float)
    starts = np.flatnonzero(np.r_[True, ids[1:] != ids[:-1]])
    ks = np.diff(np.r_[starts, len(ids)])
    out = []
    for k in np.unique(ks):
        sel = starts[ks == k]
        mat = vals[sel[:, None] + np.arange(k)[None, :]]
        out.append({"k": int(k), "lineage_ids": ids[sel], "X": mat})
    return out


def r_of(x: np.ndarray) -> np.ndarray:
    """r_i for each row of x: mean sign(x_1 - x_j), j >= 2."""
    return np.sign(x[:, [0]] - x[:, 1:]).mean(axis=1)


def per_lineage(blocks: list[dict]) -> pd.DataFrame:
    parts = []
    for b in blocks:
        x = b["X"]
        parts.append(pd.DataFrame({
            "lineage_id": b["lineage_ids"], "k": b["k"], "r": r_of(x),
            "informative": x.max(axis=1) > x.min(axis=1),
            "d_early_minus_mean_later": x[:, 0] - x[:, 1:].mean(axis=1)}))
    return pd.concat(parts, ignore_index=True)


def cluster_arrays(r: np.ndarray, repo_codes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n_rep = repo_codes.max() + 1 if len(repo_codes) else 0
    sums = np.bincount(repo_codes, weights=r, minlength=n_rep)
    sizes = np.bincount(repo_codes, minlength=n_rep).astype(float)
    keep = sizes > 0
    return sums[keep], sizes[keep]


def analyse_T(r: np.ndarray, repo_codes: np.ndarray, informative: np.ndarray, b_boot: int = 10000,
              b_wild: int = 9999, seed: int = 0) -> dict:
    """Primary statistics for one set of lineages."""
    out: dict = {"n_lineages": int(len(r)), "n_informative": int(informative.sum()),
                 "n_all_tied": int((~informative).sum())}
    if len(r) == 0:
        return out
    sums, sizes = cluster_arrays(r, repo_codes)
    w = cs.wcr_t_mean(sums, sizes, b=b_wild, seed=seed, kind="webb")
    wr = cs.wcr_t_mean(sums, sizes, b=b_wild, seed=seed + 1, kind="rademacher")
    lo, hi = cs.cluster_boot_ci(sums, sizes, b=b_boot, seed=seed)
    out.update(T=w["mean"], se_cluster=w["se"], t=w["t"], p_wild_webb=w["p"], p_wild_rademacher=wr["p"],
               ci95_cluster_boot=[lo, hi], n_clusters=w["n_clusters"],
               effective_clusters=w["effective_clusters"],
               boundary_verdicts=cs.boundary_verdict(w["mean"], lo, hi, BOUNDARIES) if np.isfinite(lo) else None)
    inf = informative
    if inf.any():
        s2, z2 = cluster_arrays(r[inf], repo_codes[inf])
        lo2, hi2 = cs.cluster_boot_ci(s2, z2, b=b_boot, seed=seed)
        out["T_informative_only"] = {"T": float(r[inf].mean()), "ci95_cluster_boot": [lo2, hi2],
                                     "n_clusters": int(len(s2))}
    # repository-equal weights: T_g per repository, Wilcoxon signed-rank across repositories
    tg = sums / sizes
    inf_s, inf_z = cluster_arrays(r[inf], repo_codes[inf]) if inf.any() else (np.array([]), np.array([]))
    n_nonzero = int(np.sum(tg != 0))
    wil = None
    if n_nonzero >= 6:
        res = stats.wilcoxon(tg[tg != 0])
        wil = {"statistic": float(res.statistic), "p": float(res.pvalue)}
    out["repo_equal_weight"] = {"n_repos": int(len(tg)), "n_repos_Tg_zero": int(np.sum(tg == 0)),
                                "n_repos_with_informative_lineage": int(len(inf_s)),
                                "mean_Tg": float(tg.mean()), "median_Tg": float(np.median(tg)),
                                "wilcoxon_signed_rank_nonzero_Tg": wil}
    return out


def pooled_r(long_df: pd.DataFrame, measure: str) -> dict:
    early = long_df.loc[long_df["Sequence_Idx"] == 1, measure]
    mature = long_df.loc[long_df["Sequence_Idx"] > 1, measure]
    if len(early) == 0 or len(mature) == 0:
        return {"r": float("nan"), "n_early": len(early), "n_mature": len(mature)}
    u, p = stats.mannwhitneyu(early, mature, alternative="two-sided")
    return {"r": float(2.0 * u / (len(early) * len(mature)) - 1.0), "p_raw": float(p),
            "p_bonferroni4": float(min(4 * p, 1.0)), "n_early": int(len(early)), "n_mature": int(len(mature))}


def s1_signed_rank(d: np.ndarray) -> dict:
    """Diagnostic S1: Wilcoxon signed-rank on early minus mean of later, zeros split."""
    if len(d) < 6 or not np.any(d != 0):
        return {"p": float("nan"), "n": int(len(d))}
    res = stats.wilcoxon(d, zero_method="zsplit")
    return {"p": float(res.pvalue), "n": int(len(d)), "n_zero_diff": int(np.sum(d == 0))}


def permutation_diagnostic(blocks: list[dict], t_obs: float, b: int = 100_000, seed: int = 0) -> dict:
    """Designated-element Monte Carlo: pick one position per lineage uniformly, compute T.
    Diagnostic of exchangeability only; it treats lineages as independent."""
    rng = np.random.default_rng(seed)
    pieces = []
    for blk in blocks:
        x = blk["X"]
        s = np.sign(x[:, :, None] - x[:, None, :]).sum(axis=2) / (blk["k"] - 1)  # (n, k)
        pieces.append(s)
    n_total = sum(p.shape[0] for p in pieces)
    t_draws = np.empty(b)
    chunk = 2000
    for lo in range(0, b, chunk):
        m = min(chunk, b - lo)
        acc = np.zeros(m)
        for s in pieces:
            d = rng.integers(0, s.shape[1], size=(m, s.shape[0]))
            acc += s[np.arange(s.shape[0])[None, :], d].sum(axis=1)
        t_draws[lo:lo + m] = acc / n_total
    count = int(np.sum(np.abs(t_draws) >= abs(t_obs) - 1e-15))
    return {"p_mc": (1 + count) / (1 + b), "b": b, "draw_sd": float(t_draws.std())}


def shuffle_blocks(blocks: list[dict], rng: np.random.Generator) -> list[dict]:
    out = []
    for b in blocks:
        order = np.argsort(rng.random(b["X"].shape), axis=1)
        out.append({**b, "X": np.take_along_axis(b["X"], order, axis=1)})
    return out


def boost_blocks(blocks: list[dict], rng: np.random.Generator, frac: float = 0.5) -> list[dict]:
    """Power control: in a random fraction of lineages move the largest value to position 1."""
    out = []
    for b in blocks:
        x = b["X"].copy()
        pick = rng.random(x.shape[0]) < frac
        am = x.argmax(axis=1)
        rows = np.flatnonzero(pick)
        first = x[rows, 0].copy()
        x[rows, 0] = x[rows, am[rows]]
        x[rows, am[rows]] = first
        out.append({**b, "X": x})
    return out


def test_on_blocks(blocks: list[dict], repo_of_lineage: pd.Series, b_wild: int, seed: int) -> dict:
    df = per_lineage(blocks)
    codes = repo_of_lineage.loc[df["lineage_id"]].to_numpy()
    sums, sizes = cluster_arrays(df["r"].to_numpy(), codes)
    w = cs.wcr_t_mean(sums, sizes, b=b_wild, seed=seed)
    s1 = s1_signed_rank(df["d_early_minus_mean_later"].to_numpy())
    return {"T": w["mean"], "p_primary": w["p"], "p_S1": s1["p"]}


def controls(blocks: list[dict], repo_codes: pd.Series, n_perm: int, b_wild: int, seed: int) -> dict:
    rng = np.random.default_rng(seed)
    nulls = [test_on_blocks(shuffle_blocks(blocks, rng), repo_codes, b_wild, seed + i) for i in range(n_perm)]
    ndf = pd.DataFrame(nulls)
    pw = [test_on_blocks(boost_blocks(blocks, rng), repo_codes, b_wild, seed + 10_000 + i) for i in range(5)]
    pdf = pd.DataFrame(pw)
    pf = [test_on_blocks(boost_blocks(blocks, rng, 1.0), repo_codes, b_wild, seed + 20_000 + i) for i in range(5)]
    pfdf = pd.DataFrame(pf)
    return {"null_n_perm": n_perm, "null_reject_rate_primary_0.05": float((ndf["p_primary"] < 0.05).mean()),
            "null_reject_rate_S1_0.05": float((ndf["p_S1"] < 0.05).mean()),
            "null_mean_T": float(ndf["T"].mean()),
            "power_boost_T_mean": float(pdf["T"].mean()), "power_boost_reject_rate_primary": float((pdf["p_primary"] < 0.05).mean()),
            "power_fullboost_T_mean": float(pfdf["T"].mean()),
            "power_fullboost_reject_rate_primary": float((pfdf["p_primary"] < 0.05).mean()),
            "power_fullboost_p_mean": float(pfdf["p_primary"].mean())}


def secondary_models(long_df: pd.DataFrame, measure: str = "Abs_Delta_Ns", repo_col: str = "RepoName") -> dict:
    """S2 conditional logit with lineage fixed effects; S3 GEE (repository clusters)."""
    import statsmodels.api as sm
    from statsmodels.discrete.conditional_models import ConditionalLogit
    out: dict = {}
    d = long_df[[repo_col, "lineage_id", "Sequence_Idx", measure]].copy()
    d["any_change"] = (d[measure] > 0).astype(int)
    d["is_pos1"] = (d["Sequence_Idx"] == 1).astype(float)
    mixed = d.groupby("lineage_id")["any_change"].transform(lambda s: 0 < s.sum() < len(s))
    dm = d[mixed]
    out["any_change_outcome"] = f"{measure} > 0"
    out["n_rows"] = int(len(d))
    out["rate_change_position1"] = float(d.loc[d["is_pos1"] == 1, "any_change"].mean())
    out["rate_change_later_positions"] = float(d.loc[d["is_pos1"] == 0, "any_change"].mean())
    try:
        res = ConditionalLogit(dm["any_change"].to_numpy(), dm[["is_pos1"]].to_numpy(), groups=dm["lineage_id"].to_numpy()).fit(disp=False)
        out["S2_conditional_logit"] = {"n_mixed_lineages": int(dm["lineage_id"].nunique()), "n_rows": int(len(dm)),
                                       "coef_is_pos1": float(res.params[0]), "se": float(res.bse[0]), "p": float(res.pvalues[0])}
    except Exception as exc:  # noqa: BLE001 - report the engine failure, never hide it
        out["S2_conditional_logit"] = {"error": f"{type(exc).__name__}: {exc}"}
    codes = pd.factorize(d[repo_col])[0]
    x = sm.add_constant(d[["is_pos1"]])
    for name, cov in (("S3_gee_exchangeable", sm.cov_struct.Exchangeable()), ("S3_gee_independence_robust", sm.cov_struct.Independence())):
        try:
            res = sm.GEE(d["any_change"], x, groups=codes, family=sm.families.Binomial(), cov_struct=cov).fit()
            out[name] = {"coef_is_pos1": float(res.params["is_pos1"]), "se_robust": float(res.bse["is_pos1"]),
                         "p": float(res.pvalues["is_pos1"]), "n_clusters": int(len(np.unique(codes))),
                         "converged": bool(getattr(res, "converged", True)),
                         "usable": bool(abs(res.params["is_pos1"]) < 20 and res.bse["is_pos1"] > 0)}
        except Exception as exc:  # noqa: BLE001
            out[name] = {"error": f"{type(exc).__name__}: {exc}"}
    return out


def repo_group_map(tables_dir: Path) -> dict[str, str]:
    b1 = pd.read_csv(tables_dir / "per_repo_rq1_counts.csv")
    return dict(zip(b1["repo"], b1["group"]))


def self_test() -> bool:
    ok = True
    rng = np.random.default_rng(0)
    # Synthetic: 300 lineages of k=6 in 30 repos, values mostly zero; null (iid positions).
    rows = []
    lid = 0
    for rep in range(30):
        for _ in range(10):
            vals = (rng.random(6) < 0.1) * rng.integers(1, 4, 6)
            for pos, v in enumerate(vals, 1):
                rows.append((f"r{rep}", lid, pos, float(v)))
            lid += 1
    df = pd.DataFrame(rows, columns=["RepoName", "lineage_id", "Sequence_Idx", "Abs_Delta_Ns"])
    blocks = lineage_matrices(df, "Abs_Delta_Ns")
    # exact antisymmetry control: T over all permutations of one lineage is zero
    x = np.array([[3.0, 0, 0, 1, 0, 2]])
    import itertools
    rs = [r_of(x[:, list(p)])[0] for p in itertools.permutations(range(6))]
    if abs(np.mean(rs)) > 1e-12:
        logger.error("self-test FAIL: mean r over all orderings is %.3g, not 0", np.mean(rs)); ok = False
    # tie handling: all-equal lineage gives r = 0
    if r_of(np.ones((1, 6)))[0] != 0.0:
        logger.error("self-test FAIL: all-tied lineage must give r = 0"); ok = False
    # known direction: early larger than all later -> r = +1
    if r_of(np.array([[5.0, 1, 1, 1, 1, 1]]))[0] != 1.0:
        logger.error("self-test FAIL: early-largest lineage must give r = +1"); ok = False
    codes = pd.Series(pd.factorize(df.drop_duplicates("lineage_id")["RepoName"])[0],
                      index=df.drop_duplicates("lineage_id")["lineage_id"].to_numpy())
    res = controls(blocks, codes, n_perm=40, b_wild=199, seed=1)
    if res["null_reject_rate_primary_0.05"] > 0.2:
        logger.error("self-test FAIL: primary test over-rejects under the null (%s)", res); ok = False
    if res["power_boost_reject_rate_primary"] < 0.6:
        logger.error("self-test FAIL: primary test lacks power on the boosted data (%s)", res); ok = False
    if ok:
        logger.info("lineage_position_test self-test PASSED %s", res)
    return ok


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tables-dir", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--measures", nargs="*", default=list(MEASURES))
    p.add_argument("--n-perm", type=int, default=100_000)
    p.add_argument("--n-null", type=int, default=200)
    p.add_argument("--n-boot", type=int, default=10_000)
    p.add_argument("--n-wild", type=int, default=9_999)
    p.add_argument("--seed", type=int, default=20261217)
    p.add_argument("--skip-secondary", action="store_true")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if a.self_test:
        sys.exit(0 if self_test() else 1)
    t0 = time.time()
    long_df = pd.read_pickle(a.tables_dir / "lineage_table.pkl")
    gmap = repo_group_map(a.tables_dir)
    lin = long_df.drop_duplicates("lineage_id").set_index("lineage_id")
    repo_code = pd.Series(pd.factorize(lin["RepoName"])[0], index=lin.index)
    group = lin["RepoName"].map(gmap).fillna("below_threshold")
    is_scanner = lin["RepoName"] == INFECTION_SCANNER
    masks = {"all": np.ones(len(lin), bool), **{g: (group == g).to_numpy() for g in GROUPS[1:4]},
             "hand_maintained_excl_infection_scanner": ((group == "hand_maintained") & ~is_scanner).to_numpy(),
             "below_threshold": (group == "below_threshold").to_numpy()}
    results: dict = {"lineages_total": int(len(lin)), "rows": int(len(long_df)),
                     "dedup_index": json.loads((a.tables_dir / "dedup_copies_check.json").read_text())["base_copy"],
                     "dedup_key_count": json.loads((a.tables_dir / "base_tables_manifest.json").read_text())["dedup_key_count"],
                     "measures": {}}
    for m in a.measures:
        blocks = lineage_matrices(long_df, m)
        pl = per_lineage(blocks).set_index("lineage_id").loc[lin.index]
        r = pl["r"].to_numpy()
        inf = pl["informative"].to_numpy()
        rc = repo_code.to_numpy()
        entry = {"pooled_paper_statistic": pooled_r(long_df, m), "groups": {}}
        for g, mk in masks.items():
            entry["groups"][g] = analyse_T(r[mk], rc[mk], inf[mk], a.n_boot, a.n_wild, a.seed)
            sub = long_df[long_df["lineage_id"].isin(lin.index[mk])]
            entry["groups"][g]["pooled_paper_statistic"] = pooled_r(sub, m)
        t_all = entry["groups"]["all"]["T"]
        entry["groups"]["all"]["p_bonferroni4_wild_webb"] = min(4 * entry["groups"]["all"]["p_wild_webb"], 1.0)
        entry["S1_signed_rank_zsplit"] = s1_signed_rank(pl["d_early_minus_mean_later"].to_numpy())
        entry["permutation_diagnostic"] = permutation_diagnostic(blocks, t_all, a.n_perm, a.seed)
        entry["controls"] = controls(blocks, repo_code, a.n_null, 399, a.seed)
        results["measures"][m] = entry
        logger.info("%s: T=%.5f CI=%s p_wild=%.4f pooled r=%.4f null-reject primary %.3f S1 %.3f", m, t_all,
                    entry["groups"]["all"]["ci95_cluster_boot"], entry["groups"]["all"]["p_wild_webb"],
                    entry["pooled_paper_statistic"]["r"], entry["controls"]["null_reject_rate_primary_0.05"],
                    entry["controls"]["null_reject_rate_S1_0.05"])
    if not a.skip_secondary:
        results["secondary"] = {m: secondary_models(long_df, m) for m in a.measures}
    results["wall_seconds"] = time.time() - t0
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(results, indent=2, default=float), encoding="utf-8")
    logger.info("wrote %s", a.out)


if __name__ == "__main__":
    main()
