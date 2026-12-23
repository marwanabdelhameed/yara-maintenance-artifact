"""Label each sampled revision with one fresh model call per item.

`claude` uses the Claude Code CLI and `gemini` the Antigravity CLI (`agy`). Both need their own
account. The labels this study obtained are in outputs/rerun/classifier_check/.
This script runs on Windows only. The alias sonnet resolved to claude-sonnet-5-5 for the shipped labels.
No shipped result uses the third labeller.

Usage (C = outputs/rerun/classifier_check), once per labeller, with the codebook "c" of the study:
  python scripts/rerun/label_classifier_check.py --items C/items.jsonl --codebooks c \
      --labeller claude --out C/labels-claude.jsonl
  python scripts/rerun/label_classifier_check.py --items C/items.jsonl --codebooks c \
      --labeller gemini --out C/labels-gemini.jsonl
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

logger = logging.getLogger("label_classifier_check")
LABELS = ("metadata_only", "strings_only", "condition_only", "strings_and_condition", "cosmetic_only")
NO_WINDOW = 0x08000000 | 0x00000200
AGY = Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin" / "agy.exe"
AGY_MODEL = "gemini-4-hydrogen-high"
INLINE_LIMIT = 6000

CODEBOOK_A = (
    "Codebook. A revision is metadata-only when metadata or tags change while strings and condition text do not; "
    "strings-only or condition-only when only that executable section changes; and strings-and-condition when "
    "both change. We define a revision as cosmetic-only when strings, condition, and metadata are equal after "
    "normalization.")
CODEBOOK_B = CODEBOOK_A + (
    "\n\nYARA semantics, from the YARA documentation (Writing YARA rules). A rule is a set of strings plus a "
    "condition over those strings; the identifiers in the strings section are the names the condition uses to "
    "refer to the corresponding strings. Both single-line and multi-line C-style comments are supported. Hex "
    "strings are sequences of hexadecimal numbers that can appear contiguously or separated by spaces. Tags can "
    "be used to filter which rules are output, and metadata identifier/value pairs cannot be used in the "
    "condition; their only purpose is to store additional information about the rule. Apply YARA semantics to "
    "decide whether what a rule matches has changed; do not assume any other list of equivalent rewrites.")
SCOPE_PARAGRAPH = (
    "A rule that gains or loses the `private` or `global` keyword counts as a condition change, because the keyword "
    "changes when the rule is reported or applied, even though the strings it matches are the same.")
CODEBOOK_C = CODEBOOK_B + "\n\n" + SCOPE_PARAGRAPH
CODEBOOKS = {"a": CODEBOOK_A, "b": CODEBOOK_B, "c": CODEBOOK_C}

SYSTEM = ("You are an annotator in a software-engineering study of revisions to YARA rules. You apply a codebook "
          "to one revision, a parent rule and a child rule, and answer with one label.")

TEMPLATE = """{codebook}

<revision>
<parent_rule>
{parent}
</parent_rule>
<child_rule>
{child}
</child_rule>
<line_diff>
{diff}
</line_diff>
</revision>

