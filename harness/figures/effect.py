"""One outcome/comparison row per key_number, in measure/unit panels."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
import math

from harness.util import normalize_for_match
from harness.write import numbers as NP
from .svg import (Figure, LINE, alternative, attrs, coord, esc, is_number, number, number_text,
                  numeric_attrs, numeric_label, numeric_text, omission, selected,
                  svg_document, table, text, text_lines, wrap)


_MEASURES = {
    "rr": ("RR", "log", 1), "riskratio": ("RR", "log", 1),
    "relativerisk": ("RR", "log", 1), "リスク比": ("RR", "log", 1),
    "相対リスク": ("RR", "log", 1),
    "hr": ("HR", "log", 1), "hazardratio": ("HR", "log", 1), "ハザード比": ("HR", "log", 1),
    "or": ("OR", "log", 1), "oddsratio": ("OR", "log", 1), "オッズ比": ("OR", "log", 1),
    "rd": ("絶対リスク差", "linear", 0), "ard": ("絶対リスク差", "linear", 0),
    "riskdifference": ("絶対リスク差", "linear", 0), "absoluteriskdifference": ("絶対リスク差", "linear", 0),
    "絶対リスク差": ("絶対リスク差", "linear", 0), "リスク差": ("絶対リスク差", "linear", 0),
    "md": ("平均差", "linear", 0), "meandifference": ("平均差", "linear", 0), "平均差": ("平均差", "linear", 0),
    "smd": ("標準化平均差", "linear", 0), "standardizedmeandifference": ("標準化平均差", "linear", 0),
    "標準化平均差": ("標準化平均差", "linear", 0),
}


def _measure(claim: dict) -> tuple[str, str, int | None]:
    value = claim["numeric"]["measure"]
    return _MEASURES.get(normalize_for_match(value).casefold(), (value, "linear", None))


def _label(claim: dict, names: dict[str, str]) -> str:
    roles = defaultdict(list)
    for entity in sorted(claim.get("entities", []), key=lambda e: (e["role"], e["entity_id"])):
        roles[entity["role"]].append(names.get(entity["entity_id"], entity["entity_id"]))
    outcome = "・".join(roles["outcome"])
    comparison = " 対 ".join("・".join(roles[r]) for r in ("intervention", "comparator") if roles[r])
    return " / ".join(part for part in (outcome, comparison) if part) or claim["text"]


def _status(claim: dict, scale: str) -> str:
    if claim.get("double_extraction", {}).get("status") == "disagree":
        return "数値不一致のため非表示"
    n = claim["numeric"]
    try:
        values = [number(n["value"])] + [number(n[k]) for k in ("ci_low", "ci_high") if n.get(k) is not None]
        if scale == "log" and any(value <= 0 for value in values):
            return "対数軸の範囲外のため非表示"
        if all(n.get(k) is not None for k in ("ci_low", "ci_high")) and not values[1] <= values[0] <= values[2]:
            return "信頼区間と値の順序が不正のため非表示"
        # Geometry uses floats; reject nonrepresentable values rather than clip.
        if any(not math.isfinite(float(v)) for v in values):
            return "描画範囲外のため非表示"
    except (ValueError, OverflowError):
        return "数値として描画できないため非表示"
    return "" if n.get("ci_low") is not None and n.get("ci_high") is not None else "信頼区間の記載なし"


def _panel(claims: list[dict], label: str, scale: str, reference: int | None,
           names: dict[str, str], title: str) -> str:
    shown = [c for c in claims if "非表示" not in _status(c, scale)]
    transform = (lambda value: number(value).ln()) if scale == "log" else number
    values = [transform(c["numeric"]["value"]) for c in shown]
    for c in shown:
        if not _status(c, scale):
            values.extend(transform(c["numeric"][k]) for k in ("ci_low", "ci_high"))
    if reference is not None:
        values.append(transform(reference))
    lo, hi = (min(values), max(values)) if values else (Decimal(0), Decimal(1))
    spread = hi - lo or max(abs(lo) * Decimal(".2"), Decimal(".2"))
    lo, hi = lo - spread * Decimal(".12"), hi + spread * Decimal(".12")

    def x(value):
        return 36 + (transform(value) - lo) / (hi - lo) * 208

    heading = wrap(f'{label}（{"対数軸" if scale == "log" else "線形軸"}）')
    pieces = [text_lines(12, 22, heading)]
    y = 22 + LINE * len(heading)
    if reference is not None:
        pieces.append(text(12, y, f"基準線 = {reference}"))
        y += LINE
    for claim in shown:
        n = claim["numeric"]
        row_label = wrap(_label(claim, names))
        pieces.append(text_lines(12, y, row_label))
        y += LINE * len(row_label) + 5
        if reference is not None:
            # Reference segments occupy the plotting bands, never the labels.
            pieces.append(f'<line{attrs(x1=coord(x(reference)), x2=coord(x(reference)), y1=coord(y-12), y2=coord(y+12), stroke="var(--color-text)", stroke_dasharray="4 4", data_reference=reference, data_scale=scale)}/>')
        if not _status(claim, scale):
            pieces.append(f'<line{attrs(x1=coord(x(n["ci_low"])), x2=coord(x(n["ci_high"])), y1=coord(y), y2=coord(y), stroke="var(--color-accent)", stroke_width=2)}/>')
            for field in ("ci_low", "ci_high"):
                pieces.append(f'<line{attrs(x1=coord(x(n[field])), x2=coord(x(n[field])), y1=coord(y-5), y2=coord(y+5), stroke="var(--color-accent)", stroke_width=2, **numeric_attrs(claim, field))}/>')
        pieces.append(f'<circle{attrs(cx=coord(x(n["value"])), cy=coord(y), r=4, fill="var(--color-accent)", **numeric_attrs(claim, "value"))}/>')
        y += 24
        label_markup, label_height = numeric_text(claim, "value", 100, y)
        pieces.extend([text(12, y, "値"), label_markup])
        y += label_height
        if not _status(claim, scale):
            for field, caption in (("ci_low", "CI 下限"), ("ci_high", "CI 上限")):
                label_markup, label_height = numeric_text(claim, field, 100, y)
                pieces.extend([text(12, y, caption), label_markup])
                y += label_height
        else:
            pieces.append(text(12, y, "信頼区間の記載なし"))
            y += LINE
        y += 16
    if not shown:
        message = wrap("描画可能な数値なし（代替表参照）")
        pieces.append(text_lines(12, y, message))
        y += LINE * len(message)
    pieces.append(f'<line{attrs(x1=36, x2=244, y1=coord(y), y2=coord(y), stroke="var(--color-text)")}/>')
    # Endpoint labels are axis ticks, not observations or rounded claim values.
    for pos, value, anchor in ((36, lo, "start"), (244, hi, "end")):
        try:
            tick = f"{math.exp(value) if scale == 'log' else value:.3g}"
        except OverflowError:
            tick = "範囲外"
        pieces.append(text(pos, y + LINE, tick, text_anchor=anchor, data_axis_tick="true"))
    return svg_document(f"{title} — {label}", y + 32, "".join(pieces), data_scale=scale, data_measure=label)


TEXT_VALUE = "数値として描画できないため非表示"
TEXT_VALUE_SHOWN = "文字列の値のため図には描画しない（値は表に記載）"
# D-72: reasons recorded in ``Figure.omitted`` (machine-readable; not reader text).
NOT_NUMERIC_QUANTITY = "quantity_value_not_numeric"
NOT_NUMERIC_CI_LEVEL = "ci_level_not_numeric"
_OMIT_REASON = {
    "数値不一致のため非表示": "double_extraction_disagree",
    "対数軸の範囲外のため非表示": "outside_log_axis",
    "信頼区間と値の順序が不正のため非表示": "interval_order_invalid",
    "描画範囲外のため非表示": "outside_drawable_range",
    TEXT_VALUE: "value_not_numeric",
    TEXT_VALUE_SHOWN: "value_not_numeric_shown_in_table",
}


def _text_value(c: dict) -> str | None:
    """A text value with each number as a ``numeric.value_part.<i>`` reference (None if ambiguous)."""
    value = c["numeric"].get("value")
    if NP.is_composite_unlabeled(value) and NP.composite_parts(c["numeric"]) is None:
        return None
    text = NP._nfkc(value)
    out, pos = [], 0
    for k, m in enumerate(NP._NUM_RE.finditer(text)):
        tok = m.group(0).replace(",", "")
        out.append(esc(text[pos:m.start()]))
        out.append(f'<span{attrs(data_claim_id=c["id"], data_field=f"numeric.value_part.{k}", data_value=tok)}>'
                   f'{esc(tok)}</span>')
        pos = m.end()
    out.append(esc(text[pos:]))
    return "".join(out)


def _strict_value(c: dict, value_cell: str, unit_cell: str,
                  omitted: list[dict] | None = None) -> tuple[str, str]:
    """D-67: labelled parts of a composite value, the source wording of a conversion, quantities.

    D-72: a quantity whose value is not a number ("少なくとも6", "無期限") is shown in the source
    wording, as plain text (no numeric provenance, nothing converted), and recorded in ``omitted``.
    """
    n = c["numeric"]
    parts = NP.composite_parts(n)
    if parts:
        cells = []
        for p in parts:
            out, pos, k = [esc(p["label"] + " ")], 0, p["first"]
            for m in NP._NUM_RE.finditer(p["text"]):
                tok = m.group(0).replace(",", "")
                out.append(esc(p["text"][pos:m.start()]))
                out.append(f'<span{attrs(data_claim_id=c["id"], data_field=f"numeric.value_part.{k}", data_value=tok)}>'
                           f'{esc(tok)}</span>')
                pos, k = m.end(), k + 1
            out.append(esc(p["text"][pos:]))
            cells.append("".join(out))
        value_cell = "、".join(cells)
        if NP.unit_is_composite(n, len(parts)):
            unit_cell = esc("（値に含む）")
    elif n.get("source_expression") and NP.convert(str(n["source_expression"])) is not None:
        value_cell = (esc(f"{n['source_expression']}（原文の表記。{n.get('conversion') or '換算'}: ") + value_cell
                      + esc("）"))
    qs = NP.quantities(n)
    if qs:
        items = []
        for q in qs:
            notes = [x for x in (NP.stage_label(q.get("stage")), str(q.get("analysis_set") or "").strip()) if x]
            if str(q.get("reason") or "").strip():
                notes.append("理由: " + str(q["reason"]).strip())
            path = f"quantities.{q['index']}.value"
            if is_number(q["value"]):
                shown = numeric_label_path(c, path)
            else:
                shown = esc(str(q["value"]).strip())
                if omitted is not None:
                    omitted.append(omission(c, "numeric." + path, NOT_NUMERIC_QUANTITY))
            items.append(esc(str(q["label"]).strip() + " ") + shown
                         + esc((" " + str(q["unit"]).strip()) if q.get("unit") else "")
                         + esc(f"（{'、'.join(notes)}）" if notes else ""))
        value_cell += "<br>" + esc("内訳: ") + "／".join(items)
    stage = NP.stage_label(n.get("stage"))
    if stage:
        value_cell += esc(f"（段階: {stage}）")
    return value_cell, unit_cell


def numeric_label_path(claim: dict, path: str) -> str:
    node = claim["numeric"]
    for part in path.split("."):
        node = node[int(part)] if isinstance(node, list) else node[part]
    return (f'<span{attrs(data_claim_id=claim["id"], data_field="numeric." + path, data_value=number_text(node))}>'
            f'{esc(number_text(node))}</span>')


def effect_chart(claims: list[dict], *, title: str, entity_names: dict[str, str],
                 text_verified=None) -> Figure:
    """Render key_number claims; unsupported measures use a neutral linear axis.

    Text-valued/invalid observations remain disclosed in the alternative table.
    Incomplete intervals draw a point only. No values are averaged or imputed.
    """
    claims = selected(claims, "key_number")
    panels = defaultdict(list)
    rows = []
    omitted: list[dict] = []
    for c in claims:
        measure, scale, reference = _measure(c)
        n = c["numeric"]
        unit = n.get("unit") or ""
        panels[(measure, scale, reference, unit)].append(c)
        status = _status(c, scale)
        def cell(field):
            if "非表示" in status:
                return "—"
            return numeric_label(c, field) if n.get(field) is not None else "記載なし"
        ci = "信頼区間の記載なし" if status == "信頼区間の記載なし" else (
            cell("ci_low") + " 〜 " + cell("ci_high"))
        if n.get("ci_level") is None or "非表示" in status:
            level = "記載なし"
        elif is_number(n["ci_level"]):
            level = numeric_label(c, "ci_level") + "%"
        else:  # D-72: the source wording, nothing converted
            level = esc(str(n["ci_level"]).strip())
            omitted.append(omission(c, "numeric.ci_level", NOT_NUMERIC_CI_LEVEL))
        value_cell, unit_cell = cell("value"), esc(unit or "記載なし")
        if status == TEXT_VALUE and isinstance(n.get("value"), str) and _text_value(c) is not None \
                and text_verified is not None and text_verified(c):
            # D-67: a text value is not drawn, but its numbers stay in the table (not "—").
            value_cell, status = _text_value(c), TEXT_VALUE_SHOWN
            value_cell, unit_cell = _strict_value(c, value_cell, unit_cell, omitted)
        elif "非表示" not in status:
            value_cell, unit_cell = _strict_value(c, value_cell, unit_cell, omitted)
        if "非表示" in status or status == TEXT_VALUE_SHOWN:
            # D-72: not a point of the drawing; the claim stays in the table.
            omitted.append(dict(omission(c, "numeric.value", _OMIT_REASON.get(status, "not_drawn")),
                                note=status))
        rows.append([f'<span{attrs(data_claim_id=c["id"])}>{esc(_label(c, entity_names))}</span>',
                     esc(measure), value_cell, ci, level, unit_cell,
                     esc(n.get("follow_up") or "記載なし"), esc(status or "区間あり")])
    svg = "".join(_panel(group, measure + (f" [{unit}]" if unit else ""), scale, reference, entity_names, title)
                  for (measure, scale, reference, unit), group in sorted(panels.items(), key=lambda item: (item[0][0], item[0][3])))
    primary = table(title, ["アウトカム／比較", "指標", "値", "信頼区間", "信頼水準", "単位", "追跡期間", "注記"], rows)
    drawn = True
    if not claims:
        message = wrap("対象の key_number claim なし")
        svg = svg_document(title, 26 + LINE * len(message), text_lines(12, 26, message))
    elif not svg:
        # D-72: no panel could be made (svg empty) -> no figure; the renderer shows the table.
        # Panels without a drawable point are kept as before (existing published output).
        drawn = False
    return Figure("effect_chart", svg, alternative(primary), [c["id"] for c in claims],
                  omitted=omitted, drawn=drawn, primary_table="" if drawn else primary)
