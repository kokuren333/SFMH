#!/usr/bin/env python3
"""Contrast and warning-color checker for the SFMH / SFSH color tokens (WP-M6-02).

Pure standard library. WCAG 2.x relative luminance and contrast ratio.

Usage:
  python -I check_contrast.py [--tokens tokens.json] [--report contrast_report.md]
                              [--css-out tokens.css] [--scan-css FILE ...]
  python -I check_contrast.py --self-test

Checks (any failure -> exit 1):
  1. tokens: every value is #RRGGBB and comes from the palette or a recorded addition;
     warning tokens keep their fixed values (R-13-10).
  2. pairs: ratio >= threshold (text 4.5, large-text 3.0, ui 3.0; decorative = report only).
  3. CSS scan (each --scan-css file): warning tokens / raw warning hex appear only in
     whitelisted components (same rule as harness/site/checks.py check_warning_colors);
     no custom-property alias of a warning token; decorative-only tokens are never
     used as a text color; every var(--x) referenced is defined.
"""

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
HEX = re.compile(r"#[0-9A-Fa-f]{6}")
KINDS = ("text", "large-text", "ui", "decorative")


# ---------------------------------------------------------------- WCAG math
def _channels(color):
    if not isinstance(color, str) or not HEX.fullmatch(color):
        raise ValueError(f"not a #RRGGBB color: {color!r}")
    return [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]


def luminance(color):
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in _channels(color)]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(a, b):
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# ---------------------------------------------------------------- tokens
def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def check_tokens(data):
    errors = []
    tokens = data["tokens"]
    allowed = {v.upper() for v in data["palette"].values()}
    allowed |= {a["value"].upper() for a in data.get("additions", {}).values()}
    for name, tok in tokens.items():
        value = tok.get("value", "")
        if not HEX.fullmatch(value):
            errors.append(f"token {name}: value {value!r} is not #RRGGBB")
            continue
        if value.upper() not in allowed:
            errors.append(f"token {name}: {value} is neither in the palette nor a recorded addition")
        src = tok.get("from", "")
        kind, _, key = src.partition(".")
        table = data["palette"] if kind == "palette" else data.get("additions", {})
        ref = table.get(key)
        ref = ref["value"] if isinstance(ref, dict) else ref
        if ref is None or ref.upper() != value.upper():
            errors.append(f"token {name}: 'from' {src!r} does not resolve to {value}")
    for name, value in data["warning"]["fixed"].items():
        if name not in tokens or tokens[name]["value"].upper() != value.upper():
            errors.append(f"warning token {name} must stay fixed at {value} (R-13-10)")
    for name in (*data.get("aliases", {}), *data.get("assets", {}), *data.get("passthrough", {})):
        if name in tokens:
            errors.append(f"{name} defined twice")
    return errors


def evaluate_pairs(data):
    tokens, th = data["tokens"], data["thresholds"]
    rows, errors = [], []
    for p in data["pairs"]:
        kind = p["kind"]
        if kind not in KINDS:
            errors.append(f"pair {p}: unknown kind")
            continue
        if p["fg"] not in tokens or p["bg"] not in tokens:
            errors.append(f"pair {p['fg']} / {p['bg']}: unknown token")
            continue
        fg, bg = tokens[p["fg"]]["value"], tokens[p["bg"]]["value"]
        ratio = contrast(fg, bg)
        need = th.get(kind)
        ok = True if need is None else ratio >= need  # unrounded; 4.499 fails
        rows.append({**p, "fg_hex": fg, "bg_hex": bg, "ratio": ratio, "need": need, "ok": ok})
        if not ok:
            errors.append(f"contrast {p['fg']} {fg} on {p['bg']} {bg} = {ratio:.2f} < {need} ({kind}: {p['where']})")
    return rows, errors


