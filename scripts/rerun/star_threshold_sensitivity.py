"""Do the RQ1, RQ2 and RQ3 results hold above the three-star filter?

For each threshold k, keeps the repositories with at least k stars and recomputes each statistic from
the shared tables, with repository-cluster intervals and tests. Star counts come from
fetch_star_counts.py and are the counts of the day of the query.

Usage:
  python scripts/rerun/star_threshold_sensitivity.py --tables-dir outputs/rerun/analysis_tables \
      --stars-dir outputs/rerun --classification data/manifests/repository_classification.csv \
      --dedup-index data/processed/rule_revision_index_dedup.jsonl --earlier-dir outputs/rerun \
      --out outputs/rerun/star_threshold_sensitivity.json
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import zlib
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cluster_statistics as cs  # noqa: E402

logger = logging.getLogger("star_sensitivity")
MEASURES = ("Abs_Delta_V", "Abs_Delta_Ns", "Abs_Delta_M", "Abs_Delta_RDA")
NON_LOGIC = ("metadata_only", "cosmetic_only")
CATS = ("metadata_only", "cosmetic_only", "condition_only", "strings_only", "strings_and_condition")
CUTOFFS = {"recon_0209": "2026-02-09T00:00:00Z", "recon_0210": "2026-02-10T18:05:27Z"}
SOURCES = ("query", *CUTOFFS)
ARMS = ("unknown_dropped", "unknown_kept")
GRID_A = (5, 10, 25, 50)
QUANTILES = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
PLANT = 0.10
EXPECT = {"revisions": 804_476, "nonlogic_pct": 72.5, "commits": (395, 145, 72), "lineages": 15_729,
          "pooled_below": 0.013, "dedup_commits": 2_397}


def movement_bound(p: float, d: float, n: float, kind: str = "share") -> float:
    """Most that a ratio of sums can move when D of N units are removed.

    Share in [0,1] with count a = pN: the new share lies in [(a-D)/(N-D), a/(N-D)], so it moves at
    most max(p, 1-p) * D / (N-D). Mean of values in [-1,1] (RQ2 statistic T): it lies in
    [(NT-D)/(N-D), (NT+D)/(N-D)], so it moves at most (1+|T|) * D / (N-D)."""
    if d >= n:
        return float("nan")
    scale = max(p, 1 - p) if kind == "share" else 1 + abs(p)
    return float(scale * d / (n - d))


def paired_ci(s: np.ndarray, n: np.ndarray, keep: np.ndarray, b: int, seed: int) -> tuple[float, float]:
    """95% percentile interval of (kept value - paper value), resampling clusters once for both."""
    g = len(s)
    if g < 2 or not keep.any():
        return float("nan"), float("nan")
    idx = np.random.default_rng(seed).integers(0, g, size=(b, g))
    ks, kn = np.where(keep, s, 0.0), np.where(keep, n, 0.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        est = ks[idx].sum(1) / kn[idx].sum(1) - s[idx].sum(1) / n[idx].sum(1)
    est = est[np.isfinite(est)]
    return (float(np.quantile(est, 0.025)), float(np.quantile(est, 0.975))) if len(est) else (float("nan"),) * 2


def power_controls(s: np.ndarray, n: np.ndarray, keep: np.ndarray, reps: int, b: int, seed: int) -> dict:
    """Null and planted rates of the wild test on the real layout of sizes and kept flags.
    Cluster means are permuted across clusters (heterogeneity and dominance kept); the planted arm
    adds +0.10 to the mean of every kept cluster."""
    if keep.all() or not keep.any():
        return {}
    mu = s / n
    rng = np.random.default_rng(seed)
    pn, pp = [], []
    for i in range(reps):
        m = rng.permutation(mu)
        for out, shift in ((pn, 0.0), (pp, PLANT)):
            mm = m + shift * keep
            ss = mm * n
            out.append(cs.wcr_t_diff(ss * keep, n * keep, ss * ~keep, n * ~keep, b=b, seed=seed + i)["p"])
    return {"null_reject_0.05": float(np.mean(np.array(pn) < 0.05)),
            "planted_0.10_reject_0.05": float(np.mean(np.array(pp) < 0.05)), "reps": reps}


def family_row(s: np.ndarray, n: np.ndarray, keep: np.ndarray, kind: str, b_boot: int, b_wild: int,
               seed: int, reps: int) -> dict:
    """All statistics of one claim for one kept set. Arrays hold one entry per cluster with n > 0."""
    n_tot, d = float(n.sum()), float(n[~keep].sum())
    paper = float(s.sum() / n_tot)
    row: dict = {"N": n_tot, "D": d, "paper_value": paper, "kept_clusters": int(keep.sum()),
                 "removed_clusters": int((~keep).sum()),
                 "effective_clusters_kept": cs.effective_clusters(n[keep]) if keep.any() else 0.0}
    if not keep.any():
        return {**row, "value": None, "verdict": "empty kept set"}
    val = float(s[keep].sum() / n[keep].sum())
    row.update(value=val, diff=val - paper, movement_bound=movement_bound(paper, d, n_tot, kind))
    lo, hi = cs.cluster_boot_ci(s[keep], n[keep], b=b_boot, seed=seed)
    row["value_ci95_cluster_boot"] = [lo, hi]
    if keep.all():
        return {**row, "verdict": "same set as the paper corpus"}
    plo, phi = paired_ci(s, n, keep, b_boot, seed)
    w = cs.wcr_t_diff(s * keep, n * keep, s * ~keep, n * ~keep, b=b_wild, seed=seed)
    row.update(diff_ci95_paired_boot=[plo, phi], p_wild_webb=w["p"])
    if not (np.isfinite(plo) and np.isfinite(w["p"])):
        return {**row, "verdict": "undetermined"}
    ci_has0, p_ok = plo <= 0 <= phi, w["p"] >= 0.05
    row["verdict"] = "holds" if ci_has0 and p_ok else ("moves" if not ci_has0 and not p_ok else "tests disagree")
    row["controls"] = power_controls(s, n, keep, reps, 299, seed)
    return row


class Tables:
    """Cluster arrays for every claim, one entry per data repository."""

    def __init__(self, tdir: Path, commits_per_repo: dict[str, int] | None):
        b1 = pd.read_csv(tdir / "per_repo_rq1_counts.csv")
        cm = pd.read_csv(tdir / "commit_table.csv")
        long_df = pd.read_pickle(tdir / "lineage_table.pkl")
        cm["shared"], cm["has_mass_propagation"] = cm["shared"].astype(bool), cm["has_mass_propagation"].astype(bool)
        lin = long_df.drop_duplicates("lineage_id").set_index("lineage_id").sort_index()
        self.long_df = long_df
        self.repos = sorted(set(b1["repo"]) | set(cm["repo"]) | set(lin["RepoName"]))
        self.b1 = b1.set_index("repo").reindex(self.repos).fillna(0)
        self.commit_repo = cm["repo"]
        ix = {r: i for i, r in enumerate(self.repos)}
        self.lin_repo = lin["RepoName"].map(ix).to_numpy()
        self.cm_repo = cm["repo"].map(ix).to_numpy()
        self.commits_per_repo = np.array([(commits_per_repo or {}).get(r, 0) for r in self.repos], dtype=float)
        g = len(self.repos)
        nl = self.b1[list(NON_LOGIC)].sum(axis=1).to_numpy()
        rev = self.b1["revisions"].to_numpy()
        self.families: dict[str, tuple[np.ndarray, np.ndarray, str]] = {
            "rq1_revision_weighted_nonlogic": (nl, rev, "share"),
            "rq1_repository_weighted_nonlogic": (np.divide(nl, rev, out=np.zeros(g), where=rev > 0),
                                                 (rev > 0).astype(float), "share"),
            "rq3_shared_string": (np.bincount(self.cm_repo, weights=cm["shared"], minlength=g),
                                  np.bincount(self.cm_repo, minlength=g).astype(float), "share"),
            "rq3_mass_propagation": (np.bincount(self.cm_repo, weights=cm["has_mass_propagation"], minlength=g),
                                     np.bincount(self.cm_repo, minlength=g).astype(float), "share")}
        from lineage_position_test import lineage_matrices, per_lineage  # noqa: E402
        for m in MEASURES:
            pl = per_lineage(lineage_matrices(long_df, m)).set_index("lineage_id").loc[lin.index]
            self.families[f"rq2_T_{m}"] = (np.bincount(self.lin_repo, weights=pl["r"].to_numpy(), minlength=g),
                                           np.bincount(self.lin_repo, minlength=g).astype(float), "mean")
        self.cat_counts = self.b1[list(CATS)].to_numpy()
        self.n_lineages = len(lin)
        self._pooled: dict[bytes, dict] = {}

    def pooled_r(self, keep: np.ndarray) -> dict:
        """Paper statistic (position 1 against later, Mann-Whitney rank-biserial) on kept lineages."""
        key = keep.tobytes()
        if key not in self._pooled:
            sub = self.long_df[np.isin(self.long_df["RepoName"], np.array(self.repos)[keep])]
            out = {}
            for m in MEASURES:
                e, mt = sub.loc[sub["Sequence_Idx"] == 1, m], sub.loc[sub["Sequence_Idx"] > 1, m]
                if len(e) == 0 or len(mt) == 0:
                    out[m] = float("nan")
                    continue
                u = stats.mannwhitneyu(e, mt, alternative="two-sided").statistic
                out[m] = float(2.0 * u / (len(e) * len(mt)) - 1.0)
            self._pooled[key] = out
        return self._pooled[key]


def star_table(repos: list[str], names: list[str], types: dict[str, str], raw: dict, stars: dict,
               flagged: set[str]) -> pd.DataFrame:
    """One row per classification name. NaN means unknown (not found, reused name, truncated)."""
    rows = []
    for name in names:
        rec = raw.get(name, {})
        found = rec.get("status") == 200 and not rec.get("reused_name")
        q = float(rec["stargazers_count"]) if found else np.nan
        row = {"repo": name, "repo_type": types.get(name, ""), "query": q}
        for src, cut in CUTOFFS.items():
            sg = stars.get(name)
            usable = found and sg is not None and sg["ok"] and name not in flagged
            row[src] = float(sum(1 for t in sg["starred_at"] if t < cut)) if usable else np.nan
        row["status"] = rec.get("status")
        row["reused_name"] = bool(rec.get("reused_name"))
        rows.append(row)
    df = pd.DataFrame(rows).set_index("repo")
    missing = [r for r in repos if r not in df.index]
    if missing:
        raise SystemExit(f"{len(missing)} data repositories have no star row: {missing[:5]}")
    return df


def kept_mask(counts: np.ndarray, k: int, arm: str) -> np.ndarray:
    """Repositories with stars >= k. Unknown counts are never low: kept at k = 3 in both arms,
    kept at every k in `unknown_kept`, dropped above 3 in `unknown_dropped`."""
    known = ~np.isnan(counts)
    keep = np.zeros(len(counts), dtype=bool)
    keep[known] = counts[known] >= k
    if arm == "unknown_kept" or k == 3:
        keep |= ~known
    return keep


def grids(counts: np.ndarray) -> dict:
    known = counts[~np.isnan(counts)]
    b = sorted({int(v) for v in known if v >= 3} | {3})
    c = {str(q): int(np.quantile(known, q, method="higher")) for q in QUANTILES}
    return {"a": [3, *GRID_A], "b": b, "c": {q: max(3, k) for q, k in c.items()}}


def run_source(tb: Tables, df: pd.DataFrame, src: str, args: argparse.Namespace, cache: dict) -> dict:
    counts = df[src].reindex(tb.repos).to_numpy()
    all_counts = df[src].to_numpy()
    gr = grids(all_counts)
    ks = sorted(set(gr["a"]) | set(gr["b"]) | set(gr["c"].values()))
    out: dict = {"totals": {"collected": int(len(df)), "source": int((df["repo_type"] == "original").sum())},
                 "grids": gr, "n_known": int((~np.isnan(all_counts)).sum()), "n_unknown": int(np.isnan(all_counts).sum()),
                 "n_below_3_known": int((all_counts < 3).sum()), "arms": {}}
    types = df["repo_type"].to_numpy()
    for arm in ARMS:
        rows = {}
        for k in ks:
            keep_all = kept_mask(all_counts, k, arm)
            keep = kept_mask(counts, k, arm)
            row: dict = {"corpus": {"collected_403": int(keep_all.sum()),
                                    "source_340": int((keep_all & (types == "original")).sum()),
                                    "active_125": int((keep & (tb.families["rq1_revision_weighted_nonlogic"][1] > 0)).sum()),
                                    "revisions": float(tb.families["rq1_revision_weighted_nonlogic"][1][keep].sum()),
                                    "rq3_commits": float(tb.families["rq3_shared_string"][1][keep].sum()),
                                    "dedup_index_commits": float(tb.commits_per_repo[keep].sum()),
                                    "unknown_repositories_in_data": int(np.isnan(counts).sum()),
                                    "unknown_revisions": float(tb.families["rq1_revision_weighted_nonlogic"][1][np.isnan(counts)].sum())},
                         "families": {}}
            for fam, (s, n, kind) in tb.families.items():
                act = n > 0
                key = (fam, keep[act].tobytes(), act.tobytes())
                if key not in cache:
                    seed = args.seed + zlib.crc32(repr(key).encode()) % 100_000
                    cache[key] = family_row(s[act], n[act], keep[act], kind, args.n_boot, args.n_wild, seed, args.reps)
                row["families"][fam] = cache[key]
            pr = tb.pooled_r(keep)
            row["rq2_pooled_r"] = {"values": pr, "all_below_0.013": bool(all(abs(v) < EXPECT["pooled_below"] for v in pr.values() if np.isfinite(v)))}
            if keep.any():
                tot = tb.cat_counts[keep].sum(axis=0)
                row["rq1_category_shares"] = dict(zip(CATS, (tot / tot.sum()).tolist()))
                rs = tb.families["rq1_repository_weighted_nonlogic"]
                pr_sh = (rs[0][keep])[rs[1][keep] > 0]
                if len(pr_sh):
                    row["rq1_repo_share_median_iqr"] = [float(np.median(pr_sh)), float(np.quantile(pr_sh, 0.25)), float(np.quantile(pr_sh, 0.75))]
            rows[str(k)] = row
        out["arms"][arm] = rows
        logger.info("%s / %s: %d thresholds, %d cached tests", src, arm, len(ks), len(cache))
    return out


def shuffle_control(tb: Tables, df: pd.DataFrame, reps: int, seed: int) -> dict:
    """Negative control of the whole pipeline: star counts shuffled among repositories. A claim
    should move at about the nominal rate, whatever k."""
    rng = np.random.default_rng(seed)
    base = df["query"].reindex(tb.repos).to_numpy()
    pool = df["query"].to_numpy()
    rej = {f: {str(k): 0 for k in GRID_A} for f in tb.families}
    tot = {f: {str(k): 0 for k in GRID_A} for f in tb.families}
    for i in range(reps):
        perm = rng.permutation(pool)[: len(base)]
        for k in GRID_A:
            keep = kept_mask(perm, k, "unknown_kept")
            for fam, (s, n, _) in tb.families.items():
                act = n > 0
                kp = keep[act]
                if kp.all() or not kp.any():
                    continue
                p = cs.wcr_t_diff(s[act] * kp, n[act] * kp, s[act] * ~kp, n[act] * ~kp, b=299, seed=seed + i)["p"]
                if np.isfinite(p):
                    tot[fam][str(k)] += 1
                    rej[fam][str(k)] += int(p < 0.05)
    return {"reps": reps, "rejection_rate_0.05": {f: {k: (rej[f][k] / tot[f][k] if tot[f][k] else None) for k in rej[f]} for f in rej}}


def baseline_controls(tb: Tables, df: pd.DataFrame, cmt_total: float | None) -> dict:
    s, n, _ = tb.families["rq1_revision_weighted_nonlogic"]
    cm_n = tb.families["rq3_shared_string"][1].sum(), tb.families["rq3_shared_string"][0].sum(), tb.families["rq3_mass_propagation"][0].sum()
    allk = np.ones(len(tb.repos), dtype=bool)
    pr = tb.pooled_r(allk)
    c = {"revisions_804476": int(n.sum()) == EXPECT["revisions"],
         "nonlogic_72_5": round(100 * s.sum() / n.sum(), 1) == EXPECT["nonlogic_pct"],
         "commits_395_145_72": tuple(int(x) for x in cm_n) == EXPECT["commits"],
         "lineages_15729": tb.n_lineages == EXPECT["lineages"],
         "pooled_below_0.013": all(abs(v) < EXPECT["pooled_below"] for v in pr.values()),
         "every_data_repository_has_a_star_row": True,
         "active_repos_125": int((n > 0).sum()) == 125}
    if cmt_total is not None:
        c["dedup_index_commits_2397"] = int(cmt_total) == EXPECT["dedup_commits"]
    c["active_repos_all_type_original"] = bool((df.reindex(np.array(tb.repos)[n > 0])["repo_type"] == "original").all())
    return c


def earlier_crosscheck(tb: Tables, earlier: Path) -> dict:
    """The k = 3 values must equal the values of the lineage-position, population-share and exclusion runs on the same tables."""
    out: dict = {}
    a2 = json.loads((earlier / "lineage_position_test.json").read_text(encoding="utf-8"))["measures"]
    out["T_equals_position_test"] = all(abs(a2[m]["groups"]["all"]["T"] - tb.families[f"rq2_T_{m}"][0].sum() / tb.families[f"rq2_T_{m}"][1].sum()) < 1e-12 for m in MEASURES)
    a6 = json.loads((earlier / "dominant_repository_exclusion.json").read_text(encoding="utf-8"))["rq3"]["E0"]
    s_sh, n_sh, _ = tb.families["rq3_shared_string"]
    s_ms, n_ms, _ = tb.families["rq3_mass_propagation"]
    out["rq3_equals_exclusion_E0"] = abs(a6["shared"]["share"] - s_sh.sum() / n_sh.sum()) < 1e-12 and abs(a6["mass_propagation"]["share"] - s_ms.sum() / n_ms.sum()) < 1e-12
    a5 = [r for r in json.loads((earlier / "category_shares_by_population.json").read_text(encoding="utf-8"))["rows"] if r["group"] == "all"][0]
    sh, rv = tb.families["rq1_repository_weighted_nonlogic"][0], tb.families["rq1_repository_weighted_nonlogic"][1]
    med = float(np.median(sh[rv > 0])) * 100
    out["rq1_median_equals_population_shares"] = abs(a5["per_repo_non_logic_median_iqr_pct"]["median"] - med) < 0.05
    return out


def self_test() -> bool:
    ok = True
    rng = np.random.default_rng(5)
    # bound holds for any removal of random units
    for kind in ("share", "mean"):
        for _ in range(300):
            v = rng.integers(0, 2, 200).astype(float) if kind == "share" else rng.uniform(-1, 1, 200)
            d = int(rng.integers(1, 150))
            sel = rng.permutation(200)[d:]
            p = v.mean()
            if abs(v[sel].mean() - p) > movement_bound(p, d, 200, kind) + 1e-12:
                logger.error("self-test FAIL: movement bound violated (%s)", kind)
                ok = False
                break
    # unknown counts: never low
    c = np.array([2.0, 3.0, 10.0, np.nan])
    if kept_mask(c, 3, "unknown_dropped").tolist() != [False, True, True, True]:
        logger.error("self-test FAIL: k=3 keeps unknown")
        ok = False
    if kept_mask(c, 10, "unknown_dropped").tolist() != [False, False, True, False] or \
            kept_mask(c, 10, "unknown_kept").tolist() != [False, False, True, True]:
        logger.error("self-test FAIL: unknown arms at k=10")
        ok = False
    # a removed heavy cluster with a different share moves the claim
    n = np.array([5000.0, 40, 40, 40, 40, 40, 40, 40, 40, 40])
    s = np.array([5000 * 0.9] + [40 * 0.2] * 9)
    keep = np.array([False] + [True] * 9)
    r = family_row(s, n, keep, "share", 2000, 999, 1, 40)
    if r["verdict"] == "holds" or r["diff"] > -0.5 or abs(r["D"] - 5000) > 1e-9:
        logger.error("self-test FAIL: removing the dominant cluster must be reported as a move (%s)", r["verdict"])
        ok = False
    # nothing separates kept from removed: usually holds
    n2 = np.full(40, 50.0)
    s2 = n2 * rng.uniform(0.3, 0.7, 40)
    holds = sum(family_row(s2, n2, rng.permutation(np.arange(40) < 30), "share", 1000, 399, i, 10)["verdict"] == "holds" for i in range(40))
    if holds < 30:
        logger.error("self-test FAIL: random removal should usually hold (%d of 40)", holds)
        ok = False
    g = grids(np.array([1.0, 3.0, 3.0, 7.0, np.nan, 100.0]))
    if g["b"] != [3, 7, 100] or g["c"]["0.5"] < 3:
        logger.error("self-test FAIL: grids %s", g)
        ok = False
    if ok:
        logger.info("star_threshold_sensitivity self-test PASSED")
    return ok


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tables-dir", type=Path)
    p.add_argument("--stars-dir", type=Path, help="holds stars_query_time.json and stargazers_probe.json; reads stargazers_raw.json and "
                                                     "stargazers_consistency.json if the stargazer pass ran")
    p.add_argument("--classification", type=Path)
    p.add_argument("--dedup-index", type=Path, default=None, help="optional: per-repository distinct commits")
    p.add_argument("--earlier-dir", type=Path, default=None, help="folder with the lineage-position, population-share and exclusion results")
    p.add_argument("--out", type=Path)
    p.add_argument("--n-boot", type=int, default=10_000)
    p.add_argument("--n-wild", type=int, default=9_999)
    p.add_argument("--reps", type=int, default=100, help="replications of the per-row power controls")
    p.add_argument("--shuffle-reps", type=int, default=200)
    p.add_argument("--seed", type=int, default=20261217)
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if a.self_test:
        sys.exit(0 if self_test() else 1)
    t0 = time.time()
    cls = pd.read_csv(a.classification)
    raw = json.loads((a.stars_dir / "stars_query_time.json").read_text(encoding="utf-8"))
    star_file = a.stars_dir / "stargazers_raw.json"
    stars = json.loads(star_file.read_text(encoding="utf-8")) if star_file.exists() else {}
    cons_file = a.stars_dir / "stargazers_consistency.json"
    cons = json.loads(cons_file.read_text(encoding="utf-8")) if cons_file.exists() else {"flagged": {}}
    probe_file = a.stars_dir / "stargazers_probe.json"
    sources = SOURCES if stars else ("query",)
    blocked = None if stars else (json.loads(probe_file.read_text(encoding="utf-8")) if probe_file.exists() else "no stargazer file")
    cpr = None
    if a.dedup_index:
        seen: dict[str, set[str]] = {}
        with a.dedup_index.open(encoding="utf-8") as h:
            for line in h:
                rec = json.loads(line)
                seen.setdefault(rec.get("repo", ""), set()).add(rec.get("commit_sha", ""))
        cpr = {r: len(v) for r, v in seen.items()}
    tb = Tables(a.tables_dir, cpr)
    df = star_table(tb.repos, cls["full_name"].tolist(), dict(zip(cls["full_name"], cls["repo_type"])),
                    raw["repos"], stars, set(cons["flagged"]))
    ctl = baseline_controls(tb, df, float(sum(cpr.values())) if cpr else None)
    if a.earlier_dir:
        ctl.update(earlier_crosscheck(tb, a.earlier_dir))
    logger.info("baseline controls %s", ctl)
    res: dict = {"controls": ctl, "stars_meta": raw["meta"], "consistency": {k: v for k, v in cons.items() if k != "flagged"},
                 "consistency_flagged": cons["flagged"], "reconstructed_sources_blocked": blocked, "sources": {}}
    if not all(v for k, v in ctl.items() if k != "active_repos_all_type_original"):
        res["aborted"] = "baseline control failed"
        a.out.write_text(json.dumps(res, indent=1, default=float), encoding="utf-8", newline="\n")
        sys.exit(4)
    cache: dict = {}
    for src in sources:
        res["sources"][src] = run_source(tb, df, src, a, cache)
    res["shuffle_control"] = shuffle_control(tb, df, a.shuffle_reps, a.seed)
    res["wall_seconds"] = time.time() - t0
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=1, default=float), encoding="utf-8", newline="\n")
    logger.info("done in %.0f s", res["wall_seconds"])


if __name__ == "__main__":
    main()
