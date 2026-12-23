# Replication package

Data, scripts and outputs for *Rule-Aware Maintenance in Detection-as-Code: An Empirical Study of
YARA* (403 public GitHub repositories, 2014-2026).

## Requirements

- Python 3.10+ (developed and verified on 3.12)
- `git` and `rg` (ripgrep) on `PATH`. The RQ4 scripts call `rg`.
- About 810 MB for the package files, mostly the compressed datasets under `data/large/`
- About 13 GB more to restore the four large datasets and rebuild the revision index
- A GitHub personal access token only to collect the data again with `scripts/collection/`
- The GitHub CLI (`gh`) for `scripts/rerun/fetch_star_counts.py`

## Quick start

Run every command from the repository root.

```bash
git clone https://github.com/marwanabdelhameed/yara-maintenance-artifact.git && cd yara-maintenance-artifact
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env         # GITHUB_ACCESS_TOKEN, only for data collection

# Restore the four compressed datasets, then rebuild the revision index.
python scripts/utils/restore_large_files.py
python scripts/pipeline/build_dedup_index.py

# Example: Table I
python scripts/analysis/corpus_counts.py
```

`DATA.md` lists the size and SHA-256 of each large file. The index
`data/processed/rule_revision_index_dedup.jsonl` is not shipped, and `scripts/pipeline/build_dedup_index.py` rebuilds it.
If a full dataset is missing, a script may read the small sample under `data/samples/` instead. It then
prints a warning. The numbers then come from the sample and differ from the paper.

## Layout

```
.
├── README.md              setup and the command behind each table and figure
├── DATA.md                size, SHA-256 and restore command of each large file
├── requirements.txt       Python packages
├── config/                threshold values of the analyses
├── data/
│   ├── large/             large datasets, compressed (restore them first)
│   ├── processed/         small processed files, and where restored files go
│   ├── manifests/         repository lists and repository labels
│   ├── annotations/       labeled commits, codebook and threshold calibration
│   └── samples/           small slices for a quick test
├── scripts/               each analysis, and reproduce_checks.sh to run a group of them
│   ├── collection/        find repositories, extract commit history
│   ├── pipeline/          compare rule versions, compute metrics, deduplicate
│   ├── analysis/          corpus counts, repository shares, record-level analyses
│   ├── rerun/             analyses on the deduplicated revisions
│   ├── annotation/        sample commits for labeling, score the labels
│   ├── calibration/       sample for the edit-distance thresholds
│   └── utils/             shared helpers and the restore script
├── figures/               source of the study workflow figure
├── outputs/               results shipped with the package
└── docs/                  dataset fields, full pipeline, labeling protocol
```

## Run order for the file-path check

The file-path check counts one record per `(RepoName, FilePath, RuleName, CommitSha)`. Run its
commands in this order.

```bash
python scripts/rerun/pathkey/build_keys.py
python scripts/rerun/pathkey/assign_paths.py
python scripts/rerun/pathkey/evo_pass2.py
python scripts/rerun/pathkey/rq2.py
python scripts/rerun/pathkey/index_pass.py
```

## Reproduce each table and figure

`outputs/` ships the results listed below. A rerun overwrites them. A file marked "generated" is not
shipped and appears after the command runs. Script and output names have their own numbering, which
does not follow the paper's research questions. For example, `scripts/rerun/rq3_100.py` serves RQ4.

### Checks that share intermediate tables

One script runs these checks in order, after the Quick start steps. It writes to `outputs/reproduced/`, so
the shipped results stay in place for comparison. A full run took 55 minutes with 4 cores and 48 GB of memory.
Run times differ from the shipped files, and so may the generalized-estimating-equation fits of
`outputs/rerun/lineage_position_test.json`, which do not always converge. The paper does not use those fits.

```bash
bash scripts/reproduce_checks.sh
```

### Corpus and method

