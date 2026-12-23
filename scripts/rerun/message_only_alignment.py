"""How much of the intent-to-change correspondence holds when the label cannot depend on the diff.

V0 recomputes the adjudicated labels on all 100 commits (52/56 and 10/13 must reproduce). V1 looks
inside subsets whose messages state an intent. V2 uses labels made without the diff and also counts
the commits with another label that add strings or rules (13 of 44).
The output keys v0, v1 and v2 hold these three parts. v3 is the label set in message_rule_labels.py.
M-api is arm M sent with --via api.

Usage (paths under M = outputs/rerun/message_only_labels):
  python scripts/rerun/message_only_alignment.py --round2 data/annotations/round2 \
      --index data/processed/rule_revision_index_dedup.jsonl \
      --repository-labels data/manifests/repository_maintenance_labels.json \
      --sidecar data/processed/change_type_v2.jsonl --reference-change-type M/change_type_reference.json \
      --messages M/messages.json --gemini-dir M --out-dir M
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
logger = logging.getLogger("message_only_alignment")

ME, FPS, OPT, REF, UNK = ("Malware Evolution", "False Positive Suppression", "Optimization", "Refactoring", "Unknown")
STRICT_ROWS = [9, 37, 58]
LENIENT_27 = [1, 2, 3, 9, 10, 30, 31, 33, 35, 36, 37, 39, 40, *range(53, 59), *range(66, 71), 76, 85, 99]
LENIENT_30 = sorted({*LENIENT_27, 74, 80, 82})
ALPHA = 0.05  # two-sided level of the Fisher test
EXPECT_V0 = {ME: (52, 56), FPS: (10, 13), UNK: (0, 10), REF: (1, 13)}


def wilson(k: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    """Wilson 1927 score interval in percent (the same formula as rq3_100.wilson)."""
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, 100 * (centre - half)), min(100.0, 100 * (centre + half)))


def fisher_p(k1: int, n1: int, k2: int, n2: int) -> float | None:
    """Two-sided Fisher exact p of subset (k1 of n1) against complement (k2 of n2)."""
    if n1 == 0 or n2 == 0:
        return None
    from scipy.stats import fisher_exact
    return float(fisher_exact([[k1, n1 - k1], [k2, n2 - k2]], alternative="two-sided")[1])


def cell(k: int, n: int) -> dict:
    lo, hi = wilson(k, n)
    return {"k": k, "n": n, "pct": round(100 * k / n, 1) if n else None,
            "wilson95": [round(lo, 1), round(hi, 1)] if n else None}


def fmt(c: dict) -> str:
    if not c["n"]:
        return "n/a (0 commits)"
    return f"{c['k']}/{c['n']} = {c['pct']}% [{c['wilson95'][0]}, {c['wilson95'][1]}]"


def compare(sub: dict, rest: dict) -> dict:
    """Subset against its complement: both cells, Fisher p, and the verdict word of the design's rule."""
    p = fisher_p(sub["k"], sub["n"], rest["k"], rest["n"])
    lower = sub["n"] > 0 and rest["n"] > 0 and sub["k"] / sub["n"] < rest["k"] / rest["n"]
    if p is None:
        verdict = "not testable"
    elif lower and p < ALPHA:
        verdict = "lower and significant: downgrade"
    else:
        verdict = "similar or higher: stands"
    return {"subset": sub, "rest": rest, "fisher_p": None if p is None else round(p, 4), "verdict": verdict}


def self_test() -> int:
    lo, hi = wilson(3, 3)
    assert round(lo, 1) == 43.9 and hi == 100.0, (lo, hi)  # the interval for 3 of 3
    from scipy.stats import binomtest
    for k, n in ((52, 56), (10, 13), (24, 24), (0, 10)):  # an independent witness of the Wilson formula
        ref = binomtest(k, n).proportion_ci(confidence_level=0.95, method="wilson")
        got = wilson(k, n)
        assert abs(got[0] - 100 * ref.low) < 1e-3 and abs(got[1] - 100 * ref.high) < 1e-3, (k, n, got, ref)
    assert fisher_p(0, 0, 3, 4) is None
    c = compare(cell(2, 10), cell(9, 10))
    assert c["verdict"] == "lower and significant: downgrade" and c["fisher_p"] < ALPHA, c
    assert compare(cell(9, 10), cell(8, 10))["verdict"] == "similar or higher: stands"
    assert len(LENIENT_27) == 27 and len(LENIENT_30) == 30 and len(set(LENIENT_27)) == 27
    print("message_only_alignment self-test: ok")
    return 0


