"""S9: quality gate (REQ 9.5, R-9-8..R-9-10).

    run(ctx) -> dict

Pass/fail from S8's machine checks (gate G1..G4 and the build blockers of
R-9-8) and S8's review ``defects``. Interpretation, style and readability never
stop the job (R-9-10): ``advice`` only goes back to S7 once.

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
    # D-50 (REQ 9.5 / R-9-10): gates are the machine checks. LLM review defects are
    # sent back for repair while returns remain; once the repair budget is spent,
    # only number defects (G2) keep blocking and the rest are kept as residual advice.
    residual = []
    if not failures and defects and returns >= limit:
        residual = [d for d in defects if not R.defect_gate(d)]
        defects = [d for d in defects if R.defect_gate(d)]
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
