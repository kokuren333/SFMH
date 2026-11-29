"""Mechanical checks of the staging skin -> design/screens/staging_checks.md (exit 1 on any failure).

  .venv/Scripts/python.exe design/staging/check_staging.py

(a) contrast + warning whitelist: design/tokens/check_contrast.py --scan-css on the final sfmh.css,
    plus harness/site/checks.py check_warning_colors (the production gate), plus: badge-warning-* images
    (the only red PNGs) only in rules whose subject carries a whitelisted warning class.
(b) R-13-4 on the rendered DOM (headless Edge over CDP, computed styles incl. ::before/::after) for every
    page of the staging site at 1440 and 390 px: no element whose own box or pseudo-element shows an
    image under assets/pixel/ lies inside the article body text region or a figure region (FORBIDDEN).
(c) R-13-5: for every pixel image found in (b) the computed background-size is k x native PNG size with
    one integer k >= 1 for both axes, and image-rendering is pixelated.
(d) R-13-7: every badge-* image sits on an element that is rendered and has its own non-empty text.
(e) total bytes of assets/pixel <= 300,000 (R-13-8, KB = 1000 bytes as in the build gate).
(f) no external URL: harness check_css_resources on the final CSS and check_external_resources on every
    HTML page; every staging HTML file is byte-identical to site_repo (HTML changes = 0).
"""

from __future__ import annotations

import json
import re
import struct
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
SFMH = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SFMH))
import cdp  # noqa: E402
from harness.site import checks as gate  # noqa: E402

SITE = HERE / "site"
PROD = SFMH / "site_repo"
CSS = SITE / "assets" / "sfmh.css"
PIXEL_CSS = SFMH / "design" / "tokens" / "pixel.css"
TOKENS_JSON = SFMH / "design" / "tokens" / "tokens.json"
OUT = SFMH / "design" / "screens" / "staging_checks.md"
BUDGET = 300_000
WIDTHS = (1440, 390)

# Article body text region and figure (data) region. Everything a reader reads as the article's prose,
# and every figure / table / numeric box. Pixel art must not appear on or inside any of these.
FORBIDDEN = [
    # body text
    ".synopsis-chapter", ".chapter", ".module-page", ".text-block.prose", "[data-block]", ".claim",
    ".claim-tags", ".glossary-item > dd", "q", "blockquote", ".item-list", ".harm", ".harm-insufficient",
    ".caveat-disagree", ".number-record",
    # figures / data
    "figure", ".fig", ".fig-svg", "svg", "table", ".table-frame", ".data-table", ".key-numbers",
    ".key-number", ".fig-alt", ".fig-note", ".dx-items", "canvas",
]

JS = r"""
(() => {
  const FORBIDDEN = %s;
  const sel = FORBIDDEN.join(",");
  const hits = [];
  const urlRe = /url\("?([^")]*assets\/pixel\/([^")\/]+\.png))"?\)/g;
  const desc = e => e.tagName.toLowerCase() + (e.id ? "#" + e.id : "") +
      (e.classList.length ? "." + [...e.classList].join(".") : "") +
      (e.getAttribute("href") ? `[href="${e.getAttribute("href")}"]` : "");
  for (const e of document.querySelectorAll("body *")) {
    const imgs = [];
    if (e.tagName === "IMG" && /assets\/pixel\//.test(e.src)) imgs.push([null, e.src.split("/").pop(), null]);
    for (const pseudo of [null, "::before", "::after"]) {
      const cs = getComputedStyle(e, pseudo);
      if (pseudo && (cs.content === "none" || cs.content === "normal" || cs.display === "none")) continue;
      for (const prop of ["backgroundImage", "content", "listStyleImage", "borderImageSource", "maskImage"]) {
        const v = cs[prop] || "";
        for (const m of v.matchAll(urlRe)) imgs.push([pseudo, m[2], prop, cs.backgroundSize, cs.imageRendering]);
      }
    }
    if (!imgs.length) continue;
    const r = e.getBoundingClientRect();
    const host = e.closest(sel);
    for (const [pseudo, name, prop, size, rendering] of imgs) {
      hits.push({el: desc(e), pseudo, name, prop, size, rendering,
                 rendered: r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== "hidden",
                 text: (e.innerText || "").replace(/\s+/g, " ").trim().slice(0, 40),
                 forbidden: host ? desc(host) : null});
    }
  }
  return hits;
})()
"""


