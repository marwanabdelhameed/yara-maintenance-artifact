"""rq3_100: the RQ4 numbers on the 100-commit intent sample, at commit grain.

Two coders independently labeled 100 commits (data/annotations/round2/coder-A.xlsx,
coder-B.xlsx; codebook.md). Their 32 disagreements were adjudicated against the codebook
(data/annotations/round2/adjudicated.xlsx); the paper reports the adjudicated labels. This script
also reports coder B's own labels and the 68 commits where the two coders' primary labels agree, so
all three variants can be compared.

Reproduction check (runs first; exit 1 on any mismatch): the same commit-grain code path, fed the
33-commit sample shipped as data/processed/rq2_intent_classification.jsonl and
data/annotations/validation_gold.jsonl, must reproduce the commit-grain and commit-grain-no-bots
columns of outputs/rerun/rerun-rq3-grains.md and the paper's intent counts per repository group
(14/13/4/3/3 of 33; 13/7/2/1/3 of 24; 1/6/2/2/0 of 9) to the printed precision.

Definitions (commit grain, one primary label per commit, column H):
  intent share      commits carrying the label / commits in the variant, 95% Wilson interval.
  any-rate X        share of the label's commits in which at least one rule revision has X.
  mean local rate X mean over the label's commits of (revisions with X / revisions), as rq3_grains.py.
  X in: M_changed (Delta_M != 0), RDA_changed (Delta_RDA != 0), Ns_changed (Delta_Ns != 0, the
        rq3_grains "strings" criterion), strings_changed (change_type strings_only or
        strings_and_condition, or Ns changed), condition_changed (change_type condition_only or
        strings_and_condition), logic_changed (change_type not metadata_only), metadata_changed
        (any Meta_Deltas field non-empty), metadata_only (change_type metadata_only), AndExpression
        and IntLiteralExpression (AST mutation count non-zero).
  Revisions: rule_revision_index_dedup.jsonl rows with the commit's sha (6,909 for the 100 commits,
  equal to rules_touched in validation_task_100.jsonl). Rules added or removed: rule declarations
  present only on '+' or only on '-' lines of the commit's diff in data/annotations/round2/commits/.

Two inputs are too large to ship in this repository (see DATA.md): `data/processed/
rule_revision_index_dedup.jsonl` (rebuild with `python scripts/pipeline/build_dedup_index.py` once
`rules_metrics_deltas_fixed.jsonl` is downloaded) and `rules_metrics_deltas_fixed.jsonl` itself.
Without them this script cannot run; with them it reproduces `outputs/rerun/rerun-rq3-100-
adjudicated.md/.json` exactly.

Usage (from the package root):
  python scripts/rerun/rq3_100.py
  python scripts/rerun/rq3_100.py --labels data/annotations/round2/adjudicated.xlsx --out-stem rerun-rq3-100-adjudicated
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from human_kappa import read_labels  # noqa: E402

logger = logging.getLogger("rq3_100")

# Package-relative: scripts/rerun/rq3_100.py -> parents[2] is the package root.
PACKAGE_ROOT = Path(__file__).resolve().parents[2]
INTENT_FILE = PACKAGE_ROOT / "data" / "processed" / "rq2_intent_classification.jsonl"
GOLD_FILE = PACKAGE_ROOT / "data" / "annotations" / "validation_gold.jsonl"
META_DELTAS_FILE = PACKAGE_ROOT / "data" / "processed" / "rules_metrics_deltas_fixed.jsonl"
INDEX_FILE = PACKAGE_ROOT / "data" / "processed" / "rule_revision_index_dedup.jsonl"
REPO_LABELS_FILE = PACKAGE_ROOT / "data" / "manifests" / "repository_maintenance_labels.json"
BOT_COMMITS = {"c610fbb293219cb4329f737ed8f45f5a5230d4be", "35c3554fe1be67112fa16518a3115f6226072806"}
INTENTS = ["Malware Evolution", "Unknown", "Refactoring", "Optimization", "False Positive Suppression"]
CRITERIA = ["M_changed", "RDA_changed", "Ns_changed", "strings_changed", "condition_changed",
            "logic_changed", "metadata_changed", "metadata_only", "AndExpression", "IntLiteralExpression",
            "Ns_increased", "Ns_decreased"]
RULE_DECL = re.compile(r"^([+-])\s*(?:(?:private|global)\s+)*rule\s+([A-Za-z0-9_]+)")

# outputs/rerun/rerun-rq3-grains.md, commit and commit-no-bots columns (printed precision 0.1).
PC_SHARES = {"Refactoring": 10.8, "Optimization": 8.1, "Unknown": 35.1, "Malware Evolution": 37.8,
             "False Positive Suppression": 8.1}
PC_RATES = {("Unknown", "M_changed"): (7.7, 0.0), ("Unknown", "AndExpression"): (6.5, 0.0),
            ("Unknown", "IntLiteralExpression"): (6.5, 0.0), ("Optimization", "M_changed"): (5.6, 8.3),
            ("Optimization", "RDA_changed"): (11.1, 16.7), ("False Positive Suppression", "Ns_changed"): (66.7, 66.7),
            ("False Positive Suppression", "M_changed"): (33.3, 33.3), ("Malware Evolution", "Ns_changed"): (78.6, 78.6),
            ("Malware Evolution", "metadata_changed"): (57.1, 57.1)}
PC_TABLE = {"all": {"Malware Evolution": 14, "Unknown": 13, "Refactoring": 4, "Optimization": 3, "False Positive Suppression": 3},
            "other": {"Malware Evolution": 13, "Unknown": 7, "Refactoring": 2, "Optimization": 1, "False Positive Suppression": 3},
            "bulk": {"Malware Evolution": 1, "Unknown": 6, "Refactoring": 2, "Optimization": 2, "False Positive Suppression": 0}}


def load_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def rg_lines(patterns: set[str], target: Path) -> list[str]:
    """Lines of `target` containing any pattern (ripgrep fixed strings, pattern file)."""
    rg = shutil.which("rg")
    if rg is None:
        raise SystemExit("rg not on PATH")
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(sorted(patterns)) + "\n")
        pat = fh.name
    res = subprocess.run([rg, "-F", "-f", pat, str(target)], capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    Path(pat).unlink()
    if res.returncode not in (0, 1):
        raise SystemExit(f"rg failed on {target}: {res.stderr[:300]}")
    return [line for line in res.stdout.splitlines() if line.strip()]


def features(deltas: dict, ast: dict, meta: dict | None, change_type: str | None) -> dict[str, bool]:
    """One rule revision's structural indicators, from either record format."""
    dn, dm, drda = deltas.get("Delta_Ns", 0) or 0, deltas.get("Delta_M", 0) or 0, deltas.get("Delta_RDA", 0) or 0
    ct = change_type or ""
    meta_changed = bool(meta) and any(meta.get(k) for k in
                                      ("tags_added", "tags_removed", "meta_added", "meta_removed", "meta_modified"))
    return {
        "M_changed": dm != 0, "RDA_changed": drda != 0, "Ns_changed": dn != 0,
        "Ns_increased": dn > 0, "Ns_decreased": dn < 0,
        "strings_changed": ct in ("strings_only", "strings_and_condition") or dn != 0,
        "condition_changed": ct in ("condition_only", "strings_and_condition"),
        "logic_changed": bool(ct) and ct != "metadata_only",
        "metadata_changed": meta_changed, "metadata_only": ct == "metadata_only",
        "AndExpression": (ast or {}).get("AndExpression", 0) != 0,
        "IntLiteralExpression": (ast or {}).get("IntLiteralExpression", 0) != 0,
    }


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, 100 * (centre - half)), min(100.0, 100 * (centre + half)))


