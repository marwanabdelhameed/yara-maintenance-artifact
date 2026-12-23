# Sample datasets

These truncated JSONL files (50 transitions each) support smoke-testing the pipeline without downloading multi-gigabyte artifacts.

For full reproduction, place the complete files under `data/processed/`:

| File | Role |
|------|------|
| `yara_history_fast.csv` | Commit history per `.yar` / `.yara` file |
| `rules_dataset_evolution.jsonl` | Rule-level parent/child snapshots |
| `rules_metrics_deltas.jsonl` | AST metrics per transition |
| `rules_metrics_deltas_fixed.jsonl` | Enriched with metadata deltas and commit messages |

See `docs/DATASETS.md` for generation order and expected sizes.
