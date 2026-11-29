"""Rebuild the staging copy of the SFMH site with the pixel-art skin (WP-M6-01, staging only).

  .venv/Scripts/python.exe design/staging/build_staging.py

From scratch, every run (idempotent):
  1. design/staging/site/ := copy of site_repo/ without .git (HTML untouched; site_repo is only read)
  2. assets/pixel/*.png  := latest design/pixel/png/*.png ; favicon.ico -> site root
  3. assets/sfmh.css     := production sfmh.css with its first :root block replaced by
                            design/tokens/tokens.css, then skin.css, then pixel.css appended
Writes design/staging/build_manifest.json (inputs/outputs with sha256) for traceability.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SFMH = HERE.parents[1]
PROD = SFMH / "site_repo"
SITE = HERE / "site"
PIXEL_SRC = SFMH / "design" / "pixel" / "png"
TOKENS = SFMH / "design" / "tokens"
LAYERS = [TOKENS / "skin.css", TOKENS / "pixel.css"]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def replace_root(css: str, root_block: str) -> str:
    m = re.search(r"(?m)^:root\s*\{[^{}]*\}", css)
    if not m:
        raise SystemExit("no top-level :root block in production sfmh.css")
    return css[:m.start()] + root_block.strip() + css[m.end():]


def build_css() -> str:
    prod = (PROD / "assets" / "sfmh.css").read_text(encoding="utf-8")
    tokens = (TOKENS / "tokens.css").read_text(encoding="utf-8")
    root = re.search(r":root\s*\{[^{}]*\}", tokens).group(0)
    parts = ["/* STAGING BUILD (design/staging/build_staging.py). Production sfmh.css + tokens.css :root"
             " + skin.css + pixel.css. Do not edit; rebuild. */",
             replace_root(prod, root).rstrip()]
    for layer in LAYERS:
        parts.append(f"\n/* ===== {layer.name} ===== */\n" + layer.read_text(encoding="utf-8").strip())
    return "\n".join(parts) + "\n"


def main() -> int:
    if SITE.exists():
        shutil.rmtree(SITE)
    shutil.copytree(PROD, SITE, ignore=shutil.ignore_patterns(".git"))
    pixel_dst = SITE / "assets" / "pixel"
    pixel_dst.mkdir(parents=True)
    pngs = sorted(PIXEL_SRC.glob("*.png"))
    for p in pngs:
        shutil.copy2(p, pixel_dst / p.name)
    shutil.copy2(PIXEL_SRC / "favicon.ico", SITE / "favicon.ico")
    css = build_css()
    (SITE / "assets" / "sfmh.css").write_text(css, encoding="utf-8", newline="\n")

    manifest = {
        "inputs": {str(p.relative_to(SFMH)).replace("\\", "/"): sha(p) for p in
                   [PROD / "assets" / "sfmh.css", TOKENS / "tokens.css", *LAYERS, PIXEL_SRC / "favicon.ico", *pngs]},
        "outputs": {"assets/sfmh.css": sha(SITE / "assets" / "sfmh.css"),
                    "assets/pixel": {"files": len(pngs),
                                     "bytes": sum(p.stat().st_size for p in pixel_dst.glob("*.png"))},
                    "favicon.ico": sha(SITE / "favicon.ico")},
        "html_changes": [],
    }
    (HERE / "build_manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n",
                                              encoding="utf-8", newline="\n")
    print(f"staging rebuilt: {len(pngs)} PNGs ({manifest['outputs']['assets/pixel']['bytes']:,} bytes), "
          f"sfmh.css {len(css.encode()):,} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
