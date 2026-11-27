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
deterministic, independent of the reviewer's wording). A number defect whose
target claim cannot be identified, or whose target claim fails the per-claim
MC-2, keeps blocking (``number_check`` on the defect says which).

On failure: ``{"_goto": "S7", "_repair": True, "repairs": [...], "_reason": ...}``.
The executor counts the returns against ``quality.gate_repair_limit``; when the
limit is reached it sets GATE_BLOCKED with ``_reason`` (gate names and the gist
of the failing places), which S9 therefore always fills on failure.
"""

from __future__ import annotations

from typing import Any

from harness.errors import PermanentError
from harness.write import draft as DR

from . import checks as C
from . import repair as R
from .s8_review import ckg_view, stage_output

STAGE = "S9"


def run(ctx: Any) -> dict:
    s8 = stage_output(ctx, "S8")
    if not s8 or "checks" not in s8:
        raise PermanentError("S9 needs the S8 output (machine checks)")
    previous = stage_output(ctx, "S9") or {}
    returns = int(previous.get("returns") or 0) if previous.get("article_id") == s8.get("article_id") else 0
    limit = int(((ctx.services.config or {}).get("quality") or {}).get("gate_repair_limit", 2))

    failures = C.blocking_failures(s8["checks"])
    # D-67: NP-2 (participant-flow numbers of the evidence missing from the article)
    # goes back to S7 while the repair budget lasts, and is kept as a residual after.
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
        base["residual_checks"] = [{"id": r["id"], "details": r["details"]} for r in residual_checks]
    # D-50 / D-65 (REQ 9.5 / R-9-10): gates are the machine checks. LLM review defects
    # are sent back for repair while returns remain; once the repair budget is spent
    # they no longer block, except number defects that the machine cannot clear:
    # target claim not identifiable, or the target claim failing MC-2 (D-65).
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
            (residual if d["number_check"]["status"] == "verified" else kept).append(d)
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
# D-65: number defects after the repair budget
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


def number_defect_check(defect: dict, body: dict, ckg, mc2_details: list[str]) -> dict:
    """``{"status": "verified"|"mc2_failed"|"unidentified", "claim_ids", "values_checked", "failures"}``.

    verified: target claims identified, at least one of their values checked,
    none failing the per-claim MC-2 nor named in S8's MC-2 details.
    unidentified (blocks, safe side): no target claim, a target claim missing
    from the CKG, or no checkable value on the target claims — the machine
    cannot show that the disputed number is in the source.
    """
    ids = target_claim_ids(defect, body)
    out = {"claim_ids": ids, "values_checked": 0, "failures": []}
    if not ids:
        return dict(out, status="unidentified", reason="指摘の対象 claim を下書きから特定できない")
    for cid in ids:
        claim = ckg.get("claim", cid) if ckg is not None else None
        if claim is None:
            return dict(out, status="unidentified", reason=f"対象 claim {cid} が CKG にない")
        checked, failures = C.claim_number_check(claim, body, ckg)
        out["values_checked"] += checked
        out["failures"] += failures + [d for d in mc2_details if cid in d]
    if out["failures"]:
        return dict(out, status="mc2_failed", reason="対象 claim の数値が根拠スニペットの原文にない（MC-2）")
    if not out["values_checked"]:
        return dict(out, status="unidentified", reason="対象 claim に照合できる数値がない")
    return dict(out, status="verified", reason="対象 claim の数値は根拠スニペットの原文にある（MC-2 合格）")
