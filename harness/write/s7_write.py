"""S7: composition and writing (REQ 6.1 S7, REQ 7; R-7-9..R-7-14, R-9-9/R-9-10).

    run(ctx) -> dict

The writer model produces the structured draft of the article top and of
each detail module (pages in parallel; the model runner's shared limit
applies). Everything mechanical is assembled here, not by the model:
citations [n], the disclosure panel data, the minimum caveats, the detail
cards, module adoption and the rejection reasons. Writes `draft.json` and the
`article` / `revision` / `draft` records to the job's CKG diff.

Repair mode: when S9 sent the job back with `repairs` (and/or S8 `advice`,
applied once), only the targeted blocks are rewritten; every other block is
taken from the previous `draft.json`. P1 (D-95): after the replacements, the
required top claims (MC-6) the rewrite lost are put back mechanically
(`repair_keep`), except the ones the gate dropped (D-59); recorded in
`meta.repair_kept_required`.

SCALE_CONTENT (D-123): for a scale subject the top writer is given the scoring claims
(``scoring``, SC2's reading, ``scoring.py``); after the top is written S7 checks that every
scoring group is cited on the top and, if not, asks the writer once to add them
(``meta.scoring``). Never a stop condition. The job's own claims (candidates,
``required_top``) include S4's canonical versions (``job_claim_ids``, D-120).

GATE_FIX (D-128, D-129): after the first write and after every repair round the machine
post-processing (`number_postprocess`) decides the absolute-measure note of relative key
numbers (R-7-7) and adds the source wording beside converted values (NP-1 (c));
`meta.number_postprocess`. In a repair round it runs before the regression check: a
replaced block that passed a block check and newly fails it is put back as it was, unless
a stop-level item of the round targeted it (`repair_keep.revert_regressions`,
`meta.repair_reverted`); then the required top claims are kept (P1). Not in reuse mode.

WS-7: S9's `writing_hints` (WA-3, WA-4; "直せるなら直す") ride along in the
repair input only for blocks this round rewrites anyway. They never start a
repair, never widen the rewritten blocks and never drop claims.
"""

from __future__ import annotations

import copy
import json
import re
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from harness import label_scope, util
from harness.ckg import CKGView, DiffWriter
from harness.errors import PermanentError, SchemaError

from . import disclosure as D
from . import draft as DR
from . import modules as M
from . import number_postprocess as NPP
from . import numbers as NP
from . import repair_keep as RK
from . import scoring as SG
from . import writing_fragments as WF

STAGE = "S7"
TYPES_DIR = util.ROOT / "templates" / "types"


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------

def _output(ctx: Any, stage: str) -> dict | None:
    """A previous stage's output; tolerant of absent stages.

    After S9 -> S7 the executor invalidates S7..S12, so the S8/S9 outputs are
    no longer "completed"; their files are still on disk and are read directly.
    """
    try:
        out = ctx.outputs(stage)
        return out if isinstance(out, dict) else None
    except (KeyError, FileNotFoundError, OSError, ValueError):
        pass
    path = Path(ctx.workspace) / "stages" / stage / "output.json"
    if stage in ("S8", "S9") and path.exists():
        try:
            out = util.read_json(path)
            return out if isinstance(out, dict) else None
        except (OSError, ValueError):
            return None
    return None


def load_type_def(type_id: str, services: Any = None) -> dict:
    extra = getattr(services, "extra", None) or {}
    if type_id in (extra.get("type_defs") or {}):
        return extra["type_defs"][type_id]
    try:  # WP-M1-04
        from harness import types as T  # type: ignore
        for name in ("load_type", "get_type", "load"):
            fn = getattr(T, name, None)
            if callable(fn):
                td = fn(type_id)
                if isinstance(td, dict):
                    return td
                if hasattr(td, "__dict__"):
                    return dict(vars(td))
    except Exception:  # noqa: BLE001 - fall back to the data file
        pass
    path = TYPES_DIR / f"{type_id}.toml"
    if path.exists():
        with path.open("rb") as fh:
            return tomllib.load(fh)
    raise PermanentError(f"type definition for {type_id!r} not found")


def _ckg_view(ctx: Any) -> CKGView:
    store = ctx.services.ckg
    if store is None:
        from harness.ckg import CKGStore
        store = CKGStore(Path(ctx.services.data_dir) / "ckg")
    return CKGView(store, Path(ctx.workspace) / "ckg_diff")


def reuse_entities(entity_refs: list[dict], pico: dict | None = None, type_id: str | None = None) -> set[str]:
    """Entities through which canonical (other jobs') claims may enter this article.

    The article's specific primary entities (an intervention, a drug, a
    procedure); the broad subject only when there is no other primary entity;
    never mention-only entities. Matching every claim on a broad subject such as
    a disease pulled other articles' claims (other questions' key numbers,
    criteria) into the machine pages and MC-6's required set (PL-0 A/B, D-60).
    """
    subject = {r["entity_id"] for r in entity_refs if r.get("role") == "subject"}
    primary = {r["entity_id"] for r in entity_refs if r.get("role") == "primary"} - subject
    # A CQ is about its intervention / comparator: claims on the broad subject
    # alone belong to other questions (PL-0 C, D-62).
    for role in ("intervention", "comparator"):
        el = (pico or {}).get(role)
        if isinstance(el, dict) and el.get("entity_id"):
            primary.add(el["entity_id"])
    primary -= subject
    if primary or type_id == "cq":
        return primary
    return subject


