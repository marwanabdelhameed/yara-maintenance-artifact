"""Extract the 100 commit messages and rule-file header lines for the message-only labeling.

Writes no label, so the model that labels the messages cannot see one.

Usage:
  python scripts/rerun/prepare_commit_messages.py --round2 data/annotations/round2 \
      --out outputs/rerun/message_only_labels/messages.json
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from pathlib import Path

logger = logging.getLogger("prepare_commit_messages")

HEADER_FILE = re.compile(r"^#\s+(added|modified|renamed|deleted|removed|copied):\s+(.*)$")


def split_header(text: str) -> tuple[str, list[str]]:
    """The commit message and the rule-file status lines from one diff header."""
    msg: list[str] = []
    files: list[str] = []
    mode = ""
    for line in text.splitlines():
        if line.startswith("# Message:"):
            mode = "msg"
            continue
        if line.startswith("# Files touched"):
            mode = "files"
            continue
        if line.startswith("# Other files"):
            mode = "other"
            continue
        if not line.startswith("#"):
            break
        if mode == "msg":
            msg.append(re.sub(r"^#\s{0,3}", "", line, count=1))
        elif mode == "files":
            m = HEADER_FILE.match(line)
            if m:
                detail = re.sub(r"  \[patch computed.*$", "", m.group(2))
                files.append(f"{m.group(1)}: {detail}")
    return "\n".join(msg).strip(), files


def self_test() -> int:
    text = ("# 076  r/x  commit abc\n# URL: u\n# Date: d\n# Message:\n#   add gen_webshells.yar\n#   \n#   body line\n"
            "# Files touched: 2. Rule files: 1 (patches below).\n"
            "#   renamed: webshell/gen_webshells.yar (+1238 -360)  [patch computed here from the two file versions]\n"
            "# Other files (no patch shown):\n#   modified: .gitignore (+0 -1)\n\n--- a/x\n")
    msg, files = split_header(text)
    assert msg == "add gen_webshells.yar\n\nbody line", repr(msg)
    assert files == ["renamed: webshell/gen_webshells.yar (+1238 -360)"], files
    print("prepare_commit_messages self-test: ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--round2", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if not (a.round2 and a.out):
        ap.error("--round2 and --out are required")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    import openpyxl

    wb = openpyxl.load_workbook(a.round2 / "adjudicated.xlsx", read_only=True)
    keys = {str(int(float(str(r[0])))): str(r[1]) for r in wb["keys"].iter_rows(values_only=True)
            if r and r[0] not in (None, "#") and r[1]}
    rows = [r for r in list(wb["Commits"].iter_rows(values_only=True))[1:] if r and r[0] not in (None, "")]
    out = []
    for r in rows:
        rid = str(int(float(str(r[0]))))
        diff = a.round2 / str(r[9])
        msg, files = split_header(diff.read_text(encoding="utf-8", errors="replace"))
        sheet_msg = str(r[4] or "").strip()
        # the workbook cell is the diff header's message, possibly cut; the header must start with it
        norm = lambda t: re.sub(r"\s+", " ", t).strip()  # noqa: E731  the sheet joins lines with spaces
        if not norm(msg).startswith(norm(sheet_msg)[:60].rstrip(". ")):
            raise SystemExit(f"row {rid}: workbook message and diff header message differ")
        out.append({"row": int(rid), "sha": keys[rid], "message": msg, "rule_file_lines": files})
    if len(out) != 100 or len({o["sha"] for o in out}) != 100:
        raise SystemExit(f"expected 100 distinct commits, got {len(out)}")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    logger.info("wrote %d rows to %s", len(out), a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
