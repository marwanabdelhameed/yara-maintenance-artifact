"""Check whether rule_revision_index.jsonl is row-aligned with rules_metrics_deltas_fixed.jsonl.
Compares repo, rule, sha, timestamp, metrics_parent, metrics_child, deltas per line. This
alignment is what lets build_keys.py and index_pass.py attach a FilePath to each metrics row
by position instead of by a slower content join.

Usage
-----
    python scripts/rerun/pathkey/check_align.py --data-dir <dir with rule_revision_index.jsonl>
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from utils.paths import PROCESSED_DIR  # noqa: E402

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--data-dir", type=Path, default=PROCESSED_DIR,
                     help="directory holding rule_revision_index.jsonl and rules_metrics_deltas_fixed.jsonl")
args = parser.parse_args()

P = str(args.data_dir) + "/"
a = open(P + "rule_revision_index.jsonl", encoding="utf-8")
b = open(P + "rules_metrics_deltas_fixed.jsonl", encoding="utf-8")
n = mism = 0; first = None
for la, lb in zip(a, b):
    n += 1
    x = json.loads(la); y = json.loads(lb)
    ok = (x["repo"] == y["RepoName"] and x["rule_name"] == y["RuleName"] and x["commit_sha"] == y["CommitSha"]
          and x["timestamp"] == y["Timestamp"] and x["metrics_parent"] == y["Metrics_Parent"]
          and x["metrics_child"] == y["Metrics_Child"] and x["deltas"] == y["Deltas"]
          and x["meta_deltas"] == y["Meta_Deltas"] and x["ast_node_mutations"] == y["AST_Node_Mutations"])
    if not ok:
        mism += 1
        if first is None: first = n
ra = sum(1 for _ in a); rb = sum(1 for _ in b)
print(json.dumps({"compared": n, "mismatch": mism, "first_mismatch_line": first, "extra_idx": ra, "extra_metrics": rb}))
