"""S2: research plan (REQ §6.3 R-6-8/R-6-9, §6.4, §6.5 R-6-16).

The `research` model proposes queries per top-down step; rules then enforce
the type's step order (ascending, no unknown steps), cap queries per step and
in total (no bottom-up mass collection), make sure harm and counter-evidence
searches exist, and open the job budget with the harm reservation first.
"""

from __future__ import annotations

from harness import types as type_defs
from harness.errors import PermanentError

from . import common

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


def template_values(s1: dict) -> dict[str, str]:
    subject = next((e["name_ja"] for e in s1["entities"] if e["role"] == "subject"), s1.get("title", ""))
    pico = s1.get("pico") or {}
    values = {"subject": subject}
    for role in ("population", "intervention", "comparator", "outcome"):
        values[role] = (pico.get(role) or {}).get("name_ja", "")
    values["intervention"] = values["intervention"] or subject
    return values


def normalize_plan(raw_steps: list[dict], defn: dict, *, harm_applicable: bool,
                   plan_cap: int, values: dict[str, str]) -> tuple[list[dict], list[str]]:
    """Enforce R-6-8 on a proposed plan. Returns (steps, fixes)."""
    research = defn["research"]
    order = research["order"]
    labels = {s["step"]: s for s in research["steps"]}
    per_step = research["max_queries_per_step"]
    fixes: list[str] = []

    proposed = [s.get("step") for s in raw_steps]
    if any(step not in order for step in proposed):
        fixes.append("dropped_steps_outside_type_order:" + ",".join(
            str(s) for s in proposed if s not in order))
    kept_order = [s for s in proposed if s in order]
    if kept_order != sorted(kept_order):
        fixes.append("reordered_to_ascending")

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
            entry["queries"].insert(0, {
                "query": common.fill("{subject} " + labels[step]["label"], values),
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
        for tmpl in research.get("harm_queries", []):
            if harm_count >= len(research["harm_queries"]):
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
            if text:
                merged[tmpl["step"]]["queries"].append(
                    {"query": text, "purpose": "efficacy", "counter": True, "origin": "rule_counter"})
                fixes.append(f"counter_query_added:{tmpl['step']}")

    # Total cap (initial plan uses the lower bound; the rest is left for S5 deepening).
    queries = all_queries()
    if len(queries) > plan_cap:
        harm = [q for q in queries if q["purpose"] == "harm"][:plan_cap]
        room = plan_cap - len(harm)
        keep_ids = {id(q) for q in harm}
        counter = [q for q in queries if q["counter"]][:1] if room > 0 else []
        keep_ids |= {id(q) for q in counter}
        room -= len(counter)
        # Round-robin over steps so every step keeps its first query (top-down coverage).
        lanes = [[q for q in merged[step]["queries"] if q["purpose"] != "harm" and not q["counter"]]
                 for step in order]
        depth = 0
        while room > 0 and any(depth < len(lane) for lane in lanes):
            for lane in lanes:
                if room > 0 and depth < len(lane):
                    keep_ids.add(id(lane[depth]))
                    room -= 1
            depth += 1
        for step in order:
            merged[step]["queries"] = [q for q in merged[step]["queries"] if id(q) in keep_ids]
        fixes.append(f"truncated_total:{len(queries)}->{plan_cap}")

    steps = [{"step": step, "label": labels[step]["label"], "looking_for": merged[step]["looking_for"],
              "queries": merged[step]["queries"]} for step in order]
    return steps, fixes


def check_order(steps: list[dict], defn: dict) -> bool:
    """R-6-8: steps ascending, all inside the type's order, each with a bounded query list."""
    seq = [s["step"] for s in steps]
    per_step = defn["research"]["max_queries_per_step"]
    return (seq == sorted(seq) and len(seq) == len(set(seq))
            and all(s in defn["research"]["order"] for s in seq)
            and all(sum(not q["counter"] for q in s["queries"]) <= per_step for s in steps))


def run(ctx) -> dict:
    s1 = ctx.outputs("S1")
    type_id = s1["type"]
    defn = common.load_type(ctx, type_id)
    cfg_budget = type_defs.budget_for(defn, common.config(ctx))
    state = common.ledger(ctx.services).open(ctx.job_id, defn["budget_ref"],
                                             bool(s1.get("includes_intervention")))
    harm_applicable = not defn["sufficiency"]["harm_not_applicable"] and (
        state["reserved"]["search"] > 0 or state["harm_scope"] == "always")
    values = template_values(s1)
    plan_cap = cfg_budget["searches"][0]

    pico_text = "（なし）"
    if s1.get("pico"):
        pico_text = " / ".join(f"{role}: {(s1['pico'].get(role) or {}).get('name_ja', '未指定')}"
                               for role in ("population", "intervention", "comparator", "outcome"))
    steps_text = "\n".join(f"{s['step']}. {s['label']} — {s['looking_for']}（purpose 既定: {s['purpose']}）"
                           for s in defn["research"]["steps"])

    def call():
        res = common.model_call(ctx, "research", "research_plan", input_text=ctx.input.get("text", ""),
                                schema=PLAN_SCHEMA, variables={
                                    "type_name": defn["name"], "title": s1.get("title", ""),
                                    "subject": values["subject"], "pico": pico_text,
                                    "steps": steps_text, "max_queries_per_step": str(
                                        defn["research"]["max_queries_per_step"]),
                                    "plan_searches": str(plan_cap),
                                    "harm": "あり" if harm_applicable else "該当なし"})
        return {"output": res.output, "prompt_version": res.prompt_version}

    raw = ctx.memo("plan", call)
    steps, fixes = normalize_plan(raw["output"].get("steps", []), defn, harm_applicable=harm_applicable,
                                  plan_cap=plan_cap, values=values)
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
    return {
        "type": type_id,
        "steps": steps,
        "order": [s["step"] for s in steps],
        "order_ok": True,
        "plan_fixes": fixes,
        "harm_applicable": harm_applicable,
        "budget": budget,
        "sufficiency_template": sufficiency,
        "harm_not_applicable": defn["sufficiency"]["harm_not_applicable"],
        "model_notes": raw["output"].get("notes", ""),
        "prompt_version": raw.get("prompt_version", ""),
    }
