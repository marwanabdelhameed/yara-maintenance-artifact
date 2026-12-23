"""human_kappa: Cohen's kappa between two filled intent-annotation workbooks, with the disagreement list.

Reads column H of the "Commits" sheet, maps row ids to commit shas through the "keys" sheet, and
writes a markdown report with n, observed agreement, Cohen's kappa (scikit-learn), PABAK, per-label
one-vs-rest kappa, the confusion matrix and every disagreement.

Usage:
  python scripts/rerun/human_kappa.py --a data/annotations/round2/coder-A.xlsx \
      --b data/annotations/round2/coder-B.xlsx --out outputs/rerun/human-kappa.md
  python scripts/rerun/human_kappa.py --self-test
"""
import argparse
import sys
from collections import Counter
from pathlib import Path


def row_id(v: object) -> str:
    """A workbook round-tripped through a spreadsheet editor stores row ids as floats (1.0);
    normalize to '1'."""
    try:
        return str(int(float(str(v))))
    except ValueError:
        return str(v)


def read_labels(xlsx: Path) -> dict[str, str]:
    import openpyxl
    wb = openpyxl.load_workbook(xlsx, read_only=True)
    keys = {row_id(r[0]): str(r[1]) for r in wb["keys"].iter_rows(values_only=True)
            if len(r) > 1 and r[0] not in (None, "#") and r[1]}
    out: dict[str, str] = {}
    for r in list(wb["Commits"].iter_rows(values_only=True))[1:]:
        if r and r[0] not in (None, "") and len(r) > 7 and r[7] not in (None, ""):
            rid = row_id(r[0])
            if rid not in keys:
                raise SystemExit(f"{xlsx.name}: row {rid} has no sha in the keys sheet")
            out[keys[rid]] = str(r[7]).strip()
    return out


def report(a: dict[str, str], b: dict[str, str], name_a: str, name_b: str) -> str:
    from sklearn.metrics import cohen_kappa_score
    common = sorted(s for s in a if s in b)
    x = [a[s] for s in common]
    y = [b[s] for s in common]
    n = len(common)
    po = sum(p == q for p, q in zip(x, y)) / n
    k = float(cohen_kappa_score(x, y))
    labels = sorted(set(x) | set(y))
    lines = [f"# Human agreement: {name_a} vs {name_b}", "",
             f"labeled: {name_a} {len(a)}, {name_b} {len(b)}, both {n}", "",
             "| n | observed agreement | Cohen kappa | PABAK |", "|---|---|---|---|",
             f"| {n} | {po:.3f} | {k:.3f} | {2 * po - 1:.3f} |", "",
             f"| label | {name_a} | {name_b} | one-vs-rest kappa |", "|---|---|---|---|"]
    ca, cb = Counter(x), Counter(y)
    for lab in labels:
        xb = [v == lab for v in x]
        yb = [v == lab for v in y]
        kk = float(cohen_kappa_score(xb, yb)) if len(set(xb) | set(yb)) > 1 else float("nan")
        lines.append(f"| {lab} | {ca[lab]} | {cb[lab]} | {kk:.3f} |")
    lines += ["", f"Confusion (rows {name_a}, columns {name_b})", "",
              "| | " + " | ".join(labels) + " |", "|---|" + "---|" * len(labels)]
    for la in labels:
        lines.append(f"| {la} | " + " | ".join(str(sum(1 for p, q in zip(x, y) if p == la and q == lb)) for lb in labels) + " |")
    dis = [(s, a[s], b[s]) for s in common if a[s] != b[s]]
    lines += ["", f"Disagreements ({len(dis)})", "", f"| commit | {name_a} | {name_b} |", "|---|---|---|"]
    lines += [f"| {s} | {p} | {q} |" for s, p, q in dis]
    return "\n".join(lines) + "\n"


def self_test() -> int:
    a = {"1": "x", "2": "y", "3": "x", "4": "y"}
    r = report(a, dict(a), "A", "B")
    assert "| 4 | 1.000 | 1.000 | 1.000 |" in r, r
    b = {"1": "x", "2": "x", "3": "x", "4": "y"}
    assert "Disagreements (1)" in report(a, b, "A", "B")
    print("human_kappa self-test: ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--a", type=Path)
    ap.add_argument("--b", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    o = ap.parse_args()
    if o.self_test:
        return self_test()
    if not (o.a and o.b):
        ap.error("--a and --b are required")
    text = report(read_labels(o.a), read_labels(o.b), o.a.stem, o.b.stem)
    if o.out:
        o.out.write_text(text, encoding="utf-8", newline="\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
