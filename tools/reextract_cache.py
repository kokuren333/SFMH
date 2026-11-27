"""Re-extract text.txt for cached PDF source versions (after an extractor fix).

The source_version ID depends on URL + raw content hash, so it is unchanged;
only the derived text is rebuilt. Usage: python -I tools/reextract_cache.py [--data-dir DIR]
"""
import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness import util
from harness.sources.extract_text import extract_pdf


def main(argv=None):
    util.utf8_stdio()
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(util.ROOT / "data"))
    args = parser.parse_args(argv)
    changed = 0
    for raw_path in sorted(Path(args.data_dir, "cache").glob("sv_*/raw.bin")):
        raw = raw_path.read_bytes()
        if not raw.startswith(b"%PDF"):
            continue
        text_path = raw_path.with_name("text.txt")
        try:
            text, meta = extract_pdf(raw)
        except ValueError as exc:
            print(f"{raw_path.parent.name}: FAILED {exc}")
            continue
        old = text_path.read_text(encoding="utf-8") if text_path.exists() else ""
        if old != text:
            util.atomic_write_text(text_path, text)
            meta_path = raw_path.with_name("meta.json")
            if meta_path.exists():
                record = util.read_json(meta_path)
                record.update({"pdf_engine": meta.get("pdf_engine"), "text_reextracted_at": util.now_iso()})
                util.atomic_write_json(meta_path, record)
            changed += 1
            print(f"{raw_path.parent.name}: re-extracted ({len(old)} -> {len(text)} chars, {meta.get('pdf_engine')})")
    print(f"changed={changed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