def commit_rates(revs_by_commit: dict[str, list[dict]], commits: list[str], crit: str) -> dict:
    """Any-rate and mean local rate of `crit` over `commits` (the same path for 33 and 100)."""
    n = len(commits)
    if n == 0:
        return {"n": 0, "any_k": 0, "any_pct": None, "mean_local_pct": None}
    any_k, local = 0, 0.0
    for sha in commits:
        revs = revs_by_commit.get(sha, [])
        hits = sum(1 for r in revs if r[crit])
        any_k += hits > 0
        local += hits / len(revs) if revs else 0.0
    lo, hi = wilson(any_k, n)
    return {"n": n, "any_k": any_k, "any_pct": round(100 * any_k / n, 1), "mean_local_pct": round(100 * local / n, 1),
            "any_wilson95": [round(lo, 1), round(hi, 1)]}


def positive_control() -> list[str]:
    """Feed the 33-commit sample through commit_rates; return mismatches (empty = pass)."""
    records = load_jsonl(INTENT_FILE)
    gold = {g["commit_sha"]: sorted(g["intents"]) for g in load_jsonl(GOLD_FILE)}
    keys = {(r["RepoName"], r["RuleName"], r["CommitSha"]) for r in records}
    meta_by_key: dict = {}
    for line in rg_lines(set(gold), META_DELTAS_FILE):
        e = json.loads(line)
        k = (e.get("RepoName"), e.get("RuleName"), e.get("CommitSha"))
        if k in keys:
            meta_by_key[k] = e.get("Meta_Deltas", {})
    revs: dict[str, list[dict]] = {}
    repo_of: dict[str, str] = {}
    for r in records:
        k = (r["RepoName"], r["RuleName"], r["CommitSha"])
        # rq2 records carry no change_type; only the criteria rq3_grains checked are compared below.
        revs.setdefault(r["CommitSha"], []).append(features(r["Deltas"], r.get("AST_Node_Mutations", {}),
                                                            meta_by_key.get(k), None))
        repo_of[r["CommitSha"]] = r["RepoName"]
    bulk_repos = {"roadwy/DefenderYara", "HydraDragonAntivirus/HydraDragonPlatform"}
    bad: list[str] = []
    if len(gold) != 33 or set(gold) != set(revs):
        bad.append(f"gold/data commit sets differ: {len(gold)} vs {len(revs)}")
    for scope, shas in (("commit", list(gold)), ("nobots", [s for s in gold if s not in BOT_COMMITS])):
        inst = Counter(i for s in shas for i in gold[s])
        total = sum(inst.values())
        if scope == "commit":
            for intent, want in PC_SHARES.items():
                got = round(100 * inst[intent] / total, 1)
                if got != want:
                    bad.append(f"share {intent}: {got} != {want}")
        for (intent, crit), wants in PC_RATES.items():
            carrying = [s for s in shas if intent in gold[s]]
            got = commit_rates(revs, carrying, crit)["mean_local_pct"]
            want = wants[0] if scope == "commit" else wants[1]
            if got != want:
                bad.append(f"{scope} rate {intent}.{crit}: {got} != {want}")
    groups = {"all": list(gold), "other": [s for s in gold if repo_of[s] not in bulk_repos],
              "bulk": [s for s in gold if repo_of[s] in bulk_repos]}
    if (len(groups["other"]), len(groups["bulk"])) != (24, 9):
        bad.append(f"other/bulk split {len(groups['other'])}/{len(groups['bulk'])} != 24/9")
    for g, shas in groups.items():
        for intent, want in PC_TABLE[g].items():
            got = sum(1 for s in shas if intent in gold[s])
            if got != want:
                bad.append(f"table {g} {intent}: {got} != {want}")
    return bad


