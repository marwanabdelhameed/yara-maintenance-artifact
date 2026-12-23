"""Classify which YARA sections changed in a parent -> child transition.

This is the shared definition used by:
  - the join (`change_type` field on each revision)
  - RQ2 (how rules evolve)
  - RQ3 (operational effect by maintenance type)

The four labels match the anatomy analysis in the paper.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

STRING_AST_NODES = {
    "StringExpression",
    "RegexpExpression",
    "HexExpression",
    "StringModifier",
}
LOGIC_AST_NODES = {
    "AndExpression",
    "OrExpression",
    "OfExpression",
    "ForExpression",
    "IntLiteralExpression",
    "EqExpression",
    "GeExpression",
    "GtExpression",
    "LtExpression",
    "NotExpression",
}

CHANGE_METADATA_ONLY = "metadata_only"
CHANGE_STRINGS_ONLY = "strings_only"
CHANGE_CONDITION_ONLY = "condition_only"
CHANGE_STRINGS_AND_CONDITION = "strings_and_condition"

CHANGE_TYPES = (
    CHANGE_METADATA_ONLY,
    CHANGE_STRINGS_ONLY,
    CHANGE_CONDITION_ONLY,
    CHANGE_STRINGS_AND_CONDITION,
)


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def meta_changed(meta_deltas: dict[str, Any] | None) -> bool:
    meta = _as_dict(meta_deltas)
    return any(
        meta.get(key)
        for key in ("tags_added", "tags_removed", "meta_added", "meta_removed", "meta_modified")
    )


def classify_change_type(record: dict[str, Any]) -> str:
    """Return one of the four CHANGE_* labels for a metrics/evolution record."""
    deltas = _as_dict(record.get("Deltas"))
    ast = _as_dict(record.get("AST_Node_Mutations"))

    d_ns = abs(deltas.get("Delta_Ns") or 0)
    d_m = abs(deltas.get("Delta_M") or 0)
    d_rda = abs(deltas.get("Delta_RDA") or 0)

    has_strings = d_ns > 0 or any(ast.get(node, 0) != 0 for node in STRING_AST_NODES)
    has_condition = d_m > 0 or d_rda > 0 or any(ast.get(node, 0) != 0 for node in LOGIC_AST_NODES)

    if has_strings and has_condition:
        return CHANGE_STRINGS_AND_CONDITION
    if has_condition:
        return CHANGE_CONDITION_ONLY
    if has_strings:
        return CHANGE_STRINGS_ONLY
    return CHANGE_METADATA_ONLY


def display_label(change_type: str) -> str:
    return {
        CHANGE_METADATA_ONLY: "Meta & tags only",
        CHANGE_STRINGS_ONLY: "Strings only (IOC updates)",
        CHANGE_CONDITION_ONLY: "Condition only (logic & thresholds)",
        CHANGE_STRINGS_AND_CONDITION: "Strings & condition (co-evolution)",
        CHANGE_COSMETIC_ONLY: "Cosmetic only (no semantic change)",
    }.get(change_type, change_type)


# ---------------------------------------------------------------------------
# Text-aware classification (v2).
#
# `classify_change_type` above decides from COUNTS (Delta_Ns, Delta_M, Delta_RDA,
# AST node-type counts). A revision that replaces one IOC by another, or edits a
# threshold (`2 of them` -> `1 of them`), keeps every count unchanged and falls
# into the final `else`, which files it as metadata-only. The functions below
# compare the parent/child text itself (plyara dicts
# from rules_dataset_evolution.jsonl) after normalizing what YARA treats as
# equivalent: hex-string spacing/case, integer literal spelling
# (0x5A4D == 23117, 100KB == 102400), all whitespace, comments, `any of` ==
# `1 of`, unanchored regex wrappers and needless escapes, and string renames.
# ---------------------------------------------------------------------------

CHANGE_COSMETIC_ONLY = "cosmetic_only"
CHANGE_TYPES_V2 = CHANGE_TYPES + (CHANGE_COSMETIC_ONLY,)

_WS = re.compile(r"\s+")
_HEX_INT = re.compile(r"\b0x[0-9a-fA-F]+\b")
_SUFFIX_INT = re.compile(r"\b(\d+)\s*(KB|MB|GB)\b", re.I)
_SUFFIX_MULT = {"kb": 1024, "mb": 1024 ** 2, "gb": 1024 ** 3}
_STRING_REF = re.compile(r"([$#@!])([A-Za-z0-9_]+)\b")
_COND_HEADER = re.compile(r"^\s*condition\s*:", re.I)
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_LINE_COMMENT = re.compile(r"//[^\n]*")
_REGEX_LITERAL = re.compile(r"^/(.*)/([is]*)$", re.S)
_REGEX_WRAPPER_HEAD = re.compile(r"^(?:\.\*|\.\{0,\d+\})+")
_REGEX_WRAPPER_TAIL = re.compile(r"(?:\.\*|\.\{0,\d+\})+$")
_REGEX_NEEDLESS_ESCAPE = re.compile(r"\\([:/@#%&=!,;'\"<> _])")
_REGEX_META = re.compile(r"[.*+?^${}()|\[\]\\]")


def _canonical_regex(val: str) -> tuple[str, str, tuple[str, ...]]:
    """Canonical (value, type, extra-modifiers) for a regex string.

    Two regexes that match the same files are the same string for our purpose:
    an unanchored pattern wrapped in `.{0,1000}` / `.*` matches exactly what the
    bare pattern matches; `\\:` is `:`; and a pattern with no metacharacters is
    the text string it spells. Flags `i`/`s` are kept as pseudo-modifiers."""
    m = _REGEX_LITERAL.match(val.strip())
    pat, flags = (m.group(1), m.group(2)) if m else (val.strip(), "")
    pat = _REGEX_WRAPPER_HEAD.sub("", pat)
    pat = _REGEX_WRAPPER_TAIL.sub("", pat)
    pat = _REGEX_NEEDLESS_ESCAPE.sub(r"\1", pat)
    extra = tuple(sorted(f"regex_flag_{f}" for f in set(flags)))
    if not _REGEX_META.search(pat):
        return (pat, "text", extra)
    return (f"/{pat}/", "regex", extra)


def _string_signature(s: dict[str, Any]) -> tuple[str, str, tuple[str, ...]]:
    """(value, type, modifiers) with hex bodies and regexes canonicalized; names are dropped."""
    typ = str(s.get("type") or "")
    val = str(s.get("value") if s.get("value") is not None else "")
    stripped = val.strip()
    extra: tuple[str, ...] = ()
    if typ == "byte" or (stripped.startswith("{") and stripped.endswith("}")):
        val, typ = _WS.sub("", stripped).lower(), "byte"
    elif typ == "regex" or (stripped.startswith("/") and stripped.endswith("/") and len(stripped) > 1):
        val, typ, extra = _canonical_regex(stripped)
    mods = tuple(sorted(set(str(m) for m in (s.get("modifiers") or [])) | set(extra)))
    return (val, typ, mods)


def string_multiset(raw: dict[str, Any] | None) -> Counter:
    raw = _as_dict(raw)
    return Counter(_string_signature(s) for s in (raw.get("strings") or []) if isinstance(s, dict))


def rename_map(raw_parent: dict[str, Any] | None, raw_child: dict[str, Any] | None) -> dict[str, str]:
    """parent string name -> child string name, for strings whose content is
    identical on both sides but whose name differs (a pure rename). Strings are
    paired one-to-one per content signature, in order of appearance."""
    def _by_sig(raw: dict[str, Any] | None) -> dict[tuple, list[str]]:
        out: dict[tuple, list[str]] = {}
        for s in (_as_dict(raw).get("strings") or []):
            if isinstance(s, dict) and s.get("name"):
                out.setdefault(_string_signature(s), []).append(str(s["name"]).lstrip("$"))
        return out

    parent_names, child_names = _by_sig(raw_parent), _by_sig(raw_child)
    mapping: dict[str, str] = {}
    for sig, pnames in parent_names.items():
        for pn, cn in zip(pnames, child_names.get(sig, [])):
            if pn != cn:
                mapping[pn] = cn
    # Renamed AND edited strings share no signature; pair the leftovers by
    # position so `$a` edited-and-renamed to `$b` is a strings change only.
    all_parent = [str(s["name"]).lstrip("$") for s in (_as_dict(raw_parent).get("strings") or [])
                  if isinstance(s, dict) and s.get("name")]
    all_child = [str(s["name"]).lstrip("$") for s in (_as_dict(raw_child).get("strings") or [])
                 if isinstance(s, dict) and s.get("name")]
    taken = set(mapping.values())
    left_p = [n for n in all_parent if n not in mapping and n not in all_child]
    left_c = [n for n in all_child if n not in taken and n not in all_parent]
    if left_p and len(left_p) == len(left_c):
        mapping.update(zip(left_p, left_c))
    return mapping


def normalised_condition(raw: dict[str, Any] | None, rename: dict[str, str] | None = None) -> str:
    """Condition text with cosmetic variation removed. String references keep
    their names (so a value swap or an inserted string does not disturb the
    condition); ``rename`` maps parent names to child names for strings whose
    content is unchanged, so a pure rename is not read as a condition edit."""
    raw = _as_dict(raw)
    text = str(raw.get("raw_condition") or "")
    text = _COND_HEADER.sub("", text, count=1)
    text = _BLOCK_COMMENT.sub(" ", text)
    text = _LINE_COMMENT.sub(" ", text)
    if rename:
        def _ref(m: "re.Match[str]") -> str:
            return m.group(1) + rename.get(m.group(2), m.group(2))

        text = _STRING_REF.sub(_ref, text)
    text = _HEX_INT.sub(lambda m: str(int(m.group(0), 16)), text)
    text = _SUFFIX_INT.sub(lambda m: str(int(m.group(1)) * _SUFFIX_MULT[m.group(2).lower()]), text)
    text = re.sub(r"\bany\s+of\b", "1 of", text, flags=re.I)
    text = _WS.sub(" ", text).strip()
    # Drop every space that is not between two word characters: `a == b`
    # and `a==b`, `( $a )` and `($a)` are the same condition to YARA.
    text = re.sub(r"(?<!\w) | (?!\w)", "", text)
    return text.lower()


def scopes_of(raw: dict[str, Any] | None) -> frozenset:
    return frozenset(str(s) for s in (_as_dict(raw).get("scopes") or []))


def metadata_signature(raw: dict[str, Any] | None) -> tuple[Counter, frozenset]:
    raw = _as_dict(raw)
    meta = Counter()
    for item in raw.get("metadata") or []:
        if isinstance(item, dict):
            for k, v in item.items():
                meta[(str(k), str(v))] += 1
    tags = frozenset(str(t) for t in (raw.get("tags") or []))
    return meta, tags


def classify_change_type_v2(raw_parent: dict[str, Any] | None,
                            raw_child: dict[str, Any] | None) -> dict[str, Any]:
    """Text-aware change classification of one parent -> child revision.

    Returns ``{"change_type_v2": label, "flags": [...], "string_overlap": float}``.
    Labels are the four anatomy labels plus ``cosmetic_only`` (nothing YARA would
    treat differently: whitespace, comments, string renames). Flags:
    ``full_string_replacement`` -- both sides have strings and no value survives
    (regenerated rule, or a positional rule name reused for a different rule);
    ``string_rename_only`` -- strings identical except for their names.
    """
    ps, cs = string_multiset(raw_parent), string_multiset(raw_child)
    strings_changed = ps != cs
    condition_changed = (
        normalised_condition(raw_parent, rename_map(raw_parent, raw_child))
        != normalised_condition(raw_child)
    )
    pm, cm = metadata_signature(raw_parent), metadata_signature(raw_child)
    meta_changed_ = pm != cm

    flags: list[str] = []
    if scopes_of(raw_parent) != scopes_of(raw_child):
        # `private` / `global` change what the rule reports: a condition-level change.
        condition_changed = True
        flags.append("scope_change")
    pv = {sig[0] for sig in ps}
    cv = {sig[0] for sig in cs}
    overlap = (len(pv & cv) / len(pv | cv)) if (pv or cv) else 1.0
    if pv and cv and not (pv & cv):
        flags.append("full_string_replacement")
    if not strings_changed:
        pn = {str(s.get("name")) for s in (_as_dict(raw_parent).get("strings") or []) if isinstance(s, dict)}
        cn = {str(s.get("name")) for s in (_as_dict(raw_child).get("strings") or []) if isinstance(s, dict)}
        if pn != cn:
            flags.append("string_rename_only")

    if strings_changed and condition_changed:
        label = CHANGE_STRINGS_AND_CONDITION
    elif condition_changed:
        label = CHANGE_CONDITION_ONLY
    elif strings_changed:
        label = CHANGE_STRINGS_ONLY
    elif meta_changed_:
        label = CHANGE_METADATA_ONLY
    else:
        label = CHANGE_COSMETIC_ONLY
    return {"change_type_v2": label, "flags": flags, "string_overlap": round(overlap, 4)}
