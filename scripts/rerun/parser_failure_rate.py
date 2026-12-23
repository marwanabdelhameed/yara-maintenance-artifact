"""Recompute the parser-failure rate reported in the paper's Threats to Validity section.

Where the figure comes from
---------------------------
No log, counter, or per-revision parse-status field exists anywhere in the replication
package for this figure (the JSON keys of both rules_dataset_evolution.jsonl and
rules_metrics_deltas_fixed.jsonl carry no status field). Both parsing steps swallow
exceptions silently:

  - scripts/pipeline/rule_aware_diffing.py: ``except Exception: continue`` around
    ``parser.parse_string(child_content)`` (plyara). The file content that failed is never
    written anywhere and no counter is incremented.
  - scripts/pipeline/ast_metric_extraction.py: ``except Exception: pass``
    inside ``ASTMetricExtractor.__init__`` (yaramod), and ``process_line`` returns ``None``
    (silently dropped, no counter) when either side fails to parse.

What this script can and cannot recompute
------------------------------------------
yaramod's failure rate IS exactly recoverable, without re-parsing any rule text, because
``ast_metric_extraction.py`` writes a row to ``rules_metrics_deltas.jsonl`` (patched 1:1 into
``rules_metrics_deltas_fixed.jsonl`` by ``patch_metadata_deltas.py``, which does not filter
rows) ONLY when BOTH the parent and the child side parse successfully under yaramod. Every row
of ``rules_dataset_evolution.jsonl`` (plyara's successful output -- plyara failures never reach
this file at all) that is ABSENT from ``rules_metrics_deltas_fixed.jsonl``, joined on
``(RepoName, RuleName, CommitSha)``, is therefore a yaramod parse failure on at least one side.
Streaming both files once and diffing their key sets gives an EXACT count, at both the raw
(record) grain and the deduplicated (distinct-key) grain.

plyara's own failure rate is NOT recoverable from this package. The raw file content it
attempted to parse is never retained -- only already-successful plyara output
(RawParent/RawChild dicts) survives, and those dicts carry no signal about the sibling
revisions that failed. Recomputing it would require re-cloning every one of the ~403
repositories and replaying their full commit history (docs/PIPELINE.md: "hours to days"),
which this script does not do (no re-parsing). Testing plyara
against the already-successfully-parsed RawParent/RawChild content re-serialized as text would
not be a valid substitute: it measures a round-trip on guaranteed-good input, not the original
failure rate on raw, real-world file content, and would misreport a near-0% circular result as
if it were the paper's claim.

Per-repository breakdown (``--by-repo``)
-----------------------------------------
Shows where the 84,737 deduplicated-grain yaramod failures sit. Uses the
SAME join (no re-parsing), just keyed by repository as well as by revision:

  - Top ten repositories by failure count, deduplicated grain, each with its own failure share
    (that repo's failures / that repo's own plyara-success distinct revisions).
  - The two documented bulk-producer repositories (roadwy/DefenderYara,
    HydraDragonAntivirus/HydraDragonPlatform) versus all other
    repositories combined.
  - The "active source repositories" population (125: source-type repositories in
    ``data/manifests/repository_classification.csv`` with at least
    one distinct revision surviving to ``rule_revision_index_dedup.jsonl``). Operationally this is
    exactly the set of repositories with at least one yaramod-success distinct revision (a repo
    with zero surviving revisions cannot appear in the dedup index and so cannot be "active"), so
    it is computed here as the subset of repositories with yaramod-success count > 0. This
    population, BY DEFINITION, excludes any repository that lost 100% of its plyara-success
    revisions to yaramod -- such a repository has zero rows in the dedup index and is therefore
    not "active". The reported rate for this population is consequently a lower bound relative to
    the all-repositories rate in ``compute_failure_rates``, not an independent second measurement
    of the same thing.

Usage
-----
    python scripts/rerun/parser_failure_rate.py --by-repo
    python scripts/rerun/parser_failure_rate.py --self-test

Paths default to data/processed/ and outputs/rerun/ under the package root
(scripts/utils/paths.py); override with --evolution/--metrics/--dedup-index/--output/
--by-repo-output if the data lives elsewhere.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import (  # noqa: E402
    RULES_EVOLUTION_JSONL,
    RULES_METRICS_FIXED_JSONL,
    RULE_REVISION_INDEX_DEDUP_JSONL,
    RERUN_DIR,
    PACKAGE_ROOT,
)

logger = logging.getLogger(__name__)


def _relpath(path: Path) -> str:
    """Package-relative, forward-slashed path for a log line -- never an absolute local path,
    which would leak the machine's directory layout into a shipped progress log."""
    try:
        return path.resolve().relative_to(PACKAGE_ROOT).as_posix()
    except ValueError:
        return path.name

