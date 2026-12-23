"""Index-grain numbers of the paper under the old key and the path key, in one pass.

Streams rule_revision_index.jsonl (row-aligned with rules_metrics_deltas_fixed.jsonl, check_align.py)
together with metrics_filepath.txt (the FilePath assigned to every metrics row, assign_paths.py).
  old   first row per (repo, rule, sha)        -- the same 804,476 rows as rule_revision_index_dedup.jsonl
  path  first row per (repo, path, rule, sha)  -- 1,366,512 (every row)
Per variant:
  - population split + count/AST proxy + hand-maintained median/IQR: functions imported unchanged from
    scripts/analysis/rq1_anatomy_split.py (classify_revision_v1, label_group, summarize, quantile_summary,
    detection_logic_pct); labels from data/manifests/repository_maintenance_labels.json.
  - bulk-producer, program-generated-or-aggregator and largest-repository shares (bulk_producer_shares.py logic).
  - Table III operation counts and metadata-key counts: clean_key and counter logic of
    scripts/rerun/figures/rq1_meta_details_dedup.py.
  - distinct commits, active repositories, repositories with >= 100 revisions.
  - RQ3 intent sample (output key rq4): per-commit feature lists for the 100 annotated shas (scripts/rerun/rq3_100.features), then
    the Malware Evolution / False Positive Suppression alignment with the adjudicated labels and
    rule additions/removals from the commit diffs (rq3_100.diff_rule_changes, unchanged).
Writes <out-dir>/index_pass.json. Old-key values are compared with the values reported in the
paper and written as booleans under old_key_controls.

Needs <out-dir>/metrics_filepath.txt (assign_paths.py) and, in --data-dir, the un-deduplicated
rule_revision_index.jsonl (1.6 GB; shipped gzipped and split under data/large/, restored by
scripts/utils/restore_large_files.py, see DATA.md).

Usage
-----
    python scripts/rerun/pathkey/index_pass.py --data-dir <dir with rule_revision_index.jsonl>
"""
import argparse
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

PKG = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PKG / "scripts")); sys.path.insert(0, str(PKG / "scripts/analysis"))
sys.path.insert(0, str(PKG / "scripts/rerun")); sys.path.insert(0, str(PKG / "scripts/rerun/figures"))
from utils.paths import PROCESSED_DIR, RERUN_DIR  # noqa: E402
import rq1_anatomy_split as split  # noqa: E402
from rq1_meta_details_dedup import clean_key  # noqa: E402
import rq3_100  # noqa: E402
from human_kappa import read_labels  # noqa: E402

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--data-dir", type=Path, default=PROCESSED_DIR,
                     help="directory holding rule_revision_index.jsonl and rules_metrics_deltas_fixed.jsonl")
parser.add_argument("--out-dir", type=Path, default=RERUN_DIR / "pathkey",
                     help="directory holding metrics_filepath.txt, and where index_pass.json is written")
args = parser.parse_args()

P = str(args.data_dir) + "/"
OUT = args.out_dir
OUT.mkdir(parents=True, exist_ok=True)
BULK = ("roadwy/DefenderYara", "HydraDragonAntivirus/HydraDragonPlatform")

labels = split.load_labels(PKG / "data/manifests/repository_maintenance_labels.json")
task = [json.loads(x) for x in open(PKG / "data/annotations/round2/validation_task_100.jsonl", encoding="utf-8") if x.strip()]
shas100 = {t["commit_sha"] for t in task}
paths = (OUT / "metrics_filepath.txt").read_text(encoding="utf-8").splitlines()

V = ("old", "path")
seen = {v: set() for v in V}
repo_cat = {v: defaultdict(Counter) for v in V}
ops = {v: Counter() for v in V}
mkeys = {v: Counter() for v in V}
commits = {v: set() for v in V}
revs100 = {v: defaultdict(list) for v in V}
n = 0
with open(P + "rule_revision_index.jsonl", encoding="utf-8") as fi:
    for i, line in enumerate(fi):
        r = json.loads(line); n += 1
        k3 = (r["repo"], r["rule_name"], r["commit_sha"])
        k4 = (r["repo"], paths[i], r["rule_name"], r["commit_sha"])
        sel = []
        if k3 not in seen["old"]:
            seen["old"].add(k3); sel.append("old")
        if k4 not in seen["path"]:
            seen["path"].add(k4); sel.append("path")
        if not sel:
            continue
        cat = split.classify_revision_v1(r.get("deltas", {}) or {}, r.get("ast_node_mutations", {}) or {})
        md = r.get("meta_deltas", {})
        md = md if isinstance(md, dict) else {}
        f = None
        if r["commit_sha"] in shas100:
            f = rq3_100.features(r.get("deltas", {}), r.get("ast_node_mutations", {}), r.get("meta_deltas"), r.get("change_type"))
        for v in sel:
            repo_cat[v][r["repo"]][cat] += 1
            commits[v].add(r["commit_sha"])
            for key, name in (("tags_added", "Tags Added"), ("tags_removed", "Tags Removed"), ("meta_added", "Meta Key Added"),
                              ("meta_removed", "Meta Key Removed"), ("meta_modified", "Meta Key Modified")):
                if md.get(key):
                    ops[v][name] += 1
            for k in (md.get("meta_added", []) or []) + (md.get("meta_removed", []) or []) + (md.get("meta_modified", []) or []):
                mkeys[v][clean_key(k)] += 1
            if f is not None:
                revs100[v][r["commit_sha"]].append(f)
        if n % 200_000 == 0:
            print(f"{n:,}", flush=True)

