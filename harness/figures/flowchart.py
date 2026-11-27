"""A fixed top-to-bottom diagnostic template, never a free drawing."""

from __future__ import annotations

from collections import defaultdict

from harness.util import normalize_for_match
from .svg import (Figure, LINE, alternative, attrs, coord, esc, selected,
                  svg_document, table, text_lines, wrap)


_GROUPS = {
    "必須条件": (0, "必須条件"), "必須": (0, "必須条件"), "required": (0, "必須条件"),
    "絶対的除外基準": (1, "絶対的除外基準"), "絶対除外基準": (1, "絶対的除外基準"),
    "除外基準": (1, "絶対的除外基準"), "exclusion": (1, "絶対的除外基準"),
    "レッドフラッグ": (2, "レッドフラッグと支持的基準"), "redflag": (2, "レッドフラッグと支持的基準"),
    "redflags": (2, "レッドフラッグと支持的基準"),
    "支持的基準": (2, "レッドフラッグと支持的基準"), "支持基準": (2, "レッドフラッグと支持的基準"),
    "supportive": (2, "レッドフラッグと支持的基準"),
    "判定": (3, "確実度の区分・判定"), "確実度": (3, "確実度の区分・判定"),
    "確実度の区分": (3, "確実度の区分・判定"), "decision": (3, "確実度の区分・判定"),
}


def _stage(group: str) -> tuple[int, str]:
    key = normalize_for_match(group).casefold().replace("_", "").replace("-", "")
    return _GROUPS.get(key, (4, group))


def criteria_flowchart(claims: list[dict], *, title: str) -> Figure:
    """Order known stages by the template, items by order then claim ID.

    Logic is displayed verbatim, including thresholds and certainty categories.
    Arrows mean review order only: free-text logic cannot define executable
    yes/no edges. Red flags and supportive criteria share a balance stage.
    """
    claims = selected(claims, "criteria_item")
    stages = defaultdict(list)
    for claim in claims:
        stages[_stage(claim["criteria_item"]["group"])].append(claim)
    ordered = []
    for stage in sorted(stages, key=lambda s: (s[0], min(c["criteria_item"]["order"] for c in stages[s]), s[1])):
        items = sorted(stages[stage], key=lambda c: (c["criteria_item"]["order"], c["id"]))
        ordered.append((stage, items))

    pieces = []
    note = "矢印は確認順。判定条件は各項目のロジックに従う。"
    lines = wrap(note)
    pieces.append(text_lines(12, 22, lines))
    y = 22 + LINE * len(lines) + 10
    rows, previous = [], None
    for (_, stage_name), items in ordered:
        if previous:
            # Every edge is derived from adjacent ordered claim groups.
            edge_attrs = attrs(data_from_claim_id=previous[-1]["id"], data_to_claim_id=items[0]["id"])
            pieces.append(f'<g{edge_attrs}><path{attrs(d=f"M 140 {coord(y)} V {coord(y+22)} M 135 {coord(y+17)} L 140 {coord(y+22)} L 145 {coord(y+17)}", fill="none", stroke="var(--color-text)", stroke_width=2)}/></g>')
            y += 32
        content, cursor = [], y + 24
        header = wrap(stage_name, 240)
        content.append(text_lines(20, cursor, header))
        cursor += LINE * len(header) + 8
        compact = len(items) > 3
        for i, claim in enumerate(items, 1):
            item = claim["criteria_item"]
            prefix = f'{i}. [{item["group"]}] ' if stage_name != item["group"] else f"{i}. "
            item_lines = wrap(prefix + claim["text"], 240, max_lines=1 if compact else None)
            logic_lines = wrap("条件: " + item["logic"], 240, max_lines=2 if compact else None)
            content.append(f'<g{attrs(data_claim_id=claim["id"], data_order=item["order"], data_group=item["group"], data_logic=item["logic"])}>'
                           f'<title>{esc(claim["text"] + " / " + item["logic"])}</title>'
                           + text_lines(20, cursor, item_lines + logic_lines) + '</g>')
            cursor += LINE * (len(item_lines) + len(logic_lines)) + 12
            rows.append([f'<span{attrs(data_claim_id=claim["id"])}>{esc(item["group"])}</span>',
                         esc(item["order"]), esc(f"{i}. {claim['text']}"), esc(item["logic"])])
        if compact:
            more = wrap("番号ごとの全文と条件は代替表を参照", 240)
            content.append(text_lines(20, cursor, more))
            cursor += LINE * len(more)
        height = cursor - y
        pieces.append(f'<g{attrs(data_stage=stage_name)}><rect{attrs(x=10, y=coord(y), width=260, height=coord(height), rx=8, fill="var(--color-surface)", stroke="var(--color-accent)", stroke_width=2)}/>'
                      + "".join(content) + '</g>')
        y += height
        previous = items
    if not claims:
        pieces.append(text_lines(12, y, wrap("対象の criteria_item claim なし")))
        y += 40
    alt = '<p class="fig-note">' + esc(note) + '</p>' + table(title, ["群", "順序", "項目全文", "判定ロジック"], rows)
    return Figure("criteria_flowchart", svg_document(title, y + 12, "".join(pieces)),
                  alternative(alt), [c["id"] for _, items in ordered for c in items])
