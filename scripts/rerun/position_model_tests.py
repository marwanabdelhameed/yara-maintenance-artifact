"""Conditional logit and within-lineage tests of lifecycle position.

Also writes position_test_rows.csv, the input of commit_cluster_test.py.

Usage:
  python scripts/rerun/position_model_tests.py --tables-dir outputs/rerun/analysis_tables \
      --labels data/manifests/repository_maintenance_labels.json --out-dir outputs/rerun
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats
from statsmodels.discrete.conditional_models import ConditionalLogit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import position_test_common as cm  # noqa: E402

logger = logging.getLogger("position_test")
Z95 = float(stats.norm.ppf(0.975))


def mixed_rows(d: pd.DataFrame, ycol: str) -> pd.DataFrame:
    grp = d.groupby("lineage")[ycol]
    s, n = grp.transform("sum"), grp.transform("size")
    return d[((s > 0) & (s < n)).to_numpy()]


def fit_cl(d: pd.DataFrame, ycol: str, with_pos2: bool = True) -> dict:
    """Conditional logit stratified by lineage. Model-based (Wald) errors, no clustering."""
    dm = mixed_rows(d, ycol)
    cols = ["is_pos1", "is_pos2"] if with_pos2 else ["is_pos1"]
    out: dict = {"engine": "conditional_logit", "n_mixed_lineages": int(dm["lineage"].nunique()),
                 "n_rows_used": int(len(dm)), "repos_with_mixed": int(dm["repo"].nunique())}
    if dm["lineage"].nunique() < 3 or dm["is_pos1"].sum() == 0:
        out["error"] = "fewer than 3 lineages with a change and a non-change"
        return out
    try:
        res = ConditionalLogit(dm[ycol].to_numpy(), dm[cols].to_numpy(float), groups=dm["lineage"].to_numpy()).fit(disp=False)
    except Exception as exc:  # noqa: BLE001 - record the engine failure, never hide it
        out["error"] = f"{type(exc).__name__}: {exc}"
        return out
    b, se = float(res.params[0]), float(res.bse[0])
    out.update({"coef_pos1": b, "se": se, "or": float(np.exp(b)), "or_ci95": [float(np.exp(b - Z95 * se)), float(np.exp(b + Z95 * se))],
                "p": float(res.pvalues[0])})
    if with_pos2:
        out["coef_pos2"], out["p_pos2"] = float(res.params[1]), float(res.pvalues[1])
    return out


def cl_repo_bootstrap(d: pd.DataFrame, ycol: str, b_boot: int, rng: np.random.Generator) -> dict:
    """Pairs bootstrap of the conditional logit over repositories (percentile interval of the odds ratio)."""
    dm = mixed_rows(d, ycol)
    repos = sorted(dm["repo"].unique())
    if len(repos) < 3:
        return {"engine": "conditional_logit_repo_bootstrap", "error": f"{len(repos)} repositories with mixed lineages"}
    blocks = {r: dm[dm["repo"] == r] for r in repos}
    ors, fail = [], 0
    for _ in range(b_boot):
        pick = rng.choice(len(repos), size=len(repos), replace=True)
        parts = []
        for k, ix in enumerate(pick):
            blk = blocks[repos[ix]]
            parts.append(blk.assign(lineage=blk["lineage"].to_numpy() + (k + 1) * 10_000_000))
        bd = pd.concat(parts)
        try:
            r = ConditionalLogit(bd[ycol].to_numpy(), bd[["is_pos1", "is_pos2"]].to_numpy(float), groups=bd["lineage"].to_numpy()).fit(disp=False)
            ors.append(float(np.exp(r.params[0])))
        except Exception:  # noqa: BLE001 - a degenerate resample is counted, not hidden
            fail += 1
    if len(ors) < b_boot // 2:
        return {"engine": "conditional_logit_repo_bootstrap", "error": f"{fail} of {b_boot} resamples failed"}
    lo, hi = np.percentile(ors, [2.5, 97.5])
    return {"engine": "conditional_logit_repo_bootstrap", "repos": len(repos), "b": b_boot, "failed": fail,
            "or_ci95_percentile": [float(lo), float(hi)], "or_median": float(np.median(ors))}


def within_transform(d: pd.DataFrame, ycol: str) -> tuple[pd.DataFrame, np.ndarray]:
    x = d[["is_pos1", "is_pos2"]].astype(float).copy()
    x["y"] = d[ycol].astype(float)
    dm = x - x.groupby(d["lineage"].to_numpy()).transform("mean")
    return dm, d["lineage"].to_numpy()


def fit_lpm(d: pd.DataFrame, ycol: str, b_wild: int, seed: int) -> list[dict]:
    """Within-lineage linear probability model: coefficient, cluster-robust errors (repo, two-way), wild-cluster p."""
    from wildboottest.wildboottest import wildboottest  # imported late: needs numba
    dm, _ = within_transform(d, ycol)
    ols = sm.OLS(dm["y"].to_numpy(), dm[["is_pos1", "is_pos2"]].to_numpy())
    res = ols.fit()
    out = [{"engine": "lpm_within", "coef_pos1": float(res.params[0]), "n_rows": int(len(d))}]
    repo_codes = pd.factorize(d["repo"])[0]
    com_codes = pd.factorize(d["commit"])[0]
    g_repo = int(len(np.unique(repo_codes)))
    if g_repo >= 2:
        r1 = ols.fit(cov_type="cluster", cov_kwds={"groups": repo_codes})
        out.append({"engine": "lpm_cluster_repo_crv1", "coef_pos1": float(r1.params[0]), "se": float(r1.bse[0]),
                    "p": float(r1.pvalues[0]), "clusters": g_repo})
    try:
        if g_repo >= 2:
            r2 = ols.fit(cov_type="cluster", cov_kwds={"groups": np.column_stack([repo_codes, com_codes])})
            name, clusters = "lpm_cluster_repo_and_commit_twoway", [g_repo, int(len(np.unique(com_codes)))]
        else:  # one repository: only the commit dimension can cluster
            r2 = ols.fit(cov_type="cluster", cov_kwds={"groups": com_codes})
            name, clusters = "lpm_cluster_commit_only", [int(len(np.unique(com_codes)))]
        out.append({"engine": name, "coef_pos1": float(r2.params[0]), "se": float(r2.bse[0]), "p": float(r2.pvalues[0]), "clusters": clusters})
    except Exception as exc:  # noqa: BLE001 - record the engine failure
        out.append({"engine": "lpm_cluster_twoway", "error": f"{type(exc).__name__}: {exc}"})
    # Wild-cluster bootstrap on the rows of lineages that vary (the conditional-logit sample): wildboottest 0.3.2
    # expands the cluster weights to every row (rows x draws), so 385,718 rows at 9,999 draws do not fit in memory.
    inf = mixed_rows(d, ycol)
    inf_codes = pd.factorize(inf["repo"])[0]
    g_inf = int(len(np.unique(inf_codes)))
    if g_inf >= 2 and len(inf) > 20:
        dmi, _ = within_transform(inf, ycol)
        olsi = sm.OLS(dmi["y"].to_numpy(), dmi[["is_pos1", "is_pos2"]].to_numpy())
        ri = olsi.fit(cov_type="cluster", cov_kwds={"groups": inf_codes})
        out.append({"engine": "lpm_informative_cluster_repo_crv1", "coef_pos1": float(ri.params[0]), "se": float(ri.bse[0]),
                    "p": float(ri.pvalues[0]), "clusters": g_inf, "n_rows": int(len(inf))})
        for wt in ("webb", "rademacher"):
            try:
                wb = wildboottest(olsi, B=b_wild, cluster=inf_codes, param="x1", weights_type=wt, seed=seed, show=False, parallel=False)
                row = wb.iloc[0]
                out.append({"engine": f"lpm_informative_wild_cluster_repo_{wt}", "p": float(row["p-value"]), "statistic": float(row["statistic"]),
                            "B": b_wild, "clusters": g_inf})
            except Exception as exc:  # noqa: BLE001
                out.append({"engine": f"lpm_informative_wild_cluster_repo_{wt}", "error": f"{type(exc).__name__}: {exc}"})
    return out


def arm(d: pd.DataFrame, ycol: str, args: argparse.Namespace, seed: int, boot: bool) -> list[dict]:
    res = [fit_cl(d, ycol)]
    if boot:
        res.append(cl_repo_bootstrap(d, ycol, args.b_boot, np.random.default_rng(seed)))
    res.extend(fit_lpm(d, ycol, args.b_wild, seed))
    return res


def run_arms(df: pd.DataFrame, args: argparse.Namespace, res: dict, path: Path) -> list[dict]:
    """Fit every arm of the requested datasets and measures; the dump after each population keeps finished work."""
    rows: list[dict] = []
    res["arms"] = rows
    for kind in args.kinds:
        for m in args.measures:
            ycol = f"y_{m}_{kind}"
            for pop in cm.POPULATIONS:
                t0 = time.time()
                d = df[cm.members(df, pop)]
                boot = kind == "real" and pop in ("pooled", "program_generated", "hand_maintained_excl_infection_scanner")
                for r in arm(d, ycol, args, cm.SEED, boot):
                    rows.append({"dataset": kind, "measure": m, "population": pop, "repos": int(d["repo"].nunique()),
                                 "lineages": int(d["lineage"].nunique()), **r})
                logger.info("%s %s %s done in %.0fs", kind, m, pop, time.time() - t0)
                cm.dump(path, res)
            if kind == "real":
                for repo in cm.informative_repos(df, ycol):
                    d = df[df["repo"] != repo]
                    for r in arm(d, ycol, args, cm.SEED, boot=False):
                        rows.append({"dataset": "real", "measure": m, "population": f"loro_without:{repo}",
                                     "repos": int(d["repo"].nunique()), "lineages": int(d["lineage"].nunique()), **r})
                    logger.info("LORO %s without %s done", m, repo)
                    cm.dump(path, res)
    return rows


def repro_control(df: pd.DataFrame) -> dict:
    """The conditional logit with position 1 only ( no position-2 term): odds ratios 4.44 (V) and 5.22 (M)."""
    out: dict = {}
    for m, want in (("Abs_Delta_V", 4.44), ("Abs_Delta_M", 5.22)):
        r = fit_cl(df, f"y_{m}_real", with_pos2=False)
        out[m] = {**r, "expected_or": want, "reproduced": bool(abs(r.get("or", 0) - want) < 0.005)}
    out["ok"] = all(out[m]["reproduced"] for m in cm.MEASURES)
    return out


def planted_expectation(df: pd.DataFrame) -> dict:
    """True values the planted data carry: conditional-logit beta and the expected within-lineage LPM coefficient."""
    out: dict = {"true_beta": cm.PLANTED_BETA, "true_or": float(np.exp(cm.PLANTED_BETA))}
    for m in cm.MEASURES:
        out[m] = {pop: cm.expected_lpm_coef(df, df[f"diff_{m}"].to_numpy(), cm.members(df, pop)) for pop in cm.POPULATIONS}
    return out


def replicate_controls(df: pd.DataFrame, n_null: int, n_planted: int) -> dict:
    """Repeated pooled controls: null rejection rate of the conditional logit, planted recovery and coverage."""
    out: dict = {}
    lin = df["lineage"].to_numpy()
    pos1 = df["is_pos1"].to_numpy()
    for m in cm.MEASURES:
        y = df[f"y_{m}_real"].to_numpy()
        rng = np.random.default_rng(cm.SEED + 1)
        rej, p_null = 0, []
        for _ in range(n_null):
            d = df.assign(y=cm.permute_within(y, lin, rng))
            r = fit_cl(d, "y")
            p_null.append(r.get("p", np.nan))
            rej += int(r.get("p", 1.0) < 0.05)
        ors, cover, rejp = [], 0, 0
        for _ in range(n_planted):
            yp, _ = cm.plant(y, lin, pos1, cm.PLANTED_BETA, rng)
            r = fit_cl(df.assign(y=yp), "y")
            ors.append(r["or"])
            lo, hi = r["or_ci95"]
            cover += int(lo <= np.exp(cm.PLANTED_BETA) <= hi)
            rejp += int(r["p"] < 0.05)
        out[m] = {"null_reps": n_null, "null_reject_rate_0.05": rej / n_null, "null_p_mean": float(np.nanmean(p_null)),
                  "planted_reps": n_planted, "planted_or_mean": float(np.mean(ors)), "planted_or_min": float(np.min(ors)),
                  "planted_or_max": float(np.max(ors)), "true_or": float(np.exp(cm.PLANTED_BETA)),
                  "planted_ci_coverage": cover / n_planted, "planted_reject_rate": rejp / n_planted}
    return out


def wild_controls(df: pd.DataFrame, n_null: int, n_planted: int, b_wild: int) -> dict:
    """Repeated pooled controls of the cluster-robust arms on the rows of lineages that vary: null (within-lineage
    permutation) rejection rates and planted-effect detection rates of CRV1, wild Webb and wild Rademacher."""
    from wildboottest.wildboottest import wildboottest
    out: dict = {}
    lin = df["lineage"].to_numpy()
    pos1 = df["is_pos1"].to_numpy()
    for m in cm.MEASURES:
        y = df[f"y_{m}_real"].to_numpy()
        rng = np.random.default_rng(cm.SEED + 2)

        def one(yv: np.ndarray, seed: int) -> dict:
            d = df.assign(y=yv)
            inf = mixed_rows(d, "y")
            codes = pd.factorize(inf["repo"])[0]
            dm, _ = within_transform(inf, "y")
            ols = sm.OLS(dm["y"].to_numpy(), dm[["is_pos1", "is_pos2"]].to_numpy())
            res = {"crv1": float(ols.fit(cov_type="cluster", cov_kwds={"groups": codes}).pvalues[0])}
            for wt in ("webb", "rademacher"):
                res[wt] = float(wildboottest(ols, B=b_wild, cluster=codes, param="x1", weights_type=wt, seed=seed, show=False, parallel=False).iloc[0]["p-value"])
            return res

        nul = [one(cm.permute_within(y, lin, rng), i) for i in range(n_null)]
        pla = [one(cm.plant(y, lin, pos1, cm.PLANTED_BETA, rng)[0], i) for i in range(n_planted)]
        out[m] = {"null_reps": n_null, "planted_reps": n_planted, "B": b_wild,
                  **{f"null_reject_rate_0.05_{k}": float(np.mean([r[k] < 0.05 for r in nul])) for k in ("crv1", "webb", "rademacher")},
                  **{f"planted_reject_rate_0.05_{k}": float(np.mean([r[k] < 0.05 for r in pla])) for k in ("crv1", "webb", "rademacher")}}
    return out


def self_test() -> bool:
    """Synthetic corpus with 12 repositories and a known effect: the engines must recover it and keep the null."""
    rng = np.random.default_rng(1)
    rows = []
    lid = 0
    for repo in range(12):
        for _ in range(60):
            n = 8
            a = rng.normal(-2.5, 1.0)
            for pos in range(1, n + 1):
                y = int(rng.random() < cm.expit(a + (1.6 if pos == 1 else 0.0)))
                rows.append((f"r{repo}", f"r{repo}:c{lid}_{pos}", lid, pos, y))
            lid += 1
    d = pd.DataFrame(rows, columns=["repo", "commit", "lineage", "pos", "y"])
    d["is_pos1"] = (d["pos"] == 1).astype(int)
    d["is_pos2"] = (d["pos"] == 2).astype(int)
    d["ynull"] = cm.permute_within(d["y"].to_numpy(), d["lineage"].to_numpy(), rng)
    ok = True
    r = fit_cl(d, "y")
    if not (r["or_ci95"][0] < np.exp(1.6) < r["or_ci95"][1] and r["p"] < 1e-6):
        logger.error("self-test FAIL planted recovery %s", r); ok = False
    if fit_cl(d, "ynull")["p"] < 0.001:
        logger.error("self-test FAIL null rejected"); ok = False
    lp = fit_lpm(d, "y", 999, 1)
    wb = next(x for x in lp if x["engine"] == "lpm_informative_wild_cluster_repo_webb")
    if "p" not in wb or wb["p"] > 0.05:
        logger.error("self-test FAIL wild p on planted %s", wb); ok = False
    wn = next(x for x in fit_lpm(d.assign(y=d["ynull"]), "y", 999, 1) if x["engine"] == "lpm_informative_wild_cluster_repo_webb")
    if "p" not in wn or wn["p"] < 0.01:
        logger.error("self-test FAIL wild p on null %s", wn); ok = False
    one = d[d["repo"] == "r0"]
    names = [x["engine"] for x in fit_lpm(one, "y", 99, 1)]
    if "lpm_cluster_commit_only" not in names or any("error" in x for x in fit_lpm(one, "y", 99, 1) if x["engine"] == "lpm_cluster_commit_only"):
        logger.error("self-test FAIL one-repository population %s", names); ok = False
    print("position_model_tests self-test", "PASSED" if ok else "FAILED")
    return ok


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tables-dir", type=Path)
    ap.add_argument("--labels", type=Path)
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--b-wild", type=int, default=9999)
    ap.add_argument("--b-boot", type=int, default=499)
    ap.add_argument("--n-null", type=int, default=100)
    ap.add_argument("--n-planted", type=int, default=20)
    ap.add_argument("--kinds", nargs="*", default=["real", "null", "planted"])
    ap.add_argument("--measures", nargs="*", default=list(cm.MEASURES))
    ap.add_argument("--out-name", default="position_model_tests.json")
    ap.add_argument("--no-controls", action="store_true", help="skip the repeated pooled controls (run them separately)")
    ap.add_argument("--controls-only", action="store_true")
    ap.add_argument("--wild-controls-only", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if args.self_test:
        return 0 if self_test() else 1
    df = cm.load_rows(args.tables_dir, args.labels)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    pc = cm.positive_control(df)
    logger.info("positive control counts %s", pc)
    if not pc["ok"]:
        logger.error("premise false (lineage table counts differ); stop"); cm.dump(args.out_dir / "position_model_tests.json", {"positive_control": pc}); return 2
    out_json = args.out_dir / args.out_name
    csv = args.out_dir / "position_test_rows.csv"
    if not csv.exists():
        df.drop(columns=[c for c in df.columns if c.startswith("diff_")]).to_csv(csv, index=False)
    rc = repro_control(df)
    logger.info("reproduction %s", rc)
    res = {"positive_control": pc, "reproduction_control": rc, "args": {k: str(v) for k, v in vars(args).items()}}
    if args.wild_controls_only:
        res["wild_controls"] = wild_controls(df, 200, 40, 999)
        cm.dump(out_json, res)
        return 0
    if not args.no_controls:
        res["planted_expectation"] = planted_expectation(df)
        cm.dump(out_json, res)
        res["replicate_controls"] = replicate_controls(df, args.n_null, args.n_planted)
        cm.dump(out_json, res)
    if not args.controls_only:
        res["arms"] = run_arms(df, args, res, out_json)
        cm.dump(out_json, res)
    return 0 if rc["ok"] else 3


if __name__ == "__main__":
    sys.exit(main())
