# Large files: shipped compressed under data/large/, not as raw JSONL/CSV

Five processed datasets exceed GitHub's 50 MB per-file limit as raw JSONL/CSV. Four of them are
shipped inside this repository, gzip-compressed, under `data/large/` (the two largest split into
parts under 45 MB each, plain byte-concatenation of the `.gz` file -- joining the parts
reproduces the original `.gz` exactly). Restore all four to `data/processed/` with one command,
which also checks each restored file's SHA-256 against the table below:

```
python scripts/utils/restore_large_files.py
```

The fifth, `rule_revision_index_dedup.jsonl`, is not shipped in any form: it is rebuilt instead
(see the note below).

| Relative path | Size | SHA-256 (of the restored raw file) |
|---|---|---|
| `data/processed/rules_dataset_evolution.jsonl` | 8,835,087,315 bytes (8.23 GiB) | `696bd7ea32509ac028d08c08f5d2f13dfdcb92adab30103cdc587e1733f92c8e` |
| `data/processed/rules_metrics_deltas_fixed.jsonl` | 973,335,666 bytes (928 MiB) | `d9fbe1280a9da2ddd5de1674d36afc767836ee7c0b3a0b3f2bb5e3f21476df6c` |
| `data/processed/rule_revision_index_dedup.jsonl` | 656,212,554 bytes (626 MiB) | `738458653966db1fbaf1c3c0732cc05c5d7508605b2c054e95e6523db10cfbb4` |
| `data/processed/yara_history_fast.csv` | 136,637,062 bytes (130 MiB) | `cbeaa0f76dd8eaf9c1d735825ba3f0b4ea8e3cca4e93f34657389f4376115604` |
| `data/processed/rule_revision_index.jsonl` | 1,627,195,186 bytes (1.52 GiB) | `bacbf7e2bc2dfca76b6ccd01c660c45b6836ffc050d276aaf661b63bbac5c88a` |

Notes:

- `rule_revision_index_dedup.jsonl` does not have to be downloaded or restored: it is fully
  rebuildable from `rules_metrics_deltas_fixed.jsonl` by running
  `python scripts/pipeline/build_dedup_index.py` (first-record-wins deduplication on
  `(RepoName, RuleName, CommitSha)`; `--self-test` asserts the rule in both directions on a small
  fixture). The SHA-256 above is for the copy this rule was verified against, so a rebuild can be
  checked against it.
- `restore_large_files.py --self-test` round-trips a synthetic split-and-gzipped file through the
  same join-then-gunzip path and asserts a corrupted part is caught, not silently accepted. Pass
  `--out-dir` to restore into a scratch directory instead of `data/processed/`, and `--files` to
  restore only some of the four.
- `data/samples/*.jsonl` and `data/processed/rq2_intent_classification.jsonl` in this repository
  are small enough to ship directly and are not affected by this exclusion.
- Verify a downloaded file with `sha256sum <path>` (or `certutil -hashfile <path> SHA256` on
  Windows) and compare against the table above before running any script against it.
- `rule_revision_index.jsonl` is the un-deduplicated extraction index, row-aligned with
  `rules_metrics_deltas_fixed.jsonl` (`scripts/rerun/pathkey/check_align.py`). The path-aware key
  script `scripts/rerun/pathkey/index_pass.py` reads it, together with
  `outputs/rerun/pathkey/metrics_filepath.txt` written by `assign_paths.py`.
- `scripts/rerun/rq3_100.py` needs `rule_revision_index_dedup.jsonl` and `rules_metrics_deltas_fixed.jsonl`;
  `scripts/rerun/rq3_100_records.py` needs those two plus `rules_dataset_evolution.jsonl` (for the
  Refactoring-subtype join). See `docs/RQ3_MANUAL_LABELING.md`.
- `data/processed/change_type_v2.jsonl` (342 MB, per-revision RQ1 text-aware classification, one
  row per distinct `repo::rule::sha` key) is not shipped: it is
  regenerated in about 4 minutes by `python scripts/pipeline/classify_text_aware.py`, which needs
  `rules_dataset_evolution.jsonl` and `rules_metrics_deltas_fixed.jsonl` above. It also (re)writes
  `outputs/rerun/change_type_v2_crosstab.csv`, already shipped in this repository, which
  `scripts/rerun/rq1_anatomy_rebuild.py` and `scripts/rerun/figures/rq1_anatomy_v2_dedup.py` read.
