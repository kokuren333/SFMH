"""S2: research plan (REQ §6.3 R-6-8/R-6-9, §6.4, §6.5 R-6-16).

The `research` model proposes queries per top-down step; rules then enforce
the type's step sequence (R-6-9: the type may start from one step outside the
numbered order, e.g. drug starts at 5; the rest stays ascending), drop steps
whose condition does not hold (daily's step 5 only with an intervention), cap
queries per step and in total (no bottom-up mass collection), make sure harm
and counter-evidence searches exist, add the type's follow-up searches for
related guideline chapters and differential diagnosis with their reasons
(LEDGER §5 PL-1), drop off-topic searches the question did not ask for
(LEDGER §5 PL-0 C), and open the job budget with the harm reservation first.
"""

from __future__ import annotations

from harness import types as type_defs
from harness.errors import PermanentError

from . import common, profiles as P

PLAN_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["steps", "notes"],
    "properties": {
        "steps": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["step", "looking_for", "queries"],
            "properties": {
                "step": {"type": "integer"},
                "looking_for": {"type": "string"},
                "queries": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["query", "purpose", "counter"],
                    "properties": {"query": {"type": "string"},
                                   "purpose": {"type": "string", "enum": ["efficacy", "harm"]},
                                   "counter": {"type": "boolean"}}}},
            }}},
        "notes": {"type": "string"},
    },
}
GUIDELINE_PLACEHOLDER = "診療ガイドライン"
FOLLOW_KEEP_FOR_S5 = 1      # searches left unplanned for S5's named shortfalls (not a budget value)


def template_values(s1: dict, input_text: str = "", view=None) -> dict[str, str]:
    subject_entity = next((e for e in s1["entities"] if e["role"] == "subject"), None)
    subject = subject_entity["name_ja"] if subject_entity else s1.get("title", "")
    pico = s1.get("pico") or {}
    values = {"subject": subject}
    # THIN_FIX (D-102): an English name for searches that look for the original / international sources.
    values["subject_en"] = P.english_name(s1, view, input_text) or subject
    for role in ("population", "intervention", "comparator", "outcome"):
        values[role] = (pico.get(role) or {}).get("name_ja", "")
    values["intervention"] = values["intervention"] or subject
    # {disease}: the subject when it is a disease, else the first primary disease (ddx searches).
    disease = subject if (subject_entity or {}).get("entity_type") == "disease" else next(
        (e["name_ja"] for e in s1["entities"] if e.get("entity_type") == "disease"
         and e["role"] in ("primary", "subject")), subject)
    values["disease"] = disease
    # {paper_ref}: the identifier of the paper in the input (paper type), else the input itself.
    ids = common.paper_ids("", input_text or "")
    stripped = (input_text or "").strip()
    if not ids and stripped.isdigit() and s1.get("input_kind") == "pmid":
        ids = {"pmid": stripped}
    if not ids and stripped.lower().startswith(("doi:", "10.")):
        ids = common.paper_ids("", stripped.split(":", 1)[-1].strip())
    if ids.get("pmid"):
        values["paper_ref"] = f"PMID {ids['pmid']}"
    elif ids.get("doi"):
        values["paper_ref"] = ids["doi"]
    else:
        values["paper_ref"] = stripped or s1.get("title", "")
    values["guideline"] = GUIDELINE_PLACEHOLDER
    return values


def active_order(defn: dict, *, intervention: bool, profiles=()) -> tuple[list[int], list[str]]:
    """The type's step sequence for this job, minus steps whose `when` does not hold.

    `when` is "intervention" or a profile of the type (THIN_FIX D-102: term's step 2,
    the original of a scale, runs only for subjects of the scale profile).
    """
    order, skipped = [], []
    for step in defn["research"]["steps"]:
        when = step.get("when")
        if when == "intervention" and not intervention:
            skipped.append(f"skipped_step_no_intervention:{step['step']}")
            continue
        if when and when != "intervention" and when not in profiles:
            skipped.append(f"skipped_step_no_profile:{when}:{step['step']}")
            continue
        order.append(step["step"])
    return order, skipped


