"""Shared deduplication-filtering helpers for the RQ2 rerun scripts.

Filters rule-level JSONL records down to the deduplicated revision base defined by
data/processed/rule_revision_index_dedup.jsonl, package-relative; rebuild via scripts/pipeline/build_dedup_index.py
(804,476 distinct revisions; revision_id = "repo::rule_name::commit_sha").

The raw extraction holds one record per file per rule per commit, so a rule tracked in more
than one file within the same commit produces more than one record sharing the same
(RepoName, RuleName, CommitSha) key (804,476 of 1,366,512 rule-level records are distinct keys;
the repeated rows are not byte-identical). This module keeps only the first occurrence of each
key that is present in the dedup index, which is the "first-record-wins" rule the dedup index
itself was built with.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Iterator

logger = logging.getLogger(__name__)

# Package-relative: scripts/rerun/dedup_common.py -> parents[2] is the package root.
# Not shipped (924 MB); rebuild it first with scripts/pipeline/build_dedup_index.py.
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
DEDUP_INDEX_PATH = PACKAGE_ROOT / "data" / "processed" / "rule_revision_index_dedup.jsonl"
EXPECTED_DEDUP_COUNT = 804_476


def load_dedup_keys(dedup_path: Path = DEDUP_INDEX_PATH) -> set[str]:
    """Return the set of ``repo::rule_name::commit_sha`` keys in the dedup index."""
    keys: set[str] = set()
    with dedup_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            revision_id = record.get("revision_id")
            if revision_id:
                keys.add(revision_id)
    if len(keys) != EXPECTED_DEDUP_COUNT:
        logger.warning(
            "dedup index key count %d does not match expected %d; proceeding with the observed count",
            len(keys), EXPECTED_DEDUP_COUNT,
        )
    return keys


def record_key(repo: str, rule_name: str, commit_sha: str) -> str:
    """Build the same ``repo::rule_name::commit_sha`` key used by the dedup index."""
    return f"{repo}::{rule_name}::{commit_sha}"


def iter_dedup_records(
    path: Path,
    dedup_keys: set[str],
    repo_field: str = "RepoName",
    rule_field: str = "RuleName",
    commit_field: str = "CommitSha",
    progress_every: int = 200_000,
    progress_path: Path | None = None,
) -> Iterator[dict]:
    """Stream JSONL records from ``path``, keeping only the first occurrence of
    each (repo, rule_name, commit_sha) key that is present in ``dedup_keys``.

    Writes a small JSON progress file every ``progress_every`` lines read (not
    kept) when ``progress_path`` is given, so a long run can be polled from
    outside the process.
    """
    seen: set[str] = set()
    lines_read = 0
    kept = 0
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            lines_read += 1
            stripped = line.strip()
            if not stripped:
                continue
            try:
                record = json.loads(stripped)
            except json.JSONDecodeError:
                logger.warning("skipping malformed JSON line %d in %s", lines_read, path)
                continue
            key = record_key(
                record.get(repo_field, ""),
                record.get(rule_field, ""),
                record.get(commit_field, ""),
            )
            if key not in dedup_keys or key in seen:
                if progress_path is not None and lines_read % progress_every == 0:
                    _write_progress(progress_path, lines_read, kept, done=False)
                continue
            seen.add(key)
            kept += 1
            if progress_path is not None and lines_read % progress_every == 0:
                _write_progress(progress_path, lines_read, kept, done=False)
            yield record
    if progress_path is not None:
        _write_progress(progress_path, lines_read, kept, done=True)


def _write_progress(progress_path: Path, lines_read: int, kept: int, done: bool) -> None:
    payload = {"lines_read": lines_read, "kept": kept, "done": done}
    tmp_path = progress_path.with_suffix(".tmp")
    with tmp_path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle)
    tmp_path.replace(progress_path)
