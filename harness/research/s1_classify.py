"""S1: type classification, entity resolution, PICO, dedupe key (REQ §4.1, §5.4, §10.5).

Rules decide the type when they are unambiguous; otherwise the `classify`
model decides and the ambiguity is recorded (R-4-1). When the model answers
「どの型にも合わない」 (`NONE_TYPE`) and no rule or input fixed the type, a second
call checks "existing type + modules" (one ledger line, R-4-5) and may propose a
provisional type; only a proposal that `types.build_provisional` accepts is
saved (R-4-3, R-4-7), otherwise the base / nearest existing type is used. Every
job that uses a provisional type is counted once in the type ledger, which
promotes it at `[types] provisional_promotion_uses` (R-4-4). Entities always come from
the `classify` model's structured output and are resolved against the CKG
(canonical + this job's diff) by normalized alias match (R-5-3).
"""

from __future__ import annotations

import re
import unicodedata

from harness import types as type_defs
from harness import util
from harness.errors import PermanentError

from harness.extract import merge_rules

from . import common, entity_clarify

ENTITY_TYPES = ["disease", "drug", "concept", "guideline", "trial", "test", "criteria",
                "procedure", "organization"]
ALIAS_TYPES = ["ja", "en", "abbr", "former", "brand", "generic", "reading"]
PICO_ROLES = ("population", "intervention", "comparator", "outcome")

_ENTITY = {
    "type": "object", "additionalProperties": False,
    "required": ["name_ja", "name_en", "entity_type", "aliases"],
    "properties": {
        "name_ja": {"type": "string"},
        "name_en": {"type": ["string", "null"]},
        "entity_type": {"type": "string", "enum": ENTITY_TYPES},
        "aliases": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["text", "alias_type"],
            "properties": {"text": {"type": "string"},
                           "alias_type": {"type": "string", "enum": ALIAS_TYPES}}}},
    },
}
_ENTITY_OR_NULL = dict(_ENTITY, type=["object", "null"])


NONE_TYPE = "none"   # 「どの型にも合わない」(WP-M2-03). Never a type ID: IDs come from files.
PROVISIONAL_PROMPT = "research_provisional"
SLOT_REQUIREMENTS = list(type_defs.SLOT_REQUIREMENTS)
PROPOSAL_MODULE_IDS = [m for m in type_defs.MODULE_IDS
                       if m not in type_defs.FIXED_MODULES + type_defs.WHEN_APPLICABLE_MODULES]


def classify_schema(type_ids: list[str]) -> dict:
    related = dict(_ENTITY, required=_ENTITY["required"] + ["role"],
                   properties=dict(_ENTITY["properties"],
                                   role={"type": "string", "enum": ["primary", "mention"]}))
    return {
        "type": "object", "additionalProperties": False,
        "required": ["type", "type_candidates", "title", "slug", "subject", "related", "pico"],
        "properties": {
            "type": {"type": "string", "enum": list(type_ids) + [NONE_TYPE]},
            "type_candidates": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["type", "reason"],
                "properties": {"type": {"type": "string", "enum": type_ids},
                               "reason": {"type": "string"}}}},
            "title": {"type": "string"},
            "slug": {"type": "string"},
            "subject": _ENTITY,
            "related": {"type": "array", "items": related},
            "pico": {"type": ["object", "null"], "additionalProperties": False,
                     "required": list(PICO_ROLES),
                     "properties": {role: _ENTITY_OR_NULL for role in PICO_ROLES}},
        },
    }


def provisional_schema(type_ids: list[str], base_ids: list[str]) -> dict:
    """Second call when the classifier said 「どの型にも合わない」: fit check + proposal (R-4-5)."""
    nullable = {"type": ["string", "null"]}
    slot = {"type": "object", "additionalProperties": False,
            "required": ["id", "name", "requirement", "condition"],
            "properties": {"id": {"type": "string", "enum": [s for s, _ in type_defs.FIXED_SLOTS]},
                           "name": {"type": "string"},
                           "requirement": {"type": "string", "enum": SLOT_REQUIREMENTS},
                           "condition": nullable}}
    module = {"type": "object", "additionalProperties": False, "required": ["id", "use", "condition"],
              "properties": {"id": {"type": "string", "enum": PROPOSAL_MODULE_IDS},
                             "use": {"type": "string", "enum": list(type_defs.MODULE_USES)},
                             "condition": nullable}}
    strings = {"type": "array", "items": {"type": "string"}}
    proposal = {
        "type": ["object", "null"], "additionalProperties": False,
        "required": list(type_defs.PROPOSAL_KEYS),
        "properties": {
            "slug": {"type": "string"}, "name": {"type": "string"}, "description": {"type": "string"},
            "base": {"type": "string", "enum": list(base_ids)},
            "typical_inputs": strings, "keywords": strings,
            "research_depth": {"type": "string", "enum": list(type_defs.RESEARCH_DEPTHS)},
            "slots": {"type": "array", "items": slot},
            "modules": {"type": "array", "items": module},
        },
    }
    return {"type": "object", "additionalProperties": False,
            "required": ["existing_type", "sufficient", "check", "proposal"],
            "properties": {"existing_type": {"type": "string", "enum": list(type_ids)},
                           "sufficient": {"type": "boolean"}, "check": {"type": "string"},
                           "proposal": proposal}}


