"""Fetch GitHub star counts for the repositories of the corpus, through the GitHub CLI.

Only HTTP 404 means "not found". Other errors are retried and recorded as failed, never as zero.

Usage:
  python scripts/rerun/fetch_star_counts.py --classification data/manifests/repository_classification.csv \
      --out-dir outputs/rerun
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import math
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger("fetch_star_counts")

STUDY_BOUND = "2026-02-09T00:00:00Z"
STAR_MEDIA = "Accept: application/vnd.github.star+json"
RETRY_STATUS = {403, 429, 500, 502, 503, 504}

GhRunner = Callable[[list[str]], tuple[int, str, str]]


def write_lf(path: Path, text: str) -> None:
    """Write text with LF line endings on every platform."""
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def run_gh(args: list[str]) -> tuple[int, str, str]:
    """Run `gh` with a list of arguments (no shell). Returns (returncode, stdout, stderr)."""
    proc = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", timeout=600)
    return proc.returncode, proc.stdout, proc.stderr


def parse_include(text: str) -> tuple[Optional[int], dict[str, str], str]:
    """Split `gh api -i` output into (status, lowercase headers, body)."""
    head, _, body = text.replace("\r\n", "\n").partition("\n\n")
    lines = head.split("\n")
    m = re.match(r"HTTP/\S+\s+(\d{3})", lines[0]) if lines else None
    status = int(m.group(1)) if m else None
    headers = {}
    for ln in lines[1:]:
        k, sep, v = ln.partition(":")
        if sep:
            headers[k.strip().lower()] = v.strip()
    return status, headers, body


def wait_for_reset(headers: dict[str, str], floor: float = 20.0) -> float:
    """Seconds to sleep before a retry, honoring Retry-After and the rate-limit reset time."""
    if "retry-after" in headers:
        return max(floor, float(headers["retry-after"]) + 1)
    if headers.get("x-ratelimit-remaining") == "0" and "x-ratelimit-reset" in headers:
        return max(floor, float(headers["x-ratelimit-reset"]) - time.time() + 2)
    return floor


def fetch_repo(name: str, gh: GhRunner, tries: int = 4, sleep: Callable[[float], None] = time.sleep) -> dict:
    """Return one record for `GET /repos/{name}`. `status` is the final HTTP status."""
    queried = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rec: dict = {"requested": name, "queried_at": queried}
    for attempt in range(tries):
        rc, out, err = gh(["api", "-i", f"repos/{name}"])
        status, headers, body = parse_include(out)
        rec["status"] = status
        if status == 200:
            data = json.loads(body)
            rec.update(stargazers_count=data["stargazers_count"], id=data["id"], full_name=data["full_name"],
                       archived=data["archived"], fork=data["fork"], pushed_at=data["pushed_at"],
                       created_at=data["created_at"],
                       renamed=data["full_name"].lower() != name.lower(),
                       reused_name=data["created_at"] >= STUDY_BOUND)
            rec["rate_remaining"] = headers.get("x-ratelimit-remaining")
            return rec
        if status == 404:
            rec["message"] = "Not Found"
            return rec
        if status in RETRY_STATUS or status is None:
            logger.warning("%s: status %s, attempt %d of %d", name, status, attempt + 1, tries)
            sleep(wait_for_reset(headers))
            continue
        rec["message"] = (err or body)[:200]
        return rec
    rec["failed"] = True
    return rec


def probe_stargazers(repo_id: int, gh: GhRunner) -> dict:
    """First page of the stargazer list with the HTTP status. Since July 2026 GitHub limits the
    listing to admins and collaborators, so a 404 or 403 here means the list is not readable with this token."""
    rc, out, err = gh(["api", "-i", "-H", STAR_MEDIA, f"repositories/{repo_id}/stargazers?per_page=1"])
    status, _, body = parse_include(out)
    return {"repo_id": repo_id, "status": status, "message": (body[:160] if status != 200 else "")}


def fetch_stargazers(repo_id: int, gh: GhRunner, tries: int = 3,
                     sleep: Callable[[float], None] = time.sleep) -> dict:
    """All `starred_at` timestamps of a repository, ascending. Never stores user names."""
    for attempt in range(tries):
        rc, out, err = gh(["api", "-H", STAR_MEDIA, f"repositories/{repo_id}/stargazers?per_page=100",
                           "--paginate", "--jq", ".[].starred_at"])
        if rc == 0:
            stamps = sorted(s for s in out.split() if s)
            return {"ok": True, "starred_at": stamps}
        logger.warning("repo id %s: gh exit %s (%s), attempt %d", repo_id, rc, err.strip()[:120], attempt + 1)
        sleep(60.0)
    return {"ok": False, "starred_at": []}


def request_sum(repos: dict[str, dict]) -> int:
    """Sum of ceil(stars / 100) over found repositories (one request per page of 100)."""
    return sum(max(1, math.ceil(r["stargazers_count"] / 100)) for r in repos.values() if r.get("status") == 200)


def read_names(path: Path) -> list[str]:
    with path.open(encoding="utf-8", newline="") as handle:
        return [row["full_name"] for row in csv.DictReader(handle)]


def page_star_count(name: str) -> Optional[int]:
    """Star count shown on the public repository page (no credential, plain HTTPS GET)."""
    req = urllib.request.Request(f"https://github.com/{name}", headers={"User-Agent": "star-control/1.0"})
    html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
    m = re.search(r'id="repo-stars-counter-star"[^>]*title="([\d,]+)"', html)
    if m:
        return int(m.group(1).replace(",", ""))
    m = re.search(r'"stargazerCount":(\d+)', html)  # the page's embedded data, used since the 2026 redesign
    return int(m.group(1)) if m else None


def count_before(stamps: list[str], cutoff: str) -> int:
    """Number of timestamps strictly before `cutoff` (ISO strings compare lexically)."""
    return sum(1 for s in stamps if s < cutoff)


def consistency(repos: dict[str, dict], stars: dict[str, dict]) -> dict:
    """Per repository, fetched timestamps against `stargazers_count`. A shortfall means the
    reconstruction is truncated and is flagged, never used as a low count."""
    rows = {}
    for name, rec in repos.items():
        if rec.get("status") != 200 or name not in stars:
            continue
        got, want = len(stars[name]["starred_at"]), rec["stargazers_count"]
        rows[name] = {"fetched": got, "stargazers_count": want, "ok": stars[name]["ok"] and abs(got - want) <= 2,
                      "diff": got - want}
    bad = {k: v for k, v in rows.items() if not v["ok"]}
    return {"n_checked": len(rows), "n_exact": sum(v["diff"] == 0 for v in rows.values()),
            "n_within_2": sum(abs(v["diff"]) <= 2 for v in rows.values()), "flagged": bad}


def run(args: argparse.Namespace, gh: GhRunner = run_gh) -> int:
    out = args.out_dir
    out.mkdir(parents=True, exist_ok=True)
    names = read_names(args.classification)
    if len(names) != len(set(names)):
        raise SystemExit("duplicate full_name in the classification file")
    if args.limit:
        names = names[: args.limit]
    raw_path, star_path = out / "stars_query_time.json", out / "stargazers_raw.json"
    repos: dict[str, dict] = {}
    if raw_path.exists() and args.step == "stargazers":
        repos = json.loads(raw_path.read_text(encoding="utf-8"))["repos"]
    if args.step in ("repos", "both"):
        t0 = time.time()
        for i, name in enumerate(names, 1):
            repos[name] = fetch_repo(name, gh)
            if i % 50 == 0:
                logger.info("repos %d of %d, rate remaining %s", i, len(names), repos[name].get("rate_remaining"))
        failed = [n for n, r in repos.items() if r.get("failed") or r.get("status") not in (200, 404)]
        rc_v, out_v, _ = gh(["--version"])
        meta = {"fetched_by": "gh api (GitHub CLI), credential held by gh, never read by this script",
                "gh_version": out_v.splitlines()[0] if rc_v == 0 and out_v else None,
                "n_requested": len(names), "n_200": sum(r.get("status") == 200 for r in repos.values()),
                "n_404": sum(r.get("status") == 404 for r in repos.values()), "failed": failed,
                "n_renamed": sum(bool(r.get("renamed")) for r in repos.values()),
                "n_reused_name": sum(bool(r.get("reused_name")) for r in repos.values()),
                "wall_seconds": round(time.time() - t0, 1)}
        write_lf(raw_path, json.dumps({"meta": meta, "repos": repos}, indent=1))
        logger.info("step repos done: %s", meta)
    if args.step in ("stargazers", "both"):
        found = {n: r for n, r in repos.items() if r.get("status") == 200 and not r.get("reused_name")}
        need = request_sum(found)
        print(f"STARGAZER_REQUESTS_BEFORE_PASS {need} (repositories {len(found)})", flush=True)
        probes = [probe_stargazers(r["id"], gh) for r in list(found.values())[: args.probes]]
        write_lf(out / "stargazers_probe.json", json.dumps(probes, indent=1))
        if probes and all(q["status"] != 200 for q in probes):
            logger.error("stargazer list closed (statuses %s); the pass is not run", [q["status"] for q in probes])
            return 5
        stars: dict[str, dict] = json.loads(star_path.read_text(encoding="utf-8")) if star_path.exists() else {}
        t0 = time.time()
        for i, (name, rec) in enumerate(found.items(), 1):
            if name in stars and stars[name]["ok"]:
                continue
            stars[name] = fetch_stargazers(rec["id"], gh)
            if i % 25 == 0:
                write_lf(star_path, json.dumps(stars))
                logger.info("stargazers %d of %d", i, len(found))
        write_lf(star_path, json.dumps(stars))
        cons = consistency(found, stars)
        write_lf(out / "stargazers_consistency.json",
                 json.dumps({"requests_planned": need, "wall_seconds": round(time.time() - t0, 1), **cons}, indent=1))
        logger.info("consistency: %d exact of %d, %d flagged", cons["n_exact"], cons["n_checked"], len(cons["flagged"]))
    return 0


def self_test() -> bool:
    """Controls with a fake `gh`: a 404 stays unknown, a retryable status retries and then fails
    without becoming zero, a renamed repository resolves, a reused name is flagged, cutoffs count."""
    ok = True
    ok_body = {"stargazers_count": 7, "id": 1, "full_name": "New/Name", "archived": False, "fork": False,
               "pushed_at": "2026-01-01T00:00:00Z", "created_at": "2020-01-01T00:00:00Z"}

    def fake(args: list[str]) -> tuple[int, str, str]:
        ep = args[-1]
        if ep == "repos/gone/x":
            return 1, "HTTP/2.0 404 Not Found\r\nx-ratelimit-remaining: 9\r\n\r\n{\"message\":\"Not Found\"}", ""
        if ep == "repos/limited/x":
            return 1, "HTTP/2.0 403 Forbidden\r\nx-ratelimit-remaining: 0\r\n\r\n{}", ""
        if ep == "repos/reused/x":
            b = dict(ok_body, created_at="2026-03-01T00:00:00Z")
            return 0, "HTTP/2.0 200 OK\r\n\r\n" + json.dumps(b), ""
        return 0, "HTTP/2.0 200 OK\r\nx-ratelimit-remaining: 4000\r\n\r\n" + json.dumps(ok_body), ""

    naps: list[float] = []
    nf = fetch_repo("gone/x", fake, sleep=naps.append)
    if nf["status"] != 404 or "stargazers_count" in nf or nf.get("failed"):
        logger.error("self-test FAIL: 404 must be unknown with no count")
        ok = False
    lim = fetch_repo("limited/x", fake, tries=2, sleep=naps.append)
    if not lim.get("failed") or "stargazers_count" in lim or len(naps) != 2:
        logger.error("self-test FAIL: a 403 must retry and fail without a count")
        ok = False
    rn = fetch_repo("old/name", fake)
    if not rn["renamed"] or rn["reused_name"] or rn["stargazers_count"] != 7:
        logger.error("self-test FAIL: rename handling")
        ok = False
    if not fetch_repo("reused/x", fake)["reused_name"]:
        logger.error("self-test FAIL: reused name must be flagged")
        ok = False
    stamps = ["2020-01-01T00:00:00Z", "2026-02-08T23:59:59Z", "2026-02-09T00:00:00Z", "2026-05-01T00:00:00Z"]
    if (count_before(stamps, STUDY_BOUND), count_before(stamps, "2000-01-01T00:00:00Z"),
            count_before(stamps, "2100-01-01T00:00:00Z")) != (2, 0, 4):
        logger.error("self-test FAIL: cutoff counts")
        ok = False
    probe = {"a": {"status": 200, "stargazers_count": 250}, "b": {"status": 404},
             "c": {"status": 200, "stargazers_count": 0}}
    if request_sum(probe) != 4:
        logger.error("self-test FAIL: request sum")
        ok = False
    short = consistency({"a": {"status": 200, "stargazers_count": 300}}, {"a": {"ok": True, "starred_at": ["x"] * 100}})
    if "a" not in short["flagged"]:
        logger.error("self-test FAIL: truncated stargazer list must be flagged")
        ok = False
    if ok:
        logger.info("fetch_star_counts self-test PASSED")
    return ok


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--classification", type=Path, help="repository_classification.csv (column full_name)")
    p.add_argument("--out-dir", type=Path)
    p.add_argument("--step", choices=("repos", "stargazers", "both"), default="repos")
    p.add_argument("--limit", type=int, default=None, help="trial run: first N repositories only")
    p.add_argument("--probes", type=int, default=3, help="repositories probed before the stargazer pass")
    p.add_argument("--page-control", metavar="REPO", help="print the star count read from the public page")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if a.self_test:
        sys.exit(0 if self_test() else 1)
    if a.page_control:
        print(json.dumps({"repo": a.page_control, "page_stars": page_star_count(a.page_control)}))
        return
    sys.exit(run(a))


if __name__ == "__main__":
    main()
