"""Certainty matrix: one band per outcome claim, the level as filled cells (REQ 8.5).

Input: claims with ``certainty{level, origin, note}`` and outcome-role entities. Each claim
keeps its own band (claims are never pooled per outcome, F-6). The level is drawn from
``certainty.level`` and carries ``data-text-field`` provenance for ``check_figure_mapping``.
"""

from __future__ import annotations

from .common import (CERTAINTY_LABELS, CERTAINTY_ORIGIN, JURISDICTION_LABELS, name_of,
                     role_entities, selected_any)
from .svg import (Figure, LINE, alternative, attrs, coord, esc, svg_document, table, text,
                  text_lines, wrap)

FILLED = {"high": 4, "moderate": 3, "low": 2, "very_low": 1, "not_rated": 0}
CELL, GAP = 22, 6


def _outcome(claim: dict, names: dict[str, str]) -> str:
    ids = role_entities(claim, ("outcome",))
    return "・".join(name_of(i, names) for i in ids) or claim["text"]


def certainty_matrix(claims: list[dict], *, title: str, entity_names: dict[str, str]) -> Figure:
    """Outcome x certainty. Bands sorted by outcome label, then claim ID."""
    claims = selected_any(claims)
    claims = sorted(claims, key=lambda c: (_outcome(c, entity_names), c["id"]))
    note = "塗った升の数が確実性の段階（4 升＝高、3 升＝中、2 升＝低、1 升＝非常に低）。"
    head = wrap(note)
    pieces = [text_lines(12, 22, head)]
    y = 22 + LINE * len(head) + 8
    rows = []
    for claim in claims:
        cert = claim.get("certainty") or {}
        level = cert.get("level") if cert.get("level") in CERTAINTY_LABELS else "not_rated"
        label = CERTAINTY_LABELS[level]
        reason = str(cert.get("note") or "").strip()
        provenance = {"data_claim_id": claim["id"], "data_text_field": "certainty.level", "data_text_value": level}
        band = []
        outcome = wrap(_outcome(claim, entity_names), 256, max_lines=2)
        band.append(text_lines(12, y, outcome))
        cursor = y + LINE * (len(outcome) - 1) + 12
        for i in range(4):
            band.append(f'<rect{attrs(x=coord(12 + i * (CELL + GAP)), y=coord(cursor), width=CELL, height=CELL, rx=3, fill="var(--color-accent)" if i < FILLED[level] else "none", stroke="var(--color-accent)", stroke_width=2)}/>')
        band.append(text(130, cursor + 17, "確実性"))
        band.append(text(190, cursor + 17, label, **provenance))
        cursor += CELL + LINE
        reason_lines = wrap("下げた理由: " + (reason or "記載なし"), 256, max_lines=3)
        band.append(text_lines(12, cursor, reason_lines))
        cursor += LINE * len(reason_lines) + 8
        pieces.append(f'<g{attrs(data_claim_id=claim["id"], data_level=level)}>' + "".join(band) + '</g>')
        pieces.append(f'<line{attrs(x1=12, x2=268, y1=coord(cursor - 4), y2=coord(cursor - 4), stroke="var(--color-border, currentColor)", stroke_opacity=".3")}/>')
        y = cursor + 12
        rows.append([esc(_outcome(claim, entity_names)), esc(claim["text"]),
                     f'<span{attrs(**provenance)}>{esc(label)}</span>',
                     esc(CERTAINTY_ORIGIN.get(cert.get("origin"), "記載なし")), esc(reason or "記載なし"),
                     esc(JURISDICTION_LABELS.get(claim.get("jurisdiction"), claim.get("jurisdiction") or "記載なし"))])
    if not claims:
        pieces.append(text_lines(12, y, wrap("対象の claim なし")))
        y += 40
    alt = table(title, ["アウトカム", "主張", "確実性", "由来", "下げた理由", "法域"], rows)
    return Figure("certainty_matrix", svg_document(title, y + 8, "".join(pieces)), alternative(alt),
                  sorted(c["id"] for c in claims))