# ---------------------------------------------------------------- data loading

def load_context(args: argparse.Namespace) -> dict:
    sys.path.insert(0, str(HERE))
    sys.path.insert(0, str(args.v3_dir))
    import rq3_100 as rq  # noqa: E402
    import human_kappa as hk  # noqa: E402
    import message_rule_labels as v3mod  # noqa: E402
    import openpyxl  # noqa: E402

    rq.INDEX_FILE = args.index
    r2 = args.round2
    task = rq.load_jsonl(r2 / "validation_task_100.jsonl")
    shas = {t["commit_sha"] for t in task}
    repo_of = {t["commit_sha"]: t["repo"] for t in task}
    adj = hk.read_labels(r2 / "adjudicated.xlsx")
    if set(adj) != shas:
        raise SystemExit("adjudicated.xlsx and validation_task_100.jsonl hold different commits")
    wb = openpyxl.load_workbook(r2 / "adjudicated.xlsx", read_only=True)
    sha_of = {int(hk.row_id(r[0])): str(r[1]) for r in wb["keys"].iter_rows(values_only=True)
              if len(r) > 1 and r[0] not in (None, "#") and r[1]}
    msgs = {m["row"]: m for m in json.loads(args.messages.read_text(encoding="utf-8"))}
    raw = [json.loads(line) for line in rq.rg_lines(shas, args.index)]
    raw = [r for r in raw if r["commit_sha"] in shas]
    ct, ct_note = resolve_change_type(rq, raw, shas, args)
    revs: dict[str, list[dict]] = {}
    for rec in raw:
        revs.setdefault(rec["commit_sha"], []).append(
            rq.features(rec.get("deltas", {}), rec.get("ast_node_mutations", {}), rec.get("meta_deltas"), ct.get(rec["revision_id"])))
    touched = {t["commit_sha"]: t["rules_touched"] for t in task}
    bad = {s[:8]: (len(revs.get(s, [])), touched[s]) for s in shas if len(revs.get(s, [])) != touched[s]}
    if bad:
        raise SystemExit(f"revision join differs from rules_touched: {bad}")
    rulechg = rq.diff_rule_changes(r2 / "commits")
    if set(rulechg) != shas:
        raise SystemExit(f"diffs cover {len(set(rulechg) & shas)} of 100 commits")
    pop = rq.paper_repo_labels(args.repository_labels)
    population = {s: pop[repo_of[s]] for s in shas}
    v3 = {sha_of[n]: v[0] for n, v in v3mod.V3.items()}
    return {"change_type_note": ct_note, "rq": rq, "hk": hk, "V3": v3mod.V3, "sha_of": sha_of, "msgs": msgs, "adj": adj, "revs": revs,
            "rulechg": rulechg, "population": population, "v3": v3, "repo_of": repo_of, "shas": sorted(shas),
            "revisions": sum(len(v) for v in revs.values())}


def resolve_change_type(rq, raw: list[dict], shas: set[str], args: argparse.Namespace) -> tuple[dict[str, str], dict]:
    """revision_id -> change_type for the 100 commits' revisions.

    rq3_100.py read `change_type` from the first index build; the current index has no such field (the
    FPS control failed on it), so the value comes from the sidecar change_type_v1 or change_type_v2 only if it
    equals the earlier copy's value on every revision (`--reference-change-type`), else from the earlier copy.
    """
    ref = json.loads(args.reference_change_type.read_text(encoding="utf-8"))
    ids = {r["revision_id"] for r in raw}
    if ids != set(ref):
        raise SystemExit(f"reference change_type covers {len(set(ref) & ids)} of {len(ids)} revisions")
    side: dict[str, dict] = {}
    for line in rq.rg_lines(shas, args.sidecar):
        r = json.loads(line)
        if r["revision_id"] in ids:
            side[r["revision_id"]] = r
    note = {"revisions": len(ids), "sidecar_rows_found": len(side)}
    chosen = None
    for field in ("change_type_v2", "change_type_v1"):
        agree = sum(1 for i in ids if side.get(i, {}).get(field) == ref[i])
        note[f"{field}_equals_reference"] = f"{agree}/{len(ids)}"
        if agree == len(ids) and chosen is None:
            chosen = field
    note["used"] = chosen or "reference (first index build)"
    values = {i: side[i][chosen] for i in ids} if chosen else dict(ref)
    return values, note


