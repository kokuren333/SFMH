"""Replay fixture of COND1_FIX3 (D-96 R-7-11 trial names, D-97 NP-1 source wording).

``job_23fe.json`` is built by ``build.py`` from job_23fe41049c9e0e7c (read only):
the final draft body, the claims it cites and their snippets, and the R-7-11 /
NP-1 details S9 recorded. ``FixtureView`` reads it like the CKG view (get / iter).
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent


@lru_cache(maxsize=2)
def _load(name: str) -> str:
    return (HERE / name).read_text(encoding="utf-8")


def load(name: str = "job_23fe.json") -> dict:
    """A fresh copy of the fixture (callers may mutate it)."""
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
