"""Write one unified .diff file per commit of a task file, so coders read the data beside the sheet.

Each file is a plain unified diff: a comment header with the repository, commit, date, message, a
count of rule files (patched below) and other files (listed only), then the patch of every
.yar/.yara file. Where GitHub's API returns no patch for a rule file (files over its size limit,
commits over 300 files), the two file versions are fetched from the parent and the child commit and
the diff is computed here with difflib; when a version cannot be fetched the header says so per
file. Fetched through the GitHub CLI (`gh api`, authenticated).

Usage (from the package root):
    python scripts/annotation/fetch_commit_diffs.py \\
        --task data/annotations/round2/validation_task_100.jsonl \\
        --out data/annotations/round2/commits [--force]
"""
from __future__ import annotations

import argparse
import base64
import difflib
import json
import logging
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)
RULE_EXT = (".yar", ".yara")


def gh_api(path: str) -> dict:
    r = subprocess.run(["gh", "api", path], capture_output=True, text=True, encoding="utf-8", timeout=180)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:200])
    return json.loads(r.stdout)


def file_at(repo: str, path: str, ref: str) -> str | None:
    try:
        d = gh_api(f"repos/{repo}/contents/{path}?ref={ref}")
    except RuntimeError:
        return None
    if d.get("encoding") == "base64" and d.get("content"):
        return base64.b64decode(d["content"]).decode("utf-8", errors="replace")
    if d.get("download_url"):  # files over 1 MB come without content
        r = subprocess.run(["gh", "api", d["download_url"]], capture_output=True, text=True, encoding="utf-8", timeout=180)
        return r.stdout if r.returncode == 0 else None
    return None


def own_patch(repo: str, sha: str, parent: str | None, f: dict) -> tuple[str | None, str]:
    name = f.get("filename", "")
    status = f.get("status")
    after = file_at(repo, name, sha) if status != "removed" else ""
    before = file_at(repo, f.get("previous_filename", name), parent) if (parent and status != "added") else ""
    if after is None or before is None:
        return None, "patch omitted by GitHub and a file version could not be fetched"
    lines = list(difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=3))
    if len(lines) > 2:
        lines = lines[2:]
    return "\n".join(lines), "patch computed here from the two file versions (GitHub omitted it)"


def render(i: int, t: dict, data: dict) -> str:
    repo, sha = t["repo"], t["commit_sha"]
    parent = (data.get("parents") or [{}])[0].get("sha")
    files = data.get("files", [])
    rule_files = [f for f in files if f.get("filename", "").lower().endswith(RULE_EXT)]
    other = [f for f in files if f not in rule_files]
    head = [f"# {i:03d}  {repo}  commit {sha}",
            f"# URL: https://github.com/{repo}/commit/{sha}",
            f"# Date: {data.get('commit', {}).get('committer', {}).get('date', '')}",
            "# Message:"]
    head += ["#   " + ln for ln in data.get("commit", {}).get("message", "").strip().splitlines()[:12]]
    cap = " (GitHub lists at most 300 files per commit; the rest are not shown)" if len(files) >= 300 else ""
    head.append(f"# Files touched: {len(files)}{cap}. Rule files: {len(rule_files)} (patches below). Other files: {len(other)} (listed only).")
    notes: list[str] = []
    body: list[str] = []
    for f in rule_files:
        name = f.get("filename", "")
        patch = f.get("patch")
        note = ""
        if not patch:
            patch, note = own_patch(repo, sha, parent, f)
            notes.append(f"#   {name}: {note}")
        head.append(f"#   {f.get('status')}: {name} (+{f.get('additions', 0)} -{f.get('deletions', 0)})" + (f"  [{note}]" if note else ""))
        if patch:
            body += [f"--- a/{name}", f"+++ b/{name}", patch]
    if other:
        head.append("# Other files (no patch shown):")
        head += [f"#   {f.get('status')}: {f.get('filename')} (+{f.get('additions', 0)} -{f.get('deletions', 0)})" for f in other]
    return "\n".join(head + [""] + body) + "\n"


PACKAGE_ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--task", default=str(PACKAGE_ROOT / "data" / "annotations" / "round2" / "validation_task_100.jsonl"))
    ap.add_argument("--out", default=str(PACKAGE_ROOT / "data" / "annotations" / "round2" / "commits"))
    ap.add_argument("--force", action="store_true", help="rewrite files that already exist")
    ap.add_argument("--only", nargs="*", default=[], help="row numbers to (re)write")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tasks = [json.loads(l) for l in Path(args.task).read_text(encoding="utf-8").splitlines() if l.strip()]
    only = {int(x) for x in args.only}
    ok = 0
    for i, t in enumerate(tasks, start=1):
        if only and i not in only:
            continue
        dest = out / f"{i:03d}-{t['repo'].replace('/', '-')}-{t['commit_sha'][:8]}.diff"
        if dest.exists() and dest.stat().st_size > 200 and not args.force and not only:
            ok += 1
            continue
        try:
            data = gh_api(f"repos/{t['repo']}/commits/{t['commit_sha']}")
        except RuntimeError as e:
            logger.error("%s %s: %s", t["repo"], t["commit_sha"][:8], e)
            dest.write_text(f"# {i:03d} {t['repo']} {t['commit_sha']}\n# FETCH FAILED: {e}\n", encoding="utf-8", newline="\n")
            continue
        dest.write_text(render(i, t, data), encoding="utf-8", newline="\n")
        ok += 1
        logger.info("wrote %s", dest.name)
    logger.info("done: %d files", ok)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