def frame_excluded(frame_repos: set[str]) -> int:
    """Commits of the first labeling round that sit inside the frame and were ineligible for the draw.

    sample_commits.py drops them from each repository before the draw, so the eligible frame is
    frame_commits minus this count. Membership is read from rule_revision_index_dedup.jsonl, the
    index sample_commits.py built the frame from.
    """
    gold = {g["commit_sha"] for g in load_jsonl(GOLD_FILE)}
    inside = set()
    for line in rg_lines(gold, INDEX_FILE):
        r = json.loads(line)
        if r["commit_sha"] in gold and r["repo"] in frame_repos:
            inside.add(r["commit_sha"])
    return len(inside)


def diff_rule_changes(diff_dir: Path) -> dict[str, dict]:
    """sha -> rules added / removed, from rule declarations on '+' / '-' lines of the commit diff."""
    out: dict[str, dict] = {}
    for f in sorted(diff_dir.glob("*.diff")):
        text = f.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"commit ([0-9a-f]{40})", text)
        if not m:
            continue
        plus, minus = set(), set()
        for line in text.splitlines():
            d = RULE_DECL.match(line)
            if d:
                (plus if d.group(1) == "+" else minus).add(d.group(2))
        out[m.group(1)] = {"rules_added": len(plus - minus), "rules_removed": len(minus - plus),
                           "truncated": "truncat" in text.lower()}
    return out


def paper_repo_labels(labels_file: Path) -> dict[str, str]:
    """Repository -> the paper's population label (data/manifests/repository_maintenance_labels.json)."""
    entries = json.loads(labels_file.read_text(encoding="utf-8"))
    return {e["repo"]: e["label"] for e in entries}


