"""Build the COND1_FIX2 replay fixtures from two finished jobs (read only).

    .venv/Scripts/python.exe -m tests.fixtures_cond1fix2.build

Reads data/jobs/job_77587ca239bd4578 (NVAF, DOAC vs warfarin; GATE_BLOCKED at S9)
and data/jobs/job_996ac0bc13590ab2 (focal epilepsy, LEV vs CBZ) through the CKG
view the stages used (base store + the job's diff), and writes compact JSON
next to this file. Nothing under data/ is written (the store is opened with
recover=False).
"""

from __future__ import annotations

import glob
import json
from pathlib import Path

from harness import util
from harness.ckg import CKGStore, CKGView

HERE = Path(__file__).resolve().parent
JOBS = util.ROOT / "data" / "jobs"
RAW_KEEP = ("text", "claim_type")
ENT_KEEP = ("name_ja", "name_en", "entity_type", "role", "aliases")


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _records(view: CKGView, diff: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for rt in ("claim", "snippet", "source_version", "source", "entity", "article", "draft"):
        for p in sorted((diff / rt).glob("*.json")) if (diff / rt).exists() else []:
            rec = view.get(rt, p.stem)
            if rec is not None:
                out.setdefault(rt, {})[rec["id"]] = rec
    # entities referenced by the job's claims / S1 but living only in the base store
    for c in list(out.get("claim", {}).values()):
        for e in c.get("entities") or []:
            rec = view.get("entity", e["entity_id"])
            if rec is not None:
                out.setdefault("entity", {}).setdefault(rec["id"], rec)
    return out


def _raw_extracts(job: Path, sv_ids=None) -> list[dict]:
    out = []
    for f in sorted(glob.glob(str(job / "stages" / "S4" / "memo" / "extract.*.json"))):
        ex = _load(Path(f))["value"]
        if sv_ids and ex["sv_id"] not in sv_ids:
            continue
        claims = []
        for c in ex.get("claims") or []:
            raw = c["claim"]
            claims.append({"id": c["id"], "chunk": c.get("chunk"),
                           "claim": dict({k: raw.get(k) for k in RAW_KEEP},
                                         entities=[{k: e.get(k) for k in ENT_KEEP} for e in raw.get("entities") or []])})
        out.append({"sv_id": ex["sv_id"], "source_id": ex["source_id"], "claims": claims,
                    "discarded": {}, "discards": []})
    return out


def build_77587(store: CKGStore) -> dict:
    job = JOBS / "job_77587ca239bd4578"
    view = CKGView(store, job / "ckg_diff")
    stages = {s: _load(job / "stages" / s / "output.json") for s in ("S1", "S3", "S4", "S5")}
    s9 = _load(job / "stages" / "S9" / "output.json")
    pmda = {sv for sv, t in stages["S4"]["subject_scope"]["source_versions"].items()}
    return {"job_id": job.name, "s1": stages["S1"], "s3": stages["S3"], "s5": stages["S5"],
            "s4_discards": stages["S4"]["discards"], "s4_subject_scope": stages["S4"]["subject_scope"],
            "s9": {k: s9.get(k) for k in ("failed_checks", "build_blockers", "_reason")},
            "records": _records(view, job / "ckg_diff"), "raw_extracts": _raw_extracts(job, pmda)}


def build_996(store: CKGStore) -> dict:
    job = JOBS / "job_996ac0bc13590ab2"
    view = CKGView(store, job / "ckg_diff")
    s1 = _load(job / "stages" / "S1" / "output.json")
    s4 = _load(job / "stages" / "S4" / "output.json")
    pmda = set((s4.get("subject_scope") or {}).get("source_versions") or {})
    ents = {}
    for e in list((s1.get("pico") or {}).values()) + list(s1.get("entities") or []):
        if isinstance(e, dict) and e.get("entity_id"):
            rec = view.get("entity", e["entity_id"])
            if rec is not None:
                ents[rec["id"]] = rec
    raws = _raw_extracts(job, pmda or None)
    sources = {}
    for ex in raws:
        src = view.get("source", ex["source_id"]) or {}
        sources[ex["source_id"]] = {k: src.get(k) for k in ("id", "source_type", "title")}
    return {"job_id": job.name, "s1": s1, "entities": ents, "sources": sources, "raw_extracts": raws}


def main() -> None:
    store = CKGStore(util.ROOT / "data" / "ckg", recover=False)
    for name, fn in (("job_77587.json", build_77587), ("job_996.json", build_996)):
        data = fn(store)
        (HERE / name).write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                                 encoding="utf-8")
        print(name, (HERE / name).stat().st_size)


if __name__ == "__main__":
    main()
