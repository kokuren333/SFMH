"""Shared helpers of the M2 figures (WP-M2-02): claim selection and labels."""

from __future__ import annotations

from harness import util

# Display labels of claim fields drawn as text (checked by ``check_figure_mapping``).
CERTAINTY_LABELS = {"high": "高", "moderate": "中", "low": "低", "very_low": "非常に低", "not_rated": "評価なし"}
CERTAINTY_ORIGIN = {"guideline": "ガイドライン記載", "sr": "SR 記載", "harness": "ハーネス評価"}
JURISDICTION_LABELS = {"JP": "日本", "INTL": "国際", "US": "米国", "EU": "欧州", "OTHER": "その他"}
TEXT_FIELD_LABELS = {"certainty.level": CERTAINTY_LABELS}
# Mechanism diagram: an edge runs from an upstream-role entity to a downstream-role entity.
UP_ROLES = ("subject", "intervention", "population")
DOWN_ROLES = ("outcome",)
UNNAMED = "（名称の記載なし）"


def selected_any(claims: list[dict]) -> list[dict]:
    """Stable claim order (by ID) and conflict rejection, without mutating caller data."""
    by_id: dict[str, dict] = {}
    for claim in claims:
        identifier = claim["id"]
        if identifier in by_id and util.canonical_json(by_id[identifier]) != util.canonical_json(claim):
            raise ValueError(f"Conflicting figure claim: {identifier}")
        by_id[identifier] = claim
    return [by_id[key] for key in sorted(by_id)]


def name_of(entity_id: str, names: dict[str, str]) -> str:
    return names.get(entity_id) or UNNAMED


def role_entities(claim: dict, roles: tuple[str, ...]) -> list[str]:
    return sorted({e["entity_id"] for e in claim.get("entities", []) or [] if e.get("role") in roles})


def text_field_value(claim: dict, field: str):
    node = claim
    for part in field.split("."):
        node = node[part]
    return node


def text_field_label(field: str, value) -> str:
    return TEXT_FIELD_LABELS.get(field, {}).get(value, str(value))
