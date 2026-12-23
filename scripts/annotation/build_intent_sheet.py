"""Build the blind intent-annotation workbooks, one per coder, from a task file of commits.

Why: two coders label a random sample of 100 commits from hand-maintained repositories
(sample_commits.py) with this workbook; score_intent_sheets.py computes the agreement. The diffs
can be large, so the Instructions sheet carries a simple decision tree and each row names its
.diff file.

Usage (from the package root):
    python scripts/annotation/build_intent_sheet.py --task data/annotations/round2/validation_task_100.jsonl --tag 100
"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

logger = logging.getLogger(__name__)

LABELS = ["Malware Evolution", "False Positive Suppression", "Optimization", "Refactoring", "Unknown"]
INSTRUCTIONS = [
    "Intent labeling. One commit per row. Pick ONE primary intent in column H; a secondary intent in column I only if clearly present.",
    "",
    "The data: column J names the commit's diff file in the folder commits/ beside this workbook. Column C links to the same commit on GitHub.",
    "",
    "Labels:",
    "  Malware Evolution: adds or updates detection for new samples, variants or families; broadens what the rule catches.",
    "  False Positive Suppression: removes or narrows strings or conditions so the rule stops matching clean files.",
    "  Optimization: changes made for scan speed or engine efficiency.",
    "  Refactoring: rename, reorder, cleanup, metadata, references, comments, formatting; what the rule catches is unchanged.",
    "  Unknown: neither the message nor the diff says.",
    "",
    "Decision tree, in this order:",
    "1. Read the commit message (column E). If it states the reason, label from the message:",
    "     false positive / FP / noise / whitelist / too broad        -> False Positive Suppression",
    "     new sample / variant / family / coverage / add rule for X   -> Malware Evolution",
    "     performance / speed / slow / optimize                       -> Optimization",
    "     rename / reorder / cleanup / typo / metadata / reference    -> Refactoring",
    "   If the message says nothing useful (\"update\", a date, a version, \"fix\"), go to step 2.",
    "2. Open the diff.",
    "     only meta or comments changed                                 -> Refactoring",
    "     strings or conditions removed, or made stricter (more and, fewer or, longer literals, added filesize or header checks that exclude files) -> False Positive Suppression",
    "     strings or conditions added, or made broader (new strings, more or, whole new rules added)   -> Malware Evolution",
    "     same logic rearranged, nothing caught differently -> Refactoring",
    "     regex replaced by literals, atoms shortened, a cheap header check moved to the front of the condition -> Optimization",
    "     you cannot tell after two minutes                              -> Unknown",
    "3. Huge diff (dozens or hundreds of rules): read the first three changed rules. If they show one pattern, label by it. A commit that only adds new rules is Malware Evolution. A commit that only touches meta in every rule is Refactoring.",
    "4. Secondary intent (column I): only if a second pattern appears in at least a third of the changed rules.",
]


def load_task(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    logger.info("task rows: %d", len(rows))
    return rows


def diff_name(i: int, t: dict) -> str:
    return f"{i:03d}-{t['repo'].replace('/', '-')}-{t['commit_sha'][:8]}.diff"


def build(task: list[dict], out: Path, coder: str) -> None:
    wb = Workbook()
    ws0 = wb.active
    assert ws0 is not None
    ws0.title = "Instructions"
    ws0.column_dimensions["A"].width = 120
    for i, line in enumerate(INSTRUCTIONS, start=1):
        ws0.cell(row=i, column=1, value=line)
    ws0["A1"].font = Font(bold=True, size=12)

    ws = wb.create_sheet("Commits")
    header = ["#", "Repository", "Commit", "Date", "Commit message", "Rules touched", "Example rule",
              "Primary intent", "Secondary intent (optional)", "Diff file", "Note (optional)"]
    ws.append(header)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DDDDDD")
    for i, t in enumerate(task, start=1):
        url = f"https://github.com/{t['repo']}/commit/{t['commit_sha']}"
        ws.append([i, t["repo"], t["commit_sha"][:10], t.get("date", ""), t["message"][:500], t.get("rules_touched", ""),
                   t.get("example_rule", ""), "", "", "commits/" + diff_name(i, t), ""])
        ws.cell(row=i + 1, column=3).hyperlink = url
        ws.cell(row=i + 1, column=3).font = Font(color="0563C1", underline="single")
        ws.cell(row=i + 1, column=5).alignment = Alignment(wrap_text=True, vertical="top")
    widths = {"A": 4, "B": 36, "C": 13, "D": 12, "E": 60, "F": 8, "G": 30, "H": 26, "I": 26, "J": 44, "K": 30}
    for col, w in widths.items():
        ws.column_dimensions[col].width = w
    dv = DataValidation(type="list", formula1='"' + ",".join(LABELS) + '"', allow_blank=True, showDropDown=False)
    ws.add_data_validation(dv)
    dv.add(f"H2:H{len(task) + 1}")
    dv.add(f"I2:I{len(task) + 1}")
    ws.freeze_panes = "A2"
    wsk = wb.create_sheet("keys")
    wsk.append(["#", "commit_sha"])
    for i, t in enumerate(task, start=1):
        wsk.append([i, t["commit_sha"]])
    wsk.sheet_state = "hidden"
    wb.save(out)
    logger.info("wrote %s for %s", out, coder)


PACKAGE_ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--task", default=str(PACKAGE_ROOT / "data" / "annotations" / "round2" / "validation_task_100.jsonl"))
    ap.add_argument("--tag", default="100")
    ap.add_argument("--out-dir", default=str(PACKAGE_ROOT / "data" / "annotations" / "round2"))
    ap.add_argument("--coders", nargs="+", default=["coder-a", "coder-b"])
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    task = load_task(Path(args.task))
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for coder in args.coders:
        build(task, out_dir / f"intent-annotation-{args.tag}-commits-{coder}.xlsx", coder)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
