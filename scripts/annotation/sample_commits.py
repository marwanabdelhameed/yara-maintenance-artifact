"""Draw the random sample of rule-touching commits used for intent labeling.

The sample is 100 commits drawn with seed 0 from the hand-maintained frame, at most 10 per
repository, excluding the commits listed in data/annotations/validation_gold.jsonl.

Frame: repositories classed hand-maintained by an automation census (an external input, listed in
DATA.md rather than shipped in this package), minus the non-malware ruleset
uvasoftware/yara-language-nsfw; commits = distinct commit_sha per repo in
rule_revision_index_dedup.jsonl (commits that changed at least one rule). Output:
data/annotations/round2/validation_task_100.jsonl (commit_sha, repo, message, example_rule, plus date
and rules_touched) and validation_task_100.frame.json (frame size, cap, seed, per-repository counts).
Both are shipped, so a replicator does not need to re-run this script to use the annotation data.

Usage: python sample_commits.py [--n 100] [--cap 10] [--seed 0]
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import random
import sqlite3
from collections import defaultdict
from pathlib import Path

logger = logging.getLogger(__name__)
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
CENSUS = Path("EXTERNAL/automation_census.csv")  # not shipped; see the module docstring
INDEX = PACKAGE_ROOT / "data" / "processed" / "rule_revision_index_dedup.jsonl"
DB = Path("EXTERNAL/yara_repos.db")  # not shipped; see the module docstring
GOLD = PACKAGE_ROOT / "data" / "annotations" / "validation_gold.jsonl"
EXCLUDE_REPOS = {"uvasoftware/yara-language-nsfw"}


def hand_maintained() -> list[str]:
    with open(CENSUS, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    return sorted(r["repo"] for r in rows if r["class"] == "hand-maintained" and r["repo"] not in EXCLUDE_REPOS)


def commits_per_repo(repos: set[str]) -> dict[str, dict[str, dict]]:
    out: dict[str, dict[str, dict]] = defaultdict(dict)
    with open(INDEX, encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            if r["repo"] not in repos:
                continue
            c = out[r["repo"]].setdefault(r["commit_sha"], {"rules": 0, "example_rule": r["rule_name"],
                                                             "date": str(r.get("timestamp", ""))[:10],
                                                             "message": r.get("message", "")})
            c["rules"] += 1
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--cap", type=int, default=10)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default=str(PACKAGE_ROOT / "data" / "annotations" / "round2" / "validation_task_100.jsonl"))
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    repos = hand_maintained()
    done = {json.loads(l)["commit_sha"] for l in GOLD.read_text(encoding="utf-8").splitlines() if l.strip()}
    frame = commits_per_repo(set(repos))
    total = sum(len(v) for v in frame.values())
    logger.info("frame: %d repositories, %d rule-touching commits, %d already labeled", len(repos), total, len(done))
    rng = random.Random(args.seed)
    pool: list[tuple[str, str]] = []
    for repo in repos:
        shas = sorted(s for s in frame[repo] if s not in done)
        rng.shuffle(shas)
        pool.extend((repo, s) for s in shas[: args.cap])
    rng.shuffle(pool)
    pick = pool[: args.n]
    con = sqlite3.connect(DB)
    cur = con.cursor()
    ids = {r: i for i, r in cur.execute("select id, repository from repositories").fetchall()}
    rows = []
    for repo, sha in sorted(pick):
        c = frame[repo][sha]
        msg = c["message"]
        if not msg and ids.get(repo) is not None:
            m = cur.execute("select message from commits where repo_id=? and commit_hash=?", (ids[repo], sha)).fetchone()
            msg = m[0] if m else ""
        rows.append({"commit_sha": sha, "repo": repo, "message": (msg or "").strip(), "example_rule": c["example_rule"],
                     "date": c["date"], "rules_touched": c["rules"]})
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    per_repo = defaultdict(int)
    for r in rows:
        per_repo[r["repo"]] += 1
    summary = {"frame_repos": len(repos), "frame_commits": total, "cap": args.cap, "seed": args.seed, "n": len(rows),
               "per_repo": dict(sorted(per_repo.items())), "frame_per_repo": {r: len(frame[r]) for r in repos}}
    with open(str(args.out).replace(".jsonl", ".frame.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(summary, fh, indent=1)
    logger.info("sampled %d commits from %d repositories; per repo: %s", len(rows), len(per_repo), dict(per_repo))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
