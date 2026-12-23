"""Shared path helpers for the replication package."""
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PACKAGE_ROOT / "data"
PROCESSED_DIR = DATA_DIR / "processed"
SAMPLES_DIR = DATA_DIR / "samples"
OUTPUTS_DIR = PACKAGE_ROOT / "outputs"
RERUN_DIR = OUTPUTS_DIR / "rerun"
CONFIG_DIR = PACKAGE_ROOT / "config"

# Standard pipeline artifacts (under data/processed/)
YARA_HISTORY_CSV = PROCESSED_DIR / "yara_history_fast.csv"
RULES_EVOLUTION_JSONL = PROCESSED_DIR / "rules_dataset_evolution.jsonl"
RULES_METRICS_DELTAS_JSONL = PROCESSED_DIR / "rules_metrics_deltas.jsonl"
RULES_METRICS_FIXED_JSONL = PROCESSED_DIR / "rules_metrics_deltas_fixed.jsonl"
RULE_REVISION_INDEX_DEDUP_JSONL = PROCESSED_DIR / "rule_revision_index_dedup.jsonl"
RULE_REVISION_INDEX_JSONL = PROCESSED_DIR / "rule_revision_index.jsonl"


def resolve_dataset(filename: str, prefer_processed: bool = True) -> Path:
    """Return path to a dataset, preferring data/processed/ then data/samples/."""
    if prefer_processed:
        candidate = PROCESSED_DIR / filename
        if candidate.exists():
            return candidate
    sample_names = [
        filename.replace(".jsonl", "_sample.jsonl"),
        filename.replace("_fixed.jsonl", "_sample.jsonl"),
    ]
    for sample_name in sample_names:
        sample = SAMPLES_DIR / sample_name
        if sample.exists():
            logger.warning(
                "Reading the sample %s instead of %s, so numbers will differ from the full data. "
                "Restore it with: python scripts/utils/restore_large_files.py --files %s",
                sample, PROCESSED_DIR / filename, filename,
            )
            return sample
    return PROCESSED_DIR / filename
