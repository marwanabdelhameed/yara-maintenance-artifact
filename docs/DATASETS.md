# Datasets

## Manifests (in git)

| File | Description |
|------|-------------|
| `data/manifests/source_repositories.txt` | `owner/repo` lines for repositories labeled **original** |
| `data/manifests/repository_classification.csv` | Full classification export (`full_name`, `repo_type`, …) |
| `data/manifests/repository_maintenance_labels.json` | Maintenance population of each repository with 100 or more revisions |
| `data/manifests/repository_readme_evidence.json` | README evidence used by the generator-marker check |

The classification CSV holds 403 repositories: 340 labeled `original` (listed in `source_repositories.txt`), 60 `aggregator` and 3 undetermined. Regenerate the manifests to match a later data snapshot.

## Processed files (local, gitignored)

| File | Approx. size | Role |
|------|--------------|------|
| `yara_history_fast.csv` | ~130 MB | Per-commit rows for `.yar` / `.yara` paths |
| `rules_dataset_evolution.jsonl` | ~8 GB | Rule transitions with `RawParent` / `RawChild` |
| `rules_metrics_deltas.jsonl` | ~700 MB | AST metrics per transition |
| `rules_metrics_deltas_fixed.jsonl` | ~900 MB | Adds `Meta_Deltas`, commit messages |

## Annotations (in git)

| File | Role |
|------|------|
| `edit_distance_calibration_300.jsonl` | Human trivial / moderate / significant labels |
| `intent_taxonomy.json` | Intent category definitions |

The manual intent labels behind Table VII cover the 100-commit sample and are in `data/annotations/round2/adjudicated.xlsx`. See `docs/RQ3_MANUAL_LABELING.md`.

## Metrics JSONL schema

Each line in `rules_metrics_deltas_fixed.jsonl`:

- `RepoName`, `RuleName`, `CommitSha`, `Timestamp`, `Message`
- `Metrics_Parent` / `Metrics_Child`: `Ns`, `M`, `RDA`, `V`
- `Deltas`, `AST_Node_Mutations`, `Meta_Deltas`
