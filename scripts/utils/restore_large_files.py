"""Restore the large processed datasets shipped compressed and split under data/large/.

Four files exceed GitHub's 50 MB soft limit as raw JSONL/CSV, so they are shipped gzip-compressed
under data/large/, and the two largest are further split into <45 MB parts (plain byte
concatenation of the .gz file -- joining the parts byte-for-byte reproduces the original .gz
file exactly, no special multi-part format involved). This script joins each file's parts (if
any), gunzips it into data/processed/, and checks the restored file's raw SHA-256 against the
table in DATA.md.

Restore everything with one command:
    python scripts/utils/restore_large_files.py

Usage
-----
    python scripts/utils/restore_large_files.py [--out-dir DIR] [--files NAME [NAME ...]]
    python scripts/utils/restore_large_files.py --self-test
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import logging
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from paths import PACKAGE_ROOT, PROCESSED_DIR  # noqa: E402

logger = logging.getLogger(__name__)

LARGE_DIR = PACKAGE_ROOT / "data" / "large"
DATA_MD = PACKAGE_ROOT / "DATA.md"

# Every large file lives under data/large/ as "<name>.gz", optionally split into
# "<name>.gz.partNNN" pieces (in filename order) when the whole .gz exceeds ~45 MB.
LARGE_FILES = (
    "rules_dataset_evolution.jsonl",
    "rules_metrics_deltas_fixed.jsonl",
    "yara_history_fast.csv",
    "rule_revision_index.jsonl",
)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 24), b""):
            digest.update(chunk)
    return digest.hexdigest()


def expected_hashes(data_md_path: Path) -> dict[str, str]:
    """Parse the "Relative path | Size | SHA-256" table in DATA.md into
    {filename: sha256}, keyed by the basename under data/processed/."""
    text = data_md_path.read_text(encoding="utf-8")
    pairs = re.findall(r"`data/processed/([^`]+)`[^|]*\|[^|]*\|\s*`([0-9a-f]{64})`", text)
    return dict(pairs)


def gz_parts(name: str, large_dir: Path) -> list[Path]:
    """Return this file's .gz part paths in order, or [the whole .gz] if it was not split."""
    whole = large_dir / f"{name}.gz"
    parts = sorted(large_dir.glob(f"{name}.gz.part*"))
    if parts:
        return parts
    if whole.exists():
        return [whole]
    raise FileNotFoundError(f"no {name}.gz or {name}.gz.part* under {large_dir}")


def restore_one(name: str, large_dir: Path, out_dir: Path, expected: dict[str, str]) -> dict[str, object]:
    parts = gz_parts(name, large_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    joined_gz = out_dir / f"{name}.gz"
    with joined_gz.open("wb") as dst:
        for part in parts:
            with part.open("rb") as src:
                shutil.copyfileobj(src, dst, 1 << 24)
    raw_path = out_dir / name
    with gzip.open(joined_gz, "rb") as src, raw_path.open("wb") as dst:
        shutil.copyfileobj(src, dst, 1 << 24)
    joined_gz.unlink()  # the joined .gz is a working intermediate, not a deliverable
    actual_sha = sha256_of(raw_path)
    expected_sha = expected.get(name)
    ok = actual_sha == expected_sha
    if not ok:
        logger.error("%s: SHA-256 mismatch (expected %s, got %s)", name, expected_sha, actual_sha)
    return {"name": name, "parts": len(parts), "path": str(raw_path), "bytes": raw_path.stat().st_size,
            "sha256": actual_sha, "expected_sha256": expected_sha, "matches_DATA_md": ok}


def self_test() -> None:
    """Build a tiny synthetic file, gzip it, split the gzip into three parts, restore it through
    the same join+gunzip path this script uses, and assert the restored bytes and hash match --
    then corrupt one part and assert the mismatch is caught, not silently accepted."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        large_dir = tmp / "data" / "large"
        out_dir = tmp / "data" / "processed"
        large_dir.mkdir(parents=True)

        payload = (b"hello world\n" * 5000)  # enough bytes to split into >1 part meaningfully
        raw_path = tmp / "toy.jsonl"
        raw_path.write_bytes(payload)
        expected_sha = sha256_of(raw_path)

        gz_path = large_dir / "toy.jsonl.gz"
        with raw_path.open("rb") as src, gzip.open(gz_path, "wb", compresslevel=6) as dst:
            shutil.copyfileobj(src, dst)
        gz_bytes = gz_path.read_bytes()
        gz_path.unlink()
        third = max(1, len(gz_bytes) // 3)
        for i, start in enumerate(range(0, len(gz_bytes), third)):
            (large_dir / f"toy.jsonl.gz.part{i:03d}").write_bytes(gz_bytes[start:start + third])

        result = restore_one("toy.jsonl", large_dir, out_dir, {"toy.jsonl": expected_sha})
        assert result["parts"] == 3, result
        assert result["matches_DATA_md"] is True, result
        assert (out_dir / "toy.jsonl").read_bytes() == payload, "restored bytes differ from the original"

        # Negative control: corrupt one part and confirm the hash check catches it rather than
        # reporting a false "matches_DATA_md": True.
        part0 = large_dir / "toy.jsonl.gz.part000"
        corrupted = bytearray(part0.read_bytes())
        corrupted[0] ^= 0xFF
        part0.write_bytes(bytes(corrupted))
        try:
            bad_result = restore_one("toy.jsonl", large_dir, out_dir, {"toy.jsonl": expected_sha})
        except Exception:
            bad_result = {"matches_DATA_md": False}
        assert bad_result.get("matches_DATA_md") is not True, (
            "corrupted part must not report as matching DATA.md"
        )

    logger.info("self-test passed: split-part join + gunzip round-trips exactly and matches its "
                "SHA-256, and a corrupted part is caught rather than silently accepted")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--large-dir", type=Path, default=LARGE_DIR, help="directory holding the .gz / .gz.part* files")
    parser.add_argument("--out-dir", type=Path, default=PROCESSED_DIR,
                         help="where to write the restored raw files (default: data/processed/)")
    parser.add_argument("--data-md", type=Path, default=DATA_MD, help="DATA.md, for the expected SHA-256 table")
    parser.add_argument("--files", nargs="+", default=list(LARGE_FILES),
                         help="which large files to restore (default: all four)")
    parser.add_argument("--log-level", default="INFO")
    parser.add_argument("--self-test", action="store_true", help="run the self-test and exit")
    args = parser.parse_args()
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.self_test:
        self_test()
        return

    expected = expected_hashes(args.data_md)
    results = []
    for name in args.files:
        logger.info("restoring %s", name)
        results.append(restore_one(name, args.large_dir, args.out_dir, expected))
        logger.info("%s: %s bytes, matches_DATA_md=%s", name, results[-1]["bytes"], results[-1]["matches_DATA_md"])

    if not all(r["matches_DATA_md"] for r in results):
        logger.error("one or more restored files failed their SHA-256 check")
        sys.exit(1)
    logger.info("all %d file(s) restored and verified against DATA.md", len(results))


if __name__ == "__main__":
    main()
