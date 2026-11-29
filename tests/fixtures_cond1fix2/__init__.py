"""Replay fixtures of COND1_FIX2 (D-92 S5 H1/E2, D-93 R-7-7, D-94 subject scope).

``job_77587.json`` / ``job_996.json`` are built by ``build.py`` from the two jobs'
stage outputs and CKG records (read only). ``FixtureView`` reads them like the
CKG view the stages use (get / iter / claims_for_source_version).
The other files of this folder (S3 hits, fetched pages) belong to the N1/N2 tests
(test_cond1fix2_tiers / test_cond1fix2_fetch_failure), which read them by path.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent


@lru_cache(maxsize=4)
def _load(name: str) -> str:
    return (HERE / name).read_text(encoding="utf-8")


def load(name: str) -> dict:
    """A fresh copy of a fixture (callers may mutate it)."""
    return json.loads(_load(name))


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
