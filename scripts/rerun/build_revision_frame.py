"""One row per distinct revision with its predicted change class, the sampling frame of the check.

Usage (after build_analysis_tables.py; D = data/processed, C = outputs/rerun/classifier_check):
  python scripts/rerun/build_revision_frame.py --evolution D/rules_dataset_evolution.jsonl \
      --dedup-index D/rule_revision_index_dedup.jsonl --change-type D/change_type_v2.jsonl \
      --labels data/manifests/repository_maintenance_labels.json --anatomy scripts/utils/anatomy.py \
      --b1 outputs/rerun/analysis_tables/per_repo_rq1_counts.csv --out-dir C
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import logging
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from classifier_check_common import CLASSES, GROUPS, count_scopes, group_of, load_classifier, load_groups, sha256_file  # noqa: E402

logger = logging.getLogger("revision_frame")
EXPECTED_KEYS = 804_476
EXPECTED_GROUPS = {"aggregator": 332_849, "program_generated": 406_492, "hand_maintained": 64_072,
                   "below_threshold": 1_063}
FIELDS = ["key", "repo", "rule", "sha", "group", "sidecar_label", "recomputed_label", "flags",
          "string_overlap", "file_path", "offset", "nbytes", "parent_scopes", "child_scopes"]


def load_keys(path: Path, limit: int | None) -> set[str]:
    keys: set[str] = set()
    with path.open("r", encoding="utf-8") as handle:
        for n, line in enumerate(handle):
            if limit and n >= limit:
                break
            if line.strip():
                keys.add(json.loads(line)["revision_id"])
    return keys


def load_sidecar(path: Path, keys: set[str]) -> dict[str, dict]:
    """First sidecar row per dedup key (the sidecar has 889,213 rows)."""
    out: dict[str, dict] = {}
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            rid = row.get("revision_id")
            if rid in keys and rid not in out:
                out[rid] = {"label": row.get("change_type_v2"), "flags": row.get("flags") or []}
    return out


def build(evolution: Path, keys: set[str], sidecar: dict, labels: dict, classify, out_csv: Path,
          limit: int | None) -> dict:
    seen: set[str] = set()
    mismatch: Counter = Counter()
    cells: Counter = Counter()
    cells_sidecar: Counter = Counter()
    scope_records = Counter()
    sidecar_flag_scope = 0
    lines = 0
    t0 = time.time()
    with evolution.open("rb") as src, gzip.open(out_csv, "wt", encoding="utf-8", newline="") as dst:
        writer = csv.DictWriter(dst, fieldnames=FIELDS)
        writer.writeheader()
        offset = 0
        for raw_line in src:
            nbytes = len(raw_line)
            here = offset
            offset += nbytes
            lines += 1
            if limit and lines > limit:
                break
            if lines % 500_000 == 0:
                logger.info("evolution lines %d, frame rows %d, %.0f s", lines, len(seen), time.time() - t0)
            if not raw_line.strip():
                continue
            rec = json.loads(raw_line)
            key = f"{rec.get('RepoName')}::{rec.get('RuleName')}::{rec.get('CommitSha')}"
            if key not in keys or key in seen:
                continue
            seen.add(key)
            result = classify(rec.get("RawParent"), rec.get("RawChild"))
            side = sidecar.get(key, {})
            repo = rec.get("RepoName", "")
            group = group_of(repo, labels)
            ps, cs = count_scopes(rec.get("RawParent")), count_scopes(rec.get("RawChild"))
            scope_records["parent_has_scopes"] += int(ps > 0)
            scope_records["child_has_scopes"] += int(cs > 0)
            scope_records["scopes_key_present"] += int("scopes" in (rec.get("RawParent") or {}) or "scopes" in (rec.get("RawChild") or {}))
            if "scope_change" in (result["flags"] or []):
                scope_records["recomputed_scope_change"] += 1
            if "scope_change" in (side.get("flags") or []):
                sidecar_flag_scope += 1
            if side.get("label") != result["change_type_v2"]:
                mismatch[(side.get("label"), result["change_type_v2"])] += 1
            cells[(result["change_type_v2"], group)] += 1
            cells_sidecar[(side.get("label"), group)] += 1
            writer.writerow({"key": key, "repo": repo, "rule": rec.get("RuleName"), "sha": rec.get("CommitSha"),
                             "group": group, "sidecar_label": side.get("label"),
                             "recomputed_label": result["change_type_v2"], "flags": "|".join(result["flags"]),
                             "string_overlap": result["string_overlap"], "file_path": rec.get("FilePath"),
                             "offset": here, "nbytes": nbytes, "parent_scopes": ps, "child_scopes": cs})
    return {"lines_read": lines, "frame_rows": len(seen), "missing_keys": len(keys - seen),
            "cells_recomputed": {f"{c}|{g}": n for (c, g), n in sorted(cells.items(), key=str)},
            "cells_sidecar": {f"{c}|{g}": n for (c, g), n in sorted(cells_sidecar.items(), key=str)},
            "sidecar_vs_recomputed_mismatches": {f"{a}->{b}": n for (a, b), n in mismatch.items()},
            "n_mismatch": sum(mismatch.values()), "scope_counts": dict(scope_records),
            "sidecar_rows_flagged_scope_change": sidecar_flag_scope, "seconds": round(time.time() - t0, 1)}


def check_b1(summary: dict, b1_csv: Path) -> dict:
    """Per-group class sums of the sidecar-labelled frame must equal the per-repository table."""
    import pandas as pd
    b1 = pd.read_csv(b1_csv)
    expected = {f"{c}|{g}": int(b1.loc[b1["group"] == g, c].sum()) for g in GROUPS for c in CLASSES}
    got = summary["cells_sidecar"]
    diffs = {k: (expected[k], got.get(k, 0)) for k in expected if expected[k] != got.get(k, 0)}
    return {"cells_checked": len(expected), "cells_differing": diffs}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--evolution", type=Path)
    ap.add_argument("--dedup-index", type=Path)
    ap.add_argument("--change-type", type=Path)
    ap.add_argument("--labels", type=Path)
    ap.add_argument("--anatomy", type=Path)
    ap.add_argument("--b1", type=Path)
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--limit-lines", type=int, default=None, help="small test run; skips the positive controls")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if a.self_test:
        return self_test()
    a.out_dir.mkdir(parents=True, exist_ok=True)
    keys = load_keys(a.dedup_index, a.limit_lines)
    sidecar = load_sidecar(a.change_type, keys)
    summary = build(a.evolution, keys, sidecar, load_groups(a.labels), load_classifier(a.anatomy),
                    a.out_dir / "frame.csv.gz", a.limit_lines)
    summary["inputs"] = {str(p): {"bytes": p.stat().st_size, "sha256": sha256_file(p)}
                         for p in (a.anatomy, a.dedup_index, a.change_type, a.labels, a.b1)}
    summary["inputs"][str(a.evolution)] = {"bytes": a.evolution.stat().st_size, "sha256": "not hashed (8.8 GB)"}
    if not a.limit_lines:
        summary["b1_check"] = check_b1(summary, a.b1)
        group_sums = Counter()
        for cell, n in summary["cells_sidecar"].items():
            group_sums[cell.split("|")[1]] += n
        summary["group_sums"] = dict(group_sums)
        ok = (summary["frame_rows"] == EXPECTED_KEYS and dict(group_sums) == EXPECTED_GROUPS
              and not summary["b1_check"]["cells_differing"])
        summary["positive_controls_pass"] = ok
        (a.out_dir / "frame_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
        if not ok:
            logger.error("positive controls failed; see frame_summary.json")
            return 2
    else:
        (a.out_dir / "frame_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    logger.info("frame rows %d, mismatches %d", summary["frame_rows"], summary["n_mismatch"])
    return 0


def self_test() -> int:
    anatomy = Path(__file__).resolve().parents[1] / "utils" / "anatomy.py"
    classify = load_classifier(anatomy)
    parent = {"rule_name": "r", "tags": [], "metadata": [{"d": "a"}], "strings": [{"name": "$a", "value": "x", "type": "text", "modifiers": []}],
              "raw_condition": "condition:\n  $a\n", "raw_meta": "meta:\n d = \"a\"\n", "raw_strings": "strings:\n $a = \"x\"\n"}
    child = json.loads(json.dumps(parent))
    child["metadata"] = [{"d": "b"}]
    rec = {"RepoName": "o/r", "RuleName": "r", "CommitSha": "c1", "FilePath": "f.yar", "RawParent": parent, "RawChild": child}
    dup = dict(rec)
    dup["RawChild"] = parent
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        evo = t / "evo.jsonl"
        evo.write_text(json.dumps(rec) + "\n" + json.dumps(dup) + "\n", encoding="utf-8")
        out = t / "frame.csv.gz"
        summary = build(evo, {"o/r::r::c1"}, {"o/r::r::c1": {"label": "metadata_only", "flags": []}}, {}, classify, out, None)
        assert summary["frame_rows"] == 1, summary
        assert summary["n_mismatch"] == 0, summary
        with gzip.open(out, "rt", encoding="utf-8") as handle:
            row = next(csv.DictReader(handle))
        assert row["recomputed_label"] == "metadata_only" and row["offset"] == "0", row
        # the second line (a duplicate key) must not replace the first
        assert row["group"] == "below_threshold"
    print("build_revision_frame self-test: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
