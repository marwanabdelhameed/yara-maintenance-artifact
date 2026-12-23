"""Assign a FilePath to every metrics row by a within-(repo, rule, sha) content join.

In all 89,937 multi-row 3-keys, the number of metrics rows equals the number of evolution files, so each
metrics row is one file's record. Assignment per group:
  - match rows to files on (Ns_parent, Ns_child) signature (calibrated 3000/3000);
  - a group is SOUND when the row-signature multiset equals the file-signature multiset and, for every
    signature shared by 2+ files, the metrics rows carrying it are byte-identical (so any assignment among
    those files yields the same data);
  - otherwise AMBIGUOUS: rows are still assigned greedily by signature (then leftovers in file order) and
    counted, so the RQ2 result can be read with its ambiguity share.
Also checks: evolution records whose 3-key is in the metrics set == metrics rows (set-level 1:1).
Writes <out-dir>/metrics_filepath.txt (one path per metrics row, in order) and assign_paths.json.

Usage
-----
    python scripts/rerun/pathkey/assign_paths.py
"""
import argparse
import ast
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from utils.paths import PROCESSED_DIR, RERUN_DIR  # noqa: E402

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--data-dir", type=Path, default=PROCESSED_DIR,
                     help="directory holding rules_metrics_deltas_fixed.jsonl and rules_dataset_evolution.jsonl")
parser.add_argument("--out-dir", type=Path, default=RERUN_DIR / "pathkey",
                     help="where to write metrics_filepath.txt and assign_paths.json")
args = parser.parse_args()

P = str(args.data_dir) + "/"
OUT = args.out_dir
OUT.mkdir(parents=True, exist_ok=True)


def as_dict(v):
    if isinstance(v, dict):
        return v
    try:
        return ast.literal_eval(v)
    except (ValueError, SyntaxError):
        return {}


grp = defaultdict(list)  # k3 -> [(row_index, sig, raw_line)]
n_rows = 0
with open(P + "rules_metrics_deltas_fixed.jsonl", encoding="utf-8") as fm:
    for i, lm in enumerate(fm):
        m = json.loads(lm); n_rows += 1
        grp[(m["RepoName"], m["RuleName"], m["CommitSha"])].append(
            (i, (as_dict(m["Metrics_Parent"]).get("Ns"), as_dict(m["Metrics_Child"]).get("Ns")), lm.strip()))
FIELD = {k: re.compile(r'"%s": ("(?:[^"\\]|\\.)*")' % k) for k in ("RepoName", "RuleName", "FilePath", "CommitSha")}
files = defaultdict(list)  # k3 -> [(path, sig)]
evo_in = 0
with open(P + "rules_dataset_evolution.jsonl", encoding="utf-8") as f:
    for line in f:
        h = line[:20000]
        t = {k: json.loads(rx.search(h).group(1)) for k, rx in FIELD.items()}
        k3 = (t["RepoName"], t["RuleName"], t["CommitSha"])
        if k3 not in grp:
            continue
        evo_in += 1
        if len(grp[k3]) == 1:
            files[k3].append((t["FilePath"], None))
        else:
            d = json.loads(line)
            files[k3].append((t["FilePath"], (len((d.get("RawParent") or {}).get("strings") or []),
                                              len((d.get("RawChild") or {}).get("strings") or []))))
paths = [None] * n_rows
st = Counter()
for k3, rows in grp.items():
    fl = files.get(k3, [])
    if len(rows) != len(fl):
        st["groups_rows_ne_files"] += 1
    if len(rows) == 1:
        if fl:
            paths[rows[0][0]] = fl[0][0]
        st["single_groups"] += 1
        continue
    rs, fs = Counter(r[1] for r in rows), Counter(x[1] for x in fl)
    sound = rs == fs
    if sound:
        for s, c in fs.items():
            if c > 1 and len({r[2] for r in rows if r[1] == s}) > 1:
                sound = False; break
    st["multi_sound" if sound else "multi_ambiguous"] += 1
    st["rows_sound" if sound else "rows_ambiguous"] += len(rows)
    pool = defaultdict(list)
    for p, s in fl:
        pool[s].append(p)
    left = []
    for i, s, _ in rows:
        if pool.get(s):
            paths[i] = pool[s].pop(0)
        else:
            left.append(i)
    rest = [p for v in pool.values() for p in v]
    for i, p in zip(left, rest):
        paths[i] = p
res = {"metrics_rows": n_rows, "evo_records_with_metrics_3key": evo_in, "set_level_1to1": evo_in == n_rows,
       "rows_unassigned": sum(1 for p in paths if p is None),
       "distinct_4keys_after_assignment": len({(k3[0], paths[r[0]], k3[1], k3[2]) for k3, rows in grp.items() for r in rows}),
       **st}
with open(OUT / "metrics_filepath.txt", "w", encoding="utf-8", newline="\n") as fh:
    fh.write("\n".join(p or "" for p in paths) + "\n")
(OUT / "assign_paths.json").write_text(json.dumps(res, indent=2), encoding="utf-8", newline="\n")
print(json.dumps(res))
