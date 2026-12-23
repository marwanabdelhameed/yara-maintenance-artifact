"""Score two filled intent-annotation workbooks: Cohen's kappa between the coders on the primary intent,
per-label agreement on the label sets (primary plus secondary), disagreements listed for adjudication, and
each coder's agreement against the adjudicated gold (against-gold scoring needs `intent_agreement.py`,
a script not shipped in this package; everything else runs from shipped data).

Usage (from the package root):
    python scripts/annotation/score_intent_sheets.py \\
        --a data/annotations/round2/intent-annotation-100-commits-coder-a.xlsx \\
        --b data/annotations/round2/intent-annotation-100-commits-coder-b.xlsx
Self-test: --self-test scores the gold file against itself (kappa must be 1.0) and against a
shuffled copy (kappa must be below 1.0) -- runs from shipped data only.
"""
from __future__ import annotations

import argparse
import json
import logging
import random
import subprocess
import sys
from pathlib import Path

from openpyxl import load_workbook

logger = logging.getLogger(__name__)
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
GOLD = PACKAGE_ROOT / "data" / "annotations" / "validation_gold.jsonl"
AGREEMENT = Path("EXTERNAL/intent_agreement.py")  # not shipped; against-gold scoring needs it
LABELS = ["Malware Evolution", "False Positive Suppression", "Optimization", "Refactoring", "Unknown"]


def read_sheet(path: Path) -> dict[str, dict]:
    wb = load_workbook(path, data_only=True)
    keys = {int(r[0]): r[1] for r in wb["keys"].iter_rows(min_row=2, values_only=True) if r[0] is not None}
    out: dict[str, dict] = {}
    for r in wb["Commits"].iter_rows(min_row=2, values_only=True):
        if r[0] is None:
            continue
        sha = keys[int(r[0])]
        primary = (r[7] or "").strip()
        secondary = (r[8] or "").strip()
        out[sha] = {"primary": primary, "intents": [x for x in (primary, secondary) if x], "note": r[9] or ""}
    return out


def cohen_kappa(a: list[str], b: list[str]) -> float:
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    cats = set(a) | set(b)
    pe = sum((a.count(c) / n) * (b.count(c) / n) for c in cats)
    return 1.0 if pe == 1.0 else (po - pe) / (1 - pe)


def write_jsonl(rows: dict[str, dict], path: Path) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for sha, v in rows.items():
            fh.write(json.dumps({"commit_sha": sha, "intents": v["intents"]}) + "\n")


def score(a: dict[str, dict], b: dict[str, dict], name_a: str, name_b: str) -> dict:
    shas = [s for s in a if s in b]
    missing = [s for s in shas if not a[s]["primary"] or not b[s]["primary"]]
    if missing:
        logger.warning("%d commits have an empty primary intent in at least one sheet; they are excluded", len(missing))
    shas = [s for s in shas if s not in missing]
    pa = [a[s]["primary"] for s in shas]
    pb = [b[s]["primary"] for s in shas]
    k = cohen_kappa(pa, pb)
    set_agree = sum(set(a[s]["intents"]) == set(b[s]["intents"]) for s in shas)
    per_label = {}
    for lab in LABELS:
        xa = [lab in a[s]["intents"] for s in shas]
        xb = [lab in b[s]["intents"] for s in shas]
        per_label[lab] = cohen_kappa([str(x) for x in xa], [str(x) for x in xb]) if any(xa) or any(xb) else None
    disagreements = [(s[:8], a[s]["primary"], b[s]["primary"]) for s in shas if a[s]["primary"] != b[s]["primary"]]
    return {"n": len(shas), "excluded_empty": len(missing), "kappa_primary": round(k, 3),
            "exact_set_agreement": f"{set_agree}/{len(shas)}", "kappa_per_label": per_label,
            "disagreements": disagreements, "coders": [name_a, name_b]}


def against_gold(rows: dict[str, dict], name: str, out_dir: Path) -> str:
    p = out_dir / f"labels-{name}.jsonl"
    write_jsonl(rows, p)
    if not AGREEMENT.exists():
        return "intent_agreement.py not found"
    r = subprocess.run([sys.executable, str(AGREEMENT), "--mode", "reannotate", "--labels", str(p)],
                       capture_output=True, text=True, cwd=str(AGREEMENT.parents[2]))
    return (r.stdout + r.stderr).strip()[-1500:]


def self_test() -> int:
    gold = {json.loads(l)["commit_sha"]: json.loads(l)["intents"] for l in GOLD.read_text(encoding="utf-8").splitlines() if l.strip()}
    a = {s: {"primary": v[0], "intents": v, "note": ""} for s, v in gold.items()}
    same = score(a, a, "a", "a")
    assert same["kappa_primary"] == 1.0, same
    rnd = random.Random(0)
    shas = list(a)
    prim = [a[s]["primary"] for s in shas]
    rnd.shuffle(prim)
    b = {s: {"primary": p, "intents": [p], "note": ""} for s, p in zip(shas, prim)}
    diff = score(a, b, "a", "b")
    assert diff["kappa_primary"] < 1.0, diff
    print("self-test passed: identical sheets kappa 1.0; shuffled sheet kappa", diff["kappa_primary"])
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--a")
    ap.add_argument("--b")
    ap.add_argument("--out-dir", default=str(PACKAGE_ROOT / "data" / "annotations" / "round2"))
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.self_test:
        return self_test()
    if not (args.a and args.b):
        ap.error("--a and --b are required unless --self-test")
    a, b = read_sheet(Path(args.a)), read_sheet(Path(args.b))
    na, nb = Path(args.a).stem.split("-")[-1], Path(args.b).stem.split("-")[-1]
    res = score(a, b, na, nb)
    out_dir = Path(args.out_dir)
    res["against_gold"] = {na: against_gold(a, na, out_dir), nb: against_gold(b, nb, out_dir)}
    with open(out_dir / "agreement.json", "w", encoding="utf-8", newline="\n") as fh:
        json.dump(res, fh, indent=1)
    print(json.dumps({k: v for k, v in res.items() if k != "against_gold"}, indent=1))
    print("against gold:", res["against_gold"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
