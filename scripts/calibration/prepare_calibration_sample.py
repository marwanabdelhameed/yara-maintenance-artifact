import json
import random
import Levenshtein
from pathlib import Path

from pathlib import Path

_PKG = Path(__file__).resolve().parents[2]
_DATA = _PKG / "data" / "processed"
EVOLUTION_FILE = str(_DATA / "rules_dataset_evolution.jsonl")
OUTPUT_FILE = str(_PKG / "data" / "annotations" / "calibration_sample.jsonl")

# 60 rows per bucket, 300 total
SAMPLE_PER_BUCKET = 60

# Distance buckets (corpus percentiles)
# median=24, P90=74, P99=449 on full corpus
BUCKETS = [
    ("very_small",  0,    10),   # corrections typographiques
    ("small",       11,   24),   # around median
    ("medium",      25,   74),   # through P90
    ("large",       75,  449),   # through P99
    ("very_large",  450, 99999), # above P99
]


def raw_rule_to_str(raw: dict) -> str:
    parts = []
    for s in raw.get("strings", []):
        mods = " ".join(s.get("modifiers", []))
        parts.append(f"{s['name']} = {s['value']} {mods}".strip())
    parts.append(" ".join(raw.get("condition_terms", [])))
    for m in sorted(raw.get("metadata", []), key=lambda x: list(x.keys())[0]):
        for k, v in m.items():
            parts.append(f"{k} = {v}")
    return "\n".join(parts)


def diff_summary(parent_str: str, child_str: str) -> str:
    """Line diff for human labeling."""
    p_lines = parent_str.split("\n")
    c_lines = child_str.split("\n")
    p_set = set(p_lines)
    c_set = set(c_lines)
    removed = [f"- {l}" for l in p_lines if l not in c_set and l.strip()]
    added   = [f"+ {l}" for l in c_lines if l not in p_set and l.strip()]
    return "\n".join(removed + added)


def build_sample(evolution_file: str, output_file: str):
    print(f" Reading {evolution_file}...")

    # bucket pools
    buckets = {name: [] for name, _, _ in BUCKETS}

    with open(evolution_file, "r", encoding="utf-8") as f:
        for i, line in enumerate(f):
            # stop early once buckets hold 10x target
            if all(len(v) >= SAMPLE_PER_BUCKET * 10 for v in buckets.values()):
                break
            try:
                row = json.loads(line)
                parent_str = raw_rule_to_str(row["RawParent"])
                child_str  = raw_rule_to_str(row["RawChild"])
                dist = Levenshtein.distance(parent_str, child_str)

                for name, lo, hi in BUCKETS:
                    if lo <= dist <= hi and len(buckets[name]) < SAMPLE_PER_BUCKET * 10:
                        buckets[name].append({
                            "RepoName":    row.get("RepoName"),
                            "RuleName":    row.get("RuleName"),
                            "CommitSha":   row.get("CommitSha"),
                            "Timestamp":   row.get("Timestamp"),
                            "Message":     row.get("Message", ""),
                            "edit_distance": dist,
                            "diff":        diff_summary(parent_str, child_str)[:800],
                            "bucket":      name,
                            # Champs pour annotation
                            "human_label":  None,  # trivial / minor / moderate / significant
                            "human_reason": None,
                        })
                        break

            except Exception:
                continue

            if (i + 1) % 200_000 == 0:
                sizes = {k: len(v) for k, v in buckets.items()}
                print(f"  {i+1:,} lignes lues — buckets: {sizes}")

    # final draw
    sample = []
    for name, _, _ in BUCKETS:
        pool = buckets[name]
        n    = min(SAMPLE_PER_BUCKET, len(pool))
        sample.extend(random.sample(pool, n))
        print(f"  {name}: {n}/{len(pool)} picked")

    random.shuffle(sample)

    with open(output_file, "w", encoding="utf-8") as f:
        for r in sample:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    print(f"\n {len(sample)} rows written to {output_file}")
    print("\nFields:")
    print("  - edit_distance : Levenshtein distance")
    print("  - diff          : line diff")
    print("  - bucket        : distance bucket")
    print("  - human_label   : null → fill: trivial | moderate | significant")
    print("  - human_reason  : null → justification courte optionnelle")


if __name__ == "__main__":
    if not Path(EVOLUTION_FILE).exists():
        print(f" Not found: {EVOLUTION_FILE}")
        exit(1)

    random.seed(42)  # fixed seed
    build_sample(EVOLUTION_FILE, OUTPUT_FILE)