"""
RQ2 Refactoring subtype classification
=======================================
Classification based on the raw parent/child code (conditions + strings),
not on AST mutation counts.

Reads:
  - rq2_intent_classification.jsonl  (records tagged as Refactoring)
  - rules_dataset_evolution.jsonl    (raw parent/child code)

Writes:
  - rq2_refactoring_deep_analysis_v3.jsonl
"""

import json
import re
import os
import sys
from pathlib import Path

from tqdm import tqdm
from collections import Counter
from difflib import SequenceMatcher

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from utils.paths import resolve_dataset, PROCESSED_DIR

# ─── Configuration ───────────────────────────────────────────────────────────
INTENT_FILE = resolve_dataset("rq2_intent_classification.jsonl")
EVOLUTION_FILE = resolve_dataset("rules_dataset_evolution.jsonl")
OUTPUT_FILE = PROCESSED_DIR / "rq2_refactoring_deep_analysis_v3.jsonl"

# ─── Taxonomy ────────────────────────────────────────────────────────────────
# 1. Quantifier-to-Arithmetic Rewriting
#    Parent condition uses of-quantifier (any of, N of, all of)
#    Child condition uses arithmetic threshold (#var & 1) * w + ... >= N
# 2. Arithmetic Threshold Tuning
#    Both parent and child use arithmetic form (#var & 1),
#    but strings, weights, or threshold changed
# 3. Syntax Modernization
#    Migration to newer YARA constructs:
#    - entrypoint → pe.ep / sgpe.ep / manape.ep
#    - adoption of module calls (pe., math., dotnet., etc.)
#    - verbose OR chains → for..in / of quantifiers
# 4. Logic Deduplication
#    Strings removed + condition simplified (e.g., verbose ANDs/ORs → all of them)
# 5. Threshold Adjustment
#    Same condition structure, only numeric literals changed
#    (e.g., >= 2 → >= 3, at 0 → at pe.entry_point)
# 6. Guard Clause Restructuring
#    Condition reordered (e.g., filesize check moved to front)
#    without changing the set of operands
# 7. Identifier Normalization and Renaming
#    String identifiers renamed without changing values or condition
# 8. String Pool Reorganization
#    String definitions changed (encoding modifiers, reordering, splitting)
#    without meaningful condition change
# 9. Condition Modernization
#    of-quantifier form changed (e.g., 1 of them → any of them,
#    explicit OR chain → N of ($s*)) but stays within quantifier paradigm
# ─── Helpers ─────────────────────────────────────────────────────────────────

def extract_condition(raw):
    """Extract raw_condition string from a RawParent/RawChild dict."""
    if not raw or not isinstance(raw, dict):
        return ""
    cond = raw.get("raw_condition", "")
    if isinstance(cond, list):
        return " ".join(str(c) for c in cond)
    return str(cond).strip()


def extract_strings(raw):
    """Extract string definitions as a list of dicts from raw data."""
    if not raw or not isinstance(raw, dict):
        return []
    strings = raw.get("raw_strings", [])
    if isinstance(strings, str):
        return [strings]
    return strings if isinstance(strings, list) else []


def extract_string_names(raw):
    """Extract just the string identifier names (e.g., $s1, $a_01_0)."""
    strings = extract_strings(raw)
    names = set()
    for s in strings:
        if isinstance(s, dict):
            name = s.get("name", "")
            if name:
                names.add(name)
        elif isinstance(s, str):
            match = re.match(r'(\$\S+)', s)
            if match:
                names.add(match.group(1))
    return names


def extract_string_values(raw):
    """Extract string values as a set for comparison."""
    strings = extract_strings(raw)
    values = set()
    for s in strings:
        if isinstance(s, dict):
            val = s.get("value", s.get("text", ""))
            if val:
                values.add(str(val).strip())
        elif isinstance(s, str):
            values.add(s.strip())
    return values


def has_arithmetic_threshold(cond):
    """Check if condition uses (#var & 1) * weight arithmetic pattern."""
    return bool(re.search(r'#\w+\s*&\s*1', cond))