def check_v3_rows(ctx: dict) -> tuple[list[str], int]:
    """The row numbers of the V3 dictionary must name the commits whose messages its evidence quotes.

    Returns (rows whose first quoted evidence is absent from the message, rows with a quote). A wrong row mapping
    breaks nearly every quote; a quote that joins lines with ' / ' or elides with '...' breaks a few, so the
    quote is split at those joiners and each piece must occur in the message.
    """
    bad: list[str] = []
    checked = 0
    for n, (_p, _s, _rule, ev) in ctx["V3"].items():
        if '"' not in ev:
            continue
        checked += 1
        text = " ".join(ctx["msgs"][n]["message"].lower().split())
        pieces = [p.strip(" .") for p in re.split(r"\s*(?:/|\.\.\.|\|)\s*", " ".join(ev.split('"')[1].lower().split()))]
        missing = [p for p in pieces if len(p) >= 4 and p not in text]
        if missing:
            bad.append(f"row {n}: {missing[0][:50]!r} not in the message")
    return bad, checked


class Aligner:
    """Per-commit alignment flag under a label, through rq3_100.label_table (the same code as the paper's 52 of 56)."""

    def __init__(self, ctx: dict) -> None:
        self.ctx = ctx
        self.cache: dict[tuple[str, str], bool | None] = {}

    def __call__(self, sha: str, label: str) -> bool | None:
        key = (sha, label)
        if key not in self.cache:
            t = self.ctx["rq"].label_table({sha: label}, self.ctx["revs"], self.ctx["rulechg"])
            a = t["intents"][label].get("alignment")
            self.cache[key] = None if a is None else a["k"] == 1
        return self.cache[key]


def rate(al: Aligner, labels: dict[str, str], label: str, shas: list[str] | None = None) -> dict:
    pool = [s for s in (shas if shas is not None else labels) if s in labels and labels[s] == label]
    return cell(sum(1 for s in pool if al(s, label)), len(pool))


# ---------------------------------------------------------------- the three variants

def v0(ctx: dict, al: Aligner) -> dict:
    out = {lab: rate(al, ctx["adj"], lab) for lab in (ME, FPS, REF, UNK)}
    mism = {lab: (out[lab]["k"], out[lab]["n"], EXPECT_V0[lab]) for lab in EXPECT_V0 if (out[lab]["k"], out[lab]["n"]) != EXPECT_V0[lab]}
    return {"cells": out, "mismatches": mism, "pass": not mism}


def v1(ctx: dict, al: Aligner) -> dict:
    sha_of, adj = ctx["sha_of"], ctx["adj"]
    defs = {
        "(i) v3 label other than Unknown": [s for s in ctx["shas"] if ctx["v3"][s] != UNK],
        "(ii) 27-row lenient list": [sha_of[n] for n in LENIENT_27],
        "(ii-30) 30-row lenient list": [sha_of[n] for n in LENIENT_30],
        "(iii) strict step-1 keywords": [sha_of[n] for n in STRICT_ROWS],
    }
    out = {}
    for name, subset in defs.items():
        sub = set(subset)
        comp = [s for s in ctx["shas"] if s not in sub]
        per = {}
        for lab in (ME, FPS, REF):
            per[lab] = compare(rate(al, adj, lab, sorted(sub)), rate(al, adj, lab, comp))
        out[name] = {"n_subset": len(sub), "adjudicated_label_counts": {lab: sum(1 for s in sub if adj[s] == lab) for lab in (ME, FPS, OPT, REF, UNK)},
                     "v3_label_counts": {lab: sum(1 for s in sub if ctx["v3"][s] == lab) for lab in (ME, FPS, OPT, REF, UNK)}, "labels": per}
    return out


def base_rates(ctx: dict, al: Aligner) -> dict:
    """Context outside the design: how often each label's predicate holds for commits that do not carry the label.

    A 100% alignment says little when the predicate holds for most commits whatever their label.
    """
    out = {}
    for x in (ME, FPS):
        out[x] = {
            "all 100 commits": cell(sum(1 for s in ctx["shas"] if al(s, x)), len(ctx["shas"])),
            "adjudicated label is not this one": cell(sum(1 for s in ctx["shas"] if ctx["adj"][s] != x and al(s, x)),
                                                      sum(1 for s in ctx["shas"] if ctx["adj"][s] != x)),
            "v3 label Unknown (no reason in the message)": cell(sum(1 for s in ctx["shas"] if ctx["v3"][s] == UNK and al(s, x)),
                                                                 sum(1 for s in ctx["shas"] if ctx["v3"][s] == UNK)),
        }
        # does the predicate separate the label's commits from the others? (the alignment's discriminating power)
        out[x]["adjudicated label vs not (Fisher)"] = compare(rate(al, ctx["adj"], x), out[x]["adjudicated label is not this one"])
        out[x]["v3 label vs v3 Unknown (Fisher)"] = compare(rate(al, ctx["v3"], x), out[x]["v3 label Unknown (no reason in the message)"])
    return out