# ---------------------------------------------------------------- CSS scan
def _rules(css):
    """Innermost `selector { declarations }` blocks (works through @media nesting)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"\\([0-9A-Fa-f]{1,6})\s?", lambda m: chr(int(m.group(1), 16)), css)
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        yield m.group(1).strip(), m.group(2)


def _decls(block):
    for part in block.split(";"):
        if ":" in part:
            prop, _, value = part.partition(":")
            yield prop.strip(), value.strip()


def scan_css(css, data, extra_defined=()):
    """Return a list of violations for one stylesheet."""
    w = data["warning"]
    pat = re.compile(r"var\(\s*" + w["token_pattern"])
    raw = re.compile("|".join(re.escape(h) for h in w["raw_hex"]) + r"(?![0-9A-Fa-f])", re.I)
    allowed = set(w["whitelist_classes"])
    deco_only = {n for n, t in data["tokens"].items() if t.get("decorative_only")}
    defined = set(data["tokens"]) | set(data.get("aliases", {})) | set(data.get("assets", {})) \
        | set(data.get("passthrough", {})) | set(extra_defined)
    errors, used = [], set()
    rules = list(_rules(css))
    for _, block in rules:
        for prop, _ in _decls(block):
            if prop.startswith("--"):
                defined.add(prop)
    for selector, block in rules:
        if selector.startswith("@"):
            continue
        for prop, value in _decls(block):
            used.update(re.findall(r"var\(\s*(--[\w-]+)", value))
            uses_var = bool(pat.search(value))
            uses_raw = bool(raw.search(value))
            if prop.startswith("--") and uses_var:
                errors.append(f"[{selector}] {prop}: warning color aliased through a custom property")
                continue
            if uses_raw and prop.startswith("--") and selector in w["definition_selectors"] \
                    and re.fullmatch(w["token_pattern"].replace("\\b", "") + r"[\w-]*", prop):
                continue  # the token definition itself
            if uses_var or uses_raw:
                what = "raw warning hex" if uses_raw else "warning token"
                for item in selector.split(","):
                    target = re.split(r"\s+|[>+~]", item.strip())[-1]
                    classes = set(re.findall(r"\.([\w-]+)", target))
                    if not classes & allowed or re.search(r":(?:not|has)\(", target):
                        errors.append(f"[{item.strip()}] {prop}: {what} outside whitelisted components")
            if prop in ("color", "-webkit-text-fill-color", "caret-color"):
                for name in re.findall(r"var\(\s*(--[\w-]+)", value):
                    if name in deco_only:
                        errors.append(f"[{selector}] {prop}: decorative-only token {name} used as text color")
    for name in sorted(used - defined):
        errors.append(f"var({name}) is referenced but never defined")
    return errors


# ---------------------------------------------------------------- outputs
def tokens_css(data):
    groups = {}
    for name, tok in data["tokens"].items():
        groups.setdefault(tok["group"], []).append((name, tok))
    titles = {"core": "core (shared with SFSH)", "warning": "warning (FIXED, R-13-10; not themeable)",
              "sfmh": "sfmh badges (certainty / japan / freshness)"}
    out = ["/* GENERATED from tokens.json by check_contrast.py --css-out. Do not edit by hand.",
           f" * {data['meta']['name']} v{data['meta']['version']} ({data['meta']['family']}).",
           " * Drop-in replacement for the :root block of sfmh.css (keeps every existing token name). */",
           ":root {"]
    for g in ("core", "warning", "sfmh"):
        if g not in groups:
            continue
        out.append(f"  /* {titles.get(g, g)} */")
        for name, tok in groups[g]:
            out.append(f"  {name}: {tok['value']};")
    for title, key in (("aliases kept from the previous :root", "aliases"),
                       ("asset hooks (pixel art is added by the staging step; keep local paths only)", "assets"),
                       ("non-color tokens (unchanged)", "passthrough")):
        if data.get(key):
            out.append(f"  /* {title} */")
            out += [f"  {n}: {v};" for n, v in data[key].items()]
    out.append("}")
    return "\n".join(out) + "\n"


def report_md(data, rows, token_errors, scans):
    th = data["thresholds"]
    margin = data.get("near_miss_margin", {})
    lines = ["# コントラスト検査の結果（生成物）", "",
             f"`check_contrast.py` が `tokens.json`（{data['meta']['name']} v{data['meta']['version']}）から生成。"
             "WCAG 2.x の相対輝度で比を計算し、基準は本文 4.5:1、大きな文字 3:1、UI 部品 3:1。"
             "装飾は値だけ載せ、合否を付けない。比は切り捨てずに基準と比べる（表示は小数 2 桁）。", ""]
    fails = [r for r in rows if not r["ok"]]
    lines += ["## 要約", "", "| 種別 | 組の数 | 不合格 | 最小の比 | 最小の組 |", "|---|---|---|---|---|"]
    for kind in KINDS:
        rs = [r for r in rows if r["kind"] == kind]
        if not rs:
            continue
        low = min(rs, key=lambda r: r["ratio"])
        lines.append(f"| {kind} | {len(rs)} | {sum(not r['ok'] for r in rs)} | {low['ratio']:.2f} | "
                     f"`{low['fg']}` / `{low['bg']}`（{low['where']}） |")
    near = [r for r in rows if r["need"] is not None and r["ok"]
            and r["ratio"] - r["need"] < margin.get(r["kind"], 0)]
    lines += ["", "余裕が小さい組（基準との差が "
              + "、".join(f"{k} {v}" for k, v in margin.items()) + " 未満）:", ""]
    lines += [f"- `{r['fg']}` {r['fg_hex']} / `{r['bg']}` {r['bg_hex']} = {r['ratio']:.2f}（基準 {r['need']}、{r['where']}）"
              for r in sorted(near, key=lambda r: r["ratio"] - r["need"])] or ["- なし"]
    lines += ["", "## 全組", "", "| 種別 | 前景 | 背景 | 比 | 基準 | 判定 | 使われる所 |", "|---|---|---|---|---|---|---|"]
    for r in rows:
        verdict = "参考" if r["need"] is None else ("OK" if r["ok"] else "**NG**")
        need = "—" if r["need"] is None else f"{r['need']}:1"
        lines.append(f"| {r['kind']} | `{r['fg']}` {r['fg_hex']} | `{r['bg']}` {r['bg_hex']} | "
                     f"{r['ratio']:.2f} | {need} | {verdict} | {r['where']} |")
    lines += ["", "## トークン定義の検査", ""]
    lines += [f"- NG: {e}" for e in token_errors] or ["- OK（全値が #RRGGBB、パレットまたは記録済みの追加色、警告色は固定値のまま）"]
    lines += ["", "## 警告色の白リスト検査", "",
              "白リスト: " + "、".join(f"`.{c}`" for c in data["warning"]["whitelist_classes"]), ""]
    if not scans:
        lines.append("- 検査対象の CSS なし")
    for path, errs in scans:
        lines.append(f"- `{path}`: " + ("OK" if not errs else f"NG {len(errs)} 件"))
        lines += [f"  - {e}" for e in errs]
    total = len(fails) + len(token_errors) + sum(len(e) for _, e in scans)
    lines += ["", "## 結論", "", "合格（不合格 0 件）" if total == 0 else f"**不合格 {total} 件**", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- self-test
def self_test():
    cases = [("#000000", "#FFFFFF", 21.0), ("#FFFFFF", "#FFFFFF", 1.0),
             ("#767676", "#FFFFFF", 4.54), ("#777777", "#FFFFFF", 4.48), ("#FF0000", "#FFFFFF", 4.0)]
    bad = []
    for a, b, want in cases:
        got = round(contrast(a, b), 2)
        print(f"  contrast {a} / {b} = {got:.2f} (want {want:.2f})", "ok" if got == want else "FAIL")
        if got != want:
            bad.append((a, b))
    assert contrast("#123456", "#ABCDEF") == contrast("#ABCDEF", "#123456")
    data = {"tokens": {"--color-warning": {"value": "#C62828"}, "--deco": {"value": "#19C3E6", "decorative_only": True}},
            "warning": {"token_pattern": "--(?:color-)?warning\\b", "raw_hex": ["#C62828"],
                        "definition_selectors": [":root"], "whitelist_classes": ["harm", "num--error"]}}
    css_cases = [
        (":root { --color-warning: #C62828; }", 0),
        (".harm { border-left: 3px solid var(--color-warning); }", 0),
        ("@media (min-width: 600px) { .box .num--error { color: var(--color-warning); } }", 0),
        (".chip { color: var(--color-warning); }", 1),
        (".harm strong { color: var(--color-warning); }", 1),
        (".harm:not(.x) { color: var(--color-warning); }", 1),
        (".x { --red: var(--color-warning); }", 1),
        (".x { color: #c62828; }", 1),
        (".harm, .note { background: var(--color-warning-surface); }", 2),  # .note outside + undefined var
        (".x { color: var(--deco); }", 1),
        (".x { border-color: var(--deco); }", 0),
        (".x { color: var(--nope); }", 1),
    ]
    for css, want in css_cases:
        got = len(scan_css(css, data))
        print(f"  scan {css!r}: {got} violation(s) (want {want})", "ok" if got == want else "FAIL")
        if got != want:
            bad.append(css)
    print("self-test:", "PASS" if not bad else f"FAIL {bad}")
    return 0 if not bad else 1


# ---------------------------------------------------------------- main
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--tokens", default=str(HERE / "tokens.json"))
    ap.add_argument("--report", help="write the Markdown report here")
    ap.add_argument("--css-out", help="write the generated :root block here")
    ap.add_argument("--scan-css", nargs="*", default=[], help="CSS files for the whitelist / var check")
    ap.add_argument("--defined-by", nargs="*", default=[],
                    help="CSS files whose custom properties count as defined (e.g. the base sfmh.css)")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()

    data = load(args.tokens)
    token_errors = check_tokens(data)
    rows, pair_errors = evaluate_pairs(data)
    extra = set()
    for path in args.defined_by:
        for _, block in _rules(Path(path).read_text(encoding="utf-8")):
            extra |= {p for p, _ in _decls(block) if p.startswith("--")}
    scans = [(p, scan_css(Path(p).read_text(encoding="utf-8"), data, extra)) for p in args.scan_css]

    if args.css_out:
        Path(args.css_out).write_text(tokens_css(data), encoding="utf-8", newline="\n")
    if args.report:
        Path(args.report).write_text(report_md(data, rows, token_errors, scans), encoding="utf-8", newline="\n")

    for kind in KINDS:
        rs = [r for r in rows if r["kind"] == kind]
        if rs:
            low = min(rs, key=lambda r: r["ratio"])
            print(f"{kind:11s} pairs={len(rs):3d} fail={sum(not r['ok'] for r in rs)} "
                  f"min={low['ratio']:.2f} ({low['fg']} / {low['bg']})")
    for path, errs in scans:
        print(f"scan {path}: {'OK' if not errs else f'{len(errs)} violation(s)'}")
    errors = token_errors + pair_errors + [f"{p}: {e}" for p, es in scans for e in es]
    for e in errors:
        print("FAIL", e)
    print("RESULT:", "PASS" if not errors else f"FAIL ({len(errors)})")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