def has_of_quantifier(cond):
    """Check if condition uses of-quantifier (any of, N of, all of, X of)."""
    return bool(re.search(
        r'\b(any\s+of|all\s+of|\d+\s+of|them|of\s*\()',
        cond, re.IGNORECASE
    ))


def has_module_call(cond):
    """Check for YARA module function calls."""
    return bool(re.search(
        r'\b(pe\.|math\.|dotnet\.|elf\.|cuckoo\.|magic\.|hash\.|time\.)',
        cond
    ))


def has_entrypoint(cond):
    """Check for legacy entrypoint keyword."""
    return bool(re.search(r'\bentrypoint\b', cond))


def has_modern_ep(cond):
    """Check for modern entry point references."""
    return bool(re.search(r'\b(pe\.ep|sgpe\.ep|manape\.ep|pe\.entry_point)\b', cond))


def normalize_condition(cond):
    """Normalize whitespace and case for comparison."""
    return re.sub(r'\s+', ' ', cond.strip().lower())


def extract_numeric_literals(cond):
    """Extract all numeric literals from a condition."""
    return sorted(re.findall(r'\b\d+\b', cond))


def strings_only_renamed(parent_raw, child_raw):
    """Check if strings have the same values but different names."""
    p_values = extract_string_values(parent_raw)
    c_values = extract_string_values(child_raw)
    p_names = extract_string_names(parent_raw)
    c_names = extract_string_names(child_raw)
    # Same values, different names
    return p_values == c_values and p_names != c_names and len(p_values) > 0


def condition_similarity(cond_p, cond_c):
    """Compute similarity ratio between two conditions."""
    if not cond_p and not cond_c:
        return 1.0
    return SequenceMatcher(None,
                           normalize_condition(cond_p),
                           normalize_condition(cond_c)).ratio()


# ─── Main Classifier ────────────────────────────────────────────────────────

