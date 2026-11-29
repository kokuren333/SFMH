"""Vertical timelines from claim numbers: clinical course and evidence history (REQ 8.5).

Positions are taken from ``numeric.value`` exactly as extracted (D-67: no conversion). The
course timeline keeps one lane per unit (values in different units are never put on one
axis); points are evenly spaced in value order, so spacing shows order only. The evidence
timeline uses year values (whole numbers). Every drawn number carries ``data-claim-id`` /
``data-field`` / ``data-value`` and is checked by ``check_figures`` (MC-11).
"""

from __future__ import annotations

import unicodedata
from decimal import Decimal

from .common import JURISDICTION_LABELS, name_of, selected_any
from .svg import (FONT, Figure, LINE, alternative, attrs, coord, esc, number, number_text,
                  numeric_attrs, numeric_label, omission, svg_document, table, text, text_lines, wrap)

AXIS_X, LABEL_X = 24, 40
NOT_DRAWN = "数値でない値のため図には描かない"
NOT_YEAR = "年として読めない値のため図には描かない"
EVENT_KINDS = {"trial": "試験", "guideline": "ガイドライン", "criteria": "基準"}


def _value(claim: dict, *, whole: bool = False) -> Decimal | None:
    try:
        value = number((claim.get("numeric") or {}).get("value"))
    except ValueError:
        return None
    if whole and value != value.to_integral_value():
        return None
    return value


def _width(value: str) -> float:
    return sum(FONT if unicodedata.east_asian_width(ch) in {"W", "F", "A"} else FONT * .65 for ch in value)


def _point(claim: dict, y: float, unit: str, label: str) -> tuple[str, float]:
    """One point: dot on the axis, the exact value (+ unit) and the label below it."""
    value = number_text(claim["numeric"]["value"])
    parts = [f'<circle{attrs(cx=AXIS_X, cy=coord(y - 5), r=5, fill="var(--color-accent)")}/>',
             text(LABEL_X, y, value, **numeric_attrs(claim, "value"))]
    if unit:
        parts.append(text(LABEL_X + _width(value) + 4, y, unit))
    lines = wrap(label, 280 - LABEL_X - 12, max_lines=3)
    parts.append(text_lines(LABEL_X, y + LINE, lines))
    height = LINE * (len(lines) + 1) + 12
    return f'<g{attrs(data_claim_id=claim["id"])}>' + "".join(parts) + '</g>', height


def _lane(points: list[tuple[dict, str, str]], y: float, heading: str | None) -> tuple[list[str], float]:
    pieces = []
    if heading:
        head = wrap(heading)
        pieces.append(text_lines(12, y, head))
        y += LINE * len(head) + 8
    start = y
    body = []
    for claim, unit, label in points:
        markup, height = _point(claim, y + 6, unit, label)
        body.append(markup)
        y += height
    if points:
        pieces.append(f'<line{attrs(x1=AXIS_X, x2=AXIS_X, y1=coord(start - 4), y2=coord(y - 24), stroke="var(--color-text)", stroke_width=2)}/>')
    pieces.extend(body)
    return pieces, y + 8


