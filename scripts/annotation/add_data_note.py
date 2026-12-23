"""Append two lines to the Instructions sheet of both 33-commit annotation workbooks saying what
the 33 commits are and where their diffs sit, without touching the Commits sheet.

The 100-commit workbooks (data/annotations/round2/) do not need this script: their Instructions
sheet already carries the equivalent text from build_intent_sheet.py.
"""
from pathlib import Path

from openpyxl import load_workbook

PACKAGE_ROOT = Path(__file__).resolve().parents[2]

LINES = [
    "",
    "What you annotate: the same 33 commits the original round labeled; two people relabel them blind so the agreement can be computed.",
    "Where the data is: the folder commits/ beside this file, one text file per row (NN = the row number) with the message and the diff of every rule file.",
]
for name in ("coder-a", "coder-b"):
    p = PACKAGE_ROOT / "data" / "annotations" / f"intent-annotation-33-commits-{name}.xlsx"
    wb = load_workbook(p)
    ws = wb["Instructions"]
    existing = [ws.cell(r, 1).value for r in range(1, ws.max_row + 1)]
    if LINES[1] in existing:
        continue
    r = ws.max_row + 1
    for line in LINES:
        ws.cell(r, 1, line)
        r += 1
    wb.save(p)
    print("updated", p.name)