def norm_el(el: str) -> str:
    """Group report rows: external hrefs -> [href^="http"], relative prefixes dropped."""
    def sub(m):
        href = m.group(1)
        if re.match(r"https?:", href):
            return '[href^="http"]'
        rest = re.sub(r"^(?:/sfmh-site/|\./|\.\./)*", "", href)
        return f'[href$="{rest}"]' if rest else '[href=root]'
    return re.sub(r'\[href="([^"]*)"\]', sub, el)


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()[:24]
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"not a PNG: {path}")
    return struct.unpack(">II", data[16:24])


def check_a() -> tuple[list[str], list[str]]:
    lines, fails = [], []
    r = subprocess.run([sys.executable, str(SFMH / "design" / "tokens" / "check_contrast.py"),
                        "--scan-css", str(CSS)], capture_output=True, text=True, encoding="utf-8")
    out = r.stdout.strip().splitlines()
    lines += [f"    {l}" for l in out[-6:]]
    if r.returncode != 0:
        fails.append("check_contrast.py failed")
    css = CSS.read_text(encoding="utf-8")
    try:
        gate.check_warning_colors(css)
        lines.append("    harness check_warning_colors (production gate): OK")
    except Exception as exc:  # BuildError
        fails.append(f"check_warning_colors: {exc}")
    whitelist = set(json.loads(TOKENS_JSON.read_text(encoding="utf-8"))["warning"]["whitelist_classes"])
    bad = 0
    body = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", body):
        if "badge-warning-" not in m.group(2):
            continue
        for item in m.group(1).split(","):
            subject = re.split(r"\s+|[>+~]", re.sub(r"::?(before|after)\b", "", item.strip()))[-1]
            if not whitelist.intersection(re.findall(r"\.([\w-]+)", subject)):
                bad += 1
                fails.append(f"badge-warning image outside whitelist: {item.strip()}")
    lines.append(f"    badge-warning-* (red PNG) rules outside the warning whitelist: {bad}")
    lines.append(f"    raw color literals in pixel.css: "
                 f"{len(re.findall(r'#[0-9a-fA-F]{3,8}\b|rgb|hsl', re.sub(r'/\*.*?\*/', '', PIXEL_CSS.read_text(encoding='utf-8'), flags=re.S)))}")
    return lines, fails


