"""Build the shared tables that the sensitivity analyses read.

Writes per_repo_rq1_counts.csv (change-type counts per repository), lineage_table.pkl (lineages with
six or more revisions) and commit_table.csv (eligible commits and their repository). Stops if the
totals differ from 804,476 revisions, 15,729 lineages or 395 / 145 / 72 commits.

Usage:
  python scripts/rerun/build_analysis_tables.py --dedup-index data/processed/rule_revision_index_dedup.jsonl \
      --change-type data/processed/change_type_v2.jsonl --metrics data/processed/rules_metrics_deltas_fixed.jsonl \
      --labels data/manifests/repository_maintenance_labels.json \
      --ioc-csv outputs/rerun/ioc_propagation_dedup.csv --out-dir outputs/rerun/analysis_tables
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dedup_common import iter_dedup_records  # noqa: E402

logger = logging.getLogger("build_analysis_tables")

CATS = ("metadata_only", "cosmetic_only", "condition_only", "strings_only", "strings_and_condition")
MEASURES = ("Abs_Delta_V", "Abs_Delta_Ns", "Abs_Delta_M", "Abs_Delta_RDA")
LABEL_TO_GROUP = {"aggregator": "aggregator", "program-generated": "program_generated",
                  "hand-maintained": "hand_maintained"}
INFECTION_SCANNER = "cPanelPeter/infection_scanner"
EXPECT = {"keys": 804_476, "groups": {"aggregator": 332_849, "program_generated": 406_492,
                                      "hand_maintained": 64_072, "below_threshold": 1_063},
          "lineages": 15_729, "commits": 395, "shared": 145, "mass": 72,
          "pooled_r": {"Abs_Delta_V": 0.0121, "Abs_Delta_Ns": 0.0116,
                       "Abs_Delta_M": 0.0115, "Abs_Delta_RDA": 0.0024}}


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 24), b""):
            digest.update(block)
    return digest.hexdigest()


def file_record(path: Path) -> dict:
    return {"path": str(path), "bytes": path.stat().st_size, "sha256": sha256_of(path)}


def read_index(path: Path, limit: int | None = None, extras: bool = False) -> dict:
    """One pass over a dedup index copy. Returns keys, line count and, with
    ``extras``, per-repository proxy counts and the commit-to-repository map."""
    keys: set[str] = set()
    lines = 0
    proxy: dict[str, Counter] = defaultdict(Counter)
    sha_repos: dict[str, set[str]] = defaultdict(set)
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            lines += 1
            if limit and lines > limit:
                lines -= 1
                break
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            rid = rec.get("revision_id")
            if rid:
                keys.add(rid)
            if extras:
                repo = rec.get("repo", "")
                d = rec.get("deltas") or {}
                counts_nonzero = any(d.get(k) for k in ("Delta_Ns", "Delta_M", "Delta_RDA", "Delta_V"))
                ast = bool(rec.get("ast_node_mutations"))
                proxy[repo]["n"] += 1
                proxy[repo]["proxy_counts"] += int(counts_nonzero)
                proxy[repo]["proxy_counts_ast"] += int(counts_nonzero or ast)
                if rec.get("commit_sha") and repo:
                    sha_repos[rec["commit_sha"]].add(repo)
    return {"keys": keys, "lines": lines, "proxy": proxy, "sha_repos": sha_repos}


def load_labels(path: Path) -> dict[str, str]:
    entries = json.loads(path.read_text(encoding="utf-8"))
    return {e["repo"]: e["label"] for e in entries if e.get("repo") and e.get("label")}


def group_of(repo: str, labels: dict[str, str]) -> str:
    return LABEL_TO_GROUP.get(labels.get(repo, ""), "below_threshold")


def build_b1(change_type: Path, keys: set[str], labels: dict[str, str], proxy: dict,
             limit: int | None) -> pd.DataFrame:
    base: dict[str, Counter] = defaultdict(Counter)
    outside: Counter = Counter()
    n = 0
    with change_type.open("r", encoding="utf-8") as handle:
        for line in handle:
            n += 1
            if limit and n > limit:
                break
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            repo = row.get("repo", "")
            if row.get("revision_id") in keys:
                base[repo][row.get("change_type_v2", "")] += 1
            else:
                outside[repo] += 1
    rows = []
    for repo in sorted(set(base) | set(outside)):
        c = base.get(repo, Counter())
        rows.append({"repo": repo, "group": group_of(repo, labels),
                     "is_infection_scanner": repo == INFECTION_SCANNER,
                     "revisions": sum(c.values()), **{k: c.get(k, 0) for k in CATS},
                     "outside_base": outside.get(repo, 0),
                     "proxy_counts": proxy.get(repo, Counter()).get("proxy_counts", 0),
                     "proxy_counts_ast": proxy.get(repo, Counter()).get("proxy_counts_ast", 0),
                     "index_revisions": proxy.get(repo, Counter()).get("n", 0)})
    return pd.DataFrame(rows)


def build_b2(metrics: Path, keys: set[str], limit: int | None) -> tuple[pd.DataFrame, pd.DataFrame, int]:
    rows = []
    n_read = 0
    for rec in iter_dedup_records(metrics, keys):
        n_read += 1
        if limit and n_read > limit:
            break
        d = rec.get("Deltas") or {}
        rows.append((rec.get("RepoName"), rec.get("RuleName"), rec.get("CommitSha"), rec.get("Timestamp"),
                     abs(d.get("Delta_V", 0.0) or 0.0), abs(d.get("Delta_Ns", 0) or 0),
                     abs(d.get("Delta_M", 0) or 0), abs(d.get("Delta_RDA", 0.0) or 0.0)))
    df = pd.DataFrame(rows, columns=["RepoName", "RuleName", "CommitSha", "Timestamp", *MEASURES])
    df = df.sort_values(by=["RepoName", "RuleName", "Timestamp"], kind="stable")
    df["Sequence_Idx"] = df.groupby(["RepoName", "RuleName"]).cumcount() + 1
    sizes = df.groupby(["RepoName", "RuleName"])["Sequence_Idx"].transform("max")
    long_df = df[sizes >= 6].copy()
    long_df["lineage_id"] = long_df.groupby(["RepoName", "RuleName"], sort=False).ngroup()
    return long_df.reset_index(drop=True), df, len(df)


def tiebreak_sensitivity(full_df: pd.DataFrame) -> dict:
    """A CommitSha tie-break for equal timestamps is possible; the paper's order is file order
    (stable sort). Report how many lineages hold equal timestamps and the pooled r under the tie-break."""
    g = full_df.groupby(["RepoName", "RuleName"])
    sizes = g["Timestamp"].transform("size")
    dup = full_df.groupby(["RepoName", "RuleName"])["Timestamp"].transform(lambda t: t.duplicated(keep=False))
    alt = full_df.sort_values(by=["RepoName", "RuleName", "Timestamp", "CommitSha"], kind="stable").copy()
    alt["Sequence_Idx"] = alt.groupby(["RepoName", "RuleName"]).cumcount() + 1
    alt = alt[alt.groupby(["RepoName", "RuleName"])["Sequence_Idx"].transform("max") >= 6]
    pooled = pooled_rank_biserial(alt)
    long_ties = full_df[(sizes >= 6) & dup]
    return {"lineages_ge6_with_equal_timestamps": int(long_ties.groupby(["RepoName", "RuleName"]).ngroups),
            "pooled_r_commitsha_tiebreak": {m: round(v["r"], 5) for m, v in pooled.items()}}


def pooled_rank_biserial(long_df: pd.DataFrame) -> dict:
    """Paper statistic: position 1 against positions greater than 1 (tau = 1)."""
    early, mature = long_df[long_df["Sequence_Idx"] == 1], long_df[long_df["Sequence_Idx"] > 1]
    out = {}
    for m in MEASURES:
        u, p = stats.mannwhitneyu(early[m], mature[m], alternative="two-sided")
        n1, n2 = len(early), len(mature)
        out[m] = {"r": float(2.0 * u / (n1 * n2) - 1.0), "p_raw": float(p), "n_early": n1, "n_mature": n2}
    return out


def build_b3(ioc_csv: Path, sha_repos: dict[str, set[str]], strict: bool = True) -> pd.DataFrame:
    df = pd.read_csv(ioc_csv)
    if not strict:
        df = df[df["commit_sha"].isin(sha_repos)].reset_index(drop=True)
    df["has_mass_propagation"] = df["has_mass_propagation"].astype(bool)
    repos = []
    for sha in df["commit_sha"]:
        r = sha_repos.get(sha, set())
        if len(r) != 1:
            raise SystemExit(f"commit {sha} maps to {len(r)} repositories ({sorted(r)}); commit table aborts")
        repos.append(next(iter(r)))
    df.insert(1, "repo", repos)
    df["shared"] = df["n_shared_string_groups"] > 0
    return df


def run(args: argparse.Namespace) -> int:
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)
    limit = args.limit_lines
    t0 = time.time()
    # index check
    base_idx = read_index(args.dedup_index, limit, extras=True)
    b0 = {"base_copy": str(args.dedup_index), "base_key_count": len(base_idx["keys"]),
          "base_lines": base_idx["lines"], "base_file": file_record(args.dedup_index) if not limit else None}
    if args.other_index:
        other = read_index(args.other_index, limit)
        b0.update(other_copy=str(args.other_index), other_key_count=len(other["keys"]),
                  other_lines=other["lines"], other_file=file_record(args.other_index) if not limit else None,
                  key_sets_equal=other["keys"] == base_idx["keys"],
                  only_in_base=len(base_idx["keys"] - other["keys"]),
                  only_in_other=len(other["keys"] - base_idx["keys"]))
        del other
    (out / "dedup_copies_check.json").write_text(json.dumps(b0, indent=2), encoding="utf-8")
    logger.info("index check %s", {k: v for k, v in b0.items() if "file" not in k})
    if args.other_index and not b0["key_sets_equal"] and not limit:
        logger.error("index check: the two dedup copies have different key sets; aborting")
        return 3
    keys = base_idx["keys"]
    controls: dict[str, bool] = {}
    controls["keys_804476"] = len(keys) == EXPECT["keys"]
    labels = load_labels(args.labels)
    # repository table
    b1 = build_b1(args.change_type, keys, labels, base_idx["proxy"], limit)
    b1.to_csv(out / "per_repo_rq1_counts.csv", index=False)
    gsum = b1.groupby("group")["revisions"].sum().to_dict()
    logger.info("repository table group sums %s", gsum)
    controls["b1_total"] = int(b1["revisions"].sum()) == EXPECT["keys"]
    controls["b1_groups"] = all(gsum.get(g) == v for g, v in EXPECT["groups"].items())
    # lineage table
    long_df, full_df, n_metric_rows = build_b2(args.metrics, keys, limit)
    long_df.to_pickle(out / "lineage_table.pkl")
    n_lin = int(long_df["lineage_id"].nunique()) if len(long_df) else 0
    pooled = pooled_rank_biserial(long_df) if n_lin else {}
    tie = tiebreak_sensitivity(full_df) if n_lin else {}
    (out / "pooled_rq2_control.json").write_text(json.dumps({"file_order": pooled, "tiebreak_sensitivity": tie}, indent=2), encoding="utf-8")
    logger.info("lineage table %d metric rows, %d lineages >=6, pooled %s", n_metric_rows, n_lin, pooled)
    controls["b2_rows"] = n_metric_rows == EXPECT["keys"]
    controls["b2_lineages"] = n_lin == EXPECT["lineages"]
    controls["b2_pooled_r"] = bool(pooled) and all(
        abs(round(pooled[m]["r"], 4) - v) < 5e-5 for m, v in EXPECT["pooled_r"].items())
    # commit table
    b3 = build_b3(args.ioc_csv, base_idx["sha_repos"], strict=not limit)
    b3.to_csv(out / "commit_table.csv", index=False)
    controls["b3_commits"] = (len(b3), int(b3["shared"].sum()), int(b3["has_mass_propagation"].sum())) == (
        EXPECT["commits"], EXPECT["shared"], EXPECT["mass"])
    logger.info("commit table %d commits, %d shared, %d mass", len(b3), int(b3["shared"].sum()),
                int(b3["has_mass_propagation"].sum()))
    manifest = {"inputs": {"change_type": file_record(args.change_type) if not limit else str(args.change_type),
                           "metrics": file_record(args.metrics) if not limit else str(args.metrics),
                           "labels": file_record(args.labels), "ioc_csv": file_record(args.ioc_csv)},
                "dedup_index_read": str(args.dedup_index), "dedup_key_count": len(keys),
                "limit_lines": limit, "controls": controls, "wall_seconds": time.time() - t0}
    (out / "base_tables_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    logger.info("controls %s", controls)
    if not limit and not all(controls.values()):
        logger.error("positive control failed; later steps must not run")
        return 4
    return 0


def self_test() -> bool:
    """Tiny corpus with known answers, plus a negative case (a key outside the base)."""
    ok = True
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        def idx(repo, rule, sha, ts, ns=0):
            return {"revision_id": f"{repo}::{rule}::{sha}", "repo": repo, "rule_name": rule, "commit_sha": sha,
                    "timestamp": ts, "deltas": {"Delta_Ns": ns, "Delta_M": 0, "Delta_RDA": 0.0, "Delta_V": 0.0},
                    "ast_node_mutations": {}}
        recs = [idx("a/x", "r1", f"s{i}", f"2020-01-0{i+1}", ns=i % 2) for i in range(6)]
        recs += [idx("b/y", "r2", "t1", "2020-02-01"), idx("b/y", "r3", "t1", "2020-02-01")]
        (td / "idx.jsonl").write_text("\n".join(json.dumps(r) for r in recs), encoding="utf-8")
        (td / "idx_other.jsonl").write_text("\n".join(json.dumps(r) for r in recs[:-1]), encoding="utf-8")
        ct = [{"revision_id": r["revision_id"], "repo": r["repo"], "change_type_v2": "metadata_only"} for r in recs]
        ct.append({"revision_id": "z/z::q::u", "repo": "z/z", "change_type_v2": "strings_only"})
        (td / "ct.jsonl").write_text("\n".join(json.dumps(r) for r in ct), encoding="utf-8")
        met = [{"RepoName": r["repo"], "RuleName": r["rule_name"], "CommitSha": r["commit_sha"],
                "Timestamp": r["timestamp"], "Deltas": r["deltas"]} for r in recs]
        met.append(dict(met[0]))  # duplicate line: first record wins
        (td / "met.jsonl").write_text("\n".join(json.dumps(r) for r in met), encoding="utf-8")
        (td / "labels.json").write_text(json.dumps([{"repo": "a/x", "label": "hand-maintained"}]), encoding="utf-8")
        pd.DataFrame([{"commit_sha": "t1", "n_rules_total": 2, "n_rules_with_adds": 2, "n_shared_string_groups": 1,
                       "top_string": "s", "top_string_n_rules": 2, "top_string_coverage": 1.0,
                       "top_string_type": "text", "top_match_type": "exact",
                       "has_mass_propagation": True}]).to_csv(td / "ioc.csv", index=False)
        args = argparse.Namespace(dedup_index=td / "idx.jsonl", other_index=td / "idx_other.jsonl",
                                  change_type=td / "ct.jsonl", metrics=td / "met.jsonl", labels=td / "labels.json",
                                  ioc_csv=td / "ioc.csv", out_dir=td / "out", limit_lines=None)
        rc = run(args)
        if rc != 3:  # the other copy is missing a key, so the key sets differ and index check must abort
            logger.error("self-test FAIL: unequal copies should abort with 3, got %s", rc)
            ok = False
        args.other_index = td / "idx.jsonl"
        args.limit_lines = 100  # skip the production-count controls
        rc = run(args)
        b1 = pd.read_csv(td / "out" / "per_repo_rq1_counts.csv")
        lin = pd.read_pickle(td / "out" / "lineage_table.pkl")
        b3 = pd.read_csv(td / "out" / "commit_table.csv")
        checks = {
            "rc0": rc == 0,
            "b1_group_hand": int(b1[b1.repo == "a/x"]["revisions"].iloc[0]) == 6
            and b1[b1.repo == "a/x"]["group"].iloc[0] == "hand_maintained",
            "b1_below": b1[b1.repo == "b/y"]["group"].iloc[0] == "below_threshold",
            "b1_outside": int(b1[b1.repo == "z/z"]["outside_base"].iloc[0]) == 1,
            "b2_one_lineage_6": lin["lineage_id"].nunique() == 1 and len(lin) == 6,
            "b3_repo": b3["repo"].iloc[0] == "b/y",
            "proxy": int(b1[b1.repo == "a/x"]["proxy_counts"].iloc[0]) == 3,
        }
        for name, passed in checks.items():
            if not passed:
                logger.error("self-test FAIL: %s", name)
                ok = False
    if ok:
        logger.info("build_analysis_tables self-test PASSED")
    return ok


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dedup-index", type=Path)
    p.add_argument("--other-index", type=Path, default=None, help="second copy, compared with --dedup-index")
    p.add_argument("--change-type", type=Path)
    p.add_argument("--metrics", type=Path)
    p.add_argument("--labels", type=Path)
    p.add_argument("--ioc-csv", type=Path)
    p.add_argument("--out-dir", type=Path)
    p.add_argument("--limit-lines", type=int, default=None, help="trial run: read only the first N lines of each big file")
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.self_test:
        sys.exit(0 if self_test() else 1)
    sys.exit(run(args))


if __name__ == "__main__":
    main()
