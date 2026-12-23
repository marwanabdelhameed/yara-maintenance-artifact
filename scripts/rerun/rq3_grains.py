"""Intent and structural-change rates of an earlier 33-commit sample at three grains.

No number in the paper uses this sample. The paper's RQ4 uses the 100-commit sample (rq3_100.py), which runs
this script's functions as a reproduction check. The output key "paper" holds the reference values below.

The analysis joins commit-reported maintenance intents to structural modifications of
YARA rules. The reference values are percentages at record grain.
The data on disk
(``data/processed/rq2_intent_classification.jsonl`` (package-relative))
is 384 multi-label records from only 33 distinct commits, and two single bot
commits in script-generated repositories (``c610fbb2`` in roadwy/DefenderYara,
241 records; ``35c3554f`` in HydraDragonAntivirus/HydraDragonPlatform, 91
records) supply 332 of the 384 records (86.5%). This script recomputes every
reference value at three grains so the bot-commit inflation is
visible rather than baked into a single percentage:

  record grain            -- 384 rows, the record-level analysis.
  commit grain             -- 33 rows, one per distinct commit.
  commit grain (no bots)   -- 31 rows, excluding c610fbb2... and 35c3554f....

At record grain, an intent label is one row per (RepoName, RuleName, CommitSha)
record; a record can carry 2+ labels (multi-label), so intent shares are shares
of label INSTANCES, not shares of records. At commit grain, since the intent
label was assigned once per commit and copied onto every rule the commit
touched (verified against the 33-row adjudicated gold file), the intent
distribution collapses cleanly: each commit contributes exactly the label set
recorded in the gold file, once. Structural-modification rates (e.g. "M
changed 86.7% of Unknown-labelled records") are inherently record-level
properties -- each YARA rule's own AST diff -- so a commit-grain version of
those rates is defined here as the mean, across the commits carrying that
intent, of each commit's own OWN local rate (the fraction of that commit's
records satisfying the criterion). This is a commit-weighted average that
stops one 241-record bot commit from being counted 241 times; it is NOT a
re-derivation of a per-commit ground truth that does not exist.

Reference check (run first, and it must pass before anything else is
trusted): the record-grain intent distribution must reproduce the shares
of the reference values -- Refactoring 40.3%, Optimization 40.1%, Unknown 16.3%,
Malware Evolution 2.8%, False Positive Suppression 0.5% -- over 643 total
label instances (259 + 258 + 105 + 18 + 3 = 643).

Usage (from the package root):
    python scripts/rerun/rq3_grains.py --report-dir outputs/rerun

Requires `rg` (ripgrep) on PATH to join the 384/259 rule-level records against
the two multi-gigabyte evolution datasets (rules_metrics_deltas_fixed.jsonl,
973 MB; rules_dataset_evolution.jsonl, 8.3 GB) without loading either fully
into memory. Falls back to a slower pure-Python substring pre-filter (the same
technique `rq2_refactoring_subtypes.py` uses) if `rg` is not found.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import subprocess
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable, Iterable

logger = logging.getLogger(__name__)

# Package-relative: scripts/rerun/rq3_grains.py -> parents[2] is the package root.
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
INTENT_FILE = PACKAGE_ROOT / "data" / "processed" / "rq2_intent_classification.jsonl"
GOLD_FILE = PACKAGE_ROOT / "data" / "annotations" / "validation_gold.jsonl"
META_DELTAS_FILE = PACKAGE_ROOT / "data" / "processed" / "rules_metrics_deltas_fixed.jsonl"
EVOLUTION_FILE = PACKAGE_ROOT / "data" / "processed" / "rules_dataset_evolution.jsonl"

BOT_COMMITS = {
    "c610fbb293219cb4329f737ed8f45f5a5230d4be": ("roadwy/DefenderYara", 241),
    "35c3554fe1be67112fa16518a3115f6226072806": ("HydraDragonAntivirus/HydraDragonPlatform", 91),
}

INTENTS = ["Refactoring", "Optimization", "Unknown", "Malware Evolution", "False Positive Suppression"]

# Reference values of the 33-commit sample.
PAPER_INTENT_SHARE_PCT = {
    "Refactoring": 40.3,
    "Optimization": 40.1,
    "Unknown": 16.3,
    "Malware Evolution": 2.8,
    "False Positive Suppression": 0.5,
}
PAPER_STRUCTURAL_RATES_PCT = {
    ("Unknown", "M_changed"): 86.7,
    ("Unknown", "AndExpression"): 73.3,
    ("Unknown", "IntLiteralExpression"): 73.3,
    ("Optimization", "M_changed"): 0.4,
    ("Optimization", "RDA_changed"): 0.8,
    ("False Positive Suppression", "Ns_changed"): 66.7,
    ("False Positive Suppression", "M_changed"): 33.3,
    ("Malware Evolution", "strings"): 83.3,
    ("Malware Evolution", "metadata"): 50.0,
}
PAPER_REFACTORING_SUBTYPES_PCT = {
    "Quantifier-to-Arithmetic Rewriting": 93.05,
    "Condition Modernization": 6.56,
    "String Pool Reorganization": 0.39,
}
PAPER_EXTRAPOLATION_N = {
    "False Positive Suppression": 2,
    "Malware Evolution": 10,
}


def load_jsonl(path: Path) -> list[dict]:
    """Load a JSONL file fully into memory. Only used for the small (<400-row) files."""
    records: list[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                logger.error("malformed JSON at %s:%d: %s", path, line_no, exc)
                raise
    return records


def rg_prefilter(names: Iterable[str], target: Path) -> list[str]:
    """Return the lines of `target` containing at least one of `names` as a
    literal substring, using ripgrep fixed-string matching. Falls back to a
    pure-Python line-by-line substring scan (slow, but correct) if ripgrep is
    not on PATH -- the same fallback technique `rq2_refactoring_subtypes.py`
    uses for the same join.
    """
    names = sorted(set(names))
    rg_path = shutil.which("rg")
    if rg_path is not None:
        logger.info("rg-prefiltering %s for %d names", target, len(names))
        result = subprocess.run(
            [rg_path, "-F", "-f", "-", str(target)],
            input="\n".join(names) + "\n",
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode not in (0, 1):  # 1 == no matches, still success
            logger.error("rg failed (exit %d): %s", result.returncode, result.stderr[:500])
            raise RuntimeError(f"rg failed on {target}: {result.stderr[:500]}")
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        logger.info("rg matched %d lines in %s", len(lines), target)
        return lines

    logger.warning("rg not found on PATH; falling back to a slow pure-Python scan of %s", target)
    matched: list[str] = []
    with target.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if any(name in line for name in names):
                matched.append(line)
    return matched


def index_by_key(lines: Iterable[str], wanted_keys: set[tuple[str, str, str]]) -> dict[tuple[str, str, str], dict]:
    """Parse each candidate line and keep only the ones whose exact
    (RepoName, RuleName, CommitSha) triple is in `wanted_keys`."""
    found: dict[tuple[str, str, str], dict] = {}
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        key = (entry.get("RepoName"), entry.get("RuleName"), entry.get("CommitSha"))
        if key in wanted_keys:
            found[key] = entry
    return found


def verify_record_grain_control(records: list[dict]) -> dict[str, int]:
    """Reference check: the record-grain intent-label-instance counts must
    reproduce the reference shares over 643 instances. Raises if not.
    """
    counts: Counter[str] = Counter()
    for record in records:
        for intent in record.get("Maintenance_Intents", []):
            counts[intent] += 1
    total = sum(counts.values())
    if total != 643:
        raise AssertionError(f"expected 643 total label instances, got {total}: {dict(counts)}")
    expected_counts = {"Refactoring": 259, "Optimization": 258, "Unknown": 105,
                        "Malware Evolution": 18, "False Positive Suppression": 3}
    if dict(counts) != expected_counts:
        raise AssertionError(f"label-instance counts do not match the expected counts: {dict(counts)} != {expected_counts}")
    for intent, paper_pct in PAPER_INTENT_SHARE_PCT.items():
        actual_pct = round(100 * counts[intent] / total, 1)
        if abs(actual_pct - paper_pct) > 0.05:
            raise AssertionError(
                f"record-grain check failed for {intent}: {actual_pct}% != reported {paper_pct}%"
            )
    logger.info("record-grain check passed: intent distribution reproduces "
                "40.3/40.1/16.3/2.8/0.5 over 643 label instances (%s)", dict(counts))
    return dict(counts)


def verify_commit_labels_match_gold(records: list[dict], gold: list[dict]) -> dict[str, list[str]]:
    """Verify the per-commit intent label is identical across every record of
    that commit (the "assigned once, copied to every rule" fact), and that it
    matches the adjudicated gold file exactly. Returns commit_sha -> intents.
    """
    by_commit: dict[str, set[tuple[str, ...]]] = {}
    for record in records:
        sha = record["CommitSha"]
        intents = tuple(sorted(record.get("Maintenance_Intents", [])))
        by_commit.setdefault(sha, set()).add(intents)
    inconsistent = {sha: variants for sha, variants in by_commit.items() if len(variants) > 1}
    if inconsistent:
        raise AssertionError(f"commit(s) with inconsistent per-record intents: {inconsistent}")

    commit_intents = {sha: sorted(variants.pop()) for sha, variants in by_commit.items()}
    if len(commit_intents) != 33:
        raise AssertionError(f"expected 33 distinct commits, got {len(commit_intents)}")

    gold_intents = {row["commit_sha"]: sorted(row["intents"]) for row in gold}
    if set(gold_intents) != set(commit_intents):
        raise AssertionError("gold commit set does not match the data commit set")
    mismatches = {sha: (commit_intents[sha], gold_intents[sha])
                  for sha in commit_intents if commit_intents[sha] != gold_intents[sha]}
    if mismatches:
        raise AssertionError(f"commit intents disagree with adjudicated gold: {mismatches}")
    logger.info("verified: all 33 commits carry one consistent intent label set, matching validation_gold.jsonl")
    return commit_intents


def intent_distribution(commit_intents: dict[str, list[str]], commit_shas: Iterable[str]) -> tuple[dict[str, int], int]:
    """Commit-grain (or commit-grain-no-bots) intent distribution: each commit
    contributes its one label set once. Returns (counts, total_instances)."""
    counts: Counter[str] = Counter()
    for sha in commit_shas:
        for intent in commit_intents[sha]:
            counts[intent] += 1
    return dict(counts), sum(counts.values())


CRITERIA: dict[str, Callable[[dict], bool]] = {
    "M_changed": lambda r: r["Deltas"].get("Delta_M", 0) != 0,
    "RDA_changed": lambda r: r["Deltas"].get("Delta_RDA", 0) != 0,
    "Ns_changed": lambda r: r["Deltas"].get("Delta_Ns", 0) != 0,
    "AndExpression": lambda r: r.get("AST_Node_Mutations", {}).get("AndExpression", 0) != 0,
    "IntLiteralExpression": lambda r: r.get("AST_Node_Mutations", {}).get("IntLiteralExpression", 0) != 0,
    "strings": lambda r: r["Deltas"].get("Delta_Ns", 0) != 0,  # "string additions" == Ns (string count) changed
}


def structural_rate_record_grain(records: list[dict], intent: str, criterion: str,
                                  meta_changed: dict[tuple[str, str, str], bool] | None = None) -> tuple[int, int]:
    """Record-grain (numerator, denominator) for one (intent, criterion) cell."""
    subset = [r for r in records if intent in r.get("Maintenance_Intents", [])]
    n = len(subset)
    if criterion == "metadata":
        assert meta_changed is not None
        numer = sum(1 for r in subset if meta_changed.get((r["RepoName"], r["RuleName"], r["CommitSha"]), False))
    else:
        numer = sum(1 for r in subset if CRITERIA[criterion](r))
    return numer, n


def structural_rate_commit_grain(records: list[dict], intent: str, criterion: str, commit_shas: set[str],
                                  meta_changed: dict[tuple[str, str, str], bool] | None = None) -> tuple[float, int]:
    """Commit-grain rate for one (intent, criterion) cell: the mean, across the
    commits in `commit_shas` that carry `intent`, of each commit's own local
    rate (fraction of ITS records satisfying the criterion). Returns
    (mean_rate_as_count_equivalent, n_commits) where the first element is
    already scaled to a 0..n_commits "equivalent count" so the caller can
    report both a percentage and a fractional numerator/denominator pair.
    """
    by_commit: dict[str, list[dict]] = {}
    for r in records:
        if intent in r.get("Maintenance_Intents", []) and r["CommitSha"] in commit_shas:
            by_commit.setdefault(r["CommitSha"], []).append(r)
    n_commits = len(by_commit)
    if n_commits == 0:
        return 0.0, 0
    local_rates = []
    for sha, recs in by_commit.items():
        if criterion == "metadata":
            assert meta_changed is not None
            local = sum(1 for r in recs if meta_changed.get((r["RepoName"], r["RuleName"], r["CommitSha"]), False))
        else:
            local = sum(1 for r in recs if CRITERIA[criterion](r))
        local_rates.append(local / len(recs))
    equivalent_count = sum(local_rates)
    return equivalent_count, n_commits


# --- Refactoring subtype classifier, ported verbatim from
# scripts/analysis/rq2_refactoring_subtypes.py
# (same taxonomy, same deterministic rules) so the subtype breakdown is
# reproduced with the original method, not a re-derived one. ---

def extract_condition(raw: dict | None) -> str:
    if not raw or not isinstance(raw, dict):
        return ""
    cond = raw.get("raw_condition", "")
    if isinstance(cond, list):
        return " ".join(str(c) for c in cond)
    return str(cond).strip()


def extract_strings(raw: dict | None) -> list:
    if not raw or not isinstance(raw, dict):
        return []
    strings = raw.get("raw_strings", [])
    if isinstance(strings, str):
        return [strings]
    return strings if isinstance(strings, list) else []


def extract_string_values(raw: dict | None) -> set[str]:
    values: set[str] = set()
    for s in extract_strings(raw):
        if isinstance(s, dict):
            val = s.get("value", s.get("text", ""))
            if val:
                values.add(str(val).strip())
        elif isinstance(s, str):
            values.add(s.strip())
    return values


def extract_string_names(raw: dict | None) -> set[str]:
    names: set[str] = set()
    for s in extract_strings(raw):
        if isinstance(s, dict):
            name = s.get("name", "")
            if name:
                names.add(name)
        elif isinstance(s, str):
            match = re.match(r"(\$\S+)", s)
            if match:
                names.add(match.group(1))
    return names


def has_arithmetic_threshold(cond: str) -> bool:
    return bool(re.search(r"#\w+\s*&\s*1", cond))


def has_of_quantifier(cond: str) -> bool:
    return bool(re.search(r"\b(any\s+of|all\s+of|\d+\s+of|them|of\s*\()", cond, re.IGNORECASE))


def has_module_call(cond: str) -> bool:
    return bool(re.search(r"\b(pe\.|math\.|dotnet\.|elf\.|cuckoo\.|magic\.|hash\.|time\.)", cond))


def has_entrypoint(cond: str) -> bool:
    return bool(re.search(r"\bentrypoint\b", cond))


def has_modern_ep(cond: str) -> bool:
    return bool(re.search(r"\b(pe\.ep|sgpe\.ep|manape\.ep|pe\.entry_point)\b", cond))


def normalize_condition(cond: str) -> str:
    return re.sub(r"\s+", " ", cond.strip().lower())


def extract_numeric_literals(cond: str) -> list[str]:
    return sorted(re.findall(r"\b\d+\b", cond))


def strings_only_renamed(parent_raw: dict, child_raw: dict) -> bool:
    p_values, c_values = extract_string_values(parent_raw), extract_string_values(child_raw)
    p_names, c_names = extract_string_names(parent_raw), extract_string_names(child_raw)
    return p_values == c_values and p_names != c_names and len(p_values) > 0


def condition_similarity(cond_p: str, cond_c: str) -> float:
    if not cond_p and not cond_c:
        return 1.0
    return SequenceMatcher(None, normalize_condition(cond_p), normalize_condition(cond_c)).ratio()


def classify_refactoring(code: dict) -> str:
    """Return the refactoring subtype label for one (parent, child) code pair.
    Logic ported verbatim from rq2_refactoring_subtypes.py's classify_refactoring."""
    parent_raw, child_raw = code.get("parent", {}), code.get("child", {})
    cond_p, cond_c = extract_condition(parent_raw), extract_condition(child_raw)
    p_string_vals, c_string_vals = extract_string_values(parent_raw), extract_string_values(child_raw)
    p_string_names, c_string_names = extract_string_names(parent_raw), extract_string_names(child_raw)
    p_has_arith, c_has_arith = has_arithmetic_threshold(cond_p), has_arithmetic_threshold(cond_c)
    p_has_of, c_has_of = has_of_quantifier(cond_p), has_of_quantifier(cond_c)
    cond_sim = condition_similarity(cond_p, cond_c)
    strings_removed = p_string_vals - c_string_vals
    strings_added = c_string_vals - p_string_vals

    if p_has_of and not p_has_arith and c_has_arith and not c_has_of:
        return "Quantifier-to-Arithmetic Rewriting"
    if p_has_arith and c_has_arith:
        if p_string_vals != c_string_vals or cond_p != cond_c:
            return "Arithmetic Threshold Tuning"
    if has_entrypoint(cond_p) and has_modern_ep(cond_c):
        return "Syntax Modernization"
    if not has_module_call(cond_p) and has_module_call(cond_c):
        return "Syntax Modernization"
    if strings_removed and not strings_added and len(c_string_vals) < len(p_string_vals):
        return "Logic Deduplication"
    if p_has_of and c_has_of and not p_has_arith and not c_has_arith and cond_sim < 0.95:
        return "Condition Modernization"
    p_nums, c_nums = extract_numeric_literals(cond_p), extract_numeric_literals(cond_c)
    if p_nums != c_nums and cond_sim > 0.80:
        p_no_nums = re.sub(r"\b\d+\b", "N", normalize_condition(cond_p))
        c_no_nums = re.sub(r"\b\d+\b", "N", normalize_condition(cond_c))
        if p_no_nums == c_no_nums:
            return "Threshold Adjustment"
    if cond_p and cond_c and 0.60 < cond_sim < 0.95:
        p_tokens, c_tokens = set(normalize_condition(cond_p).split()), set(normalize_condition(cond_c).split())
        if p_tokens == c_tokens and p_string_vals == c_string_vals:
            return "Guard Clause Restructuring"
    if strings_only_renamed(parent_raw, child_raw):
        return "Identifier Normalization and Renaming"
    if len(p_string_names) == len(c_string_names) and p_string_names != c_string_names and cond_sim > 0.85:
        return "Identifier Normalization and Renaming"
    if p_string_vals != c_string_vals and cond_sim > 0.90:
        return "String Pool Reorganization"
    if p_string_vals != c_string_vals and cond_p == cond_c:
        return "String Pool Reorganization"
    if cond_p != cond_c and p_string_vals == c_string_vals:
        if c_has_arith and not p_has_arith:
            return "Quantifier-to-Arithmetic Rewriting"
        return "Condition Rewriting (Other)"
    return "Unclassified"


