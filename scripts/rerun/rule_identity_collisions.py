"""How often does one repository-local rule name live in more than one file?

The genealogy keys a lineage on (RepoName, RuleName) and deduplicates revisions
on (RepoName, RuleName, CommitSha), with no file path. The raw extraction
(`scripts/pipeline/rule_aware_diffing.py::process_repository`) pairs parent and
child WITHIN one file and writes `FilePath` on every record of
`rules_dataset_evolution.jsonl`, so the path is recoverable there.

Pass 1 streams the evolution file reading only the fields before "RawParent"
(the 8.8 GB file is never fully parsed) and measures, per repository:
  (1) rule names seen in >1 distinct FilePath at any time;
  (2) rule names with a SIMULTANEOUS collision: >=2 distinct FilePaths carry a
      revision of that name under the same CommitSha (both files changed it in
      one commit). The extraction records only changed rules, so this is a
      LOWER bound on co-existence; (2b) adds names whose per-file revision
      time spans overlap (a looser, inferred co-existence bound);
  (3) the share of the dedup revisions (rule_revision_index_dedup.jsonl) and
      of the lineages with >= --min-lineage revisions that those names touch.
Pass 2 (--relabel) re-parses only the colliding-key records and applies
utils.anatomy.classify_change_type_v2 to each file's record, reporting how
often the RQ1 label depends on which file's record "first-record-wins" kept.

`rules_dataset_evolution.jsonl` and `rule_revision_index_dedup.jsonl` are two
of the four large processed datasets this repository does not ship (see
DATA.md). If they are not present under `data/processed/`, pass `--data-dir`
pointing at a directory that holds them (a local copy of the large
download); `rule_revision_index_dedup.jsonl` alone is also rebuildable with
`scripts/pipeline/build_dedup_index.py`.

Positive control: the number of dedup lineages with >= 6 revisions must equal
--expected-lineages (15,729, the paper's figure); exit 1 otherwise.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import PROCESSED_DIR  # noqa: E402

logger = logging.getLogger(__name__)


def prefix(line: str) -> dict:
    cut = line.find(', "RawParent"')
    return json.loads(line[:cut] + "}") if cut > 0 else json.loads(line)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data-dir", type=Path, default=None,
                    help="directory holding rules_dataset_evolution.jsonl and "
                         "rule_revision_index_dedup.jsonl, if not under data/processed/ "
                         "(e.g. a local copy of the large download)")
    ap.add_argument("--evolution", type=Path, default=None,
                    help="default: <data-dir or data/processed>/rules_dataset_evolution.jsonl")
    ap.add_argument("--dedup-index", type=Path, default=None,
                    help="default: <data-dir or data/processed>/rule_revision_index_dedup.jsonl")
    ap.add_argument("--min-lineage", type=int, default=6)
    ap.add_argument("--expected-lineages", type=int, default=15_729)
    ap.add_argument("--relabel", action="store_true", help="pass 2: v2 label per file for colliding keys")
    ap.add_argument("--out-json", type=Path, default=None)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    source_dir = args.data_dir or PROCESSED_DIR
    evolution = args.evolution or (source_dir / "rules_dataset_evolution.jsonl")
    dedup_index = args.dedup_index or (source_dir / "rule_revision_index_dedup.jsonl")

    name_paths: dict[tuple, set] = defaultdict(set)
    key_paths: dict[tuple, set] = defaultdict(set)
    span: dict[tuple, list] = {}  # (repo, rule, path) -> [min_ts, max_ts]
    n = 0
    with evolution.open(encoding="utf-8") as fh:
        for line in fh:
            r = prefix(line)
            repo, rule, path, sha, ts = r["RepoName"], r["RuleName"], r["FilePath"], r["CommitSha"], r["Timestamp"]
            name_paths[(repo, rule)].add(path)
            key_paths[(repo, rule, sha)].add(path)
            s = span.get((repo, rule, path))
            if s is None:
                span[(repo, rule, path)] = [ts, ts]
            else:
                s[0], s[1] = min(s[0], ts), max(s[1], ts)
            n += 1
            if n % 500_000 == 0:
                logger.info("%d records", n)
    names = len(name_paths)
    multi = {k for k, v in name_paths.items() if len(v) > 1}
    sim_keys = {k for k, v in key_paths.items() if len(v) > 1}
    sim_names = {(k[0], k[1]) for k in sim_keys}
    overlap = set()
    for k in multi:
        spans = sorted(span[(k[0], k[1], p)] for p in name_paths[k])
        if any(spans[i + 1][0] <= spans[i][1] for i in range(len(spans) - 1)):
            overlap.add(k)
    overlap |= sim_names
    pct = lambda a, b: round(100 * a / b, 2) if b else 0.0  # noqa: E731
    print(f"evolution records {n:,}; distinct repo::rule::sha keys {len(key_paths):,}")
    print(f"repo-local rule names {names:,}")
    print(f"(1) in >1 file at any time      {len(multi):,} ({pct(len(multi), names)}%)")
    print(f"(2) simultaneous (same commit)  {len(sim_names):,} ({pct(len(sim_names), names)}%); keys {len(sim_keys):,}")
    print(f"(2b) overlapping file spans     {len(overlap):,} ({pct(len(overlap), names)}%)")

    # dedup population
    lin: Counter = Counter()
    dedup_n = 0
    rev_multi = rev_sim_name = rev_sim_key = rev_overlap = 0
    kept_path: dict[tuple, str] = {}
    with dedup_index.open(encoding="utf-8") as fh:
        for line in fh:
            d = json.loads(line)
            nk, kk = (d["repo"], d["rule_name"]), (d["repo"], d["rule_name"], d["commit_sha"])
            dedup_n += 1
            lin[nk] += 1
            rev_multi += nk in multi
            rev_sim_name += nk in sim_names
            rev_overlap += nk in overlap
            if kk in sim_keys:
                rev_sim_key += 1
                kept_path[kk] = d.get("file_path")
    long = {k for k, c in lin.items() if c >= args.min_lineage}
    dedup_names = len(lin)
    print(f"\ndedup revisions {dedup_n:,}; dedup rule names {dedup_names:,}; lineages >= {args.min_lineage}: {len(long):,}")
    for label, s in (("multi-file", multi), ("simultaneous", sim_names), ("overlap", overlap)):
        print(f"  dedup names {label}: {len(s & set(lin)):,} ({pct(len(s & set(lin)), dedup_names)}%)")
    print(f"(3) revisions of multi-file names {rev_multi:,} ({pct(rev_multi, dedup_n)}%)")
    print(f"    revisions of simultaneous names {rev_sim_name:,} ({pct(rev_sim_name, dedup_n)}%)")
    print(f"    revisions of overlap names {rev_overlap:,} ({pct(rev_overlap, dedup_n)}%)")
    print(f"    revisions whose own key collapses >=2 files {rev_sim_key:,} ({pct(rev_sim_key, dedup_n)}%)")
    lm, ls, lo = len(long & multi), len(long & sim_names), len(long & overlap)
    print(f"    lineages>={args.min_lineage} multi-file {lm:,} ({pct(lm, len(long))}%), "
          f"simultaneous {ls:,} ({pct(ls, len(long))}%), overlap {lo:,} ({pct(lo, len(long))}%)")

    by_repo_sim = Counter(k[0] for k in sim_names)
    by_repo_names = Counter(k[0] for k in name_paths)
    by_repo_keys = Counter(k[0] for k in sim_keys)
    print("\n(4) top repositories by simultaneous-collision names")
    top = []
    for repo, c in by_repo_sim.most_common(5):
        top.append({"repo": repo, "sim_names": c, "names": by_repo_names[repo], "sim_keys": by_repo_keys[repo]})
        print(f"  {repo}: {c:,} of {by_repo_names[repo]:,} names ({pct(c, by_repo_names[repo])}%); {by_repo_keys[repo]:,} keys")
    print(f"  repositories with >=1 simultaneous collision: {len(by_repo_sim)} of {len(by_repo_names)}")
    files_per_key = Counter(len(v) for v in key_paths.values() if len(v) > 1)
    print(f"  files per colliding key: {dict(sorted(files_per_key.items())[:8])}")

    relabel = {}
    if args.relabel:
        from utils.anatomy import classify_change_type_v2  # noqa: E402
        labels: dict[tuple, dict] = defaultdict(dict)
        with evolution.open(encoding="utf-8") as fh:
            for line in fh:
                r = prefix(line)
                kk = (r["RepoName"], r["RuleName"], r["CommitSha"])
                if kk not in sim_keys or r["FilePath"] in labels[kk]:
                    continue
                full = json.loads(line)
                labels[kk][r["FilePath"]] = classify_change_type_v2(full.get("RawParent"), full.get("RawChild"))["change_type_v2"]
        in_dedup = [k for k in sim_keys if k in kept_path]
        differ = sum(1 for k in in_dedup if len(set(labels[k].values())) > 1)
        relabel = {"colliding_dedup_keys": len(in_dedup), "label_depends_on_file": differ}
        print(f"\nrelabel: {differ:,} of {len(in_dedup):,} colliding dedup keys ({pct(differ, len(in_dedup))}%) "
              f"get a different RQ1 v2 label depending on which file's record is kept "
              f"({pct(differ, dedup_n)}% of all dedup revisions)")

    if args.out_json:
        args.out_json.write_text(json.dumps({
            "evolution_records": n, "names": names, "multi_file": len(multi), "simultaneous": len(sim_names),
            "simultaneous_keys": len(sim_keys), "overlap": len(overlap), "dedup_revisions": dedup_n,
            "rev_multi": rev_multi, "rev_sim_name": rev_sim_name, "rev_sim_key": rev_sim_key,
            "lineages": len(long), "lineages_multi": lm, "lineages_sim": ls, "lineages_overlap": lo,
            "top5": top, "relabel": relabel}, indent=2), encoding="utf-8", newline="\n")
    ok = len(long) == args.expected_lineages
    print("CONTROL lineages:", "PASS" if ok else f"FAIL ({len(long)} != {args.expected_lineages})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