def job_claim_ids(ctx: Any) -> set[str]:
    """The job's own claims: the CKG diff plus S4's ``claim_ids``.

    SCALE_CONTENT (D-120 / D-123, COLLISION_DECISION §4 (2)): S4 uses the canonical
    record of a claim whose only differences are derived fields and does not write it
    into the diff (``canonical_versions``); it still reports the claim in ``claim_ids``.
    Such a claim is the job's own claim for the writer (candidates, ``required_top``).
    """
    ids = {c["id"] for c in DiffWriter(ctx.workspace).iter("claim")}
    s4 = _output(ctx, "S4") or {}
    ids |= {c for c in s4.get("claim_ids") or [] if isinstance(c, str)}
    return ids


def candidate_claims(ctx: Any, ckg: CKGView, entity_ids, job_ids=None) -> list[dict]:
    """Claims this article may use: the job's own claims (diff, and S4's canonical versions
    when ``job_ids`` is given) plus canonical claims on its reuse entities."""
    writer = DiffWriter(ctx.workspace)
    ids: dict[str, None] = {}
    for c in writer.iter("claim"):
        ids.setdefault(c["id"], None)
    for cid in sorted(job_ids or ()):
        ids.setdefault(cid, None)
    wanted = set(entity_ids)
    if wanted:
        for c in ckg.iter("claim"):
            if any(e.get("entity_id") in wanted for e in c.get("entities", []) or []):
                ids.setdefault(c["id"], None)
    out = []
    for cid in sorted(ids):
        c = ckg.get("claim", cid)
        if c and c.get("status", "active") == "active":
            out.append(c)
    return out


def _counts(ctx: Any, s3: dict | None, s5: dict | None = None) -> tuple[int, int]:
    path = Path(ctx.services.data_dir) / "logs" / "budget" / f"{ctx.job_id}.json"
    if path.exists():
        try:
            used = util.read_json(path).get("used", {})
            return (sum(used.get("search", {}).values()), sum(used.get("fetch", {}).values()))
        except (OSError, ValueError, AttributeError):
            pass
    for out in (s5 or {}, s3 or {}):
        b = out.get("budget") or out.get("counts") or {}
        if b:
            return (int(b.get("search_used", b.get("searches", 0)) or 0),
                    int(b.get("fetch_used", b.get("fetches", 0)) or 0))
    return 0, 0


def _unreached(ckg: CKGView, ctx: Any, article_id: str | None) -> list[dict]:
    writer = DiffWriter(ctx.workspace)
    out = {r["id"]: r for r in writer.iter("unreached_source")}
    if article_id:
        for r in ckg.iter("unreached_source"):
            if article_id in (r.get("article_ids") or []):
                out.setdefault(r["id"], r)
    return [out[k] for k in sorted(out)]


# ---------------------------------------------------------------------------
# Model input (claims with original snippet text, R-9-2 style)
# ---------------------------------------------------------------------------

def claim_digest(c: dict, ckg: Any) -> dict:
    snippets = []
    for snp_id in c.get("evidence", []) or []:
        snp = ckg.get("snippet", snp_id) or {}
        sv = ckg.get("source_version", snp.get("source_version_id")) or {}
        src = ckg.get("source", sv.get("source_id")) or {}
        snippets.append({"text": snp.get("text", ""), "locator": snp.get("locator", ""),
                         "source": src.get("title", ""), "version": sv.get("version_label", ""),
                         "year": D.year_of(sv.get("published_date")), "tier": src.get("tier", ""),
                         "jurisdiction": src.get("jurisdiction", "")})
    out = {"id": c["id"], "claim_type": c.get("claim_type"), "text": c.get("text"),
           "certainty": c.get("certainty"), "population": c.get("population"),
           "jurisdiction": c.get("jurisdiction"), "snippets": snippets}
    for key in ("numeric", "japan_applicability", "decisive", "severe", "criteria_item", "recommendation"):
        if c.get(key) is not None:
            out[key] = c[key]
    if c.get("numeric"):
        out["misread_flags"] = M.misread_flags(c)
        out["number_refs"] = _ref_hints(c)
    if D.is_disagree(c):
        out["double_extraction"] = ("disagree: do not write this number; the machine places the record of the split "
                                  "values at the back of the page (not in caveats), so do not write it either")
    return out


_CUTOFF_NOTATION = re.compile(r"^\s*\d+(?:\.\d+)?\s*[/／]\s*\d+(?:\.\d+)?\s*$")


