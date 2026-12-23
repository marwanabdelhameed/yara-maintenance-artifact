"""Count the corpus-construction figures that no other script prints.

It reports (a) the first and last commit date of the commit history, (b) the values of repo_type and
method in the repository classification manifest, and (c) the rule-changing commits of the
deduplicated revisions and how many of them modify more than 100 rules.

Part (c) reads rows with the dedup filter of scripts/rerun/dedup_common.py and groups them by
CommitSha, as load_commits() in scripts/rerun/rq2_ioc_propagation_dedup.py does. A rule of a commit
is one deduplicated row.

Needs data/processed/rules_dataset_evolution.jsonl (restored) and
data/processed/rule_revision_index_dedup.jsonl (rebuilt by scripts/pipeline/build_dedup_index.py).
The commit history is read from data/large/ when the restored file is absent.

Usage:
  python scripts/analysis/corpus_construction_counts.py
  python scripts/analysis/corpus_construction_counts.py --self-test
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import logging
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rerun"))
from dedup_common import iter_dedup_records, load_dedup_keys  # noqa: E402
from utils.paths import DATA_DIR, OUTPUTS_DIR, PACKAGE_ROOT, PROCESSED_DIR  # noqa: E402

logger = logging.getLogger(__name__)

HISTORY = PROCESSED_DIR / "yara_history_fast.csv"
HISTORY_GZ = DATA_DIR / "large" / "yara_history_fast.csv.gz"
CLASSIFICATION = DATA_DIR / "manifests" / "repository_classification.csv"
EVOLUTION = PROCESSED_DIR / "rules_dataset_evolution.jsonl"
DEDUP_INDEX = PROCESSED_DIR / "rule_revision_index_dedup.jsonl"
OUTPUT = OUTPUTS_DIR / "corpus_construction_counts.json"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S %z"
RULE_CAP = 100


def date_range(history: Path) -> dict:
    """Earliest and latest commit by instant, each as recorded and in UTC."""
    opener = gzip.open if history.suffix == ".gz" else open
    first: tuple[datetime, str] | None = None
    last: tuple[datetime, str] | None = None
    unparsed = 0
    days: list[str] = []
    csv.field_size_limit(2**31 - 1)
    with opener(history, "rt", encoding="utf-8", errors="replace", newline="") as handle:
        for row in csv.DictReader(handle):
            text = (row["date"] or "").strip()
            try:
                when = datetime.strptime(text, DATE_FORMAT)
            except ValueError:
                unparsed += 1
                continue
            day = when.strftime("%Y-%m-%d")  # the calendar date as recorded, in its own offset
            days = [min([day, *days[:1]]), max([day, *days[1:]])]
            if first is None or when < first[0]:
                first = (when, text)
            if last is None or when > last[0]:
                last = (when, text)
    if first is None or last is None:
        raise SystemExit(f"no parsable date in {history}")
    if unparsed:
        logger.warning("%d rows of %s have no parsable date", unparsed, history)

    def both(item: tuple[datetime, str]) -> dict:
        return {"as_recorded": item[1], "utc": item[0].astimezone(timezone.utc).strftime(DATE_FORMAT)}

    return {"first_commit": both(first), "last_commit": both(last), "earliest_recorded_date": days[0],
            "latest_recorded_date": days[1], "unparsed_dates": unparsed}


def manifest_counts(classification: Path) -> dict:
    with classification.open("r", encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return {"repositories": len(rows), "repo_type": dict(Counter(r["repo_type"] for r in rows)),
            "method": dict(Counter(r["method"] for r in rows))}


def commit_counts(records: Iterable[dict]) -> dict:
    """Group rows by CommitSha, the grouping of rq2_ioc_propagation_dedup.load_commits."""
    rules: Counter[str] = Counter(rec.get("CommitSha", "") for rec in records)
    return {"dedup_rows": sum(rules.values()), "rule_changing_commits": len(rules),
            f"commits_over_{RULE_CAP}_rules": sum(1 for n in rules.values() if n > RULE_CAP)}


def compute(history: Path, classification: Path, evolution: Path, dedup_index: Path) -> dict:
    keys = load_dedup_keys(dedup_index)
    path = history.resolve()
    name = path.relative_to(PACKAGE_ROOT).as_posix() if path.is_relative_to(PACKAGE_ROOT) else path.name
    return {"history_file": name, **date_range(history), **manifest_counts(classification), "dedup_keys": len(keys),
            **commit_counts(iter_dedup_records(evolution, keys))}


def self_test() -> None:
    def rows(sha: str, n: int) -> list[dict]:
        return [{"RepoName": "r/a", "RuleName": f"R{i}", "CommitSha": sha} for i in range(n)]

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        records = rows("exactly", RULE_CAP) + rows("exactly", 1) + rows("over", RULE_CAP + 1) + rows("absent", 1)
        (root / "evolution.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
        keys = {f"r/a::{r['RuleName']}::{r['CommitSha']}" for r in records if r["CommitSha"] != "absent"}
        (root / "index.jsonl").write_text("".join(json.dumps({"revision_id": k}) + "\n" for k in sorted(keys)),
                                          encoding="utf-8")
        (root / "history.csv").write_text("repo,date\na,2001-01-02 10:00:00 +0100\na,2001-03-04 23:30:00 -0500\n"
                                          "a,2001-03-05 01:00:00 +0100\n", encoding="utf-8")
        (root / "classes.csv").write_text("repo_type,method\nx,m\ny,m\n", encoding="utf-8")
        got = compute(root / "history.csv", root / "classes.csv", root / "evolution.jsonl", root / "index.jsonl")
    assert got["rule_changing_commits"] == 2, got
    assert got[f"commits_over_{RULE_CAP}_rules"] == 1, got
    assert got["last_commit"]["as_recorded"] == "2001-03-04 23:30:00 -0500", got
    assert got["last_commit"]["utc"] == "2001-03-05 04:30:00 +0000", got
    assert got["latest_recorded_date"] == "2001-03-05" and got["dedup_rows"] == len(keys), got
    assert got["repo_type"] == {"x": 1, "y": 1} and got["method"] == {"m": 2}, got
    print("self-test ok")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, default=None)
    parser.add_argument("--classification", type=Path, default=CLASSIFICATION)
    parser.add_argument("--evolution", type=Path, default=EVOLUTION)
    parser.add_argument("--dedup-index", type=Path, default=DEDUP_INDEX)
    parser.add_argument("--out", type=Path, default=OUTPUT)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.self_test:
        self_test()
        return
    history = args.history or (HISTORY if HISTORY.exists() else HISTORY_GZ)
    for needed in (history, args.classification, args.evolution, args.dedup_index):
        if not needed.exists():
            raise SystemExit(f"missing {needed}: run scripts/utils/restore_large_files.py and "
                             "scripts/pipeline/build_dedup_index.py first")
    result = compute(history, args.classification, args.evolution, args.dedup_index)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8", newline="\n")
    for key, value in result.items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
