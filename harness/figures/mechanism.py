"""Mechanism diagram: entities as boxes, mechanism claims as arrows (REQ 8.5, R-8-7).

Structure comes only from the claims: each claim yields one arrow from every upstream-role
entity (subject / intervention / population) to every downstream-role entity (outcome).
Arrows are emitted in a depth-first order from the source entities, so a causal chain is drawn
as consecutive boxes; a step that does not continue the previous one starts a new run and
repeats its upstream box. Claims without both ends are drawn as their own boxes. No step is
inferred. Every box and arrow carries the claim ID (``data-claim-id``) and the entity IDs.
"""

from __future__ import annotations

from .common import (CERTAINTY_LABELS, DOWN_ROLES, UP_ROLES, name_of, role_entities, selected_any)
from .svg import (Figure, LINE, alternative, attrs, coord, esc, svg_document, table, text_lines, wrap)

BOX_X, BOX_W = 12, 256


def _edges(claims: list[dict]) -> tuple[list[tuple[str, str, dict]], list[dict]]:
    edges, loose = [], []
    for claim in claims:
        ups, downs = role_entities(claim, UP_ROLES), role_entities(claim, DOWN_ROLES)
        pairs = [(u, d) for u in ups for d in downs if u != d]
        if not pairs:
            loose.append(claim)
        edges.extend((u, d, claim) for u, d in pairs)
    return edges, loose


def _order(edges, names) -> list[tuple[str, str, dict]]:
    key = lambda e: (name_of(e[1], names), e[1], e[2]["id"])  # noqa: E731
    out_edges: dict[str, list] = {}
    indegree: dict[str, int] = {}
    for e in edges:
        out_edges.setdefault(e[0], []).append(e)
        indegree.setdefault(e[0], 0)
        indegree[e[1]] = indegree.get(e[1], 0) + 1
    nodes = sorted(indegree, key=lambda n: (indegree[n] > 0, name_of(n, names), n))
    done: set = set()
    ordered = []

    def visit(node):
        for e in sorted(out_edges.get(node, []), key=key):
            ident = (e[0], e[1], e[2]["id"])
            if ident in done:
                continue
            done.add(ident)
            ordered.append(e)
            visit(e[1])

    for node in nodes:  # sources first; cycles are reached from their smallest member
        visit(node)
    return ordered


def _box(y: float, label: str, **provenance) -> tuple[str, float]:
    lines = wrap(label, BOX_W - 16)
    height = 16 + LINE * len(lines)
    markup = (f'<g{attrs(**provenance)}><rect{attrs(x=BOX_X, y=coord(y), width=BOX_W, height=coord(height), rx=8, fill="var(--color-surface)", stroke="var(--color-accent)", stroke_width=2)}/>'
              + text_lines(BOX_X + 8, y + 22, lines) + '</g>')
    return markup, height


def mechanism_diagram(claims: list[dict], *, title: str, entity_names: dict[str, str]) -> Figure:
    claims = selected_any(claims)
    edges, loose = _edges(claims)
    ordered = _order(edges, entity_names)
    note = "矢印は 1 つの段（主張）。上の実体から下の実体へ向かう。同じ実体が離れた所に出るときは名前を再掲する。"
    head = wrap(note)
    pieces = [text_lines(12, 22, head)]
    y = 22 + LINE * len(head) + 8
    tail = None
    rows = []
    for n, (up, down, claim) in enumerate(ordered, 1):
        if tail != up:
            if tail is not None:
                y += 16
            markup, h = _box(y, name_of(up, entity_names), data_entity_id=up, data_claim_id=claim["id"],
                             data_end="from")
            pieces.append(markup)
            y += h
        label = wrap(f"段 {n}: {claim['text']}", BOX_W - 40, max_lines=3)
        length = max(40, LINE * len(label) + 16)
        arrow = (f'<path{attrs(d=f"M 32 {coord(y)} V {coord(y + length)} M 26 {coord(y + length - 7)} L 32 {coord(y + length)} L 38 {coord(y + length - 7)}", fill="none", stroke="var(--color-text)", stroke_width=2)}/>')
        pieces.append(f'<g{attrs(data_claim_id=claim["id"], data_from_entity_id=up, data_to_entity_id=down, data_step=n)}>'
                      + arrow + text_lines(46, y + 20, label) + '</g>')
        y += length
        markup, h = _box(y, name_of(down, entity_names), data_entity_id=down, data_claim_id=claim["id"], data_end="to")
        pieces.append(markup)
        y += h
        tail = down
        rows.append([esc(n), esc(name_of(up, entity_names)), esc(name_of(down, entity_names)),
                     f'<span{attrs(data_claim_id=claim["id"])}>{esc(claim["text"])}</span>',
                     esc(CERTAINTY_LABELS.get((claim.get("certainty") or {}).get("level"), "記載なし"))])
    if loose:
        y += 16
        caption = wrap("つながる実体が主張に書かれていない段")
        pieces.append(text_lines(12, y + 16, caption))
        y += LINE * len(caption) + 8
        for claim in loose:
            markup, h = _box(y, claim["text"], data_claim_id=claim["id"], data_end="loose")
            pieces.append(markup)
            y += h + 8
            rows.append([esc("—"), esc("—"), esc("—"),
                         f'<span{attrs(data_claim_id=claim["id"])}>{esc(claim["text"])}</span>',
                         esc(CERTAINTY_LABELS.get((claim.get("certainty") or {}).get("level"), "記載なし"))])
    if not claims:
        pieces.append(text_lines(12, y + 16, wrap("対象の claim なし")))
        y += 40
    alt = table(title, ["段", "上流", "下流", "機序の主張", "確実性"], rows)
    return Figure("mechanism_diagram", svg_document(title, y + 12, "".join(pieces)), alternative(alt),
                  [c["id"] for c in claims])
