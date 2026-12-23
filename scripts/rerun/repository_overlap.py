"""Overlap of this corpus with the repository database of the earlier 1,853-repository study.

Matches by repository name and by commit hash. The earlier study's database and repository list are
not part of this package.

Usage:
  python scripts/rerun/repository_overlap.py --db <earlier-study.db> --study-csv <earlier-study.csv> \
      --classification data/manifests/repository_classification.csv \
      --source-list data/manifests/source_repositories.txt \
      --per-repo-csv outputs/rerun/analysis_tables/per_repo_rq1_counts.csv \
      --history data/processed/yara_history_fast.csv \
      --labels data/manifests/repository_maintenance_labels.json --out outputs/rerun/repository_overlap.json
"""
from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

import pandas as pd

logger = logging.getLogger("repository_overlap")


def norm(name: str | None, url: str | None = None) -> str:
    s = (name or "").strip()
    if not s and url:
        s = url.strip().replace("https://github.com/", "").replace("http://github.com/", "")
    s = s.lower().strip("/")
    if s.endswith(".git"):
        s = s[:-4]
    return s


def load_db(db: Path) -> dict:
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro&immutable=1", uri=True)
    cur = con.cursor()
    schema = {name: [c[1] for c in con.execute(f"PRAGMA table_info({name})")]
              for (name,) in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    repos = pd.DataFrame(cur.execute("SELECT id, repository, url, owner, created FROM repositories").fetchall(),
                         columns=["id", "repository", "url", "owner", "created"])
    repos["norm"] = [norm(r, u) for r, u in zip(repos["repository"], repos["url"])]
    hash_to_repos: dict[str, set[int]] = defaultdict(set)
    for rid, h in cur.execute("SELECT repo_id, commit_hash FROM commits"):
        if h:
            hash_to_repos[h.lower()].add(rid)
    per_repo = pd.DataFrame(cur.execute(
        "SELECT repo_id, COUNT(*), MIN(date), MAX(date) FROM commits GROUP BY repo_id").fetchall(),
        columns=["repo_id", "n_commits", "min_date", "max_date"])
    return {"con": con, "schema": schema, "repos": repos, "hash_to_repos": hash_to_repos, "per_repo": per_repo}


def sha_matches(history: pd.DataFrame, hash_to_repos: dict[str, set[int]]) -> pd.DataFrame:
    """Per paper repository: matches under the three rules."""
    history = history.copy()
    history["sha"] = history["sha"].str.lower()
    history["instant"] = pd.to_datetime(history["date"], utc=True, errors="coerce", format="mixed")
    rows = []
    for repo, g in history.groupby("repo"):
        shas = list(dict.fromkeys(g["sha"]))
        counts: Counter = Counter()
        in_db = 0
        any_ids: set[int] = set()
        for s in shas:
            ids = hash_to_repos.get(s)
            if ids:
                in_db += 1
                any_ids |= ids
                counts.update(ids)
        majority_id = None
        if counts:
            top, c = counts.most_common(1)[0]
            if c > len(shas) / 2:
                majority_id = top
        root = g.sort_values(["instant", "sha"]).iloc[0]["sha"]
        root_ids = hash_to_repos.get(root, set())
        rows.append({"repo_norm": norm(repo), "n_shas": len(shas), "n_in_db": in_db, "any_sha": in_db > 0,
                     "any_db_repos": sorted(any_ids), "majority_sha": majority_id is not None,
                     "majority_db_repo": majority_id, "root_commit": bool(root_ids),
                     "root_db_repos": sorted(root_ids)})
    return pd.DataFrame(rows)


def overlap_levels(levels: dict[str, set[str]], db_names: set[str], csv_names: set[str],
                   sha_df: pd.DataFrame, rev_by_repo: dict[str, int]) -> dict:
    out = {}
    s = sha_df.set_index("repo_norm") if len(sha_df) else sha_df
    for name, names in levels.items():
        n = len(names)
        in_hist = {r for r in names if len(sha_df) and r in s.index}
        row = {"n": n, "name_in_db": len(names & db_names), "name_in_csv": len(names & csv_names),
               "with_history_rows": len(in_hist)}
        for rule in ("any_sha", "majority_sha", "root_commit"):
            hit = {r for r in in_hist if bool(s.loc[r, rule])}
            row[rule] = len(hit)
            row[f"{rule}_or_name"] = len(hit | (names & db_names))
        tot = sum(rev_by_repo.get(r, 0) for r in names)
        if tot:
            row["revisions"] = tot
            row["revisions_in_name_overlap"] = sum(rev_by_repo.get(r, 0) for r in names & db_names)
            for rule in ("any_sha", "majority_sha", "root_commit"):
                hit = {r for r in in_hist if bool(s.loc[r, rule])}
                row[f"revisions_{rule}_or_name"] = sum(rev_by_repo.get(r, 0) for r in (hit | (names & db_names)))
        out[name] = row
    return out


def run(db: Path, study_csv: Path, classification: Path, source_list: Path, per_repo_csv: Path, history_csv: Path,
        labels: Path, count_rules: bool = True) -> dict:
    t0 = time.time()
    d = load_db(db)
    repos = d["repos"]
    db_names = set(repos["norm"])
    study = pd.read_csv(study_csv)
    csv_names = {norm(r, u) for r, u in zip(study["repository"], study.get("url", [None] * len(study))) if norm(r, u)}
    cls = pd.read_csv(classification)
    collected = {norm(x) for x in cls["full_name"]}
    source = {norm(x) for x in source_list.read_text(encoding="utf-8").split() if x.strip()}
    b1 = pd.read_csv(per_repo_csv)
    rev = {norm(r): int(n) for r, n in zip(b1["repo"], b1["revisions"])}
    active = {r for r, n in rev.items() if n > 0}
    labeled = {norm(e["repo"]) for e in json.loads(labels.read_text(encoding="utf-8"))}
    hist = pd.read_csv(history_csv, usecols=["repo", "sha", "date"])
    sha_df = sha_matches(hist, d["hash_to_repos"])
    levels = {"collected_403": collected, "source_340": source, "active_source_125": active, "labeled_24": labeled}
    res: dict = {"db_repositories": int(len(repos)), "db_distinct_normalized_names": len(db_names),
                 "csv_rows": int(len(study)), "csv_distinct_names": len(csv_names), "schema": d["schema"],
                 "db_repos_absent_from_csv": sorted(db_names - csv_names),
                 "csv_repos_absent_from_db": sorted(csv_names - db_names),
                 "levels": overlap_levels(levels, db_names, csv_names, sha_df, rev),
                 "total_revisions_base": int(sum(rev.values())),
                 "history_distinct_repo_sha_pairs": int(hist.drop_duplicates(["repo", "sha"]).shape[0]),
                 "history_repos": int(hist["repo"].nunique())}
    res["collected_without_history_rows"] = len(collected) - res["levels"]["collected_403"]["with_history_rows"]
    # database repositories with no match anywhere
    matched_ids: set[int] = set()
    for _, r in sha_df.iterrows():
        if r["any_sha"]:
            matched_ids |= set(r["any_db_repos"])
    name_matched = set(repos.loc[repos["norm"].isin(collected | source | active), "id"])
    unmatched = repos[~repos["id"].isin(matched_ids | name_matched)].merge(
        d["per_repo"], left_on="id", right_on="repo_id", how="left")
    res["db_unmatched"] = {"n": int(len(unmatched)), "created_min": str(unmatched["created"].min()),
                           "created_max": str(unmatched["created"].max()),
                           "commits_total": int(unmatched["n_commits"].fillna(0).sum()),
                           "commit_date_min": str(unmatched["min_date"].min()),
                           "commit_date_max": str(unmatched["max_date"].max())}
    ov = repos[repos["id"].isin(matched_ids | name_matched)].merge(d["per_repo"], left_on="id", right_on="repo_id", how="left")
    res["db_overlapping"] = {"n": int(len(ov)), "commits_total": int(ov["n_commits"].fillna(0).sum()),
                             "commit_date_min": str(ov["min_date"].min()), "commit_date_max": str(ov["max_date"].max())}
    cols_rules = d["schema"].get("rules", [])
    res["rules_table_columns"] = cols_rules
    res["per_commit_rule_state_columns_present"] = [c for c in cols_rules if "parent" in c.lower() or "child" in c.lower()
                                                      or "commit" in c.lower()]
    if count_rules:
        res["rules_row_count"] = int(d["con"].execute("SELECT COUNT(*) FROM rules").fetchone()[0])
    d["con"].close()
    res["wall_seconds"] = time.time() - t0
    return res


def self_test() -> bool:
    ok = True
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        con = sqlite3.connect(td / "t.db")
        con.executescript("""CREATE TABLE repositories(id INTEGER PRIMARY KEY, repository TEXT, url TEXT, owner TEXT, created TEXT);
        CREATE TABLE commits(id INTEGER PRIMARY KEY, repo_id INT, commit_hash TEXT, author TEXT, date TEXT, message TEXT, files_changed TEXT);
        CREATE TABLE rules(id INTEGER PRIMARY KEY, rule_name TEXT, content TEXT, fuzzy_hash TEXT, file_path TEXT, repo_id INT, qa_report_id INT);""")
        dbr = [(i, f"Own{i}/Repo{i}", f"https://github.com/Own{i}/Repo{i}", f"Own{i}", "2015-01-01") for i in range(1, 11)]
        con.executemany("INSERT INTO repositories VALUES(?,?,?,?,?)", dbr)
        for i in range(1, 11):
            for c in range(3):
                con.execute("INSERT INTO commits(repo_id, commit_hash, date) VALUES(?,?,?)", (i, f"{i:02d}{c}" * 13 + "ab", f"2020-01-0{c+1} 10:00:00+01:00"))
        con.commit(); con.close()
        h = lambda i, c: f"{i:02d}{c}" * 13 + "ab"
        rows = [("own1/repo1", h(1, 0), "2020-01-01 09:00:00+00:00"),            # case-different name, same SHAs
                ("newowner/renamed", h(2, 0), "2020-01-01 09:00:00+00:00"),       # renamed: SHAs match db repo 2
                ("newowner/renamed", h(2, 1), "2020-01-02 09:00:00+00:00"),
                ("zzz/fresh", "f" * 40, "2020-01-01 09:00:00+00:00")]             # not in db
        pd.DataFrame(rows, columns=["repo", "sha", "date"]).to_csv(td / "hist.csv", index=False)
        pd.DataFrame({"repo_id": [1, 2], "repository": ["Own1/Repo1", "Own2/Repo2"], "url": ["", ""]}).to_csv(td / "study.csv", index=False)
        pd.DataFrame({"full_name": ["own1/repo1", "newowner/renamed", "zzz/fresh"]}).to_csv(td / "cls.csv", index=False)
        (td / "src.txt").write_text("own1/repo1 newowner/renamed", encoding="utf-8")
        pd.DataFrame({"repo": ["own1/repo1", "newowner/renamed", "zzz/fresh"], "revisions": [10, 5, 1]}).to_csv(td / "b1.csv", index=False)
        (td / "lab.json").write_text(json.dumps([{"repo": "own1/repo1", "label": "hand-maintained"}]), encoding="utf-8")
        res = run(td / "t.db", td / "study.csv", td / "cls.csv", td / "src.txt", td / "b1.csv", td / "hist.csv", td / "lab.json")
        lv = res["levels"]["collected_403"]
        checks = {"db_names": res["db_repositories"] == 10,
                  "name_overlap_case_insensitive": lv["name_in_db"] == 1,
                  "renamed_missed_by_name_found_by_sha": lv["any_sha"] == 2 and lv["any_sha_or_name"] == 2,
                  "majority_rule": lv["majority_sha"] == 2, "root_rule": lv["root_commit"] == 2,
                  "fresh_not_matched": lv["with_history_rows"] == 3 and lv["any_sha_or_name"] < 3,
                  "revisions_lower_bound": lv["revisions_in_name_overlap"] == 10 and lv["revisions_any_sha_or_name"] == 15,
                  "csv_gap": len(res["db_repos_absent_from_csv"]) == 8,
                  "unmatched_db": res["db_unmatched"]["n"] == 8, "rules_count": res["rules_row_count"] == 0}
        for k, v in checks.items():
            if not v:
                logger.error("self-test FAIL: %s (%s)", k, lv)
                ok = False
    if ok:
        logger.info("repository_overlap self-test PASSED")
    return ok


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path)
    p.add_argument("--study-csv", type=Path)
    p.add_argument("--classification", type=Path)
    p.add_argument("--source-list", type=Path)
    p.add_argument("--per-repo-csv", type=Path, help="repository table (revisions per repository of the dedup base)")
    p.add_argument("--history", type=Path)
    p.add_argument("--labels", type=Path)
    p.add_argument("--dedup-index-record", type=Path, default=None, help="index-check JSON naming the dedup copy read")
    p.add_argument("--out", type=Path)
    p.add_argument("--skip-rules-count", action="store_true")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if a.self_test:
        sys.exit(0 if self_test() else 1)
    res = run(a.db, a.study_csv, a.classification, a.source_list, a.per_repo_csv, a.history, a.labels,
              not a.skip_rules_count)
    if a.dedup_index_record:
        res["dedup_index_read"] = json.loads(a.dedup_index_record.read_text())["base_copy"]
        res["dedup_key_count"] = json.loads(a.dedup_index_record.read_text())["base_key_count"]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    logger.info("wrote %s", a.out)


if __name__ == "__main__":
    main()
