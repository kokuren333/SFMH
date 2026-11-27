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

from harness import types as type_defs

from . import common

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


def _jp_check(ev: Evidence, claim_types: set[str]):
    """E2 / C2: Japan's position from a Japanese-language primary source, or an explicit 'not stated' claim."""
    hits = [i for i in ev.where(jurisdiction="JP", tier="A", types=claim_types)
            if any(s.get("jurisdiction") == "JP" and s.get("language") == "ja" for s in i["sources"])]
    silent = ev.where(types={"uncertainty"}, jurisdiction="JP")
    return hits, silent


def evaluate(s1: dict, s3: dict, defn: dict, ev: Evidence, values: dict[str, str]) -> tuple[list[dict], list[dict], list[dict]]:
    """(rows, shortfalls, undecided) — undecided rows await the model."""
    labels = {row["id"]: row["label"] for row in type_defs.sufficiency_items(defn)}
    collected = s3.get("collected", [])
    by_type = {}
    for c in collected:
        by_type.setdefault(c["source_type"], []).append(c)
    rows, shortfalls, undecided = [], [], []

    def short(item, reason, query, step, purpose="efficacy"):
        shortfalls.append({"item": item, "reason": reason, "query": common.fill(query, values),
                           "step": step, "purpose": purpose})
        return reason

    if defn["has_pico"]:
        # E1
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
            names = "、".join(f"{r}={n}" for r, n in missing)
            reason = f"ティア A の裏づけ claim がない PICO 要素: {names}"
            for _, name in missing:
                short("E1", reason, f"{{subject}} {name} ガイドライン", 3)
            rows.append(_row("E1", "efficacy", labels["E1"], "fail", claims=support, shortfall=reason,
                             note="; ".join(notes)))
        else:
            rows.append(_row("E1", "efficacy", labels["E1"], "pass", claims=support, note="; ".join(notes)))
        # E2
        hits, silent = _jp_check(ev, JP_POSITION_TYPES["cq"])
        if hits or silent:
            rows.append(_row("E2", "efficacy", labels["E2"], "pass", claims=hits + silent,
                             note="日本の資料には記載なし（uncertainty claim）" if silent and not hits else ""))
        else:
            reason = short("E2", "日本の立場を日本語の一次資料で確認できていない（記載なしの claim もない）",
                           "{subject} {intervention} 診療ガイドライン 日本", 1)
            rows.append(_row("E2", "efficacy", labels["E2"], "fail", shortfall=reason))
        # E3
        primary = ev.where(types={"key_number"}, source_types=PRIMARY_RESEARCH)
        decisive = [i for i in primary if i["claim"].get("decisive")]
        if primary:
            rows.append(_row("E3", "efficacy", labels["E3"], "pass", claims=decisive or primary))
        else:
            reason = short("E3", "キーナンバーを一次研究または SR の原表から取得していない",
                           "{intervention} {outcome} randomized controlled trial", 2)
            rows.append(_row("E3", "efficacy", labels["E3"], "fail", shortfall=reason))
    else:
        items = ev.where(types={"criteria_item"}, tier="A")
        # C1
        if items:
            rows.append(_row("C1", "efficacy", labels["C1"], "pass", claims=items))
        else:
            reason = short("C1", "基準の原典（ティア A）から基準の項目を取得していない",
                           "{subject} original publication criteria", 2)
            rows.append(_row("C1", "efficacy", labels["C1"], "fail", shortfall=reason))
        # C2
        hits, silent = _jp_check(ev, JP_POSITION_TYPES["criteria"])
        if hits or silent:
            rows.append(_row("C2", "efficacy", labels["C2"], "pass", claims=hits + silent,
                             note="日本の資料には記載なし（uncertainty claim）" if silent and not hits else ""))
        else:
            reason = short("C2", "日本の診断基準・指定難病基準との関係を確認できていない",
                           "{subject} 日本 診断基準 指定難病", 1)
            rows.append(_row("C2", "efficacy", labels["C2"], "fail", shortfall=reason))
        # C3
        structured = [i for i in items if (i["claim"].get("criteria_item") or {}).get("group")]
        from_table = [i for i in structured if any(
            s.get("snippet_type") == "table_cell" or "表" in s.get("locator", "")
            or "table" in s.get("locator", "").casefold() for s in i["snippets"])]
        if len(from_table) >= 2:
            rows.append(_row("C3", "efficacy", labels["C3"], "pass", claims=from_table))
        elif len(structured) >= 2:
            undecided.append(_row("C3", "efficacy", labels["C3"], "undecided", claims=structured,
                                  note="項目はあるが原表から取ったか規則で判定できない"))
        else:
            reason = "基準の各項目（所属・順序つき）を原表から取得していない"
            if not items:
                short("C3", reason, "{subject} criteria table items", 2)
            rows.append(_row("C3", "efficacy", labels["C3"], "fail", claims=structured, shortfall=reason))

    if defn["sufficiency"]["harm_not_applicable"]:
        note = defn["sufficiency"].get("harm_not_applicable_note", "該当なし")
        rows += [_row(h, "harm", "該当なし", "not_applicable", note=note) for h in type_defs.HARM_ITEMS]
        return rows, shortfalls, undecided

    # H1
    if not s1.get("drug_involved"):
        rows.append(_row("H1", "harm", labels["H1"], "not_applicable", note="薬剤が関わらない"))
    else:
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


def deepening(s1: dict, s3: dict, defn: dict, ev: Evidence, values: dict, today: _dt.date,
              old_after: int) -> list[dict]:
    """R-6-15 named reasons beyond the table: old guideline, conflicting guidelines."""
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
        directions.setdefault(rec.get("intervention_entity_id") or "", set()).add(rec["direction"])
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
    values = template_values(s1)

    rows, shortfalls, undecided = evaluate(s1, s3, defn, ev, values)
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

        verdicts = {v["id"]: v for v in ctx.memo(f"sufficiency-{s3.get('round', 0)}", call)["items"]}
        for row in undecided:
            v = verdicts.get(row["id"])
            passed = bool(v and v["passed"])
            row.update(status="pass" if passed else "fail", decided_by="model",
                       note=(row["note"] + " / " + (v["reason"] if v else "モデルの判定なし")).strip(" /"))
            if not passed:
                row["shortfall"] = row["note"]
            rows.append(row)
    order = [r["id"] for r in type_defs.sufficiency_items(defn)]
    rows.sort(key=lambda r: order.index(r["id"]))

    clock = common.now(ctx)
    today = _dt.date.fromisoformat(clock[:10])
    deep = deepening(s1, s3, defn, ev, values, today, cfg["research"]["guideline_old_after_years"])
    searched = {(q["query"]) for q in s3.get("steps", [])}
    named = [s for s in shortfalls + deep if s["query"] not in searched]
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
        "efficacy_passed": all(r["status"] == "pass" for r in rows if r["axis"] == "efficacy"),
        "harm_not_applicable": defn["sufficiency"]["harm_not_applicable"],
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
    if affordable and returns_left > 0:
        out["_goto"] = "S3"
        out["_reason"] = "名指しの不足: " + "、".join(sorted({s["item"] for s in affordable}))
    return out