DEFAULT_EVOLUTION = RULES_EVOLUTION_JSONL
DEFAULT_METRICS = RULES_METRICS_FIXED_JSONL
DEFAULT_DEDUP_INDEX = RULE_REVISION_INDEX_DEDUP_JSONL
EXPECTED_METRICS_LINES = 1_366_512
EXPECTED_DEDUP_KEYS = 804_476
EXPECTED_ACTIVE_SOURCE_REPOS = 125
LOG_EVERY = 200_000
BULK_PRODUCERS: tuple[str, ...] = ("roadwy/DefenderYara", "HydraDragonAntivirus/HydraDragonPlatform")


class StreamResult(NamedTuple):
    total_lines: int
    malformed_lines: int
    distinct_keys: set[str]
    keys_by_repo: dict[str, set[str]] | None


def _revision_key(record: dict) -> tuple[str, str] | None:
    """Build the ``repo::rule_name::commit_sha`` key, matching
    ``scripts/rerun/dedup_common.py``'s ``revision_id`` convention so the result can be
    cross-checked against the dedup index directly. Returns ``(repo, key)`` so callers can
    group by repository without re-parsing the key string."""
    repo = record.get("RepoName")
    rule_name = record.get("RuleName")
    commit_sha = record.get("CommitSha")
    if repo is None or rule_name is None or commit_sha is None:
        return None
    return repo, f"{repo}::{rule_name}::{commit_sha}"


def stream_keys(
    path: Path,
    progress_log: Path | None,
    label: str,
    track_repo: bool = False,
) -> StreamResult:
    """Stream a JSONL file line by line, extracting only RepoName/RuleName/CommitSha.

    Never loads the file whole; parses one line (one JSON object) at a time and discards it
    immediately after extracting the three key fields, so peak memory is the key set (and,
    with ``track_repo``, one set per repository) rather than the much larger RawParent/RawChild
    payloads.
    """
    total = 0
    malformed = 0
    keys: set[str] = set()
    keys_by_repo: dict[str, set[str]] | None = {} if track_repo else None
    start = time.monotonic()

    def _log(message: str) -> None:
        logger.info(message)
        if progress_log is not None:
            with progress_log.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")

    _log(f"[{label}] starting stream of {_relpath(path)} ({path.stat().st_size:,} bytes)")
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            total += 1
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                malformed += 1
                logger.warning("[%s] malformed JSON at line %d", label, total)
                continue
            parsed = _revision_key(record)
            if parsed is not None:
                repo, key = parsed
                keys.add(key)
                if keys_by_repo is not None:
                    keys_by_repo.setdefault(repo, set()).add(key)
            if total % LOG_EVERY == 0:
                elapsed = time.monotonic() - start
                _log(f"[{label}] {total:,} lines read, {len(keys):,} distinct keys, "
                     f"{elapsed:.1f}s elapsed")
    elapsed = time.monotonic() - start
    _log(f"[{label}] done: {total:,} lines, {malformed:,} malformed, "
         f"{len(keys):,} distinct keys, {elapsed:.1f}s")
    return StreamResult(total_lines=total, malformed_lines=malformed, distinct_keys=keys,
                         keys_by_repo=keys_by_repo)


def load_dedup_index_keys(path: Path) -> set[str]:
    """Read revision_id values straight from the shipped dedup index, as an independent
    second witness for the deduplicated-metrics key count."""
    keys: set[str] = set()
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            revision_id = record.get("revision_id")
            if revision_id:
                keys.add(revision_id)
    return keys


