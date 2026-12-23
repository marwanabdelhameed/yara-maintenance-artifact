"""Evolution-file numbers of the paper under the old key and the path (join) key.

One streaming pass over rules_dataset_evolution.jsonl. Population selection:
  old   first record per (repo, rule, sha) whose 3-key is in the metrics dedup set (804,476)
  join  records whose (repo, path, rule, sha) is a metrics row's 4-key (metrics_filepath.txt; 1,366,512)
Computes per variant:
  - Table II v2 counts (utils.anatomy.classify_change_type_v2) -- feeds the RQ1 anatomy figure;
  - cosmetic composition: share of cosmetic_only records where no parsed field (strings, condition_terms,
    metadata, includes) differs (the paper reports 89%);
  - Table V added-string profile: rq2_added_strings_dedup.analyze_added_strings, unchanged;
  - RQ3 full summary as rq2_ioc_propagation_dedup.main computes it (exact/quasi split, mass share, mean rules
    per mass event, top-type counts) and the global shared-string table (all strings) plus a variant counting
    only mass-propagation commits; rule identity "path::rule" under the join key;
  - parser failure: evolution units in repositories with >=1 surviving revision, minus those surviving
    (the paper reports 887,123 units and 9.32%).
Writes <out-dir>/evo_pass2.json and rq3_global_{old,join}.csv.

Needs <out-dir>/keys.pkl (build_keys.py) and metrics_filepath.txt (assign_paths.py) to already
exist; run those two first.

Usage
-----
    python scripts/rerun/pathkey/evo_pass2.py
"""
import argparse
import json
import pickle
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parents[2]  # scripts/rerun/pathkey/ -> scripts/
sys.path.insert(0, str(SCRIPTS_DIR)); sys.path.insert(0, str(SCRIPTS_DIR / "rerun"))
from utils.anatomy import classify_change_type_v2  # noqa: E402
from utils.paths import PROCESSED_DIR, RERUN_DIR  # noqa: E402
import rq2_ioc_propagation_dedup as ioc  # noqa: E402
import rq2_added_strings_dedup as addm  # noqa: E402

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--data-dir", type=Path, default=PROCESSED_DIR,
                     help="directory holding rules_dataset_evolution.jsonl and rules_metrics_deltas_fixed.jsonl")
parser.add_argument("--out-dir", type=Path, default=RERUN_DIR / "pathkey",
                     help="directory holding keys.pkl and metrics_filepath.txt, and where results are written")
args = parser.parse_args()

P = str(args.data_dir) + "/"
OUT = args.out_dir
OUT.mkdir(parents=True, exist_ok=True)
PARSED = {"strings", "condition_terms", "metadata", "includes"}

old3 = pickle.load(open(OUT / "keys.pkl", "rb"))["old"]
paths = (OUT / "metrics_filepath.txt").read_text(encoding="utf-8").splitlines()
join4 = set()
with open(P + "rules_metrics_deltas_fixed.jsonl", encoding="utf-8") as fm:
    for i, lm in enumerate(fm):
        m = json.loads(lm)
        join4.add((m["RepoName"], paths[i], m["RuleName"], m["CommitSha"]))
V = ("old", "join")
v2 = {v: Counter() for v in V}
cos_sig = {v: Counter() for v in V}
typ = {v: Counter() for v in V}; mods = {v: Counter() for v in V}; nadd = Counter()
groups = {v: defaultdict(list) for v in V}
# parser failure: evolution units per repo (old: distinct 3-key; join: distinct 4-key == line), surviving per repo
units = {v: Counter() for v in V}; surv = {v: Counter() for v in V}
seen3u = set(); seen3 = set()
t0 = time.time(); n = 0
with open(P + "rules_dataset_evolution.jsonl", encoding="utf-8") as f:
    for line in f:
        n += 1
        d = json.loads(line)
        repo, rule, path, sha = d["RepoName"], d["RuleName"], d["FilePath"], d["CommitSha"]
        k3 = (repo, rule, sha)
        if k3 not in seen3u:
            seen3u.add(k3); units["old"][repo] += 1
        units["join"][repo] += 1
        sel = []
        if k3 in old3 and k3 not in seen3:
            seen3.add(k3); sel.append("old")
        if (repo, path, rule, sha) in join4:
            sel.append("join")
        if not sel:
            continue
        parent, child = d.get("RawParent") or {}, d.get("RawChild") or {}
        lab = classify_change_type_v2(parent, child)["change_type_v2"]
        sig = None
        if lab == "cosmetic_only":
            sig = frozenset(k for k in set(parent) | set(child)
                            if k not in ("start_line", "stop_line") and parent.get(k) != child.get(k))
        tc, mc, tot, _ = addm.analyze_added_strings([{"RawParent": parent, "RawChild": child}])
        added = ioc.extract_added_strings(parent, child)
        for v in sel:
            surv[v][repo] += 1
            v2[v][lab] += 1
            if sig is not None:
                cos_sig[v][sig] += 1
            typ[v].update(tc); mods[v].update(mc); nadd[v] += tot
            groups[v][sha].append({"repo": repo, "rule": rule if v == "old" else f"{path}::{rule}", "added_strings": added})
        if n % 200_000 == 0:
            print(f"{n:,} lines [{time.time()-t0:.0f}s]", flush=True)

