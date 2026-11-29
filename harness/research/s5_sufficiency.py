"""S5: sufficiency check and return to S3 (REQ §6.4 R-6-12〜R-6-15, §6.1 R-6-2).

Rules decide each item from the claims extracted for this job's collected
source versions (read through CKGView, diff included) and from S3's record.
Only items the rules cannot settle go to the `research` model
(`research_sufficiency`). Named shortfalls produce `{"_goto": "S3"}` while the
return count and the budget allow; the executor enforces the return limit.
Unmet harm items stay in the table for writing and the gate (R-6-13).
"""

from __future__ import annotations

import datetime as _dt
import json
import re
import unicodedata

from harness import label_scope as LS
from harness import types as type_defs

from . import common, profiles as P

MODEL_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["items"],
    "properties": {"items": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["id", "passed", "reason"],
        "properties": {"id": {"type": "string"}, "passed": {"type": "boolean"},
                       "reason": {"type": "string"}}}}},
}
PRIMARY_RESEARCH = {"rct", "sr_ma", "observational"}


class Evidence:
    """Claims of this job's collected source versions, with their sources resolved."""

    def __init__(self, view, sv_ids: list[str]):
        self.view = view
        claim_ids: set[str] = set()
        for sv in sv_ids:
            claim_ids.update(view.claims_for_source_version(sv, active_only=True))
        self.claims = []
        for cid in sorted(claim_ids):
            claim = view.get("claim", cid)
            if claim is None:
                continue
            sources, snippets = {}, []
            for snp_id in claim.get("evidence", []):
                snp = view.get("snippet", snp_id)
                if not snp:
                    continue
                snippets.append(snp)
                sv = view.get("source_version", snp["source_version_id"])
                src = view.get("source", sv["source_id"]) if sv else None
                if src:
                    sources[src["id"]] = src
            self.claims.append({"claim": claim, "sources": list(sources.values()), "snippets": snippets})

    def where(self, *, types=None, tier=None, source_types=None, entity=None, jurisdiction=None):
        out = []
        for item in self.claims:
            c = item["claim"]
            if types and c["claim_type"] not in types:
                continue
            if entity and entity not in {e["entity_id"] for e in c.get("entities", [])}:
                continue
            if jurisdiction and c.get("jurisdiction") != jurisdiction:
                continue
            srcs = item["sources"]
            if tier:
                srcs = [s for s in srcs if s.get("tier") == tier]
            if source_types:
                srcs = [s for s in srcs if s.get("source_type") in source_types]
            if (tier or source_types) and not srcs:
                continue
            out.append(item)
        return out