def classify_refactoring(record, code):
    """
    Classify a refactoring commit based on raw parent/child code.
    Returns (subtype, reasoning).
    """
    parent_raw = code.get("parent", {})
    child_raw = code.get("child", {})

    cond_p = extract_condition(parent_raw)
    cond_c = extract_condition(child_raw)

    p_string_vals = extract_string_values(parent_raw)
    c_string_vals = extract_string_values(child_raw)
    p_string_names = extract_string_names(parent_raw)
    c_string_names = extract_string_names(child_raw)

    p_has_arith = has_arithmetic_threshold(cond_p)
    c_has_arith = has_arithmetic_threshold(cond_c)
    p_has_of = has_of_quantifier(cond_p)
    c_has_of = has_of_quantifier(cond_c)

    cond_sim = condition_similarity(cond_p, cond_c)

    strings_removed = p_string_vals - c_string_vals
    strings_added = c_string_vals - p_string_vals

    # ── 1. Quantifier-to-Arithmetic Rewriting ────────────────────────────
    # Parent has of-quantifier, child has arithmetic threshold
    if p_has_of and not p_has_arith and c_has_arith and not c_has_of:
        return (
            "Quantifier-to-Arithmetic Rewriting",
            f"Parent condition uses of-quantifier, child uses arithmetic "
            f"threshold (#var & 1). Condition similarity: {cond_sim:.2f}."
        )

    # ── 2. Arithmetic Threshold Tuning ───────────────────────────────────
    # Both use arithmetic form, but something changed
    if p_has_arith and c_has_arith:
        if p_string_vals != c_string_vals:
            return (
                "Arithmetic Threshold Tuning",
                f"Both states use arithmetic threshold form. "
                f"Strings changed: {len(strings_removed)} removed, "
                f"{len(strings_added)} added."
            )
        if cond_p != cond_c:
            return (
                "Arithmetic Threshold Tuning",
                f"Both states use arithmetic threshold form. "
                f"Weights or threshold modified. Similarity: {cond_sim:.2f}."
            )

    # ── 3. Syntax Modernization ──────────────────────────────────────────
    # entrypoint → pe.ep migration
    if has_entrypoint(cond_p) and has_modern_ep(cond_c):
        return (
            "Syntax Modernization",
            f"Legacy 'entrypoint' migrated to modern module reference "
            f"in child condition."
        )
    # Module adoption
    if not has_module_call(cond_p) and has_module_call(cond_c):
        return (
            "Syntax Modernization",
            "New YARA module function call introduced in child condition."
        )

    # ── 4. Logic Deduplication ───────────────────────────────────────────
    # Strings removed AND condition simplified
    if len(strings_removed) > 0 and len(strings_added) == 0:
        if len(c_string_vals) < len(p_string_vals):
            return (
                "Logic Deduplication",
                f"{len(strings_removed)} strings removed, condition "
                f"simplified. Similarity: {cond_sim:.2f}."
            )

    # ── 5. Condition Modernization ───────────────────────────────────────
    # Both use of-quantifiers but the form changed
    # e.g., "1 of them" → "any of them", explicit OR → "N of ($s*)"
    if p_has_of and c_has_of and not p_has_arith and not c_has_arith:
        if cond_sim < 0.95:
            return (
                "Condition Modernization",
                f"Condition rewritten within quantifier paradigm. "
                f"Similarity: {cond_sim:.2f}."
            )

    # ── 6. Threshold Adjustment ──────────────────────────────────────────
    # Same structure, only numeric literals differ
    p_nums = extract_numeric_literals(cond_p)
    c_nums = extract_numeric_literals(cond_c)
    if p_nums != c_nums and cond_sim > 0.80:
        # Check that only numbers changed
        p_no_nums = re.sub(r'\b\d+\b', 'N', normalize_condition(cond_p))
        c_no_nums = re.sub(r'\b\d+\b', 'N', normalize_condition(cond_c))
        if p_no_nums == c_no_nums:
            return (
                "Threshold Adjustment",
                f"Condition structure identical, only numeric thresholds "
                f"changed: {p_nums} → {c_nums}."
            )

    # ── 7. Guard Clause Restructuring ────────────────────────────────────
    # Same operands, different order
    if cond_p and cond_c and cond_sim > 0.60 and cond_sim < 0.95:
        p_tokens = set(normalize_condition(cond_p).split())
        c_tokens = set(normalize_condition(cond_c).split())
        if p_tokens == c_tokens and p_string_vals == c_string_vals:
            return (
                "Guard Clause Restructuring",
                f"Same condition tokens reordered. "
                f"Similarity: {cond_sim:.2f}."
            )

    # ── 8. Identifier Normalization and Renaming ─────────────────────────
    if strings_only_renamed(parent_raw, child_raw):
        return (
            "Identifier Normalization and Renaming",
            "String values unchanged, only identifiers renamed."
        )
    # Also check: same string count, high name divergence, condition nearly identical
    if (len(p_string_names) == len(c_string_names)
            and p_string_names != c_string_names
            and cond_sim > 0.85):
        return (
            "Identifier Normalization and Renaming",
            f"Same string count ({len(p_string_names)}), names differ, "
            f"condition similarity high ({cond_sim:.2f})."
        )

    # ── 9. String Pool Reorganization ────────────────────────────────────
    # Strings changed but condition (nearly) identical
    if p_string_vals != c_string_vals and cond_sim > 0.90:
        return (
            "String Pool Reorganization",
            f"Strings modified ({len(strings_removed)} removed, "
            f"{len(strings_added)} added) but condition nearly "
            f"identical (similarity: {cond_sim:.2f})."
        )
    # Modifier changes detected through string representation differences
    if p_string_vals != c_string_vals and cond_p == cond_c:
        return (
            "String Pool Reorganization",
            f"Strings modified but condition identical."
        )

    # ── 10. Catch remaining condition-only changes ───────────────────────
    if cond_p != cond_c and p_string_vals == c_string_vals:
        if c_has_arith and not p_has_arith:
            # Catch edge cases of quantifier→arithmetic not caught above
            return (
                "Quantifier-to-Arithmetic Rewriting",
                f"Condition changed to arithmetic form. "
                f"Fallback detection. Similarity: {cond_sim:.2f}."
            )
        # Generic condition change
        return (
            "Condition Rewriting (Other)",
            f"Condition changed (similarity: {cond_sim:.2f}), "
            f"strings unchanged. Does not match specific patterns."
        )

    # ── Fallback ─────────────────────────────────────────────────────────
    return (
        "Unclassified",
        f"No pattern matched. Cond similarity: {cond_sim:.2f}, "
        f"strings removed: {len(strings_removed)}, "
        f"strings added: {len(strings_added)}."
    )