def course_timeline(claims: list[dict], *, title: str, entity_names: dict[str, str]) -> Figure:
    """Natural history / stages: lanes by unit, points in value order, then claim ID."""
    claims = selected_any(claims)
    note = "同じ単位の値を小さい順に上から並べる。点の間隔は値の差を表さない。単位の違う値は別の列にし、換算しない。"
    head = wrap(note)
    pieces = [text_lines(12, 22, head)]
    y = 22 + LINE * len(head) + 12
    lanes: dict[str, list] = {}
    rows = []
    for claim in claims:
        n = claim.get("numeric") or {}
        unit = str(n.get("unit") or "").strip()
        value = _value(claim)
        if value is None:
            rows.append((None, "", claim, NOT_DRAWN))
            continue
        lanes.setdefault(unit, []).append((value, claim))
    for unit in sorted(lanes):
        points = sorted(lanes[unit], key=lambda vc: (vc[0], vc[1]["id"]))
        drawn = [(c, unit, f"{c['numeric'].get('measure') or ''}: {c['text']}") for _, c in points]
        lane, y = _lane(drawn, y, f"単位: {unit}" if unit else "単位: 記載なし")
        pieces.extend(lane)
        rows.extend((v, unit, c, "") for v, c in points)
    if not claims:
        pieces.append(text_lines(12, y, wrap("対象の claim なし")))
        y += 40
    table_rows = []
    for _, unit, claim, status in rows:
        n = claim.get("numeric") or {}
        table_rows.append([esc(n.get("measure") or "記載なし"),
                           numeric_label(claim, "value") if not status else "—",
                           esc(unit or "記載なし"),
                           f'<span{attrs(data_claim_id=claim["id"])}>{esc(claim["text"])}</span>',
                           esc(status or "図に描画")])
    alt = table(title, ["指標", "値", "単位", "主張", "注記"], table_rows)
    # D-72: values that are not numbers are left out of the drawing (recorded); with no point
    # left the renderer shows the table instead of an empty timeline.
    omitted = [dict(omission(c, "numeric.value", "value_not_numeric"), note=status) for _, _, c, status in rows if status]
    drawn = not claims or bool(lanes)
    return Figure("course_timeline", svg_document(title, y + 8, "".join(pieces)) if drawn else "",
                  alternative(alt), [c["id"] for c in claims], omitted=omitted, drawn=drawn,
                  primary_table="" if drawn else alt)


def _event_kind(claim: dict, names: dict[str, str], entity_types: dict[str, str]) -> tuple[str, str]:
    for e in sorted(claim.get("entities", []) or [], key=lambda e: e["entity_id"]):
        kind = EVENT_KINDS.get(entity_types.get(e["entity_id"], ""))
        if kind:
            return kind, name_of(e["entity_id"], names)
    return "その他", ""


def evidence_timeline(claims: list[dict], *, title: str, entity_names: dict[str, str],
                      entity_types: dict[str, str] | None = None) -> Figure:
    """Trials and guideline revisions by year (whole-number ``numeric.value``)."""
    claims = selected_any(claims)
    types = entity_types or {}
    note = "年の古い順に上から並べる。年は各主張に書かれた年。"
    head = wrap(note)
    pieces = [text_lines(12, 22, head)]
    y = 22 + LINE * len(head) + 12
    drawn, rows = [], []
    for claim in claims:
        value = _value(claim, whole=True)
        if value is None:
            rows.append((claim, NOT_YEAR))
        else:
            drawn.append((value, claim))
    drawn.sort(key=lambda vc: (vc[0], vc[1]["id"]))
    points = []
    for _, claim in drawn:
        kind, name = _event_kind(claim, entity_names, types)
        points.append((claim, "年", (f"{kind}「{name}」: " if name else "") + claim["text"]))
    lane, y = _lane(points, y, None)
    pieces.extend(lane)
    ordered = [(c, "") for _, c in drawn] + rows
    if not claims:
        pieces.append(text_lines(12, y, wrap("対象の claim なし")))
        y += 40
    table_rows = []
    for claim, status in ordered:
        kind, name = _event_kind(claim, entity_names, types)
        table_rows.append([numeric_label(claim, "value") if not status else "—",
                           f'<span{attrs(data_claim_id=claim["id"])}>{esc(claim["text"])}</span>',
                           esc(kind + (f"（{name}）" if name else "")),
                           esc(JURISDICTION_LABELS.get(claim.get("jurisdiction"), claim.get("jurisdiction") or "記載なし")),
                           esc(status or "図に描画")])
    alt = table(title, ["年", "出来事（主張）", "種類", "法域"] + ["注記"], table_rows)
    omitted = [dict(omission(c, "numeric.value", "value_not_year"), note=status) for c, status in rows]  # D-72
    drawn = not claims or bool(drawn)
    return Figure("evidence_timeline", svg_document(title, y + 8, "".join(pieces)) if drawn else "",
                  alternative(alt), [c["id"] for c in claims], omitted=omitted, drawn=drawn,
                  primary_table="" if drawn else alt)
