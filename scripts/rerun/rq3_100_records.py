"""rq3_100_records: the RQ4 numbers at record AND commit grain, on the 100-commit sample.

The numbers here describe the 100-commit random sample instead of the 33-commit, 384-record
sample. rq3_100.py computes the commit grain with one primary label per commit; this script computes
the record grain the way rq3_grains.py does for the 33 commits, with rq3_grains.py's own functions,
so the two samples are measured identically.

Records: the rule revisions of the 100 commits in rule_revision_index_dedup.jsonl (6,909). Each record
carries its commit's labels as label instances: the primary intent (column H) plus the secondary intent
(column I) when present. Variants: coder B (100 commits), the 68 commits where the primaries of coder A
and coder B agree, and (with --labels) the adjudicated labels the paper reports.

Grains, as rq3_grains.py defines them:
  record grain        share of label instances; structural rate = records of the intent with X / records
                      of the intent.
  commit grain         mean, over the commits carrying the intent (primary or secondary), of each
                      commit's own local rate.
  commit, no largest   the same without the two commits with the most records.
Refactoring subtypes: rq3_grains.classify_refactoring on the parent and child rule text of
rules_dataset_evolution.jsonl, joined on (repo, rule, sha).

Reproduction check (runs first, exit 1 on failure): rq3_grains.py's own record-grain path, fed
rq2_intent_classification.jsonl, reproduces 259/258/105/18/3 = 643 label instances and the rates
of the reference values, M(Unknown) 86.7, M(Optimization) 0.4, RDA(Optimization) 0.8, Ns(FPS) 66.7, Ns(ME) 83.3.

Two inputs are too large to ship in this repository (see DATA.md): `data/processed/
rule_revision_index_dedup.jsonl` and `rules_metrics_deltas_fixed.jsonl`. Without them this script
cannot run; with them it reproduces `outputs/rerun/rq3-100-records-adjudicated.md/.json` exactly.

Usage (from the package root):
  python scripts/rerun/rq3_100_records.py
  python scripts/rerun/rq3_100_records.py --labels data/annotations/round2/adjudicated.xlsx --out-stem rq3-100-records-adjudicated
"""
from __future__ import annotations

import argparse
import json
import logging
import statistics
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rq3_grains as g  # noqa: E402
from human_kappa import row_id  # noqa: E402
from rq3_100 import INDEX_FILE, PACKAGE_ROOT, REPO_LABELS_FILE, paper_repo_labels, rg_lines, wilson  # noqa: E402

logger = logging.getLogger("rq3_100_records")
INTENTS = ["Malware Evolution", "Unknown", "Refactoring", "Optimization", "False Positive Suppression"]


def read_primary_secondary(xlsx: Path) -> dict[str, list[str]]:
    """sha -> [primary, secondary?] from the Commits sheet (columns H and I), sha from the keys sheet."""
    import openpyxl
    wb = openpyxl.load_workbook(xlsx, read_only=True)
    keys = {row_id(r[0]): str(r[1]) for r in wb["keys"].iter_rows(values_only=True)
            if len(r) > 1 and r[0] not in (None, "#") and r[1]}
    out: dict[str, list[str]] = {}
    for r in list(wb["Commits"].iter_rows(values_only=True))[1:]:
        if not r or r[0] in (None, "") or len(r) <= 7 or r[7] in (None, ""):
            continue
        labels = [str(r[7]).strip()]
        if len(r) > 8 and r[8] not in (None, "") and str(r[8]).strip() != labels[0]:
            labels.append(str(r[8]).strip())
        out[keys[row_id(r[0])]] = labels
    return out


def positive_control() -> list[str]:
    records = g.load_jsonl(g.INTENT_FILE)
    bad: list[str] = []
    try:
        g.verify_record_grain_control(records)
    except AssertionError as exc:
        bad.append(str(exc))
    want = {("Unknown", "M_changed"): 86.7, ("Optimization", "M_changed"): 0.4, ("Optimization", "RDA_changed"): 0.8,
            ("False Positive Suppression", "Ns_changed"): 66.7, ("Malware Evolution", "strings"): 83.3}
    for (intent, crit), pct in want.items():
        k, n = g.structural_rate_record_grain(records, intent, crit)
        if round(100 * k / n, 1) != pct:
            bad.append(f"{intent}.{crit}: {round(100 * k / n, 1)} != {pct}")
    return bad


def load_records(shas: set[str]) -> list[dict]:
    """Index rows of the 100 commits, reshaped to the field names rq3_grains.py reads."""
    out = []
    for line in rg_lines(shas, INDEX_FILE):
        r = json.loads(line)
        if r["commit_sha"] not in shas:
            continue
        out.append({"RepoName": r["repo"], "RuleName": r["rule_name"], "CommitSha": r["commit_sha"],
                    "Deltas": r.get("deltas") or {}, "AST_Node_Mutations": r.get("ast_node_mutations") or {},
                    "meta_deltas": r.get("meta_deltas") or {}, "change_type": r.get("change_type")})
    return out