Assign exactly one label to this revision from this list: metadata_only (metadata-only), strings_only (strings-only), condition_only (condition-only), strings_and_condition (strings-and-condition), cosmetic_only (cosmetic-only).
Write one short sentence of justification that starts with "REASON:", then on a new line write "LABEL: " followed by the label."""


def build_prompt(item: dict, codebook: str) -> str:
    return TEMPLATE.format(codebook=CODEBOOKS[codebook], parent=item["parent_text"], child=item["child_text"],
                           diff=item["diff"] or "(no textual difference)")


def parse_label(text: str) -> str | None:
    found = re.findall(r"LABEL:\s*\**\s*`?([a-z_]+)`?", text)
    return found[-1] if found and found[-1] in LABELS else None


def _run(cmd: list[str], stdin: str | None, cwd: str, timeout: int, env: dict | None = None) -> subprocess.CompletedProcess:
    # stdin is closed when no input is given: opencode waits on an inherited stdin and hung without this.
    return subprocess.run(cmd, input=stdin if stdin is not None else "", capture_output=True, text=True,
                          encoding="utf-8", errors="replace", cwd=cwd, timeout=timeout, env=env,
                          creationflags=NO_WINDOW)


def call_claude(prompt: str, workdir: str, timeout: int) -> dict:
    exe = shutil.which("claude") or "claude"
    cmd = [exe, "-p", "--strict-mcp-config", "--setting-sources", "project", "--disable-slash-commands",
           "--exclude-dynamic-system-prompt-sections", "--model", "sonnet", "--output-format", "json",
           "--no-session-persistence", "--tools", "", "--system-prompt", SYSTEM]
    env = dict(os.environ, CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", CLAUDE_CODE_DISABLE_CLAUDE_MDS="1")
    r = _run(cmd, prompt, workdir, timeout, env)
    if r.returncode != 0:
        raise RuntimeError(f"claude exit {r.returncode}: {(r.stderr or r.stdout)[-300:]}")
    d = json.loads(r.stdout[r.stdout.index("{"):r.stdout.rindex("}") + 1])
    if d.get("is_error"):
        raise RuntimeError(f"claude error: {str(d.get('result'))[:300]}")
    u = d.get("usage", {})
    model = next(iter(d.get("modelUsage", {})), "")
    main = max(d.get("modelUsage", {}).items(), key=lambda kv: kv[1].get("outputTokens", 0) + kv[1].get("inputTokens", 0),
               default=("", {}))[0]
    return {"text": d.get("result", ""), "model": main or model, "in_tokens": (u.get("input_tokens") or 0)
            + (u.get("cache_creation_input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0),
            "out_tokens": u.get("output_tokens"), "cost_usd": d.get("total_cost_usd")}


def call_agy(prompt: str, workdir: str, timeout: int, via_file: bool = False) -> dict:
    full = SYSTEM + "\n\n" + prompt
    if via_file or len(full) > INLINE_LIMIT:
        brief = Path(workdir) / "brief.md"
        brief.write_text(full, encoding="utf-8", newline="\n")
        full = f"Read the file {brief} in full and do exactly what it says. Answer with the requested text only."
    cmd = [str(AGY), "--print", full, "--model", AGY_MODEL, "--output-format", "json", "--print-timeout", f"{timeout}s",
           "--dangerously-skip-permissions", "--mode", "plan", "--sandbox", "--add-dir", workdir]
    try:
        r = _run(cmd, None, workdir, timeout + 30)
    except PermissionError:
        # Windows can refuse CreateProcess (WinError 5) for a command line carrying
        # malware strings from a YARA rule; the same prompt sent through a brief file is accepted.
        if via_file:
            raise
        return call_agy(prompt, workdir, timeout, via_file=True)
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError(f"agy exit {r.returncode}: {(r.stderr or r.stdout)[-300:]}")
    d = json.loads(r.stdout.strip().splitlines()[-1])
    if d.get("status") != "SUCCESS":
        raise RuntimeError(f"agy status {d.get('status')}: {str(d)[:300]}")
    u = d.get("usage", {})
    return {"text": d.get("response", "") or "", "model": AGY_MODEL, "in_tokens": u.get("input_tokens"),
            "out_tokens": u.get("output_tokens"), "cost_usd": None}


def call_third(prompt: str, workdir: str, timeout: int, model: str) -> dict:
    # The prompt goes on the command line.
    # The npm shim (opencode.cmd) cuts a multi-line argument at the first newline, so call the binary itself;
    # --standalone gives a private server that sees only `workdir`.
    exe = Path(os.environ.get("APPDATA", "")) / "npm" / "node_modules" / "@opencode" / "cli" / "bin" / "opencode.exe"
    r = _run([str(exe), "run", "--standalone", "--model", model, SYSTEM + "\n\n" + prompt], None, workdir, timeout)
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError(f"opencode exit {r.returncode}: {(r.stderr or r.stdout)[-300:]}")
    return {"text": r.stdout, "model": model, "in_tokens": None, "out_tokens": None, "cost_usd": None}


def label_one(labeller: str, item: dict, codebook: str, timeout: int, third_model: str) -> dict:
    prompt = build_prompt(item, codebook)
    row: dict[str, Any] = {"item_id": item["item_id"], "codebook": codebook, "labeller": labeller}
    for attempt in (1, 2):
        workdir = tempfile.mkdtemp(prefix="label_")
        t0 = time.time()
        try:
            if labeller == "claude":
                out = call_claude(prompt, workdir, timeout)
            elif labeller == "gemini":
                out = call_agy(prompt, workdir, timeout)
            else:
                out = call_third(prompt, workdir, timeout, third_model)
            err = None
        except (RuntimeError, subprocess.TimeoutExpired, ValueError, OSError) as exc:
            out, err = {"text": "", "model": None, "in_tokens": None, "out_tokens": None, "cost_usd": None}, str(exc)[:300]
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        label = parse_label(out["text"]) if err is None else None
        row.update({"attempt": attempt, "seconds": round(time.time() - t0, 1), "label": label or "invalid",
                    "answer": out["text"][:1500], "model": out["model"], "in_tokens": out["in_tokens"],
                    "out_tokens": out["out_tokens"], "cost_usd": out["cost_usd"], "error": err})
        if label:
            break
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--items", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--labeller", choices=["claude", "gemini", "third"])
    ap.add_argument("--codebooks", nargs="+", default=["a", "b"])
    ap.add_argument("--only-ids", type=Path, default=None,
                    help="JSON file {codebook: [item ids]}; used for the third labeller on disagreements")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--timeout", type=int, default=420)
    ap.add_argument("--third-model", default="opencode/deepseek-v4.1-flash-free")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if a.self_test:
        return self_test()
    items = [json.loads(l) for l in a.items.read_text(encoding="utf-8").splitlines() if l.strip()]
    if a.limit:
        items = items[:a.limit]
    only = json.loads(a.only_ids.read_text(encoding="utf-8")) if a.only_ids else None
    done: set[tuple] = set()
    if a.out.exists():
        for l in a.out.read_text(encoding="utf-8").splitlines():
            r = json.loads(l)
            if r["label"] != "invalid":
                done.add((r["item_id"], r["codebook"], r["labeller"]))
    jobs = [(it, cb) for cb in a.codebooks for it in items
            if (it["item_id"], cb, a.labeller) not in done and (only is None or it["item_id"] in only.get(cb, []))]
    logger.info("%s: %d calls to make, %d already done", a.labeller, len(jobs), len(done))
    lock = threading.Lock()

    def work(job: tuple) -> None:
        row = label_one(a.labeller, job[0], job[1], a.timeout, a.third_model)
        with lock, a.out.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(row) + "\n")
        logger.info("%s %s %s -> %s (%.0f s)", a.labeller, row["item_id"], row["codebook"], row["label"], row["seconds"])

    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        list(pool.map(work, jobs))
    return 0


def self_test() -> int:
    assert parse_label("REASON: x\nLABEL: strings_only") == "strings_only"
    assert parse_label("LABEL: **condition_only**") == "condition_only"
    assert parse_label("LABEL: made_up") is None and parse_label("no label here") is None
    item = {"item_id": "i1", "parent_text": "P", "child_text": "C", "diff": ""}
    p = build_prompt(item, "b")
    assert "YARA semantics" in p and "YARA semantics" not in build_prompt(item, "a")
    pc = build_prompt(item, "c")
    assert SCOPE_PARAGRAPH in pc and CODEBOOK_B in pc and SCOPE_PARAGRAPH not in p
    assert SCOPE_PARAGRAPH == ("A rule that gains or loses the `private` or `global` keyword counts as a condition "
                               "change, because the keyword changes when the rule is reported or applied, even "
                               "though the strings it matches are the same.")
    for banned in ("repo", "classifier", "change_type"):
        assert banned not in p.lower(), banned
    print("label_classifier_check self-test: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
