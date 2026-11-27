"""Type definitions as data (REQ §4.2): load, validate, list, rule-based hints.

Type files live in `templates/types/<type_id>.toml`. Budgets are not stored in
the type file: `budget_ref` names a table in `config["budgets"]` (REQ §6.5).
Provisional types (REQ §4.3) are only stubbed here; autonomous definition and
the type ledger are M2.
"""

from __future__ import annotations

import copy
import re
import tomllib
from pathlib import Path
from typing import Any

from harness import util

TYPES_DIR = util.ROOT / "templates" / "types"

# REQ §7.2: the article-top skeleton. Order and names are fixed.
FIXED_SLOTS = (
    ("conclusion", "結論ボックス"),
    ("glossary", "用語集"),
    ("summary", "本文要約"),
    ("key_numbers", "キーナンバー"),
    ("japan_box", "日本基準ボックス"),
    ("uncertainty", "まだ分からないこと・留保"),
    ("detail_cards", "詳細カード群"),
    ("sources", "出典リンク"),
)
# Slots that are mandatory for every type (REQ §7.2 「全型で必須」).
ALWAYS_REQUIRED_SLOTS = ("conclusion", "summary", "uncertainty", "sources")
SLOT_REQUIREMENTS = ("required", "optional", "conditional")

# REQ §7.5 module catalogue.
MODULE_IDS = (
    "pico", "trials", "effect", "certainty", "harm", "japan", "gl_compare",
    "evidence_timeline", "mechanism", "course", "dx", "ddx", "epi", "tx_overview",
    "dose", "test_char", "appraisal", "counter", "history", "unreached", "sources",
    "revisions",
)
FIXED_MODULES = ("sources", "revisions")      # every type
WHEN_APPLICABLE_MODULES = ("unreached",)      # fixed when unreached sources exist
MODULE_USES = ("standard", "conditional")

# REQ §6.3 R-6-8 research steps.
RESEARCH_STEPS = {
    1: "日本のガイドライン",
    2: "そのガイドラインが引用する一次研究",
    3: "国際ガイドライン／SR",
    4: "ガイドライン発行以降の新規主要試験",
    5: "PMDA／添付文書・保険適用",
}
EFFICACY_ITEMS_WITH_PICO = ("E1", "E2", "E3")
HARM_ITEMS = ("H1", "H2", "H3")
LANES = ("light", "standard")
STATUSES = ("official", "provisional")
PURPOSES = ("efficacy", "harm", "general")
_TYPE_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")


class TypeDefinitionError(ValueError):
    """A type definition file is missing or violates REQ §4.2."""


def _directory(directory: Path | str | None) -> Path:
    return Path(directory) if directory is not None else TYPES_DIR


def list_types(directory: Path | str | None = None) -> list[str]:
    """Type IDs with a definition file, sorted."""
    return sorted(p.stem for p in _directory(directory).glob("*.toml") if _TYPE_ID_RE.match(p.stem))