def population_counts(labels: dict[str, str], repo_of: dict[str, str], pop: dict[str, str]) -> dict:
    """Intent counts per paper population."""
    groups: dict[str, list[str]] = {"all": list(labels)}
    for sha in labels:
        groups.setdefault(pop.get(repo_of[sha], "unlabeled"), []).append(sha)
    return {g: {"n": len(shas), **{i: sum(1 for s in shas if labels[s] == i) for i in INTENTS}}
            for g, shas in groups.items()}


def label_table(labels: dict[str, str], revs: dict[str, list[dict]], rulechg: dict[str, dict]) -> dict:
    n = len(labels)
    out: dict = {"n": n, "intents": {}}
    for intent in INTENTS:
        commits = [s for s, l in labels.items() if l == intent]
        lo, hi = wilson(len(commits), n)
        row = {"k": len(commits), "pct": round(100 * len(commits) / n, 1) if n else None,
               "wilson95": [round(lo, 1), round(hi, 1)], "rates": {}}
        for crit in CRITERIA:
            row["rates"][crit] = commit_rates(revs, commits, crit)
        k_rule_add = sum(1 for s in commits if rulechg.get(s, {}).get("rules_added", 0) > 0)
        k_rule_rm = sum(1 for s in commits if rulechg.get(s, {}).get("rules_removed", 0) > 0)
        row["rules_added_any"] = {"k": k_rule_add, "n": len(commits)}
        row["rules_removed_any"] = {"k": k_rule_rm, "n": len(commits)}

        def share(pred) -> dict:
            k = sum(1 for s in commits if pred(s))
            lo2, hi2 = wilson(k, len(commits))
            return {"k": k, "n": len(commits), "pct": round(100 * k / len(commits), 1) if commits else None,
                    "wilson95": [round(lo2, 1), round(hi2, 1)] if commits else None}

        def anyrev(s: str, crit: str) -> bool:
            return any(r[crit] for r in revs.get(s, []))

        logic = lambda s: anyrev(s, "M_changed") or anyrev(s, "strings_changed")  # noqa: E731
        align = {
            "Refactoring": ("changed detection logic (M changed or strings changed)", logic),
            "Unknown": ("changed detection logic (M changed or strings changed)", logic),
            "Malware Evolution": ("added strings (Ns increased) or added rules",
                                  lambda s: anyrev(s, "Ns_increased") or rulechg.get(s, {}).get("rules_added", 0) > 0),
            "False Positive Suppression": ("removed strings or rules (Ns decreased or a rule removed) or changed the condition",
                                           lambda s: anyrev(s, "Ns_decreased") or anyrev(s, "condition_changed")
                                           or rulechg.get(s, {}).get("rules_removed", 0) > 0),
        }
        if intent in align:
            desc, pred = align[intent]
            row["alignment"] = {"criterion": desc, **share(pred)}
        row["logic_changed_any"] = share(lambda s: anyrev(s, "logic_changed"))
        row["metadata_only_all_revisions"] = share(lambda s: bool(revs.get(s)) and all(r["metadata_only"] for r in revs[s]))
        out["intents"][intent] = row
    return out


