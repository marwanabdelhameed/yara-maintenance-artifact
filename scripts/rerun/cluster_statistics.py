"""Cluster-robust statistics for analyses whose unit of clustering is the repository.

Used by the star-threshold, lineage-position and repository-exclusion analyses.
"""
from __future__ import annotations

import logging
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)

_WEBB = np.array([-np.sqrt(1.5), -1.0, -np.sqrt(0.5), np.sqrt(0.5), 1.0, np.sqrt(1.5)])


def draw_weights(rng: np.random.Generator, b: int, g: int, kind: str = "webb") -> np.ndarray:
    """Return a (b, g) matrix of wild-bootstrap weights (webb or rademacher)."""
    if kind == "webb":
        return rng.choice(_WEBB, size=(b, g))
    if kind == "rademacher":
        return rng.choice(np.array([-1.0, 1.0]), size=(b, g))
    raise ValueError(f"unknown weight kind {kind!r}")


def effective_clusters(sizes: np.ndarray) -> float:
    """Effective cluster count 1 / sum(w_g^2), w_g = share of observations."""
    sizes = np.asarray(sizes, dtype=float)
    if sizes.sum() == 0:
        return 0.0
    w = sizes / sizes.sum()
    return float(1.0 / np.sum(w * w))


def mean_cluster_t(sums: np.ndarray, sizes: np.ndarray) -> tuple[float, float, float]:
    """Return (mean, cluster-robust se, t) of a mean from per-cluster sums."""
    n = sizes.sum()
    if n == 0:
        return float("nan"), float("nan"), float("nan")
    m = sums.sum() / n
    se = np.sqrt(np.sum((sums - sizes * m) ** 2)) / n
    return float(m), float(se), float(m / se) if se > 0 else float("nan")


def wcr_t_mean(sums: np.ndarray, sizes: np.ndarray, b: int = 9999, seed: int = 0,
               kind: str = "webb") -> dict:
    """Wild-cluster restricted bootstrap-t p-value for H0: mean = 0.

    ``sums[g]`` is the sum of the observations of cluster g, ``sizes[g]`` its
    count. Under the restricted null the residual is the observation itself,
    so the bootstrap cluster sum is w_g * sums[g].
    """
    sums = np.asarray(sums, dtype=float)
    sizes = np.asarray(sizes, dtype=float)
    m, se, t = mean_cluster_t(sums, sizes)
    g = len(sums)
    out = {"mean": m, "se": se, "t": t, "n_clusters": int(g),
           "effective_clusters": effective_clusters(sizes), "weights": kind, "b": b}
    if g < 2 or not np.isfinite(t):
        out["p"] = float("nan")
        return out
    rng = np.random.default_rng(seed)
    w = draw_weights(rng, b, g, kind)
    sb = w * sums[None, :]
    n = sizes.sum()
    mb = sb.sum(axis=1) / n
    seb = np.sqrt(np.sum((sb - sizes[None, :] * mb[:, None]) ** 2, axis=1)) / n
    with np.errstate(divide="ignore", invalid="ignore"):
        tb = mb / seb
    tb = tb[np.isfinite(tb)]
    out["p"] = float((1 + np.sum(np.abs(tb) >= abs(t))) / (1 + len(tb)))
    return out


def cluster_boot_ci(sums: np.ndarray, sizes: np.ndarray, b: int = 10000, seed: int = 0,
                    level: float = 0.95) -> tuple[float, float]:
    """Percentile CI of a mean by resampling clusters with replacement."""
    sums = np.asarray(sums, dtype=float)
    sizes = np.asarray(sizes, dtype=float)
    g = len(sums)
    if g < 2:
        return float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, g, size=(b, g))
    num = sums[idx].sum(axis=1)
    den = sizes[idx].sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        est = num / den
    est = est[np.isfinite(est)]
    a = (1 - level) / 2
    lo, hi = np.quantile(est, [a, 1 - a])
    return float(lo), float(hi)


def wcr_t_diff(y_sum1: np.ndarray, n1_g: np.ndarray, y_sum0: np.ndarray, n0_g: np.ndarray,
               b: int = 9999, seed: int = 0, kind: str = "webb") -> dict:
    """Wild-cluster restricted bootstrap-t for the difference of two means.

    Observation i has an outcome y_i, a group dummy d_i (1 = kept set, 0 =
    removed complement) and a cluster g. Inputs are per-cluster sums of y in
    each set and per-cluster counts in each set (arrays over all clusters).
    Null imposed: both sets share one mean, e_i = y_i - ybar.
    """
    y_sum1, n1_g = np.asarray(y_sum1, float), np.asarray(n1_g, float)
    y_sum0, n0_g = np.asarray(y_sum0, float), np.asarray(n0_g, float)
    n1, n0 = n1_g.sum(), n0_g.sum()
    g = len(y_sum1)
    out = {"n1": int(n1), "n0": int(n0), "n_clusters": int(g)}
    if n1 == 0 or n0 == 0:
        out.update(diff=float("nan"), p=float("nan"), t=float("nan"))
        return out
    ybar = (y_sum1.sum() + y_sum0.sum()) / (n1 + n0)
    m1, m0 = y_sum1.sum() / n1, y_sum0.sum() / n0
    diff = m1 - m0
    # full-model cluster score: sum_i a_i u_i with a = d/n1 - (1-d)/n0, u = y - mean_d
    s = (y_sum1 - n1_g * m1) / n1 - (y_sum0 - n0_g * m0) / n0
    se = float(np.sqrt(np.sum(s * s)))
    t = diff / se if se > 0 else float("nan")
    out.update(diff=float(diff), se=se, t=float(t), mean_kept=float(m1), mean_removed=float(m0))
    if not np.isfinite(t):
        out["p"] = float("nan")
        return out
    e1 = y_sum1 - n1_g * ybar  # per-cluster sum of restricted residuals, kept set
    e0 = y_sum0 - n0_g * ybar
    rng = np.random.default_rng(seed)
    w = draw_weights(rng, b, g, kind)
    d1 = (w * e1[None, :]).sum(axis=1) / n1
    d0 = (w * e0[None, :]).sum(axis=1) / n0
    sb = w * (e1 / n1 - e0 / n0)[None, :] - (n1_g / n1)[None, :] * d1[:, None] \
        + (n0_g / n0)[None, :] * d0[:, None]
    seb = np.sqrt(np.sum(sb * sb, axis=1))
    with np.errstate(divide="ignore", invalid="ignore"):
        tb = (d1 - d0) / seb
    tb = tb[np.isfinite(tb)]
    out["p"] = float((1 + np.sum(np.abs(tb) >= abs(t))) / (1 + len(tb)))
    return out