def type_catalog(definitions: dict[str, dict]) -> str:
    """One line per type from its definition: id, name, description, typical inputs (仮型 marked)."""
    order = sorted(definitions, key=lambda t: (type_defs.is_provisional_id(t), t))
    lines = []
    for tid in order:
        defn = definitions[tid]
        mark = "（仮型）" if defn.get("status") == "provisional" else (
            "（仮型から正式化）" if type_defs.is_provisional_id(tid) else "")
        line = f"- `{tid}`: {defn['name']}{mark}。{defn['description']}"
        typical = defn.get("typical_inputs") or []
        if typical:
            line += " 典型入力: " + "／".join(f"「{t}」" for t in typical[:3])
        keywords = (defn.get("classify") or {}).get("keywords") or []
        if keywords:
            line += " 手がかりの語: " + "、".join(keywords[:6])
        lines.append(line)
    return "\n".join(lines)


def module_catalog() -> str:
    try:
        from harness.write.modules import MODULE_NAMES
    except Exception:  # noqa: BLE001 - names are only a hint for the model
        MODULE_NAMES = {}
    return "\n".join(f"- `{m}`: {MODULE_NAMES.get(m, m)}" for m in PROPOSAL_MODULE_IDS)


def slot_catalog() -> str:
    lines = []
    for i, (sid, name) in enumerate(type_defs.FIXED_SLOTS, 1):
        note = "（全型で必須）" if sid in type_defs.ALWAYS_REQUIRED_SLOTS else ""
        lines.append(f"  {i}. `{sid}` {name}{note}")
    return "\n".join(lines)


def make_slug(*candidates: str | None) -> str | None:
    for value in candidates:
        if not value:
            continue
        text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
        text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
        text = re.sub(r"-{2,}", "-", text)[:60].strip("-")
        if len(text) >= 3:
            return text
    return None


def dedupe_key(type_id: str, entity_ids: list[str], pico: dict | None, *,
               paper_id: str | None = None) -> str:
    """R-10-12: type + sorted resolved entity IDs (+ cq: the 4 PICO entity IDs,
    + paper: the PMID/DOI of the input when the input was one)."""
    key = f"{type_id}|{','.join(sorted(set(entity_ids)))}"
    if pico is not None:
        key += "|" + ";".join(f"{role[0].upper()}={(pico.get(role) or {}).get('entity_id') or '-'}"
                              for role in PICO_ROLES)
    if paper_id:
        key += f"|ID={paper_id}"
    return key


def paper_identifier(payload: dict) -> str | None:
    """Normalized PMID/DOI of a paper input (M2, R-10-12): `pmid:<digits>` or `doi:<lowercase>`."""
    text = str(payload.get("text", "")).strip()
    kind = payload.get("input_kind")
    if kind == "pmid":
        digits = re.sub(r"\D", "", text)
        return f"pmid:{digits}" if digits else None
    if kind == "doi":
        value = re.sub(r"^(?:doi\s*:\s*)", "", text, flags=re.I).strip().lower()
        return f"doi:{value}" if value else None
    return None