res = {"evo_lines": n}
for v in V:
    cs = cos_sig[v]; ctot = sum(cs.values())
    no_parsed = sum(c for s, c in cs.items() if not (s & PARSED))
    filt = {s: r for s, r in groups[v].items() if 2 <= len(r) <= 100 and sum(1 for x in r if x["added_strings"]) >= 2}
    cdf, gdf = ioc.analyze_all_commits(filt, 0.90, None)
    gdf.to_csv(OUT / f"rq3_global_{v}.csv", index=False)
    mass = {s: filt[s] for s in cdf.loc[cdf["has_mass_propagation"], "commit_sha"]}
    _, gmass = ioc.analyze_all_commits(mass, 0.90, None)
    gmass.to_csv(OUT / f"rq3_global_mass_{v}.csv", index=False)
    total = len(cdf); n_shared = int((cdf["n_shared_string_groups"] > 0).sum()); n_mass = int(cdf["has_mass_propagation"].sum())
    ex = int((cdf["top_match_type"] == "exact").sum()); qu = int((cdf["top_match_type"] == "quasi").sum())
    mr = cdf[cdf["has_mass_propagation"]]
    act = [r for r in units[v] if surv[v][r] > 0]
    u_act = sum(units[v][r] for r in act); s_act = sum(surv[v][r] for r in act)
    res[v] = {
        "revisions": sum(v2[v].values()), "v2_counts": dict(v2[v]),
        "cosmetic": {"total": ctot, "no_parsed_field": no_parsed, "pct": round(100 * no_parsed / ctot, 1)},
        "added_strings": {"total": nadd[v], "types": {k: [c, round(100 * c / nadd[v], 1)] for k, c in typ[v].most_common()},
                          "modifiers": {k: [c, round(100 * c / nadd[v], 1)] for k, c in mods[v].most_common()}},
        "rq3": {"eligible": total, "shared": n_shared, "pct_shared": round(100 * n_shared / total, 1),
                "exact_top": ex, "pct_exact": round(100 * ex / n_shared, 1), "quasi_top": qu,
                "mass": n_mass, "pct_mass": round(100 * n_mass / total, 1),
                "mean_rules_mass": round(float(mr["top_string_n_rules"].mean()), 1),
                "top_type_counts": cdf["top_string_type"].value_counts().to_dict(),
                "max_rules_single_string": int(cdf["top_string_n_rules"].max()),
                "global_top12": gdf.head(12).to_dict("records"), "mass_top12": gmass.head(12).to_dict("records")},
        "parser": {"active_repos": len(act), "units": u_act, "surviving": s_act, "failures": u_act - s_act,
                   "rate_pct": round(100 * (u_act - s_act) / u_act, 2)},
    }
o = res["old"]
res["old_key_controls"] = {
    "v2_531253": o["v2_counts"].get("metadata_only") == 531_253, "cosmetic_89": round(o["cosmetic"]["pct"]) == 89,
    "added_69178": o["added_strings"]["total"] == 69_178,
    "rq3_395_145_106_39_72_5.4": [o["rq3"][k] for k in ("eligible", "shared", "exact_top", "quasi_top", "mass", "mean_rules_mass")] == [395, 145, 106, 39, 72, 5.4],
    "rq3_types_75_57_13": o["rq3"]["top_type_counts"] == {"text": 75, "regex": 57, "byte": 13},
    "parser_887123_9.32": [o["parser"]["units"], o["parser"]["rate_pct"]] == [887_123, 9.32],
}
(OUT / "evo_pass2.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8", newline="\n")
print(json.dumps(res["old_key_controls"], indent=1))
