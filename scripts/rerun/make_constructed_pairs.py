"""Constructed parent/child rule pairs whose change class is known from the edit applied.

Takes real child rules from the frame, applies one mutation per pair and runs the classifier on the
result (180 pairs, 10 per mutation).

Usage (after build_revision_frame.py; C = outputs/rerun/classifier_check):
  python scripts/rerun/make_constructed_pairs.py --frame C/frame.csv.gz \
      --evolution data/processed/rules_dataset_evolution.jsonl --anatomy scripts/utils/anatomy.py --out-dir C \
      --seed 20261217 --per-mutation 10 --pool-per-group 400 --max-line-bytes 14000 --roundtrip-n 3000
"""
from __future__ import annotations

import argparse
import copy
import csv
import gzip
import json
import logging
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from classifier_check_common import GROUPS, load_classifier, render_from_parts, render_parts, sha256_file  # noqa: E402

logger = logging.getLogger("constructed_pairs")

STR_DEF = re.compile(r"^(?P<indent>\s*)(?P<name>\$\w*)(?P<eq>\s*=\s*)(?P<body>.*)$")
TEXT_BODY = re.compile(r'^"((?:[^"\\]|\\.)*)"(.*)$')
HEX_BODY = re.compile(r"^\{(.*)\}(.*)$")
MODULES = ("pe", "elf", "math", "hash", "dotnet", "cuckoo", "magic", "time", "console", "string", "macho", "lnk",
           "vt", "test")
EXTERNALS = ("filename", "filepath", "extension", "filetype")

TRUTH = {"whitespace_reflow": "cosmetic_only", "comment_strings": "cosmetic_only",
         "comment_condition": "cosmetic_only", "strings_reorder": "cosmetic_only",
         "hex_spacing": "cosmetic_only", "hex_case": "cosmetic_only", "rename_all": "cosmetic_only",
         "desc_edit": "metadata_only", "tag_add": "metadata_only",
         "char_change": "strings_only", "nocase_add": "strings_only", "hex_jump_widen": "strings_only",
         "n_of_them": "condition_only", "any_to_all": "condition_only", "filesize_double": "condition_only",
         "and_to_or": "condition_only", "private_add": "condition_only",
         "char_and_condition": "strings_and_condition"}

Parts = dict[str, Any]


def _lines(text: str) -> list[str]:
    return text.split("\n")


def _def_indices(lines: list[str]) -> list[int]:
    return [i for i, line in enumerate(lines) if STR_DEF.match(line)]


def n_strings(parts: Parts) -> int:
    return len(_def_indices(_lines(parts["strings"])))


def _with(parts: Parts, **kw: Any) -> Parts:
    out = copy.deepcopy(parts)
    out.update(kw)
    return out


def m_whitespace_reflow(parts: Parts, rng: random.Random) -> Parts | None:
    def reflow(text: str) -> str:
        lines = _lines(text)
        out = [lines[0], ""]
        for line in lines[1:]:
            out.append(line if not line.strip() else "            " + line.strip())
        return "\n".join(out)
    return _with(parts, strings=reflow(parts["strings"]), condition=reflow(parts["condition"]))


def m_comment_strings(parts: Parts, rng: random.Random) -> Parts | None:
    lines = _lines(parts["strings"])
    lines.insert(1, "        // reviewed" if rng.random() < 0.5 else "        /* reviewed */")
    return _with(parts, strings="\n".join(lines))


def m_comment_condition(parts: Parts, rng: random.Random) -> Parts | None:
    lines = _lines(parts["condition"])
    lines.insert(1, "        // reviewed" if rng.random() < 0.5 else "        /* reviewed */")
    return _with(parts, condition="\n".join(lines))


def m_strings_reorder(parts: Parts, rng: random.Random) -> Parts | None:
    lines = _lines(parts["strings"])
    idx = _def_indices(lines)
    others = [l for i, l in enumerate(lines) if i not in idx and i != 0 and l.strip()]
    if len(idx) < 2 or others:
        return None
    defs = [lines[i] for i in idx][::-1]
    if defs == [lines[i] for i in idx]:
        return None
    for i, d in zip(idx, defs):
        lines[i] = d
    return _with(parts, strings="\n".join(lines))


