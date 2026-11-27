"""S8: review of the written article + machine checks (REQ 9.1, R-9-1, R-9-2, REQ 9.2).

    run(ctx) -> dict

1. Renders the draft with the article renderer.
2. The reviewer model (role ``review_write``; its family must differ from the
   writer's, R-9-1) receives each claim block of the draft side by side with
   its claims' text, numeric payload and the **original snippet text**
   (R-9-2), and reports ``defects`` (objective errors with the block position)
   and ``advice`` (style, clarity).
3. Runs MC-1..MC-16 and stores the results in the output (``checks``).

S8 never stops the job by itself; S9 decides. ``advice`` is read by S7's repair
mode (applied once, R-9-10).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from harness import util
from harness.errors import PermanentError
from harness.write import draft as DR
from harness.write import render_article
from harness.write import structure_checks as SC

from . import checks as C

STAGE = "S8"
DEFECT_KINDS = ("mismatch", "number", "unsourced", "overstatement")

REVIEW_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["defects", "advice"],
    "properties": {
        "defects": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["block_ref", "kind", "claim_ids", "description"],
            "properties": {"block_ref": {"type": "string"}, "kind": {"type": "string", "enum": list(DEFECT_KINDS)},
                           "claim_ids": {"type": "array", "items": {"type": "string"}},
                           "description": {"type": "string"}}}},
        "advice": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["block_ref", "text"],
            "properties": {"block_ref": {"type": "string"}, "text": {"type": "string"}}}},
    },
}


# ---------------------------------------------------------------------------
# Shared stage helpers (also used by S6 / S9)
# ---------------------------------------------------------------------------

def stage_output(ctx: Any, stage: str) -> dict | None:
    """A completed stage's output; for S8/S9 also the file left from before a repair goto."""
    try:
        out = ctx.outputs(stage)
        return out if isinstance(out, dict) else None
    except (KeyError, FileNotFoundError, OSError, ValueError):
        pass
    if stage in ("S8", "S9"):
        path = Path(ctx.workspace) / "stages" / stage / "output.json"
        if path.exists():
            try:
                out = util.read_json(path)
                return out if isinstance(out, dict) else None
            except (OSError, ValueError):
                return None
    return None


def ckg_view(ctx: Any):
    from harness.ckg import CKGStore, CKGView
    store = ctx.services.ckg
    if store is None:
        store = CKGStore(Path(ctx.services.data_dir) / "ckg")
    return CKGView(store, Path(ctx.workspace) / "ckg_diff")


def role_family(config: dict, role: str) -> str | None:
    models = (config or {}).get("models") or {}
    alias = (models.get("roles") or {}).get(role)
    fam = ((models.get("families") or {}).get(alias) or {}).get("family") if alias else None
    return fam.strip().casefold() if isinstance(fam, str) else None


def ensure_independent(config: dict, author_roles: tuple[str, ...], reviewer_role: str) -> None:
    """R-9-1: the reviewer's family differs from every author's (config check at run time)."""
    reviewer = role_family(config, reviewer_role)
    for author in author_roles:
        fam = role_family(config, author)
        if reviewer is not None and fam is not None and fam == reviewer:
            raise PermanentError(f"R-9-1: {reviewer_role} uses the same model family as {author} ({fam})")


def ensure_result_independent(result: Any, config: dict, author_roles: tuple[str, ...]) -> None:
    """The family that actually answered must not be an author's family."""
    fam = (getattr(result, "family", "") or "").strip().casefold()
    for author in author_roles:
        if fam and fam == role_family(config, author):
            raise PermanentError(f"R-9-1: the review was answered by the author family {fam}")


def snippet_view(claim: dict, ckg: Any) -> list[dict]:
    out = []
    for snp_id, snp, sv, src in C.evidence_chain(claim, ckg):
        out.append({"snippet_id": snp_id, "original_text": (snp or {}).get("text", ""),
                    "locator": (snp or {}).get("locator", ""), "source": (src or {}).get("title", ""),
                    "source_type": (src or {}).get("source_type", ""), "tier": (src or {}).get("tier", ""),
                    "version": (sv or {}).get("version_label", "")})
    return out


def claim_view(claim: dict, ckg: Any) -> dict:
    out = {"claim_id": claim["id"], "claim_type": claim.get("claim_type"), "text": claim.get("text"),
           "certainty": claim.get("certainty"), "population": claim.get("population"),
           "jurisdiction": claim.get("jurisdiction"), "snippets": snippet_view(claim, ckg)}
    for key in ("numeric", "misread", "japan_applicability", "double_extraction", "decisive", "severe"):
        if claim.get(key) is not None:
            out[key] = claim[key]
    return out


def load_article(ctx: Any, ckg: Any) -> tuple[dict, dict, str]:
    s7 = stage_output(ctx, "S7") or {}
    s1 = stage_output(ctx, "S1") or {}
    article_id = s7.get("article_id") or s1.get("article_id")
    article = ckg.get("article", article_id) if article_id else None
    if article is None:
        from harness.ckg import DiffWriter
        for rec in DiffWriter(ctx.workspace).iter("article"):
            article = rec
    body = DR.load(ctx.workspace)
    if article is None or body is None:
        raise PermanentError(f"{ctx.stage}: article record or draft.json is missing (S7 output)")
    type_id = article.get("article_type") or s1.get("type")
    return article, body, type_id


def load_type_def(type_id: str, services: Any) -> dict:
    from harness.write.s7_write import load_type_def as _load
    return _load(type_id, services)


def job_claims(ctx: Any) -> list[dict]:
    from harness.ckg import DiffWriter
    return list(DiffWriter(ctx.workspace).iter("claim"))


