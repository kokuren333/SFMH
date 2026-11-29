"""COND1_FIX3 D-99: chunks of a long guideline that S4 does not send to the model.

job_23fe41049c9e0e7c extracted all 69 chunks of three guideline PDFs. The replay
fixture (tests/fixtures_cond1fix3/chunk_job23fe.json, built by gl_chunk_build.py)
keeps, per chunk, its length and the segments the plan looks at (reference
entries, the first line naming a screening term, the first line naming a
population term), with the claims S4 took from it. gl_job23fe.json gives the
D-98 decision of each claim on the full text.
"""

from __future__ import annotations

import json
import unittest
from functools import lru_cache
from pathlib import Path

from harness.extract import chunk_select as CS
from harness.extract import s4_extract
from harness.extract import subject_scope as SS
from harness.extract.chunking import Chunk, split_text
from tests.fixtures_extract.helpers import Env, RouterRunner, claim, ent

FIX = Path(__file__).resolve().parent / "fixtures_cond1fix3"
JCS2020, JCS2024, JCS2025 = "sv_e10fa71db91b3977", "sv_27f630b7147e86fa", "sv_04f1b934c69eefb1"
KEEP_RULES = {"agent", "context", "near_subject", "near_subject_class", "near_subject_population"}


@lru_cache(maxsize=2)
def _read(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def load(name: str) -> dict:
    return json.loads(_read(name))


class FixtureView:
    def __init__(self, entities):
        self.entities = entities

    def get(self, record_type, rid):
        return self.entities.get(rid) if record_type == "entity" else None


def rebuild(length, segments) -> str:
    buf = ["〇"] * length
    for a, t in segments:
        buf[a:a + len(t)] = list(t)
    return "".join(buf)


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.ch = load("chunk_job23fe.json")
        self.gl = load("gl_job23fe.json")
        self.scope = SS.build_scope(self.gl["s1"], FixtureView(self.gl["entities"]))
        self.plans = {}
        for sv, g in self.ch["guidelines"].items():
            chunks = [Chunk(c["index"], 0, c["length"], None, rebuild(c["length"], c["segments"]))
                      for c in g["chunks"]]
            self.plans[sv] = CS.plan(chunks, g["source"], "", self.scope, population_on=g["population_on"])

    def test_plan_as_on_the_full_text(self):
        for sv, g in self.ch["guidelines"].items():
            self.assertEqual([(e["extract"], e["reason"]) for e in self.plans[sv]],
                             [(e["extract"], e["reason"]) for e in g["plan"]], g["name"])

    def test_what_is_skipped(self):
        def reasons(sv):
            out = {}
            for e in self.plans[sv]:
                if not e["extract"]:
                    out[e["reason"]] = out.get(e["reason"], 0) + 1
            return out
        self.assertEqual(reasons(JCS2020), {"reference_list": 12})
        self.assertEqual(reasons(JCS2024), {"reference_list": 6})
        self.assertEqual(reasons(JCS2025), {"reference_list": 15, "other_population": 10})
        total = sum(len(p) for p in self.plans.values())
        skipped = sum(1 for p in self.plans.values() for e in p if not e["extract"])
        self.assertEqual((total, skipped), (69, 43))

    def test_reference_lists_gave_no_claim(self):
        for sv, g in self.ch["guidelines"].items():
            for e, c in zip(self.plans[sv], g["chunks"]):
                if e["reason"] == "reference_list":
                    self.assertEqual((c["claims"], c["discards"]), ([], 0), (g["name"], c["index"]))

    def test_body_and_references_in_one_chunk_is_extracted(self):
        for sv, index in ((JCS2020, 11), (JCS2024, 7), (JCS2025, 15)):
            c = self.ch["guidelines"][sv]["chunks"][index]
            self.assertGreaterEqual(len(c["segments"]), 10)          # many reference entries…
            self.assertTrue(c["claims"])                              # …and claims from its body
            prof = CS.reference_profile(rebuild(c["length"], c["segments"]), CS.settings())
            self.assertGreater(prof["other_chars"], CS.settings()["reference_max_other_chars"])
        # JCS2020 ch11 and JCS2024 ch07 are extracted; JCS2025 ch15 goes for its population
        self.assertTrue(self.plans[JCS2020][11]["extract"])
        self.assertTrue(self.plans[JCS2024][7]["extract"])
        self.assertEqual(self.plans[JCS2025][15]["reason"], "other_population")

    def test_no_kept_claim_is_lost(self):
        """Every claim of a skipped chunk is one D-98 drops anyway (on the full text)."""
        lost_final, lost_kept = 0, []
        for sv, g in self.ch["guidelines"].items():
            decisions = self.gl["guidelines"][sv]["decisions"]
            for e, c in zip(self.plans[sv], g["chunks"]):
                if e["extract"]:
                    continue
                lost_final += len(c["final"])
                lost_kept += [cid for cid in c["claims"] if decisions[cid] in KEEP_RULES]
        self.assertEqual(lost_kept, [])
        self.assertEqual(lost_final, 43)      # JCS2025's VTE / PH claims S4 wrote before D-98


GLS = {"source_type": "guideline"}
S1 = {"type": "cq",
      "entities": [{"entity_id": "ent_a", "entity_type": "drug", "name_ja": "直接経口抗凝固薬", "role": "subject"},
                   {"entity_id": "ent_b", "entity_type": "disease", "name_ja": "心房細動", "role": "primary"},
                   {"entity_id": "ent_d", "entity_type": "drug", "name_ja": "ダビガトラン", "role": "primary"}],
      "pico": {"population": {"entity_id": "ent_b", "entity_type": "disease", "name_ja": "心房細動"},
               "intervention": {"entity_id": "ent_a", "entity_type": "drug", "name_ja": "直接経口抗凝固薬"},
               "comparator": {"entity_id": "ent_e", "entity_type": "drug", "name_ja": "ワルファリン"}}}

DOSE = "非弁膜症性心房細動に対するダビガトランの用法・用量は150 mg 1日2回である。"
PARA_DOAC = (DOSE + "心房細動患者の脳卒中予防にはワルファリンより直接経口抗凝固薬を用いる。" * 30)[:1000]
PARA_ICD = ("左室駆出率が低下した心不全患者では植込み型除細動器による突然死の一次予防が検討される。" * 30)[:1000]
REFS = " ".join(f"{i}. Sugimoto T, Hayakawa H, Osada H, et al. Clinical evaluation of drug {i}. "
                f"Jpn Circ J 1990;{i}:1-9." for i in range(1, 13))


def chunks_of(*paras):
    return [Chunk(i, 0, len(p), None, p) for i, p in enumerate(paras)]


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.scope = SS.build_scope(S1)

    def plan(self, chunks, source=GLS, **kw):
        return CS.plan(chunks, source, "".join(c.text for c in chunks), self.scope, **kw)

    def test_reference_entries(self):
        prof = CS.reference_profile(REFS, CS.settings())
        self.assertEqual(prof["entries"], 12)
        self.assertLess(prof["other_chars"], 100)
        self.assertTrue(CS.is_reference_list(REFS, CS.settings()))
        mixed = "心房細動の抗凝固療法について述べる。" * 300 + "\n" + REFS
        self.assertFalse(CS.is_reference_list(mixed, CS.settings()))

    def test_plan_reasons(self):
        p = self.plan(chunks_of(PARA_DOAC, PARA_ICD, REFS, PARA_DOAC))
        self.assertEqual([(e["extract"], e["reason"]) for e in p],
                         [(True, None), (False, "no_subject_term"), (False, "reference_list"), (True, None)])

    def test_other_population_guideline(self):
        pte = ("急性肺血栓塞栓症の患者には直接経口抗凝固薬を投与する。" * 40)[:1000]
        p = self.plan(chunks_of(pte, pte, PARA_DOAC, pte), population_on=False)
        self.assertEqual([e["reason"] for e in p], ["other_population", "other_population", None, "other_population"])
        # density from the text itself: mostly PTE text is another population
        p = CS.plan(chunks_of(pte, pte, pte, pte), GLS, pte * 40 + "心房細動", self.scope)
        self.assertEqual({e["reason"] for e in p}, {"other_population"})

    def test_short_or_other_sources_are_extracted_whole(self):
        cs = chunks_of(PARA_ICD, REFS, PARA_ICD)                   # 3 chunks < min_chunks
        self.assertTrue(all(e["extract"] for e in self.plan(cs)))
        cs = chunks_of(PARA_ICD, REFS, PARA_ICD, REFS)
        for stype in ("label", "rct", "sr_ma", "pmda_safety"):
            self.assertTrue(all(e["extract"] for e in self.plan(cs, source={"source_type": stype})), stype)

    def test_switches(self):
        cs = chunks_of(PARA_DOAC, PARA_ICD, REFS, PARA_DOAC)
        off = dict(CS.settings(), enabled=False)
        self.assertTrue(all(e["extract"] for e in CS.plan(cs, GLS, "", self.scope, off)))
        no_refs = dict(CS.settings(), skip_reference_lists=False)
        self.assertEqual([e["reason"] for e in CS.plan(cs, GLS, "", self.scope, no_refs)],
                         [None, "no_subject_term", "no_subject_term", None])
        no_terms = dict(CS.settings(), skip_without_subject_terms=False)
        self.assertEqual([e["reason"] for e in CS.plan(cs, GLS, "", self.scope, no_terms)],
                         [None, None, "reference_list", None])

    def test_without_agents_only_reference_lists(self):
        """(2) and (3) follow D-98, which judges only subjects with agents (NIHSS, a criteria set: no)."""
        scope = SS.build_scope({"type": "term", "entities": [{"entity_id": "ent_x", "entity_type": "scale",
                                                               "name_ja": "NIHSS", "role": "subject"}]})
        cs = chunks_of(PARA_ICD, REFS, PARA_ICD, PARA_DOAC)
        self.assertEqual([e["reason"] for e in CS.plan(cs, GLS, "", scope)], [None, "reference_list", None, None])

    def test_class_words_count_as_subject_terms(self):
        para = ("高齢者では抗凝固療法中の出血に注意する。" * 60)[:1000]
        p = self.plan(chunks_of(para, PARA_ICD, PARA_ICD, PARA_ICD), population_on=True)
        self.assertTrue(p[0]["extract"])
        self.assertEqual(p[0]["subject_term"], "抗凝固療法")


def handler(role, prompt, input_text, variables):
    if prompt == "extract_claims":
        if DOSE in input_text:
            return {"claims": [claim(DOSE, "dosage", snippets=[DOSE], entities=[ent("ダビガトラン", "intervention")],
                                     jurisdiction="JP")]}
        return {"claims": []}
    raise AssertionError(prompt)


class S4StageTests(unittest.TestCase):
    TEXT = "\n\n".join([PARA_DOAC, PARA_ICD, REFS, REFS, PARA_DOAC.replace(DOSE, "")])

    def test_planned_chunks_are_not_sent(self):
        env = Env(self)
        _src, sv = env.add_source(self.TEXT, name="jcs", source_type="guideline", jurisdiction="JP",
                                  title="不整脈薬物治療ガイドライン")
        self.assertEqual(len(split_text(self.TEXT, max_chars=1200)), 5)
        runner = RouterRunner(handler)
        out = s4_extract.run(env.ctx(runner, s1=S1, extract_max_chars=1200))
        rep = out["source_versions"][sv["id"]]
        self.assertEqual(rep["chunks"], 5)
        self.assertEqual(rep["chunks_skipped"], [{"index": 1, "reason": "no_subject_term"},
                                                 {"index": 2, "reason": "reference_list"},
                                                 {"index": 3, "reason": "reference_list"}])
        self.assertEqual(runner.count(prompt="extract_claims"), 2)
        self.assertEqual(runner.count(prompt="extract_claims", contains="植込み型除細動器"), 0)
        self.assertEqual([c["text"] for c in env.claims()], [DOSE])
        self.assertIn("agent_terms", out["subject_scope"])
        # resumed: the memoised extraction is reused, no new call
        again = s4_extract.run(env.ctx(runner, s1=S1, extract_max_chars=1200))
        self.assertEqual(runner.count(prompt="extract_claims"), 2)
        self.assertEqual(again["source_versions"][sv["id"]]["chunks_skipped"], rep["chunks_skipped"])

    def test_a_label_is_extracted_whole(self):
        env = Env(self)
        _src, sv = env.add_source(self.TEXT, name="label", source_type="label", jurisdiction="JP", title="添付文書")
        runner = RouterRunner(handler)
        out = s4_extract.run(env.ctx(runner, s1=S1, extract_max_chars=1200))
        self.assertEqual(runner.count(prompt="extract_claims"), 5)
        self.assertNotIn("chunks_skipped", out["source_versions"][sv["id"]])


if __name__ == "__main__":
    unittest.main()