def _map_hex(parts: Parts, fn: Callable[[str], str]) -> Parts | None:
    lines = _lines(parts["strings"])
    changed = False
    for i in _def_indices(lines):
        m = STR_DEF.match(lines[i])
        h = HEX_BODY.match(m.group("body"))
        if h:
            new = fn(h.group(1))
            if new != h.group(1):
                lines[i] = m.group("indent") + m.group("name") + m.group("eq") + "{" + new + "}" + h.group(2)
                changed = True
    return _with(parts, strings="\n".join(lines)) if changed else None


def m_hex_spacing(parts: Parts, rng: random.Random) -> Parts | None:
    return _map_hex(parts, lambda inner: " " + "  ".join(inner.split()) + " " if len(inner.split()) >= 2 else inner)


def m_hex_case(parts: Parts, rng: random.Random) -> Parts | None:
    return _map_hex(parts, lambda inner: inner.swapcase())


def m_rename_all(parts: Parts, rng: random.Random) -> Parts | None:
    lines = _lines(parts["strings"])
    names = []
    for i in _def_indices(lines):
        n = STR_DEF.match(lines[i]).group("name")
        if len(n) > 1:
            names.append(n[1:])
    if not names or any(f"{n}_r" in names for n in names):
        return None
    nameset = set(names)
    for i in _def_indices(lines):
        m = STR_DEF.match(lines[i])
        if len(m.group("name")) > 1:
            lines[i] = m.group("indent") + m.group("name") + "_r" + m.group("eq") + m.group("body")

    def ref(m: re.Match) -> str:
        return m.group(0) + "_r" if m.group(2) in nameset else m.group(0)
    cond = re.sub(r"([$#@!])([A-Za-z0-9_]+)(?![A-Za-z0-9_*])", ref, parts["condition"])
    return _with(parts, strings="\n".join(lines), condition=cond)


def m_desc_edit(parts: Parts, rng: random.Random) -> Parts | None:
    new, n = re.subn(r'(description\s*=\s*")((?:[^"\\]|\\.)*)(")', r"\1\2 (updated)\3", parts["meta"], count=1)
    return _with(parts, meta=new) if n else None


def m_tag_add(parts: Parts, rng: random.Random) -> Parts | None:
    return None if "reviewed" in parts["tags"] else _with(parts, tags=parts["tags"] + ["reviewed"])


def _text_defs(parts: Parts, need_plain: bool = False) -> list[tuple[int, re.Match, re.Match]]:
    lines = _lines(parts["strings"])
    out = []
    for i in _def_indices(lines):
        m = STR_DEF.match(lines[i])
        t = TEXT_BODY.match(m.group("body"))
        if t and re.search(r"[A-Za-z]", re.sub(r"\\x[0-9a-fA-F]{2}|\\.", "", t.group(1))):
            if not need_plain or not t.group(2).strip():
                out.append((i, m, t))
    return out


def m_char_change(parts: Parts, rng: random.Random) -> Parts | None:
    defs = _text_defs(parts)
    if not defs:
        return None
    i, m, t = rng.choice(defs)
    body = t.group(1)
    tokens = list(re.finditer(r"\\x[0-9a-fA-F]{2}|\\.|[A-Za-z]", body))
    letters = [tok for tok in tokens if len(tok.group(0)) == 1]
    tok = rng.choice(letters)
    ch = tok.group(0)
    repl = chr(ord(ch) + 1) if ch not in "zZ" else chr(ord(ch) - 1)
    new_body = body[:tok.start()] + repl + body[tok.end():]
    lines = _lines(parts["strings"])
    lines[i] = m.group("indent") + m.group("name") + m.group("eq") + '"' + new_body + '"' + t.group(2)
    return _with(parts, strings="\n".join(lines))


def m_nocase_add(parts: Parts, rng: random.Random) -> Parts | None:
    defs = _text_defs(parts, need_plain=True)
    if not defs:
        return None
    i, m, t = rng.choice(defs)
    lines = _lines(parts["strings"])
    lines[i] = lines[i].rstrip() + " nocase"
    return _with(parts, strings="\n".join(lines))


