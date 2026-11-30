"""S9: quality gate (REQ 9.5, R-9-8..R-9-10).

    run(ctx) -> dict

Pass/fail from S8's machine checks (gate G1..G4 and the build blockers of
R-9-8) and S8's review ``defects``. Interpretation, style and readability never
stop the job (R-9-10): ``advice`` only goes back to S7 once.

Publication is stopped by the machine checks only (D-65, replacing D-50's rule
for number defects). While the repair budget lasts every review defect goes back
to S7. Once it is spent, review defects stop blocking and are kept as
``residual_review_defects``; a ``number`` defect is kept as residual only when
its target claims pass MC-2 for that claim (``checks.claim_number_check``,
deterministic, independent of the reviewer's wording), or (D-69) when every
target claim has no number field at all (no ``numeric`` payload and no number
reference in the draft), so the defect cannot be a number mismatch. A number
defect whose target claim cannot be identified, whose target claim fails the
per-claim MC-2 or is named in S8's MC-2 details, or whose number-bearing target
claims yield no checkable value, keeps blocking (``number_check`` on the defect
says which).

On failure: ``{"_goto": "S7", "_repair": True, "repairs": [...], "_reason": ...}``.
The executor counts the returns against ``quality.gate_repair_limit``; when the
limit is reached it sets GATE_BLOCKED with ``_reason`` (gate names and the gist
of the failing places), which S9 therefore always fills on failure.

WS-7: the writing checks WA-1..WA-4 (``harness.write.writing_checks``) are run on
the draft and recorded as ``writing_checks``. They never change ``passed``, the
returns, the repairs or the advice return. Only when the output already goes back
to S7 (a repair round or the advice return) does it carry ``writing_hints``
(WA-3 and the writer's own WA-4 sentences), which S7 passes along with the
existing instructions for blocks it rewrites anyway.
"""

from __future__ import annotations

from typing import Any

from harness.errors import PermanentError
from harness.write import disclosure as D
from harness.write import draft as DR
from harness.write import writing_checks as WC

from . import checks as C
from . import repair as R
from .s8_review import ckg_view, stage_output

STAGE = "S9"


def run(ctx: Any) -> dict:
    out = _run(ctx)
    writing, hints = _writing_checks(ctx)
    out = dict(out, writing_checks=writing)
    if out.get("_goto") == "S7" and hints:  # ride along a return that happens anyway
        out["writing_hints"] = hints
    return out


def _writing_checks(ctx: Any) -> tuple[dict, list[dict]]:
    """WS-7 record (never raises: a failure here must not change the gate)."""
    try:
        body = DR.load(ctx.workspace) or {}
        results = WC.run_for(body, ckg_view(ctx))
        return WC.record(results), WC.repair_hints(results)
    except Exception as exc:  # noqa: BLE001 - recording only
        return {"version": WC.VERSION, "error": f"{type(exc).__name__}: {exc}"}, []


