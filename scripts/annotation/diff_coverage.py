"""For each annotation diff file: how many files the commit touched, how many patches the file shows, and
how many touched rule files have no patch (a check for commits whose diff text lists more touched
rule files than it actually shows patches for)."""
import re
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
root = PACKAGE_ROOT / "data" / "annotations" / "round2" / "commits"
short = []
for p in sorted(root.glob("*.diff")):
    t = p.read_text(encoding="utf-8", errors="replace")
    touched = int(m.group(1)) if (m := re.search(r"# Files touched: (\d+)", t)) else -1
    listed = re.findall(r"^#   (?:added|modified|removed|renamed): (.+?) \(", t, flags=re.M)
    rule_files = [f for f in listed if f.lower().endswith((".yar", ".yara"))]
    patches = len(re.findall(r"^\+\+\+ b/", t, flags=re.M))
    if patches < len(rule_files):
        short.append((p.name, touched, len(rule_files), patches))
print(f"{len(short)} of {len(list(root.glob('*.diff')))} diff files show fewer patches than files touched")
for name, touched, rules, patches in short[:100]:
    print(f"  {name}: touched={touched} rule_files={rules} patches_shown={patches}")