def m_hex_jump_widen(parts: Parts, rng: random.Random) -> Parts | None:
    lines = _lines(parts["strings"])
    cands = []
    for i in _def_indices(lines):
        m = STR_DEF.match(lines[i])
        h = HEX_BODY.match(m.group("body"))
        if h and re.search(r"\[(\d+)-(\d+)\]", h.group(1)):
            cands.append(i)
    if not cands:
        return None
    i = rng.choice(cands)
    m = STR_DEF.match(lines[i])
    h = HEX_BODY.match(m.group("body"))
    inner = re.sub(r"\[(\d+)-(\d+)\]", lambda j: f"[{j.group(1)}-{int(j.group(2)) + 2}]", h.group(1), count=1)
    lines[i] = m.group("indent") + m.group("name") + m.group("eq") + "{" + inner + "}" + h.group(2)
    return _with(parts, strings="\n".join(lines))


def m_n_of_them(parts: Parts, rng: random.Random) -> Parts | None:
    ns = n_strings(parts)
    for m in re.finditer(r"\b(\d+)(\s+of\s+them)\b", parts["condition"]):
        if int(m.group(1)) + 1 <= ns:
            c = parts["condition"]
            return _with(parts, condition=c[:m.start()] + str(int(m.group(1)) + 1) + m.group(2) + c[m.end():])
    return None


def m_any_to_all(parts: Parts, rng: random.Random) -> Parts | None:
    if n_strings(parts) < 2:
        return None
    new, n = re.subn(r"\bany\s+of\s+them\b", "all of them", parts["condition"], count=1)
    return _with(parts, condition=new) if n else None


def m_filesize_double(parts: Parts, rng: random.Random) -> Parts | None:
    new, n = re.subn(r"(filesize\s*(?:<=|>=|<|>)\s*)(\d+)(\s*(?:KB|MB)?)",
                     lambda m: m.group(1) + str(int(m.group(2)) * 2) + m.group(3), parts["condition"], count=1)
    return _with(parts, condition=new) if n else None


def m_and_to_or(parts: Parts, rng: random.Random) -> Parts | None:
    c = parts["condition"]
    for m in re.finditer(r"\band\b", c):
        before = c[:m.start()]
        if before.count('"') % 2 == 0 and before.rfind("//") <= before.rfind("\n") and before.count("/*") == before.count("*/"):
            return _with(parts, condition=c[:m.start()] + "or" + c[m.end():])
    return None


def m_private_add(parts: Parts, rng: random.Random) -> Parts | None:
    return None if "private" in parts["scopes"] else _with(parts, scopes=parts["scopes"] + ["private"])


CONDITION_MUTATIONS = (m_n_of_them, m_and_to_or, m_filesize_double, m_any_to_all)


def m_char_and_condition(parts: Parts, rng: random.Random) -> Parts | None:
    first = m_char_change(parts, rng)
    if first is None:
        return None
    options = [f for f in CONDITION_MUTATIONS if f(first, rng) is not None]
    return rng.choice(options)(first, rng) if options else None


MUTATIONS: dict[str, Callable[[Parts, random.Random], Parts | None]] = {
    "whitespace_reflow": m_whitespace_reflow, "comment_strings": m_comment_strings,
    "comment_condition": m_comment_condition, "strings_reorder": m_strings_reorder, "hex_spacing": m_hex_spacing,
    "hex_case": m_hex_case, "rename_all": m_rename_all, "desc_edit": m_desc_edit, "tag_add": m_tag_add,
    "char_change": m_char_change, "nocase_add": m_nocase_add, "hex_jump_widen": m_hex_jump_widen,
    "n_of_them": m_n_of_them, "any_to_all": m_any_to_all, "filesize_double": m_filesize_double,
    "and_to_or": m_and_to_or, "private_add": m_private_add, "char_and_condition": m_char_and_condition}
assert set(MUTATIONS) == set(TRUTH)


def compile_ok(text: str) -> tuple[bool, str]:
    """Compile with yara-x after adding the imports and external variables the rule text needs."""
    import yara_x
    imports = "".join(f'import "{m}"\n' for m in MODULES if re.search(rf"\b{m}\.", text))
    compiler = yara_x.Compiler()
    try:
        for ext in EXTERNALS:
            compiler.define_global(ext, "")
        compiler.add_source(imports + text)
        compiler.build()
        return True, ""
    except Exception as exc:  # yara_x raises its own CompileError; any failure rejects the pair
        return False, f"{type(exc).__name__}: {str(exc)[:160]}"


