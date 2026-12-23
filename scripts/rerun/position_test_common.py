"""Row table of the lineage-position model tests: one row per revision, with null and planted copies.

Each model is also run on an outcome permuted within lineages (no effect) and on one generated with
a known effect, so a test that cannot find a known effect is visible.
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_analysis_tables import INFECTION_SCANNER, LABEL_TO_GROUP, group_of, load_labels  # noqa: E402

logger = logging.getLogger("position_test")
MEASURES = ("Abs_Delta_V", "Abs_Delta_M")
POPULATIONS = ("pooled", "aggregator", "program_generated", "hand_maintained_excl_infection_scanner",
               "infection_scanner", "hand_maintained")
PLANTED_BETA = float(np.log(5.0))
SEED = 20261217


def population_of(repo: str, labels: dict[str, str]) -> str:
    """Group of a repository: the labels file field `label`, with the infection scanner split off."""
    if repo == INFECTION_SCANNER:
        return "infection_scanner"
    g = group_of(repo, labels)
    return "hand_maintained_excl_infection_scanner" if g == "hand_maintained" else g


def members(df: pd.DataFrame, population: str) -> pd.Series:
    """Boolean mask of the rows that belong to a population (hand_maintained is the union of two)."""
    if population == "pooled":
        return pd.Series(True, index=df.index)
    if population == "hand_maintained":
        return df["population"].isin(["hand_maintained_excl_infection_scanner", "infection_scanner"])
    return df["population"] == population


def expit(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-x))


def permute_within(y: np.ndarray, lineage: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """Permute y inside each lineage block (rows are sorted by lineage)."""
    order = np.lexsort((rng.random(len(y)), lineage))
    return y[order]


def plant(y_real: np.ndarray, lineage: np.ndarray, pos1: np.ndarray, beta: float,
          rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """Regenerate y with a known position-1 effect.

    Lineage baseline logit alpha_i = logit((s_i + 0.5) / (n_i + 1)) from the real change count s_i of n_i rows;
    a lineage with no real change keeps probability 0 (it stays all-tied, as 97% of lineages do).
    y ~ Bernoulli(expit(alpha_i + beta * pos1)). Returns (y_planted, per-row difference p1 - p0 of the lineage).
    """
    ids, inv, n_i = np.unique(lineage, return_inverse=True, return_counts=True)
    s_i = np.bincount(inv, weights=y_real).astype(float)
    alpha = np.log((s_i + 0.5) / (n_i - s_i + 0.5))
    live = s_i > 0
    p0 = np.where(live, expit(alpha), 0.0)
    p1 = np.where(live, expit(alpha + beta), 0.0)
    p_row = np.where(pos1 == 1, p1[inv], p0[inv])
    return (rng.random(len(y_real)) < p_row).astype(int), (p1 - p0)[inv]


def expected_lpm_coef(df: pd.DataFrame, diff_row: np.ndarray, mask: pd.Series) -> float:
    """Expected pos1 coefficient of the within-lineage linear model with is_pos2 on the planted data.

    Frisch-Waugh weight of lineage i: <x1c,x1c> - <x1c,x2c>^2 / <x2c,x2c> with centred indicators.
    """
    sub = df[mask]
    d = diff_row[mask.to_numpy()]
    n = sub.groupby("lineage")["lineage"].transform("size").to_numpy().astype(float)
    w = (1 - 1 / n) - (1 / n ** 2) / (1 - 1 / n)
    first = (sub["is_pos1"] == 1).to_numpy()
    return float((w[first] * d[first]).sum() / w[first].sum())


def load_rows(tables_dir: Path, labels_path: Path, with_outcomes: bool = True) -> pd.DataFrame:
    """Read lineage_table.pkl and add keys, population, position flags and outcome columns."""
    lt = pd.read_pickle(tables_dir / "lineage_table.pkl")
    labels = load_labels(labels_path)
    per_repo = pd.read_csv(tables_dir / "per_repo_rq1_counts.csv")
    df = lt.sort_values(["lineage_id", "Sequence_Idx"], kind="stable").reset_index(drop=True)
    out = pd.DataFrame({"repo": df["RepoName"], "commit": df["RepoName"] + ":" + df["CommitSha"],
                        "lineage": df["lineage_id"], "pos": df["Sequence_Idx"],
                        "is_pos1": (df["Sequence_Idx"] == 1).astype(int),
                        "is_pos2": (df["Sequence_Idx"] == 2).astype(int)})
    out["population"] = out["repo"].map({r: population_of(r, labels) for r in out["repo"].unique()})
    # Control: the population map built here equals the one the base tables stored (same labels file).
    stored = dict(zip(per_repo["repo"], per_repo["group"]))
    for r, p in out.drop_duplicates("repo")[["repo", "population"]].itertuples(index=False):
        base = stored[r]
        want = "hand_maintained" if p in ("infection_scanner", "hand_maintained_excl_infection_scanner") else p
        assert base == want, f"group mismatch for {r}: base tables {base}, labels file {want}"
    if with_outcomes:
        rng = np.random.default_rng(SEED)
        for m in MEASURES:
            y = (df[m].to_numpy() > 0).astype(int)
            lin = out["lineage"].to_numpy()
            out[f"y_{m}_real"] = y
            out[f"y_{m}_null"] = permute_within(y, lin, rng)
            yp, diff = plant(y, lin, out["is_pos1"].to_numpy(), PLANTED_BETA, rng)
            out[f"y_{m}_planted"] = yp
            out[f"diff_{m}"] = diff
    return out


def positive_control(out: pd.DataFrame) -> dict:
    """Expected counts: 15,729 lineages, 487 and 428 lineages with a change and a non-change."""
    res = {"rows": int(len(out)), "lineages": int(out["lineage"].nunique()), "repos": int(out["repo"].nunique())}
    for m in MEASURES:
        g = out.groupby("lineage")[f"y_{m}_real"].agg(["sum", "size"])
        res[f"mixed_lineages_{m}"] = int(((g["sum"] > 0) & (g["sum"] < g["size"])).sum())
    res["expected"] = {"lineages": 15729, "mixed_Abs_Delta_V": 487, "mixed_Abs_Delta_M": 428}
    res["ok"] = (res["lineages"] == 15729 and res["mixed_lineages_Abs_Delta_V"] == 487
                 and res["mixed_lineages_Abs_Delta_M"] == 428)
    return res


def informative_repos(df: pd.DataFrame, ycol: str) -> list[str]:
    """Repositories that hold at least one lineage with both outcome values."""
    g = df.groupby("lineage")[ycol].agg(["sum", "size"])
    mixed = g.index[(g["sum"] > 0) & (g["sum"] < g["size"])]
    return sorted(df.loc[df["lineage"].isin(mixed), "repo"].unique())


def dump(path: Path, obj: object) -> None:
    path.write_text(json.dumps(obj, indent=1, default=float), encoding="utf-8")
