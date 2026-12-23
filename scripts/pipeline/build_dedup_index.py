"""Rebuild a reduced-schema equivalent of ``data/processed/rule_revision_index_dedup.jsonl``
from the shipped ``rules_metrics_deltas_fixed.jsonl`` (see docs/PIPELINE.md).

Why this script exists: the raw extraction holds one record per file per rule per commit, so
``rules_metrics_deltas_fixed.jsonl`` (1,366,512 rule-level records) carries duplicate rows
sharing the same ``(RepoName, RuleName, CommitSha)`` key when a rule is tracked in more than one
file within the same commit. First-record-wins dedup on that key is applied by this script
before any analysis reads the file. The
deduplicated 804,476-row index that the reported numbers and `scripts/rerun/*.py` use is
924 MB and is not shipped in this package (too large for the artifact; see .gitignore). This
script rebuilds an equivalent key set and the fields the rerun scripts actually read, from a
file that IS shipped, so a replicator does not need the 924 MB file itself.

Streaming ``rules_metrics_deltas_fixed.jsonl`` (1,366,512 lines) and keeping the first
record per ``(RepoName, RuleName, CommitSha)`` key yields 804,476 distinct keys, the
population size used throughout the paper's analyses.

What this rebuild is NOT: the original 924 MB index carries several fields that do not exist
anywhere in ``rules_metrics_deltas_fixed.jsonl`` -- ``file_path``, ``repo_origin``,
``repo_role``, ``cluster_id``, ``canonical_sha256``, ``plyara_hash_child``, ``change_type``,
and ``intents``. Those came from a join against the collection database and the intent
annotation pass, neither of which is shipped in this package. This script cannot reconstruct
them and does not try to; it writes only the fields the rerun scripts in ``scripts/rerun/``
actually read: ``revision_id``, ``repo``, ``rule_name``, ``commit_sha``, ``timestamp``,
``author``, ``message``, ``metrics_parent``, ``metrics_child``, ``deltas``,
``ast_node_mutations``, ``meta_deltas``. Any rerun script that needs one of the fields listed
above as missing cannot be run from this rebuild; none of the scripts shipped in this
package need them (verified by reading each one's field accesses).

Usage (from the package root):
    python scripts/pipeline/build_dedup_index.py
    python scripts/pipeline/build_dedup_index.py --self-test
"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
SOURCE_FILE = PACKAGE_ROOT / "data" / "processed" / "rules_metrics_deltas_fixed.jsonl"
OUTPUT_FILE = PACKAGE_ROOT / "data" / "processed" / "rule_revision_index_dedup.jsonl"
EXPECTED_SOURCE_LINES = 1_366_512
EXPECTED_DISTINCT_KEYS = 804_476


def build_index(source_path: Path, output_path: Path) -> tuple[int, int]:
    """Stream ``source_path``, keep the first record per (RepoName, RuleName, CommitSha)
    key, and write the reduced-schema dedup index to ``output_path``.

    Returns (total_lines_read, distinct_keys_written).
    """
    seen: set[tuple[str, str, str]] = set()
    total = 0
    written = 0
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".tmp")
    with source_path.open("r", encoding="utf-8") as src, \
         tmp_path.open("w", encoding="utf-8", newline="\n") as dst:
        for line in src:
            line = line.strip()
            if not line:
                continue
            total += 1
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("skipping malformed JSON at line %d", total)
                continue
            repo = record.get("RepoName", "")
            rule_name = record.get("RuleName", "")
            commit_sha = record.get("CommitSha", "")
            key = (repo, rule_name, commit_sha)
            if key in seen:
                continue
            seen.add(key)
            out_record = {
                "revision_id": f"{repo}::{rule_name}::{commit_sha}",
                "repo": repo,
                "rule_name": rule_name,
                "commit_sha": commit_sha,
                "timestamp": record.get("Timestamp"),
                "author": record.get("Author"),
                "message": record.get("Message"),
                "metrics_parent": record.get("Metrics_Parent", {}),
                "metrics_child": record.get("Metrics_Child", {}),
                "deltas": record.get("Deltas", {}),
                "ast_node_mutations": record.get("AST_Node_Mutations", {}),
                "meta_deltas": record.get("Meta_Deltas", {}),
            }
            dst.write(json.dumps(out_record) + "\n")
            written += 1
    tmp_path.replace(output_path)
    return total, written


def self_test() -> None:
    """Build into a scratch file and assert both the population size and, on a known
    duplicate pair, that only the FIRST occurrence's fields are kept (first-record-wins)."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp_dir:
        scratch_source = Path(tmp_dir) / "source.jsonl"
        scratch_output = Path(tmp_dir) / "index.jsonl"
        rows = [
            {"RepoName": "r/a", "RuleName": "x", "CommitSha": "s1", "Timestamp": "T1",
             "Message": "first"},
            {"RepoName": "r/a", "RuleName": "x", "CommitSha": "s1", "Timestamp": "T2",
             "Message": "duplicate, must be dropped"},
            {"RepoName": "r/a", "RuleName": "y", "CommitSha": "s1", "Timestamp": "T3",
             "Message": "distinct key, must be kept"},
        ]
        with scratch_source.open("w", encoding="utf-8", newline="\n") as fh:
            for row in rows:
                fh.write(json.dumps(row) + "\n")

        total, written = build_index(scratch_source, scratch_output)
        assert total == 3, f"expected 3 lines read, got {total}"
        assert written == 2, f"expected 2 distinct keys written, got {written}"

        out_rows = [json.loads(line) for line in scratch_output.read_text(encoding="utf-8").splitlines()]
        first_key_row = next(r for r in out_rows if r["revision_id"] == "r/a::x::s1")
        assert first_key_row["message"] == "first", (
            "first-record-wins violated: kept the second occurrence's fields instead of the first's"
        )
        second_row = next(r for r in out_rows if r["revision_id"] == "r/a::y::s1")
        assert second_row["message"] == "distinct key, must be kept"

    logger.info("self-test passed: dedup keeps the first occurrence and drops exact-key duplicates")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--source", type=Path, default=SOURCE_FILE,
                         help="Input JSONL (default: data/processed/rules_metrics_deltas_fixed.jsonl)")
    parser.add_argument("--output", type=Path, default=OUTPUT_FILE,
                         help="Output JSONL (default: data/processed/rule_revision_index_dedup.jsonl)")
    parser.add_argument("--self-test", action="store_true", help="Run the self-test and exit")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.self_test:
        self_test()
        return

    if not args.source.exists():
        raise FileNotFoundError(
            f"{args.source} not found. This file is not shipped in the package (multi-GB); "
            "see README.md and docs/PIPELINE.md for how to obtain or reproduce it."
        )

    total, written = build_index(args.source, args.output)
    logger.info("read %d lines, wrote %d distinct-key records to %s", total, written, args.output)
    if total != EXPECTED_SOURCE_LINES:
        logger.warning(
            "source line count %d does not match the expected %d; the source file may differ "
            "from the one this script was verified against",
            total, EXPECTED_SOURCE_LINES,
        )
    if written != EXPECTED_DISTINCT_KEYS:
        logger.warning(
            "distinct key count %d does not match the expected %d",
            written, EXPECTED_DISTINCT_KEYS,
        )


if __name__ == "__main__":
    main()
