import json
import os
import yaramod
import math
import contextlib
import io
import sys
from tqdm import tqdm
from concurrent.futures import ProcessPoolExecutor, as_completed

from pathlib import Path

_PKG = Path(__file__).resolve().parents[2]
_DATA = _PKG / "data" / "processed"
INPUT_FILE = str(_DATA / "rules_dataset_evolution.jsonl")
OUTPUT_FILE = str(_DATA / "rules_metrics_deltas.jsonl")
MAX_WORKERS = 8


def rebuild_rule_source(rule_dict):
    source = f"rule {rule_dict.get('rule_name', 'Rule')} {{\n"
    if 'raw_meta' in rule_dict:
        source += rule_dict['raw_meta'] + "\n"
    if 'raw_strings' in rule_dict:
        source += rule_dict['raw_strings'] + "\n"
    if 'raw_condition' in rule_dict:
        source += rule_dict['raw_condition'] + "\n"
    source += "}\n"
    return source


@contextlib.contextmanager
def suppress_stdout_stderr():
    new_out, new_err = io.StringIO(), io.StringIO()
    old_out, old_err = sys.stdout, sys.stderr
    try:
        sys.stdout, sys.stderr = new_out, new_err
        yield
    finally:
        sys.stdout, sys.stderr = old_out, old_err


class ASTMetricExtractor:
    def __init__(self, rule_source):
        self.ymod = yaramod.Yaramod()
        self.rule = None
        self.node_counts = {}
        self.operators = set()
        self.operands = set()
        self.total_operators = 0
        self.total_operands = 0
        self.decision_points = 0

        try:
            with suppress_stdout_stderr():
                self.yara_file = self.ymod.parse_string(rule_source)
            if self.yara_file and self.yara_file.rules:
                self.rule = self.yara_file.rules[0]
                self._analyze_condition(self.rule.condition)
        except Exception:
            pass

    def _analyze_condition(self, expr):
        if not expr:
            return

        node_type = expr.__class__.__name__
        self.node_counts[node_type] = self.node_counts.get(node_type, 0) + 1

        if node_type in ["AndExpression", "OrExpression", "NotExpression",
                         "GtExpression", "LtExpression", "EqExpression",
                         "StringOffsetExpression", "StringAtExpression"]:
            self.decision_points += 1

        if "Expression" in node_type and node_type not in ["StringExpression", "IntExpression", "BoolExpression"]:
            self.operators.add(node_type)
            self.total_operators += 1
        else:
            self.operands.add(expr.text)
            self.total_operands += 1

        if hasattr(expr, 'left_operand') and expr.left_operand:
            self._analyze_condition(expr.left_operand)
        if hasattr(expr, 'right_operand') and expr.right_operand:
            self._analyze_condition(expr.right_operand)
        if hasattr(expr, 'operand') and expr.operand:
            self._analyze_condition(expr.operand)

    def get_ns(self):
        if not self.rule: return 0
        return len(self.rule.strings)

    def get_mccabe(self):
        return self.decision_points + 1

    def get_rda(self):
        if not self.rule or not self.rule.strings: return 0.0
        score = 0
        for s in self.rule.strings:
            if s.is_plain or s.is_hex:
                modifiers = [m.name for m in s.modifiers] if hasattr(s, 'modifiers') else []
                if "nocase" not in modifiers and "wide" not in modifiers:
                    if len(s.text) >= 4:
                        score += 1
        return score / len(self.rule.strings)

    def get_halstead(self):
        n1 = len(self.operators)
        n2 = len(self.operands)
        N1 = self.total_operators
        N2 = self.total_operands
        n = n1 + n2
        N = N1 + N2
        if n == 0: return 0.0
        return N * math.log2(n)


def process_line(line):
    """Worker: parse one evolution record and return metric row."""
    data = json.loads(line)

    parent_source = rebuild_rule_source(data["RawParent"])
    child_source = rebuild_rule_source(data["RawChild"])

    parent_metrics = ASTMetricExtractor(parent_source)
    child_metrics = ASTMetricExtractor(child_source)

    if not parent_metrics.rule or not child_metrics.rule:
        return None  # yaramod parse failed

    delta_ns = child_metrics.get_ns() - parent_metrics.get_ns()
    delta_m = child_metrics.get_mccabe() - parent_metrics.get_mccabe()
    delta_rda = child_metrics.get_rda() - parent_metrics.get_rda()
    delta_v = child_metrics.get_halstead() - parent_metrics.get_halstead()

    all_node_types = set(parent_metrics.node_counts.keys()).union(set(child_metrics.node_counts.keys()))
    node_deltas = {}
    for node in all_node_types:
        p_count = parent_metrics.node_counts.get(node, 0)
        c_count = child_metrics.node_counts.get(node, 0)
        if c_count - p_count != 0:
            node_deltas[node] = c_count - p_count

    return {
        "RepoName": data["RepoName"],
        "RuleName": data["RuleName"],
        "CommitSha": data["CommitSha"],
        "Timestamp": data["Timestamp"],
        "Author": data["Author"],
        "Message": data.get("Message", ""),
        "Delta_Time_Seconds": data["Delta_Time_Seconds"],
        "Metrics_Parent": {
            "Ns": parent_metrics.get_ns(),
            "M": parent_metrics.get_mccabe(),
            "RDA": parent_metrics.get_rda(),
            "V": parent_metrics.get_halstead()
        },
        "Metrics_Child": {
            "Ns": child_metrics.get_ns(),
            "M": child_metrics.get_mccabe(),
            "RDA": child_metrics.get_rda(),
            "V": child_metrics.get_halstead()
        },
        "Deltas": {
            "Delta_Ns": delta_ns,
            "Delta_M": delta_m,
            "Delta_RDA": delta_rda,
            "Delta_V": delta_v,
            "Abs_Delta_M": abs(delta_m),
            "Abs_Delta_V": abs(delta_v)
        },
        "AST_Node_Mutations": node_deltas
    }


def extract_deltas_parallel():
    if not os.path.exists(INPUT_FILE):
        print(f" Missing {INPUT_FILE}.")
        return

    print(" Loading evolution JSONL...")
    with open(INPUT_FILE, 'r', encoding='utf-8') as f:
        lines = f.readlines()

    total_lines = len(lines)
    print(f" AST extraction ({MAX_WORKERS} workers, {total_lines} transitions)...")

    # truncate output at start
    with open(OUTPUT_FILE, 'w', encoding='utf-8') as f_out:
        with ProcessPoolExecutor(max_workers=MAX_WORKERS) as executor:
            
            futures = {executor.submit(process_line, line): line for line in lines}

            for future in tqdm(as_completed(futures), total=total_lines, desc="Analyse AST"):
                try:
                    result = future.result()
                    if result:  # skip failed parses
                        f_out.write(json.dumps(result) + "\n")
                except Exception as e:
                    pass

    print(f" Wrote metrics to {OUTPUT_FILE}")


if __name__ == "__main__":
    # multiprocessing guard on Windows/macOS
    extract_deltas_parallel()