| Paper item | Command | Output |
|---|---|---|
| Table I, corpus summary | `python scripts/analysis/corpus_counts.py` | `outputs/corpus_counts.txt` |
| Table I, rule-level updates (1,366,512) and distinct revisions (804,476) | `python scripts/rerun/parser_failure_rate.py --by-repo` | `outputs/rerun/parser_failure_rate.json` |
| Corpus Construction: raw extraction records (1,451,257) | `python scripts/rerun/parser_failure_rate.py --by-repo` | `outputs/rerun/parser_failure_rate.json` |
| Corpus Construction: three-star filter | set in `scripts/collection/discover_repositories.py` | `MIN_STARS = 3` |
| Figure 1, YARA rule anatomy | none, an illustrative example | none |
| Figure 2, study workflow | none, drawn in draw.io | `figures/OverviewDynamicMaintenance.drawio` |
| Algorithm 1, rule-aware change extraction | `python scripts/pipeline/rule_aware_diffing.py`, after reading `docs/PIPELINE.md`: it appends to the restored file | `data/processed/rules_dataset_evolution.jsonl` (restored) |
| Corpus Construction: deduplication rule and its self-test | `python scripts/pipeline/build_dedup_index.py --self-test` | console |
| Corpus Construction: study window, 2014-2026 | `python scripts/rerun/study_window.py` | `outputs/rerun/study_window.json` |
| Corpus Construction: populations of the repositories with 100 or more revisions | curated input | `data/manifests/repository_maintenance_labels.json` |
| Corpus Construction: 200-rule generator-marker sample | `python scripts/rerun/generator_marker_criterion.py --db <yara_repos.db>`. The database is not shipped | `outputs/rerun/generator_marker_check.json` |
| Related Work: repositories also in the earlier study (367 of 403) | `python scripts/rerun/repository_overlap.py`, inputs in its header. The earlier study's database is not shipped | `outputs/rerun/repository_overlap.json` |
| Change classifier check: 180 constructed pairs | `bash scripts/reproduce_checks.sh` | `outputs/rerun/classifier_check/controls_summary.json`. Its `anatomy_sha256` is of the classifier file as run; the shipped `scripts/utils/anatomy.py` differs only in comments and spelling |
| Change classifier check: two models on 224 revisions | `python scripts/rerun/score_classifier_check.py --dir outputs/rerun/classifier_check` | `outputs/rerun/classifier_check/score.txt` |
| Corpus Construction: revision shares 28.9%, 91.9%, 40.9% | `python scripts/analysis/bulk_producer_shares.py` | `outputs/bulk_producer_shares_result.json` |
| Corpus Construction: source and mirror classification, with reasons | curated input | `data/manifests/repository_classification.csv` |
| History end date (10 February 2026) | `python scripts/analysis/corpus_construction_counts.py` | `outputs/corpus_construction_counts.json` |
| Aggregating (60) and unclassified (3) repositories | `python scripts/analysis/corpus_construction_counts.py` | `outputs/corpus_construction_counts.json`: `repo_type` `aggregator`, and `undetermined` plus `Not Determined` |
| Classification by consensus (317) and adjudication (86) | `python scripts/analysis/corpus_construction_counts.py` | `outputs/corpus_construction_counts.json`: `method` `consensus` and `agreements` |
| 100-rule cap: rule-changing commits above it (195 of 2,397) | `python scripts/analysis/corpus_construction_counts.py`, after `python scripts/pipeline/build_dedup_index.py` | `outputs/corpus_construction_counts.json` |
| Data Availability: analyzed commit hashes | `python scripts/utils/restore_large_files.py` | `data/processed/yara_history_fast.csv` (restored) |

### RQ1: What Changes During YARA Maintenance?

| Paper item | Command | Output |
|---|---|---|
| Table II, rule section changed by each revision | `python scripts/pipeline/classify_text_aware.py` then `python scripts/rerun/rq1_anatomy_rebuild.py` | `data/processed/change_type_v2.jsonl` (generated), `outputs/rerun/change_type_v2_crosstab.csv`, console shares |
| Cosmetic-only composition (88%) | `python scripts/rerun/pathkey/evo_pass2.py` (run order above) | `outputs/rerun/pathkey/evo_pass2.json` |
| Table III, metadata and tag operations, and the top metadata keys | `python scripts/rerun/figures/rq1_meta_details_dedup.py` | console counts, `figures/RQ1_Fig4_Metadata_Details.pdf` (generated), shipped counts in `outputs/rerun/pathkey/index_pass.json` |
| Table IV, repository and revision counts, count/AST proxy, median and quartiles | `python scripts/analysis/rq1_anatomy_split.py` | `outputs/rq1_anatomy_split_result.json` |
| Table IV, corpus share of each population | `python scripts/rerun/pathkey/index_pass.py` (run order above) | `outputs/rerun/pathkey/index_pass.json` |
| Table IV, five change categories per population, and the non-logic shares | `bash scripts/reproduce_checks.sh` | `outputs/rerun/category_shares_by_population.json` |
| Table V, type and modifiers of added strings | `python scripts/rerun/rq2_added_strings_dedup.py` | `outputs/rerun/added_strings_dedup.json` |

### RQ2: Is Lifecycle Position a Useful Maintenance Signal?

| Paper item | Command | Output |
|---|---|---|
| Lineages of six or more revisions (15,729), position 1 effect sizes | `python scripts/rerun/rq2_crystallization_pelt_dedup.py --tau 1 --output outputs/rerun/pelt_dedup_tau1.json` | `outputs/rerun/pelt_dedup_tau1.json` |
| Without the dominant repositories (0.044; 158, 65, 48) | `bash scripts/reproduce_checks.sh` | `outputs/rerun/dominant_repository_exclusion.json` |
| Change rates of first and later revisions (1.40%, 0.19%) | `bash scripts/reproduce_checks.sh` | `outputs/rerun/lineage_position_test.json` |
| Clustered test of the change rates (p=0.069, p=0.071) | `bash scripts/reproduce_checks.sh` | `outputs/rerun/commit_cluster_test.json`, `outputs/reproduced/position_test_rows.csv` (generated) |

### RQ3: How Often Does Shared Detection Content Span Multiple Rules?