def compute_by_repo_breakdown(evo: StreamResult, met: StreamResult) -> list[dict[str, object]]:
    """Per-repository deduplicated-grain failure counts, one row per repository that has at
    least one plyara-success distinct revision. ``met``'s key set for a repository is always a
    subset of ``evo``'s for that same repository, because every metrics row is derived from an
    evolution row with the same RepoName -- so ``failures`` is never negative."""
    assert evo.keys_by_repo is not None and met.keys_by_repo is not None, (
        "compute_by_repo_breakdown requires stream_keys(..., track_repo=True) on both inputs"
    )
    rows: list[dict[str, object]] = []
    for repo, evo_keys in evo.keys_by_repo.items():
        met_keys = met.keys_by_repo.get(repo, set())
        evo_n = len(evo_keys)
        met_n = len(met_keys)
        failures = evo_n - met_n
        rows.append({
            "repo": repo,
            "plyara_success_distinct_revisions": evo_n,
            "yaramod_success_distinct_revisions": met_n,
            "yaramod_failures": failures,
            "yaramod_failure_rate": failures / evo_n if evo_n else float("nan"),
        })
    rows.sort(key=lambda r: r["yaramod_failures"], reverse=True)
    return rows


def compute_bulk_producer_split(by_repo_rows: list[dict[str, object]]) -> dict[str, object]:
    by_name = {row["repo"]: row for row in by_repo_rows}
    bulk_rows = [by_name[name] for name in BULK_PRODUCERS if name in by_name]
    other_rows = [row for row in by_repo_rows if row["repo"] not in BULK_PRODUCERS]

    def _aggregate(rows: list[dict[str, object]]) -> dict[str, object]:
        evo_n = sum(r["plyara_success_distinct_revisions"] for r in rows)
        met_n = sum(r["yaramod_success_distinct_revisions"] for r in rows)
        failures = evo_n - met_n
        return {
            "repositories": len(rows),
            "plyara_success_distinct_revisions": evo_n,
            "yaramod_success_distinct_revisions": met_n,
            "yaramod_failures": failures,
            "yaramod_failure_rate": failures / evo_n if evo_n else float("nan"),
        }

    return {
        "per_repo": {row["repo"]: {
            "plyara_success_distinct_revisions": row["plyara_success_distinct_revisions"],
            "yaramod_success_distinct_revisions": row["yaramod_success_distinct_revisions"],
            "yaramod_failures": row["yaramod_failures"],
            "yaramod_failure_rate": row["yaramod_failure_rate"],
        } for row in bulk_rows},
        "bulk_producers_combined": _aggregate(bulk_rows),
        "all_other_repositories": _aggregate(other_rows),
    }


def compute_active_source_population(by_repo_rows: list[dict[str, object]]) -> dict[str, object]:
    """Restrict to repositories with at least one yaramod-success distinct revision -- the
    operational definition of the paper's "125 active source repositories" population (see the
    module docstring). Warns if the count differs from the documented 125."""
    active_rows = [row for row in by_repo_rows if row["yaramod_success_distinct_revisions"] > 0]
    if len(active_rows) != EXPECTED_ACTIVE_SOURCE_REPOS:
        logger.warning(
            "active-repository count %d does not match the documented %d",
            len(active_rows), EXPECTED_ACTIVE_SOURCE_REPOS,
        )
    evo_n = sum(r["plyara_success_distinct_revisions"] for r in active_rows)
    met_n = sum(r["yaramod_success_distinct_revisions"] for r in active_rows)
    failures = evo_n - met_n
    return {
        "active_repositories": len(active_rows),
        "plyara_success_distinct_revisions": evo_n,
        "yaramod_success_distinct_revisions": met_n,
        "yaramod_failures": failures,
        "yaramod_failure_rate": failures / evo_n if evo_n else float("nan"),
    }