def normalize_plan(raw_steps: list[dict], defn: dict, *, harm_applicable: bool,
                   plan_cap: int, values: dict[str, str], intervention: bool = True,
                   asked: bool = True, follow_room: int = 0,
                   harm_keep: int | None = None, profiles=()) -> tuple[list[dict], list[str]]:
    """Enforce R-6-8/R-6-9 on a proposed plan. Returns (steps, fixes)."""
    research = defn["research"]
    order, fixes = active_order(defn, intervention=intervention, profiles=profiles)
    labels = {s["step"]: s for s in research["steps"]}
    per_step = research["max_queries_per_step"]

    proposed = [s.get("step") for s in raw_steps]
    if any(step not in order for step in proposed):
        fixes.append("dropped_steps_outside_type_order:" + ",".join(
            str(s) for s in proposed if s not in order))
    kept_order = [s for s in proposed if s in order]
    if [s for s in order if s in kept_order] != list(dict.fromkeys(kept_order)):
        fixes.append("reordered_to_type_order" if order != sorted(order) else "reordered_to_ascending")

    merged: dict[int, dict] = {}
    for raw in raw_steps:
        step = raw.get("step")
        if step not in order:
            continue
        entry = merged.setdefault(step, {"looking_for": raw.get("looking_for") or "", "queries": []})
        for q in raw.get("queries", []):
            text = " ".join(str(q.get("query", "")).split())
            if not text or any(text == e["query"] for e in entry["queries"]):
                continue
            hit = None if asked else common.off_topic_keyword(text, defn)
            if hit:
                fixes.append(f"dropped_off_topic_query:{hit}")
                continue
            purpose = q.get("purpose") if q.get("purpose") in ("efficacy", "harm") else "efficacy"
            if purpose == "harm" and not harm_applicable:
                purpose = "efficacy"
                if "harm_purpose_not_applicable" not in fixes:
                    fixes.append("harm_purpose_not_applicable")
            entry["queries"].append({"query": text, "purpose": purpose, "counter": bool(q.get("counter")),
                                     "origin": "model"})

    for step in order:
        entry = merged.setdefault(step, {"looking_for": "", "queries": []})
        entry["looking_for"] = entry["looking_for"] or labels[step]["looking_for"]
        if not any(not q["counter"] for q in entry["queries"]):
            template = labels[step].get("default_query") or ("{subject} " + labels[step]["label"])
            entry["queries"].insert(0, {
                "query": common.fill(template, values),
                "purpose": labels[step]["purpose"] if harm_applicable or labels[step]["purpose"] != "harm"
                else "efficacy",
                "counter": False, "origin": "rule_default"})
            fixes.append(f"default_query_added:{step}")
        main = [q for q in entry["queries"] if not q["counter"]]
        if len(main) > per_step:
            fixes.append(f"truncated_step:{step}")
            drop = {id(q) for q in main[per_step:]}
            entry["queries"] = [q for q in entry["queries"] if id(q) not in drop]

    def all_queries():
        return [q for step in order for q in merged[step]["queries"]]

    if harm_applicable:
        existing = {q["query"] for q in all_queries()}
        harm_count = sum(q["purpose"] == "harm" for q in all_queries())
        templates = [t for t in research.get("harm_queries", []) if t["step"] in order]
        for tmpl in templates:
            if harm_count >= len(templates):
                break
            text = common.fill(tmpl["query"], values)
            if text and text not in existing:
                merged[tmpl["step"]]["queries"].append(
                    {"query": text, "purpose": "harm", "counter": False, "origin": "rule_harm"})
                existing.add(text)
                harm_count += 1
                fixes.append(f"harm_query_added:{tmpl['step']}")
    if not any(q["counter"] for q in all_queries()):
        for tmpl in research.get("counter_queries", []):
            text = common.fill(tmpl["query"], values)
            if text and tmpl["step"] in order:
                merged[tmpl["step"]]["queries"].append(
                    {"query": text, "purpose": "efficacy", "counter": True, "origin": "rule_counter"})
                fixes.append(f"counter_query_added:{tmpl['step']}")

    # Total cap (initial plan uses the lower bound; the rest is left for S5 deepening).
    queries = all_queries()
    if len(queries) > plan_cap:
        # Priority: harm searches (up to the harm reservation, R-6-16) -> the first query of
        # every step (top-down coverage) -> one counter search -> deeper queries round-robin.
        keep = plan_cap if harm_keep is None else min(plan_cap, max(1, harm_keep))
        harm = [q for q in queries if q["purpose"] == "harm"][:keep]
        room = plan_cap - len(harm)
        keep_ids = {id(q) for q in harm}
        lanes = [[q for q in merged[step]["queries"] if q["purpose"] != "harm" and not q["counter"]]
                 for step in order]
        for lane in lanes:
            if room > 0 and lane:
                keep_ids.add(id(lane[0]))
                room -= 1
        counter = [q for q in queries if q["counter"]][:1] if room > 0 else []
        keep_ids |= {id(q) for q in counter}
        room -= len(counter)
        depth = 1
        while room > 0 and any(depth < len(lane) for lane in lanes):
            for lane in lanes:
                if room > 0 and depth < len(lane):
                    keep_ids.add(id(lane[depth]))
                    room -= 1
            depth += 1
        for step in order:
            merged[step]["queries"] = [q for q in merged[step]["queries"] if id(q) in keep_ids]
        fixes.append(f"truncated_total:{len(queries)}->{plan_cap}")

    # Follow-up searches (related chapters, differential diagnosis). They carry their reason
    # and may use the room between the plan's lower bound and the efficacy ceiling.
    existing = {q["query"] for q in all_queries()}
    added = 0
    for rule in research.get("follow", []):
        if rule["step"] not in order:
            continue
        text = common.fill(rule["query"], values)
        if not text or text in existing:
            continue
        if added >= follow_room:
            fixes.append(f"follow_dropped_no_budget:{rule['kind']}")
            continue
        query = {"query": text, "purpose": "efficacy", "counter": False, "origin": "rule_follow",
                 "follow": rule["kind"], "reason": rule["reason"]}
        if rule.get("when"):
            query.update(when=rule["when"], template=rule["query"])
        merged[rule["step"]]["queries"].append(query)
        existing.add(text)
        added += 1
        fixes.append(f"follow_query_added:{rule['kind']}:{rule['step']}")

    steps = [{"step": step, "label": labels[step]["label"], "looking_for": merged[step]["looking_for"],
              "queries": merged[step]["queries"]} for step in order]
    return steps, fixes