def main() -> int:
    native = {p.name: png_size(p) for p in (SITE / "assets" / "pixel").glob("*.png")}
    pages = sorted(str(p.parent.relative_to(SITE)).replace("\\", "/") for p in SITE.rglob("index.html"))
    pages = [("" if p == "." else p + "/") for p in pages] + ["404.html"]
    fails: dict[str, list[str]] = defaultdict(list)
    report: dict[str, list[str]] = defaultdict(list)

    a_lines, a_fails = check_a()
    report["a"] += a_lines
    fails["a"] += a_fails

    usage: dict[tuple, set] = defaultdict(set)   # (selector-ish, name, size) -> pages
    total_hits = 0
    pages_with_pixel = 0
    with cdp.edge() as page, cdp.serve(SITE) as base:
        for path in pages:
            for w in WIDTHS:
                page.goto(base + path, w)
                hits = page.evaluate(JS % json.dumps(FORBIDDEN))
                total_hits += len(hits)
                pages_with_pixel += bool(hits)
                for h in hits:
                    where = f"{path or '/'} @{w}: {h['el']}{h['pseudo'] or ''} -> {h['name']}"
                    usage[(norm_el(h["el"]) + (h["pseudo"] or ""), h["name"], h["size"])].add(f"{path or '/'}@{w}")
                    if h["forbidden"]:
                        fails["b"].append(f"{where} inside {h['forbidden']}")
                    # (c)
                    nw, nh = native.get(h["name"], (0, 0))
                    m = re.fullmatch(r"(\d+(?:\.\d+)?)px (\d+(?:\.\d+)?)px", h["size"] or "")
                    ok = False
                    if m and nw and nh:
                        sw, sh = float(m.group(1)), float(m.group(2))
                        k = sw / nw
                        ok = k >= 1 and k == int(k) and sh == k * nh
                    if not ok:
                        fails["c"].append(f"{where} background-size {h['size']!r} vs native {nw}x{nh}")
                    if h["rendering"] != "pixelated":
                        fails["c"].append(f"{where} image-rendering {h['rendering']!r}")
                    # (d)
                    if h["name"].startswith("badge-") and not (h["rendered"] and h["text"]):
                        fails["d"].append(f"{where} has no visible text label")
    report["b"].append(f"    pages: {len(pages)} x widths {WIDTHS} = {len(pages) * len(WIDTHS)} renders; "
                       f"pixel images found: {total_hits} (on {pages_with_pixel} renders); inside forbidden region: {len(fails['b'])}")
    report["b"].append("    forbidden region selectors: " + ", ".join(f"`{s}`" for s in FORBIDDEN))
    badge_hits = sum(len(v) for k, v in usage.items() if k[1].startswith("badge-"))
    report["c"].append(f"    images checked: {total_hits}; non-integer / non-pixelated: {len(fails['c'])}")
    report["d"].append(f"    badge placements checked: {badge_hits}; without visible text: {len(fails['d'])}")

    pixel_bytes = sum(p.stat().st_size for p in (SITE / "assets" / "pixel").iterdir())
    report["e"].append(f"    assets/pixel: {len(native)} files, {pixel_bytes:,} bytes (budget {BUDGET:,})")
    if pixel_bytes > BUDGET:
        fails["e"].append("over budget")

    css = CSS.read_text(encoding="utf-8")
    try:
        gate.check_css_resources(css, "staging sfmh.css")
    except Exception as exc:
        fails["f"].append(str(exc))
    html_files = sorted(SITE.rglob("*.html"))
    changed = []
    for f in html_files:
        try:
            gate.check_external_resources(f.read_text(encoding="utf-8"), ".html", str(f.relative_to(SITE)))
        except Exception as exc:
            fails["f"].append(f"{f.relative_to(SITE)}: {exc}")
        prod = PROD / f.relative_to(SITE)
        if not prod.exists() or prod.read_bytes() != f.read_bytes():
            changed.append(str(f.relative_to(SITE)))
    urls = re.findall(r"url\(\s*['\"]?([^'\")]+)", re.sub(r"/\*.*?\*/", "", PIXEL_CSS.read_text(encoding="utf-8"), flags=re.S))
    nonlocal_urls = [u for u in urls if not u.startswith("pixel/")]
    report["f"].append(f"    url() in pixel.css: {len(urls)}, all `pixel/<name>.png`: {not nonlocal_urls}; "
                       f"external resources in CSS/HTML: {len(fails['f'])}")
    report["f"].append(f"    HTML files: {len(html_files)}, differing from site_repo: {len(changed)}")
    if nonlocal_urls:
        fails["f"].append(f"non-local url(): {nonlocal_urls}")
    if changed:
        fails["f"].append(f"HTML changed: {changed[:5]}")

    titles = {"a": "コントラストと警告色の白リスト（R-13-2, R-13-10）",
              "b": "本文領域・図領域にピクセルアートがない（R-13-4、描画後の DOM と計算スタイル）",
              "c": "整数倍・pixelated（R-13-5）",
              "d": "バッジは文字ラベルと併記（R-13-7）",
              "e": "assets/pixel の合計 ≤ 300KB（R-13-8）",
              "f": "外部 URL なし・HTML 変更なし（R-13-3, D-18, WP-M6-01）"}
    md = ["# staging 皮の機械検査（生成物）", "",
          "`design/staging/check_staging.py` が `design/staging/site/` を検査した結果。再実行で上書きされる。", "",
          "| 項目 | 内容 | 判定 | 失敗数 |", "|---|---|---|---|"]
    for k, t in titles.items():
        md.append(f"| ({k}) | {t} | {'PASS' if not fails[k] else 'FAIL'} | {len(fails[k])} |")
    for k, t in titles.items():
        md += ["", f"## ({k}) {t}", "", "```"] + [l.strip() for l in report[k]] + ["```"]
        if fails[k]:
            md += ["", "失敗:"] + [f"- {x}" for x in fails[k][:50]]
    md += ["", "## 使われたピクセル画像（要素 → アセット → 表示寸法 → 出たページ数）", "",
           "| 要素 | アセット | 原寸 | background-size | 描画数 |", "|---|---|---|---|---|"]
    for (el, name, size), where in sorted(usage.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        nw, nh = native.get(name, (0, 0))
        md.append(f"| `{el[:90]}` | {name} | {nw}x{nh} | {size} | {len(where)} |")
    unused = sorted(set(native) - {k[1] for k in usage})
    md += ["", f"未使用のアセット（{len(unused)}）: " + ", ".join(unused)]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(md) + "\n", encoding="utf-8", newline="\n")
    nfail = sum(len(v) for v in fails.values())
    for k in titles:
        print(f"({k}) {'PASS' if not fails[k] else 'FAIL'}  {len(fails[k])}")
        for l in report[k]:
            print(l)
    print(f"report: {OUT.relative_to(SFMH)}  RESULT: {'PASS' if not nfail else 'FAIL'}")
    return 1 if nfail else 0


if __name__ == "__main__":
    sys.exit(main())
