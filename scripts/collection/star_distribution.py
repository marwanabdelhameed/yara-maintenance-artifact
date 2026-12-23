"""Star distribution of GitHub language:YARA repositories, the context for the >=3-star corpus filter.

Queries the GitHub search API for repositories with language:YARA, optionally created before a date,
split by star count (0, 1-2, >=3), and writes the counts and shares as JSON. Star counts are those at
query time; GitHub does not expose historical star counts.

Usage: python scripts/collection/star_distribution.py [--created-before 2026-02-09] [--out FILE]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import time
import urllib.request
from pathlib import Path

logger = logging.getLogger(__name__)
API = "https://api.github.com/search/repositories?per_page=1&q="
PACKAGE_ROOT = Path(__file__).resolve().parents[2]


def total(query: str) -> int:
    """Total repository count for a GitHub search query."""
    req = urllib.request.Request(API + query, headers={"Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return int(json.load(r)["total_count"])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--created-before", default="2026-02-09")
    ap.add_argument("--out", default=str(PACKAGE_ROOT / "outputs" / "star_distribution.json"))
    a = ap.parse_args()
    base = "language:YARA" + (f"+created:<{a.created_before}" if a.created_before else "")
    counts = {}
    for label, q in (("all", ""), ("zero", "+stars:0"), ("one_two", "+stars:1..2"), ("three_plus", "+stars:>=3")):
        counts[label] = total(base + q)
        time.sleep(2)
    shares = {k: round(100 * v / counts["all"], 1) for k, v in counts.items() if k != "all"}
    result = {"query": base, "queried_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"),
              "counts": counts, "shares_percent": shares}
    Path(a.out).write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(result))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
