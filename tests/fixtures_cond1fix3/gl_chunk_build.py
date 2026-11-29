"""Build the D-98 / D-99 replay fixtures from job_23fe41049c9e0e7c (read only).

    .venv/Scripts/python.exe -I tests/fixtures_cond1fix3/gl_chunk_build.py

Reads the job's S1 output, its S4 memo (the raw first extractions), S4's output
(which claims became records), the CKG view (base store + the job's diff, opened
with recover=False) and the cached texts of the three guidelines (JCS2020,
JCS2024, JCS2025). Writes, next to this file:

- ``gl_job23fe.json``: S1, the subject entities' records, and per guideline the
  raw claims (text, type, marks, entities, snippets, chunk), the population
  density of the whole text, the claims' final/required flags, the D-98 decision
  of each claim on the full text, and a minimised text for the evidence
  neighbourhood (D-98 rule 5): only the lines of the windows around the
  snippets that carry a snippet or a subject agent are kept, every other
  character is replaced by 〇 (same length, so the windows are the same).
- ``chunk_job23fe.json``: per guideline, each chunk as its length plus the few
  segments D-99 looks at (the numbered reference entries, the first line naming
  a screening term, the first line naming a population term); the rest is 〇
  when rebuilt. Plus the D-99 plan on the full text and, per chunk, the claims
  S4 took from it.

The guidelines' full texts are not copied.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))

from harness import util  # noqa: E402
from harness.ckg import CKGStore, CKGView  # noqa: E402
from harness.extract import chunk_select as CS  # noqa: E402
from harness.extract import subject_scope as SS  # noqa: E402
from harness.extract.chunking import split_text  # noqa: E402
from harness.extract.locate import find_span  # noqa: E402

JOB_ID = "job_23fe41049c9e0e7c"
GL = {"sv_e10fa71db91b3977": "JCS2020", "sv_27f630b7147e86fa": "JCS2024", "sv_04f1b934c69eefb1": "JCS2025"}
FILL = "〇"
ENT_KEEP = ("name_ja", "name_en", "entity_type", "role", "aliases")


def _load(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def _required(c: dict) -> bool:
    ct = c.get("claim_type")
    return ct in ("conclusion", "contraindication") or (ct == "key_number" and bool(c.get("decisive"))) \
        or (ct == "harm" and bool(c.get("severe")))


def _slim_claim(cand: dict) -> dict:
    raw = cand["claim"]
    return {"id": cand["id"], "chunk": cand["chunk"],
            "snippets": [{"text": s["text"]} for s in cand.get("snippets") or []],
            "claim": {"text": raw.get("text"), "claim_type": raw.get("claim_type"),
                      "severe": bool(raw.get("severe")), "decisive": bool(raw.get("decisive")),
                      "jurisdiction": raw.get("jurisdiction"),
                      "entities": [{k: e.get(k) for k in ENT_KEEP} for e in raw.get("entities") or []]}}


def _keep_lines(text: str, start: int, end: int, keep) -> list[list]:
    """Segments [offset, text] of the lines of text[start:end] for which keep(line) is true."""
    out = []
    pos = start
    for line in text[start:end].split("\n"):
        if line and keep(line, pos):
            out.append([pos, line])
        pos += len(line) + 1
    return out


def _merge(segments: list[list]) -> list[list]:
    segs = sorted({(a, t) for a, t in segments})
    return [[a, t] for a, t in segs]


def rebuild(length: int, segments: list[list]) -> str:
    buf = [FILL] * length
    for a, t in segments:
        buf[a:a + len(t)] = list(t)
    return "".join(buf)


def main() -> None:
    data = ROOT / "data"
    job = data / "jobs" / JOB_ID
    view = CKGView(CKGStore(data / "ckg", recover=False), job / "ckg_diff")
    s1 = _load(job / "stages" / "S1" / "output.json")
    s4 = _load(job / "stages" / "S4" / "output.json")
    final = set(s4["claim_ids"])
    scope = SS.build_scope(s1, view)
    cfg = SS.settings()
    near = int(cfg.get("guideline_near_chars", 1500))
    entities = {}
    for e in SS.subject_entities(s1):
        rec = view.get("entity", e.get("entity_id")) if e.get("entity_id") else None
        if rec:
            entities[rec["id"]] = rec
    gl_out = {"job_id": JOB_ID, "s1": {k: s1.get(k) for k in ("type", "entities", "pico", "subject_entity_id")},
              "entities": entities, "scope": scope.record(), "all_terms": scope.all.sorted_terms(),
              "guidelines": {}}
    chunk_out = {"job_id": JOB_ID, "guidelines": {}}
    for sv, name in GL.items():
        text = (data / "cache" / sv / "text.txt").read_text(encoding="utf-8")
        ex = _load(job / "stages" / "S4" / "memo" / f"extract.{sv}.json")["value"]
        source = view.get("source", view.get("source_version", sv)["source_id"])
        profile = SS.population_profile(text, scope, cfg)
        _, dropped, tally = SS.filter_extract(ex, source, scope.all, scope=scope, text=text)
        rule_of = {d["claim_id"]: d["rule"] for d in dropped}
        gt = SS.guideline_terms(ex["claims"], scope, cfg)
        decisions, segments = {}, []
        for cand in ex["claims"]:
            keep, rule, _ = SS.judge_guideline(cand, agent=gt["agent"], context=scope.context, every=gt["every"],
                                               population_on=profile["population_on"], text=text, cfg=cfg,
                                               population=scope.population)
            assert keep == (cand["id"] not in rule_of), cand["id"]
            decisions[cand["id"]] = rule
            if rule in ("near_subject", "near_subject_class", "near_subject_population", "no_subject_term",
                        "other_agent"):
                for s in cand.get("snippets") or []:
                    span = find_span(s["text"], text)
                    if span is None:
                        continue
                    a, b = max(0, span[0] - near), min(len(text), span[1] + near)
                    segments.append([span[0], text[span[0]:span[1]]])
                    segments += _keep_lines(text, a, b, lambda line, _p: gt["agent"].matches(line) is not None)
        rec_ids = {c["id"] for c in ex["claims"]}
        gl_out["guidelines"][sv] = {
            "name": name, "source": {k: source.get(k) for k in ("source_type", "tier", "jurisdiction", "language", "title")},
            "population": profile, "text_length": len(text), "near_segments": _merge(segments),
            "claims": [_slim_claim(c) for c in ex["claims"]],
            "final": sorted(rec_ids & final),
            "required": sorted(c for c in rec_ids & final if _required(view.get("claim", c) or {})),
            "decisions": decisions, "tally_rules": tally.get("rules")}
        chunks = split_text(text)
        plan = CS.plan(chunks, source, text, scope)
        every = CS.screen_terms(scope, cfg)
        cs_cfg = CS.settings()
        per_chunk = []
        for c in chunks:
            segs = []
            for m in CS._REF_ENTRY_RE.finditer(c.text):
                segs.append([m.start(), m.group(0)])
            for terms in (every, scope.population):
                for seg in _keep_lines(c.text, 0, len(c.text), lambda line, _p, t=terms: t.matches(line) is not None):
                    segs.append(seg)
                    break
            claims_here = [x for x in ex["claims"] if x["chunk"] == c.index]
            per_chunk.append({"index": c.index, "length": len(c.text), "segments": _merge(segs),
                              "claims": [x["id"] for x in claims_here],
                              "final": [x["id"] for x in claims_here if x["id"] in final],
                              "discards": sum(1 for d in ex["discards"] if d.get("chunk") == c.index)})
        chunk_out["guidelines"][sv] = {"name": name, "source": gl_out["guidelines"][sv]["source"],
                                       "population_on": profile["population_on"], "chunks": per_chunk,
                                       "plan": [{"index": e["index"], "extract": e["extract"], "reason": e["reason"]}
                                                for e in plan]}
        # the rebuilt chunks must give the same plan
        rebuilt = [type(chunks[0])(p["index"], 0, p["length"], None, rebuild(p["length"], p["segments"]))
                   for p in per_chunk]
        again = CS.plan(rebuilt, source, "", scope, population_on=profile["population_on"])
        assert [(e["extract"], e["reason"]) for e in again] == [(e["extract"], e["reason"]) for e in plan], name
        _ = cs_cfg
    (HERE / "gl_job23fe.json").write_text(json.dumps(gl_out, ensure_ascii=False, indent=1), encoding="utf-8")
    (HERE / "chunk_job23fe.json").write_text(json.dumps(chunk_out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("written", util.sha256_text((HERE / "gl_job23fe.json").read_text(encoding="utf-8"))[:12],
          util.sha256_text((HERE / "chunk_job23fe.json").read_text(encoding="utf-8"))[:12])


if __name__ == "__main__":
    main()
