"""Review sheets for the SFMH pixel set (gate sheets and before/after sheets).

Every pixel shown is rendered by CyberSprite (`preview`); Pillow only lays the
rendered images out on one page and writes labels (composition, no drawing).

  python src/review.py gate <tag> [asset ...]          -> screens/review/<tag>_<group>.png
  python src/review.py before_after <asset> [...]      -> screens/review/before_after_<asset>.png
      (before = _prev/src/csprite/<asset>.csprite, after = src/csprite/<asset>.csprite)

Run from design/pixel with CyberSprite's Python. CyberSprite writes previews only
under its cwd, so the subprocess runs in design/ (parent of pixel/ and screens/).
"""
from __future__ import annotations

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
PIXEL = HERE.parent
DESIGN = PIXEL.parent
ROOT = DESIGN.parent.parent
CSP = ROOT / "CyberSprite" / ".venv" / "Scripts" / "cybersprite.exe"
OUT = DESIGN / "screens" / "review"
WORK = OUT / "_work"
BGS = [("#FAFCFC", "page"), ("#FFFFFF", "surface"), ("#E6F4F5", "soft")]
SCALES = [1, 2, 3]

sys.path.insert(0, str(HERE))
from assets import ASSETS  # noqa: E402


def csp(*args):
    p = subprocess.run([str(CSP), *args], cwd=DESIGN, capture_output=True, text=True, encoding="utf-8")
    out = json.loads(p.stdout)
    if not out.get("ok"):
        raise RuntimeError(p.stdout[:600])
    return out


def render(proj: Path, key: str, scale: int, bg: str | None, layout: str = "frames") -> Path:
    out = WORK / f"{key}.png"
    args = ["-p", str(proj.relative_to(DESIGN)), "preview", "--frames", "0", "--scale", str(scale),
            "--no-inline", "--out", str(out.relative_to(DESIGN))]
    if layout != "frames":
        args += ["--layout", layout]
    if bg:
        args += ["--background", bg]
    csp(*args)
    return out


def renders_for(proj: Path, tag: str, with_review: bool):
    jobs = []
    for bg, bname in BGS:
        for s in SCALES:
            jobs.append((proj, f"{tag}_{bname}_x{s}", s, bg, "frames"))
    if with_review:
        jobs.append((proj, f"{tag}_review", 4, None, "review"))
    return jobs


def run_jobs(jobs):
    """Parallel across projects, sequential within one project.

    CyberSprite's preview renders into <project>/.cybersprite/previews/r<rev>_f0.png and
    then copies to --out, so concurrent previews of the same project race (observed:
    wrong-scale images under the wrong name). Each rendered file is size-checked.
    """
    WORK.mkdir(parents=True, exist_ok=True)
    by_proj: dict[Path, list] = {}
    for j in jobs:
        by_proj.setdefault(j[0], []).append(j)

    def run_proj(js):
        for j in js:
            out = render(*j)
            if j[4] == "frames":
                w, h = Image.open(out).size
                rows = ASSETS.get(j[0].name.removesuffix(".csprite"), {}).get("rows")
                if rows and (w, h) != (len(rows[0]) * j[2], len(rows) * j[2]) and "before" not in j[1]:
                    raise RuntimeError(f"preview size mismatch {out} {w}x{h}")
    with ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(run_proj, by_proj.values()))


FONT = ImageFont.load_default()
INK = (0x0B, 0x2A, 0x3A)
SUB = (0x43, 0x60, 0x6E)


