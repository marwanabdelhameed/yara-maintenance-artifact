"""Recompute the twelve-year study window (2014 to 2026) that the paper reports: the
earliest and latest timestamps in the deduplicated revision base, plus a per-year count,
so the reported span is traceable to the shipped data rather than to the collection date.

Streams data/processed/rule_revision_index_dedup.jsonl (804,476 rows; package-relative,
scripts/utils/paths.py) once, tracking the running min/max timestamp and a per-year Counter.
Also reports, per repository, how many revisions and distinct commits fall before 2016, since
an unusually early repository would move the lower bound of the window.

Usage
-----
    python scripts/rerun/study_window.py
    python scripts/rerun/study_window.py --self-test
"""
from __future__ import annotations

import argparse
import collections
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import RULE_REVISION_INDEX_DEDUP_JSONL, RERUN_DIR  # noqa: E402

logger = logging.getLogger(__name__)

EXPECTED_MIN = "2014-03-19"
EXPECTED_MAX = "2026-02-08"


def compute_window(index_path: Path) -> dict[str, object]:
    years: collections.Counter[str] = collections.Counter()
    pre_2016_revisions: collections.Counter[str] = collections.Counter()
    pre_2016_commits: dict[str, set[str]] = collections.defaultdict(set)
    fields: list[str] | None = None
    lo: str | None = None
    hi: str | None = None
    n = 0
    with index_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            if fields is None:
                fields = list(record.keys())
            timestamp = str(record.get("timestamp") or record.get("Timestamp") or "")
            n += 1
            year = timestamp[:4]
            years[year] += 1
            if lo is None or timestamp < lo:
                lo = timestamp
            if hi is None or timestamp > hi:
                hi = timestamp
            if year and year < "2016":
                repo = record.get("repo") or record.get("RepoName")
                commit_sha = record.get("commit_sha") or record.get("CommitSha")
                pre_2016_revisions[repo] += 1
                pre_2016_commits[repo].add(commit_sha)
    return {
        "fields": fields,
        "rows": n,
        "min_timestamp": lo,
        "max_timestamp": hi,
        "per_year": sorted(years.items()),
        "pre_2016": [
            {
                "repo": repo,
                "revisions": count,
                "distinct_commits": len(pre_2016_commits[repo]),
                "sample_commits": sorted(pre_2016_commits[repo])[:3],
            }
            for repo, count in pre_2016_revisions.most_common()
        ],
    }


def self_test() -> None:
    """A tiny synthetic index whose min/max and per-year counts are known by construction,
    plus one pre-2016 repo, so the aggregation logic is checked without touching real data."""
    import tempfile

    rows = [
        {"repo": "a/x", "rule_name": "r1", "commit_sha": "s1", "timestamp": "2015-06-01T00:00:00"},
        {"repo": "a/x", "rule_name": "r2", "commit_sha": "s2", "timestamp": "2015-06-02T00:00:00"},
        {"repo": "b/y", "rule_name": "r3", "commit_sha": "s3", "timestamp": "2020-01-01T00:00:00"},
        {"repo": "b/y", "rule_name": "r4", "commit_sha": "s4", "timestamp": "2024-12-31T00:00:00"},
    ]
    with tempfile.TemporaryDirectory() as tmp_dir:
        index_path = Path(tmp_dir) / "index.jsonl"
        with index_path.open("w", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write(json.dumps(row) + "\n")
        result = compute_window(index_path)
        assert result["rows"] == 4, result
        assert result["min_timestamp"] == "2015-06-01T00:00:00", result
        assert result["max_timestamp"] == "2024-12-31T00:00:00", result
        assert result["per_year"] == [("2015", 2), ("2020", 1), ("2024", 1)], result
        assert len(result["pre_2016"]) == 1, result
        assert result["pre_2016"][0]["repo"] == "a/x", result
        assert result["pre_2016"][0]["revisions"] == 2, result
        assert result["pre_2016"][0]["distinct_commits"] == 2, result

        # Negative control: a window entirely within 2016+ must report an empty pre_2016 list,
        # not a false positive from an off-by-one on the year-string comparison.
        post_2016_path = Path(tmp_dir) / "post2016.jsonl"
        with post_2016_path.open("w", encoding="utf-8", newline="\n") as handle:
            for row in rows[2:]:
                handle.write(json.dumps(row) + "\n")
        post_result = compute_window(post_2016_path)
        assert post_result["pre_2016"] == [], post_result

    logger.info("self-test passed: min/max/per-year computed correctly and pre-2016 repositories "
                "isolated, with a negative control confirming no false positive on a post-2016 window")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--index", type=Path, default=RULE_REVISION_INDEX_DEDUP_JSONL,
                         help="rule_revision_index_dedup.jsonl (804,476 deduplicated revisions)")
    parser.add_argument("--output", type=Path, default=RERUN_DIR / "study_window.json",
                         help="where to write the full result as JSON, in addition to stdout")
    parser.add_argument("--log-level", default="INFO")
    parser.add_argument("--self-test", action="store_true", help="run the self-test and exit")
    args = parser.parse_args()
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.self_test:
        self_test()
        return

    result = compute_window(args.index)
    print(json.dumps(result, indent=2))
    if result["min_timestamp"] is not None and not result["min_timestamp"].startswith(EXPECTED_MIN):
        logger.warning("min timestamp %s does not start with the documented %s",
                        result["min_timestamp"], EXPECTED_MIN)
    if result["max_timestamp"] is not None and not result["max_timestamp"].startswith(EXPECTED_MAX):
        logger.warning("max timestamp %s does not start with the documented %s",
                        result["max_timestamp"], EXPECTED_MAX)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(result, handle, indent=2)


if __name__ == "__main__":
    main()