def _norm_name(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").casefold().replace(" ", "")


def _components(name: str) -> set[str]:
    parts = re.split(r"[、，,・/／]|および|及び|ならびに|並びに|または|又は|and|or", name or "")
    return {p for p in (_norm_name(x) for x in parts) if p}


def pico_related(view, element: dict, claim: dict) -> bool:
    """E1: a claim backs a PICO element via the element entity itself, or by name.

    S1 may resolve a PICO element to an entity S4 never tags: a narrower
    population ("早期パーキンソン病" while claims carry "パーキンソン病") or a
    composite outcome ("運動症状、運動合併症…"). Accept a claim entity whose
    name (ja/en/alias, >= 2 chars) is contained in the element name, or equals
    one component of a composite element name (PL-0 A, harness defect).
    """
    ids = {e["entity_id"] for e in claim.get("entities", [])}
    if element.get("entity_id") in ids:
        return True
    target = _norm_name(element.get("name_ja"))
    parts = _components(element.get("name_ja"))
    if not target:
        return False
    for eid in ids:
        ent = view.get("entity", eid) or {}
        names = [ent.get("name_ja"), ent.get("name_en"), *(ent.get("aliases") or [])]
        for n in filter(None, (_norm_name(x if isinstance(x, str) else (x or {}).get("text", "")) for x in names)):
            if len(n) >= 2 and (n in target or n in parts):
                return True
    return False


def _row(item_id, axis, label, status, decided_by="rule", claims=(), sources=(), shortfall=None, note=""):
    return {"id": item_id, "axis": axis, "label": label, "status": status, "decided_by": decided_by,
            "evidence_claim_ids": sorted({i["claim"]["id"] for i in claims}),
            "evidence_source_ids": sorted(set(sources) | {s["id"] for i in claims for s in i["sources"]}),
            "shortfall": shortfall, "note": note}


JP_POSITION_TYPES = {
    "cq": {"recommendation", "conclusion", "regulatory_jp", "insurance", "dosage"},
    "criteria": {"criteria_item", "definition", "recommendation", "regulatory_jp", "insurance"},
}


# D-92: E2 of a CQ is Japan's position in a Japanese guideline. Without a Japanese
# guideline, a label's dosage or a PMDA page (Japanese, tier A) passed E2 (COND1_FIX
# CP-3). Type files may set `source_types` on a jp_position item; this is the default
# for type files (M1) that do not.
JP_POSITION_SOURCE_TYPES = {"cq": ("guideline",)}


def _jp_check(ev: Evidence, claim_types: set[str], tiers=("A",), source_types=None):
    """E2 / C2 / DS1…: Japan's position from a Japanese-language source, or an explicit 'not stated' claim.

    With ``source_types`` (E2 of a CQ: guideline), both must come from a Japanese
    source of those types: the position claim, and the 'not stated' claim
    (「日本のガイドラインに記載なし」 must itself rest on the Japanese guideline).
    Without it (C2, DS1, TS2, DY1) the rule is unchanged.
    """
    def jp_source(s, require_tier):
        return (s.get("jurisdiction") == "JP" and s.get("language") == "ja"
                and (not require_tier or s.get("tier") in tiers)
                and (not source_types or s.get("source_type") in source_types))

    if not source_types:
        hits = [i for i in ev.where(jurisdiction="JP", types=claim_types)
                if any(s.get("tier") in tiers for s in i["sources"])
                and any(jp_source(s, False) for s in i["sources"])]
        silent = ev.where(types={"uncertainty"}, jurisdiction="JP")
        return hits, silent
    hits = [i for i in ev.where(jurisdiction="JP", types=claim_types)
            if any(jp_source(s, True) for s in i["sources"])]
    silent = [i for i in ev.where(types={"uncertainty"}, jurisdiction="JP")
              if any(jp_source(s, True) for s in i["sources"])]
    return hits, silent


def _tier_ok(item: dict, tiers) -> list[dict]:
    """Sources of a claim item within the allowed tiers (tier X is never allowed)."""
    return [s for s in item["sources"] if s.get("tier") in tiers and s.get("tier") != "X"]


def _match_claims(ev: Evidence, *, types=None, tiers=("A", "B"), source_types=None, jurisdiction=None,
                  keywords=None) -> list[dict]:
    out = []
    for item in ev.where(types=set(types) if types else None, jurisdiction=jurisdiction):
        srcs = _tier_ok(item, tiers)
        if source_types:
            srcs = [s for s in srcs if s.get("source_type") in source_types]
        if not srcs:
            continue
        if keywords:
            c = item["claim"]
            text = " ".join([c.get("text", ""), str((c.get("numeric") or {}).get("measure", ""))]).casefold()
            if not any(k.casefold() in text for k in keywords):
                continue
        out.append(item)
    return out


# Legacy shortfall searches of the M1 checks (kept verbatim; type files may override with `query`).
_LEGACY_QUERY = {
    "jp_position": ("{subject} {intervention} 診療ガイドライン 日本", 1),
    "criteria_items": ("{subject} original publication criteria", 2),
    "criteria_table": ("{subject} criteria table items", 2),
    "key_number_primary": ("{intervention} {outcome} randomized controlled trial", 2),
}
_LEGACY_JP_REASON = "日本の立場を日本語の一次資料で確認できていない（記載なしの claim もない）"
_GL_JP_REASON = "日本のガイドラインの出典で日本の立場を確認できていない（ガイドラインに基づく記載なしの claim もない）"


def evaluate(s1: dict, s3: dict, defn: dict, ev: Evidence, values: dict[str, str], *,
             intervention: bool | None = None, input_text: str = "",
             profiles=None) -> tuple[list[dict], list[dict], list[dict]]:
    """(rows, shortfalls, undecided) — undecided rows await the model.

    Efficacy rows follow the type's items; each item names its rule with `check`
    (R-6-14: types without PICO replace E1-E3 in data). Harm rows are H1-H3, or
    "not applicable" for types without interventions and for jobs of
    intervention-only types (daily) whose question has no intervention.
    """
    labels = {row["id"]: row["label"] for row in type_defs.sufficiency_items(defn)}
    collected = s3.get("collected", [])
    by_type = {}
    for c in collected:
        by_type.setdefault(c["source_type"], []).append(c)
    rows, shortfalls, undecided = [], [], []
    if profiles is None:
        profiles = P.active_profiles(defn, s1, ev.view, input_text)
    names = P.subject_names(s1, ev.view, input_text)
    alts_by_item: dict[str, list[str]] = {}

    def short(item, reason, query, step, purpose="efficacy"):
        entry = {"item": item, "reason": reason, "query": common.fill(query, values),
                 "step": step, "purpose": purpose}
        alts = [common.fill(q, values) for q in alts_by_item.get(item, [])]
        if alts:
            entry["alternatives"] = [q for q in alts if q and q != entry["query"]]
        shortfalls.append(entry)
        return reason

    state = {"criteria_items": None}
    for spec in defn["sufficiency"]["efficacy"]:
        iid = spec["id"]
        label = labels[iid]
        check = spec.get("check") or _legacy_check(defn, iid)
        query, step = spec.get("query"), spec.get("step")
        if not query and check in _LEGACY_QUERY:
            query, step = _LEGACY_QUERY[check]
        prof = spec.get("profile")
        if prof and prof not in profiles:
            plabel = (defn.get("profiles") or {}).get(prof, {}).get("label", prof)
            rows.append(_row(iid, "efficacy", label, "not_applicable",
                             note=f"主題が「{plabel}」に当たらないため該当なし"))
            continue
        # THIN_FIX (D-102): per-profile shortfall searches and alternatives (tried in order).
        pq = spec.get("profile_queries") or {}
        prof_q = next((pq[p] for p in profiles if p in pq), None)
        if prof_q:
            query, alts = prof_q[0], list(prof_q[1:])
        else:
            alts = list(spec.get("alt_queries") or [])
        alts_by_item[iid] = alts
        if check in type_defs.SUBJECT_CHECKS:
            _subject_row(check, iid, label, spec, s1, s3, ev, names, rows, short, query, step)
            continue
        if check == "source_floor":
            rows.append(_row(iid, "efficacy", label, "pending", note="他の項目の後に判定"))
            continue
        if check == "pico_tier_a":
            pico = s1.get("pico") or {}
            missing, support, notes = [], [], []
            for role in ("population", "intervention", "comparator", "outcome"):
                element = pico.get(role)
                if not element:
                    notes.append(f"{role}: 指定なし")
                    continue
                found = [i for i in ev.where(tier="A") if pico_related(ev.view, element, i["claim"])]
                if found:
                    support += found
                else:
                    missing.append((role, element["name_ja"]))
            if missing:
                listed = "、".join(f"{r}={n}" for r, n in missing)
                reason = f"ティア A の裏づけ claim がない PICO 要素: {listed}"
                for _, name in missing:
                    short(iid, reason, spec.get("query") or f"{{subject}} {name} ガイドライン", step or 3)
                rows.append(_row(iid, "efficacy", label, "fail", claims=support, shortfall=reason,
                                 note="; ".join(notes)))
            else:
                rows.append(_row(iid, "efficacy", label, "pass", claims=support, note="; ".join(notes)))
        elif check == "jp_position":
            claim_types = set(spec.get("claim_types") or JP_POSITION_TYPES.get(defn["id"], ()))
            source_types = tuple(spec.get("source_types") or JP_POSITION_SOURCE_TYPES.get(defn["id"], ()))
            hits, silent = _jp_check(ev, claim_types, tuple(spec.get("tiers") or ("A",)), source_types or None)
            if hits or silent:
                rows.append(_row(iid, "efficacy", label, "pass", claims=hits + silent,
                                 note="日本の資料には記載なし（uncertainty claim）" if silent and not hits else ""))
            else:
                default_reason = (_LEGACY_JP_REASON if defn["has_pico"] else
                                  "日本の診断基準・指定難病基準との関係を確認できていない")
                if "guideline" in source_types:
                    default_reason = _GL_JP_REASON
                if not spec.get("query") and not defn["has_pico"]:
                    query, step = "{subject} 日本 診断基準 指定難病", 1
                reason = short(iid, spec.get("shortfall") or default_reason, query, step)
                rows.append(_row(iid, "efficacy", label, "fail", shortfall=reason))
        elif check == "key_number_primary":
            primary = ev.where(types={"key_number"}, source_types=PRIMARY_RESEARCH)
            decisive = [i for i in primary if i["claim"].get("decisive")]
            if primary:
                rows.append(_row(iid, "efficacy", label, "pass", claims=decisive or primary))
            else:
                reason = short(iid, spec.get("shortfall") or "キーナンバーを一次研究または SR の原表から取得していない",
                               query, step)
                rows.append(_row(iid, "efficacy", label, "fail", shortfall=reason))
        elif check == "criteria_items":
            items = ev.where(types={"criteria_item"}, tier="A")
            state["criteria_items"] = items
            if items:
                rows.append(_row(iid, "efficacy", label, "pass", claims=items))
            else:
                reason = short(iid, spec.get("shortfall") or "基準の原典（ティア A）から基準の項目を取得していない",
                               query, step)
                rows.append(_row(iid, "efficacy", label, "fail", shortfall=reason))
        elif check == "criteria_table":
            items = state["criteria_items"]
            if items is None:
                items = ev.where(types={"criteria_item"}, tier="A")
            structured = [i for i in items if (i["claim"].get("criteria_item") or {}).get("group")]
            from_table = [i for i in structured if any(
                s.get("snippet_type") == "table_cell" or "表" in s.get("locator", "")
                or "table" in s.get("locator", "").casefold() for s in i["snippets"])]
            if len(from_table) >= 2:
                rows.append(_row(iid, "efficacy", label, "pass", claims=from_table))
            elif len(structured) >= 2:
                undecided.append(_row(iid, "efficacy", label, "undecided", claims=structured,
                                      note="項目はあるが原表から取ったか規則で判定できない"))
            else:
                reason = spec.get("shortfall") or "基準の各項目（所属・順序つき）を原表から取得していない"
                if not items:
                    short(iid, reason, query, step)
                rows.append(_row(iid, "efficacy", label, "fail", claims=structured, shortfall=reason))
        elif check == "claims":
            _claims_row(iid, label, spec, ev, rows, undecided, short)
        elif check == "sources":
            wanted = set(spec["source_types"])
            found = [c for c in collected if c["source_type"] in wanted and c.get("tier") in ("A", "B")
                     and (not spec.get("jurisdiction") or c.get("jurisdiction") == spec["jurisdiction"])]
            if found:
                rows.append(_row(iid, "efficacy", label, "pass", sources=[c["source_id"] for c in found],
                                 claims=ev.where(source_types=wanted)))
            else:
                reason = short(iid, spec.get("shortfall") or f"{label}: 未取得", query, step)
                rows.append(_row(iid, "efficacy", label, "fail", shortfall=reason))
        elif check == "aliases":
            _aliases_row(iid, label, spec, s1, ev, rows, undecided, short)
        elif check == "target_paper":
            _target_paper_row(iid, label, spec, s1, s3, ev, rows, short, input_text)
        else:   # validated away by types.validate_type; kept as a safe default
            rows.append(_row(iid, "efficacy", label, "fail", shortfall=f"未知の判定規則 {check!r}"))

    harm_off = defn["sufficiency"]["harm_not_applicable"] or (
        intervention is False and bool(defn.get("intervention_detect")))
    if harm_off:
        note = defn["sufficiency"].get("harm_not_applicable_note", "該当なし")
        rows += [_row(h, "harm", "該当なし", "not_applicable", note=note) for h in type_defs.HARM_ITEMS]
        return rows, shortfalls, undecided

    # H1
    drugs = LS.drug_entity_ids(LS.article_entity_refs(s1), s1, ev.view) if s1.get("drug_involved") else []
    if not s1.get("drug_involved"):
        rows.append(_row("H1", "harm", labels["H1"], "not_applicable", note="薬剤が関わらない"))
    elif drugs:
        _h1_by_drug(labels["H1"], drugs, ev, rows, short)
    else:
        # No drug entity in S1 (MC-16 then judges no drug either): any label claim settles H1.
        labels_collected = [c["source_id"] for c in by_type.get("label", [])]
        harm_claims = ev.where(types={"harm", "contraindication"}, source_types={"label"})
        if harm_claims:
            rows.append(_row("H1", "harm", labels["H1"], "pass", claims=harm_claims))
        elif labels_collected:
            rows.append(_row("H1", "harm", labels["H1"], "fail", sources=labels_collected,
                             shortfall="添付文書は取得したが重大な副作用・禁忌の claim がない",
                             note="抽出側の不足（再探索では埋まらない）"))
        else:
            reason = short("H1", "添付文書（重大な副作用・禁忌）を確認していない",
                           "{intervention} 添付文書 重大な副作用 禁忌", 5, "harm")
            rows.append(_row("H1", "harm", labels["H1"], "fail", shortfall=reason))
    # H2
    safety = [c["source_id"] for c in by_type.get("pmda_safety", [])]
    if safety:
        rows.append(_row("H2", "harm", labels["H2"], "pass", sources=safety,
                         claims=ev.where(source_types={"pmda_safety"})))
    else:
        reason = short("H2", "PMDA の安全性情報を確認していない", "{intervention} PMDA 安全性情報", 5, "harm")
        rows.append(_row("H2", "harm", labels["H2"], "fail", shortfall=reason))
    # H3
    srs = [c["source_id"] for c in by_type.get("sr_ma", [])]
    sr_harm = ev.where(types={"harm"}, source_types={"sr_ma"})
    if sr_harm:
        rows.append(_row("H3", "harm", labels["H3"], "pass", claims=sr_harm))
    elif srs:
        undecided.append(_row("H3", "harm", labels["H3"], "undecided", sources=srs,
                              claims=ev.where(source_types={"sr_ma"}),
                              note="SR は取得したが有害事象の claim がない"))
    else:
        reason = short("H3", "主要 SR の有害事象を確認していない",
                       "{intervention} systematic review adverse events", 3, "harm")
        rows.append(_row("H3", "harm", labels["H3"], "fail", shortfall=reason))
    return rows, shortfalls, undecided


H1_QUERY = "{name} 添付文書 重大な副作用 禁忌"   # same words as S2's rule_harm query for the intervention


def _h1_by_drug(label, drugs, ev, rows, short) -> None:
    """H1 per drug, on the drugs and the condition of S9's MC-16 (D-92).

    MC-16 wants, for every subject / primary / PICO-intervention drug, a label
    claim of each kind (contraindication, severe harm) or a 「記載なし」 label
    claim. H1 used to pass on one label claim of any drug (COND1_FIX CP-3: only
    dabigatran's insert, then MC-16 blocked at S9). A drug none of whose label
    claims is read gets a named search; a drug whose insert was read but lacks
    the kind is an extraction shortfall (a search would not fill it).
    The class names S1 may list as a drug (「直接作用型経口抗凝固薬」, N4) are judged
    like any drug: no insert exists, so H1 stays unmet. Their search usually is
    S2's rule_harm query already (same words), which run() does not repeat.
    """
    view = ev.view
    by_id = {i["claim"]["id"]: i for i in ev.claims}
    covered, missing = [], []
    for drug in drugs:
        found = LS.label_claims(view, drug)
        kinds = LS.missing_label_kinds(found)
        claims = found["contraindication"] + found["severe_harm"] + found["not_stated"]
        covered += [by_id.get(c["id"]) or {"claim": c, "sources": []} for c in claims]
        if kinds:
            ent = view.get("entity", drug) or {}
            name = ent.get("name_ja") or ent.get("name_en") or drug
            missing.append((name, kinds, LS.label_seen(view, drug)))
    if not missing:
        rows.append(_row("H1", "harm", label, "pass", claims=covered))
        return
    parts = [f"{name}（{'・'.join(kinds)}{'、添付文書は取得済みで抽出の不足' if seen else ''}）"
             for name, kinds, seen in missing]
    reason = "添付文書の禁忌・重大な副作用を確認できていない薬剤: " + "、".join(parts)
    for name, _kinds, seen in missing:
        if not seen:
            short("H1", reason, H1_QUERY.replace("{name}", name), 5, "harm")
    rows.append(_row("H1", "harm", label, "fail", claims=covered, shortfall=reason,
                     note="未確認の薬剤: " + "、".join(name for name, _k, _s in missing)))


_LEGACY_CHECKS_BY_ID = {"E1": "pico_tier_a", "E2": "jp_position", "E3": "key_number_primary",
                        "C1": "criteria_items", "C2": "jp_position", "C3": "criteria_table"}


def _legacy_check(defn: dict, item_id: str) -> str | None:
    """M1 type files had no `check`; their item IDs name the rule."""
    return _LEGACY_CHECKS_BY_ID.get(item_id)


def _claims_row(iid, label, spec, ev, rows, undecided, short) -> None:
    """`claims`: claims of the given types / groups / source types exist (tier A/B by default)."""
    tiers = tuple(spec.get("tiers") or ("A", "B"))
    common_args = dict(tiers=tiers, source_types=set(spec.get("source_types") or []) or None,
                       jurisdiction=spec.get("jurisdiction"), keywords=spec.get("text_keywords"))
    groups = spec.get("claim_type_groups") or []
    if groups:
        found, missing = [], []
        for group in groups:
            hits = _match_claims(ev, types=group["types"], **common_args)
            if hits:
                found += hits
            else:
                missing.append(group["label"])
        if missing:
            reason = (spec.get("shortfall") or label) + "（不足: " + "、".join(missing) + "）"
            short(iid, reason, spec["query"], spec.get("step"))
            rows.append(_row(iid, "efficacy", label, "fail", claims=found, shortfall=reason))
            return
        hits = found
    else:
        hits = _match_claims(ev, types=spec.get("claim_types"), **common_args)
        if not hits:
            reason = short(iid, spec.get("shortfall") or label, spec["query"], spec.get("step"))
            rows.append(_row(iid, "efficacy", label, "fail", shortfall=reason))
            return
    if spec.get("model_confirm"):
        undecided.append(_row(iid, "efficacy", label, "undecided", claims=hits,
                              note="候補の claim はあるが、項目を満たすかは規則で判定できない"))
    else:
        rows.append(_row(iid, "efficacy", label, "pass", claims=hits))


def _aliases_row(iid, label, spec, s1, ev, rows, undecided, short) -> None:
    """`aliases`: the subject's abbreviation expansion / other names are backed by a source.

    Aliases S4 recorded with a source (`origin.source_id`) pass. Aliases only the
    classifier proposed do not count; when definition-like claims exist, the
    model judges whether they state the expansion.
    """
    subject_id = s1.get("subject_entity_id")
    entity = ev.view.get("entity", subject_id) if subject_id else None
    wanted = set(spec["alias_types"])
    backed = [a for a in (entity or {}).get("aliases", [])
              if a.get("alias_type") in wanted and (a.get("origin") or {}).get("source_id")]
    if backed:
        rows.append(_row(iid, "efficacy", label, "pass",
                         sources=sorted({a["origin"]["source_id"] for a in backed}),
                         note="出典つきの別名: " + "、".join(sorted({a["text"] for a in backed}))))
        return
    fallback = _match_claims(ev, types=spec.get("fallback_claim_types") or ["definition"],
                             tiers=("A", "B"))
    # An alias (whoever proposed it) that the source text of a definition-like claim states.
    names = [a["text"] for a in (entity or {}).get("aliases", []) if a.get("alias_type") in wanted]
    stated, found_names = [], set()
    for item in fallback:
        body = _norm_name(" ".join([item["claim"].get("text", "")] + [s.get("text", "") for s in item["snippets"]]))
        hit = {n for n in names if len(_norm_name(n)) >= 2 and _norm_name(n) in body}
        if hit:
            stated.append(item)
            found_names |= hit
    if stated:
        rows.append(_row(iid, "efficacy", label, "pass", claims=stated,
                         note="出典の本文にある別名: " + "、".join(sorted(found_names))))
        return
    if fallback:
        undecided.append(_row(iid, "efficacy", label, "undecided", claims=fallback,
                              note="出典つきの別名はないが、定義の claim に展開が書かれているかは規則で判定できない"))
        return
    reason = short(iid, spec.get("shortfall") or label, spec["query"], spec.get("step"))
    rows.append(_row(iid, "efficacy", label, "fail", shortfall=reason))


def _target_paper_row(iid, label, spec, s1, s3, ev, rows, short, input_text) -> None:
    """`target_paper`: the paper named in the input (PMID/DOI, else title) was collected."""
    from harness.sources.biblio import titles_match
    text = (input_text or "").strip()
    ids = common.paper_ids("", text)
    if not ids and text.isdigit():
        ids = {"pmid": text}
    if not ids and text.lower().startswith(("doi:", "10.")):
        ids = common.paper_ids("", text.split(":", 1)[-1].strip())
    matched = []
    for c in s3.get("collected", []):
        src = ev.view.get("source", c["source_id"]) or {}
        idents = {k: str(v).casefold() for k, v in (src.get("identifiers") or {}).items() if v}
        if ids and any(idents.get(k) == str(v).casefold() for k, v in ids.items()):
            matched.append(c)
        elif not ids and text and titles_match(text, c.get("title", "")):
            matched.append(c)
    if matched:
        rows.append(_row(iid, "efficacy", label, "pass", sources=[c["source_id"] for c in matched],
                         claims=[i for i in ev.claims if any(s["id"] in {c["source_id"] for c in matched}
                                                              for s in i["sources"])]))
        return
    reason = short(iid, spec.get("shortfall") or label, spec["query"], spec.get("step"))
    rows.append(_row(iid, "efficacy", label, "fail", shortfall=reason))



# ---------------------------------------------------------------------------
# THIN_FIX (D-102〜D-104): subject-centred checks (scales, terms, criteria) and the source floor
# ---------------------------------------------------------------------------
PAPER_LIKE = PRIMARY_RESEARCH | {"sr_ma", "review"}
SATISFIED = ("pass", "unverified", "not_applicable")


def _subject_claims(ev: Evidence, s1: dict, names: list[str], tiers=("A", "B")) -> list[dict]:
    """Claims about the subject: tagged with the subject entity, or naming the subject (any wording)."""
    subject_id = s1.get("subject_entity_id")
    out = []
    for item in ev.claims:
        if not _tier_ok(item, tiers):
            continue
        c = item["claim"]
        ids = {e["entity_id"] for e in c.get("entities", [])}
        if (subject_id and subject_id in ids) or P.mentions(c.get("text", ""), names):
            out.append(item)
    return out


def _is_paper(src: dict) -> bool:
    idents = src.get("identifiers") or {}
    return bool(idents.get("pmid") or idents.get("doi")) or src.get("source_type") in PAPER_LIKE


def _is_origin(src: dict, names: list[str]) -> bool:
    """A paper (PMID/DOI or a research type) whose title names the subject."""
    return _is_paper(src) and P.title_mentions(src.get("title", ""), names)


def search_record(s3: dict, pred) -> list[dict]:
    """The searches of S3 that `pred` selects: query, step, round, status, hits, collected."""
    return [{"query": e["query"], "step": e["step"], "round": e.get("round", 0), "status": e["status"],
             "hits": e.get("hits", 0),
             "collected": sum(f.get("outcome") == "collected" for f in e.get("fetched", []))}
            for e in s3.get("steps", []) if pred(e)]


def _subject_row(check, iid, label, spec, s1, s3, ev, names, rows, short, query, step) -> None:
    tiers = tuple(spec.get("tiers") or ("A", "B"))
    about = _subject_claims(ev, s1, names, tiers)

    def fail(note="", claims=()):
        reason = short(iid, spec.get("shortfall") or label, query, step)
        rows.append(_row(iid, "efficacy", label, "fail", claims=claims, shortfall=reason, note=note))

    if check == "origin_source":
        # (a) the original: a paper named after the subject. With textbook_ok (a scale: 「原典または
        # 標準的な定義」), also a standard definition: a definition / criteria item of the subject taken
        # from a paper (the original's title often lacks the name, 「Assessment of coma and impaired
        # consciousness」 for the GCS) or a textbook's definition. Criteria (C5) want the original.
        hits = [i for i in about if any(_is_origin(x, names) for x in _tier_ok(i, tiers))]
        if not hits and spec.get("textbook_ok", True):
            hits = [i for i in about if i["claim"]["claim_type"] in ("definition", "criteria_item")
                    and any(_is_paper(x) for x in _tier_ok(i, tiers))]
            hits = hits or [i for i in about if i["claim"]["claim_type"] == "definition"
                            and any(x.get("source_type") == "textbook" for x in _tier_ok(i, tiers))]
        if hits:
            rows.append(_row(iid, "efficacy", label, "pass", claims=hits))
            return
        seen = [d for d in (s3.get("needs_review", []) + s3.get("dropped", []) + s3.get("unreached", []))
                if P.mentions(d.get("title", "") or "", names)]
        note = ""
        if seen:
            note = "原典の候補はあったが根拠にできていない: " + "、".join(
                f"{(d.get('title') or '')[:40]}（{d.get('reason') or 'needs_review'}）" for d in seen[:4])
        fail(note)
        return
    if check == "scale_scoring":
        found: dict[str, list[dict]] = {g: [] for g, _ in P.SCORING_GROUPS}
        for item in about:
            for g in P.scoring_groups(item["claim"]):
                found[g].append(item)
        missing = [lab for g, lab in P.SCORING_GROUPS if not found[g]]
        support = [i for g, _ in P.SCORING_GROUPS for i in found[g]]
        got = "、".join(lab for g, lab in P.SCORING_GROUPS if found[g]) or "なし"
        if missing:
            reason = (spec.get("shortfall") or label) + "（不足: " + "、".join(missing) + "）"
            short(iid, reason, query, step)
            rows.append(_row(iid, "efficacy", label, "fail", claims=support, shortfall=reason,
                             note="そろった区分: " + got))
        else:
            rows.append(_row(iid, "efficacy", label, "pass", claims=support, note="そろった区分: " + got))
        return

    def with_sources(keep):
        out = []
        for item in about:
            srcs = [x for x in _tier_ok(item, tiers) if keep(x)]
            if srcs:
                out.append(dict(item, sources=srcs))
        return out

    if check == "guideline_level":
        wanted = set(spec["source_types"])
        hits = with_sources(lambda x: x.get("source_type") in wanted
                            and (not spec.get("jurisdiction") or x.get("jurisdiction") == spec["jurisdiction"])
                            and (not spec.get("exclude_jurisdiction")
                                 or x.get("jurisdiction") != spec["exclude_jurisdiction"]))
    elif check == "jp_source":
        hits = with_sources(lambda x: x.get("jurisdiction") == "JP" and x.get("language") == "ja")
    else:   # related_concept
        subject_id = s1.get("subject_entity_id")
        other_names = [e.get("name_ja", "") for e in s1.get("entities", []) if e.get("role") != "subject"]
        hits = [i for i in about if any(e["entity_id"] != subject_id for e in i["claim"].get("entities", []))
                or (other_names and P.mentions(i["claim"].get("text", ""), other_names))]
    if hits:
        rows.append(_row(iid, "efficacy", label, "pass", claims=hits))
    else:
        fail()


def _matching(rows: list[dict]) -> dict[str, str]:
    """Row id -> a source id, each source used once (augmenting paths; small sizes)."""
    owner: dict[str, str] = {}
    sources = {r["id"]: list(r["evidence_source_ids"]) for r in rows}

    def assign(rid, seen):
        for sid in sources[rid]:
            if sid in seen:
                continue
            seen.add(sid)
            if sid not in owner or assign(owner[sid], seen):
                owner[sid] = rid
                return True
        return False

    for r in rows:
        assign(r["id"], set())
    return {rid: sid for sid, rid in owner.items()}


def source_floor(defn: dict, rows: list[dict], profiles, values: dict) -> tuple[list[dict], list[dict]]:
    """Resolve the `source_floor` rows: every counted condition met by a source of its own (D-103).

    The floor of a type is the number of its counted conditions (each names a kind of
    source that may differ from the others'). Conditions met as 「未確認」 (searched,
    nothing found) or not applicable leave the floor. A failing condition keeps the
    floor unmet; it is a shortfall of its own (searched under its own item). When the
    met conditions share sources (fewer distinct sources than conditions), the floor
    names its own search: first the unsearched queries of the sharing conditions, then
    the floor's own. Returns (rows, shortfalls).
    """
    by_id = {r["id"]: r for r in rows}
    specs = {i["id"]: i for i in defn["sufficiency"]["efficacy"]}
    shortfalls, out = [], []
    for spec in defn["sufficiency"]["efficacy"]:
        if spec.get("check") != "source_floor":
            continue
        counts = list(spec["counts"])
        for p in profiles:
            if p in (spec.get("profile_counts") or {}):
                counts = list(spec["profile_counts"][p])
                break
        counted = [by_id[c] for c in counts if c in by_id and by_id[c]["status"] == "pass"]
        excluded = [c for c in counts if c in by_id and by_id[c]["status"] in ("unverified", "not_applicable")]
        failing = [c for c in counts if c not in excluded and c not in {r["id"] for r in counted}]
        floor = len(counts) - len(excluded)
        matched = _matching(counted)
        sources = sorted(set(matched.values()))
        note = (f"下限 {floor}（数える条件: {'・'.join(counts)}"
                + (f"、未確認・該当なしで除外: {'・'.join(excluded)}" if excluded else "") + "）"
                + f"、別々の出典で満たせた条件 {len(matched)}")
        label = by_id[spec["id"]]["label"]
        shared = [r["id"] for r in counted if r["id"] not in matched]
        if not failing and not shared:
            out.append(_row(spec["id"], "efficacy", label, "pass", sources=sources, note=note))
            continue
        parts = []
        if failing:
            parts.append(f"未達の条件: {'・'.join(failing)}")
        if shared:
            parts.append(f"同じ出典で兼ねている条件: {'・'.join(shared)}")
        reason = (spec.get("shortfall") or label) + "（" + "、".join(parts) + "）"
        if shared:
            # One search line per sharing condition (its own query, then its alternatives, in its
            # own step) and one with the floor's queries; the lines run side by side, each tries
            # its options in order, one per round.
            lines = [(specs.get(rid) or {}, rid) for rid in shared] + [(spec, None)]
            for line, rid in lines:
                options = [line.get("query")] + list(line.get("alt_queries") or [])
                options = [common.fill(q, values) for q in dict.fromkeys(q for q in options if q)]
                if options:
                    shortfalls.append({"item": spec["id"], "for": rid, "reason": reason, "query": options[0],
                                       "step": line.get("step", spec.get("step")), "purpose": "efficacy",
                                       "alternatives": options[1:]})
        out.append(_row(spec["id"], "efficacy", label, "fail", sources=sources, shortfall=reason, note=note))
        out[-1]["waits_for"] = failing      # unmet conditions: searched and recorded under their own items
    return out, shortfalls


def unexplored_steps(defn: dict, s3: dict, values: dict, *, intervention: bool, profiles,
                     harm_applicable: bool) -> list[dict]:
    """Steps of the type (for this job) without a single search yet (THIN_FIX D-101)."""
    from .s2_plan import active_order
    order, _ = active_order(defn, intervention=intervention, profiles=profiles)
    done = {e["step"] for e in s3.get("steps", []) if e.get("status") in ("ok", "skipped_no_jp_guideline")}
    out = []
    for st in defn["research"]["steps"]:
        if st["step"] not in order or st["step"] in done:
            continue
        purpose = "harm" if st["purpose"] == "harm" and harm_applicable else "efficacy"
        out.append({"item": f"STEP{st['step']}", "reason": f"段 {st['step']}（{st['label']}）をまだ調べていない",
                    "query": common.fill(st.get("default_query") or "{subject} " + st["label"], values),
                    "step": st["step"], "purpose": purpose})
    return out


def pick_queries(named: list[dict], searched: set[str]) -> tuple[list[dict], list[dict]]:
    """(to search, exhausted): each shortfall takes its first query not searched yet (D-101).

    The same search is never repeated (a mechanical safety valve). A shortfall whose
    query and alternatives were all searched is exhausted: research on it stops and the
    record keeps what was searched.
    """
    todo, exhausted, taken = [], [], set()
    for item in named:
        options = [item["query"]] + list(item.get("alternatives") or [])
        fresh = next((q for q in options if q and q not in searched and q not in taken), None)
        if fresh is None:
            exhausted.append(dict(item, searched=options))
            continue
        taken.add(fresh)
        todo.append(dict(item, query=fresh))
    return todo, exhausted


def deepening(s1: dict, s3: dict, defn: dict, ev: Evidence, values: dict, today: _dt.date,
              old_after: int, *, intervention: bool = True) -> list[dict]:
    """R-6-15 named reasons beyond the table: old guideline, conflicting guidelines.

    For a job without an intervention (term, criteria…), only recommendations on the subject
    itself count as a conflict: a stroke guideline's opposed directions on drugs say nothing
    about the NIHSS (THIN_FIX: term now walks step 3, where this search would be planned).
    """
    out = []
    order = defn["research"]["order"]
    jp_years = [c.get("published_year") for c in s3.get("collected", [])
                if c["source_type"] == "guideline" and c.get("jurisdiction") == "JP" and c.get("published_year")]
    if jp_years and today.year - max(jp_years) > old_after and 4 in order:
        out.append({"item": "guideline_old", "reason": f"日本のガイドライン（{max(jp_years)}年）が発行から"
                    f"{old_after}年超", "query": common.fill(
                        f"{{intervention}} {{subject}} randomized trial {max(jp_years)}-{today.year}", values),
                    "step": 4, "purpose": "efficacy"})
    directions: dict[str, set] = {}
    for item in ev.where(types={"recommendation"}):
        rec = item["claim"].get("recommendation") or {}
        if rec.get("direction") in (None, "not_stated"):
            continue
        target = rec.get("intervention_entity_id") or ""
        if not intervention and target != (s1.get("subject_entity_id") or None):
            continue
        directions.setdefault(target, set()).add(rec["direction"])
    if any(len(d) > 1 for d in directions.values()) and 3 in order:
        out.append({"item": "guideline_conflict", "reason": "ガイドライン同士で推奨の方向が対立している",
                    "query": common.fill("{intervention} {subject} guideline recommendation comparison", values),
                    "step": 3, "purpose": "efficacy"})
    return out


def _affordable(shortfalls: list[dict], budget: dict) -> list[dict]:
    used = budget["used"]["search"]
    total = sum(used.values())
    limit = budget["limits"]["search"]
    reserved_left = max(0, budget["reserved"]["search"] - used["harm"])
    out = []
    for item in shortfalls:
        ceiling = limit if item["purpose"] == "harm" else limit - reserved_left
        if total < ceiling:
            out.append(item)
    return out


def run(ctx) -> dict:
    from .s2_plan import template_values
    s1, s3 = ctx.outputs("S1"), ctx.outputs("S3")
    defn = common.load_type(ctx, s1["type"])
    cfg = common.config(ctx)
    view = common.ckg_view(ctx)
    ev = Evidence(view, [c["source_version_id"] for c in s3.get("collected", [])])
    input_text = ctx.input.get("text", "")
    values = template_values(s1, input_text, view)
    intervention = common.job_includes_intervention(s1, defn)
    harm_na = defn["sufficiency"]["harm_not_applicable"] or (
        not intervention and bool(defn.get("intervention_detect")))
    # THIN_FIX (D-102): the profile is read again here, with the aliases S4 added from sources.
    s2 = common.completed_output(ctx, "S2") or {}
    profiles = list(dict.fromkeys(list(s2.get("profiles") or [])
                                  + P.active_profiles(defn, s1, view, input_text)))

    rows, shortfalls, undecided = evaluate(s1, s3, defn, ev, values, intervention=intervention,
                                           input_text=input_text, profiles=profiles)
    if undecided:
        listing = [{"id": r["id"], "label": r["label"], "note": r["note"],
                    "claims": [i["claim"]["text"] for i in ev.claims if i["claim"]["id"] in r["evidence_claim_ids"]][:30]}
                   for r in undecided]

        def call():
            res = common.model_call(ctx, "research", "research_sufficiency",
                                    input_text=json.dumps(listing, ensure_ascii=False), schema=MODEL_SCHEMA,
                                    variables={"type_name": defn["name"],
                                               "items": ", ".join(r["id"] for r in undecided)})
            return {"items": res.output["items"], "prompt_version": res.prompt_version}

        # THIN_FIX: keyed by the listing too, so a redo with other evidence asks again.
        key = common.short_key(s3.get("round", 0), json.dumps(listing, ensure_ascii=False, sort_keys=True))
        verdicts = {v["id"]: v for v in ctx.memo(f"sufficiency-{s3.get('round', 0)}-{key}", call)["items"]}
        for row in undecided:
            v = verdicts.get(row["id"])
            passed = bool(v and v["passed"])
            row.update(status="pass" if passed else "fail", decided_by="model",
                       note=(row["note"] + " / " + (v["reason"] if v else "モデルの判定なし")).strip(" /"))
            if not passed:
                row["shortfall"] = row["note"]
                # THIN_FIX (D-101): an item the model judged unmet is searched like any other
                # shortfall (before, it named no search and research ended on it).
                spec = next((i for i in defn["sufficiency"]["efficacy"] if i["id"] == row["id"]), None)
                if spec and spec.get("query"):
                    entry = {"item": row["id"], "reason": row["shortfall"],
                             "query": common.fill(spec["query"], values), "step": spec.get("step"),
                             "purpose": "efficacy",
                             "alternatives": [common.fill(q, values) for q in spec.get("alt_queries") or []]}
                    shortfalls.append(entry)
            rows.append(row)
    order = [r["id"] for r in type_defs.sufficiency_items(defn)]
    rows.sort(key=lambda r: order.index(r["id"]))

    clock = common.now(ctx)
    today = _dt.date.fromisoformat(clock[:10])
    deep = deepening(s1, s3, defn, ev, values, today, cfg["research"]["guideline_old_after_years"],
                     intervention=intervention)
    searched = {(q["query"]) for q in s3.get("steps", []) if q.get("status") != "skipped_no_jp_guideline"}
    # THIN_FIX (D-101): research stops when the subject is covered: every item met (or met as
    # 「未確認」 after its searches ran out) and no step of the type left unsearched.
    todo, exhausted = pick_queries(shortfalls, searched)
    specs = {i["id"]: i for i in defn["sufficiency"]["efficacy"]}
    exhausted_items = {e["item"] for e in exhausted} - {t["item"] for t in todo}
    for row in rows:
        spec = specs.get(row["id"]) or {}
        if row["status"] != "fail" or row["id"] not in exhausted_items:
            continue
        jp = spec.get("check") in ("jp_source", "jp_position")
        record = search_record(s3, lambda e, rid=row["id"], jp=jp: e.get("item") == rid or (
            jp and (e["step"] == 1 or bool(common._JA_RE.search(e["query"])))) or e["query"] in {
                q for x in exhausted if x["item"] == rid for q in x["searched"]})
        listing = "／".join(f"{r['query']}（{r['hits']} 件中 {r['collected']} 件取得）" for r in record[:6])
        if spec.get("allow_unverified"):
            row.update(status="unverified", search_record=record,
                       note=(row["note"] + " / " if row["note"] else "") + "未確認（探した問い "
                       + str(len(record)) + " 件: " + listing + "）")
        else:
            row.update(search_record=record,
                       note=(row["note"] + " / " if row["note"] else "") + "問いが尽きた（探した問い "
                       + str(len(record)) + " 件: " + listing + "）")
    floor_rows, floor_short = source_floor(defn, rows, profiles, values)
    if floor_rows:
        more, more_exhausted = pick_queries(floor_short, searched | {t["query"] for t in todo})
        todo += more
        exhausted += more_exhausted
        busy = {t["item"] for t in more}
        for row in floor_rows:
            if row["status"] != "fail":
                continue
            if row["id"] in busy:
                continue
            lines = {q for x in more_exhausted if x["item"] == row["id"] for q in x["searched"]}
            if lines:
                row["search_record"] = search_record(s3, lambda e, qs=lines: e["query"] in qs)
                row["note"] += " / 問いが尽きた（探した問い " + str(len(row["search_record"])) + " 件）"
        by_floor = {r["id"]: r for r in floor_rows}
        rows = [by_floor.get(r["id"], r) for r in rows]
    steps_left = unexplored_steps(defn, s3, values, intervention=intervention, profiles=profiles,
                                  harm_applicable=not harm_na)
    deep_todo, deep_exhausted = pick_queries(deep, searched | {t["query"] for t in todo})
    named = [s for s in todo + deep_todo + steps_left
             if s["query"] not in searched]
    budget = common.ledger(ctx.services).report(ctx.job_id)
    affordable = _affordable(named, budget)
    s3_round = int(s3.get("round", 0))
    returns_left = cfg["research"]["max_s5_s3_returns"] - s3_round

    harm_rows = [r for r in rows if r["axis"] == "harm"]
    harm_missing = [r for r in harm_rows if r["status"] == "fail"]
    counter_sources = {c["source_version_id"] for c in s3.get("collected", []) if c.get("counter")}
    counter_found = any(
        any(rel.get("type") == "contradicts" for rel in i["claim"].get("relations", []))
        or any(s["source_version_id"] in counter_sources for s in i["snippets"])
        for i in ev.claims)
    conclusions = ev.where(types={"conclusion"})
    out = {
        "type": s1["type"],
        "table": rows,
        "efficacy_passed": all(r["status"] in SATISFIED for r in rows if r["axis"] == "efficacy"),
        "profiles": profiles,
        "unexplored_steps": [s["step"] for s in steps_left],
        "shortfalls_exhausted": exhausted + deep_exhausted,
        "harm_not_applicable": harm_na,
        "includes_intervention": intervention,
        "harm_passed": all(r["status"] in ("pass", "not_applicable") for r in harm_rows),
        # R-6-13: the article's reservations slot must state this when harm is short.
        "harm_shortfall_note": ("害の情報は不足: " + "、".join(f"{r['id']} {r['label']}" for r in harm_missing)
                                if harm_missing else None),
        "counter_evidence": {"searched": bool(s3.get("counter_searched")),
                             "found": counter_found if s3.get("counter_searched") else None},
        "secondary_only_conclusion": bool(conclusions) and not ev.where(types={"conclusion"}, tier="A"),
        "unreached_count": len(s3.get("unreached", [])),
        "claims_considered": len(ev.claims),
        "shortfalls": affordable,
        "shortfalls_unaffordable": [s for s in named if s not in affordable],
        "deepening": deep,
        "s3_round": s3_round,
        "returns_left": max(0, returns_left),
        "budget": {"search_used": sum(budget["used"]["search"].values()),
                   "fetch_used": sum(budget["used"]["fetch"].values()),
                   "cache_hits": budget["cache_hits"], "limits": budget["limits"],
                   "reserved": budget["reserved"]},
        "truncated": s3.get("truncated", []),
    }
    # THIN_FIX (D-101): why research ends here. "covered" = every item met (pass / 未確認 /
    # not applicable) and no step left; "exhausted" = the remaining shortfalls ran out of
    # queries; the safety valves are "budget" (no affordable search) and "return_limit".
    if affordable and returns_left > 0:
        out["research_end"] = None
    elif named and not affordable:
        out["research_end"] = "budget"
    elif affordable:
        out["research_end"] = "return_limit"
    elif out["efficacy_passed"] and out["harm_passed"]:
        out["research_end"] = "covered"
    else:
        out["research_end"] = "exhausted"
    if affordable and returns_left > 0:
        out["_goto"] = "S3"
        out["_reason"] = "名指しの不足: " + "、".join(sorted({s["item"] for s in affordable}))
    return out