def compute_failure_rates(
    evolution_path: Path,
    metrics_path: Path,
    dedup_index_path: Path | None,
    progress_log: Path | None,
    by_repo: bool = False,
) -> dict[str, object]:
    evo = stream_keys(evolution_path, progress_log, "evolution(plyara-success/yaramod-input)",
                       track_repo=by_repo)
    met = stream_keys(metrics_path, progress_log, "metrics(yaramod-success)", track_repo=by_repo)

    if met.total_lines != EXPECTED_METRICS_LINES:
        logger.warning(
            "metrics line count %d does not match the documented %d (build_dedup_index.py); "
            "the file may differ from the one that figure was verified against",
            met.total_lines, EXPECTED_METRICS_LINES,
        )

    raw_failures = evo.total_lines - met.total_lines
    raw_rate = raw_failures / evo.total_lines if evo.total_lines else float("nan")

    dedup_evo_n = len(evo.distinct_keys)
    dedup_met_n = len(met.distinct_keys)
    if dedup_met_n != EXPECTED_DEDUP_KEYS:
        logger.warning(
            "distinct yaramod-success keys %d does not match the documented %d",
            dedup_met_n, EXPECTED_DEDUP_KEYS,
        )
    dedup_failures = dedup_evo_n - dedup_met_n
    dedup_rate = dedup_failures / dedup_evo_n if dedup_evo_n else float("nan")

    second_witness_n = None
    if dedup_index_path is not None and dedup_index_path.exists():
        second_witness_n = len(load_dedup_index_keys(dedup_index_path))
        if second_witness_n != dedup_met_n:
            logger.warning(
                "second witness (rule_revision_index_dedup.jsonl) has %d keys, "
                "join-derived yaramod-success set has %d -- these should match exactly",
                second_witness_n, dedup_met_n,
            )

    result: dict[str, object] = {
        "evolution_total_lines": evo.total_lines,
        "evolution_malformed": evo.malformed_lines,
        "metrics_total_lines": met.total_lines,
        "metrics_malformed": met.malformed_lines,
        "raw_yaramod_failures": raw_failures,
        "raw_yaramod_failure_rate": raw_rate,
        "dedup_evolution_distinct_keys": dedup_evo_n,
        "dedup_metrics_distinct_keys": dedup_met_n,
        "dedup_yaramod_failures": dedup_failures,
        "dedup_yaramod_failure_rate": dedup_rate,
        "dedup_index_second_witness_keys": second_witness_n,
    }

    if by_repo:
        by_repo_rows = compute_by_repo_breakdown(evo, met)
        top10 = by_repo_rows[:10]
        top10_failures = sum(r["yaramod_failures"] for r in top10)
        result["by_repo_top10"] = top10
        result["by_repo_total_repositories"] = len(by_repo_rows)
        result["by_repo_top10_failure_share_of_all_failures"] = (
            top10_failures / dedup_failures if dedup_failures else float("nan")
        )
        result["bulk_producer_split"] = compute_bulk_producer_split(by_repo_rows)
        result["active_source_population"] = compute_active_source_population(by_repo_rows)

    return result


