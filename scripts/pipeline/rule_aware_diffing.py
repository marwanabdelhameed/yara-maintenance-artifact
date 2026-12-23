import pandas as pd
import os
import shutil
import subprocess
import json
import plyara
import hashlib
from tqdm import tqdm
from concurrent.futures import ProcessPoolExecutor, as_completed

# --- CONFIGURATION ---
from pathlib import Path

_PKG = Path(__file__).resolve().parents[2]
_DATA = _PKG / "data" / "processed"
INPUT_CSV = str(_DATA / "yara_history_fast.csv")
OUTPUT_FILE = str(_DATA / "rules_dataset_evolution.jsonl")
TEMP_DIR = str(_PKG / "temp_dataset_clones")
PROCESSED_REPOS_FILE = str(_DATA / "processed_repos.txt")
MAX_WORKERS = 4


def get_processed_repos():
    """Repos finished in a previous run (resume checkpoint)."""
    if os.path.exists(PROCESSED_REPOS_FILE):
        with open(PROCESSED_REPOS_FILE, 'r') as f:
            return set(line.strip() for line in f)
    return set()


def mark_as_processed(repo_name):
    """Record repo as done."""
    with open(PROCESSED_REPOS_FILE, 'a') as f:
        f.write(f"{repo_name}\n")


def get_rule_hash(rule_dict):
    """SHA-256 of rule JSON without start_line/stop_line."""
    rule_copy = rule_dict.copy()

    # drop line numbers from hash
    rule_copy.pop("start_line", None)
    rule_copy.pop("stop_line", None)

    rule_str = json.dumps(rule_copy, sort_keys=True)
    return hashlib.sha256(rule_str.encode('utf-8')).hexdigest()


def process_repository(repo_name, history_df, worker_id):
    """Clone one repo and emit rule-level transitions."""
    repo_url = f"https://github.com/{repo_name}.git"
    # per-worker clone path
    repo_path = os.path.join(TEMP_DIR, f"{repo_name.replace('/', '_')}_{worker_id}")
    results = []

    # plyara per process
    parser = plyara.Plyara()

    try:
        # remove stale clone dir
        if os.path.exists(repo_path):
            shutil.rmtree(repo_path)

        # clone timeout 300s
        subprocess.run(["git", "clone", "--bare", repo_url, repo_path],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300)

        file_groups = history_df.groupby('file_path')

        # short label for tqdm
        short_name = repo_name.split('/')[-1][:15]

        
        with tqdm(total=len(history_df), desc=f"️ {short_name:<15}", position=worker_id, leave=False) as pbar:
            for file_path, file_history in file_groups:
                file_history = file_history.sort_values('date', ascending=True).reset_index(drop=True)
                parent_rules_dict = {}

                for index, row in file_history.iterrows():
                    sha = row['sha']
                    cmd_show = ["git", "-C", repo_path, "show", f"{sha}:{file_path}"]

                    try:
                        # git show timeout 30s
                        proc = subprocess.run(cmd_show, capture_output=True, text=True, errors='replace', timeout=30)

                        if proc.returncode == 0:
                            child_content = proc.stdout
                            parser.clear()
                            try:
                                parsed_rules = parser.parse_string(child_content)
                                child_rules_dict = {r.get('rule_name'): r for r in parsed_rules if 'rule_name' in r}
                            except Exception:
                                continue

                            if index > 0:
                                for rule_name, child_rule in child_rules_dict.items():
                                    if rule_name in parent_rules_dict:
                                        parent_rule = parent_rules_dict[rule_name]
                                        if get_rule_hash(child_rule) != get_rule_hash(parent_rule):
                                            results.append({
                                                "RepoName": repo_name,
                                                "RuleName": rule_name,
                                                "FilePath": file_path,
                                                "Timestamp": str(row['date']),
                                                
                                                "Author": str(row['author']) if 'author' in row and pd.notna(
                                                    row['author']) else "unknown",
                                                "Message": str(row['message']) if 'message' in row and pd.notna(
                                                    row['message']) else "",
                                                "CommitSha": sha,
                                                "Delta_Time_Seconds": (row['date'] - file_history.iloc[index - 1][
                                                    'date']).total_seconds(),
                                                "RawParent": parent_rule,
                                                "RawChild": child_rule
                                            })
                            parent_rules_dict = child_rules_dict

                    except subprocess.TimeoutExpired:
                        pass
                    except Exception:
                        pass
                    finally:
                        pbar.update(1)

    except subprocess.TimeoutExpired:
        pass
    except Exception:
        pass
    finally:
        if os.path.exists(repo_path):
            shutil.rmtree(repo_path, ignore_errors=True)

    return results


def main():
    if not os.path.exists(INPUT_CSV):
        print(f" Missing input: {INPUT_CSV}")
        return

    os.makedirs(TEMP_DIR, exist_ok=True)

    # load history csv
    df = pd.read_csv(INPUT_CSV, low_memory=False)
    df['date'] = pd.to_datetime(df['date'], utc=True, errors='coerce')
    df = df.dropna(subset=['date'])

    # resume
    processed_repos = get_processed_repos()

    # group by repo
    all_repo_groups = list(df.groupby('repo'))

    # skip finished repos
    repos_to_process = [(name, group) for name, group in all_repo_groups if name not in processed_repos]

    # largest repos first
    
    repos_to_process.sort(key=lambda x: len(x[1]), reverse=True)

    # clear terminal (tqdm)
    os.system('cls' if os.name == 'nt' else 'clear')

    print(f" Resume: {len(processed_repos)} repos already done.")
    print(f" Extracting {len(repos_to_process)} remaining repos...\n")

    # append mode for resume
    with open(OUTPUT_FILE, 'a', encoding='utf-8') as f_out:
        
        with ProcessPoolExecutor(max_workers=MAX_WORKERS) as executor:
            future_to_repo = {}

            # assign tqdm rows
            for i, (repo_name, group) in enumerate(repos_to_process):
                worker_id = (i % MAX_WORKERS) + 1
                future = executor.submit(process_repository, repo_name, group, worker_id)
                future_to_repo[future] = repo_name

            # global progress bar
            for future in tqdm(as_completed(future_to_repo), total=len(repos_to_process), position=0,
                               desc=" repos"):
                repo_name = future_to_repo[future]
                try:
                    results = future.result()

                    # write transitions
                    for res in results:
                        f_out.write(json.dumps(res) + "\n")

                    # flush
                    f_out.flush()

                    # checkpoint repo
                    mark_as_processed(repo_name)

                except Exception as e:
                    print(f"\n Error on {repo_name} : {e}")

    # remove temp clones
    shutil.rmtree(TEMP_DIR, ignore_errors=True)
    print(f"\n Done. Wrote {OUTPUT_FILE}")


if __name__ == "__main__":
    if shutil.which("git") is None:
        print(" git is not on PATH.")
    else:
        main()