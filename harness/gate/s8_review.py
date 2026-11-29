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

WP-M2-12 (record and repair input only; no gate condition changes):
- An empty review reply (required lists missing, or no finding at all with an
  extremely short output) is retried once; a second empty reply raises
  TransientError, the existing failure path for content-independent failures
  (the executor's stage retries; ``tools/publish_rewritten.py`` refuses).
- Review findings are post-processed (``postprocess_findings``): duplicate
  defects (same block, kind, claims and wording) are merged, and defects whose
  own description says there is no error are moved to ``advice``. ``number``
  defects are never moved: S9 decides them deterministically (D-65/D-69,
  G-6 の 2), so they only get a ``self_negating`` mark. Every original finding
  stays in ``review_findings`` with per-kind counts (the spread between runs on
  one draft can be compared by ``draft_hash``).
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import Any

from harness import util
from harness.errors import PermanentError, TransientError
from harness.write import draft as DR
from harness.write import render_article
from harness.write import structure_checks as SC
from harness.write import writing_fragments as WF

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
# Empty replies and post-processing of the findings (WP-M2-12)
# ---------------------------------------------------------------------------

# 暫定（WP-M2-12）: an empty review with at most this many output tokens is an
# empty reply (observed: 19 tokens / 6 s on 131 blocks; real reviews 4000-7000
# tokens, which include the reasoning). Override: [review] empty_reply_max_output_tokens.
EMPTY_REPLY_MAX_OUTPUT_TOKENS = 200

# A defect whose description says the reviewer found no error (G-2 の 3).
SELF_NEGATION_PATTERNS = (
    r"誤り(?:は|では|が)?(?:ない|なく|ありません|ございません)",
    r"誤りに(?:は)?(?:該当|当た)(?:しない|しません|らない|りません)",
    r"問題(?:は|が)?(?:ない|なく|ありません)",
    r"一致して(?:いる|います|おり)",
    r"一致(?:する|します)(?:。|$)",
    r"一致(?:。|$)",
    r"(?:食い違い|相違|差異|齟齬)(?:は|が)?(?:ない|なく|ありません|見られ(?:ない|ません)|認められ(?:ない|ません))",
    r"正確(?:である|です|に転記)",
)
# Words that still assert an error; a description with one of them stays a defect.
ERROR_ASSERTION_PATTERNS = (
    r"異な(?:る|り|って)", r"違(?:う|って)", r"食い違(?:う|って)", r"不一致", r"一致し(?:ない|ていない|ません)",
    r"誤って", r"誤りが(?:ある|あり)", r"誤りである", r"欠落", r"落ちて", r"抜けて", r"書かれていない",
    r"記載が(?:ない|無い)", r"根拠が(?:ない|無い)", r"言い過ぎ", r"過大", r"過小", r"強すぎ", r"広すぎ",
    r"曖昧", r"誤解", r"紛らわし", r"ただし", r"しかし", r"一方",
)


def _review_settings(config: dict | None) -> dict:
    value = (config or {}).get("review")
    return value if isinstance(value, dict) else {}


def is_empty_review(output: Any, output_tokens: Any = None, config: dict | None = None) -> str | None:
    """Why a review reply counts as empty, or None (shared with tools/publish_rewritten.py).

    Empty: the reply is not an object, or ``defects``/``advice`` is missing or
    not a list; or both are empty while the reported output is at most
    ``empty_reply_max_output_tokens`` tokens. An unknown token count (0/None,
    e.g. a reply recorded before WP-M2-12 or a stand-in runner) is judged by
    the structure only.
    """
    if not isinstance(output, dict):
        return "not_an_object"
    for key in ("defects", "advice"):
        if not isinstance(output.get(key), list):
            return f"missing_{key}"
    if output["defects"] or output["advice"]:
        return None
    limit = int(_review_settings(config).get("empty_reply_max_output_tokens", EMPTY_REPLY_MAX_OUTPUT_TOKENS))
    try:
        tokens = int(output_tokens or 0)
    except (TypeError, ValueError):
        tokens = 0
    if 0 < tokens <= limit:
        return f"no_findings_with_{tokens}_output_tokens"
    return None


def call_with_empty_retry(call, config: dict | None = None) -> dict:
    """Run ``call()`` (returns S8's memo value) and retry once on an empty reply.

    A second empty reply raises TransientError (nothing is memoized), the
    existing content-independent failure path. The retry is recorded in the value.
    """
    first = call()
    why = is_empty_review(first.get("output"), first.get("output_tokens"), config)
    if why is None:
        return first
    second = call()
    again = is_empty_review(second.get("output"), second.get("output_tokens"), config)
    if again is not None:
        raise TransientError(f"S8: the reviewer returned an empty reply twice ({why}; {again})")
    second["empty_reply_retry"] = {"first_reason": why, "first_output_tokens": first.get("output_tokens"),
                                   "first_seconds": first.get("seconds")}
    return second


def _norm_text(text: Any) -> str:
    value = unicodedata.normalize("NFKC", "" if text is None else str(text))
    return "".join(value.split()).rstrip("。.")


def self_negation(description: Any, config: dict | None = None) -> str | None:
    """The phrase by which a defect's description denies its own error, or None."""
    settings = _review_settings(config)
    text = unicodedata.normalize("NFKC", "" if description is None else str(description))
    if any(re.search(p, text) for p in settings.get("error_assertion_patterns", ERROR_ASSERTION_PATTERNS)):
        return None
    for sentence in re.split(r"(?<=[。!?])|\n", text):
        for pattern in settings.get("self_negation_patterns", SELF_NEGATION_PATTERNS):
            m = re.search(pattern, sentence.strip())
            if m:
                return m.group(0)
    return None


def _by_kind(items: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        counts[str(item.get("kind"))] = counts.get(str(item.get("kind")), 0) + 1
    return dict(sorted(counts.items()))


def postprocess_findings(defects: list[dict], advice: list[dict], config: dict | None = None
                         ) -> tuple[list[dict], list[dict], dict]:
    """Merge duplicate defects and move self-denying ones to advice (record and repair input only).

    Returns (defects, advice, record). ``number`` defects are kept as defects
    (only marked), so S9's D-65/D-69 judgement sees the same number findings
    (merged duplicates aside, which S9 judges identically). Nothing is deleted:
    the record keeps every original defect, the merged and the moved ones.
    """
    raw = [dict(d) for d in defects]
    kept: list[dict] = []
    seen: dict[tuple, int] = {}
    merged = []
    for d in defects:
        key = (d.get("block_ref"), d.get("kind"), tuple(sorted(d.get("claim_ids") or [])),
               _norm_text(d.get("description")))
        if key in seen:
            first = kept[seen[key]]
            first["merged_count"] = first.get("merged_count", 1) + 1
            merged.append({"merged_into": first.get("block_ref"),
                           **{k: d.get(k) for k in ("block_ref", "kind", "claim_ids", "description")}})
            continue
        seen[key] = len(kept)
        kept.append(dict(d))
    out, demoted, advice_out = [], [], list(advice)
    for d in kept:
        phrase = self_negation(d.get("description"), config)
        if phrase is None:
            out.append(d)
        elif d.get("kind") == "number":
            d["self_negating"] = phrase  # S9 decides number defects (D-65/D-69); mark only
            out.append(d)
        else:
            demoted.append(dict(d, reason="self_negating", phrase=phrase))
            item = {"text": d.get("description") or "", "instruction": d.get("description") or "",
                    "demoted_from": d.get("kind")}
            if d.get("target"):
                item["target"] = d["target"]
            advice_out.append(item)
    record = {
        "raw_defects": raw, "merged": merged, "demoted": demoted,
        "counts": {"raw_defects": len(raw), "raw_by_kind": _by_kind(raw),
                   "merged": len(merged), "demoted_to_advice": len(demoted),
                   "number_self_negating_kept": sum(1 for d in out if d.get("self_negating")),
                   "defects": len(out), "defects_by_kind": _by_kind(out),
                   "raw_advice": len(advice), "advice": len(advice_out)},
    }
    return out, advice_out, record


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
    # D-72: figures replaced by a table and points left out of a figure are recorded (not gated).
    render_diagnostics: list[dict] = []
    rendered = render_article(article, body, ckg, config, type_def=type_def, diagnostics=render_diagnostics)

    text, refs = review_input(article, body, ckg, rendered)
    key = "review_" + util.sha256_text(text)[:16]

    def call():
        # WS-6: ② the review fragment and ③ the SFMH values. Its findings come back as
        # ``advice`` (never ``defects``), which never stops publication (G-1, M-11 の 2).
        writing, stamp = WF.prompt_variables(WF.REVIEW, config)
        res = models.call("review_write", "review_write", input_text=text, schema=REVIEW_SCHEMA,
                          job_id=ctx.job_id, stage=STAGE,
                          variables={"title": article.get("title", ""), "article_type": type_id or "", **writing})
        ensure_result_independent(res, config, ("write",))
        return {"output": res.output, "model": res.model_id, "family": res.family,
                "prompt_version": res.prompt_version, "writing": stamp,
                "output_tokens": getattr(res, "output_tokens", 0), "seconds": getattr(res, "seconds", 0.0)}

    review = ctx.memo(key, lambda: call_with_empty_retry(call, config))
    if is_empty_review(review.get("output"), review.get("output_tokens"), config) is not None:
        # An empty reply memoized before WP-M2-12: ask again under a separate key.
        review = ctx.memo(key + "_empty_retry", lambda: call_with_empty_retry(call, config))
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
    defects, advice, findings = postprocess_findings(defects, advice, config)
    ctx.checkpoint("reviewed")

    s5 = stage_output(ctx, "S5")
    s1 = stage_output(ctx, "S1")
    results = C.run_checks(article, body, rendered, ckg, services.cache, services.biblio,
                           {"s5": s5, "s1": s1, "type_def": type_def, "job_claims": job_claims(ctx)})
    failed = C.blocking_failures(results)
    return {
        "article_id": article["id"], "draft_hash": util.sha256_json(body), "render_hash": rendered.input_hash,
        "review": {"model": review["model"], "family": review["family"],
                   "prompt_version": review["prompt_version"], "blocks": len(refs),
                   **({"writing": review["writing"]} if review.get("writing") else {}),
                   **({"output_tokens": review["output_tokens"]} if review.get("output_tokens") else {}),
                   **({"empty_reply_retry": review["empty_reply_retry"]} if review.get("empty_reply_retry") else {})},
        "defects": defects, "advice": advice, "review_findings": findings,
        "checks": results, "checks_failed": [r["id"] for r in failed],
        "checks_advice": [r["id"] for r in results if not r["passed"] and r["blocking"] == "advice"],
        **({"render_diagnostics": render_diagnostics} if render_diagnostics else {}),
    }
