# Paper artifacts map

Maps the tables, figures and algorithm of *Rule-Aware Maintenance in Detection-as-Code: An Empirical
Study of YARA* to scripts. Run all scripts from the repository root. The commands, with their arguments,
are in `README.md`. A file marked "generated" or "restored" is not shipped.

## Corpus and method

| Paper item | Script | Output |
|---|---|---|
| Table I, corpus summary | `scripts/analysis/corpus_counts.py` | `outputs/corpus_counts.txt` |
| Table I, rule-level updates and distinct revisions | `scripts/rerun/parser_failure_rate.py` | `outputs/rerun/parser_failure_rate.json` |
| Raw extraction records | `scripts/rerun/parser_failure_rate.py` | `outputs/rerun/parser_failure_rate.json` |
| Figure 1, YARA rule anatomy | none, an illustrative example | none |
| Figure 2, study workflow | none, drawn in draw.io | `figures/OverviewDynamicMaintenance.drawio` |
| Algorithm 1, rule-aware change extraction | `scripts/pipeline/rule_aware_diffing.py` | `data/processed/rules_dataset_evolution.jsonl` (restored) |
| Generator-marker sample | `scripts/rerun/generator_marker_criterion.py` | `outputs/rerun/generator_marker_check.json` |
| History end date (10 February 2026) | `scripts/analysis/corpus_construction_counts.py` | `outputs/corpus_construction_counts.json` |
| Aggregating (60) and unclassified (3) repositories | `scripts/analysis/corpus_construction_counts.py` | `outputs/corpus_construction_counts.json` |
| Classification by consensus (317) and adjudication (86) | `scripts/analysis/corpus_construction_counts.py` | `outputs/corpus_construction_counts.json` |
| 100-rule cap: rule-changing commits above it (195 of 2,397) | `scripts/analysis/corpus_construction_counts.py` | `outputs/corpus_construction_counts.json` |
| Overlap with the earlier study | `scripts/rerun/repository_overlap.py` | `outputs/rerun/repository_overlap.json` |
| Classifier check, constructed pairs | `scripts/rerun/make_constructed_pairs.py` | `outputs/rerun/classifier_check/controls_summary.json` |
| Classifier check, two models | `scripts/rerun/score_classifier_check.py` | `outputs/rerun/classifier_check/score.txt` |
| Shared tables of the sensitivity checks | `scripts/rerun/build_analysis_tables.py` | `outputs/reproduced/analysis_tables/` (generated) |

## RQ1: What Changes During YARA Maintenance?

| Paper item | Script | Output |
|---|---|---|
| Table II, rule section changed | `scripts/pipeline/classify_text_aware.py`, `scripts/rerun/rq1_anatomy_rebuild.py` | `outputs/rerun/change_type_v2_crosstab.csv` |
| Table III, metadata and tag operations | `scripts/rerun/figures/rq1_meta_details_dedup.py` | console, also `outputs/rerun/pathkey/index_pass.json` |
| Table IV, counts and count/AST proxy | `scripts/analysis/rq1_anatomy_split.py` | `outputs/rq1_anatomy_split_result.json` |
| Table IV, corpus shares | `scripts/rerun/pathkey/index_pass.py` | `outputs/rerun/pathkey/index_pass.json` |
| Table IV, categories per population | `scripts/rerun/category_shares_by_population.py` | `outputs/rerun/category_shares_by_population.json` |
| Table V, added strings | `scripts/rerun/rq2_added_strings_dedup.py` | `outputs/rerun/added_strings_dedup.json` |

## RQ2: Is Lifecycle Position a Useful Maintenance Signal?

| Paper item | Script | Output |
|---|---|---|
| Effect sizes, position 1 against later | `scripts/rerun/rq2_crystallization_pelt_dedup.py` | `outputs/rerun/pelt_dedup_tau1.json` |
| Without the dominant repositories | `scripts/rerun/dominant_repository_exclusion.py` | `outputs/rerun/dominant_repository_exclusion.json` |
| Change rates by position | `scripts/rerun/lineage_position_test.py` | `outputs/rerun/lineage_position_test.json` |
| Clustered test | `scripts/rerun/position_model_tests.py`, `scripts/rerun/commit_cluster_test.py` | `outputs/rerun/commit_cluster_test.json` |

## RQ3: How Often Does Shared Detection Content Span Multiple Rules?

| Paper item | Script | Output |
|---|---|---|
| Commit counts and mass propagation | `scripts/rerun/rq2_ioc_propagation_dedup.py` | `outputs/rerun/ioc_propagation_dedup.json` |
| Table VI, shared string additions | `scripts/rerun/rq2_ioc_propagation_dedup.py` | `outputs/rerun/shared_strings_global_dedup.csv` |
| Exact-copy groups | `scripts/rerun/rq3_exact_groups.py` | `outputs/rerun/rq3_exact_groups.json` |

## RQ4: How Do Commit-Reported Intents Correspond to Observable Changes?

| Paper item | Script or data | Output |
|---|---|---|
| Table VII, intent distribution | `scripts/rerun/rq3_100.py` with `data/annotations/round2/adjudicated.xlsx` | `outputs/rerun/rerun-rq3-100-adjudicated.md` |
| Agreement between coders | `scripts/rerun/human_kappa.py` | `outputs/rerun/human-kappa.md` |
| Secondary intents and record counts | `scripts/rerun/rq3_100_records.py` | `outputs/rerun/rq3-100-records-adjudicated.md` |
| Message-only relabeling | `scripts/rerun/message_only_alignment.py` | `outputs/rerun/message_only_labels/alignment.json` |

## Threats to Validity

| Paper item | Script | Output |
|---|---|---|
| Parser failures | `scripts/rerun/parser_failure_rate.py` | `outputs/rerun/parser_failure_by_repo.json` |
| File path in the deduplication key | `scripts/rerun/pathkey/build_keys.py`, `scripts/rerun/pathkey/assign_paths.py`, `scripts/rerun/pathkey/evo_pass2.py`, `scripts/rerun/pathkey/rq2.py`, `scripts/rerun/pathkey/index_pass.py` | `outputs/rerun/pathkey/evo_pass2.json`, `outputs/rerun/pathkey/rq2.json`, `outputs/rerun/pathkey/index_pass.json` |
| Identical copies among merged records | `scripts/rerun/pathkey/copies_vs_distinct.py` | `outputs/rerun/pathkey/copies_vs_distinct.txt` |
| Star distribution | `scripts/collection/star_distribution.py` | `outputs/star_distribution.json` |
| Star thresholds | `scripts/rerun/star_threshold_sensitivity.py` | `outputs/rerun/star_threshold_sensitivity.json` |