def validate_type(defn: Any, config: dict | None = None) -> list[str]:
    """All violations of REQ §4.2 / §7.2 / §7.5 / §6.4 for one definition ([] = valid)."""
    errors: list[str] = []
    if not isinstance(defn, dict):
        return ["type definition must be a table"]

    def need(key, kind, nonempty=True):
        value = defn.get(key)
        if not isinstance(value, kind) or (kind is bool and type(value) is not bool):
            errors.append(f"{key}: expected {kind.__name__}")
            return None
        if nonempty and isinstance(value, str) and not value.strip():
            errors.append(f"{key}: must not be empty")
        return value

    type_id = need("id", str)
    if type_id is not None and not _TYPE_ID_RE.match(type_id):
        errors.append("id: must be lowercase ASCII")
    need("name", str)
    need("description", str)
    if defn.get("status") not in STATUSES:
        errors.append(f"status: must be one of {STATUSES}")
    use_count = defn.get("use_count")
    if type(use_count) is not int or use_count < 0:
        errors.append("use_count: expected a non-negative integer")
    if defn.get("lane") not in LANES:
        errors.append(f"lane: must be one of {LANES}")
    budget_ref = need("budget_ref", str)
    has_pico = need("has_pico", bool)
    need("includes_intervention", bool)
    if config is not None and budget_ref is not None and budget_ref not in config.get("budgets", {}):
        errors.append(f"budget_ref: config has no [budgets.{budget_ref}]")
    for forbidden in ("searches", "fetches", "harm_percent"):
        if forbidden in defn:
            errors.append(f"{forbidden}: budgets belong to config (use budget_ref)")

    classify = defn.get("classify")
    if not isinstance(classify, dict):
        errors.append("classify: expected a table")
    else:
        patterns = classify.get("patterns", [])
        keywords = classify.get("keywords", [])
        if not isinstance(patterns, list) or not isinstance(keywords, list) or not (patterns or keywords):
            errors.append("classify: at least one pattern or keyword is required")
        for pattern in patterns if isinstance(patterns, list) else []:
            try:
                re.compile(pattern)
            except (re.error, TypeError):
                errors.append(f"classify.patterns: invalid regex {pattern!r}")

    slots = defn.get("slots")
    if not isinstance(slots, list):
        errors.append("slots: expected an array of tables")
    else:
        ids = [s.get("id") if isinstance(s, dict) else None for s in slots]
        if ids != [sid for sid, _ in FIXED_SLOTS]:
            errors.append("slots: must list the 8 fixed slots in REQ §7.2 order")
        for slot, (sid, name) in zip(slots, FIXED_SLOTS):
            if not isinstance(slot, dict):
                continue
            if slot.get("name") != name:
                errors.append(f"slots.{sid}: name must be {name!r}")
            if slot.get("requirement") not in SLOT_REQUIREMENTS:
                errors.append(f"slots.{sid}: requirement must be one of {SLOT_REQUIREMENTS}")
            if sid in ALWAYS_REQUIRED_SLOTS and slot.get("requirement") != "required":
                errors.append(f"slots.{sid}: required for every type (REQ §7.2)")
            if slot.get("requirement") == "conditional" and not str(slot.get("condition", "")).strip():
                errors.append(f"slots.{sid}: conditional slot needs a condition")

    modules = defn.get("modules")
    if not isinstance(modules, list) or not modules:
        errors.append("modules: expected a nonempty array of tables")
    else:
        seen = set()
        for module in modules:
            mid = module.get("id") if isinstance(module, dict) else None
            if mid not in MODULE_IDS:
                errors.append(f"modules: unknown module {mid!r}")
                continue
            if mid in FIXED_MODULES or mid in WHEN_APPLICABLE_MODULES:
                errors.append(f"modules.{mid}: fixed module, do not list it per type")
            if mid in seen:
                errors.append(f"modules.{mid}: duplicated")
            seen.add(mid)
            if module.get("use") not in MODULE_USES:
                errors.append(f"modules.{mid}: use must be one of {MODULE_USES}")
            if module.get("use") == "conditional" and not str(module.get("condition", "")).strip():
                errors.append(f"modules.{mid}: conditional module needs an adoption condition (R-7-14)")

    suff = defn.get("sufficiency")
    if not isinstance(suff, dict):
        errors.append("sufficiency: expected a table")
    else:
        eff = suff.get("efficacy")
        if not isinstance(eff, list) or not eff:
            errors.append("sufficiency.efficacy: at least one item is required")
        else:
            eff_ids = [i.get("id") for i in eff if isinstance(i, dict)]
            if any(not str(i.get("label", "")).strip() for i in eff if isinstance(i, dict)):
                errors.append("sufficiency.efficacy: every item needs a label")
            if has_pico is True and eff_ids != list(EFFICACY_ITEMS_WITH_PICO):
                errors.append("sufficiency.efficacy: PICO types use E1-E3 (REQ §6.4)")
            if has_pico is False and set(eff_ids) & set(EFFICACY_ITEMS_WITH_PICO):
                errors.append("sufficiency.efficacy: non-PICO types replace E1-E3 (R-6-14)")
        harm_na = suff.get("harm_not_applicable")
        harm = suff.get("harm", [])
        if type(harm_na) is not bool:
            errors.append("sufficiency.harm_not_applicable: expected bool")
        elif harm_na:
            if harm:
                errors.append("sufficiency.harm: must be empty when harm is not applicable")
            if defn.get("includes_intervention") is True:
                errors.append("sufficiency.harm_not_applicable: types with interventions need H1-H3")
        elif [i.get("id") for i in harm if isinstance(i, dict)] != list(HARM_ITEMS):
            errors.append("sufficiency.harm: must be H1-H3 (REQ §6.4)")
        if config is not None and budget_ref in config.get("budgets", {}) and type(harm_na) is bool:
            scope = config["budgets"][budget_ref]["harm_scope"]
            if harm_na != (scope == "not_applicable"):
                errors.append("sufficiency.harm_not_applicable: disagrees with config harm_scope")

    research = defn.get("research")
    if not isinstance(research, dict):
        errors.append("research: expected a table")
    else:
        order = research.get("order")
        if (not isinstance(order, list) or not order or any(type(s) is not int for s in order)
                or any(s not in RESEARCH_STEPS for s in order) or order != sorted(set(order))):
            errors.append("research.order: strictly ascending subset of R-6-8 steps 1-5")
            order = []
        steps = research.get("steps")
        if not isinstance(steps, list) or [s.get("step") for s in steps if isinstance(s, dict)] != order:
            errors.append("research.steps: one entry per step in research.order, ascending")
        else:
            for step in steps:
                if not str(step.get("looking_for", "")).strip() or not str(step.get("label", "")).strip():
                    errors.append(f"research.steps[{step.get('step')}]: label and looking_for required")
                if step.get("purpose") not in PURPOSES:
                    errors.append(f"research.steps[{step.get('step')}]: purpose must be one of {PURPOSES}")
        for key in ("max_queries_per_step", "fetch_per_query"):
            value = research.get(key)
            if type(value) is not int or value < 1:
                errors.append(f"research.{key}: expected a positive integer")
        for key in ("harm_queries", "counter_queries"):
            for item in research.get(key, []):
                if not isinstance(item, dict) or item.get("step") not in (order or []) or \
                        not str(item.get("query", "")).strip():
                    errors.append(f"research.{key}: each needs a step in research.order and a query")
        if suff and isinstance(suff, dict) and suff.get("harm_not_applicable") is False \
                and not research.get("harm_queries"):
            errors.append("research.harm_queries: required when harm applies")
    return errors