adj = read_labels(PKG / "data/annotations/round2/adjudicated.xlsx")
rulechg = rq3_100.diff_rule_changes(PKG / "data/annotations/round2/commits")


def any_rev(revs, s, crit):
    return any(x[crit] for x in revs.get(s, []))


res = {"index_rows": n}
for v in V:
    rc = repo_cat[v]
    tot = sum(sum(c.values()) for c in rc.values())
    groups = {g: Counter() for g in split.GROUP_ORDER}
    for repo, c in rc.items():
        groups[split.label_group(repo, labels)].update(c)
    hand = [r for r in rc if split.label_group(r, labels) == "hand_maintained"]
    hand_det = [split.detection_logic_pct(rc[r]) for r in hand]
    per_repo = {r: sum(c.values()) for r, c in rc.items()}
    ge100 = sorted(r for r, x in per_repo.items() if x >= 100)
    pg_agg = [r for r in rc if split.label_group(r, labels) in ("aggregator", "program_generated")]
    largest = max(per_repo, key=per_repo.get)
    revs = revs100[v]
    me = [s for s, l in adj.items() if l == "Malware Evolution"]
    fps = [s for s, l in adj.items() if l == "False Positive Suppression"]
    sizes = sorted((len(revs.get(s, [])) for s in shas100), reverse=True)
    res[v] = {
        "revisions": tot,
        "distinct_commits": len(commits[v]),
        "active_repos": len(rc),
        "repos_ge100": len(ge100),
        "repos_ge100_unlabeled": [r for r in ge100 if r not in labels],
        "labeled_below100": sorted(r for r in labels if per_repo.get(r, 0) < 100),
        "population_repos": {g: sum(1 for r in rc if split.label_group(r, labels) == g) for g in split.GROUP_ORDER},
        "populations": {g: split.summarize(g, groups[g]) for g in split.GROUP_ORDER},
        "population_share_pct": {g: round(100 * sum(groups[g].values()) / tot, 1) for g in split.GROUP_ORDER},
        "infection_scanner_revisions": per_repo.get(split.INFECTION_SCANNER, 0),
        "hand_detection_logic_quartiles": split.quantile_summary(hand_det),
        "bulk_two": {"revisions": sum(per_repo.get(r, 0) for r in BULK),
                     "pct": round(100 * sum(per_repo.get(r, 0) for r in BULK) / tot, 1)},
        "pg_or_agg": {"repos": len(pg_agg), "revisions": sum(per_repo[r] for r in pg_agg),
                      "pct": round(100 * sum(per_repo[r] for r in pg_agg) / tot, 1)},
        "largest_repo": {"repo": largest, "revisions": per_repo[largest], "pct": round(100 * per_repo[largest] / tot, 1)},
        "meta_ops": dict(ops[v]),
        "meta_keys_top10": mkeys[v].most_common(10),
        "rq4": {"records": sum(len(revs.get(s, [])) for s in shas100), "largest_two": sizes[:2],
                "largest_two_share_pct": round(100 * sum(sizes[:2]) / max(1, sum(sizes)), 1),
                "me_align": [sum(1 for s in me if any_rev(revs, s, "Ns_increased") or rulechg.get(s, {}).get("rules_added", 0) > 0), len(me)],
                "fps_align": [sum(1 for s in fps if any_rev(revs, s, "Ns_decreased") or any_rev(revs, s, "condition_changed")
                                  or rulechg.get(s, {}).get("rules_removed", 0) > 0), len(fps)]},
    }
o = res["old"]
controls = {
    "revisions_804476": o["revisions"] == 804_476,
    "agg_332849": o["populations"]["aggregator"]["revisions"] == 332_849,
    "pg_406492": o["populations"]["program_generated"]["revisions"] == 406_492,
    "hand_64072": o["populations"]["hand_maintained"]["revisions"] == 64_072,
    "below_1063": o["populations"]["below_threshold"]["revisions"] == 1_063,
    "proxy_0.6_32.3_6.0_32.2": [o["populations"][g]["detection_logic_pct_v1_count_based"] for g in split.GROUP_ORDER] == [0.6, 32.3, 6.0, 32.2],
    "median_13.4_4.1_20.2": [o["hand_detection_logic_quartiles"][k] for k in ("median", "q1", "q3")] == [13.4, 4.1, 20.2],
    "bulk_28.9": o["bulk_two"]["pct"] == 28.9, "pgagg_91.9": o["pg_or_agg"]["pct"] == 91.9,
    "largest_40.9": o["largest_repo"]["pct"] == 40.9,
    "meta_ops": o["meta_ops"] == {"Meta Key Modified": 636_502, "Meta Key Added": 36_185, "Meta Key Removed": 12_136,
                                  "Tags Added": 1_593, "Tags Removed": 1_036},
    "source_url_303488_license_298479": dict(o["meta_keys_top10"]).get("source_url") == 303_488 and dict(o["meta_keys_top10"]).get("license_url") == 298_479,
    "commits_2397": o["distinct_commits"] == 2_397, "active_125": o["active_repos"] == 125,
    "infection_26034": o["infection_scanner_revisions"] == 26_034,
    "rq4_6909_4191_951": [o["rq4"]["records"]] + o["rq4"]["largest_two"] == [6_909, 4_191, 951],
    "rq4_me_52_56_fps_10_13": o["rq4"]["me_align"] == [52, 56] and o["rq4"]["fps_align"] == [10, 13],
}
res["old_key_controls"] = controls
(OUT / "index_pass.json").write_text(json.dumps(res, indent=1), encoding="utf-8", newline="\n")
print(json.dumps(controls, indent=1))
print(json.dumps(res["path"], indent=1)[:6000])
