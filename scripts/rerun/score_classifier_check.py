"""Score the two-model check of the change classifier on 224 revisions.

A revision counts as misclassified when either model reports a logic change and the classifier does not.

Usage:
  python scripts/rerun/score_classifier_check.py --dir outputs/rerun/classifier_check
  python scripts/rerun/score_classifier_check.py --self-test --dir .
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

NON_LOGIC = {"metadata_only", "cosmetic_only"}


def load(path: Path, field: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        d = json.loads(line)
        v = d.get(field)
        if v in (None, "invalid"):
            continue  # a failed call (quota, timeout) is a missing label, never a disagreement
        out.setdefault(d["item_id"], v)
    return out


def upper95(errors: int, n: int) -> float:
    """Exact one-sided 95% Clopper-Pearson upper bound."""
    if errors >= n:
        return 1.0
    lo, hi = errors / n, 1.0
    from math import comb
    for _ in range(60):
        mid = (lo + hi) / 2
        cdf = sum(comb(n, k) * mid ** k * (1 - mid) ** (n - k) for k in range(errors + 1))
        lo, hi = (mid, hi) if cdf > 0.05 else (lo, mid)
    return hi


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", type=Path, required=True)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        assert abs(upper95(0, 149) - 0.0199) < 0.0005, upper95(0, 149)
        assert abs(upper95(1, 149) - 0.0313) < 0.001, upper95(1, 149)
        print("self-test ok")
        return 0
    key = load(a.dir / "classifier-key.jsonl", "classifier_label")
    fam = {f: load(a.dir / f"labels-{f}.jsonl", "label") for f in ("claude", "gemini")}
    rows = []
    for iid, prog in key.items():
        c, g = fam["claude"].get(iid), fam["gemini"].get(iid)
        rows.append((iid, prog, c, g))
    for f, idx in (("claude", 2), ("gemini", 3)):
        agree = sum(r[1] == r[idx] for r in rows)
        missing = sum(r[idx] is None for r in rows)
        print(f"{f}: agrees with program on {agree} of {len(rows)} (missing {missing})")
    nl = [r for r in rows if r[1] in NON_LOGIC]
    err = [r for r in nl if (r[2] and r[2] not in NON_LOGIC) or (r[3] and r[3] not in NON_LOGIC)]
    print(f"non-logic items {len(nl)}; either AI says logic changed: {len(err)}; 95% upper bound {upper95(len(err), len(nl)):.4f}")
    lg = [r for r in rows if r[1] not in NON_LOGIC]
    lerr = [r for r in lg if (r[2] in NON_LOGIC) or (r[3] in NON_LOGIC)]
    print(f"logic items {len(lg)}; either AI says no logic change: {len(lerr)}")
    print("per class, exact-label agreement (claude, gemini):")
    for cls, n in sorted(Counter(r[1] for r in rows).items()):
        sub = [r for r in rows if r[1] == cls]
        print(f"  {cls}: n={n} claude={sum(r[2] == cls for r in sub)} gemini={sum(r[3] == cls for r in sub)}")
    print("disagreeing items:")
    for r in rows:
        if r[2] != r[1] or r[3] != r[1]:
            print("  ", *r)
    return 0


if __name__ == "__main__":
    sys.exit(main())