class _Resolver:
    """Resolve model-proposed entities to existing IDs, or new diff entities (R-5-3)."""

    def __init__(self, ctx, view, writer):
        self.ctx, self.view, self.writer = ctx, view, writer
        self.created: dict[str, str] = {}   # normalized name|type -> id created in this run
        self.merge_refusals: list[dict] = []

    def resolve(self, proposal: dict) -> dict:
        name = proposal["name_ja"].strip()
        if not name:
            raise PermanentError("classifier returned an entity without a Japanese name")
        alias_texts = [a["text"] for a in proposal.get("aliases", []) if a.get("text", "").strip()]
        if proposal.get("name_en"):
            alias_texts.append(proposal["name_en"])
        local = self.created.get(f"{util.normalize_for_search(name)}|{proposal['entity_type']}")
        if local:
            return {"entity_id": local, "created": False, "same_as_candidates": [], "ambiguous": False}
        matches = self.view.find_entity(name, alias_texts)
        records = [r for r in (self.view.get("entity", m) for m in matches) if r]
        same_type = [r for r in records if r["entity_type"] == proposal["entity_type"]]
        exact = [r for r in same_type
                 if util.normalize_for_search(r["name_ja"]) == util.normalize_for_search(name)]
        chosen = None
        if len(same_type) == 1 and len(records) == 1:
            chosen = same_type[0]
        elif len(exact) == 1:
            chosen = exact[0]
        if chosen is not None:
            # M2 (WP-M2-10b): do not merge on an obviously wrong alias match
            # (type / English name conflict, alias-only match on a bad alias).
            allowed, reason = merge_rules.alias_merge_allowed(chosen, proposal)
            if not allowed:
                self.merge_refusals.append({"proposal": name, "entity_id": chosen["id"], "reason": reason})
                chosen = None
        if chosen is not None:
            self._add_new_aliases(chosen, proposal)
            return {"entity_id": chosen["id"], "created": False, "same_as_candidates": [],
                    "ambiguous": False}
        entity_id = util.new_id("entity")
        stamp = common.now(self.ctx)
        origin = {"job_id": self.ctx.job_id if util.is_valid_id(self.ctx.job_id, "job") else None,
                  "source_id": None}
        aliases, seen = [], {util.normalize_for_search(name)}
        for alias in self._alias_list(proposal):
            norm = util.normalize_for_search(alias["text"])
            if norm and norm not in seen:
                seen.add(norm)
                aliases.append(dict(alias, origin=origin, added_at=stamp))
        record = {
            "id": entity_id, "record_type": "entity", "schema_version": 1,
            "entity_type": proposal["entity_type"], "name_ja": name,
            "name_en": proposal.get("name_en") or None, "codes": {}, "aliases": aliases,
            "same_as_candidates": sorted(r["id"] for r in records),
        }
        self.writer.add(record)
        self.created[f"{util.normalize_for_search(name)}|{proposal['entity_type']}"] = entity_id
        return {"entity_id": entity_id, "created": True,
                "same_as_candidates": record["same_as_candidates"], "ambiguous": bool(records)}

    @staticmethod
    def _alias_list(proposal):
        out = [{"text": a["text"].strip(), "alias_type": a["alias_type"]}
               for a in proposal.get("aliases", []) if a.get("text", "").strip()]
        if proposal.get("name_en"):
            out.append({"text": proposal["name_en"].strip(), "alias_type": "en"})
        return out

    def _add_new_aliases(self, record, proposal):
        known = {util.normalize_for_search(record["name_ja"])}
        known |= {util.normalize_for_search(a["text"]) for a in record.get("aliases", [])}
        if record.get("name_en"):
            known.add(util.normalize_for_search(record["name_en"]))
        fresh = [a for a in self._alias_list(proposal) if util.normalize_for_search(a["text"]) not in known]
        for alias_type in sorted({a["alias_type"] for a in fresh}):
            self.writer.add_aliases(record["id"], [a["text"] for a in fresh if a["alias_type"] == alias_type],
                                    alias_type=alias_type)