def _run(ctx: Any) -> dict:
    s8 = stage_output(ctx, "S8")
    if not s8 or "checks" not in s8:
        raise PermanentError("S9 needs the S8 output (machine checks)")
    previous = stage_output(ctx, "S9") or {}
    returns = int(previous.get("returns") or 0) if previous.get("article_id") == s8.get("article_id") else 0
    limit = int(((ctx.services.config or {}).get("quality") or {}).get("gate_repair_limit", 2))

    failures = C.blocking_failures(s8["checks"])
    # D-67: NP-2 (participant-flow numbers of the evidence missing from the article)
    # goes back to S7 while the repair budget lasts, and is kept as a residual after.
    # D-130: so does NP-1T (unlabelled numbers side by side); NP-1 (structure) still blocks.
    # Each residual carries its rows (place and offending sequence) for the disclosure panel.
    soft = C.repair_only_failures(s8["checks"])
    residual_checks = []
    if returns < limit:
        failures = failures + soft
    else:
        residual_checks = soft
    defects = list(s8.get("defects") or [])
    gates = sorted({f["gate"] for f in failures if f.get("gate")}
                   | {R.defect_gate(d) for d in defects if R.defect_gate(d)})
    base = {
        "article_id": s8.get("article_id"), "draft_hash": s8.get("draft_hash"),
        "failed_checks": [f["id"] for f in failures], "failed_gates": gates,
        "build_blockers": [f["id"] for f in failures if f["blocking"] == "build"],
        "defects": len(defects), "advice_kept": s8.get("advice") or [],
        "repair_limit": limit,
    }
    if residual_checks:
        base["residual_checks"] = [{"id": r["id"], "details": r["details"],
                                    "items": D.residual_items(r["id"], r["details"])} for r in residual_checks]
    # D-50 / D-65 / D-69 (REQ 9.5 / R-9-10): gates are the machine checks. LLM review
    # defects are sent back for repair while returns remain; once the repair budget is
    # spent they no longer block, except number defects that the machine cannot clear:
    # target claim not identifiable, the target claim failing MC-2, or number-bearing
    # target claims with no checkable value (D-65). A number defect whose target claims
    # all lack a number field is residual (``no_numeric``, D-69) unless MC-2 names them.
    residual = []
    if not failures and defects and returns >= limit:
        body = DR.load(ctx.workspace) or {}
        ckg = ckg_view(ctx)
        mc2 = next((c for c in s8["checks"] if c.get("id") == "MC-2"), {}) or {}
        kept = []
        for d in defects:
            if not R.defect_gate(d):
                residual.append(d)
                continue
            d = dict(d, number_check=number_defect_check(d, body, ckg, mc2.get("details") or []))
            (residual if d["number_check"]["status"] in R.NUMBER_RESIDUAL_STATUSES else kept).append(d)
        defects = kept
        base["residual_review_defects"] = residual
        base["defects"] = len(defects)
        base["failed_gates"] = sorted({R.defect_gate(d) for d in defects})
    if failures or defects:
        body = DR.load(ctx.workspace) or {}
        repairs = R.build_repairs(failures, defects, body, ckg_view(ctx))
        reason = R.block_reason(failures, defects)
        return dict(base, passed=False, returns=returns + 1, repairs=repairs, block_reason=reason,
                    advice_returned=bool(previous.get("advice_returned")), _goto="S7", _repair=True, _reason=reason)

    # R-9-10: advice goes back to the writer once, only while a return is still available
    # (an advice return must never turn into GATE_BLOCKED for a passing article).
    advice = s8.get("advice") or []
    meta = (DR.load(ctx.workspace) or {}).get("meta") or {}
    if residual:
        return dict(base, passed=True, returns=returns, repairs=[],
                    advice_returned=bool(previous.get("advice_returned")))
    if advice and not meta.get("advice_applied") and not previous.get("advice_returned") and returns < limit:
        return dict(base, passed=True, returns=returns + 1, repairs=[], advice_returned=True,
                    _goto="S7", _repair=True, _reason="査読の助言を 1 回だけ執筆に戻して反映する")
    return dict(base, passed=True, returns=returns, repairs=[],
                advice_returned=bool(previous.get("advice_returned")))


# ---------------------------------------------------------------------------
# D-65 / D-69: number defects after the repair budget
# ---------------------------------------------------------------------------