def _ref_hints(c: dict) -> list[str]:
    num = c.get("numeric") or {}
    hints = [f"{{{{num:{c['id']}:numeric.value}}}}"]
    if num.get("ci_low") is not None and num.get("ci_high") is not None:
        hints.append(f"{{{{num:{c['id']}:numeric.ci}}}}")
    for i, arm in enumerate(num.get("arms") or []):
        for key in ("events", "total", "rate"):
            if arm.get(key) is not None:
                hints.append(f"{{{{num:{c['id']}:numeric.arms.{i}.{key}}}}}")
    # D-67: labelled references for composite values, quantities and source wordings.
    value = num.get("value")
    if isinstance(value, str) and NP.is_composite_unlabeled(value):
        hints[0] += f"  ← 値「{value}」は複数の量の混在。丸ごと書かず value_part で量ごとにラベルを付ける"
        for k, tok in enumerate(util.numbers_in(value)):
            hints.append(f"{{{{num:{c['id']}:numeric.value_part.{k}}}}}  （値「{value}」の {k + 1} 番目の数 {tok}）")
    elif isinstance(value, str) and _CUTOFF_NOTATION.match(value) and "カットオフ" in str(num.get("measure") or ""):
        # SCALE_CONTENT (D-122 (e)): a cut-off written 「26/27」 is one value; the writer
        # explained the slash with a bare 「2つ」 (R-7-11, MoCA in GATE_BOUNDARY).
        hints[0] += (f"  ← 値「{value}」は区切りの表記で 1 つの値。丸ごと参照し、スラッシュの意味や"
                     "前後の数を説明する文（数字・数詞を含む）を足さない")
    for q in NP.quantities(num):
        stage = NP.stage_label(q.get("stage"))
        hints.append(f"{{{{num:{c['id']}:numeric.quantities.{q['index']}.value}}}}  （{q['label']}"
                     + (f"、段階: {stage}" if stage else "") + (f"、{q['analysis_set']}" if q.get("analysis_set") else "")
                     + (f"、理由: {q['reason']}" if q.get("reason") else "") + "）")
    if num.get("source_expression") and NP.value_converted(c):  # D-112: only a converted value
        hints.append(f"{{{{num:{c['id']}:numeric.source_expression}}}}  （原文の表記。value は換算値なので必ず併記する）")
    return hints


def _dump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=1)


# ---------------------------------------------------------------------------
# Assembly (mechanical parts)
# ---------------------------------------------------------------------------

def claim_usage(body: dict, pages: list[str], module_claims: dict[str, list[str]],
                ckg: Any) -> tuple[list[dict], list[dict], list[str]]:
    """(claim_usage, citations, pinned_source_versions) of a draft (R-5-6 / MC-5).

    Shared by ``assemble`` and the operator re-application of the glossary rule
    (``tools/apply_glossary_rule.py``, D-64).
    """
    usage: list[dict] = []
    seen = set()

    def use(cid, page, slot):
        if (cid, page, slot) not in seen and ckg.get("claim", cid):
            seen.add((cid, page, slot))
            usage.append({"claim_id": cid, "page": page, "slot": slot})

    for page, slot, _i, block in DR.iter_blocks(body):
        ids = list(block.get("claim_ids") or []) + list(block.get("absolute_claim_ids") or [])
        for text in DR.block_texts(block):
            ids += [cid for cid, _p in DR.num_refs(text)]
        for cid in ids:
            use(cid, page, slot)
    for item in body["top"].get("glossary") or []:
        for cid in item.get("claim_ids") or []:
            use(cid, "top", "glossary")
    for mid in pages:
        for cid in module_claims.get(mid, []):
            use(cid, mid, "machine")
    # Key numbers: claims behind a computed absolute value are cited too.
    for block in body["top"].get("key_numbers") or []:
        for cid in block.get("absolute_claim_ids") or []:
            c = ckg.get("claim", cid) or {}
            for rel in c.get("relations", []) or []:
                if rel.get("type") == "derived_from":
                    use(rel["claim_id"], "top", "key_numbers")

    page_order = {p: i for i, p in enumerate(pages)}
    ordered = sorted(range(len(usage)), key=lambda i: (page_order.get(usage[i]["page"], 99), i))
    claim_order = [usage[i]["claim_id"] for i in ordered]
    citations = D.assign_citations(claim_order, ckg)
    pinned = sorted({c["source_version_id"] for c in citations})

    return usage, citations, pinned


def assemble(*, body: dict, article_base: dict, pages: list[str], rejected: list[dict],
             module_claims: dict[str, list[str]], ckg: Any, type_def: dict, type_id: str,
             s5: dict | None, s2: dict | None, counts: tuple[int, int], unreached_n: int,
             classification_note: str = "") -> dict:
    """Fill the machine-built parts of the draft and return the article record."""
    from .render import omitted_slots

    body["top"]["cards"] = []
    body["top"]["sources"] = []
    body["modules"] = {m: body["modules"].get(m) or {"title": M.CATALOG[m]["title"], "blocks": []}
                       for m in pages if m != "top"}

    usage, citations, pinned = claim_usage(body, pages, module_claims, ckg)

    used_claims = [ckg.get("claim", u["claim_id"]) for u in usage]
    used_claims = [c for c in used_claims if c]
    conclusion_ids = [cid for b in body["top"].get("conclusion") or [] for cid in b.get("claim_ids") or []]
    conclusion_claims = [c for c in (ckg.get("claim", i) for i in dict.fromkeys(conclusion_ids))
                         if c and c.get("claim_type") == "conclusion"]
    body["conclusion_caveats"] = D.conclusion_caveats(conclusion_claims, used_claims, ckg, type_def)

    article = dict(article_base, pages=pages, claim_usage=usage, citations=citations,
                   pinned_source_versions=pinned)
    omitted = [{"slot": s, "reason": "任意のスロットで該当する内容がない"}
               for s in omitted_slots(article, body, type_def)]
    article["disclosure"] = D.build_disclosure(
        type_id=type_id, type_name=M.type_name(type_def, type_id), provisional=M.is_provisional(type_def),
        classification_note=classification_note, rejected_modules=rejected, omitted_slots=omitted,
        counter=D.counter_section(s5, s2), searches=counts[0], fetches=counts[1], unreached=unreached_n,
        secondary=D.secondary_conclusion(conclusion_claims, ckg), harm=D.harm_section(s5))
    return article


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _slot_rules_text(type_def: dict) -> str:
    """Slot requirements, with the chapter each slot becomes on the top page (D-68)."""
    from .render import CHAPTER_SLOTS, chapter_titles
    rules = M.slot_rules(type_def)
    titles = chapter_titles(type_def)
    lines = []
    for slot in DR.TOP_SLOTS:
        chapter = f"。記事トップでは章「{titles[slot]}」" if slot in CHAPTER_SLOTS else ""
        lines.append(f"- {slot}（{DR.SLOT_TITLES[slot]}）: {rules[slot]}{chapter}")
    return "\n".join(lines)