def load_type(type_id: str, directory: Path | str | None = None, *,
              config: dict | None = None) -> dict:
    """Read and validate one type definition. Raises TypeDefinitionError."""
    if not isinstance(type_id, str) or not _TYPE_ID_RE.match(type_id):
        raise TypeDefinitionError(f"invalid type id {type_id!r}")
    path = _directory(directory) / f"{type_id}.toml"
    try:
        with path.open("rb") as handle:
            defn = tomllib.load(handle)
    except FileNotFoundError as exc:
        raise TypeDefinitionError(f"no type definition for {type_id!r}") from exc
    except (OSError, ValueError) as exc:
        raise TypeDefinitionError(f"unreadable type definition {path.name}") from exc
    errors = validate_type(defn, config)
    if defn.get("id") != type_id:
        errors.append("id: must match the file name")
    if errors:
        raise TypeDefinitionError(f"{path.name}: " + "; ".join(errors))
    return defn


def load_all(directory: Path | str | None = None, *, config: dict | None = None) -> dict[str, dict]:
    return {tid: load_type(tid, directory, config=config) for tid in list_types(directory)}


def budget_for(defn: dict, config: dict) -> dict:
    """The type's budget table from config (REQ §6.5)."""
    return config["budgets"][defn["budget_ref"]]


def standard_modules(defn: dict) -> list[str]:
    return [m["id"] for m in defn["modules"] if m["use"] == "standard"]


def conditional_modules(defn: dict) -> dict[str, str]:
    return {m["id"]: m["condition"] for m in defn["modules"] if m["use"] == "conditional"}


def slot_requirements(defn: dict) -> dict[str, str]:
    return {s["id"]: s["requirement"] for s in defn["slots"]}


def sufficiency_items(defn: dict) -> list[dict]:
    """Rows of the sufficiency table template: [{id, axis, label}] (REQ §6.4)."""
    suff = defn["sufficiency"]
    rows = [{"id": i["id"], "axis": "efficacy", "label": i["label"]} for i in suff["efficacy"]]
    if suff["harm_not_applicable"]:
        rows += [{"id": hid, "axis": "harm", "label": "該当なし", "not_applicable": True}
                 for hid in HARM_ITEMS]
    else:
        rows += [{"id": i["id"], "axis": "harm", "label": i["label"]} for i in suff["harm"]]
    return rows


def rule_scores(text: str, definitions: dict[str, dict]) -> dict[str, int]:
    """Rule-based classification hints: type_id -> score (>0 = candidate)."""
    lowered = text.casefold()
    scores = {}
    for tid, defn in definitions.items():
        rules = defn.get("classify", {})
        score = sum(2 for p in rules.get("patterns", []) if re.search(p, text, re.IGNORECASE))
        score += sum(1 for k in rules.get("keywords", []) if k.casefold() in lowered)
        if any(k.casefold() in lowered for k in rules.get("negative_keywords", [])):
            score = 0
        scores[tid] = score
    return scores


def classify_by_rules(text: str, definitions: dict[str, dict]) -> tuple[str | None, list[str]]:
    """(decided type or None, candidate list best-first). Decided only when unambiguous."""
    scores = rule_scores(text, definitions)
    candidates = sorted((t for t, s in scores.items() if s > 0), key=lambda t: (-scores[t], t))
    return (candidates[0] if len(candidates) == 1 else None), candidates


# ---------------------------------------------------------------------------
# Provisional types (REQ §4.3) — receiving end only; autonomous definition is M2.
# ---------------------------------------------------------------------------

def make_provisional(type_id: str, name: str, description: str, *, base: dict) -> dict:
    """A provisional definition derived from `base` with only §4.2 fields changed.

    Returns the validated dict; nothing is written. Gates, skeleton order and
    disclosure duties are not part of a type definition, so cannot be relaxed
    here (R-4-7).
    """
    defn = copy.deepcopy(base)
    defn.update(id=type_id, name=name, description=description, status="provisional", use_count=0)
    errors = validate_type(defn)
    if errors:
        raise TypeDefinitionError("; ".join(errors))
    return defn


def register_provisional(defn: dict, *, data_dir: Path | str, reason: str) -> None:
    """Persist a provisional type and record it in the type ledger (R-4-3, R-4-5). M2."""
    raise NotImplementedError("provisional type registration is M2 (REQ §4.3)")
