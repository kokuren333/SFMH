"""Build the D-119 (b) replay fixture from job_f48a6127d461dbca (GCS; read only).

    .venv/Scripts/python.exe -I tests/fixtures_scale_content_s4/build.py

Reads the job's S1 output, its S4 memo (the raw first extractions of the nine
sources), the subject entity's record in the job's diff and the cached texts.
Writes ``gcs_terms.json`` next to this file:

- ``s1``: S1's output (type, entities, pico, subject_entity_id);
- ``entity``: the subject entity's record (names and aliases only);
- per source version: the source type, the extraction's chunk count, the raw
  claims (id, chunk, text, type, entities with names / aliases / type / role,
  snippet texts), the text length and a minimised text: the blank-line blocks
  of the text that name a subject term (any name of any variant below, plus
  the synonyms the extraction gives) and the evidence snippets at their place;
  every other character is 〇 when rebuilt (same length, so the density and
  the evidence's neighbourhood are those of the full text);
- ``decisions``: per S1 variant, the claims D-119 (b) drops on the full texts.

The build checks that the minimised texts give the same term counts and the
same decisions as the full texts.
"""

from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from harness.extract import subject_scope as SS  # noqa: E402
from harness.extract.locate import find_span  # noqa: E402

JOB = "job_f48a6127d461dbca"
DATA = ROOT / "data"
OUT = Path(__file__).resolve().parent / "gcs_terms.json"
VARIANTS = {
    "actual": None,
    "only_GCS": "GCS",
    "only_katakana": "グラスゴー・コーマ・スケール",
    "only_english": "Glasgow Coma Scale",
    "ckg_only": "",
}
UNKNOWN_ENTITY = "ent_0000000000000000"


def read(path: Path):
    d = json.loads(path.read_text(encoding="utf-8"))
    return d["value"] if isinstance(d, dict) and "value" in d else d


class View:
    def __init__(self, entity):
        self.entity = entity

    def get(self, record_type, rid):
        return self.entity if record_type == "entity" and rid == self.entity["id"] else None


def variant_s1(s1: dict, name):
    """S1 with the subject named only ``name``; None: as is; "": no name (the CKG's names only)."""
    if name is None:
        return s1
    v = copy.deepcopy(s1)
    e = v["entities"][0]
    for k in ("name_ja", "name_en", "name", "aliases"):
        e.pop(k, None)
    if name:
        e["name_ja"] = name
        e["entity_id"] = UNKNOWN_ENTITY        # no CKG record: only S1's one name
        v["subject_entity_id"] = UNKNOWN_ENTITY
    return v


def minimal_claim(c: dict) -> dict:
    raw = c["claim"]
    ents = [{k: e.get(k) for k in ("name_ja", "name_en", "entity_type", "role")}
            | {"aliases": [{"text": a.get("text")} for a in e.get("aliases") or [] if isinstance(a, dict)]}
            for e in raw.get("entities") or [] if isinstance(e, dict)]
    return {"id": c["id"], "chunk": c.get("chunk"),
            "claim": {"text": raw.get("text"), "claim_type": raw.get("claim_type"), "entities": ents},
            "snippets": [{"text": s["text"]} for s in c["snippets"]]}


def rebuild(length: int, segments) -> str:
    buf = ["〇"] * length
    for a, t in segments:
        buf[a:a + len(t)] = list(t)
    return "".join(buf)


def decide(s1, view, sources, texts):
    scope = SS.build_scope(s1, view)
    SS.with_term_terms(scope, [{"claims": s["claims"]} for s in sources.values()])
    out = {}
    for sv, s in sources.items():
        ex = {"claims": s["claims"], "chunks": s["chunks"], "discarded": {}, "discards": []}
        _, dropped, tally = SS.filter_extract(ex, {"source_type": s["source_type"]}, scope.all, scope=scope,
                                              text=texts[sv])
        out[sv] = sorted(d["claim_id"] for d in dropped)
    return out, scope


def main() -> None:
    ws = DATA / "jobs" / JOB
    s1 = read(ws / "stages" / "S1" / "output.json")
    s1 = {k: s1.get(k) for k in ("type", "entities", "pico", "subject_entity_id")}
    ent = read(ws / "ckg_diff" / "entity" / f"{s1['subject_entity_id']}.json")
    entity = {k: ent.get(k) for k in ("id", "record_type", "entity_type", "name_ja", "name_en")}
    entity["aliases"] = [{"text": a["text"], "alias_type": a.get("alias_type")} for a in ent.get("aliases") or []]
    persist = next((ws / "stages" / "S4" / "persist").iterdir())
    sources, texts = {}, {}
    for p in sorted(persist.glob("extract.*.json")):
        sv = p.stem.split(".", 1)[1]
        ex = read(p)
        svr = read(ws / "ckg_diff" / "source_version" / f"{sv}.json")
        src = read(ws / "ckg_diff" / "source" / f"{svr['source_id']}.json")
        texts[sv] = (DATA / "cache" / sv / "text.txt").read_text(encoding="utf-8")
        sources[sv] = {"source_type": src.get("source_type"), "title": src.get("title"),
                       "chunks": ex.get("chunks"), "claims": [minimal_claim(c) for c in ex.get("claims") or []]}
    view = View(entity)
    decisions, names = {}, set()
    for tag, name in VARIANTS.items():
        d, scope = decide(variant_s1(s1, name), view, sources, texts)
        decisions[tag] = d
        names |= set(scope.term.sorted_terms())
    union = SS.SubjectTerms(sorted(names))
    for sv, s in sources.items():
        text = texts[sv]
        segs = []
        blocks = list(re.finditer(r"(?:[^\n]|\n(?!\s*\n))+", text))
        for i, m in enumerate(blocks):
            if union.matches(m.group(0)):
                segs.append([m.start(), m.group(0)])
            if i + 1 < len(blocks):     # a name broken over a blank line ("Glasgow Coma" / "Scale")
                nxt = blocks[i + 1]
                both = text[m.start():nxt.end()]
                if union.count(both) > union.count(m.group(0)) + union.count(nxt.group(0)):
                    segs.append([m.start(), both])
        for c in s["claims"]:
            for sn in c["snippets"]:
                span = find_span(sn["text"], text)
                if span:
                    segs.append([span[0], text[span[0]:span[1]]])
        s["text_length"] = len(text)
        s["segments"] = sorted(segs)
        small = rebuild(len(text), s["segments"])
        assert union.count(small) == union.count(text), sv
        texts[sv + "#small"] = small
    small_texts = {sv: texts[sv + "#small"] for sv in sources}
    for tag, name in VARIANTS.items():
        d, _ = decide(variant_s1(s1, name), view, sources, small_texts)
        assert d == decisions[tag], tag
    OUT.write_text(json.dumps({"job": JOB, "s1": s1, "entity": entity, "unknown_entity": UNKNOWN_ENTITY,
                               "variants": VARIANTS, "sources": sources, "decisions": decisions},
                              ensure_ascii=False, indent=0), encoding="utf-8")
    print(OUT, OUT.stat().st_size, {k: sum(len(v) for v in d.values()) for k, d in decisions.items()})


if __name__ == "__main__":
    main()