_GLOSSARY_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["entries"],
    "properties": {"entries": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["term", "reading", "definition"],
        "properties": {"term": {"type": "string"}, "reading": {"type": "string"},
                       "definition": {"type": "string"}}}}},
}


def _complete_glossary(ctx, models, title: str, body: dict, entity_refs: list, ckg: Any, rw: str = "") -> dict:
    """Mechanical glossary curation (D-49, revised by D-64 after the owner's feedback).

    ``glossary.select`` ranks the article-specific technical terms (main
    entities, writer-marked terms and the writer's entries; general words
    removed) and keeps the best ``glossary.MAX_TERMS`` (15). The writer model is
    asked only for definitions of selected terms that have no entry yet; the
    glossary is then rewritten in rank order. MC-13 checks the same ranking, so
    the gate does not stop on the glossary after this step.
    """
    import hashlib
    from . import glossary as G
    selected = G.select(entity_refs, body, ckg)
    missing = [c.term for c in selected if c.entry is None]
    out: dict = {}
    if missing:
        key = hashlib.sha256("".join(sorted(missing)).encode("utf-8")).hexdigest()[:12]
        out = ctx.memo(f"glossary_{key}{rw}", lambda: models.call(
            "write", "write_glossary", input_text=_dump({"article_title": title, "terms": missing}),
            schema=_GLOSSARY_SCHEMA, job_id=ctx.job_id, stage=STAGE,
            variables={"title": title}).output) or {}
    return G.apply(body, selected, out.get("entries") or [])


def _write_top(ctx, models, title, type_id, type_def, payload) -> dict:
    # WS-6: ② the textbook writing fragment and ③ the SFMH values (writing_fragments).
    writing, stamp = WF.prompt_variables(WF.WRITE, getattr(ctx.services, "config", None))
    result = models.call("write", "write_article", input_text=_dump(payload),
                         schema=DR.model_schema_top(), job_id=ctx.job_id, stage=STAGE,
                         variables={"title": title, "article_type": type_id,
                                    "slot_rules": _slot_rules_text(type_def), **writing})
    out = result.output
    return {"top": out["top"], "technical_terms": out.get("technical_terms", []),
            "prompt_version": result.prompt_version, "writing": stamp}


def _write_module(ctx, models, title, mid, payload) -> dict:
    result = models.call("write", "write_module", input_text=_dump(payload),
                         schema=DR.model_schema_module(), job_id=ctx.job_id, stage=STAGE,
                         variables={"title": title, "module_id": mid,
                                    "module_title": M.CATALOG[mid]["title"],
                                    "module_desc": M.CATALOG[mid]["desc"],
                                    # WP-M2-02: guidance of a data-defined module (write_module v2)
                                    "module_guide": M.module_guide(mid) or "（このページに固有の指示はありません）"})
    return {"module": result.output, "prompt_version": result.prompt_version}


def _check_body(body: dict) -> None:
    errs = DR.errors(body)
    if errs:
        exc = SchemaError("writer output violates draft schema: " + "; ".join(errs[:8]))
        exc.errors = errs
        raise exc


# GATE_BOUNDARY (D-114): the writer model sometimes drops a digit of a claim ID
# ("clm_9475c16e9939102", 15 hex digits; MS略称・GCS in THIN_FIX). When every schema
# violation of the written body is of that shape, S7 writes once more with fresh model calls
# (the memo keys get ``REWRITE_SUFFIX``, so the memoised bad output is not reused, as a
# ``redo --from S7`` would do with a new generation). The ID is never completed or repaired
# by the harness; a second violation fails the stage as before.
_CLAIM_ID_SHAPE = re.compile(r"/claim_ids/\d+: '[^']*' does not match \^clm_\[0-9a-f\]\{16\}\$$")
REWRITE_SUFFIX = ".rw1"


def claim_id_shape_only(errs: list[str]) -> bool:
    """Every violation is a claim ID of the wrong shape in a ``claim_ids`` list."""
    return bool(errs) and all(_CLAIM_ID_SHAPE.search(e) for e in errs)


class _MemoMiss(Exception):
    pass


