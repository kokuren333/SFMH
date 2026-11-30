"""Replay fixture of GATE_FIX A-2 / A-4 (D-128, D-129) from job_733bcc0c2c36e6c9.

    .venv/Scripts/python.exe -m tests.fixtures_gate_fix.absolute_job733

The job (不妊治療の保険診療と自由診療の境界) was GATE_BLOCKED at S9 by R-7-7 on
top/key_numbers[2] (claim clm_8d6493bf43fd5930, a subgroup OR): the first draft
and repair round 1 had ``absolute_unavailable``, and repair round 2
(``repair_acf5ef7664a83149``) rewrote the block without it. Round 2 opened the
block for S8's number defect on B19 (= top/key_numbers[2]) of the round-1 draft
(review_602eced4fbb00de0: 「オッズ比は、3.9」 → 原文は「OR 3.90」); S9's output of that
round was overwritten by the next S9 run, so the repair item is rebuilt from the
defect the way ``gate.repair.repairs_for_defect`` builds it (check_id "S8", gate G2).

``absolute_job733.json`` keeps the two key-number blocks of the top (round 1 and
round 2 versions of [2]), the claims of the source version behind them (the fields
the checks read) with their snippets, source version and source. Nothing under
data/ is written (the store is opened with recover=False). Tests read only the
JSON; ``FixtureView`` reads it like the CKG view (get / iter /
claims_for_source_version).
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "absolute_job733.json"
JOB_ID = "job_733bcc0c2c36e6c9"
ROUND1, ROUND2 = "2ad8689e6c71c599", "acf5ef7664a83149"
TARGET = "clm_8d6493bf43fd5930"
CLAIM_KEEP = ("id", "record_type", "status", "claim_type", "text", "numeric", "evidence", "entities",
              "misread", "decisive")


@lru_cache(maxsize=1)
def _load() -> str:
    return (HERE / NAME).read_text(encoding="utf-8")


def load() -> dict:
    """A fresh copy of the fixture (callers may mutate it)."""
    return json.loads(_load())


class FixtureView:
    def __init__(self, records: dict[str, dict[str, dict]]):
        self.records = records

    def get(self, record_type: str, rid: str):
        return (self.records.get(record_type) or {}).get(rid)

    def iter(self, record_type: str):
        recs = self.records.get(record_type) or {}
        for rid in sorted(recs):
            yield recs[rid]

    def claims_for_source_version(self, sv_id: str, *, active_only: bool = False) -> list[str]:
        out = []
        for c in self.iter("claim"):
            if active_only and c.get("status") != "active":
                continue
            if any((self.get("snippet", s) or {}).get("source_version_id") == sv_id for s in c.get("evidence") or []):
                out.append(c["id"])
        return out


def build() -> dict:
    from harness import util
    from harness.ckg import CKGStore, CKGView

    job = util.ROOT / "data" / "jobs" / JOB_ID
    view = CKGView(CKGStore(util.ROOT / "data" / "ckg", recover=False), job / "ckg_diff")

    def memo(key):
        return json.loads((job / "stages" / "S7" / "memo" / f"repair_{key}.json").read_text(encoding="utf-8"))["value"]

    def replacement(key, index):
        return next(r["blocks"] for r in memo(key)["replacements"]
                    if r["page"] == "top" and r["slot"] == "key_numbers" and r.get("block_index") == index)

    draft = json.loads((job / "draft.json").read_text(encoding="utf-8"))
    target = view.get("claim", TARGET)
    svs = {view.get("snippet", s)["source_version_id"] for s in target["evidence"]}
    records: dict[str, dict] = {"claim": {}, "snippet": {}, "source_version": {}, "source": {}}
    for sv in sorted(svs):
        records["source_version"][sv] = view.get("source_version", sv)
        src = records["source_version"][sv]["source_id"]
        records["source"][src] = view.get("source", src)
        for cid in view.claims_for_source_version(sv):
            c = view.get("claim", cid)
            records["claim"][cid] = {k: c.get(k) for k in CLAIM_KEEP if k in c}
            for s in c.get("evidence") or []:
                records["snippet"][s] = view.get("snippet", s)
    review = json.loads((job / "stages" / "S8" / "memo" / "review_602eced4fbb00de0.json").read_text(encoding="utf-8"))
    defect = next(d for d in review["value"]["output"]["defects"] if d["block_ref"] == "B19")
    detail = f"{defect['kind']}: {defect['description']}"
    return {
        "job_id": JOB_ID, "round1_key": ROUND1, "round2_key": ROUND2,
        "key_numbers_final": draft["top"]["key_numbers"],
        "round1_block": replacement(ROUND1, 2)[0],
        "round2_blocks": replacement(ROUND2, 2),
        "round2_repair": {"check_id": "S8", "gate": "G2", "drop_claim_ids": [],
                          "target": {"page": "top", "slot": "key_numbers", "block_index": 2},
                          "instruction": detail},
        "s8_defect_b19": defect,
        "records": records,
    }


if __name__ == "__main__":
    from harness import util as _util
    _util.atomic_write_json(HERE / NAME, build())
    print(f"wrote {HERE / NAME}")