def target_claim_ids(defect: dict, body: dict) -> list[str]:
    """Claims a review defect is about, decided from the draft (not from the wording).

    The claims the target block cites (``claim_ids``, ``absolute_claim_ids`` and
    number references; for the glossary, every entry). If the defect names
    claims, the named ones the block cites; if it names none, the claims whose
    numbers the block shows. Empty when the target block is unknown or the named
    claims are not cited there.
    """
    t = defect.get("target") or {}
    cited: dict[str, None] = {}
    shown: dict[str, None] = {}
    if t.get("slot") == "glossary" and t.get("page") == "top":
        for item in (body.get("top") or {}).get("glossary") or []:
            cited.update(dict.fromkeys(item.get("claim_ids") or []))
            for cid, _p in DR.num_refs(item.get("definition") or ""):
                cited[cid] = None
                shown[cid] = None
    elif t.get("page") and isinstance(t.get("block_index"), int):
        for page, slot, i, block in DR.iter_blocks(body):
            if (page, slot, i) != (t["page"], t.get("slot"), t["block_index"]):
                continue
            cited.update(dict.fromkeys(block.get("claim_ids") or []))
            cited.update(dict.fromkeys(block.get("absolute_claim_ids") or []))
            for text in DR.block_texts(block):
                for cid, _p in DR.num_refs(text):
                    cited[cid] = None
                    shown[cid] = None
    named = [c for c in dict.fromkeys(defect.get("claim_ids") or [])]
    if named:
        return [c for c in named if c in cited]
    return list(shown)


def has_number_field(claim: dict, body: dict) -> bool:
    """D-69: whether a claim carries any number field (conservative: doubt -> True).

    False only when ``numeric`` is missing, None, not a dict or an empty dict,
    and the draft has no number reference ``{{num:<id>:...}}`` to the claim
    (blocks or glossary). A non-empty ``numeric`` dict counts as a field even if
    all its values are empty.
    """
    num = claim.get("numeric")
    if isinstance(num, dict) and num:
        return True
    cid = claim.get("id")
    texts = [t for _p, _s, _i, block in DR.iter_blocks(body) for t in DR.block_texts(block)]
    texts += [item.get("definition") or "" for item in (body.get("top") or {}).get("glossary") or []]
    return any(ref == cid for text in texts for ref, _path in DR.num_refs(text))


def number_defect_check(defect: dict, body: dict, ckg, mc2_details: list[str]) -> dict:
    """``{"status": "verified"|"no_numeric"|"mc2_failed"|"unidentified", "claim_ids", "values_checked", "failures", "reason"}``.

    Residual (``R.NUMBER_RESIDUAL_STATUSES``):
    verified: target claims identified, at least one of their values checked,
    none failing the per-claim MC-2 nor named in S8's MC-2 details.
    no_numeric (D-69): target claims identified and none of them has a number
    field (``has_number_field``) nor is named in S8's MC-2 details — the defect
    cannot be a number mismatch.

    Blocking:
    mc2_failed: a target claim fails the per-claim MC-2 or is named in S8's MC-2
    details. Only the claims with a number field are recomputed; the others are
    just not recomputed.
    unidentified (safe side): no target claim, a target claim missing from the
    CKG, or target claims with a number field but no checkable value — the
    machine cannot show that the disputed number is in the source.
    """
    ids = target_claim_ids(defect, body)
    out = {"claim_ids": ids, "values_checked": 0, "failures": []}
    if not ids:
        return dict(out, status="unidentified", reason="指摘の対象 claim を下書きから特定できない")
    claims = []
    for cid in ids:
        claim = ckg.get("claim", cid) if ckg is not None else None
        if claim is None:
            return dict(out, status="unidentified", reason=f"対象 claim {cid} が CKG にない")
        claims.append((cid, claim))
    numbered = 0
    for cid, claim in claims:
        if has_number_field(claim, body):
            numbered += 1
            checked, failures = C.claim_number_check(claim, body, ckg)
            out["values_checked"] += checked
            out["failures"] += failures
        out["failures"] += [d for d in mc2_details if cid in d]
    if out["failures"]:
        return dict(out, status="mc2_failed", reason="対象 claim の数値が根拠スニペットの原文にない（MC-2）")
    if not numbered:
        return dict(out, status="no_numeric",
                    reason="対象 claim のすべてに数値の欄（numeric）が無く、数値の不一致の指摘になりえない（D-69）")
    if not out["values_checked"]:
        return dict(out, status="unidentified", reason="対象 claim に照合できる数値がない")
    return dict(out, status="verified", reason="対象 claim の数値は根拠スニペットの原文にある（MC-2 合格）")
