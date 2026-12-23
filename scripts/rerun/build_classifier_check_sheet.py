"""Draw revisions for the two-model check and hide the classifier's label from the sheet.

Usage (C = outputs/rerun/classifier_check):
  python scripts/rerun/build_classifier_check_sheet.py --frame C/frame.csv.gz \
      --evolution data/processed/rules_dataset_evolution.jsonl --sample224 --seed 20261218 --out-dir C
  cp C/key.jsonl C/classifier-key.jsonl
The shipped classifier-key.jsonl is that key; score_classifier_check.py reads it.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import random
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from classifier_check_common import CLASSES, GROUPS, NON_LOGIC, line_diff, render_rule  # noqa: E402

N_NON_LOGIC = 149
N_PER_LOGIC_CLASS = 25
LOGIC = tuple(c for c in CLASSES if c not in NON_LOGIC)


def load_frame(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def make_pilot_allocation(frame: list[dict], per_class: int, rng: random.Random) -> dict:
    sizes: dict[str, dict[str, int]] = defaultdict(dict)
    for r in frame:
        sizes[r["recomputed_label"]][r["group"]] = sizes[r["recomputed_label"]].get(r["group"], 0) + 1
    cells: dict[str, int] = {}
    for c in CLASSES:
        groups = sorted(g for g in GROUPS if sizes[c].get(g, 0) > 0)
        for g in rng.sample(groups, min(per_class, len(groups))):
            cells[f"{c}|{g}"] = 1
    return {"cells": cells, "cell_sizes": {f"{c}|{g}": sizes[c].get(g, 0) for c in CLASSES for g in GROUPS}}


def proportional_counts(sizes: dict[str, int], total: int) -> dict[str, int]:
    """Largest-remainder split of `total` over the groups in proportion to `sizes` (ties: group name)."""
    pop = sum(sizes.values())
    exact = {g: total * n / pop for g, n in sizes.items()}
    out = {g: int(x) for g, x in exact.items()}
    left = total - sum(out.values())
    for g in sorted(sizes, key=lambda k: (-(exact[k] - out[k]), k))[:left]:
        out[g] += 1
    return out


def make_sample224_allocation(frame: list[dict]) -> dict:
    """Pools: 149 non-logic in proportion to group, then 25 per logic class over all groups."""
    sizes = {g: sum(1 for r in frame if r["recomputed_label"] in NON_LOGIC and r["group"] == g) for g in GROUPS}
    pools = [{"classes": list(NON_LOGIC), "group": g, "n": n} for g, n in proportional_counts(sizes, N_NON_LOGIC).items()]
    pools += [{"classes": [c], "group": None, "n": N_PER_LOGIC_CLASS} for c in LOGIC]
    return {"mode": "sample224", "pools": pools, "non_logic_group_sizes": sizes}


def draw_pools(frame: list[dict], allocation: dict, rng: random.Random) -> list[dict]:
    drawn: list[dict] = []
    for pool in allocation["pools"]:
        members = [r for r in frame if r["recomputed_label"] in pool["classes"]
                   and (pool["group"] is None or r["group"] == pool["group"])]
        drawn.extend(rng.sample(members, pool["n"]))
    return drawn


def draw_real(frame: list[dict], allocation: dict, rng: random.Random) -> list[dict]:
    if "pools" in allocation:
        return draw_pools(frame, allocation, rng)
    by_cell: dict[str, list[dict]] = defaultdict(list)
    for r in frame:
        by_cell[f"{r['recomputed_label']}|{r['group']}"].append(r)
    drawn = []
    for cell, n in sorted(allocation["cells"].items()):
        drawn.extend(rng.sample(by_cell[cell], n))
    return drawn


def read_record(evolution: Path, offset: int) -> dict:
    with evolution.open("rb") as handle:
        handle.seek(offset)
        return json.loads(handle.readline())


def new_ids(n: int, rng: random.Random) -> list[str]:
    ids: set[str] = set()
    while len(ids) < n:
        ids.add("i" + "".join(rng.choice("0123456789abcdef") for _ in range(6)))
    return sorted(ids)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--frame", type=Path)
    ap.add_argument("--evolution", type=Path)
    ap.add_argument("--controls", type=Path, default=None)
    ap.add_argument("--allocation", type=Path, default=None)
    ap.add_argument("--pilot-per-class", type=int, default=None)
    ap.add_argument("--sample224", action="store_true", help="149 non-logic by group + 25 per logic class")
    ap.add_argument("--seed", type=int, default=20261217)
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    rng = random.Random(a.seed)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    frame = load_frame(a.frame)
    if a.allocation and a.allocation.exists():
        allocation = json.loads(a.allocation.read_text(encoding="utf-8"))
    elif a.sample224:
        allocation = make_sample224_allocation(frame)
        allocation["seed"] = a.seed
        (a.out_dir / "allocation.json").write_text(json.dumps(allocation, indent=1), encoding="utf-8")
    elif a.pilot_per_class:
        allocation = make_pilot_allocation(frame, a.pilot_per_class, rng)
        (a.out_dir / "allocation.json").write_text(json.dumps(allocation, indent=1), encoding="utf-8")
    else:
        ap.error("give --allocation, --sample224 or --pilot-per-class")
    real = draw_real(frame, allocation, rng)
    controls = [json.loads(l) for l in a.controls.read_text(encoding="utf-8").splitlines() if l.strip()] if a.controls else []
    items, keys = [], []
    for r in real:
        rec = read_record(a.evolution, int(r["offset"]))
        parent, child = render_rule(rec["RawParent"]), render_rule(rec["RawChild"])
        items.append({"parent_text": parent, "child_text": child, "diff": line_diff(parent, child)})
        keys.append({"kind": "real", "key": r["key"], "repo": r["repo"], "group": r["group"],
                     "classifier_label": r["recomputed_label"], "sidecar_label": r["sidecar_label"],
                     "flags": r["flags"], "string_overlap": r["string_overlap"], "file_path": r["file_path"],
                     "commit_sha": r["sha"], "rule": r["rule"], "frame_offset": int(r["offset"]),
                     "parent_has_scopes": int(r["parent_scopes"]), "child_has_scopes": int(r["child_scopes"]),
                     "message": rec.get("Message"), "timestamp": rec.get("Timestamp"),
                     "parent_chars": len(parent), "child_chars": len(child)})
    for c in controls:
        items.append({"parent_text": c["parent_text"], "child_text": c["child_text"],
                      "diff": line_diff(c["parent_text"], c["child_text"])})
        keys.append({"kind": "control", "mutation": c["mutation"], "truth": c["truth"], "seed_key": c["seed_key"],
                     "group": c["group"], "classifier_label": c["classifier_label"], "flags": c["classifier_flags"]})
    ids = new_ids(len(items), rng)
    rng.shuffle(ids)
    order = list(range(len(items)))
    rng.shuffle(order)
    with (a.out_dir / "items.jsonl").open("w", encoding="utf-8", newline="\n") as f_items, \
            (a.out_dir / "key.jsonl").open("w", encoding="utf-8", newline="\n") as f_key, \
            (a.out_dir / "sheet.md").open("w", encoding="utf-8", newline="\n") as f_md:
        f_md.write("# Blind sheet (labellers see these fields only)\n\n")
        for pos, idx in enumerate(order):
            iid = ids[pos]
            f_items.write(json.dumps({"item_id": iid, **items[idx]}) + "\n")
            f_key.write(json.dumps({"item_id": iid, **keys[idx]}) + "\n")
            f_md.write(f"## {iid}\n\nParent\n\n```\n{items[idx]['parent_text']}```\n\nChild\n\n```\n{items[idx]['child_text']}```\n\nLine diff\n\n```\n{items[idx]['diff']}\n```\n\n")
    print(f"sheet: {len(real)} real + {len(controls)} control items -> {a.out_dir}")
    return 0


def self_test() -> int:
    import tempfile
    rows = [{"recomputed_label": c, "group": g} for c in CLASSES for g in GROUPS[:2]]
    alloc = make_pilot_allocation(rows, 2, random.Random(3))
    per_class: dict[str, int] = defaultdict(int)
    for cell in alloc["cells"]:
        per_class[cell.split("|")[0]] += 1
    assert all(per_class[c] == 2 for c in CLASSES), per_class
    counts = proportional_counts({"a": 583, "b": 300, "c": 100, "d": 1}, 149)
    assert sum(counts.values()) == 149 and counts["d"] == 0, counts
    big = [{"recomputed_label": c, "group": g, "k": i} for c in CLASSES for g in GROUPS for i in range(60)]
    got = draw_real(big, make_sample224_allocation(big), random.Random(5))
    assert len(got) == 224 and len({(r["recomputed_label"], r["group"], r["k"]) for r in got}) == 224
    by: dict[str, int] = defaultdict(int)
    for r in got:
        by[r["recomputed_label"]] += 1
    assert by["strings_only"] == by["condition_only"] == by["strings_and_condition"] == 25, dict(by)
    assert by["metadata_only"] + by["cosmetic_only"] == 149, dict(by)
    ids = new_ids(50, random.Random(1))
    assert len(set(ids)) == 50
    with tempfile.TemporaryDirectory():
        pass
    print("build_classifier_check_sheet self-test: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