def self_test() -> None:
    """Build tiny synthetic evolution/metrics files and assert both the raw and the
    deduplicated failure rate are computed correctly, including a duplicate raw key that
    must collapse to one distinct key on each side."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp_dir:
        evo_path = Path(tmp_dir) / "evolution.jsonl"
        met_path = Path(tmp_dir) / "metrics.jsonl"

        # 5 evolution rows: repo/a::r1::s1 appears twice (duplicate raw record, 1 distinct key);
        # repo/a::r2::s2, repo/b::r3::s3, repo/b::r4::s4 each appear once.
        evo_rows = [
            {"RepoName": "repo/a", "RuleName": "r1", "CommitSha": "s1"},
            {"RepoName": "repo/a", "RuleName": "r1", "CommitSha": "s1"},
            {"RepoName": "repo/a", "RuleName": "r2", "CommitSha": "s2"},
            {"RepoName": "repo/b", "RuleName": "r3", "CommitSha": "s3"},
            {"RepoName": "repo/b", "RuleName": "r4", "CommitSha": "s4"},
        ]
        # yaramod "succeeded" only for r1 (both copies) and r3 -> 3 raw success rows,
        # 2 distinct success keys (r1, r3). r2 and r4 "failed" yaramod.
        met_rows = [
            {"RepoName": "repo/a", "RuleName": "r1", "CommitSha": "s1"},
            {"RepoName": "repo/a", "RuleName": "r1", "CommitSha": "s1"},
            {"RepoName": "repo/b", "RuleName": "r3", "CommitSha": "s3"},
        ]
        with evo_path.open("w", encoding="utf-8", newline="\n") as handle:
            for row in evo_rows:
                handle.write(json.dumps(row) + "\n")
        with met_path.open("w", encoding="utf-8", newline="\n") as handle:
            for row in met_rows:
                handle.write(json.dumps(row) + "\n")

        result = compute_failure_rates(evo_path, met_path, None, None)

        assert result["evolution_total_lines"] == 5, result
        assert result["metrics_total_lines"] == 3, result
        assert result["raw_yaramod_failures"] == 2, result
        assert abs(result["raw_yaramod_failure_rate"] - 2 / 5) < 1e-9, result

        assert result["dedup_evolution_distinct_keys"] == 4, result  # r1,r2,r3,r4
        assert result["dedup_metrics_distinct_keys"] == 2, result  # r1,r3
        assert result["dedup_yaramod_failures"] == 2, result  # r2,r4
        assert abs(result["dedup_yaramod_failure_rate"] - 2 / 4) < 1e-9, result

        # Negative control: a file with no failures at all must report rate 0, not a
        # division artifact or a false positive.
        all_success_met_path = Path(tmp_dir) / "metrics_all_success.jsonl"
        with all_success_met_path.open("w", encoding="utf-8", newline="\n") as handle:
            for row in evo_rows:
                handle.write(json.dumps(row) + "\n")
        result_no_failures = compute_failure_rates(evo_path, all_success_met_path, None, None)
        assert result_no_failures["raw_yaramod_failures"] == 0, result_no_failures
        assert result_no_failures["dedup_yaramod_failures"] == 0, result_no_failures

        # --by-repo: a dedicated 3-repo dataset where repo/c fails ALL of its revisions, so it
        # must vanish from the "active" population entirely (not just lose the failed keys) --
        # the distinction this test must hold.
        #   repo/a: r1 succeeds, r2 fails      -> partial failure, active, rate 0.5
        #   repo/b: r3, r4 both succeed        -> active, zero failures
        #   repo/c: r5 fails (repo's ONLY key) -> zero successes, NOT active
        by_evo_path = Path(tmp_dir) / "evolution_by_repo.jsonl"
        by_met_path = Path(tmp_dir) / "metrics_by_repo.jsonl"
        by_evo_rows = [
            {"RepoName": "repo/a", "RuleName": "r1", "CommitSha": "s1"},
            {"RepoName": "repo/a", "RuleName": "r2", "CommitSha": "s2"},
            {"RepoName": "repo/b", "RuleName": "r3", "CommitSha": "s3"},
            {"RepoName": "repo/b", "RuleName": "r4", "CommitSha": "s4"},
            {"RepoName": "repo/c", "RuleName": "r5", "CommitSha": "s5"},
        ]
        by_met_rows = [
            {"RepoName": "repo/a", "RuleName": "r1", "CommitSha": "s1"},
            {"RepoName": "repo/b", "RuleName": "r3", "CommitSha": "s3"},
            {"RepoName": "repo/b", "RuleName": "r4", "CommitSha": "s4"},
        ]
        with by_evo_path.open("w", encoding="utf-8", newline="\n") as handle:
            for row in by_evo_rows:
                handle.write(json.dumps(row) + "\n")
        with by_met_path.open("w", encoding="utf-8", newline="\n") as handle:
            for row in by_met_rows:
                handle.write(json.dumps(row) + "\n")

        by_repo_result = compute_failure_rates(by_evo_path, by_met_path, None, None, by_repo=True)
        assert by_repo_result["dedup_yaramod_failures"] == 2, by_repo_result  # r2, r5

        top10 = by_repo_result["by_repo_top10"]
        assert len(top10) == 3, top10
        assert top10[0]["repo"] == "repo/a" and top10[0]["yaramod_failures"] == 1, top10
        assert top10[1]["repo"] == "repo/c" and top10[1]["yaramod_failures"] == 1, top10
        assert top10[2]["repo"] == "repo/b" and top10[2]["yaramod_failures"] == 0, top10
        assert by_repo_result["by_repo_top10_failure_share_of_all_failures"] == 1.0, by_repo_result

        split = by_repo_result["bulk_producer_split"]
        assert split["bulk_producers_combined"]["repositories"] == 0, split
        assert split["all_other_repositories"]["repositories"] == 3, split
        assert split["all_other_repositories"]["yaramod_failures"] == 2, split

        # The load-bearing assertion: repo/c (all-failed) must be EXCLUDED from the active
        # population entirely, not merely have its one key dropped -- so active failures (1,
        # from repo/a's r2) must be strictly less than the total dedup failures (2).
        active = by_repo_result["active_source_population"]
        assert active["active_repositories"] == 2, active  # repo/a, repo/b only; repo/c excluded
        assert active["plyara_success_distinct_revisions"] == 4, active  # repo/a(2) + repo/b(2)
        assert active["yaramod_success_distinct_revisions"] == 3, active  # r1, r3, r4
        assert active["yaramod_failures"] == 1, active  # only repo/a's r2; repo/c's r5 invisible here
        assert active["yaramod_failures"] < by_repo_result["dedup_yaramod_failures"], (
            active, by_repo_result,
        )

        # Bulk-producer positive control: rename repo/a to a real bulk-producer name and confirm
        # it lands on the bulk side with its failure attributed to it, leaving repo/b and repo/c
        # (still failing) on the other side.
        bulk_evo_path = Path(tmp_dir) / "evolution_bulk.jsonl"
        bulk_met_path = Path(tmp_dir) / "metrics_bulk.jsonl"
        bulk_evo_rows = [dict(row, RepoName=BULK_PRODUCERS[0]) if row["RepoName"] == "repo/a"
                         else row for row in by_evo_rows]
        bulk_met_rows = [dict(row, RepoName=BULK_PRODUCERS[0]) if row["RepoName"] == "repo/a"
                         else row for row in by_met_rows]
        with bulk_evo_path.open("w", encoding="utf-8", newline="\n") as handle:
            for row in bulk_evo_rows:
                handle.write(json.dumps(row) + "\n")
        with bulk_met_path.open("w", encoding="utf-8", newline="\n") as handle:
            for row in bulk_met_rows:
                handle.write(json.dumps(row) + "\n")
        bulk_result = compute_failure_rates(bulk_evo_path, bulk_met_path, None, None, by_repo=True)
        bulk_split = bulk_result["bulk_producer_split"]
        assert bulk_split["bulk_producers_combined"]["repositories"] == 1, bulk_split
        assert bulk_split["bulk_producers_combined"]["yaramod_failures"] == 1, bulk_split
        assert bulk_split["all_other_repositories"]["repositories"] == 2, bulk_split
        assert bulk_split["all_other_repositories"]["yaramod_failures"] == 1, bulk_split  # repo/c
        assert BULK_PRODUCERS[0] in bulk_split["per_repo"], bulk_split

    logger.info("self-test passed: raw and deduplicated yaramod failure rates both correct "
                "(duplicate-key raw record, zero-failure negative control), and --by-repo "
                "correctly attributes failures per repository, excludes fully-failed "
                "repositories from the active population, and isolates the named bulk "
                "producer onto its own side of the split")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--evolution", type=Path, default=DEFAULT_EVOLUTION,
                         help="rules_dataset_evolution.jsonl (plyara-success / yaramod-input)")
    parser.add_argument("--metrics", type=Path, default=DEFAULT_METRICS,
                         help="rules_metrics_deltas_fixed.jsonl (yaramod-success)")
    parser.add_argument("--dedup-index", type=Path, default=DEFAULT_DEDUP_INDEX,
                         help="rule_revision_index_dedup.jsonl, used only as a second witness")
    parser.add_argument("--progress-log", type=Path,
                         default=RERUN_DIR / "parser_failure_progress.log",
                         help="append-only progress log for the two streaming passes")
    parser.add_argument("--log-level", default="INFO")
    parser.add_argument("--self-test", action="store_true", help="run the self-test and exit")
    parser.add_argument("--by-repo", action="store_true",
                         help="also compute the per-repository breakdown, bulk-producer split, "
                              "and active-source-population rate")
    parser.add_argument("--by-repo-output", type=Path,
                         default=RERUN_DIR / "parser_failure_by_repo.json",
                         help="where to write the --by-repo section of the result on its own "
                              "(in addition to printing the full result to stdout)")
    parser.add_argument("--output", type=Path, default=RERUN_DIR / "parser_failure_rate.json",
                         help="where to write the full result as JSON, in addition to stdout")
    args = parser.parse_args()
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.self_test:
        self_test()
        return

    args.progress_log.parent.mkdir(parents=True, exist_ok=True)
    result = compute_failure_rates(args.evolution, args.metrics, args.dedup_index, args.progress_log,
                                    by_repo=args.by_repo)
    print(json.dumps(result, indent=2))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(result, handle, indent=2)

    if args.by_repo:
        by_repo_section = {
            key: result[key]
            for key in ("by_repo_top10", "by_repo_total_repositories",
                        "by_repo_top10_failure_share_of_all_failures",
                        "bulk_producer_split", "active_source_population")
        }
        args.by_repo_output.parent.mkdir(parents=True, exist_ok=True)
        with args.by_repo_output.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(by_repo_section, handle, indent=2)
        logger.info("wrote --by-repo section to %s", args.by_repo_output)


if __name__ == "__main__":
    main()