def parse_one(parser: Any, text: str, name: str) -> dict | None:
    parser.clear()
    try:
        rules = parser.parse_string(text)
    except Exception:
        return None
    hit = [r for r in rules if r.get("rule_name") == name]
    return hit[0] if hit else None


def read_record(evolution: Path, offset: int) -> dict:
    with evolution.open("rb") as handle:
        handle.seek(offset)
        return json.loads(handle.readline())


def load_frame(path: Path) -> list[dict]:
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def roundtrip(frame: list[dict], evolution: Path, classify: Callable, n: int, rng: random.Random, max_bytes: int) -> dict:
    """Render -> plyara -> classifier must return the label of the stored dicts."""
    import plyara
    parser = plyara.Plyara()
    pool = [r for r in frame if int(r["nbytes"]) <= max_bytes]
    sample = rng.sample(pool, min(n, len(pool)))
    ok = 0
    bad: list[dict] = []
    parse_fail = 0
    by_label: Counter = Counter()
    for row in sample:
        rec = read_record(evolution, int(row["offset"]))
        name = rec["RuleName"]
        pt, ct = render_from_parts(render_parts(rec["RawParent"])), render_from_parts(render_parts(rec["RawChild"]))
        pp, cp = parse_one(parser, pt, rec["RawParent"].get("rule_name") or name), parse_one(parser, ct, rec["RawChild"].get("rule_name") or name)
        if pp is None or cp is None:
            parse_fail += 1
            continue
        label = classify(pp, cp)["change_type_v2"]
        by_label[(row["recomputed_label"], label == row["recomputed_label"])] += 1
        if label == row["recomputed_label"]:
            ok += 1
        elif len(bad) < 20:
            bad.append({"key": row["key"], "stored": row["recomputed_label"], "after_roundtrip": label})
    return {"n_sampled": len(sample), "n_parse_failures": parse_fail, "n_same_label": ok,
            "n_compared": len(sample) - parse_fail, "same_label_by_class": {f"{a}|{b}": c for (a, b), c in by_label.items()},
            "examples_of_difference": bad}


