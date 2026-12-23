#!/usr/bin/env bash
# Runs the checks that share intermediate tables, in order, on the full data.
#
# Usage, from the repository root and after the Quick start steps of README.md:
#   bash scripts/reproduce_checks.sh [OUTPUT_DIR]
#
# Results go to OUTPUT_DIR (default outputs/reproduced), so the shipped files under outputs/rerun/ stay as they are.
# Compare the two to check a number. About 48 GB of memory is enough.
set -euo pipefail

OUT="${1:-outputs/reproduced}"
DATA=data/processed
INDEX=$DATA/rule_revision_index_dedup.jsonl
EVOLUTION=$DATA/rules_dataset_evolution.jsonl
CHANGE_TYPE=$DATA/change_type_v2.jsonl
LABELS=data/manifests/repository_maintenance_labels.json
MESSAGES=outputs/rerun/message_only_labels
TABLES=$OUT/analysis_tables

for file in "$INDEX" "$EVOLUTION" "$DATA/rules_metrics_deltas_fixed.jsonl"; do
    [ -f "$file" ] || { echo "missing $file: run the Quick start steps of README.md first" >&2; exit 1; }
done
mkdir -p "$OUT/classifier_check" "$OUT/message_only_labels"

# Change class of every revision, then the tables the checks read.
python scripts/pipeline/classify_text_aware.py
python scripts/rerun/build_analysis_tables.py --dedup-index "$INDEX" --change-type "$CHANGE_TYPE" \
    --metrics "$DATA/rules_metrics_deltas_fixed.jsonl" --labels "$LABELS" \
    --ioc-csv outputs/rerun/ioc_propagation_dedup.csv --out-dir "$TABLES"

# RQ1: Table IV, change categories per population.
python scripts/rerun/category_shares_by_population.py --tables-dir "$TABLES" --out "$OUT/category_shares_by_population.json"

# RQ4: labels from the commit message alone.
python scripts/rerun/message_only_alignment.py --round2 data/annotations/round2 --index "$INDEX" \
    --repository-labels "$LABELS" --sidecar "$CHANGE_TYPE" \
    --reference-change-type "$MESSAGES/change_type_reference.json" --messages "$MESSAGES/messages.json" \
    --gemini-dir "$MESSAGES" --out-dir "$OUT/message_only_labels"

# Threats to Validity: star thresholds of 10, 25 and 50.
python scripts/rerun/star_threshold_sensitivity.py --tables-dir "$TABLES" --stars-dir outputs/rerun \
    --classification data/manifests/repository_classification.csv --dedup-index "$INDEX" \
    --earlier-dir outputs/rerun --out "$OUT/star_threshold_sensitivity.json"

# Change classifier: 180 constructed pairs.
python scripts/rerun/build_revision_frame.py --evolution "$EVOLUTION" --dedup-index "$INDEX" \
    --change-type "$CHANGE_TYPE" --labels "$LABELS" --anatomy scripts/utils/anatomy.py \
    --b1 "$TABLES/per_repo_rq1_counts.csv" --out-dir "$OUT/classifier_check"
python scripts/rerun/make_constructed_pairs.py --frame "$OUT/classifier_check/frame.csv.gz" --evolution "$EVOLUTION" \
    --anatomy scripts/utils/anatomy.py --out-dir "$OUT/classifier_check" --seed 20261217 --per-mutation 10 \
    --pool-per-group 400 --max-line-bytes 14000 --roundtrip-n 3000

# RQ2 and RQ3: change rates by position, without the dominant repositories, and the clustered test (the slowest step).
python scripts/rerun/lineage_position_test.py --tables-dir "$TABLES" --out "$OUT/lineage_position_test.json"
python scripts/rerun/dominant_repository_exclusion.py --tables-dir "$TABLES" --out "$OUT/dominant_repository_exclusion.json"
python scripts/rerun/position_model_tests.py --tables-dir "$TABLES" --labels "$LABELS" --out-dir "$OUT"
python scripts/rerun/commit_cluster_test.py --rows "$OUT/position_test_rows.csv" --out "$OUT/commit_cluster_test.json"
echo "done, results in $OUT"
