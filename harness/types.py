"""Type definitions as data (REQ §4.2): load, validate, list, rule-based hints.

Type files live in `templates/types/<type_id>.toml`. Budgets are not stored in
the type file: `budget_ref` names a table in `config["budgets"]` (REQ §6.5).
Provisional types (REQ §4.3, WP-M2-03) are full definitions derived from an
official base type, stored under the data directory with the type ledger; see
the section at the end of this module.

M2 (WP-M2-01): a type is added by dropping one validated file into the
directory — the registry (`registered_types`), S0's allowed `type` values, rule
classification, budgets (`budget_ref`), sufficiency checks (`check` names a
rule in harness/research/s5_sufficiency.py), the research order with an
optional starting point (R-6-9), follow-up rules for related chapters and
differential diagnosis, and the off-topic scope all come from the file.
"""

from __future__ import annotations

import copy
import json
import os
import re
import time
import tomllib
import unicodedata
from contextlib import contextmanager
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

# REQ §6.3 R-6-8 research steps. Step 0 is a type-defined starting point
# outside the numbered sequence (R-6-9: paper = the paper itself, term = the
# definition source); it may only come first in research.order.
ANCHOR_STEP = 0
RESEARCH_STEPS = {
    0: "型が定める起点の資料",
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
RESEARCH_DEPTHS = ("full", "medium", "light", "minimal")
STEP_CONDITIONS = ("intervention",)                      # research.steps[].when
FOLLOW_KINDS = ("related_chapters", "ddx")               # research.follow[].kind
FOLLOW_CONDITIONS = ("jp_guideline_collected",)          # research.follow[].when
CHAPTER_KEYS = ("summary", "key_numbers", "japan_box", "caveats")   # D-68
ENTITY_TYPES = ("disease", "drug", "concept", "guideline", "trial", "test", "criteria",
                "procedure", "organization")
# Sufficiency rule names (harness/research/s5_sufficiency.py) -> required keys.
SUFFICIENCY_CHECKS = {
    "pico_tier_a": (), "key_number_primary": (), "criteria_items": (), "criteria_table": (),
    "jp_position": ("claim_types",),
    "claims": (),            # claim_types and/or claim_type_groups and/or source_types
    "sources": ("source_types",),
    "aliases": ("alias_types",),
    "target_paper": (),
    # THIN_FIX (D-102〜D-104): 尺度・用語の十分性と、型ごとの出典の下限。
    "origin_source": (),     # (a) 尺度・基準の原典そのもの（無ければ探した記録つきで「未確認」）
    "scale_scoring": (),     # (b) 採点の項目・項目ごとの点数・総点の範囲・解釈の区分（test_char の完全性）
    "guideline_level": ("source_types",),   # (c) ガイドライン・教科書水準の出典で主題を扱う
    "jp_source": (),         # (d) 日本の出典（無ければ探した記録つきで「未確認」）
    "related_concept": (),   # 関連する尺度・概念の出典
    "source_floor": ("counts",),   # 条件ごとに別の出典で満たす（出典の総数の下限）
}
# THIN_FIX (D-102): checks whose subject claims are read through the subject's names.
SUBJECT_CHECKS = ("origin_source", "scale_scoring", "guideline_level", "jp_source", "related_concept")
PROFILE_IDS_RE = re.compile(r"^[a-z][a-z0-9_]*$")
LEGACY_CHECKS = ("pico_tier_a", "key_number_primary", "criteria_items", "criteria_table")
PICO_CHECKS = ("pico_tier_a",)
CLAIM_TYPES = ("conclusion", "key_number", "recommendation", "definition", "criteria_item",
               "mechanism", "epidemiology", "harm", "contraindication", "regulatory_jp", "dosage",
               "insurance", "uncertainty", "background")
TIERS = ("A", "B")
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
    if "research_depth" in defn and defn.get("research_depth") not in RESEARCH_DEPTHS:
        errors.append(f"research_depth: must be one of {RESEARCH_DEPTHS}")
    typical = defn.get("typical_inputs")
    if typical is not None and (not isinstance(typical, list) or any(
            not isinstance(v, str) or not v.strip() for v in typical)):
        errors.append("typical_inputs: list of nonempty strings")
    if "base_type" in defn and (not isinstance(defn["base_type"], str)
                                or not _TYPE_ID_RE.match(defn["base_type"])):
        errors.append("base_type: the official type a provisional type was derived from")
    detect = defn.get("intervention_detect")
    if detect is not None:
        kinds = detect.get("entity_types") if isinstance(detect, dict) else None
        if not isinstance(kinds, list) or not kinds or any(k not in ENTITY_TYPES for k in kinds):
            errors.append("intervention_detect.entity_types: nonempty list of entity types")
        if defn.get("includes_intervention") is True:
            errors.append("intervention_detect: only for types without a fixed intervention")
    chapters = defn.get("chapters")
    if chapters is not None:
        if not isinstance(chapters, dict) or any(k not in CHAPTER_KEYS for k in chapters) \
                or any(not isinstance(v, str) or not v.strip() for v in chapters.values()):
            errors.append(f"chapters: nonempty strings for {CHAPTER_KEYS} only (D-68)")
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
            if len(eff_ids) != len(set(eff_ids)) or any(
                    not isinstance(i, str) or not re.fullmatch(r"[A-Z]{1,3}[0-9]{1,2}", i)
                    or i.startswith("H") for i in eff_ids):
                errors.append("sufficiency.efficacy: unique ids like C1/DR1, not H* (harm)")
            for item in eff:
                if isinstance(item, dict):
                    errors.extend(_check_item_errors(item, has_pico))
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

    profiles = defn.get("profiles", {})
    profile_ids: list[str] = []
    if not isinstance(profiles, dict):
        errors.append("profiles: expected a table of profile tables")
    else:
        for pid, prof in profiles.items():
            if not PROFILE_IDS_RE.match(str(pid)) or not isinstance(prof, dict):
                errors.append(f"profiles.{pid}: lowercase id and a table")
                continue
            profile_ids.append(pid)
            if not str(prof.get("label", "")).strip():
                errors.append(f"profiles.{pid}: label required")
            kinds = prof.get("entity_types", [])
            if not isinstance(kinds, list) or any(k not in ENTITY_TYPES for k in kinds):
                errors.append(f"profiles.{pid}.entity_types: list of entity types")
            pats = prof.get("name_patterns", [])
            known = prof.get("known_names", [])
            if not isinstance(known, list) or any(not isinstance(k, str) or not k.strip() for k in known):
                errors.append(f"profiles.{pid}.known_names: list of nonempty strings")
                known = []
            if not isinstance(pats, list) or not (pats or kinds or known):
                errors.append(f"profiles.{pid}: name_patterns, known_names or entity_types required")
            for pattern in pats if isinstance(pats, list) else []:
                try:
                    re.compile(pattern)
                except (re.error, TypeError):
                    errors.append(f"profiles.{pid}.name_patterns: invalid regex {pattern!r}")
    if isinstance(defn.get("sufficiency"), dict) and isinstance(defn["sufficiency"].get("efficacy"), list):
        for item in defn["sufficiency"]["efficacy"]:
            if isinstance(item, dict) and "profile" in item and item["profile"] not in profile_ids:
                errors.append(f"sufficiency.efficacy.{item.get('id')}: profile must be one of {profile_ids}")
            pq = item.get("profile_queries", {}) if isinstance(item, dict) else {}
            if not isinstance(pq, dict) or any(
                    k not in profile_ids or not isinstance(v, list) or not v
                    or any(not isinstance(q, str) or not q.strip() for q in v) for k, v in pq.items()):
                errors.append(f"sufficiency.efficacy.{item.get('id')}: profile_queries maps profiles to "
                              "nonempty query lists")
            if isinstance(item, dict) and item.get("check") == "source_floor":
                eff_ids = {i.get("id") for i in defn["sufficiency"]["efficacy"] if isinstance(i, dict)}
                harm_ids = {i.get("id") for i in defn["sufficiency"].get("harm", []) if isinstance(i, dict)}
                lists = [item.get("counts")] + list((item.get("profile_counts") or {}).values())
                if any(not isinstance(v, list) or any(c not in (eff_ids | harm_ids) - {item.get("id")}
                                                      for c in v) for v in lists):
                    errors.append(f"sufficiency.efficacy.{item.get('id')}: counts name other items")
                if any(k not in profile_ids for k in (item.get("profile_counts") or {})):
                    errors.append(f"sufficiency.efficacy.{item.get('id')}: profile_counts keys are profiles")

    research = defn.get("research")
    if not isinstance(research, dict):
        errors.append("research: expected a table")
    else:
        order = research.get("order")
        if not _order_ok(order):
            errors.append("research.order: R-6-8 steps; only the first may be out of sequence "
                          "(starting point, R-6-9), the rest strictly ascending in 1-5")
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
                allowed_when = STEP_CONDITIONS + tuple(profile_ids)
                if "when" in step and step.get("when") not in allowed_when:
                    errors.append(f"research.steps[{step.get('step')}]: when must be one of {allowed_when}")
                if "default_query" in step and not str(step.get("default_query", "")).strip():
                    errors.append(f"research.steps[{step.get('step')}]: default_query must not be empty")
            if order and order[0] == ANCHOR_STEP and not str(next(
                    (s.get("default_query", "") for s in steps if s.get("step") == ANCHOR_STEP), "")).strip():
                errors.append("research.steps[0]: the starting point needs a default_query")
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
        for item in research.get("follow", []):
            if not isinstance(item, dict) or item.get("kind") not in FOLLOW_KINDS \
                    or item.get("step") not in (order or []) or not str(item.get("query", "")).strip() \
                    or not str(item.get("reason", "")).strip():
                errors.append(f"research.follow: each needs kind {FOLLOW_KINDS}, a step in "
                              "research.order, a query and a reason")
            elif "when" in item and item["when"] not in FOLLOW_CONDITIONS:
                errors.append(f"research.follow: when must be one of {FOLLOW_CONDITIONS}")
        scope = research.get("scope")
        if scope is not None:
            if not isinstance(scope, dict):
                errors.append("research.scope: expected a table")
            else:
                for key in ("off_topic_keywords", "asked_keywords"):
                    value = scope.get(key, [])
                    if not isinstance(value, list) or any(not isinstance(v, str) or not v.strip() for v in value):
                        errors.append(f"research.scope.{key}: list of nonempty strings")
                limits = scope.get("source_type_limits", {})
                if not isinstance(limits, dict) or any(type(v) is not int or v < 0 for v in limits.values()):
                    errors.append("research.scope.source_type_limits: source_type -> non-negative int")
        if suff and isinstance(suff, dict) and isinstance(suff.get("efficacy"), list):
            for item in suff["efficacy"]:
                if isinstance(item, dict) and "step" in item and item["step"] not in (order or []):
                    errors.append(f"sufficiency.efficacy.{item.get('id')}: step must be in research.order")
    return errors


def _order_ok(order: Any) -> bool:
    if not isinstance(order, list) or not order or any(type(s) is not int for s in order):
        return False
    if any(s not in RESEARCH_STEPS for s in order) or len(order) != len(set(order)):
        return False
    rest = order[1:]
    return ANCHOR_STEP not in rest and rest == sorted(rest)


def _check_item_errors(item: dict, has_pico: Any) -> list[str]:
    """Validate one data-driven sufficiency item (R-6-14)."""
    iid = item.get("id")
    check = item.get("check")
    if check not in SUFFICIENCY_CHECKS:
        return [f"sufficiency.efficacy.{iid}: check must be one of {sorted(SUFFICIENCY_CHECKS)}"]
    errors = []
    for key in SUFFICIENCY_CHECKS[check]:
        if not item.get(key):
            errors.append(f"sufficiency.efficacy.{iid}: check {check!r} needs {key}")
    if check in PICO_CHECKS and has_pico is not True:
        errors.append(f"sufficiency.efficacy.{iid}: {check} needs has_pico = true")
    for key in ("claim_types", "fallback_claim_types"):
        value = item.get(key, [])
        if not isinstance(value, list) or any(t not in CLAIM_TYPES for t in value):
            errors.append(f"sufficiency.efficacy.{iid}: unknown claim type in {key}")
    groups = item.get("claim_type_groups", [])
    if not isinstance(groups, list) or any(
            not isinstance(g, dict) or not str(g.get("label", "")).strip() or not g.get("types")
            or any(t not in CLAIM_TYPES for t in g.get("types", [])) for g in groups):
        errors.append(f"sufficiency.efficacy.{iid}: claim_type_groups need label and known types")
    tiers = item.get("tiers", [])
    if not isinstance(tiers, list) or any(t not in TIERS for t in tiers):
        errors.append(f"sufficiency.efficacy.{iid}: tiers must be within {TIERS} (tier X never counts)")
    if check == "claims" and not (item.get("claim_types") or groups or item.get("source_types")):
        errors.append(f"sufficiency.efficacy.{iid}: claims check needs claim_types, claim_type_groups "
                      "or source_types")
    if check not in LEGACY_CHECKS + ("jp_position",) and not str(item.get("query", "")).strip():
        errors.append(f"sufficiency.efficacy.{iid}: query (shortfall search) required")
    alts = item.get("alt_queries", [])
    if not isinstance(alts, list) or any(not isinstance(q, str) or not q.strip() for q in alts):
        errors.append(f"sufficiency.efficacy.{iid}: alt_queries must be nonempty strings")
    if "allow_unverified" in item and type(item["allow_unverified"]) is not bool:
        errors.append(f"sufficiency.efficacy.{iid}: allow_unverified must be a bool")
    if "step" in item and type(item["step"]) is not int:
        errors.append(f"sufficiency.efficacy.{iid}: step must be an integer")
    return errors


def load_type(type_id: str, directory: Path | str | None = None, *,
              config: dict | None = None) -> dict:
    """Read and validate one type definition. Raises TypeDefinitionError."""
    if not isinstance(type_id, str) or not _TYPE_ID_RE.match(type_id):
        raise TypeDefinitionError(f"invalid type id {type_id!r}")
    path = _directory(directory) / f"{type_id}.toml"
    if not path.exists() and is_provisional_id(type_id):
        # Provisional types live under the data directory (WP-M2-03); callers that only
        # hold a type ID (S7, S10) find them there.
        path = provisional_dir(None, config) / f"{type_id}.toml"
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


def registered_types(directory: Path | str | None = None) -> tuple[str, ...]:
    """Type IDs S0 accepts: every definition file in the directory (no code change to add one)."""
    return tuple(list_types(directory))


def research_scope(defn: dict) -> dict:
    """Off-topic scope rules with defaults (no filtering when the type has none)."""
    scope = defn["research"].get("scope") or {}
    return {"off_topic_keywords": list(scope.get("off_topic_keywords", [])),
            "asked_keywords": list(scope.get("asked_keywords", [])),
            "source_type_limits": dict(scope.get("source_type_limits", {}))}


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
# Provisional types (REQ §4.3, WP-M2-03)
#
# A provisional type is a full type definition (same file format, same
# validation) derived from an official `base` type, stored under the data
# directory (`[types] provisional_dir`) and recorded in the type ledger
# (`[types] ledger_file`, JSON Lines). Only the §4.2 fields may differ from the
# base (R-4-7): name, description, rule hints, slot requirements, modules and
# research depth. Budget (`budget_ref`), sufficiency, research order and lane
# come from the base / are fixed; gates, skeleton order and disclosure duties are
# not part of a type definition at all. Promotion (R-4-4) happens when the
# number of distinct jobs that used the type reaches
# `[types] provisional_promotion_uses`; a re-run of the same job never counts.
# ---------------------------------------------------------------------------

PROVISIONAL_PREFIX = "prov_"           # no official type ID has it, so IDs never collide
PROVISIONAL_LANE = "standard"          # WP-M2-03 要件 3 / REQ §10.4（仮型は L2）
# Keys a proposal may carry (REQ §4.2 items only). Anything else - gate rules,
# budgets, lane, status, skeleton overrides - makes the proposal invalid (R-4-7).
PROPOSAL_KEYS = ("slug", "name", "description", "base", "typical_inputs", "keywords",
                 "research_depth", "slots", "modules")
PROPOSAL_SLOT_KEYS = ("id", "name", "requirement", "condition")
PROPOSAL_MODULE_KEYS = ("id", "use", "condition")
LEDGER_EVENTS = ("check", "create", "reject", "use", "promote")
USE_EVENTS = ("create", "use")
_MAX_KEYWORDS = 8
_MAX_TYPICAL = 5

_last_data_dir: Path | None = None
_default_config_cache: dict | None = None


def _default_config() -> dict:
    global _default_config_cache
    if _default_config_cache is None:
        from harness.config import load_config
        _default_config_cache = load_config(util.ROOT / "config" / "sfmh.toml")
    return _default_config_cache


def _types_setting(config: dict | None, key: str):
    return (config if config is not None else _default_config())["types"][key]


def remember_data_dir(data_dir: Path | str | None) -> None:
    """Data directory used to find provisional types when a caller only has a type ID.

    research.common sets it (S1-S5); S7/S10 call `load_type(type_id)` without a data
    directory and fall back to it (then to `<root>/data`, the worker default).
    """
    global _last_data_dir
    if data_dir is not None:
        _last_data_dir = Path(data_dir)


def _data_dir(data_dir: Path | str | None) -> Path:
    if data_dir is not None:
        return Path(data_dir)
    return _last_data_dir if _last_data_dir is not None else util.ROOT / "data"


def provisional_dir(data_dir: Path | str | None = None, config: dict | None = None) -> Path:
    return _data_dir(data_dir) / _types_setting(config, "provisional_dir")


def ledger_path(data_dir: Path | str | None = None, config: dict | None = None) -> Path:
    return _data_dir(data_dir) / _types_setting(config, "ledger_file")


def is_provisional_id(type_id: Any) -> bool:
    return isinstance(type_id, str) and type_id.startswith(PROVISIONAL_PREFIX) \
        and bool(_TYPE_ID_RE.match(type_id))


def provisional_id(slug: str) -> str:
    """`prov_<ascii slug>`; raises TypeDefinitionError when nothing ASCII is left."""
    text = unicodedata.normalize("NFKD", str(slug or "")).encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", "_", text).strip("_")
    if text.startswith(PROVISIONAL_PREFIX):
        text = text[len(PROVISIONAL_PREFIX):]
    text = text[:40].strip("_")
    if not text:
        raise TypeDefinitionError("slug: needs ASCII letters or digits for the provisional type ID")
    return PROVISIONAL_PREFIX + text


def list_provisional(data_dir: Path | str | None = None, config: dict | None = None) -> list[str]:
    folder = provisional_dir(data_dir, config)
    if not folder.is_dir():
        return []
    return sorted(p.stem for p in folder.glob("*.toml") if is_provisional_id(p.stem))


def load_provisional(type_id: str, data_dir: Path | str | None = None, *,
                     config: dict | None = None) -> dict:
    """Read and validate one provisional (or promoted) type from the data directory."""
    if not is_provisional_id(type_id):
        raise TypeDefinitionError(f"not a provisional type id {type_id!r}")
    return load_type(type_id, provisional_dir(data_dir, config), config=config)


def load_provisional_all(data_dir: Path | str | None = None, *,
                         config: dict | None = None) -> dict[str, dict]:
    """Every readable provisional type; a broken file is skipped (it must not stop other jobs)."""
    out = {}
    for tid in list_provisional(data_dir, config):
        try:
            out[tid] = load_provisional(tid, data_dir, config=config)
        except TypeDefinitionError:
            continue
    return out


def load_all_with_provisional(directory: Path | str | None = None, *, data_dir: Path | str | None = None,
                              config: dict | None = None) -> dict[str, dict]:
    """Official definitions plus the provisional ones (official IDs win; prefixes never collide)."""
    found = load_all(directory, config=config)
    for tid, defn in load_provisional_all(data_dir, config=config).items():
        found.setdefault(tid, defn)
    return found


def definition_summary(defn: dict) -> dict:
    """The ledger's 定義の要旨 (LEDGER §5.1): required top slots, standard modules, research depth."""
    return {"required_slots": [s["id"] for s in defn["slots"] if s.get("requirement") == "required"],
            "standard_modules": standard_modules(defn),
            "research_depth": defn.get("research_depth")}


def make_provisional(type_id: str, name: str, description: str, *, base: dict) -> dict:
    """A provisional definition derived from `base` with only §4.2 fields changed.

    Returns the validated dict; nothing is written. Gates, skeleton order and
    disclosure duties are not part of a type definition, so cannot be relaxed
    here (R-4-7). (M1 receiving end; S1 builds from a model proposal with
    `build_provisional`.)
    """
    defn = copy.deepcopy(base)
    defn.update(id=type_id, name=name, description=description, status="provisional", use_count=0)
    errors = validate_type(defn)
    if errors:
        raise TypeDefinitionError("; ".join(errors))
    return defn


def _strings(value: Any, key: str, errors: list[str], limit: int) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
        errors.append(f"{key}: expected a list of strings")
        return []
    return list(dict.fromkeys(v.strip() for v in value if v.strip()))[:limit]


def _proposal_slots(raw: Any, errors: list[str]) -> list[dict] | None:
    if raw is None:
        return None
    if not isinstance(raw, list) or any(not isinstance(s, dict) for s in raw):
        errors.append("slots: expected an array of tables")
        return None
    if [s.get("id") for s in raw] != [sid for sid, _ in FIXED_SLOTS]:
        errors.append("slots: the 8 fixed slots must keep the REQ §7.2 order (R-4-7)")
    slots = []
    for slot in raw:
        bad = sorted(k for k in slot if k not in PROPOSAL_SLOT_KEYS)
        if bad:
            errors.append(f"slots.{slot.get('id')}: items outside REQ §4.2 ({', '.join(bad)})")
        row = {"id": slot.get("id"), "name": slot.get("name"), "requirement": slot.get("requirement")}
        if str(slot.get("condition") or "").strip():
            row["condition"] = str(slot["condition"]).strip()
        slots.append(row)
    return slots


def _proposal_modules(raw: Any, errors: list[str], notes: list[str]) -> list[dict] | None:
    if raw is None:
        return None
    if not isinstance(raw, list) or any(not isinstance(m, dict) for m in raw):
        errors.append("modules: expected an array of tables")
        return None
    modules, seen = [], set()
    for module in raw:
        mid = module.get("id")
        bad = sorted(k for k in module if k not in PROPOSAL_MODULE_KEYS)
        if bad:
            errors.append(f"modules.{mid}: items outside REQ §4.2 ({', '.join(bad)})")
            continue
        if mid not in MODULE_IDS:
            notes.append(f"未知のモジュール {mid!r} を落とした")
            continue
        if mid in FIXED_MODULES or mid in WHEN_APPLICABLE_MODULES:
            notes.append(f"固定モジュール {mid} は型で指定しないので落とした")
            continue
        if mid in seen:
            notes.append(f"重複したモジュール {mid} を落とした")
            continue
        seen.add(mid)
        row = {"id": mid, "use": module.get("use")}
        if str(module.get("condition") or "").strip():
            row["condition"] = str(module["condition"]).strip()
        modules.append(row)
    return modules


def build_provisional(proposal: Any, *, base: dict, config: dict | None = None) -> tuple[dict, list[str]]:
    """A validated provisional definition from a model proposal, and notes on dropped items.

    Raises TypeDefinitionError (all reasons joined) when the proposal tries to change
    anything outside REQ §4.2 or breaks the fixed skeleton: extra keys (gate rules,
    budgets, lane, status...), slots out of the REQ §7.2 order or renamed, an always
    required slot made optional, or a definition `validate_type` rejects. Unknown
    module IDs and fixed modules are dropped and noted (WP-M2-03 要件 3).
    """
    errors: list[str] = []
    notes: list[str] = []
    if not isinstance(proposal, dict):
        raise TypeDefinitionError("proposal: expected a table")
    if not isinstance(base, dict) or base.get("status") != "official" or is_provisional_id(base.get("id")):
        raise TypeDefinitionError("base: must be an official type definition")
    extra = sorted(k for k in proposal if k not in PROPOSAL_KEYS)
    if extra:
        errors.append(f"proposal: items outside REQ §4.2 may not be set ({', '.join(extra)}) (R-4-7)")
    if proposal.get("base") not in (None, base.get("id")):
        errors.append("base: does not match the base definition")
    name, description = proposal.get("name"), proposal.get("description")
    for key, value in (("name", name), ("description", description)):
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{key}: must be a nonempty string")
    type_id = ""
    try:
        type_id = provisional_id(proposal.get("slug") or "")
    except TypeDefinitionError as exc:
        errors.append(str(exc))
    slots = _proposal_slots(proposal.get("slots"), errors)
    modules = _proposal_modules(proposal.get("modules"), errors, notes)
    depth = proposal.get("research_depth")
    keywords = _strings(proposal.get("keywords"), "keywords", errors, _MAX_KEYWORDS)
    typical = _strings(proposal.get("typical_inputs"), "typical_inputs", errors, _MAX_TYPICAL)
    if not keywords and isinstance(name, str) and name.strip():
        keywords = [name.strip()]

    defn = copy.deepcopy(base)
    defn.update(id=type_id, name=name.strip() if isinstance(name, str) else name,
                description=description.strip() if isinstance(description, str) else description,
                status="provisional", use_count=0, lane=PROVISIONAL_LANE,
                budget_ref=base["budget_ref"], base_type=base["id"], classify={"keywords": keywords})
    if slots is not None:
        defn["slots"] = slots
    if modules is not None:
        defn["modules"] = modules
    if depth is not None:
        defn["research_depth"] = depth
    defn.pop("typical_inputs", None)
    if typical:
        defn["typical_inputs"] = typical
    errors += validate_type(defn, config)
    if errors:
        raise TypeDefinitionError("; ".join(dict.fromkeys(errors)))
    return defn, notes


# --- TOML output (tomllib only reads; definitions are plain tables) -----------------------

_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


def _toml_key(key: str) -> str:
    return key if _BARE_KEY.match(key) else json.dumps(key, ensure_ascii=False)


def _toml_inline(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_inline(v) for v in value) + "]"
    if isinstance(value, dict):
        if not value:
            return "{}"
        return "{ " + ", ".join(f"{_toml_key(k)} = {_toml_inline(v)}" for k, v in value.items()) + " }"
    raise TypeDefinitionError(f"cannot write {type(value).__name__} to TOML")


def _is_table_array(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(isinstance(v, dict) for v in value)


def _toml_table(path: list[str], table: dict, lines: list[str]) -> None:
    scalars = {k: v for k, v in table.items() if not isinstance(v, dict) and not _is_table_array(v)}
    if path and (scalars or not table):
        lines += ["", "[" + ".".join(_toml_key(p) for p in path) + "]"]
    lines += [f"{_toml_key(k)} = {_toml_inline(v)}" for k, v in scalars.items()]
    for key, value in table.items():
        if isinstance(value, dict):
            _toml_table(path + [key], value, lines)
    for key, value in table.items():
        if _is_table_array(value):
            name = ".".join(_toml_key(p) for p in path + [key])
            for item in value:
                lines += ["", f"[[{name}]]"]
                lines += [f"{_toml_key(k)} = {_toml_inline(v)}" for k, v in item.items()]


def dump_toml(defn: dict, *, header: str = "") -> str:
    """TOML text that `tomllib` reads back to the same table (nested values inline)."""
    lines = [f"# {line}" for line in header.splitlines() if line.strip()]
    _toml_table([], defn, lines)
    return "\n".join(lines).lstrip("\n") + "\n"


# --- Storage and the type ledger ----------------------------------------------------------

@contextmanager
def _exclusive(lock_path: Path):
    """Exclusive section across processes (concurrent jobs creating / using provisional types)."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as handle:
        if handle.seek(0, 2) == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (13, 36):
                        raise
                    time.sleep(0.01)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def _lock_path(data_dir, config) -> Path:
    if data_dir is None:   # writes never fall back to the default data directory
        raise ValueError("provisional types: writing needs an explicit data directory")
    ledger = ledger_path(data_dir, config)
    return ledger.with_name(ledger.name + ".lock")


def read_ledger(data_dir: Path | str | None = None, config: dict | None = None) -> list[dict]:
    """The type ledger rows, oldest first (a torn last line is skipped, never the others)."""
    path = ledger_path(data_dir, config)
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _append_ledger(data_dir, config, entry: dict) -> dict:
    if entry.get("event") not in LEDGER_EVENTS:
        raise ValueError(f"unknown ledger event {entry.get('event')!r}")
    path = ledger_path(data_dir, config)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n"
    with path.open("ab") as handle:
        handle.write(line.encode("utf-8"))
        handle.flush()
        os.fsync(handle.fileno())
    return entry


def _entry(event: str, *, job_id: str | None, type_id: str | None, now: str | None, **fields) -> dict:
    row = {"at": now or util.now_iso(), "event": event, "job_id": job_id, "type_id": type_id}
    row.update({k: v for k, v in fields.items() if v is not None})
    return row


def record_check(*, data_dir, job_id: str, check: str, sufficient: bool, existing_type: str | None,
                 config: dict | None = None, now: str | None = None) -> dict:
    """R-4-5: one line with the result of "is an existing type + modules enough?"."""
    with _exclusive(_lock_path(data_dir, config)):
        return _append_ledger(data_dir, config, _entry(
            "check", job_id=job_id, type_id=None, now=now, check=str(check).strip(),
            sufficient=bool(sufficient), existing_type=existing_type))


def record_reject(*, data_dir, job_id: str, errors: str, proposal_name: str | None, base: str | None,
                  config: dict | None = None, now: str | None = None) -> dict:
    """A proposal that was not adopted (R-4-7 violation or an invalid definition)."""
    with _exclusive(_lock_path(data_dir, config)):
        return _append_ledger(data_dir, config, _entry(
            "reject", job_id=job_id, type_id=None, now=now, name=proposal_name, base=base, errors=errors))


def _write_definition(defn: dict, data_dir, config) -> None:
    header = ("仮型の定義（REQ §4.3。S1 が自動で作成し、正式化も台帳への記録で行う）。\n"
              f"数値の予算は config の [budgets.{defn['budget_ref']}] を参照する。")
    util.atomic_write_text(provisional_dir(data_dir, config) / f"{defn['id']}.toml",
                           dump_toml(defn, header=header))


def _users(rows: list[dict], type_id: str) -> list[str]:
    return list(dict.fromkeys(r.get("job_id") for r in rows
                              if r.get("type_id") == type_id and r.get("event") in USE_EVENTS
                              and r.get("job_id")))


def _use_locked(type_id: str, *, data_dir, job_id: str, config, now) -> dict:
    defn = load_provisional(type_id, data_dir, config=config)
    users = _users(read_ledger(data_dir, config), type_id)
    counted = job_id not in users
    if counted:
        users.append(job_id)
        _append_ledger(data_dir, config, _entry(
            "use", job_id=job_id, type_id=type_id, now=now, name=defn["name"], use_count=len(users),
            status=defn["status"]))
    changed = defn.get("use_count") != len(users)
    defn["use_count"] = len(users)
    promoted = False
    if defn["status"] == "provisional" and len(users) >= _types_setting(config, "provisional_promotion_uses"):
        defn["status"] = "official"
        promoted = changed = True
        _append_ledger(data_dir, config, _entry(
            "promote", job_id=job_id, type_id=type_id, now=now, name=defn["name"], use_count=len(users),
            users=users, summary=definition_summary(defn), status="official"))
    if changed:
        _write_definition(defn, data_dir, config)
    return {"type_id": type_id, "use_count": len(users), "counted": counted, "promoted": promoted,
            "status": defn["status"], "definition": defn}


def record_use(type_id: str, *, data_dir, job_id: str, config: dict | None = None,
               now: str | None = None) -> dict:
    """A job used the provisional type: count distinct jobs, promote at the threshold (R-4-4).

    Idempotent per job ID: resuming or redoing the same job never counts twice.
    """
    if not job_id:
        raise ValueError("record_use needs the job ID")
    with _exclusive(_lock_path(data_dir, config)):
        return _use_locked(type_id, data_dir=data_dir, job_id=job_id, config=config, now=now)


def create_provisional(defn: dict, *, data_dir, job_id: str, check: str, notes: list[str] | None = None,
                       config: dict | None = None, now: str | None = None) -> dict:
    """Save a provisional type (atomic write) and record its creation in the ledger (R-4-3).

    The creating job is its first user. When the same ID already exists (another job
    proposed the same slug first), the existing definition is kept and this job is
    recorded as a use of it (`created` False).
    """
    if not is_provisional_id(defn.get("id")) or defn.get("status") != "provisional":
        raise TypeDefinitionError("create_provisional: needs a provisional definition with a prov_ ID")
    if not job_id:
        raise ValueError("create_provisional needs the job ID")
    errors = validate_type(defn, config)
    if errors:
        raise TypeDefinitionError("; ".join(errors))
    with _exclusive(_lock_path(data_dir, config)):
        path = provisional_dir(data_dir, config) / f"{defn['id']}.toml"
        if not path.exists():
            saved = dict(copy.deepcopy(defn), use_count=1)
            _write_definition(saved, data_dir, config)
            _append_ledger(data_dir, config, _entry(
                "create", job_id=job_id, type_id=saved["id"], now=now, name=saved["name"],
                base=saved.get("base_type"), summary=definition_summary(saved), check=str(check).strip(),
                notes=list(notes or []) or None, use_count=1, status="provisional"))
            created = True
        else:
            created = False
        result = _use_locked(defn["id"], data_dir=data_dir, job_id=job_id, config=config, now=now)
        return dict(result, created=created)


def register_provisional(defn: dict, *, data_dir: Path | str, reason: str) -> None:
    """M1 stub kept for its test (tests/test_research_types.py). Use `create_provisional`."""
    raise NotImplementedError("use create_provisional(defn, data_dir=, job_id=, check=) (WP-M2-03)")