def check_order(steps: list[dict], defn: dict) -> bool:
    """R-6-8/R-6-9: steps follow the type's sequence, each with a bounded query list."""
    seq = [s["step"] for s in steps]
    order = list(defn["research"]["order"])
    per_step = defn["research"]["max_queries_per_step"]
    return (len(seq) == len(set(seq)) and all(s in order for s in seq)
            and seq == [s for s in order if s in seq]
            and all(sum(not q["counter"] and q.get("origin") != "rule_follow" for q in s["queries"]) <= per_step
                    for s in steps))


def run(ctx) -> dict:
    s1 = ctx.outputs("S1")
    type_id = s1["type"]
    defn = common.load_type(ctx, type_id)
    cfg_budget = type_defs.budget_for(defn, common.config(ctx))
    intervention = common.job_includes_intervention(s1, defn)
    state = common.ledger(ctx.services).open(ctx.job_id, defn["budget_ref"], intervention)
    harm_applicable = not defn["sufficiency"]["harm_not_applicable"] and (
        state["reserved"]["search"] > 0 or state["harm_scope"] == "always")
    input_text = ctx.input.get("text", "")
    view = common.ckg_view(ctx)
    values = template_values(s1, input_text, view)
    # THIN_FIX (D-101): the lower bound of the budget range is the plan's structural maximum
    # (steps x max_queries_per_step + harm + counter + follow), so a valid plan is not truncated.
    plan_cap = cfg_budget["searches"][0]
    asked = common.scope_asked(input_text, defn)
    profiles = P.active_profiles(defn, s1, view, input_text)
    order, _ = active_order(defn, intervention=intervention, profiles=profiles)
    step_defs = [s for s in defn["research"]["steps"] if s["step"] in order]

    pico_text = "（なし）"
    if s1.get("pico"):
        pico_text = " / ".join(f"{role}: {(s1['pico'].get(role) or {}).get('name_ja', '未指定')}"
                               for role in ("population", "intervention", "comparator", "outcome"))
    steps_text = "\n".join(f"- 段階 {s['step']}. {s['label']} — {s['looking_for']}（purpose 既定: {s['purpose']}）"
                           for s in step_defs)
    follow_text = "\n".join(f"- 段階 {r['step']}: {r['reason']}" for r in defn["research"].get("follow", [])
                            if r["step"] in order) or "（この型にはない）"
    scope = type_defs.research_scope(defn)
    scope_text = ("問いが求めているので制限しない" if asked or not scope["off_topic_keywords"] else
                  "問いが求めていないので、次の話題の資料を探さない: " + "、".join(scope["off_topic_keywords"]))

    def call():
        res = common.model_call(ctx, "research", "research_plan", input_text=input_text,
                                schema=PLAN_SCHEMA, variables={
                                    "type_name": defn["name"], "title": s1.get("title", ""),
                                    "subject": values["subject"], "pico": pico_text,
                                    "steps": steps_text, "max_queries_per_step": str(
                                        defn["research"]["max_queries_per_step"]),
                                    "plan_searches": str(plan_cap),
                                    "harm": "あり" if harm_applicable else "該当なし",
                                    "follow": follow_text, "scope": scope_text})
        return {"output": res.output, "prompt_version": res.prompt_version}

    raw = ctx.memo("plan", call)
    # Follow-up searches may use the room up to the efficacy ceiling (limit - harm reservation),
    # keeping one search for a named shortfall from S5 (R-6-2 / R-6-15).
    efficacy_max = state["limits"]["search"] - state["reserved"]["search"] - FOLLOW_KEEP_FOR_S5

    def build(room):
        return normalize_plan(raw["output"].get("steps", []), defn, harm_applicable=harm_applicable,
                              plan_cap=plan_cap, values=values, intervention=intervention,
                              asked=asked, follow_room=room, harm_keep=state["reserved"]["search"],
                              profiles=profiles)

    steps, _ = build(0)
    planned_efficacy = sum(q["purpose"] != "harm" for s in steps for q in s["queries"])
    steps, fixes = build(max(0, efficacy_max - planned_efficacy))
    if not check_order(steps, defn):
        raise PermanentError("plan normalisation failed to satisfy R-6-8")

    queries = [q for s in steps for q in s["queries"]]
    budget = {
        kind: {"limit": state["limits"][kind], "harm_reserved": state["reserved"][kind],
               "efficacy_max": state["limits"][kind] - state["reserved"][kind],
               "planned": len(queries) if kind == "search" else None,
               "planned_harm": sum(q["purpose"] == "harm" for q in queries) if kind == "search" else None,
               "range": cfg_budget["searches" if kind == "search" else "fetches"]}
        for kind in ("search", "fetch")
    }
    sufficiency = [dict(row, status="not_applicable" if row.get("not_applicable") else "pending")
                   for row in type_defs.sufficiency_items(defn)]
    for row, item in zip(sufficiency, defn["sufficiency"]["efficacy"]):
        if item.get("profile") and item["profile"] not in profiles:
            row["status"] = "not_applicable"
    return {
        "type": type_id,
        "steps": steps,
        "order": [s["step"] for s in steps],
        "type_order": list(defn["research"]["order"]),
        "order_ok": True,
        "plan_fixes": fixes,
        "harm_applicable": harm_applicable,
        "includes_intervention": intervention,
        "profiles": profiles,
        "scope": {"asked": asked, "off_topic_keywords": [] if asked else scope["off_topic_keywords"],
                  "source_type_limits": {} if asked else scope["source_type_limits"]},
        "follow": [{"step": s["step"], "query": q["query"], "kind": q["follow"], "reason": q["reason"],
                    "when": q.get("when")} for s in steps for q in s["queries"] if q.get("follow")],
        "budget": budget,
        "sufficiency_template": sufficiency,
        "harm_not_applicable": defn["sufficiency"]["harm_not_applicable"],
        "model_notes": raw["output"].get("notes", ""),
        "prompt_version": raw.get("prompt_version", ""),
    }
