"""
Extract per-file commit history for YARA rules from source repositories (Section 3.1–3.2).

Uses bare clones with blob-less filters for speed. Keeps only commits that touch `.yar` or `.yara` files.
"""

import csv
import os
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd
from tqdm import tqdm

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
INPUT_CSV = PACKAGE_ROOT / "data" / "manifests" / "yara_repositories.csv"
CLASSIFICATION_CSV = PACKAGE_ROOT / "data" / "manifests" / "repository_classification.csv"
OUTPUT_CSV = PACKAGE_ROOT / "data" / "processed" / "yara_history_fast.csv"
TEMP_DIR = PACKAGE_ROOT / "temp_clones"
MAX_WORKERS = 4


def get_git_history_local(repo_url: str, repo_name: str) -> list[dict]:
    repo_path = TEMP_DIR / repo_name.replace("/", "_")
    history: list[dict] = []

    try:
        if repo_path.exists():
            shutil.rmtree(repo_path)

        subprocess.run(
            ["git", "clone", "--bare", "--filter=blob:none", repo_url, str(repo_path)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        cmd_log = [
            "git",
            "-C",
            str(repo_path),
            "log",
            "--all",
            "--date=iso",
            "--pretty=format:COMMIT|%H|%an|%ad|%s",
            "--name-only",
        ]
        result = subprocess.run(cmd_log, capture_output=True, text=True, errors="replace")

        current_commit: dict = {}
        for line in result.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("COMMIT|"):
                parts = line.split("|", 4)
                if len(parts) >= 5:
                    current_commit = {
                        "sha": parts[1],
                        "author": parts[2],
                        "date": parts[3],
                        "message": parts[4],
                    }
            elif line.endswith(".yar") or line.endswith(".yara"):
                entry = current_commit.copy()
                entry["repo"] = repo_name
                entry["file_path"] = line
                history.append(entry)
    except subprocess.CalledProcessError:
        return []
    finally:
        if repo_path.exists():
            shutil.rmtree(repo_path, ignore_errors=True)

    return history


def main() -> None:
    if shutil.which("git") is None:
        raise RuntimeError("git must be installed and on PATH")

    if not INPUT_CSV.exists():
        raise FileNotFoundError(f"Run discover_repositories.py first ({INPUT_CSV})")

    df = pd.read_csv(INPUT_CSV)
    if CLASSIFICATION_CSV.exists():
        labels = pd.read_csv(CLASSIFICATION_CSV)
        labels["repo_type"] = labels["repo_type"].astype(str).str.lower().str.strip()
        sources = labels[labels["repo_type"] == "original"]["full_name"].unique()
        before = len(df)
        df = df[df["full_name"].isin(sources)]
        print(f"Filtered to source repositories: {len(df)} / {before}")
    else:
        print("Warning: repository_classification.csv not found; processing all discovered repos.")

    TEMP_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)

    repos = df.to_dict("records")
    file_exists = OUTPUT_CSV.exists()

    with OUTPUT_CSV.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["repo", "file_path", "sha", "author", "date", "message"])
        if not file_exists:
            writer.writeheader()

        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            futures = {pool.submit(get_git_history_local, row["url"], row["full_name"]): row["full_name"] for row in repos}
            for future in tqdm(as_completed(futures), total=len(futures), unit="repo"):
                repo_name = futures[future]
                try:
                    rows = future.result()
                    if rows:
                        writer.writerows(rows)
                        handle.flush()
                except Exception as exc:
                    print(f"Error on {repo_name}: {exc}")

    if TEMP_DIR.exists():
        shutil.rmtree(TEMP_DIR, ignore_errors=True)

    print(f"Finished. Output: {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
