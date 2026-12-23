"""Helpers of the classifier check: load the classifier unchanged, render rules, line diff."""
from __future__ import annotations

import difflib
import hashlib
import importlib.util
import json
from pathlib import Path
from typing import Any

CLASSES = ("metadata_only", "cosmetic_only", "condition_only", "strings_only", "strings_and_condition")
NON_LOGIC = ("metadata_only", "cosmetic_only")
GROUPS = ("aggregator", "program_generated", "hand_maintained", "below_threshold")
LABEL_TO_GROUP = {"aggregator": "aggregator", "program-generated": "program_generated",
                  "hand-maintained": "hand_maintained"}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 24), b""):
            digest.update(block)
    return digest.hexdigest()


def load_classifier(anatomy_path: Path):
    """Import classify_change_type_v2 from scripts/utils/anatomy.py, unchanged."""
    spec = importlib.util.spec_from_file_location("anatomy_under_test", str(anatomy_path))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module.classify_change_type_v2


def load_groups(labels_path: Path) -> dict[str, str]:
    entries = json.loads(labels_path.read_text(encoding="utf-8"))
    return {e["repo"]: e["label"] for e in entries if e.get("repo") and e.get("label")}


def group_of(repo: str, labels: dict[str, str]) -> str:
    return LABEL_TO_GROUP.get(labels.get(repo, ""), "below_threshold")


def render_parts(raw: dict[str, Any]) -> dict[str, Any]:
    """The pieces of a plyara rule dict that the pipeline stored, unchanged."""
    return {"scopes": list(raw.get("scopes") or []), "name": raw.get("rule_name") or "",
            "tags": list(raw.get("tags") or []), "meta": raw.get("raw_meta") or "",
            "strings": raw.get("raw_strings") or "", "condition": raw.get("raw_condition") or ""}


def render_from_parts(parts: dict[str, Any]) -> str:
    """Rule text: `rule NAME : tags` header from tags and scopes, then raw_meta, raw_strings, raw_condition."""
    head = " ".join(parts["scopes"] + ["rule", parts["name"]])
    if parts["tags"]:
        head += " : " + " ".join(parts["tags"])
    body = parts["meta"] + parts["strings"] + parts["condition"]
    if body and not body.startswith(("\n", " ", "\t")):
        body = "\n" + body
    return f"{head} {{\n{body.rstrip()}\n}}\n"


def render_rule(raw: dict[str, Any]) -> str:
    return render_from_parts(render_parts(raw))


def line_diff(parent: str, child: str) -> str:
    """A plain line diff of the rendered texts."""
    lines = difflib.unified_diff(parent.splitlines(), child.splitlines(), "parent", "child", lineterm="", n=1)
    return "\n".join(lines)


def count_scopes(raw: dict[str, Any] | None) -> int:
    return len((raw or {}).get("scopes") or [])