def fmt_variant(name: str, t: dict) -> list[str]:
    lines = [f"### {name} (n = {t['n']} commits)", "",
             "| intent | commits | % | 95% Wilson |", "|---|---:|---:|---|"]
    for intent in INTENTS:
        r = t["intents"][intent]
        lines.append(f"| {intent} | {r['k']} of {t['n']} | {r['pct']} | {r['wilson95'][0]} to {r['wilson95'][1]} |")
    lines += ["", "Structural rates per label: any-rate (commits with at least one revision showing X, "
              "k of the label's commits) and mean local rate (rq3_grains definition).", "",
              "| intent | " + " | ".join(CRITERIA) + " |", "|---|" + "---:|" * len(CRITERIA)]
    for intent in INTENTS:
        r = t["intents"][intent]
        cells = []
        for c in CRITERIA:
            x = r["rates"][c]
            cells.append("n/a" if x["n"] == 0 else f"{x['any_k']}/{x['n']} = {x['any_pct']}; local {x['mean_local_pct']}")
        lines.append(f"| {intent} | " + " | ".join(cells) + " |")
    lines += ["", "Alignment (commit any-rate):", ""]
    for intent in INTENTS:
        r = t["intents"][intent]
        if "alignment" in r:
            a = r["alignment"]
            lines.append(f"- {intent}: {a['criterion']}: {a['k']} of {a['n']} {intent} commits"
                         + (f" = {a['pct']}%" if a["pct"] is not None else ""))
        lines.append(f"- {intent}: rules added in {r['rules_added_any']['k']} of {r['rules_added_any']['n']}, "
                     f"rules removed in {r['rules_removed_any']['k']} of {r['rules_removed_any']['n']}; "
                     f"any detection-logic revision in {r['logic_changed_any']['k']}; "
                     f"only metadata-only revisions in {r['metadata_only_all_revisions']['k']}")
    lines += ["", "Intent counts by the paper's population label (data/manifests/repository_maintenance_labels.json):", "",
              "| population | n | " + " | ".join(INTENTS) + " |", "|---|---:|" + "---:|" * len(INTENTS)]
    for g, c in t["populations"].items():
        lines.append(f"| {g} | {c['n']} | " + " | ".join(
            f"{c[i]} ({100 * c[i] / c['n']:.1f}%)" if c["n"] else "0" for i in INTENTS) + " |")
    lines.append("")
    return lines


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=PACKAGE_ROOT)
    ap.add_argument("--labels", type=Path, default=None, help="a coder-format workbook to report as its own variant")
    ap.add_argument("--out-stem", default="rerun-rq3-100", help="outputs/rerun/<stem>.md/.json")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    root = args.root
    stem = args.out_stem

    bad = positive_control()
    if bad:
        print("REPRODUCTION CHECK FAILED:")
        print("\n".join(bad))
        return 1
    logger.info("reproduction check passed (33-commit sample reproduces rerun-rq3-grains.md and the paper's intent counts per repository group)")

    task = load_jsonl(root / "data/annotations/round2/validation_task_100.jsonl")
    frame = json.loads((root / "data/annotations/round2/validation_task_100.frame.json").read_text(encoding="utf-8"))
    shas = {t["commit_sha"] for t in task}
    a = read_labels(root / "data/annotations/round2/coder-A.xlsx")
    b = read_labels(root / "data/annotations/round2/coder-B.xlsx")
    if set(a) != shas or set(b) != shas:
        raise SystemExit(f"label sha sets differ from the 100: A {len(set(a) & shas)}, B {len(set(b) & shas)}")
    extra = read_labels(args.labels) if args.labels else None
    if extra is not None and set(extra) != shas:
        raise SystemExit(f"{args.labels.name}: sha set differs from the 100 ({len(set(extra) & shas)} shared)")
    unknown_labels = (set(a.values()) | set(b.values()) | set((extra or {}).values())) - set(INTENTS)
    if unknown_labels:
        raise SystemExit(f"unexpected labels {unknown_labels}")

    revs: dict[str, list[dict]] = {}
    for line in rg_lines(shas, INDEX_FILE):
        r = json.loads(line)
        if r["commit_sha"] in shas:
            revs.setdefault(r["commit_sha"], []).append(
                features(r.get("deltas", {}), r.get("ast_node_mutations", {}), r.get("meta_deltas"), r.get("change_type")))
    touched = {t["commit_sha"]: t["rules_touched"] for t in task}
    short = {s[:8]: (len(revs.get(s, [])), touched[s]) for s in shas if len(revs.get(s, [])) != touched[s]}
    if short:
        raise SystemExit(f"revision join does not match rules_touched: {short}")
    rulechg = diff_rule_changes(root / "data/annotations/round2/commits")
    if set(rulechg) != shas:
        raise SystemExit(f"diffs cover {len(set(rulechg) & shas)} of 100 commits")

    agreed = {s: b[s] for s in shas if a[s] == b[s]}
    repo_of = {t["commit_sha"]: t["repo"] for t in task}
    pop = paper_repo_labels(REPO_LABELS_FILE)
    missing_pop = sorted({repo_of[s] for s in shas} - set(pop))
    if missing_pop:
        raise SystemExit(f"repositories without a paper population label: {missing_pop}")
    obs = len(agreed) / len(shas)
    result = {
        "sample": {"n": len(shas), "frame_repos": frame["frame_repos"], "frame_commits": frame["frame_commits"],
                   "frame_commits_eligible": frame["frame_commits"] - frame_excluded(set(frame["frame_per_repo"])),
                   "cap": frame["cap"], "seed": frame["seed"], "repos_in_sample": len(frame["per_repo"]),
                   "revisions": sum(len(v) for v in revs.values()),
                   "revisions_per_commit": {"median": statistics.median(len(revs.get(s, [])) for s in shas),
                                            "max": max(len(revs.get(s, [])) for s in shas),
                                            "min": min(len(revs.get(s, [])) for s in shas)},
                   "truncated_diffs": sorted(s[:8] for s, v in rulechg.items() if v["truncated"])},
        "agreement": {"n": len(shas), "agreed": len(agreed), "observed": round(obs, 3)},
        "coder_B": {**label_table(b, revs, rulechg), "populations": population_counts(b, repo_of, pop)},
        "agreed_68": {**label_table(agreed, revs, rulechg), "populations": population_counts(agreed, repo_of, pop)},
        "repo_population": {r: pop[r] for r in sorted({repo_of[s] for s in shas})},
        "coder_A_counts": dict(Counter(a.values())),
        "positive_control": "PASS",
    }
    if extra is not None:
        result["labels_file"] = str(args.labels)
        result["adjudicated"] = {**label_table(extra, revs, rulechg), "populations": population_counts(extra, repo_of, pop)}
    (root / f"outputs/rerun/{stem}.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8", newline="\n")

    md = ["# RQ4 on the 100-commit intent sample (commit grain)", "",
          "Generated by `scripts/rerun/rq3_100.py`. Labels: "
          "data/annotations/round2/coder-{A,B}.xlsx, column H. Revisions: "
          "rule_revision_index_dedup.jsonl rows of the 100 shas "
          f"({result['sample']['revisions']:,} revisions, equal to rules_touched). Rule additions and removals: "
          "rule declarations on +/- lines of data/annotations/round2/commits/*.diff.", "",
          "Reproduction check: PASS. The same commit_rates path fed the 33-commit sample reproduces every "
          "commit-grain and commit-grain-no-bots value of outputs/rerun/rerun-rq3-grains.md checked "
          "(shares 10.8/8.1/35.1/37.8/8.1 of 37 label instances; Unknown M 7.7/0.0, AndExpression and "
          "IntLiteralExpression 6.5/0.0; Optimization M 5.6/8.3, RDA 11.1/16.7; FPS Ns 66.7, M 33.3; "
          "Malware Evolution strings 78.6, metadata 57.1) and the paper's intent counts per repository group "
          "(14/13/4/3/3 of 33; 13/7/2/1/3 of 24; 1/6/2/2/0 of 9).", "",
          f"Sample: {len(shas)} commits from {result['sample']['repos_in_sample']} hand-maintained repositories "
          f"(frame {frame['frame_commits']:,} rule-touching commits in {frame['frame_repos']} repositories, at most "
          f"{frame['cap']} per repository, seed {frame['seed']}, the 33 commits of the earlier round excluded; "
          f"eligible frame {result['sample']['frame_commits_eligible']:,} commits). Revisions per commit: median "
          f"{result['sample']['revisions_per_commit']['median']}, max {result['sample']['revisions_per_commit']['max']}, "
          f"min {result['sample']['revisions_per_commit']['min']}.", "",
          f"Agreement: {len(agreed)} of {len(shas)} commits agree (observed {obs:.3f}); kappa 0.525, PABAK 0.360 "
          "(human_kappa.py). " + ("The 32 disagreements were adjudicated against the codebook; the adjudicated "
                                  "variant below carries the adjudicated labels." if extra is not None
                                  else "Adjudication not run: the two coder variants below are reported without it."), "",
          f"Coder A label counts: {dict(Counter(a.values()))}.", ""]
    if extra is not None:
        md += [f"Adjudicated labels: {args.labels.name} (68 agreed commits keep their label; the 32 disagreements "
               "take the adjudicated resolution).", ""]
        md += fmt_variant("Variant 0: adjudicated labels", result["adjudicated"])
    md += fmt_variant("Variant 1: coder B labels", result["coder_B"])
    md += fmt_variant("Variant 2: the commits where coder A and coder B agree", result["agreed_68"])
    if result["sample"]["truncated_diffs"]:
        md.append(f"Truncated diffs (rule additions may be undercounted): {result['sample']['truncated_diffs']}.")
    (root / f"outputs/rerun/{stem}.md").write_text("\n".join(md) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(md))
    return 0


if __name__ == "__main__":
    sys.exit(main())
