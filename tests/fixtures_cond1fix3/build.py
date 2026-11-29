"""Build the COND1_FIX3 replay fixture from job_23fe41049c9e0e7c (read only).

    .venv/Scripts/python.exe -m tests.fixtures_cond1fix3.build

The job (NVAF, DOAC vs warfarin, third judgement) was GATE_BLOCKED at S9 by,
among others, R-7-11 (MC-2) on the number of the trial name "ENGAGE AF-TIMI 48"
(D-96) and NP-1 on the source wording written next to labelled references (D-97).
The fixture keeps the final draft body, the claims it cites (only the fields the
number checks read) and their evidence snippets, and the R-7-11 / NP-1 details
that S9 recorded. Nothing under data/ is written (the store is opened with
recover=False).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from harness import util
from harness.ckg import CKGStore, CKGView
from harness.write import draft as DR

HERE = Path(__file__).resolve().parent
JOB = util.ROOT / "data" / "jobs" / "job_23fe41049c9e0e7c"
CLAIM_KEEP = ("id", "record_type", "status", "claim_type", "text", "numeric", "evidence")
SNIPPET_KEEP = ("id", "record_type", "text", "source_version_id")


def build() -> dict:
    store = CKGStore(util.ROOT / "data" / "ckg", recover=False)
    view = CKGView(store, JOB / "ckg_diff")
    draft = json.loads((JOB / "draft.json").read_text(encoding="utf-8"))
    body = draft["body"] if draft.get("record_type") == "draft" else draft
    claims, snippets = {}, {}
    for cid in DR.claim_ids_in(body):
        c = view.get("claim", cid)
        if c is None:
            continue
        claims[cid] = {k: c.get(k) for k in CLAIM_KEEP if k in c}
        for sid in c.get("evidence") or []:
            s = view.get("snippet", sid)
            if s is not None:
                snippets[sid] = {k: s.get(k) for k in SNIPPET_KEEP if k in s}
    s9 = json.loads((JOB / "stages" / "S9" / "output.json").read_text(encoding="utf-8"))
    recorded = {"R-7-11": [], "NP-1": []}
    for d in s9.get("repairs") or []:
        m = re.search(r"（(NP-1|MC-2): (.*)）$", d.get("instruction") or "")
        if not m:
            continue
        detail = m.group(2)
        if m.group(1) == "MC-2" and detail.startswith("[R-7-11] "):
            recorded["R-7-11"].append(detail[len("[R-7-11] "):])
        elif m.group(1) == "NP-1":
            recorded["NP-1"].append(detail)
    return {"job_id": JOB.name, "body": body, "records": {"claim": claims, "snippet": snippets},
            "s9": {"failed_checks": s9.get("failed_checks"), "build_blockers": s9.get("build_blockers"),
                   "recorded": recorded}}


def main() -> None:
    data = build()
    out = HERE / "job_23fe.json"
    out.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    print(out.name, out.stat().st_size, len(data["records"]["claim"]), len(data["records"]["snippet"]))


if __name__ == "__main__":
    main()