def run(ctx) -> dict:
    payload = ctx.input
    text = str(payload.get("text", "")).strip()
    if not text:
        raise PermanentError("S1 needs input text")
    definitions = common.load_types(ctx)      # official + provisional (WP-M2-03)
    if NONE_TYPE in definitions:
        raise PermanentError(f"type id {NONE_TYPE!r} is reserved for 「どの型にも合わない」")
    type_ids = sorted(definitions)

    requested = payload.get("type")
    if requested is not None and requested not in definitions:
        raise PermanentError(f"unsupported type {requested!r}")
    # D-33 scene 1 (WP-M2-07B): a subject that splits into several CKG concepts is asked back
    # before any model call (entry jobs), or recorded and decided by the classifier (CLI).
    clarify = entity_clarify.decide(ctx, text, payload, common.ckg_view(ctx), common.config(ctx))
    if clarify["action"] == "ask":
        return clarify["result"]
    text = clarify["text"]
    rule_type, rule_candidates = type_defs.classify_by_rules(text, definitions)
    fixed_type = requested or rule_type

    result = ctx.memo("classify", lambda: _classify(ctx, text, definitions, fixed_type, rule_candidates))
    out = result["output"]

    provisional = None
    if requested:
        type_id, decided_by = requested, "input"
    elif rule_type:
        type_id, decided_by = rule_type, "rule"
    elif out["type"] == NONE_TYPE:
        # The classifier found no fitting type: check "existing type + modules" first (R-4-5),
        # then adopt a provisional type only from a valid proposal (R-4-3, R-4-7).
        provisional = ctx.memo("provisional", lambda: _provisional(ctx, text, definitions))
        type_id, decided_by = provisional["type"], "model"
        if provisional.get("created_type"):
            definitions = dict(definitions, **{type_id: common.load_type(ctx, type_id)})
    else:
        type_id, decided_by = out["type"], "model"
    model_types = [c["type"] for c in out.get("type_candidates", [])] + [out["type"]]
    candidates = list(dict.fromkeys(rule_candidates + [t for t in model_types if t != NONE_TYPE]))
    if type_id not in candidates:
        candidates.insert(0, type_id)
    low_confidence = decided_by == "model" and len(candidates) > 1
    if decided_by != "input" and out["type"] != type_id and provisional is None:
        low_confidence = True

    use = None
    if type_defs.is_provisional_id(type_id):
        # Every job that actually uses a provisional type is recorded once (resume / redo of
        # the same job never counts); the threshold promotes it in the ledger (R-4-4).
        use = type_defs.record_use(type_id, data_dir=ctx.services.data_dir, job_id=ctx.job_id,
                                   config=common.config(ctx), now=common.now(ctx))
        definitions = dict(definitions, **{type_id: use["definition"]})
    defn = definitions[type_id]

    view, writer = common.ckg_view(ctx), common.diff_writer(ctx)

    def resolve_all():
        resolver = _Resolver(ctx, view, writer)
        entities = []
        subject = resolver.resolve(out["subject"])
        entities.append(dict(subject, role="subject", name_ja=out["subject"]["name_ja"],
                             entity_type=out["subject"]["entity_type"]))
        for rel in out.get("related", []):
            info = resolver.resolve(rel)
            entities.append(dict(info, role=rel["role"], name_ja=rel["name_ja"],
                                 entity_type=rel["entity_type"]))
        pico = None
        if defn["has_pico"]:
            pico = {}
            for role in PICO_ROLES:
                proposal = (out.get("pico") or {}).get(role)
                if proposal:
                    info = resolver.resolve(proposal)
                    pico[role] = dict(info, name_ja=proposal["name_ja"],
                                      entity_type=proposal["entity_type"])
                else:
                    pico[role] = None
        return {"entities": entities, "pico": pico, "merge_refusals": resolver.merge_refusals}

    resolved = ctx.memo("resolve", resolve_all)
    entities, pico = resolved["entities"], resolved["pico"]

    key_ids = [e["entity_id"] for e in entities if e["role"] in ("subject", "primary")]
    key = dedupe_key(type_id, key_ids, pico,
                     paper_id=paper_identifier(payload) if type_id == "paper" else None)
    slug = payload.get("slug") or make_slug(out.get("slug"), out["subject"].get("name_en"),
                                            out.get("title")) or f"article-{common.short_key(key)[:10]}"
    article_id = ctx.memo("article_id", lambda: util.new_id("article"))
    includes_intervention = bool(defn["includes_intervention"])
    drug_involved = any(e.get("entity_type") == "drug" for e in entities) or any(
        (pico or {}).get(r) and pico[r].get("entity_type") == "drug" for r in ("intervention", "comparator"))

    return {
        "type": type_id,
        "type_name": defn["name"],
        "type_decided_by": decided_by,
        "type_candidates": candidates,
        "type_low_confidence": low_confidence,
        "model_type_suggestion": out["type"],
        "provisional_type": defn["status"] == "provisional",
        # WP-M2-03: the fit check and a newly created provisional type (completion report,
        # R-3-4), and the use / promotion of a provisional type by this job.
        "provisional_check": (provisional or {}).get("check_record"),
        "provisional_created": (provisional or {}).get("created_record"),
        "provisional_use": None if use is None else {
            "type_id": use["type_id"], "use_count": use["use_count"], "status": use["status"],
            "promoted": bool(use["promoted"] or (provisional or {}).get("promoted_on_create")),
        },
        "input_kind": payload.get("input_kind", "text"),
        "title": out.get("title") or text[:60],
        "slug": slug,
        "article_id": article_id,
        "subject_entity_id": entities[0]["entity_id"],
        "entities": entities,
        "pico": pico,
        "dedupe_key": key,
        "dedupe_hash": util.sha256_text(key)[:16],
        "includes_intervention": includes_intervention,
        "drug_involved": drug_involved,
        "same_as_candidates": sorted({c for e in entities for c in e.get("same_as_candidates", [])}),
        "entity_merge_refusals": resolved.get("merge_refusals", []),
        "subject_clarification": entity_clarify.finish_default(clarify["record"], entities[0]["entity_id"]),
        "prompt_version": result.get("prompt_version", ""),
    }


