"""Label the 100 commit messages with a Gemini model, without the diff.

The model sees the five labels, the decision order and the messages. Arms: M message only (the one
the paper reports); H adds the rule-file status lines; S removes the examples that name sample rows.
Calls go through an external command-line wrapper named by GEMINI_CLI_WRAPPER, which is not part of
this package. The labels this study obtained are in outputs/rerun/message_only_labels/.

Usage:
  python scripts/rerun/label_commit_messages.py --messages outputs/rerun/message_only_labels/messages.json \
      --sheet data/annotations/message_labeling_instructions.md --arm M --out-dir <dir>
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

logger = logging.getLogger("label_commit_messages")

LABELS = ["Malware Evolution", "False Positive Suppression", "Optimization", "Refactoring", "Unknown"]
GEMINI = Path(os.environ.get("GEMINI_CLI_WRAPPER", "gemini_wrapper.py"))
REPO_CLAUSE = re.compile(r",? and the repositories in the sample \([^)]*\) treat these targets as what their rules exist to detect")


def sheet_sections(text: str) -> str:
    """The two instruction sections of the sheet, verbatim; the intro is not an instruction."""
    start = text.index("## The five labels")
    end = text.index("## End of the text sent to the model")
    return text[start:end].strip()


def strip_examples(sheet: str) -> str:
    """Remove every parenthetical that names a row of the sample (#N) and the clause that names its repositories."""
    out = re.sub(r"\s*\([^()]*#\d+[^()]*\)", "", sheet)
    out = REPO_CLAUSE.sub("", out)
    if re.search(r"#\d+", out) or "x64dbg" in out or "Manalyze" in out:
        raise SystemExit("strip_examples left a row reference or a repository name in the sheet")
    return out


def build_brief(sheet: str, batch: list[dict], arm: str) -> str:
    diff_note = (
        "No diff is available. Where rule 6 would need the diff, apply rule 5 and label Unknown."
        if arm != "H" else
        "No diff is available. Each commit carries the status lines of its rule files (added, modified, renamed, with line counts). "
        "Use them only as rule 6 allows: to see what kind of object a named file or word is. They never supply a verb, a direction or a motive."
    )
    parts = [
        "You label Git commits of YARA rule repositories with one maintenance intent each, using the labeling instructions below.",
        "Apply the instructions exactly as written. Label from the commit message only. " + diff_note,
        "The labels are: " + "; ".join(LABELS) + ".", "",
        "<instructions>", sheet, "</instructions>", "",
        "<commits>",
    ]
    for c in batch:
        parts.append(f'<commit row="{c["row"]}">')
        parts.append("<message>\n" + c["message"] + "\n</message>")
        if arm == "H":
            parts.append("<rule_files>\n" + ("\n".join(c["rule_file_lines"]) or "none") + "\n</rule_files>")
        parts.append("</commit>")
    parts += ["</commits>", "",
              f"Return one JSON array with exactly {len(batch)} objects, one per commit, in the order given, and nothing else. "
              'Each object has the keys "row" (the integer from the commit tag), "primary" (one of the five labels, spelled exactly), '
              '"secondary" (one of the five labels, or null; only when rule 8 fires), "rule" (the number or numbers of the decisive rule, as a string) '
              'and "evidence" (the words from the message that decided, quoted). Make no tool calls and read no files.']
    return "\n".join(parts) + "\n"


def parse_answer(text: str, rows: list[int]) -> list[dict]:
    m = re.search(r"\[\s*\{.*\}\s*\]", text, re.S)
    if not m:
        raise ValueError("no JSON array in the answer")
    data = json.loads(m.group(0))
    if [d.get("row") for d in data] != rows:
        raise ValueError(f"rows {[d.get('row') for d in data]} differ from the batch {rows}")
    for d in data:
        if d.get("primary") not in LABELS or (d.get("secondary") is not None and d["secondary"] not in LABELS):
            raise ValueError(f"row {d.get('row')}: label outside the five: {d.get('primary')!r}, {d.get('secondary')!r}")
    return data


def call_batch(brief: str, work: Path, tag: str, model: str | None, via: str = "agy") -> tuple[list[str], str, str]:
    """One wrapper call from an empty directory; returns (answer text lines, model line, tokens line)."""
    bf = work / f"{tag}.brief.md"
    of = work / f"{tag}.out.md"
    bf.write_text(brief, encoding="utf-8", newline="\n")
    cmd = [sys.executable, str(GEMINI), "--brief", str(bf), "--via", via, "--role", "worker", "--out", str(of), "--timeout", "900"]
    if model:
        cmd += ["--model", model]
    res = subprocess.run(cmd, cwd=work, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not of.exists():
        raise RuntimeError(f"no output file; exit {res.returncode}")
    text = of.read_text(encoding="utf-8")
    head = text.splitlines()[0] if text else ""
    tok = next((ln for ln in text.splitlines() if ln.startswith("tokens:")), "tokens: unknown")
    if "REVIEW FAILED" in text:
        raise RuntimeError("the Gemini wrapper reported a failure: " + text[:300])
    return text.splitlines(), head, tok


def self_test() -> int:
    sheet = ("## The five labels\n\nx (#10 \"too many\", #97 \"Adding\").\n\n## Decision order\n\n"
             "2. foo (#7). Bar. Reason: the sample (x64dbg/yarasigs, Manalyze) treat these targets as what their rules exist to detect.\n\n"
             "## End of the text sent to the model\n\nignored\n")
    sec = sheet_sections(sheet)
    assert "ignored" not in sec and "The five labels" in sec
    st = strip_examples(sec.replace("Reason: the sample (x64dbg/yarasigs, Manalyze) treat",
                                    "Reason: the targets and the repositories in the sample (x64dbg/yarasigs, Manalyze) treat"))
    assert "#" not in st.replace("##", "") and "Manalyze" not in st, st
    rows = [{"row": 1, "message": "m", "rule_file_lines": ["added: a.yar (+1 -0)"]}]
    assert "<rule_files>" in build_brief(sec, rows, "H") and "<rule_files>" not in build_brief(sec, rows, "M")
    ok = '```json\n[{"row": 1, "primary": "Unknown", "secondary": null, "rule": "5", "evidence": "x"}]\n```'
    assert parse_answer(ok, [1])[0]["primary"] == "Unknown"
    try:
        parse_answer(ok.replace("Unknown", "Other"), [1])
        raise AssertionError("a label outside the five must fail")
    except ValueError:
        pass
    print("label_commit_messages self-test: ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--messages", type=Path)
    ap.add_argument("--sheet", type=Path)
    ap.add_argument("--arm", choices=["M", "H", "S"])
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--batch", type=int, default=10)
    ap.add_argument("--limit", type=int, default=0, help="label only the first N commits (trial run)")
    ap.add_argument("--model", default=None, help="passed to the wrapper; default is the wrapper's default")
    ap.add_argument("--via", choices=["agy", "api"], default="agy",
                    help="api = the key lane, which has no file tools: a labeller that cannot read the project at all (blindness check)")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    if not (a.messages and a.sheet and a.arm and a.out_dir):
        ap.error("--messages, --sheet, --arm and --out-dir are required")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    msgs = json.loads(a.messages.read_text(encoding="utf-8"))
    if a.limit:
        msgs = msgs[: a.limit]
    sheet = sheet_sections(a.sheet.read_text(encoding="utf-8"))
    if a.arm == "S":
        sheet = strip_examples(sheet)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    tag = a.arm + ("-api" if a.via == "api" else "")
    started = dt.datetime.now().astimezone()
    t0 = time.time()
    labels: list[dict] = []
    log: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="messages_") as tmp:
        for i in range(0, len(msgs), a.batch):
            batch = msgs[i: i + a.batch]
            rows = [c["row"] for c in batch]
            brief = build_brief(sheet, batch, a.arm)
            # A finished batch is kept on disk, so a stopped run resumes at the first batch without a file.
            ckpt = a.out_dir / "batches" / f"{tag}{'-pilot' if a.limit else ''}-{rows[0]:03d}.json"
            if ckpt.exists():
                saved = json.loads(ckpt.read_text(encoding="utf-8"))
                if [d["row"] for d in saved["labels"]] == rows:
                    labels += saved["labels"]
                    log.append(saved["call"])
                    continue
            for attempt in (1, 2):
                try:
                    lines, head, tok = call_batch(brief, Path(tmp), f"{tag}-{i // a.batch:02d}-try{attempt}", a.model, a.via)
                    got = parse_answer("\n".join(lines), rows)
                    labels += got
                    log.append({"rows": [rows[0], rows[-1]], "attempt": attempt, "model": head, "tokens": tok})
                    ckpt.parent.mkdir(parents=True, exist_ok=True)
                    ckpt.write_text(json.dumps({"labels": got, "call": log[-1]}, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
                    logger.info("arm %s rows %d-%d ok (try %d): %s", a.arm, rows[0], rows[-1], attempt, tok)
                    break
                except (RuntimeError, ValueError, json.JSONDecodeError) as e:
                    logger.warning("arm %s rows %d-%d try %d failed: %s", a.arm, rows[0], rows[-1], attempt, str(e)[:200])
                    if attempt == 2:
                        log.append({"rows": [rows[0], rows[-1]], "attempt": attempt, "failed": str(e)[:300]})
    sha = {c["row"]: c["sha"] for c in msgs}
    for d in labels:
        d["sha"] = sha[d["row"]]
    out = {"arm": tag, "via": a.via, "started": started.isoformat(timespec="seconds"), "seconds": round(time.time() - t0, 1),
           "n_labelled": len(labels), "n_expected": len(msgs), "calls": log, "labels": labels}
    (a.out_dir / f"gemini-labels-{tag}{'-pilot' if a.limit else ''}.json").write_text(
        json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return 0 if len(labels) == len(msgs) else 1


if __name__ == "__main__":
    sys.exit(main())