# ---------------------------------------------------------------------------
# Review input (R-9-2: claim and original snippet text side by side)
# ---------------------------------------------------------------------------

def review_items(body: dict, ckg: Any) -> tuple[list[dict], dict[str, dict]]:
    """One item per block that asserts something, with its claims and snippet originals."""
    items, refs = [], {}
    n = 0
    for page, slot, i, block in DR.iter_blocks(body):
        if block.get("type") not in ("claim", "table", "figure", "prose"):
            continue
        ref = f"B{n}"
        n += 1
        refs[ref] = {"page": page, "slot": slot, "block_index": i}
        ids = list(block.get("claim_ids") or []) + list(block.get("absolute_claim_ids") or [])
        for text in DR.block_texts(block):
            ids += [cid for cid, _p in DR.num_refs(text)]
        claims = [claim_view(c, ckg) for c in (ckg.get("claim", x) for x in dict.fromkeys(ids)) if c]
        items.append({"block_ref": ref, "page": page, "slot": slot, "block_index": i, "type": block.get("type"),
                      "draft_text": "\n".join(DR.block_texts(block)),
                      "text_as_shown": "\n".join(_shown(t, ckg) for t in DR.block_texts(block)),
                      "claim_ids": list(block.get("claim_ids") or []), "claims": claims})
    for j, g in enumerate((body.get("top") or {}).get("glossary") or []):
        ref = f"G{j}"
        refs[ref] = {"page": "top", "slot": "glossary", "block_index": None}
        claims = [claim_view(c, ckg) for c in (ckg.get("claim", x) for x in g.get("claim_ids") or []) if c]
        items.append({"block_ref": ref, "page": "top", "slot": "glossary", "type": "glossary",
                      "draft_text": f"{g.get('term', '')}: {g.get('definition', '')}",
                      "text_as_shown": f"{g.get('term', '')}: {_shown(g.get('definition', ''), ckg)}",
                      "claim_ids": list(g.get("claim_ids") or []), "claims": claims})
    return items, refs


def _shown(text: str, ckg: Any) -> str:
    def repl(cid: str, path: str) -> str:
        claim = ckg.get("claim", cid)
        try:
            return DR.resolve_path(claim or {}, path)[1]
        except DR.NumRefError:
            return "?"
    return "".join(p for _m, p in DR.substitute(text or "", repl))


def review_input(article: dict, body: dict, ckg: Any, rendered: Any = None) -> tuple[str, dict[str, dict]]:
    items, refs = review_items(body, ckg)
    payload = {"article": {"title": article.get("title"), "type": article.get("article_type")},
               "conclusion_caveats": body.get("conclusion_caveats") or {},
               "misread_checklist": C.misread_fields(), "blocks": items}
    if rendered is not None:
        # D-67: participant-flow numbers of the evidence that no page shows (review target).
        payload["flow_numbers_not_shown"] = [
            {k: f[k] for k in ("number", "word", "context", "snippet_id", "claim_ids", "status")}
            for f in SC.flow_report(article, body, rendered, ckg) if f["status"] != "shown"]
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=1), refs


def _target(ref: str, refs: dict[str, dict]) -> dict | None:
    return dict(refs[ref]) if ref in refs else None


# ---------------------------------------------------------------------------
# Stage
# ---------------------------------------------------------------------------

def run(ctx: Any) -> dict:
    services = ctx.services
    models = services.models
    if models is None:
        raise PermanentError("S8 needs a model runner")
    config = services.config
    ensure_independent(config, ("write",), "review_write")
    ckg = ckg_view(ctx)
    article, body, type_id = load_article(ctx, ckg)
    type_def = load_type_def(type_id, services)
    rendered = render_article(article, body, ckg, config, type_def=type_def)

    text, refs = review_input(article, body, ckg, rendered)
    key = "review_" + util.sha256_text(text)[:16]

    def call():
        res = models.call("review_write", "review_write", input_text=text, schema=REVIEW_SCHEMA,
                          job_id=ctx.job_id, stage=STAGE,
                          variables={"title": article.get("title", ""), "article_type": type_id or ""})
        ensure_result_independent(res, config, ("write",))
        return {"output": res.output, "model": res.model_id, "family": res.family,
                "prompt_version": res.prompt_version}

    review = ctx.memo(key, call)
    out = review["output"]
    defects = []
    for d in out.get("defects") or []:
        defects.append({"block_ref": d["block_ref"], "target": _target(d["block_ref"], refs), "kind": d["kind"],
                        "claim_ids": list(d.get("claim_ids") or []), "description": d["description"]})
    advice = []
    for a in out.get("advice") or []:
        if not (a.get("text") or "").strip():
            continue
        item = {"text": a["text"], "instruction": a["text"]}
        target = _target(a.get("block_ref", ""), refs)
        if target:
            item["target"] = target
        advice.append(item)
    ctx.checkpoint("reviewed")

    s5 = stage_output(ctx, "S5")
    s1 = stage_output(ctx, "S1")
    results = C.run_checks(article, body, rendered, ckg, services.cache, services.biblio,
                           {"s5": s5, "s1": s1, "type_def": type_def, "job_claims": job_claims(ctx)})
    failed = C.blocking_failures(results)
    return {
        "article_id": article["id"], "draft_hash": util.sha256_json(body), "render_hash": rendered.input_hash,
        "review": {"model": review["model"], "family": review["family"],
                   "prompt_version": review["prompt_version"], "blocks": len(refs)},
        "defects": defects, "advice": advice,
        "checks": results, "checks_failed": [r["id"] for r in failed],
        "checks_advice": [r["id"] for r in results if not r["passed"] and r["blocking"] == "advice"],
    }