def _memo_miss():
    raise _MemoMiss()


def _memo_get(ctx: Any, key: str):
    """A memoised value if present (and of this generation), else None. Never computes."""
    try:
        return ctx.memo(key, _memo_miss)
    except _MemoMiss:
        return None


def _cites(block: dict, claim_ids: set) -> bool:
    ids = set(block.get("claim_ids") or []) | set(block.get("absolute_claim_ids") or [])
    for text in DR.block_texts(block):
        ids |= {cid for cid, _p in DR.num_refs(text)}
    return bool(ids & claim_ids)


def _drop_blocks_citing(body: dict, claim_ids: set) -> None:
    """Gate repairs whose claims cannot be fixed by rewriting (drop_claim_ids) are
    enforced here, not only requested from the model (PL-0 A, D-59)."""
    top = body.get("top") or {}
    for slot, blocks in list(top.items()):
        if isinstance(blocks, list) and slot != "glossary":
            top[slot] = [b for b in blocks if not (isinstance(b, dict) and _cites(b, claim_ids))]
    for module in (body.get("modules") or {}).values():
        if isinstance(module, dict) and isinstance(module.get("blocks"), list):
            module["blocks"] = [b for b in module["blocks"] if not (isinstance(b, dict) and _cites(b, claim_ids))]


def _repairs_key(repairs: list, advice: list) -> str:
    return util.sha256_json({"repairs": repairs, "advice": advice})[:16]


def _apply_replacements(body: dict, replacements: list[dict], allowed: set, units: list | None = None) -> list[str]:
    """Apply the writer's replacement blocks inside the allowed targets; returns the applied places.

    ``units`` (A-4, D-129) receives one ``{"page", "slot", "index", "blocks"}`` per
    block replacement (``index`` is the pre-repair index, None for the whole slot;
    ``blocks`` are the inserted block objects) for ``repair_keep.revert_regressions``.
    """
    applied = []
    # Higher block indexes first so earlier indexes stay valid.
    def order(r):
        return (r.get("page", ""), r.get("slot", ""), -(r.get("block_index") if isinstance(r.get("block_index"), int) else -1))
    for rep in sorted(replacements, key=order):
        page, slot, index = rep.get("page"), rep.get("slot"), rep.get("block_index")
        index = index if isinstance(index, int) else None
        if (page, slot, index) not in allowed and (page, slot, None) not in allowed:
            continue
        if page == "top" and slot == "glossary":
            body["top"]["glossary"] = rep.get("glossary") or body["top"].get("glossary", [])
            applied.append("top/glossary")
            continue
        if page == "top":
            if slot not in DR.TOP_SLOTS or slot in DR.MACHINE_SLOTS:
                continue
            target = body["top"].setdefault(slot, [])
        else:
            if page not in body.get("modules", {}):
                continue
            target = body["modules"][page].setdefault("blocks", [])
        new_blocks = rep.get("blocks") or []
        if isinstance(index, int) and 0 <= index < len(target):
            target[index:index + 1] = new_blocks
            applied.append(f"{page}/{slot}[{index}]")
        else:
            target[:] = new_blocks
            applied.append(f"{page}/{slot}")
            index = None
        if units is not None:
            units.append({"page": page, "slot": slot, "index": index, "blocks": list(new_blocks)})
    return applied


def _target_of(item: dict) -> tuple | None:
    t = item.get("target") if isinstance(item, dict) else None
    if not isinstance(t, dict) or not t.get("page"):
        return None
    page = t["page"]
    slot = t.get("slot") or ("blocks" if page != "top" else None)
    if slot is None:
        return None
    return page, slot, t.get("block_index")


def _hint_allowed(hint: dict, allowed: set) -> bool:
    target = _target_of(hint)
    if not target:
        return False
    page, slot, index = target
    index = index if isinstance(index, int) else None
    return (page, slot, index) in allowed or (page, slot, None) in allowed


def _scoring_check(ctx, models, title, type_id, common, scoring, body, ckg, excluded, rw) -> dict:
    """SCALE_CONTENT (D-123): the breakdown on the article top, checked after the top is written.

    Every group of ``scoring`` must have a claim cited on the top. When some are missing,
    the writer is asked once (``write_repair``, the summary slot only) to add them; the
    required top claims the rewrite lost are put back as in repair mode (P1, D-95). The
    outcome is the returned record (``meta.scoring``). Never raises for a breakdown still
    missing and adds no stop condition (G-1 の 4).
    """
    record: dict = {"groups": SG.group_ids(scoring), "sc2": scoring.get("sc2"),
                    "missing_before": SG.missing_groups(scoring, body)}
    if not record["missing_before"]:
        record["repair"] = {"called": False}
        return record
    item = SG.repair_item(scoring, record["missing_before"])
    target = ("top", SG.SLOT, None)
    payload = dict(common, current_blocks={f"top/{SG.SLOT}": body["top"].get(SG.SLOT, [])}, repairs=[item])

    def call():
        writing, stamp = WF.prompt_variables(WF.WRITE, getattr(ctx.services, "config", None))
        res = models.call("write", "write_repair", input_text=_dump(payload), schema=DR.model_schema_blocks(),
                          job_id=ctx.job_id, stage=STAGE,
                          variables={"title": title, "article_type": type_id, **writing})
        return dict(res.output, _prompt_version=res.prompt_version)

    before = copy.deepcopy(body)
    result = ctx.memo(f"scoring_repair{rw}", call) or {}
    applied = _apply_replacements(body, result.get("replacements") or [], {target})
    kept = RK.keep_required(before, body, ckg, targets=[(target, SG.CHECK_ID)], excluded=excluded)
    record["repair"] = {"called": True, "prompt_version": result.get("_prompt_version") or "",
                        "applied": applied, "kept_required": kept,
                        "missing_after": SG.missing_groups(scoring, body)}
    return record