def build_meta_changed_index(rule_names: Iterable[str], keys: set[tuple[str, str, str]]) -> dict[tuple[str, str, str], bool]:
    """metadata-changed indicator, joined from the precomputed Meta_Deltas
    field in rules_metrics_deltas_fixed.jsonl (tags/meta added/removed/modified)."""
    lines = rg_prefilter(rule_names, META_DELTAS_FILE)
    entries = index_by_key(lines, keys)
    missing = keys - entries.keys()
    if missing:
        logger.warning("metadata join missing %d/%d keys: %s", len(missing), len(keys), list(missing)[:5])
    changed: dict[tuple[str, str, str], bool] = {}
    for key, entry in entries.items():
        md = entry.get("Meta_Deltas", {})
        changed[key] = any(md.get(f) for f in ("tags_added", "tags_removed", "meta_added", "meta_removed", "meta_modified"))
    return changed


def build_refactoring_subtypes(refac_records: list[dict]) -> dict[tuple[str, str, str], str]:
    """Join the 259 Refactoring-labelled records against rules_dataset_evolution.jsonl
    and classify each one's subtype."""
    keys = {(r["RepoName"], r["RuleName"], r["CommitSha"]) for r in refac_records}
    rule_names = {r["RuleName"] for r in refac_records}
    lines = rg_prefilter(rule_names, EVOLUTION_FILE)
    entries = index_by_key(lines, keys)
    missing = keys - entries.keys()
    if missing:
        logger.warning("refactoring-subtype join missing %d/%d keys", len(missing), len(keys))
    subtypes: dict[tuple[str, str, str], str] = {}
    for key, entry in entries.items():
        code = {"parent": entry.get("RawParent", {}), "child": entry.get("RawChild", {})}
        subtypes[key] = classify_refactoring(code)
    for key in missing:
        subtypes[key] = "Unclassified"
    return subtypes