def kappa_row(ctx: dict, a: dict[str, str], b: dict[str, str]) -> dict:
    from sklearn.metrics import cohen_kappa_score
    common = sorted(set(a) & set(b))
    x, y = [a[s] for s in common], [b[s] for s in common]
    po = sum(p == q for p, q in zip(x, y)) / len(common)
    return {"n": len(common), "observed": round(po, 3), "kappa": round(float(cohen_kappa_score(x, y)), 3), "pabak": round(2 * po - 1, 3)}


def v2(ctx: dict, al: Aligner, gem: dict[str, dict[str, str]]) -> dict:
    adj, pop = ctx["adj"], ctx["population"]
    labellers: dict[str, dict[str, str]] = {"v3": ctx["v3"], **{f"gemini-{k}": v for k, v in gem.items()}}
    # v3 rule 6 opened the diff header for these rows (the header says "added: file (+N -0)", which is what the
    # alignment predicate reads), so a v3 label that used rule 6 is not message-only.
    rule6 = {ctx["sha_of"][n] for n, v in ctx["V3"].items() if "6" in v[2].replace("+", " ").split()}
    labellers["v3 without the rule 6 rows"] = {s: ctx["v3"][s] for s in ctx["shas"] if s not in rule6}
    if "M" in gem:
        labellers["consensus v3 and gemini-M"] = {s: ctx["v3"][s] for s in ctx["shas"] if ctx["v3"][s] == gem["M"][s]}
    out: dict = {"labellers": {}, "kappa": {}, "reports": {}}
    for name, lab in labellers.items():
        entry: dict = {"n": len(lab), "counts": {x: sum(1 for v in lab.values() if v == x) for x in (ME, FPS, OPT, REF, UNK)}, "labels": {}}
        for x in (ME, FPS, REF, UNK):
            entry["labels"][x] = rate(al, lab, x)
        for x in (ME, FPS):
            msg_set = [s for s in lab if lab[s] == x]
            rest = [s for s in ctx["shas"] if adj[s] == x and s not in set(msg_set)]
            entry[f"{x} vs diff-derived rest"] = compare(rate(al, lab, x), cell(sum(1 for s in rest if al(s, x)), len(rest)))
            entry[f"{x} by population"] = {
                p: rate(al, lab, x, [s for s in msg_set if pop[s] == p]) for p in ("program-generated", "hand-maintained")}
        out["labellers"][name] = entry
    for arm in gem:
        out["kappa"][f"v3 vs gemini-{arm}"] = kappa_row(ctx, ctx["v3"], gem[arm])
        out["reports"][f"v3 vs gemini-{arm}"] = ctx["hk"].report(ctx["v3"], gem[arm], "v3", f"gemini-{arm}").replace("# Human agreement:", "# Agreement:")
    for a, b in (("M", "H"), ("M", "S"), ("M", "M-api")):
        if a in gem and b in gem:
            out["kappa"][f"gemini-{a} vs gemini-{b}"] = kappa_row(ctx, gem[a], gem[b])
    if "M" in gem:
        out["disagreements_v3_vs_gemini_M"] = []
        for n in sorted(ctx["V3"]):
            s = ctx["sha_of"][n]
            if ctx["v3"][s] != gem["M"][s]:
                out["disagreements_v3_vs_gemini_M"].append({
                    "row": n, "sha": s[:10], "message": " ".join(ctx["msgs"][n]["message"].split())[:160], "v3": ctx["v3"][s],
                    "v3_rule": ctx["V3"][n][2], "gemini_M": gem["M"][s], "adjudicated": adj[s]})
    return out


# ---------------------------------------------------------------- output

