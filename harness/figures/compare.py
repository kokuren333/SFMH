"""Unpooled recommendation cells for JP and all other jurisdictions."""

from __future__ import annotations

from collections import defaultdict

from .svg import Figure, alternative, attrs, esc, selected, table


_DIRECTION = {"recommend": "推奨する", "conditional": "条件つき", "against": "推奨しない", "not_stated": "記載なし"}


def _source_label(claim: dict, source_labels: dict[str, str]) -> str:
    # Claim-ID mapping is the direct API. Evidence-ID mapping also permits
    # callers with snippet -> pinned source-version labels to retain all sources.
    if claim["id"] in source_labels:
        return source_labels[claim["id"]]
    return " / ".join(dict.fromkeys(source_labels[e] for e in sorted(claim.get("evidence", [])) if e in source_labels)) or "記載なし"


def _cell(claim: dict, source_labels: dict[str, str], entity_names: dict[str, str]) -> str:
    r = claim["recommendation"]
    target = entity_names.get(r["target_entity_id"], r["target_entity_id"])
    return (f'<div{attrs(data_claim_id=claim["id"])}>'
            f'<p>方向: {esc(_DIRECTION[r["direction"]])}<br>'
            f'強さ: {esc(r.get("strength") or "記載なし")}<br>'
            f'発行主体: {esc(r.get("issuer") or "記載なし")}<br>'
            f'出典・版年: {esc(_source_label(claim, source_labels))}<br>'
            f'対象: {esc(target)}<br>法域: {esc(claim["jurisdiction"])}</p>'
            f'<p>{esc(claim["text"])}</p></div>')


def guideline_compare(claims: list[dict], *, title: str, source_labels: dict[str, str],
                      entity_names: dict[str, str]) -> Figure:
    """One row per intervention; preserve each recommendation independently.

    source_labels maps claim IDs (or evidence/snippet IDs) to pinned source
    display labels including version/year. No publication year is inferred
    from extraction dates, IDs, or the claim text.
    """
    claims = selected(claims, "recommendation")
    groups = defaultdict(lambda: {"JP": [], "OTHER": []})
    for claim in claims:
        intervention = claim["recommendation"]["intervention_entity_id"]
        side = "JP" if claim["jurisdiction"] == "JP" else "OTHER"
        groups[intervention][side].append(claim)
    rows = []
    for intervention in sorted(groups, key=lambda k: (entity_names.get(k, k), k)):
        cells = [esc(entity_names.get(intervention, intervention))]
        for side in ("JP", "OTHER"):
            cells.append("".join(_cell(c, source_labels, entity_names) for c in groups[intervention][side]) or "該当する推奨の記載なし")
        rows.append(cells)
    primary = table(title, ["推奨の対象（介入）", "国内（JP）", "海外（JP 以外）"], rows)
    return Figure("guideline_compare", "", primary + alternative(primary), [c["id"] for c in claims])