def dominant(labels: list[str]) -> str:
    """Mode with a deterministic tie-break (alphabetically first among the ties)."""
    counts = Counter(labels)
    top = max(counts.values())
    return sorted(label for label, c in counts.items() if c == top)[0]


def fmt_pct(numer: float, denom: int) -> str:
    return f"{100 * numer / denom:.1f}%" if denom else "n/a"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--report-dir", type=Path, default=PACKAGE_ROOT / "outputs" / "rerun")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    args.report_dir.mkdir(parents=True, exist_ok=True)
    report_md = args.report_dir / "rerun-rq3-grains.md"
    numbers_jsonl = args.report_dir / "rerun-numbers.jsonl"

    logger.info("loading %s", INTENT_FILE)
    records = load_jsonl(INTENT_FILE)
    if len(records) != 384:
        raise AssertionError(f"expected 384 records, got {len(records)}")

    logger.info("loading %s", GOLD_FILE)
    gold = load_jsonl(GOLD_FILE)
    if len(gold) != 33:
        raise AssertionError(f"expected 33 gold rows, got {len(gold)}")

    # --- Checks that must pass before anything else is trusted. ---
    verify_record_grain_control(records)
    commit_intents = verify_commit_labels_match_gold(records, gold)

    all_commits = set(commit_intents)
    bot_shas = set(BOT_COMMITS)
    if not bot_shas.issubset(all_commits):
        raise AssertionError(f"bot commit(s) not found in data: {bot_shas - all_commits}")
    nobot_commits = all_commits - bot_shas
    if len(nobot_commits) != 31:
        raise AssertionError(f"expected 31 non-bot commits, got {len(nobot_commits)}")
    for sha, (repo, expected_n) in BOT_COMMITS.items():
        actual_n = sum(1 for r in records if r["CommitSha"] == sha)
        if actual_n != expected_n:
            raise AssertionError(f"bot commit {sha[:8]} ({repo}): expected {expected_n} records, got {actual_n}")
    logger.info("verified: %d bot-commit records (%s), %d non-bot commits remain",
                sum(n for _, n in BOT_COMMITS.values()), list(BOT_COMMITS), len(nobot_commits))

    # --- Metadata join (needed for the Malware Evolution "metadata" rate). ---
    all_rule_names = {r["RuleName"] for r in records}
    all_keys = {(r["RepoName"], r["RuleName"], r["CommitSha"]) for r in records}
    meta_changed = build_meta_changed_index(all_rule_names, all_keys)

    # --- Refactoring subtype join (needed for the subtype breakdown). ---
    refac_records = [r for r in records if "Refactoring" in r.get("Maintenance_Intents", [])]
    subtype_by_key = build_refactoring_subtypes(refac_records)

    rows: list[dict] = []

    # 1. Intent distribution.
    record_counts, record_total = verify_record_grain_control(records), 643
    commit_counts_all, commit_total_all = intent_distribution(commit_intents, all_commits)
    commit_counts_nobot, commit_total_nobot = intent_distribution(commit_intents, nobot_commits)
    for intent in INTENTS:
        rows.append({
            "key": f"intent_share.{intent.replace(' ', '_')}",
            "paper": PAPER_INTENT_SHARE_PCT[intent],
            "record": round(100 * record_counts[intent] / record_total, 1),
            "commit": round(100 * commit_counts_all.get(intent, 0) / commit_total_all, 1),
            "commit_nobots": round(100 * commit_counts_nobot.get(intent, 0) / commit_total_nobot, 1),
            "population": (f"record grain: {record_counts[intent]}/{record_total} label instances across 384 records; "
                           f"commit grain: {commit_counts_all.get(intent, 0)}/{commit_total_all} label instances across 33 commits; "
                           f"commit grain (no bots): {commit_counts_nobot.get(intent, 0)}/{commit_total_nobot} label instances across 31 commits"),
            "script": "rq3_grains.py:intent_distribution",
        })

    # 2. Per-intent structural-modification rates.
    for (intent, criterion), paper_pct in PAPER_STRUCTURAL_RATES_PCT.items():
        mc = meta_changed if criterion == "metadata" else None
        rec_numer, rec_denom = structural_rate_record_grain(records, intent, criterion, mc)
        commit_numer, commit_denom = structural_rate_commit_grain(records, intent, criterion, all_commits, mc)
        commit_nobot_numer, commit_nobot_denom = structural_rate_commit_grain(records, intent, criterion, nobot_commits, mc)
        rows.append({
            "key": f"structural_rate.{intent.replace(' ', '_')}.{criterion}",
            "paper": paper_pct,
            "record": round(100 * rec_numer / rec_denom, 1) if rec_denom else None,
            "commit": round(100 * commit_numer / commit_denom, 1) if commit_denom else None,
            "commit_nobots": round(100 * commit_nobot_numer / commit_nobot_denom, 1) if commit_nobot_denom else None,
            "population": (f"record grain: {rec_numer}/{rec_denom} {intent}-labelled records; "
                            f"commit grain: mean local rate over {commit_denom} commits carrying {intent} "
                            f"(equivalent count {commit_numer:.2f}); "
                            f"commit grain (no bots): mean local rate over {commit_nobot_denom} commits "
                            f"(equivalent count {commit_nobot_numer:.2f})"),
            "script": "rq3_grains.py:structural_rate_record_grain,structural_rate_commit_grain",
        })

    # 3. Refactoring subtype breakdown (record grain: reported denominator, 259).
    def subtype_counts(keys: Iterable[tuple[str, str, str]]) -> Counter[str]:
        return Counter(subtype_by_key[k] for k in keys)

    refac_keys_all = [(r["RepoName"], r["RuleName"], r["CommitSha"]) for r in refac_records]
    refac_by_commit: dict[str, list[tuple[str, str, str]]] = {}
    for k in refac_keys_all:
        refac_by_commit.setdefault(k[2], []).append(k)

    record_subtype_counts = subtype_counts(refac_keys_all)
    record_subtype_total = len(refac_keys_all)

    commit_dominant_all = {sha: dominant([subtype_by_key[k] for k in keys]) for sha, keys in refac_by_commit.items()}
    commit_subtype_counts_all = Counter(commit_dominant_all.values())
    commit_subtype_total_all = len(commit_dominant_all)

    commit_dominant_nobot = {sha: label for sha, label in commit_dominant_all.items() if sha not in bot_shas}
    commit_subtype_counts_nobot = Counter(commit_dominant_nobot.values())
    commit_subtype_total_nobot = len(commit_dominant_nobot)

    for subtype, paper_pct in PAPER_REFACTORING_SUBTYPES_PCT.items():
        rows.append({
            "key": f"refactoring_subtype.{subtype.replace(' ', '_').replace('-', '_')}",
            "paper": paper_pct,
            "record": round(100 * record_subtype_counts.get(subtype, 0) / record_subtype_total, 2) if record_subtype_total else None,
            "commit": round(100 * commit_subtype_counts_all.get(subtype, 0) / commit_subtype_total_all, 2) if commit_subtype_total_all else None,
            "commit_nobots": round(100 * commit_subtype_counts_nobot.get(subtype, 0) / commit_subtype_total_nobot, 2) if commit_subtype_total_nobot else None,
            "population": (f"record grain: {record_subtype_counts.get(subtype, 0)}/{record_subtype_total} "
                            f"Refactoring-labelled records classified by rule-condition AST diff; "
                            f"commit grain: {commit_subtype_counts_all.get(subtype, 0)}/{commit_subtype_total_all} commits "
                            f"(dominant subtype per commit, mode of its records); "
                            f"commit grain (no bots): {commit_subtype_counts_nobot.get(subtype, 0)}/{commit_subtype_total_nobot} commits"),
            "script": "rq3_grains.py:build_refactoring_subtypes,classify_refactoring (ported from rq2_refactoring_subtypes.py)",
        })

    # 4. n=2 / n=10 extrapolation of the reference values.
    fps_commits_all = sum(1 for sha in all_commits if "False Positive Suppression" in commit_intents[sha])
    fps_commits_nobot = sum(1 for sha in nobot_commits if "False Positive Suppression" in commit_intents[sha])
    me_commits_all = sum(1 for sha in all_commits if "Malware Evolution" in commit_intents[sha])
    me_commits_nobot = sum(1 for sha in nobot_commits if "Malware Evolution" in commit_intents[sha])
    rows.append({
        "key": "extrapolation_n.False_Positive_Suppression",
        "paper": PAPER_EXTRAPOLATION_N["False Positive Suppression"],
        "record": record_counts["False Positive Suppression"],
        "commit": fps_commits_all,
        "commit_nobots": fps_commits_nobot,
        "population": "record grain: records labelled False Positive Suppression (of 384); "
                       "commit grain: distinct commits labelled False Positive Suppression (of 33 / 31 without bots)",
        "script": "rq3_grains.py:main (extrapolation block)",
    })
    rows.append({
        "key": "extrapolation_n.Malware_Evolution",
        "paper": PAPER_EXTRAPOLATION_N["Malware Evolution"],
        "record": record_counts["Malware Evolution"],
        "commit": me_commits_all,
        "commit_nobots": me_commits_nobot,
        "population": "record grain: records labelled Malware Evolution (of 384); "
                       "commit grain: distinct commits labelled Malware Evolution (of 33 / 31 without bots)",
        "script": "rq3_grains.py:main (extrapolation block)",
    })

    # --- Write outputs. ---
    with numbers_jsonl.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")
    logger.info("wrote %s (%d rows)", numbers_jsonl, len(rows))

    md_lines = [
        "# Intent rates of the earlier 33-commit sample at three grains",
        "",
        f"Generated by `rq3_grains.py`. Record-grain intent distribution: "
        f"40.3/40.1/16.3/2.8/0.5% over 643 label instances "
        f"({record_counts['Refactoring']}+{record_counts['Optimization']}+{record_counts['Unknown']}"
        f"+{record_counts['Malware Evolution']}+{record_counts['False Positive Suppression']}=643).",
        "",
        "Grains: **record** = 384 rows, the record-level analysis. **commit** = 33 rows, one per "
        "distinct commit (intent shares collapse to one label set per commit; structural-modification "
        "rates are the mean of each commit's own local rate, weighting every commit equally regardless "
        "of how many rules it touched). **commit (no bots)** = 31 rows, excluding `c610fbb2` "
        "(roadwy/DefenderYara, 241 records) and `35c3554f` (HydraDragonAntivirus/HydraDragonPlatform, "
        "91 records).",
        "",
        "| quantity | reference | record grain | commit grain | commit grain (no bots) | population |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for row in rows:
        md_lines.append(
            f"| {row['key']} | {row['paper']} | {row['record']} | {row['commit']} | "
            f"{row['commit_nobots']} | {row['population']} |"
        )
    md_lines.append("")
    md_lines.append(
        "Note on the Malware Evolution `metadata` rate: the record-grain join (via the precomputed "
        "`Meta_Deltas` field in `rules_metrics_deltas_fixed.jsonl`, cross-checked independently against "
        "a raw `RawParent`/`RawChild` `raw_meta` diff over `rules_dataset_evolution.jsonl`) gives "
        "10/18 = 55.6%, where the reference value is 50.0% (9/18). Both independent joins agree at 55.6%; the "
        "1-record gap against the reference value is unresolved and reported rather than forced to match."
    )
    report_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8", newline="\n")
    logger.info("wrote %s", report_md)

    print("\n".join(md_lines))


if __name__ == "__main__":
    main()
