"""Render synthetic M1 figures to a self-contained HTML file.

Run from ROOT: .venv/Scripts/python.exe -I tools/figure_preview.py
Use --out-dir inside the system temporary directory or data/logs/m1/figures/.
The default temporary directory is retained for screenshots after exit.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from harness import util
from harness.config import load_config
from harness.figures import check_figures, criteria_flowchart, effect_chart, guideline_compare
from harness.figures.svg import esc


def synthetic_claims() -> tuple[list[dict], dict[str, str], dict[str, str]]:
    """Fictional data only; records follow the fixed CKG claim payloads."""
    ids = {key: util.new_id("entity", "figure-preview", key) for key in ("outcome", "a", "b", "population")}
    names = {ids[key]: label for key, label in (("outcome", "合成アウトカム"), ("a", "合成介入 A"), ("b", "合成比較 B"), ("population", "合成対象集団"))}
    claims = []

    def make(name, kind):
        return {"id": util.new_id("claim", "figure-preview", name), "record_type": "claim", "schema_version": 1,
                "text": "合成例: " + name, "claim_type": kind,
                "entities": [{"entity_id": ids[k], "role": role} for k, role in (("outcome", "outcome"), ("a", "intervention"), ("b", "comparator"))],
                "evidence": [util.new_id("snippet", "figure-preview", name)],
                "certainty": {"level": "not_rated", "origin": "harness"}, "jurisdiction": "JP",
                "population": "合成対象集団", "status": "active",
                "provenance": {"model": "synthetic", "job_id": None, "stage": "S4", "at": "2026-01-01"}}

    for name, measure, value, low, high, status in (
        ("相対指標", "RR", .8, .6, 1.1, "agree"),
        ("別の相対指標", "HR", .7, .5, .98, "agree"),
        ("差の指標", "平均差", -2, -3.5, -.5, "agree"),
        ("区間なし", "RR", 1.2, None, None, "agree"),
        ("不一致", "RR", .4, .2, .8, "disagree"),
    ):
        claim = make(name, "key_number")
        claim.update(numeric={"measure": measure, "value": value, "ci_low": low, "ci_high": high,
                              "ci_level": 95 if low is not None else None, "unit": "点" if measure == "平均差" else None,
                              "follow_up": "合成観察期間"},
                     misread={k: "not_applicable" for k in ("subgroup", "analysis_set", "superiority", "noninferiority_margin", "relative_or_absolute", "endpoint_kind", "prespecified", "interim")},
                     double_extraction={"status": status})
        claims.append(claim)
    for i, (group, description, logic) in enumerate((
        ("必須条件", "必須項目 A を確認する", "必須項目 A を満たす場合に次段を確認"),
        ("絶対的除外基準", "除外項目 B を確認する", "除外項目 B があれば対象外"),
        ("レッドフラッグ", "注意項目 C を確認する", "注意項目 C の数を確認"),
        ("支持的基準", "支持項目 D を確認する", "注意項目と支持項目の釣り合いを確認"),
        ("判定", "確実度の区分 E を示す", "必須・除外・釣り合いの条件に従って区分 E を判定"),
    )):
        claim = make(description, "criteria_item")
        claim["criteria_item"] = {"group": group, "order": i, "logic": logic}
        claims.append(claim)
    labels = {}
    for name, region, direction, strength, issuer, version in (
        ("国内の推奨", "JP", "recommend", "強い", "合成国内発行主体", "合成国内指針 2025年版"),
        ("海外の推奨", "INTL", "conditional", "条件付き", "合成国際発行主体", "合成国際指針 2024年版"),
        ("別の海外の推奨", "EU", "against", "弱い", "合成海外発行主体", "合成海外指針 2023年版"),
    ):
        claim = make(name, "recommendation")
        claim.update(jurisdiction=region, recommendation={"target_entity_id": ids["population"], "intervention_entity_id": ids["a"],
                     "direction": direction, "strength": strength, "issuer": issuer})
        if region != "JP":
            claim["japan_applicability"] = {"value": "unverified", "basis_claim_ids": []}
        claims.append(claim)
        labels[claim["id"]] = version
    return claims, names, labels


def build_preview(config: dict) -> str:
    claims, names, labels = synthetic_claims()
    figures = [effect_chart(claims, title="効果量チャート（合成例）", entity_names=names),
               criteria_flowchart(claims, title="診断基準フローチャート（合成例）"),
               guideline_compare(claims, title="ガイドライン比較表（合成例）", source_labels=labels, entity_names=names)]
    css = Environment(loader=FileSystemLoader(str(ROOT / "templates/site/static")),
                      undefined=StrictUndefined, autoescape=False).get_template("sfmh.css").render(colors=config["colors"])
    content = "".join(f'<section class="figure-column"><h2>{esc(title)}</h2><figure class="fig fig-figure fig-block">{figure.svg}{figure.table_html}</figure></section>'
                      for title, figure in zip(("効果量チャート", "診断基準フローチャート", "ガイドライン比較表"), figures))
    problems = check_figures(content, {c["id"]: c for c in claims})
    if problems:
        raise ValueError("Preview failed MC-11: " + "; ".join(problems))
    return ('<!doctype html><html lang="ja"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            '<title>M1 図プレビュー</title><style>' + css + '</style></head><body>'
            '<main class="text-column"><h1>M1 図プレビュー</h1><p>すべて合成データ。360px 幅で確認できます。</p>'
            + content + '</main></body></html>\n')


def main(argv=None) -> int:
    util.utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--config", type=Path, default=ROOT / "config/sfmh.toml")
    args = parser.parse_args(argv)
    out = args.out_dir.resolve() if args.out_dir else Path(tempfile.mkdtemp(prefix="sfmh-figures-"))
    allowed = [Path(tempfile.gettempdir()).resolve(), (ROOT / "data/logs/m1/figures").resolve()]
    if not any(out.is_relative_to(base) for base in allowed):
        parser.error("--out-dir must be within the system temporary directory or data/logs/m1/figures/")
    target = out / "preview.html"
    if not any(target.resolve().is_relative_to(base) for base in allowed):
        parser.error("preview.html resolves outside the allowed output directories")
    util.atomic_write_text(target, build_preview(load_config(args.config)))
    print(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