def asset_block(tag: str, label: str, with_review: bool) -> Image.Image:
    """One row: per background, x1 x2 x3 on that background; then CyberSprite review panel."""
    ims = {}
    for _, bname in BGS:
        for s in SCALES:
            ims[(bname, s)] = Image.open(WORK / f"{tag}_{bname}_x{s}.png").convert("RGB")
    rev = Image.open(WORK / f"{tag}_review.png").convert("RGB") if with_review else None
    pad = 6
    groups_w = []
    for _, bname in BGS:
        groups_w.append(sum(ims[(bname, s)].width for s in SCALES) + pad * (len(SCALES) + 1))
    h = max(im.height for im in ims.values()) + pad * 2
    if rev:
        h = max(h, rev.height)
    W = sum(groups_w) + 8 * len(BGS) + (rev.width + 8 if rev else 0)
    blk = Image.new("RGB", (W, h + 14), (255, 255, 255))
    d = ImageDraw.Draw(blk)
    d.text((0, 0), label, fill=INK, font=FONT)
    x = 0
    for (bg, bname), gw in zip(BGS, groups_w):
        rgb = tuple(int(bg[i:i + 2], 16) for i in (1, 3, 5))
        d.rectangle([x, 14, x + gw - 1, 14 + h - 1], fill=rgb, outline=(0xC8, 0xD4, 0xD8))
        xx = x + pad
        for s in SCALES:
            im = ims[(bname, s)]
            blk.paste(im, (xx, 14 + pad))
            xx += im.width + pad
        x += gw + 8
    if rev:
        blk.paste(rev, (x, 14))
    return blk


def stack(blocks, title, out: Path):
    W = max(b.width for b in blocks) + 24
    H = sum(b.height + 10 for b in blocks) + 60
    sheet = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(sheet)
    d.text((12, 8), title, fill=INK, font=FONT)
    legend = ("each row: [page #FAFCFC x1 x2 x3] [surface #FFFFFF x1 x2 x3] [soft #E6F4F5 x1 x2 x3]"
              "  + CyberSprite review panel (1 actual / 2 zoom x4 / 3 silhouette / 4 lightness)")
    d.text((12, 22), legend, fill=SUB, font=FONT)
    y = 42
    for b in blocks:
        sheet.paste(b, (12, y))
        y += b.height + 10
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    print("sheet:", out, sheet.size)


def gate(tag: str, names: list[str]):
    names = names or list(ASSETS)
    jobs = []
    for n in names:
        jobs += renders_for(PIXEL / "src" / "csprite" / f"{n}.csprite", f"{tag}_{n}", True)
    run_jobs(jobs)
    by_group: dict[str, list[str]] = {}
    for n in names:
        g = ASSETS[n]["group"]
        g = "badge" if g == "warning" else g
        g = "logo" if g == "favicon" else g
        by_group.setdefault(g, []).append(n)
    for g, ns in by_group.items():
        blocks = [asset_block(f"{tag}_{n}", n, True) for n in ns]
        stack(blocks, f"{tag} / {g}  (CyberSprite previews; integer scales only)", OUT / f"{tag}_{g}.png")


def before_after(names: list[str], prev_rev: str = "1"):
    jobs = []
    for n in names:
        before = PIXEL / "_prev" / "src" / "csprite" / f"{n}.csprite"
        after = PIXEL / "src" / "csprite" / f"{n}.csprite"
        jobs += renders_for(before, f"ba_before_{n}", True)
        jobs += renders_for(after, f"ba_after_{n}", True)
    run_jobs(jobs)
    for n in names:
        rev_after = csp("-p", str((PIXEL / "src" / "csprite" / f"{n}.csprite").relative_to(DESIGN)),
                        "info")["revision"]
        blocks = [asset_block(f"ba_before_{n}", f"BEFORE  _prev/src/csprite/{n}.csprite  rev {prev_rev}", True),
                  asset_block(f"ba_after_{n}", f"AFTER   src/csprite/{n}.csprite  rev {rev_after}", True)]
        stack(blocks, f"before/after: {n}", OUT / f"before_after_{n}.png")


if __name__ == "__main__":
    cmd, *rest = sys.argv[1:]
    if cmd == "gate":
        gate(rest[0], rest[1:])
    elif cmd == "before_after":
        before_after(rest)
    else:
        raise SystemExit(__doc__)