def per_commit_rows(ctx: dict, al: Aligner, gem: dict[str, dict[str, str]]) -> list[dict]:
    rows = []
    for n in sorted(ctx["V3"]):
        s = ctx["sha_of"][n]
        r = {"row": n, "sha": s[:10], "repo": ctx["repo_of"][s], "population": ctx["population"][s], "revisions": len(ctx["revs"][s]),
             "adjudicated": ctx["adj"][s], "adjudicated_aligned": al(s, ctx["adj"][s]), "v3": ctx["v3"][s], "v3_aligned": al(s, ctx["v3"][s])}
        for arm, lab in gem.items():
            r[f"gemini_{arm}"] = lab[s]
        rows.append(r)
    return rows


def md_cmp(c: dict) -> str:
    p = "n/a" if c["fisher_p"] is None else f"{c['fisher_p']:.4f}"
    return f"{fmt(c['subset'])} | {fmt(c['rest'])} | {p} | {c['verdict']}"


def render(res: dict) -> str:
    L: list[str] = ["# Message-only alignment tables (generated by scripts/rerun/message_only_alignment.py)", ""]
    v0r = res["v0"]
    L += [f"Revision change types (the dedup index has no `change_type`): {res['change_type']}. "
          f"Commits {res['n_commits']}, revisions {res['revisions']:,}, populations {res['populations']}, v3 label counts {res['v3_counts']}.", ""]
    L += ["## V0 positive control (adjudicated labels, 100 commits)", "", "| label | aligned | expected |", "|---|---|---|"]
    for lab, c in v0r["cells"].items():
        e = EXPECT_V0[lab]
        L.append(f"| {lab} | {fmt(c)} | {e[0]}/{e[1]} |")
    L += ["", f"Result: {'PASS, all four rates reproduce' if v0r['pass'] else 'FAIL ' + str(v0r['mismatches'])}.", ""]
    L += ["## How often each predicate holds without the label", "",
          "| predicate | all 100 commits | adjudicated label is not this one | v3 label Unknown |", "|---|---|---|---|"]
    for x, v in res["base_rates"].items():
        L.append(f"| {x} (as in the alignment) | " + " | ".join(fmt(c) for c in list(v.values())[:3]) + " |")
    L += ["", "| predicate | label's commits | other commits | Fisher p |", "|---|---|---|---|"]
    for x, v in res["base_rates"].items():
        for k in ("adjudicated label vs not (Fisher)", "v3 label vs v3 Unknown (Fisher)"):
            c = v[k]
            L.append(f"| {x}, {k.split(' (')[0]} | {fmt(c['subset'])} | {fmt(c['rest'])} | {'n/a' if c['fisher_p'] is None else format(c['fisher_p'], '.4f')} |")
    L.append("")
    L += ["## V1 descriptive: adjudicated labels inside each message-informative subset", "",
          "Alignment as defined in rq3_100.py (ME: strings added or rules added; FPS: strings removed, condition changed or rules removed; "
          "REF: detection logic changed). Wilson 95% intervals in brackets; Fisher exact test two-sided, subset against complement.", ""]
    for name, d in res["v1"].items():
        L += [f"### {name}, n = {d['n_subset']}", "",
              f"v3 label counts in the subset: {d['v3_label_counts']}. Adjudicated label counts in the subset: {d['adjudicated_label_counts']}.", "",
              "| adjudicated label | in subset | in complement | Fisher p | verdict word |", "|---|---|---|---|---|"]
        for lab, c in d["labels"].items():
            L.append(f"| {lab} | {fmt(c['subset'])} | {fmt(c['rest'])} | {'n/a' if c['fisher_p'] is None else format(c['fisher_p'], '.4f')} | {c['verdict']} |")
        L.append("")
    L += ["## V2 primary: alignment of message-derived labels", ""]
    L += ["| labellers | n | kappa | observed | PABAK |", "|---|---|---|---|---|"]
    for k, v in res["v2"]["kappa"].items():
        L.append(f"| {k} | {v['n']} | {v['kappa']} | {v['observed']} | {v['pabak']} |")
    L.append("")
    for name, e in res["v2"]["labellers"].items():
        L += [f"### Labeller: {name} (labelled {e['n']}; counts {e['counts']})", "",
              "| label | aligned with the diff facts |", "|---|---|"]
        for lab, c in e["labels"].items():
            L.append(f"| {lab} | {fmt(c)} |")
        L += ["", "| set | message-derived | diff-derived rest (adjudicated-label commits the labeller does not give that label) | Fisher p | verdict word |", "|---|---|---|---|---|"]
        for lab in (ME, FPS):
            L.append(f"| {lab} | {md_cmp(e[f'{lab} vs diff-derived rest'])} |")
        L += ["", "| label | program-generated | hand-maintained |", "|---|---|---|"]
        for lab in (ME, FPS):
            pp = e[f"{lab} by population"]
            L.append(f"| {lab} | {fmt(pp['program-generated'])} | {fmt(pp['hand-maintained'])} |")
        L.append("")
    dis = res["v2"].get("disagreements_v3_vs_gemini_M", [])
    L += [f"### Disagreements, v3 against gemini-M ({len(dis)}), listed and not resolved", "",
          "| row | message (first 160 characters) | v3 | v3 rule | gemini-M | adjudicated |", "|---|---|---|---|---|---|"]
    for d in dis:
        L.append(f"| {d['row']} | {d['message'].replace('|', '/')} | {d['v3']} | {d['v3_rule']} | {d['gemini_M']} | {d['adjudicated']} |")
    L.append("")
    for k, rep in res["v2"]["reports"].items():
        L += [f"### human_kappa.report: {k}", "", rep, ""]
    return "\n".join(L) + "\n"


