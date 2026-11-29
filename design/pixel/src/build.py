"""Build the SFMH pixel asset set through CyberSprite.

Run with CyberSprite's Python (has Pillow):
  ..\\..\\..\\CyberSprite\\.venv\\Scripts\\python.exe src\\build.py          (full build)
  ..\\..\\..\\CyberSprite\\.venv\\Scripts\\python.exe src\\build.py --sheet  (contact sheet from grids only)

Per asset: `cybersprite new` (fixed 13-entry palette) -> `op draw_rows` (sym rows)
-> `validate` -> `export image --color-mode indexed`. Projects are kept in
src/csprite/<name>.csprite so each asset can be opened/edited in CyberSprite.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIXEL = HERE.parent                      # sfmh/design/pixel
DESIGN = PIXEL.parent                    # sfmh/design
ROOT = DESIGN.parent.parent              # kokuren_future
CSP = ROOT / "CyberSprite" / ".venv" / "Scripts" / "cybersprite.exe"
PNG_DIR = PIXEL / "png"
PROJ_DIR = HERE / "csprite"
ARGS_DIR = PIXEL / "build"
SHEET = DESIGN / "screens" / "contact_sheet.png"
BUDGET = 300 * 1024

sys.path.insert(0, str(HERE))
from canvas import PALETTE, SYMBOLS, WARNING_SYMBOLS  # noqa: E402
from assets import ASSETS  # noqa: E402

SYM_CHARS = "0123456789abcdefghijklmnopqrstuvwxyz"
PAL_JSON = json.dumps([hexv for _, hexv, _ in PALETTE])


def check_assets():
    for name, a in ASSETS.items():
        rows = a["rows"]
        w = len(rows[0])
        assert all(len(r) == w for r in rows), name
        used = set("".join(rows))
        bad = used - set(SYMBOLS)
        assert not bad, f"{name}: unknown symbols {bad}"
        if a["group"] != "warning":
            assert not (used & WARNING_SYMBOLS), f"{name}: warning red outside warning asset"


def to_sym(rows):
    return ["".join("." if ch == "." else SYM_CHARS[SYMBOLS[ch]] for ch in r) for r in rows]


def csp(*args):
    p = subprocess.run([str(CSP), *args], cwd=PIXEL, capture_output=True, text=True, encoding="utf-8")
    try:
        out = json.loads(p.stdout)
    except json.JSONDecodeError:
        raise RuntimeError(f"cybersprite {' '.join(args)} failed: {p.stdout}\n{p.stderr}")
    if p.returncode != 0 or not out.get("ok"):
        raise RuntimeError(f"cybersprite {' '.join(args)} -> {p.returncode}: {p.stdout[:800]}")
    return out


def build_one(name):
    a = ASSETS[name]
    rows = a["rows"]
    w, h = len(rows[0]), len(rows)
    proj = PROJ_DIR / f"{name}.csprite"
    if proj.exists():
        shutil.rmtree(proj)
    rel = lambda p: str(p.relative_to(PIXEL))  # noqa: E731
    csp("new", rel(proj), "--size", f"{w}x{h}", "--palette", PAL_JSON, "--name", name)
    args = {"layer": "L1", "frame": 0, "x": 0, "y": 0, "format": "sym", "rows": to_sym(rows)}
    af = ARGS_DIR / f"{name}.json"
    af.write_text(json.dumps(args), encoding="utf-8")
    csp("-p", rel(proj), "op", "draw_rows", "--args-file", rel(af), "--preview", "none",
        "--label", f"paint {name}")
    v = csp("-p", rel(proj), "validate")["result"]
    out = PNG_DIR / f"{name}.png"
    e = csp("-p", rel(proj), "export", "image", "--out", rel(out), "--color-mode", "indexed")
    er = e["result"]
    if not (er.get("validation_ok") is True and er.get("verified") is True):
        raise RuntimeError(f"{name}: export not verified: {json.dumps(er)[:600]}")
    f = dict(er["files"][0])
    f["validation_ok"] = er["validation_ok"]
    f["verified"] = er["verified"]
    f["revision"] = e.get("revision")
    return name, v, f


def make_ico():
    from PIL import Image
    imgs = [Image.open(PNG_DIR / f"favicon-{s}.png").convert("RGBA") for s in (16, 32)]
    big = Image.open(PNG_DIR / "logo-square-48.png").convert("RGBA")
    out = PNG_DIR / "favicon.ico"
    # Pillow drops ICO sizes larger than the base image, so the base must be the 48px one
    # (previously imgs[1] was the base and the 48px entry was silently missing).
    big.save(out, format="ICO", sizes=[(16, 16), (32, 32), (48, 48)],
             append_images=[imgs[0], imgs[1]])
    from PIL import IcoImagePlugin  # noqa: F401
    got = Image.open(out).info.get("sizes")
    assert got == {(16, 16), (32, 32), (48, 48)}, got
    for s, src in ((16, imgs[0]), (32, imgs[1]), (48, big)):
        ic = Image.open(out)
        ic.size = (s, s)
        assert ic.convert("RGBA").tobytes() == src.tobytes(), f"ico {s}px differs from PNG"
    return out


GROUP_TITLES = [
    ("logo", "Logo"), ("favicon", "Favicon"), ("icon", "UI icons 16x16"),
    ("type", "Type icons 16x16"), ("badge", "Badges 12x12 (always with a text label)"),
    ("warning", "Warning badges (red = harm/warning only)"), ("motif", "Motifs"),
    ("empty", "Empty states 64x48"),
]


def contact_sheet(from_png: bool):
    from PIL import Image, ImageDraw, ImageFont
    rgb = {sym: hexv for sym, hexv, _ in PALETTE}

    def img_of(name):
        if from_png:
            return Image.open(PNG_DIR / f"{name}.png").convert("RGBA")
        rows = ASSETS[name]["rows"]
        im = Image.new("RGBA", (len(rows[0]), len(rows)), (0, 0, 0, 0))
        for y, r in enumerate(rows):
            for x, ch in enumerate(r):
                if ch != ".":
                    hx = rgb[ch]
                    im.putpixel((x, y), tuple(int(hx[i:i + 2], 16) for i in (1, 3, 5)) + (255,))
        return im

    font = ImageFont.load_default()
    W = 1500
    pad = 14
    blocks = []
    y = pad
    sheet_items = []
    for g, title in GROUP_TITLES:
        names = [n for n, a in ASSETS.items() if a["group"] == g]
        if not names:
            continue
        sheet_items.append(("title", title, y))
        y += 22
        x = pad
        row_h = 0
        for n in names:
            im = img_of(n)
            w, h = im.size
            cell_w = max(w * 1 + 6 + w * 3, len(n) * 6 + 4) + 18
            cell_h = h * 3 + 18
            if x + cell_w > W - pad:
                x = pad
                y += row_h + 10
                row_h = 0
            sheet_items.append(("asset", n, im, x, y))
            x += cell_w
            row_h = max(row_h, cell_h)
        y += row_h + 18
    H = y + pad
    sheet = Image.new("RGBA", (W, H), (255, 255, 255, 255))
    d = ImageDraw.Draw(sheet)
    for it in sheet_items:
        if it[0] == "title":
            _, title, ty = it
            d.rectangle([0, ty - 4, W, ty + 14], fill=(0xEE, 0xF6, 0xF8))
            d.text((pad, ty), title, fill=(0x0B, 0x2A, 0x3A), font=font)
            continue
        _, n, im, x, yy = it
        w, h = im.size
        # 1x on white, 3x on board
        sheet.alpha_composite(im, (x, yy + h * 2))
        bx = x + w + 6
        d.rectangle([bx - 2, yy - 2, bx + w * 3 + 1, yy + h * 3 + 1], fill=(0xEE, 0xF6, 0xF8))
        sheet.alpha_composite(im.resize((w * 3, h * 3), Image.NEAREST), (bx, yy))
        d.text((x, yy + h * 3 + 4), n, fill=(0x43, 0x60, 0x6E), font=font)
    SHEET.parent.mkdir(parents=True, exist_ok=True)
    out = SHEET if from_png else SHEET.with_name("contact_sheet_draft.png")
    sheet.convert("RGB").save(out)
    print("sheet:", out, sheet.size)


def main():
    check_assets()
    if "--sheet" in sys.argv:
        contact_sheet(from_png=False)
        return
    PNG_DIR.mkdir(parents=True, exist_ok=True)
    PROJ_DIR.mkdir(parents=True, exist_ok=True)
    ARGS_DIR.mkdir(parents=True, exist_ok=True)
    for old in PNG_DIR.glob("*"):
        old.unlink()
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(build_one, ASSETS))
    ico = make_ico()
    entries = []
    total = 0
    for name, v, f in results:
        a = ASSETS[name]
        b = (PNG_DIR / f"{name}.png").stat().st_size
        total += b
        entries.append({
            "name": name,
            "file": f"png/{name}.png",
            "group": a["group"],
            "width": f["width"],
            "height": f["height"],
            "use": a["use"],
            "display_scales": a["scales"],
            "method": "cybersprite",
            "method_detail": "grid authored in src/assets.py; painted with CyberSprite op draw_rows, "
                             "validated and exported (indexed PNG) by CyberSprite",
            "cybersprite_project": f"src/csprite/{name}.csprite",
            "validation": {"ok": v["ok"], **v["counts"]},
            "issues": sorted({i["rule"] for i in v.get("issues", [])}),
            "export": {"validation_ok": f["validation_ok"], "verified": f["verified"],
                       "revision": f["revision"], "sha256": f.get("sha256")},
            "bytes": b,
        })
    ib = ico.stat().st_size
    total += ib
    entries.append({
        "name": "favicon", "file": "png/favicon.ico", "group": "favicon", "width": 48, "height": 48,
        "sizes": [16, 32, 48], "use": "マルチサイズ favicon.ico（16=favicon-16, 32=favicon-32, 48=logo-square-48）",
        "display_scales": [1], "method": "code",
        "method_detail": "Pillow packs the CyberSprite-exported PNGs into ICO (src/build.py make_ico)",
        "bytes": ib,
    })
    manifest = {
        "set": "SFMH pixel assets — Circuit White",
        "palette": [{"symbol": s, "hex": h, "name": n} for s, h, n in PALETTE],
        "rules": [
            "image-rendering: pixelated; integer scale only (R-13-5)",
            "decoration and wayfinding only; never inside article body or data figures (R-13-4)",
            "badges always paired with an HTML text label (R-13-7)",
            "red (#C62828/#FDECEC) only in warning assets (R-13-10)",
        ],
        "assets": entries,
        "total_bytes": total,
        "budget_bytes": BUDGET,
        "within_budget": total <= BUDGET,
    }
    (PIXEL / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    contact_sheet(from_png=True)
    bad = [e["name"] for e in entries if e.get("validation", {}).get("ok") is False]
    unver = [e["name"] for e in entries if "export" in e and not (e["export"]["validation_ok"] and e["export"]["verified"])]
    print(f"export unverified: {unver}")
    print(f"assets: {len(entries)}  total: {total} bytes  budget ok: {total <= BUDGET}  invalid: {bad}")


if __name__ == "__main__":
    main()