| Paper item | Command | Output |
|---|---|---|
| Eligible, shared and mass-propagation commits, and string types | `python scripts/rerun/rq2_ioc_propagation_dedup.py` | `outputs/rerun/ioc_propagation_dedup.json`, `outputs/rerun/ioc_propagation_dedup.csv` |
| Table VI, most frequent shared string additions | `python scripts/rerun/rq2_ioc_propagation_dedup.py` | `outputs/rerun/shared_strings_global_dedup.csv` |
| Commits whose largest shared addition is an exact copy (106) | `python scripts/rerun/rq3_exact_groups.py` | `outputs/rerun/rq3_exact_groups.json` |
| Commits adding the Telegram API string (3) | `python scripts/rerun/pathkey/evo_pass2.py` (run order above) | `outputs/rerun/pathkey/rq3_global_old.csv` |

### RQ4: How Do Commit-Reported Intents Correspond to Observable Changes?

| Paper item | Command | Output |
|---|---|---|
| Commit-Intent Analysis: the 100 sampled commits and their frame | curated input: the shipped sample. `scripts/annotation/sample_commits.py` drew it from a census and a database that are not shipped | `data/annotations/round2/validation_task_100.jsonl`, `data/annotations/round2/validation_task_100.frame.json` |
| Commit-Intent Analysis: agreement (kappa 0.525) and disagreements by label | `python scripts/rerun/human_kappa.py --a data/annotations/round2/coder-A.xlsx --b data/annotations/round2/coder-B.xlsx --out outputs/rerun/human-kappa.md` | `outputs/rerun/human-kappa.md` |
| Table VII, intents and their correspondence with changes | `python scripts/rerun/rq3_100.py --labels data/annotations/round2/adjudicated.xlsx --out-stem rerun-rq3-100-adjudicated` | `outputs/rerun/rerun-rq3-100-adjudicated.md`, `outputs/rerun/rerun-rq3-100-adjudicated.json` |
| Message-only labels (21 of 21, 31 of 35, 13 of 44) | `bash scripts/reproduce_checks.sh` | `outputs/rerun/message_only_labels/alignment.json`, arm `gemini-M` (`outputs/rerun/message_only_labels/gemini-labels-M.json`) |
| Counts with secondary intents, and records per commit | `python scripts/rerun/rq3_100_records.py --labels data/annotations/round2/adjudicated.xlsx --out-stem rq3-100-records-adjudicated` | `outputs/rerun/rq3-100-records-adjudicated.md`, `outputs/rerun/rq3-100-records-adjudicated.json` |
| Share of records from the two largest commits (74.4%) | `python scripts/rerun/pathkey/index_pass.py` (run order above) | `outputs/rerun/pathkey/index_pass.json` |

The codebook is `data/annotations/round2/codebook.md`. The coder workbooks and the adjudicated workbook
are in `data/annotations/round2/`.

The model labels of the classifier check and of the message-only relabeling are shipped. New labels need
model accounts and may differ. `scripts/rerun/label_classifier_check.py` and
`scripts/rerun/label_commit_messages.py` produced them, the latter from
`data/annotations/message_labeling_instructions.md`.
`outputs/rerun/classifier_check/labels-gemini.jsonl` keeps failed calls, so it has 437 rows for 224 items.

### Threats to Validity

| Paper item | Command | Output |
|---|---|---|
| Parser failure rate (9.32% of 887,123), top ten repositories | `python scripts/rerun/parser_failure_rate.py --by-repo` | `outputs/rerun/parser_failure_rate.json`, `outputs/rerun/parser_failure_by_repo.json` |
| Non-logic share with the file path in the key (83.2%) | `python scripts/rerun/pathkey/build_keys.py`, then the other four (run order above) | `outputs/rerun/pathkey/evo_pass2.json` |
| Merged records that are identical copies (89.9%) | `python scripts/rerun/pathkey/copies_vs_distinct.py` | console, shipped as `outputs/rerun/pathkey/copies_vs_distinct.txt` |
| Repositories below the star filter (2,144 queried, 62.6% and 18.2%) | `python scripts/collection/star_distribution.py --created-before 2026-02-09 --out outputs/star_distribution_new.json` | `outputs/star_distribution_new.json` (generated). The paper's values are in `outputs/star_distribution.json` |
| Star thresholds of 10, 25 and 50 (69.6-72.6%, 36.1-38.8%) | `bash scripts/reproduce_checks.sh` | `outputs/rerun/star_threshold_sensitivity.json` |

The star query needs network access and returns the star counts of the day it runs. The threshold check
reads the shipped counts in `outputs/rerun/stars_query_time.json`, which `scripts/rerun/fetch_star_counts.py` wrote.

## Scope

The package covers collection, rule-level differencing, metrics, deduplication and the analyses listed
above. Four large datasets ship compressed under `data/large/`. The fifth, the revision index, is rebuilt
locally. The package also holds scripts and outputs that no table, figure or number in the paper uses.

## Citation

Cite the paper, *Rule-Aware Maintenance in Detection-as-Code: An Empirical Study of YARA*.
