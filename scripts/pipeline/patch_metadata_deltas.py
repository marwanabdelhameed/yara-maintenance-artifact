import pandas as pd
import json
import os
from tqdm import tqdm

from pathlib import Path

_PKG = Path(__file__).resolve().parents[2]
_DATA = _PKG / "data" / "processed"
CSV_FILE = str(_DATA / "yara_history_fast.csv")
EVOLUTION_JSONL = str(_DATA / "rules_dataset_evolution.jsonl")
INPUT_JSONL = str(_DATA / "rules_metrics_deltas.jsonl")
OUTPUT_JSONL = str(_DATA / "rules_metrics_deltas_fixed.jsonl")


def compute_meta_and_tags_diff(raw_parent, raw_child):
    """Diff meta keys and tags between parent and child plyara dicts."""
    diff = {
        "tags_added": [],
        "tags_removed": [],
        "meta_added": [],
        "meta_removed": [],
        "meta_modified": []
    }

    if not isinstance(raw_parent, dict) or not isinstance(raw_child, dict):
        return diff

    # tags
    tags_parent = set(raw_parent.get('tags', []))
    tags_child = set(raw_child.get('tags', []))

    diff["tags_added"] = list(tags_child - tags_parent)
    diff["tags_removed"] = list(tags_parent - tags_child)

    # meta keys
    def flatten_meta(raw_data):
        meta_dict = {}
        for item in raw_data.get('metadata', []):
            if isinstance(item, dict):
                for k, v in item.items():
                    meta_dict[k.lower()] = str(v).strip()  # lowercase keys (hash vs Hash)
        return meta_dict

    meta_parent = flatten_meta(raw_parent)
    meta_child = flatten_meta(raw_child)

    # keys added
    diff["meta_added"] = [k for k in meta_child if k not in meta_parent]

    # keys removed
    diff["meta_removed"] = [k for k in meta_parent if k not in meta_child]

    # keys with value change
    diff["meta_modified"] = [
        k for k in meta_parent
        if k in meta_child and meta_parent[k] != meta_child[k]
    ]

    return diff


def patch_dataset():
    if not os.path.exists(CSV_FILE) or not os.path.exists(INPUT_JSONL) or not os.path.exists(EVOLUTION_JSONL):
        print(" Missing input files (check data/processed/).")
        return

    # Step 1: commit messages from CSV
    print(" Step 1: index commit messages from CSV...")
    df = pd.read_csv(CSV_FILE, usecols=['repo', 'sha', 'author', 'message'], low_memory=False)
    df_unique = df.drop_duplicates(subset=['repo', 'sha'])

    commit_lookup = {}
    print("️ Indexing commits...")
    for _, row in tqdm(df_unique.iterrows(), total=len(df_unique), desc="index commits"):
        commit_lookup[(row['repo'], row['sha'])] = {
            "author": str(row['author']) if pd.notna(row['author']) else "unknown",
            "message": str(row['message']) if pd.notna(row['message']) else ""
        }

    # Step 2: meta/tag diffs from evolution file
    print("\n Step 2: meta/tag diffs from evolution file...")
    meta_diff_lookup = {}

    with open(EVOLUTION_JSONL, 'r', encoding='utf-8') as f_evo:
        for line in tqdm(f_evo, desc="meta diffs"):
            try:
                data = json.loads(line)
                repo = data.get("RepoName")
                rule = data.get("RuleName")
                sha = data.get("CommitSha")

                detailed_diff = compute_meta_and_tags_diff(data.get("RawParent"), data.get("RawChild"))

                meta_diff_lookup[(repo, rule, sha)] = detailed_diff
            except json.JSONDecodeError:
                continue

    # Step 3: merge into metrics file
    with open(INPUT_JSONL, 'r', encoding='utf-8') as f:
        total_lines = sum(1 for _ in f)

    print(f"\n Step 3: merge into {total_lines} metric rows...")
    patched_count = 0

    with open(INPUT_JSONL, 'r', encoding='utf-8') as f_in, \
            open(OUTPUT_JSONL, 'w', encoding='utf-8') as f_out:

        for line in tqdm(f_in, total=total_lines, desc="patch rows"):
            data = json.loads(line)
            repo = data.get("RepoName")
            rule = data.get("RuleName")
            sha = data.get("CommitSha")

            # 1. Injection Git
            info = commit_lookup.get((repo, sha))
            if info:
                data["Author"] = info["author"]
                data["Message"] = info["message"]
            else:
                data["Message"] = ""

            # 2. Injection des deltas Meta & Tags
            empty_diff = {"tags_added": [], "tags_removed": [], "meta_added": [], "meta_removed": [],
                          "meta_modified": []}
            data["Meta_Deltas"] = meta_diff_lookup.get((repo, rule, sha), empty_diff)

            f_out.write(json.dumps(data) + "\n")
            patched_count += 1

    print(f"\n Patched {patched_count} transitions.")
    print(f" Output: {OUTPUT_JSONL}")


if __name__ == "__main__":
    patch_dataset()