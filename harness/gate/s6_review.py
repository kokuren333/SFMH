"""S6: review of the research (REQ 9.1, R-9-1, R-9-2).

    run(ctx) -> dict

The reviewer model (role ``review_research``; family different from the
research / extraction authors) receives the PICO, the S5 sufficiency table and
the job's claims with their **original snippet text**, and points out gaps
(an item of the sufficiency table overlooked, refutations not searched) and
technical terms that are not explained. Output: ``missing``,
``undefined_terms``, ``advice``. S6 is advisory: it never stops publication.
S7 reads ``missing`` / ``undefined_terms`` (WP-M1-07).
"""

from __future__ import annotations

import json
from typing import Any

from harness import util
from harness.errors import PermanentError

from .s8_review import (claim_view, ckg_view, ensure_independent, ensure_result_independent, job_claims,
                        stage_output)

STAGE = "S6"
AUTHORS = ("research", "extract")

REVIEW_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["missing", "undefined_terms", "advice"],
    "properties": {
        "missing": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["item", "kind", "description"],
            "properties": {"item": {"type": "string"},
                           "kind": {"type": "string", "enum": ["sufficiency", "counter_evidence", "other"]},
                           "description": {"type": "string"}}}},
        "undefined_terms": {"type": "array", "items": {"type": "string"}},
        "advice": {"type": "array", "items": {"type": "string"}},
    },
}


def review_input(s1: dict, s5: dict, claims: list[dict], ckg: Any) -> str:
    payload = {
        "question": {"title": s1.get("title"), "type": s1.get("type"), "pico": s1.get("pico")},
        "sufficiency": {"table": s5.get("table"), "harm_not_applicable": s5.get("harm_not_applicable"),
                        "counter_evidence": s5.get("counter_evidence"),
                        "shortfalls": s5.get("shortfalls"),
                        "shortfalls_unaffordable": s5.get("shortfalls_unaffordable")},
        "claims": [claim_view(c, ckg) for c in claims],
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=1)


def run(ctx: Any) -> dict:
    services = ctx.services
    if services.models is None:
        raise PermanentError("S6 needs a model runner")
    ensure_independent(services.config, AUTHORS, "review_research")
    ckg = ckg_view(ctx)
    s1 = stage_output(ctx, "S1") or {}
    s5 = stage_output(ctx, "S5") or {}
    claims = sorted((c for c in job_claims(ctx) if c.get("status", "active") == "active"), key=lambda c: c["id"])
    text = review_input(s1, s5, claims, ckg)

    def call():
        res = services.models.call("review_research", "review_research", input_text=text, schema=REVIEW_SCHEMA,
                                   job_id=ctx.job_id, stage=STAGE,
                                   variables={"title": str(s1.get("title") or ""), "article_type": str(s1.get("type") or "")})
        ensure_result_independent(res, services.config, AUTHORS)
        return {"output": res.output, "model": res.model_id, "family": res.family,
                "prompt_version": res.prompt_version}

    review = ctx.memo("review_" + util.sha256_text(text)[:16], call)
    out = review["output"]
    terms = list(dict.fromkeys(t.strip() for t in out.get("undefined_terms") or [] if t and t.strip()))
    return {"missing": out.get("missing") or [], "undefined_terms": terms,
            "advice": [a for a in out.get("advice") or [] if a and a.strip()],
            "claims_reviewed": len(claims), "model": review["model"], "family": review["family"],
            "prompt_version": review["prompt_version"]}
