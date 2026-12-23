"""
Discover public GitHub repositories whose primary language is YARA (Section 3.1).

Requires GITHUB_ACCESS_TOKEN in the environment or in a .env file at the package root.
"""

import os
import time
from pathlib import Path

from dotenv import load_dotenv
from github import Auth, Github

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PACKAGE_ROOT / ".env")

OUTPUT_CSV = PACKAGE_ROOT / "data" / "manifests" / "yara_repositories.csv"
MIN_STARS = 3


def search_yara_repositories(min_stars: int = MIN_STARS) -> None:
    token = os.getenv("GITHUB_ACCESS_TOKEN")
    if not token:
        raise ValueError("Set GITHUB_ACCESS_TOKEN in .env (see .env.example)")

    auth = Auth.Token(token)
    client = Github(auth=auth)
    query = f"language:YARA stars:>={min_stars}"

    results = client.search_repositories(query=query, sort="stars", order="desc")
    print(f"Repositories matching query: {results.totalCount}")

    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_CSV.open("w", encoding="utf-8") as handle:
        handle.write("repo_id,full_name,stars,created_at,url\n")
        for repo in results:
            remaining, _ = client.rate_limiting
            if remaining < 10:
                reset_time = client.get_rate_limit().search.reset.timestamp() - time.time()
                print(f"Rate limit pause ({int(reset_time)}s)")
                time.sleep(max(reset_time, 2))

            handle.write(
                f"{repo.id},{repo.full_name},{repo.stargazers_count},{repo.created_at},{repo.html_url}\n"
            )
            print(f"Recorded: {repo.full_name}")

    print(f"Wrote {OUTPUT_CSV}")


if __name__ == "__main__":
    search_yara_repositories()