def meta_changed_index(records: list[dict]) -> dict[tuple[str, str, str], bool]:
    fields = ("tags_added", "tags_removed", "meta_added", "meta_removed", "meta_modified")
    return {(r["RepoName"], r["RuleName"], r["CommitSha"]): any(r["meta_deltas"].get(f) for f in fields) for r in records}


def pct(k: float, n: int, nd: int = 1) -> float | None:
    return round(100 * k / n, nd) if n else None


def variant(labels: dict[str, list[str]], all_records: list[dict], repo_pop: dict[str, str],
            subtype_by_key: dict[tuple[str, str, str], str]) -> dict:
    recs = [dict(r, Maintenance_Intents=labels[r["CommitSha"]]) for r in all_records if r["CommitSha"] in labels]
    per_commit = Counter(r["CommitSha"] for r in recs)
    largest = [s for s, _ in sorted(per_commit.items(), key=lambda x: (-x[1], x[0]))[:2]]
    commits = set(labels)
    no_largest = commits - set(largest)
    meta = meta_changed_index(recs)

    inst = Counter(i for r in recs for i in r["Maintenance_Intents"])
    total = sum(inst.values())
    out: dict = {
        "n_commits": len(commits), "n_records": len(recs),
        "repos": len({r["RepoName"] for r in recs}),
        "label_instances": total,
        "records_multi_label": {"k": sum(1 for r in recs if len(r["Maintenance_Intents"]) > 1), "n": len(recs)},
        "records_per_commit": {"median": statistics.median(per_commit.values()), "max": max(per_commit.values())},
        "largest_commits": [{"sha": s[:8], "repo": next(r["RepoName"] for r in recs if r["CommitSha"] == s),
                             "records": per_commit[s], "labels": labels[s]} for s in largest],
        "records_by_population": dict(Counter(repo_pop[r["RepoName"]] for r in recs)),
        "record_share": {i: {"k": inst[i], "pct": pct(inst[i], total)} for i in INTENTS},
        "records_carrying": {i: sum(1 for r in recs if i in r["Maintenance_Intents"]) for i in INTENTS},
        "commits_carrying": {i: sum(1 for s in commits if i in labels[s]) for i in INTENTS},
        "rates": {},
    }
    out["records_multi_label"]["pct"] = pct(out["records_multi_label"]["k"], len(recs))
    out["records_in_largest_two"] = {"k": sum(per_commit[s] for s in largest), "n": len(recs),
                                     "pct": pct(sum(per_commit[s] for s in largest), len(recs))}
    crits = ["M_changed", "RDA_changed", "Ns_changed", "AndExpression", "IntLiteralExpression", "strings", "metadata"]
    for intent in INTENTS:
        for crit in crits:
            mc = meta if crit == "metadata" else None
            rk, rn = g.structural_rate_record_grain(recs, intent, crit, mc)
            ck, cn = g.structural_rate_commit_grain(recs, intent, crit, commits, mc)
            bk, bn = g.structural_rate_commit_grain(recs, intent, crit, no_largest, mc)
            out["rates"][f"{intent}.{crit}"] = {"record": pct(rk, rn), "record_k": rk, "record_n": rn,
                                                "commit": pct(ck, cn), "commit_n": cn,
                                                "commit_no_largest": pct(bk, bn), "commit_no_largest_n": bn}
    # Optimization records that also carry Refactoring, and their subtypes.
    opt = [r for r in recs if "Optimization" in r["Maintenance_Intents"]]
    out["optimization_records_with_refactoring"] = {
        "k": sum(1 for r in opt if "Refactoring" in r["Maintenance_Intents"]), "n": len(opt)}
    # Refactoring subtypes at record and commit grain (modal subtype per commit, rq3_grains.dominant).
    refac = [(r["RepoName"], r["RuleName"], r["CommitSha"]) for r in recs if "Refactoring" in r["Maintenance_Intents"]]
    rec_sub = Counter(subtype_by_key.get(k, "Unclassified") for k in refac)
    by_commit: dict[str, list[str]] = {}
    for k in refac:
        by_commit.setdefault(k[2], []).append(subtype_by_key.get(k, "Unclassified"))
    modal = {s: g.dominant(v) for s, v in by_commit.items()}
    modal_nl = {s: v for s, v in modal.items() if s not in largest}
    out["refactoring_subtypes"] = {
        "records": len(refac), "record": {k: {"k": v, "pct": pct(v, len(refac), 2)} for k, v in rec_sub.most_common()},
        "commits": len(modal), "commit_modal": {k: {"k": v, "pct": pct(v, len(modal), 1)} for k, v in Counter(modal.values()).most_common()},
        "commits_no_largest": len(modal_nl),
        "commit_no_largest_modal": {k: {"k": v, "pct": pct(v, len(modal_nl), 1)} for k, v in Counter(modal_nl.values()).most_common()},
        "per_commit": {s[:8]: {"records": len(v), "modal": modal[s], "subtypes": dict(Counter(v))} for s, v in by_commit.items()},
        "optimization_records_subtypes": dict(Counter(subtype_by_key.get((r["RepoName"], r["RuleName"], r["CommitSha"]), "not joined")
                                                      for r in opt if "Refactoring" in r["Maintenance_Intents"])),
    }
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=PACKAGE_ROOT)
    ap.add_argument("--labels", type=Path, default=None, help="a coder-format workbook to report as its own variant")
    ap.add_argument("--out-stem", default="rq3-100-records", help="outputs/rerun/<stem>.json/.md")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    root = args.root
    stem = args.out_stem

    bad = positive_control()
    if bad:
        print("REPRODUCTION CHECK FAILED:\n" + "\n".join(bad))
        return 1
    logger.info("reproduction check passed (rq3_grains record path reproduces the reported 33-commit record grain)")

    a = read_primary_secondary(root / "data/annotations/round2/coder-A.xlsx")
    b = read_primary_secondary(root / "data/annotations/round2/coder-B.xlsx")
    task = [json.loads(x) for x in (root / "data/annotations/round2/validation_task_100.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    shas = {t["commit_sha"] for t in task}
    extra = read_primary_secondary(args.labels) if args.labels else None
    if set(a) != shas or set(b) != shas or (extra is not None and set(extra) != shas):
        raise SystemExit("label sha sets differ from the 100")
    records = load_records(shas)
    touched = {t["commit_sha"]: t["rules_touched"] for t in task}
    got = Counter(r["CommitSha"] for r in records)
    if any(got[s] != touched[s] for s in shas):
        raise SystemExit("record join does not match rules_touched")
    pop = paper_repo_labels(REPO_LABELS_FILE)

    refac_keys = {(r["RepoName"], r["RuleName"], r["CommitSha"]) for r in records
                  if "Refactoring" in b[r["CommitSha"]] or (extra is not None and "Refactoring" in extra[r["CommitSha"]])}
    logger.info("joining %d Refactoring records against %s", len(refac_keys), g.EVOLUTION_FILE)
    entries = g.index_by_key(g.rg_prefilter({k[2] for k in refac_keys}, g.EVOLUTION_FILE), refac_keys)
    subtype_by_key = {k: g.classify_refactoring({"parent": e.get("RawParent", {}), "child": e.get("RawChild", {})})
                      for k, e in entries.items()}
    missing = len(refac_keys - set(entries))

    agreed = {s: b[s] for s in shas if a[s][0] == b[s][0]}
    result = {
        "positive_control": "PASS",
        "refactoring_join": {"records": len(refac_keys), "joined": len(entries), "missing": missing},
        "coder_B": variant(b, records, pop, subtype_by_key),
        "agreed_68": variant(agreed, records, pop, subtype_by_key),
        "commit_share_primary_wilson": {i: {"k": sum(1 for s in shas if b[s][0] == i),
                                            "wilson95": [round(x, 1) for x in wilson(sum(1 for s in shas if b[s][0] == i), 100)]}
                                        for i in INTENTS},
    }
    if extra is not None:
        result["labels_file"] = str(args.labels)
        result["adjudicated"] = variant(extra, records, pop, subtype_by_key)
        result["adjudicated_commit_share_primary_wilson"] = {
            i: {"k": sum(1 for s in shas if extra[s][0] == i),
                "wilson95": [round(x, 1) for x in wilson(sum(1 for s in shas if extra[s][0] == i), 100)]} for i in INTENTS}
    (root / f"outputs/rerun/{stem}.json").write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8", newline="\n")
    md = ["# RQ4 on the 100-commit sample, record and commit grain", "",
          "Generated by `scripts/rerun/rq3_100_records.py`. Reproduction check PASS: rq3_grains.py's record path "
          "reproduces 259/258/105/18/3 = 643 and the reference values 86.7/0.4/0.8/66.7/83.3 on the 33-commit sample.", "",
          "```json", json.dumps(result, indent=1), "```", ""]
    (root / f"outputs/rerun/{stem}.md").write_text("\n".join(md), encoding="utf-8", newline="\n")
    print(json.dumps(result, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