def build_controls(frame: list[dict], evolution: Path, classify: Callable, seed: int, per_mutation: int,
                   pool_per_group: int, max_bytes: int, only: list[str] | None = None) -> tuple[list[dict], dict]:
    import plyara
    rng = random.Random(seed)
    parser = plyara.Plyara()
    pools: dict[str, list[dict]] = {}
    for g in GROUPS:
        rows = [r for r in frame if r["group"] == g and int(r["nbytes"]) <= max_bytes]
        pools[g] = rng.sample(rows, min(pool_per_group, len(rows)))
    controls: list[dict] = []
    stats: dict[str, dict] = {}
    for mut_name, fn in MUTATIONS.items():
        if only and mut_name not in only:
            continue
        mrng = random.Random(f"{seed}:{mut_name}")
        order: list[dict] = []
        iters = {g: iter(rows) for g, rows in pools.items()}
        live = list(GROUPS)
        while live:
            for g in list(live):
                nxt = next(iters[g], None)
                if nxt is None:
                    live.remove(g)
                else:
                    order.append(nxt)
        st = Counter()
        rejects: Counter = Counter()
        accepted: list[dict] = []
        for row in order:
            if len(accepted) >= per_mutation:
                break
            st["tried"] += 1
            rec = read_record(evolution, int(row["offset"]))
            raw = rec["RawChild"]
            base_parts = render_parts(raw)
            new_parts = fn(base_parts, mrng)
            if new_parts is None:
                st["not_applicable"] += 1
                continue
            parent_text, child_text = render_from_parts(base_parts), render_from_parts(new_parts)
            if parent_text == child_text:
                st["no_text_change"] += 1
                continue
            ok_p, err_p = compile_ok(parent_text)
            if not ok_p:
                st["base_does_not_compile"] += 1
                rejects[err_p[:60]] += 1
                continue
            ok_c, err_c = compile_ok(child_text)
            if not ok_c:
                st["mutated_does_not_compile"] += 1
                rejects[err_c[:60]] += 1
                continue
            name = raw.get("rule_name") or rec["RuleName"]
            pp, cp = parse_one(parser, parent_text, name), parse_one(parser, child_text, name)
            if pp is None or cp is None:
                st["plyara_failed"] += 1
                continue
            result = classify(pp, cp)
            truth = TRUTH[mut_name]
            accepted.append({"mutation": mut_name, "truth": truth, "seed_key": row["key"], "group": row["group"],
                             "parent_text": parent_text, "child_text": child_text,
                             "classifier_label": result["change_type_v2"], "classifier_flags": result["flags"],
                             "classifier_matches_truth": result["change_type_v2"] == truth})
        st["accepted"] = len(accepted)
        st["classifier_correct"] = sum(c["classifier_matches_truth"] for c in accepted)
        stats[mut_name] = {**st, "truth": TRUTH[mut_name], "top_reject_reasons": rejects.most_common(3)}
        controls.extend(accepted)
    return controls, stats


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--frame", type=Path)
    ap.add_argument("--evolution", type=Path)
    ap.add_argument("--anatomy", type=Path)
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--seed", type=int, default=20261217)
    ap.add_argument("--per-mutation", type=int, default=10)
    ap.add_argument("--pool-per-group", type=int, default=400)
    ap.add_argument("--max-line-bytes", type=int, default=14000,
                    help="cost bound: skips seeds whose evolution line exceeds this size")
    ap.add_argument("--roundtrip-n", type=int, default=3000)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if a.self_test:
        return self_test()
    a.out_dir.mkdir(parents=True, exist_ok=True)
    classify = load_classifier(a.anatomy)
    frame = load_frame(a.frame)
    logger.info("frame rows %d", len(frame))
    rt = roundtrip(frame, a.evolution, classify, a.roundtrip_n, random.Random(a.seed), a.max_line_bytes * 4)
    logger.info("roundtrip %s", {k: v for k, v in rt.items() if k != "examples_of_difference"})
    controls, stats = build_controls(frame, a.evolution, classify, a.seed, a.per_mutation, a.pool_per_group, a.max_line_bytes)
    with (a.out_dir / "controls.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for c in controls:
            handle.write(json.dumps(c) + "\n")
    summary = {"seed": a.seed, "per_mutation_target": a.per_mutation, "max_line_bytes": a.max_line_bytes,
               "pool_per_group": a.pool_per_group, "anatomy_sha256": sha256_file(a.anatomy), "roundtrip": rt,
               "per_mutation": stats, "n_controls": len(controls),
               "n_classifier_correct": sum(c["classifier_matches_truth"] for c in controls)}
    try:
        import plyara
        import yara_x
        summary["versions"] = {"plyara": getattr(plyara, "__version__", "2.2.8"), "yara_x": getattr(yara_x, "__version__", "1.25.0")}
    except ImportError:
        pass
    (a.out_dir / "controls_summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    logger.info("controls %d, classifier correct %d", len(controls), summary["n_classifier_correct"])
    return 0


def self_test() -> int:
    rng = random.Random(1)
    parts = {"scopes": [], "name": "r", "tags": ["t"], "meta": 'meta:\n    description = "d"\n    ',
             "strings": 'strings:\n    $a1 = "Abc"\n    $a2 = { 4D 5A 90 [2-4] 00 }\n    $a3 = "zz"\n    ',
             "condition": "condition:\n    2 of them and filesize < 100KB\n"}
    for name, fn in MUTATIONS.items():
        if name == "char_and_condition":
            continue
        out = fn(parts, rng)
        if name in ("any_to_all",):
            assert out is None, name  # no `any of them` in this rule: not applicable
            continue
        assert out is not None and render_from_parts(out) != render_from_parts(parts), name
    assert "$a1_r" not in render_from_parts(m_rename_all(parts, rng)).split("condition:")[1]  # condition has no refs
    wild = _with(parts, condition="condition:\n    $a1 or 1 of ($a*)\n")
    renamed = render_from_parts(m_rename_all(wild, rng))
    assert "$a1_r or 1 of ($a*)" in renamed, renamed  # a wildcard set still matches the renamed strings
    assert "[2-6]" in render_from_parts(m_hex_jump_widen(parts, rng))
    assert "3 of them" in render_from_parts(m_n_of_them(parts, rng))
    assert "200KB" in render_from_parts(m_filesize_double(parts, rng))
    print("make_constructed_pairs self-test: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