def run(ctx: Any) -> dict:
    try:
        return _run(ctx, "")
    except SchemaError as exc:
        errs = list(getattr(exc, "errors", None) or [])
        if not claim_id_shape_only(errs):
            raise
        first = errs[:8]
    try:
        out = _run(ctx, REWRITE_SUFFIX)
    except SchemaError as exc:
        raise SchemaError(f"{exc} (S7 wrote once more after a claim ID shape error: {'; '.join(first)})") from exc
    out["schema_rewrite"] = {"reason": "claim_id_shape", "errors": first, "memo_suffix": REWRITE_SUFFIX}
    return out


def _run(ctx: Any, rw: str) -> dict:
    services = ctx.services
    models = services.models
    if models is None:
        raise PermanentError("S7 needs a model runner")
    ckg = _ckg_view(ctx)
    s1 = _output(ctx, "S1") or {}
    s2 = _output(ctx, "S2")
    s3 = _output(ctx, "S3")
    s5 = _output(ctx, "S5")
    s6 = _output(ctx, "S6") or {}
    inp = ctx.input or {}

    type_id = s1.get("type") or inp.get("type")
    if not type_id:
        raise PermanentError("S7: article type is unknown (S1 output missing)")
    type_def = load_type_def(type_id, services)
    title = s1.get("title") or inp.get("title") or inp.get("text") or type_id
    slug = s1.get("slug") or inp.get("slug")
    if not slug:
        raise PermanentError("S7: article slug is unknown")
    # Shared with S5's H1 (D-92): the drugs of MC-16 are taken from these references.
    entity_refs = label_scope.article_entity_refs(s1)
    if not entity_refs:
        raise PermanentError("S7: article entities are unknown (S1 output missing)")

    previous = DR.load(ctx.workspace)
    writer = DiffWriter(ctx.workspace, base=ckg.store)
    existing_article = None
    for rec in writer.iter("article"):
        existing_article = rec
    article_id = (existing_article or {}).get("id") or s1.get("article_id") or \
        ctx.memo("article_id", lambda: util.new_id("article"))
    revision_id = (existing_article or {}).get("latest_revision") or         ctx.memo("revision_id", lambda: util.new_id("revision"))

    s9 = _output(ctx, "S9") or {}
    s8 = _output(ctx, "S8") or {}
    repairs = [r for r in (s9.get("repairs") or []) if isinstance(r, dict)]
    hints = [h for h in (s9.get("writing_hints") or []) if isinstance(h, dict)]
    advice = [a for a in (s8.get("advice") or []) if a]
    meta = (previous or {}).get("meta") or {}
    # Claims a gate repair told us to stop using (D-59) are excluded from the
    # candidate pool for good, so machine-built pages (PICO, effect, japan...)
    # cannot keep selecting them either (PL-0 C, D-62).
    excluded = set(meta.get("excluded_claim_ids") or []) if previous is not None else set()
    excluded |= {c for r in repairs for c in (r.get("drop_claim_ids") or [])} if previous is not None else set()

    own_ids = job_claim_ids(ctx)
    claims = candidate_claims(ctx, ckg, sorted(reuse_entities(entity_refs, s1.get("pico"), type_id)), own_ids)
    claims = [c for c in claims if c["id"] not in excluded]
    unreached = _unreached(ckg, ctx, article_id)
    pages_modules, rejected = M.plan_modules(type_def, claims, ckg, len(unreached))
    pages = ["top"] + pages_modules
    module_claims = {mid: [c["id"] for c in M.select_claims(mid, claims, ckg)] for mid in pages_modules}
    applied_keys = list(meta.get("repairs_applied") or [])
    advice_pending = bool(advice) and not meta.get("advice_applied")
    key = _repairs_key(repairs + hints, advice if advice_pending else [])
    returned = previous is not None and bool(repairs or advice)
    repair_mode = returned and (bool(repairs) or advice_pending) and key not in applied_keys
    # Same repair set already applied (e.g. crash after saving draft.json): reuse it.
    reuse = returned and not repair_mode

    digests = [claim_digest(c, ckg) for c in claims]
    # R-7-2 / MC-6: the job's own claims that must appear on the article top,
    # told to the writer up front rather than discovered by the gate (PL-0 B, D-61).
    # The job's own claims include S4's canonical versions (``job_claim_ids``, D-123).
    required_top = sorted(
        c["id"] for c in claims if c["id"] in own_ids and (
            c.get("claim_type") in ("conclusion", "contraindication")
            or (c.get("claim_type") == "key_number" and c.get("decisive"))
            or (c.get("claim_type") == "harm" and c.get("severe"))))
    common = {
        "required_top_claim_ids": required_top,
        "article": {"title": title, "type": type_id, "type_name": M.type_name(type_def, type_id)},
        "claims": digests,
        "sufficiency": s5 or {},
        "unreached": [{"reason": u.get("reason"), "why_promising": u.get("why_promising"), "link": u.get("link")}
                      for u in unreached],
        "research_review": {"missing": s6.get("missing") or [], "undefined_terms": s6.get("undefined_terms") or []},
    }
    # SCALE_CONTENT (D-123): a scale's scoring claims (SC2's reading), named to the top writer
    # and to the repair writer (not to the detail pages).
    scoring = SG.scoring_payload(claims, type_def=type_def, s1=s1, s5=s5, ckg=ckg,
                                 input_text=inp.get("text") or "", ref_hints=_ref_hints, withheld=D.is_disagree)
    top_common = dict(common, scoring=scoring) if scoring else common

    writing_hints_sent = 0
    if reuse:
        body = copy.deepcopy(previous)
        mode = "reuse"
    elif repair_mode:
        body = copy.deepcopy(previous)
        allowed: set = set()
        instructions = []
        # P1 (D-95): what opened each block for rewriting, for keep_required below.
        opened: list[tuple[tuple, str]] = []
        items = [(r, True) for r in repairs] + [(a, False) for a in (advice if advice_pending else [])]
        for item, is_repair in items:
            target = _target_of(item)
            if target:
                page, slot, index = target
                allowed.add((page, slot, index if isinstance(index, int) else None))
                kind = (item.get("check_id") or "S8") if is_repair else RK.ADVICE
                opened.append(((page, slot, index if isinstance(index, int) else None), kind))
            instructions.append({"target": item.get("target") if isinstance(item, dict) else None,
                                 "check_id": item.get("check_id") if isinstance(item, dict) else None,
                                 "instruction": (item.get("instruction") or item.get("text") or "")
                                 if isinstance(item, dict) else str(item)})
        if not allowed and advice_pending:  # untargeted advice: any writer-owned slot
            allowed = {("top", s, None) for s in DR.TOP_SLOTS if s not in DR.MACHINE_SLOTS}
            allowed |= {(m, "blocks", None) for m in body.get("modules", {})}
            opened += [(t, RK.ADVICE) for t in allowed]
        # WS-7: ride-along hints, only inside the blocks already being rewritten.
        riding = [h for h in hints if _hint_allowed(h, allowed)]
        for h in riding:
            instructions.append({"target": h.get("target"), "check_id": h.get("check_id"),
                                 "instruction": h.get("instruction") or ""})
        current = {}
        for page, slot in sorted({t[:2] for t in allowed}):
            if page == "top":
                current[f"{page}/{slot}"] = body["top"].get(slot, [])
            elif page in body.get("modules", {}):
                current[f"{page}/{slot}"] = body["modules"][page].get("blocks", [])
        payload = dict(top_common, current_blocks=current, repairs=instructions)

        def repair_call():
            # WS-6: the repair prompt takes the same fragment and values as the article top.
            writing, stamp = WF.prompt_variables(WF.WRITE, getattr(services, "config", None))
            res = models.call("write", "write_repair", input_text=_dump(payload), schema=DR.model_schema_blocks(),
                              job_id=ctx.job_id, stage=STAGE,
                              variables={"title": title, "article_type": type_id, **writing})
            return dict(res.output, _writing=stamp, _prompt_version=res.prompt_version)

        result = ctx.memo(f"repair_{key}{rw}", repair_call)
        units: list = []
        applied = _apply_replacements(body, result.get("replacements") or [], allowed, units)
        dropped = {c for r in repairs for c in (r.get("drop_claim_ids") or [])}
        if dropped:
            _drop_blocks_citing(body, dropped)
        # D-128 (A-2/A-3): the machine's own fixes first, so that A-4 below only sees
        # what the machine cannot fix (a rewritten key number gets its absolute note back).
        NPP.apply(body, ckg, excluded=excluded | dropped)
        # D-129 (A-4): a replaced block that passed a block check before and newly fails it
        # is put back as it was, unless a stop-level item of this round targeted it.
        reverted = RK.revert_regressions(previous, body, ckg, units=units, stop=RK.stop_targets(repairs),
                                         excluded=excluded | dropped)
        # P1 (D-95, G-4 の 2, G-6): a repair only adds. Required top claims (MC-6) that the
        # rewrite lost are put back mechanically; claims the gate dropped (D-59) are not.
        kept = RK.keep_required(previous, body, ckg, targets=opened, excluded=excluded | dropped)
        meta = dict(body.get("meta") or meta, repairs_applied=applied_keys + [key],
                    excluded_claim_ids=sorted(excluded))
        meta["repair_kept_required"] = list(meta.get("repair_kept_required") or []) + [dict(repair_key=key, **kept)]
        if reverted:
            meta["repair_reverted"] = list(meta.get("repair_reverted") or []) + \
                [dict(repair_key=key, **r) for r in reverted]
        if advice_pending:
            meta["advice_applied"] = True
        if result.get("_writing"):  # memo values written before WS-6 have no stamp
            meta["repair_writing"] = {"prompt_version": result.get("_prompt_version") or "",
                                      **result["_writing"]}
        body["meta"] = meta
        mode = "repair"
        writing_hints_sent = len(riding)
    else:
        top_payload = dict(top_common, slot_rules=M.slot_rules(type_def),
                           modules=[{"id": m, "title": M.CATALOG[m]["title"]} for m in pages_modules])
        top = ctx.memo(f"draft_top{rw}", lambda: _write_top(ctx, models, title, type_id, type_def, top_payload))
        ctx.checkpoint("mid")
        writable = [m for m in pages_modules if not M.CATALOG[m].get("machine_only")]

        def one(mid):
            payload = dict(common, module={"id": mid, "title": M.CATALOG[mid]["title"],
                                           "desc": M.CATALOG[mid]["desc"]},
                           module_claim_ids=module_claims.get(mid, []))
            return mid, _write_module(ctx, models, title, mid, payload)

        # ctx.memo serialises its callback, so look up finished pages first and
        # run the missing ones in parallel outside the memo lock.
        written: dict[str, dict] = {}
        missing = []
        for mid in writable:
            cached = _memo_get(ctx, f"draft_module_{mid}{rw}")
            if cached is None:
                missing.append(mid)
            else:
                written[mid] = cached
        if missing:
            with ThreadPoolExecutor(max_workers=len(missing)) as pool:
                for mid, value in pool.map(one, missing):
                    written[mid] = ctx.memo(f"draft_module_{mid}{rw}", lambda value=value: value)
        body = DR.empty_body(type_id)
        body["top"] = {slot: top["top"].get(slot, []) for slot in DR.TOP_SLOTS}
        terms = list(dict.fromkeys(list(top.get("technical_terms") or []) +
                                   [t for t in (s6.get("undefined_terms") or []) if isinstance(t, str)]))
        body["technical_terms"] = terms
        body["modules"] = {mid: written[mid]["module"] for mid in sorted(written)}
        versions = {"top": top.get("prompt_version", "")}
        versions.update({mid: written[mid].get("prompt_version", "") for mid in sorted(written)})
        body["meta"] = {"prompt_versions": versions, "advice_applied": False, "repairs_applied": [],
                        "excluded_claim_ids": sorted(excluded)}
        if top.get("writing"):  # WS-6: writing_skills version and fragment@sha12, no prompt body
            body["meta"]["writing"] = top["writing"]
        if scoring:
            body["meta"]["scoring"] = _scoring_check(ctx, models, title, type_id, top_common, scoring, body,
                                                     ckg, excluded, rw)
        mode = "write"

    if mode != "reuse":
        body = _complete_glossary(ctx, models, title, body, entity_refs, ckg, rw)
        # D-128 (A-2/A-3): the absolute-measure note of relative key numbers and the source
        # wording of converted values are decided by the machine, after the first write and
        # after every repair round (idempotent; recorded in meta.number_postprocess). Before
        # ``assemble`` so that the claim usage includes the absolute claims it adds.
        NPP.apply(body, ckg, excluded=excluded)

    now = util.now_iso()
    article_base = {
        "id": article_id, "record_type": "article", "schema_version": 1, "slug": slug,
        "article_type": type_id, "provisional_type": M.is_provisional(type_def),
        "dedupe_key": s1.get("dedupe_key") or inp.get("dedupe_key") or f"{type_id}:{slug}",
        "title": title, "entities": entity_refs, "status": "updating",
        "latest_revision": revision_id, "updated_at": (existing_article or {}).get("updated_at") or now,
    }
    note = ""
    if s1.get("type_candidates") and len(s1.get("type_candidates")) > 1:
        note = "分類時に型の候補が複数あった"
    article = assemble(body=body, article_base=article_base, pages=pages, rejected=rejected,
                       module_claims=module_claims, ckg=ckg, type_def=type_def, type_id=type_id,
                       s5=s5, s2=s2, counts=_counts(ctx, s3, s5), unreached_n=len(unreached),
                       classification_note=note)
    _check_body(body)
    DR.save(ctx.workspace, body)

    # CKG diff: article, revision (trigger=new), draft; link unreached records.
    def put(rec):
        in_diff = writer.get(rec["record_type"], rec["id"]) is not None
        if in_diff or ckg.store.get(rec["record_type"], rec["id"]) is not None:
            return writer.update(rec)  # the manifest keeps the first op (add stays add)
        return writer.add(rec)

    put(article)
    put({"id": revision_id, "record_type": "revision", "schema_version": 1, "article_id": article_id,
         "version": 1, "date": article["updated_at"], "trigger": "new", "summary": "新規作成",
         "changed_claim_ids": sorted({u["claim_id"] for u in article["claim_usage"]}),
         "correction_outcome": None})
    put(DR.to_record(article_id, body))
    for u in DiffWriter(ctx.workspace).iter("unreached_source"):
        if article_id not in (u.get("article_ids") or []):
            writer.update(dict(u, article_ids=sorted(set(u.get("article_ids") or []) | {article_id})))

    return {"mode": mode, "article_id": article_id, "revision_id": revision_id, "slug": slug,
            "pages": pages, "rejected_modules": rejected, "draft": "draft.json",
            "claims_used": len({u["claim_id"] for u in article["claim_usage"]}),
            "citations": len(article["citations"]),
            **({"writing_hints_sent": writing_hints_sent} if writing_hints_sent else {})}