def diff_boot_ci(y_sum1: np.ndarray, n1_g: np.ndarray, y_sum0: np.ndarray, n0_g: np.ndarray,
                 b: int = 10000, seed: int = 0, level: float = 0.95) -> tuple[float, float]:
    """Percentile CI of mean_kept - mean_removed, resampling clusters jointly."""
    g = len(y_sum1)
    if g < 2:
        return float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, g, size=(b, g))
    a1, c1 = np.asarray(y_sum1, float)[idx].sum(axis=1), np.asarray(n1_g, float)[idx].sum(axis=1)
    a0, c0 = np.asarray(y_sum0, float)[idx].sum(axis=1), np.asarray(n0_g, float)[idx].sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        est = a1 / c1 - a0 / c0
    est = est[np.isfinite(est)]
    if len(est) == 0:
        return float("nan"), float("nan")
    a = (1 - level) / 2
    lo, hi = np.quantile(est, [a, 1 - a])
    return float(lo), float(hi)


def boundary_verdict(t: float, lo: float, hi: float, boundaries: dict[str, float]) -> dict:
    """Compare an effect with every boundary. The verdict is "interval inside +/-boundary" when the whole
    interval lies within it, else "interval reaches boundary".
    """
    out = {}
    for name, bnd in boundaries.items():
        worst = max(abs(lo), abs(hi))
        if worst < bnd:
            verdict = "interval inside +/-boundary"
        else:
            verdict = "interval reaches boundary"
        out[name] = {"boundary": bnd, "abs_estimate_exceeds_boundary": bool(abs(t) > bnd),
                     "verdict": verdict}
    return out


def self_test() -> bool:
    """Controls: null calibration of wcr_t_mean, power, diff test direction."""
    ok = True
    rng = np.random.default_rng(1)
    g, per = 40, 25
    rej = 0
    for rep in range(200):
        x = rng.normal(0, 1, size=(g, per)) + rng.normal(0, 1, size=(g, 1))  # cluster effect
        res = wcr_t_mean(x.sum(axis=1), np.full(g, per), b=399, seed=rep)
        rej += res["p"] < 0.05
    rate = rej / 200
    if not 0.01 <= rate <= 0.12:
        logger.error("self-test FAIL: null rejection rate %.3f outside [0.01, 0.12]", rate)
        ok = False
    x = rng.normal(0.8, 1, size=(g, per)) + rng.normal(0, 1, size=(g, 1))
    if wcr_t_mean(x.sum(axis=1), np.full(g, per), b=999)["p"] > 0.05:
        logger.error("self-test FAIL: no power at a mean shift of 0.8")
        ok = False
    # diff test: kept mean 1.0, removed mean 0.0 -> small p; equal means -> large p
    y1 = rng.normal(1.0, 1, size=(g, per)).sum(axis=1)
    y0 = rng.normal(0.0, 1, size=(g, per)).sum(axis=1)
    n = np.full(g, per)
    if wcr_t_diff(y1, n, y0, n, b=999)["p"] > 0.05:
        logger.error("self-test FAIL: wcr_t_diff missed a real difference")
        ok = False
    y0b = rng.normal(1.0, 1, size=(g, per)).sum(axis=1)
    if wcr_t_diff(y1, n, y0b, n, b=999)["p"] < 0.01:
        logger.error("self-test FAIL: wcr_t_diff rejects equal means")
        ok = False
    if abs(effective_clusters(np.array([90, 5, 5])) - 1 / (0.81 + 0.0025 + 0.0025)) > 1e-9:
        logger.error("self-test FAIL: effective_clusters")
        ok = False
    lo, hi = cluster_boot_ci(y1, n, b=2000)
    if not lo < y1.sum() / n.sum() < hi:
        logger.error("self-test FAIL: bootstrap CI excludes its own estimate")
        ok = False
    if ok:
        logger.info("cluster_statistics self-test PASSED (null rate %.3f)", rate)
    return ok


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    raise SystemExit(0 if self_test() else 1)
