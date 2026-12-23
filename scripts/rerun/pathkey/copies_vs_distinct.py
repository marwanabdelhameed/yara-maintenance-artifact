"""Exact split of the records a file-path key adds over (RepoName, RuleName, CommitSha): per group, records beyond
the first are either identical copies (same child strings, condition and meta as an earlier file in the group) or
genuinely different rule versions. Prints totals and the top repositories."""
import hashlib
import json
from collections import defaultdict

import sys
from pathlib import Path
EVO = str(Path(__file__).resolve().parents[3] / "data" / "processed" / "rules_dataset_evolution.jsonl") if len(sys.argv) < 2 else sys.argv[1]
groups = defaultdict(list)
with open(EVO, encoding="utf-8") as f:
    for line in f:
        r = json.loads(line)
        c = r.get("RawChild") or {}
        h = hashlib.md5(json.dumps({k: c.get(k) for k in ("raw_strings", "raw_condition", "raw_meta")},
                                   sort_keys=True).encode()).hexdigest()
        groups[(r["RepoName"], r["RuleName"], r["CommitSha"])].append((r.get("FilePath"), h))
copies = defaultdict(int)
distinct = defaultdict(int)
for (repo, _, _), v in groups.items():
    if len({fp for fp, _ in v}) < 2:
        continue
    extra = len(v) - 1
    n_hash = len({h for _, h in v})
    distinct[repo] += n_hash - 1
    copies[repo] += extra - (n_hash - 1)
tc, td = sum(copies.values()), sum(distinct.values())
print(f"extra records {tc + td}: identical copies {tc} ({100 * tc / (tc + td):.1f}%), distinct versions {td}")
for repo in sorted(set(copies) | set(distinct), key=lambda k: -(copies[k] + distinct[k]))[:6]:
    print(f"  {repo}: copies {copies[repo]}, distinct {distinct[repo]}")
print("groups (repo, rule, sha):", len(groups))
