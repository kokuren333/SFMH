"""S1: type classification, entity resolution, PICO, dedupe key (REQ §4.1, §5.4, §10.5).

Rules decide the type when they are unambiguous; otherwise the `classify`
model decides and the ambiguity is recorded (R-4-1). Entities always come from
the `classify` model's structured output and are resolved against the CKG
(canonical + this job's diff) by normalized alias match (R-5-3).
"""

from __future__ import annotations

import re
import unicodedata

from harness import types as type_defs
from harness import util
from harness.errors import PermanentError

from . import common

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


def classify_schema(type_ids: list[str]) -> dict:
    related = dict(_ENTITY, required=_ENTITY["required"] + ["role"],
                   properties=dict(_ENTITY["properties"],
                                   role={"type": "string", "enum": ["primary", "mention"]}))
    return {
        "type": "object", "additionalProperties": False,
        "required": ["type", "type_candidates", "title", "slug", "subject", "related", "pico"],
        "properties": {
            "type": {"type": "string", "enum": type_ids},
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


def dedupe_key(type_id: str, entity_ids: list[str], pico: dict | None) -> str:
    """R-10-12: type + sorted resolved entity IDs (+ cq: the 4 PICO entity IDs)."""
    key = f"{type_id}|{','.join(sorted(set(entity_ids)))}"
    if pico is not None:
        key += "|" + ";".join(f"{role[0].upper()}={(pico.get(role) or {}).get('entity_id') or '-'}"
                              for role in PICO_ROLES)
    return key


class _Resolver:
    """Resolve model-proposed entities to existing IDs, or new diff entities (R-5-3)."""

    def __init__(self, ctx, view, writer):
        self.ctx, self.view, self.writer = ctx, view, writer
        self.created: dict[str, str] = {}   # normalized name|type -> id created in this run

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
    definitions = common.load_types(ctx)
    type_ids = sorted(definitions)

    requested = payload.get("type")
    if requested is not None and requested not in definitions:
        raise PermanentError(f"unsupported type {requested!r}")
    rule_type, rule_candidates = type_defs.classify_by_rules(text, definitions)
    fixed_type = requested or rule_type

    result = ctx.memo("classify", lambda: _classify(ctx, text, type_ids, fixed_type, rule_candidates))
    out = result["output"]

    if requested:
        type_id, decided_by = requested, "input"
    elif rule_type:
        type_id, decided_by = rule_type, "rule"
    else:
        type_id, decided_by = out["type"], "model"
    candidates = list(dict.fromkeys(
        rule_candidates + [c["type"] for c in out.get("type_candidates", [])] + [out["type"]]))
    if type_id not in candidates:
        candidates.insert(0, type_id)
    defn = definitions[type_id]
    low_confidence = decided_by == "model" and len(candidates) > 1
    if decided_by != "input" and out["type"] != type_id:
        low_confidence = True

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
        return {"entities": entities, "pico": pico}

    resolved = ctx.memo("resolve", resolve_all)
    entities, pico = resolved["entities"], resolved["pico"]

    key_ids = [e["entity_id"] for e in entities if e["role"] in ("subject", "primary")]
    key = dedupe_key(type_id, key_ids, pico)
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
        "prompt_version": result.get("prompt_version", ""),
    }


def _classify(ctx, text, type_ids, fixed_type, rule_candidates):
    res = common.model_call(
        ctx, "classify", "research_classify", input_text=text, schema=classify_schema(type_ids),
        variables={"type_ids": ", ".join(type_ids), "fixed_type": fixed_type or "（未決定）",
                   "rule_candidates": ", ".join(rule_candidates) or "（なし）"})
    return {"output": res.output, "prompt_version": res.prompt_version, "model": res.model_id}