# ─── Pipeline ────────────────────────────────────────────────────────────────

def main():
    if not INTENT_FILE.exists() or not EVOLUTION_FILE.exists():
        print(" Missing source file(s).")
        return

    # 1. Load refactoring records
    print(" Loading refactoring records...")
    target_keys = set()
    refactoring_records = []
    with INTENT_FILE.open("r", encoding="utf-8") as f:
        for line in f:
            record = json.loads(line)
            if "Refactoring" in record.get("Maintenance_Intents", []):
                key = (record["RepoName"], record["RuleName"], record["CommitSha"])
                target_keys.add(key)
                refactoring_records.append(record)

    print(f" {len(target_keys)} refactoring commits to classify.")

    # 2. Index source code
    print(f" Indexing source code from {EVOLUTION_FILE}...")
    code_lookup = {}
    rule_names_needed = {tk[1] for tk in target_keys}

    with EVOLUTION_FILE.open("r", encoding="utf-8") as f:
        for line in tqdm(f, desc="Indexing source"):
            if any(name in line for name in rule_names_needed):
                entry = json.loads(line)
                key = (entry["RepoName"], entry["RuleName"], entry["CommitSha"])
                if key in target_keys:
                    code_lookup[key] = {
                        "parent": entry.get("RawParent", {}),
                        "child": entry.get("RawChild", {}),
                    }
            if len(code_lookup) == len(target_keys):
                break

    print(f"   Found code for {len(code_lookup)}/{len(target_keys)} records.")

    # 3. Classify
    print(" Classifying based on raw code...")
    results = []
    no_code = 0

    for record in tqdm(refactoring_records, desc="Classifying"):
        key = (record["RepoName"], record["RuleName"], record["CommitSha"])

        if key in code_lookup:
            code = code_lookup[key]
            subtype, reasoning = classify_refactoring(record, code)

            # Attach raw conditions for traceability
            record["Condition_Parent"] = extract_condition(code["parent"])
            record["Condition_Child"] = extract_condition(code["child"])
        else:
            subtype = "Unclassified"
            reasoning = "Raw code not found in evolution dataset."
            no_code += 1

        record["Refactoring_Subtype"] = subtype
        record["Classification_Method"] = "raw-code-deterministic"
        record["Classification_Reasoning"] = reasoning
        record.pop("Refactoring_Subtypes", None)
        results.append(record)

    # 4. Write output
    print(f"\n Writing {len(results)} results to {OUTPUT_FILE}...")
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    with OUTPUT_FILE.open("w", encoding="utf-8") as f_out:
        for record in results:
            f_out.write(json.dumps(record) + "\n")

    # 5. Summary
    print("\n" + "=" * 65)
    print("CLASSIFICATION SUMMARY (raw-code-based)")
    print("=" * 65)
    counts = Counter(r["Refactoring_Subtype"] for r in results)
    for subtype, count in counts.most_common():
        pct = count / len(results) * 100
        print(f"  {subtype:48s} {count:4d}  ({pct:5.1f}%)")
    print(f"  {'TOTAL':48s} {len(results):4d}")
    if no_code > 0:
        print(f"\n  ️  {no_code} records had no raw code available.")
    print("=" * 65)

    # 6. Show examples per category
    print("\n Examples per category:\n")
    shown = set()
    for r in results:
        st = r["Refactoring_Subtype"]
        if st not in shown:
            shown.add(st)
            print(f"--- {st} ---")
            print(f"  Rule:    {r['RuleName']}")
            print(f"  Repo:    {r['RepoName']}")
            print(f"  Message: {r.get('Message', '')[:80]}")
            print(f"  Reason:  {r['Classification_Reasoning']}")
            cond_p = r.get("Condition_Parent", "")
            cond_c = r.get("Condition_Child", "")
            if cond_p or cond_c:
                print(f"  Cond(P): {cond_p[:120]}")
                print(f"  Cond(C): {cond_c[:120]}")
            print()


if __name__ == "__main__":
    main()