def load_gemini(d: Path, ctx: dict) -> dict[str, dict[str, str]]:
    out = {}
    for arm in ("M", "H", "S", "M-api"):
        f = d / f"gemini-labels-{arm}.json"
        if f.exists():
            j = json.loads(f.read_text(encoding="utf-8"))
            lab = {x["sha"]: x["primary"] for x in j["labels"]}
            if set(lab) != set(ctx["shas"]):
                raise SystemExit(f"gemini arm {arm} labelled {len(lab)} commits, not the 100")
            out[arm] = lab
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--round2", type=Path)
    ap.add_argument("--index", type=Path)
    ap.add_argument("--repository-labels", type=Path)
    ap.add_argument("--sidecar", type=Path, help="change_type_v2.jsonl (carries change_type_v1 and change_type_v2)")
    ap.add_argument("--reference-change-type", type=Path, help="revision_id -> change_type from the first index build")
    ap.add_argument("--messages", type=Path)
    ap.add_argument("--gemini-dir", type=Path)
    ap.add_argument("--v3-dir", type=Path, default=HERE)
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    for need in ("round2", "index", "repository_labels", "sidecar", "reference_change_type", "messages", "gemini_dir", "out_dir"):
        if getattr(a, need) is None:
            ap.error(f"--{need.replace('_', '-')} is required")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ctx = load_context(a)
    bad, checked = check_v3_rows(ctx)
    logger.info("V3 row check: %d of %d quoted evidence strings found in the workbook messages", checked - len(bad), checked)
    if len(bad) > checked // 5:
        raise SystemExit("V3 row numbers do not match the workbook messages:\n" + "\n".join(bad))
    al = Aligner(ctx)
    a.out_dir.mkdir(parents=True, exist_ok=True)
    r0 = v0(ctx, al)
    if not r0["pass"]:
        rows = [(n, ctx["adj"][ctx["sha_of"][n]], al(ctx["sha_of"][n], ctx["adj"][ctx["sha_of"][n]])) for n in sorted(ctx["V3"])]
        print("V0 DID NOT REPRODUCE:", r0["mismatches"])
        print("row, adjudicated label, aligned")
        print("\n".join(f"{n}, {lab}, {f}" for n, lab, f in rows))
        return 1
    logger.info("V0 reproduced: %s", {k: f"{c['k']}/{c['n']}" for k, c in r0["cells"].items()})
    gem = load_gemini(a.gemini_dir, ctx)
    res = {"change_type": ctx["change_type_note"], "v0": r0, "v1": v1(ctx, al), "v2": v2(ctx, al, gem), "base_rates": base_rates(ctx, al),
           "revisions": ctx["revisions"], "n_commits": len(ctx["shas"]),
           "populations": {p: sum(1 for s in ctx["shas"] if ctx["population"][s] == p) for p in sorted(set(ctx["population"].values()))},
           "v3_counts": {x: sum(1 for s in ctx["shas"] if ctx["v3"][s] == x) for x in (ME, FPS, OPT, REF, UNK)}}
    rows = per_commit_rows(ctx, al, gem)
    (a.out_dir / "alignment.json").write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    (a.out_dir / "alignment_tables.md").write_text(render(res), encoding="utf-8", newline="\n")
    with (a.out_dir / "alignment_per_commit.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(render(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
