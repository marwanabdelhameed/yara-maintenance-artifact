# End-to-end pipeline

For *Rule-Aware Maintenance in Detection-as-Code: An Empirical Study of YARA*. Run every command from
the repository root.

## 0. Prerequisites

- Python 3.10+
- `git` and `rg` (ripgrep) on `PATH`
- A GitHub token with public read access, only for step 1

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # add GITHUB_ACCESS_TOKEN
```

To reproduce the paper's numbers, skip steps 1 and 2 and restore the shipped datasets (step 3).
A new collection reads the current state of GitHub and can give other numbers.

## 1. Data acquisition

```bash
python scripts/collection/discover_repositories.py
python scripts/collection/extract_commit_history.py
```

## 2. Rule-aware differencing and metrics

```bash
python scripts/pipeline/rule_aware_diffing.py
python scripts/pipeline/ast_metric_extraction.py
python scripts/pipeline/patch_metadata_deltas.py
```

`scripts/pipeline/rule_aware_diffing.py` clones each repository into a temporary folder and needs the disk space for it.
It appends to its output. Before a new run, move aside `data/processed/rules_dataset_evolution.jsonl` (restored)
and `data/processed/processed_repos.txt` (generated). Keep `data/processed/yara_history_fast.csv` (restored), its input.

## 3. Restore and deduplicate

```bash
python scripts/utils/restore_large_files.py
python scripts/pipeline/build_dedup_index.py
```

## 4. Analyses

```bash
# Corpus
python scripts/analysis/corpus_counts.py
python scripts/analysis/bulk_producer_shares.py
python scripts/rerun/study_window.py
# RQ1
python scripts/pipeline/classify_text_aware.py
python scripts/rerun/rq1_anatomy_rebuild.py
python scripts/rerun/figures/rq1_meta_details_dedup.py
python scripts/analysis/rq1_anatomy_split.py
python scripts/rerun/rq2_added_strings_dedup.py
# RQ2
python scripts/rerun/rq2_crystallization_pelt_dedup.py --tau 1 --output outputs/rerun/pelt_dedup_tau1.json
# RQ3
python scripts/rerun/rq2_ioc_propagation_dedup.py
python scripts/rerun/rq3_exact_groups.py
# RQ4
python scripts/rerun/human_kappa.py --a data/annotations/round2/coder-A.xlsx --b data/annotations/round2/coder-B.xlsx --out outputs/rerun/human-kappa.md
python scripts/rerun/rq3_100.py --labels data/annotations/round2/adjudicated.xlsx --out-stem rerun-rq3-100-adjudicated
python scripts/rerun/rq3_100_records.py --labels data/annotations/round2/adjudicated.xlsx --out-stem rq3-100-records-adjudicated
# Threats to Validity
python scripts/rerun/parser_failure_rate.py --by-repo
```

## 5. File-path sensitivity check

```bash
python scripts/rerun/pathkey/build_keys.py
python scripts/rerun/pathkey/assign_paths.py
python scripts/rerun/pathkey/evo_pass2.py
python scripts/rerun/pathkey/rq2.py
python scripts/rerun/pathkey/index_pass.py
python scripts/rerun/pathkey/copies_vs_distinct.py
```