def _classify(ctx, text, definitions, fixed_type, rule_candidates):
    type_ids = sorted(definitions)
    res = common.model_call(
        ctx, "classify", "research_classify", input_text=text, schema=classify_schema(type_ids),
        variables={"type_ids": ", ".join(type_ids), "fixed_type": fixed_type or "（未決定）",
                   "rule_candidates": ", ".join(rule_candidates) or "（なし）",
                   "type_catalog": type_catalog(definitions), "none_type": NONE_TYPE})
    return {"output": res.output, "prompt_version": res.prompt_version, "model": res.model_id}


def _provisional(ctx, text, definitions):
    """Fit check (ledger line), then a provisional type from a valid proposal, else an existing type.

    Returns {type, check_record, created_record, created_type, promoted_on_create}. The
    result is memoised by the caller so a resumed S1 does not ask or record twice.
    """
    config, data_dir, now = common.config(ctx), ctx.services.data_dir, common.now(ctx)
    type_ids = sorted(definitions)
    base_ids = sorted(t for t, d in definitions.items()
                      if d.get("status") == "official" and not type_defs.is_provisional_id(t))
    res = common.model_call(
        ctx, "classify", PROVISIONAL_PROMPT, input_text=text,
        schema=provisional_schema(type_ids, base_ids),
        variables={"type_catalog": type_catalog(definitions), "module_catalog": module_catalog(),
                   "slot_catalog": slot_catalog(), "base_ids": ", ".join(base_ids),
                   "depths": "／".join(type_defs.RESEARCH_DEPTHS)})
    out = res.output
    existing = out["existing_type"]
    proposal = out.get("proposal")
    sufficient = bool(out["sufficient"]) or proposal is None
    check = str(out.get("check") or "").strip() or "（検討結果の記載なし）"
    type_defs.record_check(data_dir=data_dir, job_id=ctx.job_id, check=check, sufficient=sufficient,
                           existing_type=existing, config=config, now=now)
    record = {"sufficient": sufficient, "check": check, "existing_type": existing, "rejected": None,
              "prompt_version": res.prompt_version}
    found = {"type": existing, "check_record": record, "created_record": None, "created_type": False,
             "promoted_on_create": False}
    if sufficient:
        return found
    base_id = proposal.get("base") if isinstance(proposal, dict) else None
    try:
        if base_id not in base_ids:
            raise type_defs.TypeDefinitionError(f"base: {base_id!r} is not an official type")
        defn, notes = type_defs.build_provisional(proposal, base=definitions[base_id], config=config)
    except type_defs.TypeDefinitionError as exc:
        # Not adopted (R-4-7): process with the base / nearest existing type and keep the reason.
        fallback = base_id if base_id in base_ids else existing
        type_defs.record_reject(data_dir=data_dir, job_id=ctx.job_id, errors=str(exc),
                                proposal_name=(proposal or {}).get("name") if isinstance(proposal, dict) else None,
                                base=base_id, config=config, now=now)
        record["rejected"] = str(exc)
        return dict(found, type=fallback)
    saved = type_defs.create_provisional(defn, data_dir=data_dir, job_id=ctx.job_id, check=check, notes=notes,
                                         config=config, now=now)
    created = saved["definition"]
    return dict(found, type=created["id"], created_type=True, promoted_on_create=saved["promoted"],
                created_record=None if not saved["created"] else {
                    "type_id": created["id"], "name": created["name"], "base": created.get("base_type"),
                    "description": created["description"], "summary": type_defs.definition_summary(created),
                    "notes": notes, "status": created["status"]})
