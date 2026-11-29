"""COND1_FIX3 D-98: the off-subject claims of a long, multi-topic guideline are dropped.

job_23fe41049c9e0e7c (NVAF, DOAC vs warfarin) took JCS2020 (arrhythmia drugs),
JCS2024 (arrhythmia focus update) and JCS2025 (pulmonary embolism / pulmonary
hypertension). Their ICD, CAST, ablation and VTE claims entered MC-6's required
set; the one claim missing at S9 was 「一次予防 ICD 患者の全死亡」. The replay
fixture (tests/fixtures_cond1fix3/gl_job23fe.json, built by gl_chunk_build.py)
holds the raw S4 claims of the three guidelines, the decisions on the full
texts, and a minimised text that keeps only what rule 5 looks at.
"""

from __future__ import annotations

import json
import unittest
from functools import lru_cache
from pathlib import Path

from harness.extract import subject_scope as SS

FIX = Path(__file__).resolve().parent / "fixtures_cond1fix3"
JCS2020, JCS2024, JCS2025 = "sv_e10fa71db91b3977", "sv_27f630b7147e86fa", "sv_04f1b934c69eefb1"

ICD_DEATH = "clm_0ef63d298b5c02bd"          # 一次予防ICD患者の全死亡（S9 で欠けた必須の claim）
ABLATION_CONCLUSION = "clm_c01dfebd7acc9deb"
CAST = "clm_417a97398124dd45"
CLASS_I_HF = "clm_8af7f0e0d9b9b68c"
PV_STENOSIS = "clm_f69fc537ec50e0b9"
VTE_RIVAROXABAN_CCR30 = "clm_301c6913a91488f5"   # JCS2025: VTE の閾値（AF の閾値ではない）
IN_SUBJECT = {
    "clm_df00c2a0a078a8f6": "agent",                 # ワルファリンより DOAC を推奨
    "clm_f5159edf114f4251": "agent",                 # 弁膜症性 AF では DOAC の適応なし（禁忌）
    "clm_075ac55322d4e7c8": "agent",                 # ダビガトラン CCr<30 禁忌
    "clm_b351834b41184b32": "agent",                 # Xa 阻害薬 CCr<15 禁忌
    "clm_601d5d1c2b52b2ac": "agent",                 # DOAC の用量設定に腎機能測定が必須
    "clm_67645b0bd9737c5e": "agent",                 # イダルシズマブ（ダビガトランの中和）
    "clm_3f6a20d20e2ed1df": "near_subject",          # CHADS2 の定義（抗凝固の章）
    "clm_9efb8d41870b1f7a": "near_subject_population",   # 除細動に伴う血栓塞栓リスク
    "clm_0b0821ad9671e893": "agent",                 # HELT-E2S2 と抗凝固療法（「抗凝固療法」は分類の語の言い換え）
    "clm_874d348edf9c7657": "agent",                 # ANNEXA-4（同じ GL で FXa 阻害薬と並ぶ中和薬）
    "clm_3ae252a254450e9e": "agent",                 # DOAC が望ましく、ワルファリンは DOAC を使えない場合
    "clm_f9b3784a871d565e": "agent",                 # 年齢とともに抗凝固薬で出血しやすくなる（害）
}


@lru_cache(maxsize=1)
def _fixture() -> str:
    return (FIX / "gl_job23fe.json").read_text(encoding="utf-8")


def fixture() -> dict:
    return json.loads(_fixture())


class FixtureView:
    def __init__(self, entities):
        self.entities = entities

    def get(self, record_type, rid):
        return self.entities.get(rid) if record_type == "entity" else None


def rebuild(length: int, segments) -> str:
    buf = ["〇"] * length
    for a, t in segments:
        buf[a:a + len(t)] = list(t)
    return "".join(buf)


def scope_of(fx) -> SS.SubjectScope:
    return SS.build_scope(fx["s1"], FixtureView(fx["entities"]))


def replay(fx, sv):
    g = fx["guidelines"][sv]
    extract = {"claims": g["claims"], "discarded": {}, "discards": [], "chunks": {JCS2020: 24, JCS2024: 14,
                                                                                    JCS2025: 31}[sv]}
    text = rebuild(g["text_length"], g["near_segments"])
    return SS.filter_extract(extract, g["source"], scope_of(fx).all, scope=scope_of(fx), text=text,
                             profile=g["population"])


class ScopeTests(unittest.TestCase):
    def test_scope_as_recorded(self):
        fx = fixture()
        scope = scope_of(fx)
        self.assertEqual(scope.record(), fx["scope"])
        self.assertEqual(scope.all.sorted_terms(), fx["all_terms"])
        # agents: the DOACs, warfarin, the class name; context: AF and the guideline's name
        self.assertTrue(scope.agent.matches("ダビガトラン"))
        self.assertTrue(scope.agent.matches("直接経口抗凝固薬"))
        self.assertIsNone(scope.agent.matches("心房細動"))
        self.assertTrue(scope.context.matches("不整脈薬物治療ガイドライン"))
        # the guideline's name (printed on every page) is not a population term
        self.assertIsNone(scope.population.matches("不整脈薬物治療ガイドライン"))
        self.assertTrue(scope.population.matches("非弁膜症性心房細動"))

    def test_population_density_of_the_three_guidelines(self):
        fx = fixture()
        dens = {sv: g["population"] for sv, g in fx["guidelines"].items()}
        self.assertTrue(dens[JCS2020]["population_on"] and dens[JCS2024]["population_on"])
        self.assertFalse(dens[JCS2025]["population_on"])
        self.assertGreater(dens[JCS2020]["per_10k"], 20)
        self.assertLess(dens[JCS2025]["per_10k"], 0.5)


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixture()
        self.res = {sv: replay(self.fx, sv) for sv in (JCS2020, JCS2024, JCS2025)}

    def rules(self, sv):
        out, dropped, _ = self.res[sv]
        r = {c["id"]: "keep" for c in out["claims"]}
        r.update({d["claim_id"]: d["rule"] for d in dropped})
        return r

    def test_minimised_text_gives_the_full_text_decisions(self):
        for sv in (JCS2020, JCS2024, JCS2025):
            g = self.fx["guidelines"][sv]
            _, _, tally = self.res[sv]
            self.assertEqual(tally["rules"], g["tally_rules"], g["name"])
            got = self.rules(sv)
            for cid, rule in g["decisions"].items():
                kept = rule in ("agent", "context", "near_subject", "near_subject_class", "near_subject_population")
                self.assertEqual(got[cid] == "keep", kept, (g["name"], cid, rule))
                if not kept:
                    self.assertEqual(got[cid], rule)

    def test_counts(self):
        counts = {sv: (t["kept"], t["dropped"]) for sv, (_o, _d, t) in self.res.items()}
        self.assertEqual(counts, {JCS2020: (86, 46), JCS2024: (43, 30), JCS2025: (0, 138)})
        for sv, (out, dropped, tally) in self.res.items():
            self.assertTrue(tally["applied"])
            self.assertEqual(out["discarded"].get("off_subject", 0), len(dropped))
            self.assertTrue(all(d["reason"] == "off_subject" for d in dropped))

    def test_the_off_subject_claims_that_were_required(self):
        r = {**self.rules(JCS2020), **self.rules(JCS2024), **self.rules(JCS2025)}
        self.assertEqual(r[ICD_DEATH], "other_agent")            # the claim MC-6 missed
        self.assertEqual(r[ABLATION_CONCLUSION], "other_agent")  # names AF, far from any anticoagulant
        self.assertEqual(r[CAST], "other_agent")
        self.assertEqual(r[CLASS_I_HF], "other_agent")            # 「I群薬」: a class word, but far
        self.assertEqual(r[PV_STENOSIS], "other_agent")
        self.assertEqual(r[VTE_RIVAROXABAN_CCR30], "other_population")

    def test_required_set_of_the_guidelines(self):
        required = {cid for g in self.fx["guidelines"].values() for cid in g["required"]}
        kept = {c["id"] for out, _d, _t in self.res.values() for c in out["claims"]}
        self.assertEqual(len(required), 23)
        self.assertEqual(len(required & kept), 5)
        texts = {c["id"]: c["claim"]["text"] for g in self.fx["guidelines"].values() for c in g["claims"]}
        for cid in required & kept:      # contraindications of the DOACs and the AF/flutter antithrombotic conclusion
            self.assertTrue(any(k in texts[cid] for k in ("直接経口抗凝固薬", "ダビガトラン", "リバーロキサバン",
                                                          "抗血栓療法")), texts[cid])

    def test_in_subject_claims_stay(self):
        r = {**self.rules(JCS2020), **self.rules(JCS2024)}
        for cid, why in IN_SUBJECT.items():
            self.assertEqual(r[cid], "keep", cid)
            sv = JCS2020 if cid in self.fx["guidelines"][JCS2020]["decisions"] else JCS2024
            self.assertEqual(self.fx["guidelines"][sv]["decisions"][cid], why, cid)

    def test_every_doac_dosage_and_regulatory_claim_of_the_af_guidelines_stays(self):
        """E2 (Japan's position in a Japanese guideline) keeps its claims."""
        for sv in (JCS2020, JCS2024):
            g = self.fx["guidelines"][sv]
            kept = {c["id"] for c in self.res[sv][0]["claims"]}
            agent = SS.guideline_terms(g["claims"], scope_of(self.fx), SS.settings())["agent"]
            for c in g["claims"]:
                if c["claim"]["claim_type"] in ("dosage", "regulatory_jp", "insurance", "contraindication") \
                        and SS.claim_mention(c["claim"], agent):
                    self.assertIn(c["id"], kept, c["claim"]["text"])
        e2 = [c for sv in (JCS2020, JCS2024) for c in self.res[sv][0]["claims"]
              if c["id"] in self.fx["guidelines"][sv]["final"] and c["claim"]["jurisdiction"] == "JP"
              and c["claim"]["claim_type"] in ("recommendation", "conclusion", "regulatory_jp", "insurance", "dosage")]
        self.assertGreaterEqual(len(e2), 30)

    def test_dropped_harms_name_no_subject_agent(self):
        scope = scope_of(self.fx)
        for sv, (_o, dropped, _t) in self.res.items():
            g = self.fx["guidelines"][sv]
            agent = SS.guideline_terms(g["claims"], scope, SS.settings())["agent"]
            by_id = {c["id"]: c["claim"] for c in g["claims"]}
            for d in dropped:
                if d["claim_type"] in ("harm", "contraindication") and d["rule"] != "other_population":
                    self.assertIsNone(SS.claim_mention(by_id[d["claim_id"]], agent), d["text"])


DOAC_S1 = {
    "type": "cq",
    "entities": [{"entity_id": "ent_a", "entity_type": "drug", "name_ja": "直接経口抗凝固薬", "role": "subject"},
                 {"entity_id": "ent_b", "entity_type": "disease", "name_ja": "心房細動", "role": "primary"},
                 {"entity_id": "ent_c", "entity_type": "guideline", "name_ja": "不整脈薬物治療ガイドライン",
                  "role": "primary"},
                 {"entity_id": "ent_d", "entity_type": "drug", "name_ja": "ダビガトラン", "role": "primary"}],
    "pico": {"population": {"entity_id": "ent_b", "entity_type": "disease", "name_ja": "心房細動"},
             "intervention": {"entity_id": "ent_a", "entity_type": "drug", "name_ja": "直接経口抗凝固薬"},
             "comparator": {"entity_id": "ent_e", "entity_type": "drug", "name_ja": "ワルファリン"}},
}
GL = {"source_type": "guideline"}


def e(name, etype="drug", role="intervention"):
    return {"name_ja": name, "name_en": None, "entity_type": etype, "role": role, "aliases": []}


def cand(i, text, *ents, ctype="recommendation", snippet=None):
    return {"id": f"clm_{i:016x}", "chunk": 0, "snippets": [{"text": snippet}] if snippet else [],
            "claim": {"text": text, "claim_type": ctype, "entities": list(ents)}}


def run(*cands, text=None, chunks=10, profile=None, source=GL, cfg=None):
    scope = SS.build_scope(DOAC_S1)
    ex = {"claims": list(cands), "discarded": {}, "discards": [], "chunks": chunks}
    return SS.filter_extract(ex, source, scope.all, cfg, scope=scope, text=text, profile=profile)


def rules_of(result):
    out, dropped, _ = result
    r = {c["id"]: "keep" for c in out["claims"]}
    r.update({d["claim_id"]: d["rule"] for d in dropped})
    return r


ON = {"population_on": True}
OFF = {"population_on": False}


class RuleTests(unittest.TestCase):
    def test_class_terms_from_the_agent_names(self):
        terms = SS.class_terms(SS.SubjectTerms(["直接経口抗凝固薬", "リバーロキサバン錠「バイエル」", "ダビガトラン"]),
                               SS.settings())
        for t in ("抗凝固薬", "経口抗凝固薬", "抗凝固療法", "抗凝固治療", "抗凝固剤"):
            self.assertIn(t, terms)
        self.assertFalse(any("ばいえる" in t or "がとらん" in t for t in terms), terms)
        self.assertNotIn("凝固薬", terms)        # shorter than superordinate_min_chars

    def test_agent_claim_stays_other_agent_dropped(self):
        r = rules_of(run(cand(1, "ダビガトランはCCr 30 mL/分未満では禁忌である。", e("ダビガトラン"),
                              ctype="contraindication"),
                         cand(2, "一次予防ICD患者の全死亡は高齢者群で高かった。", e("植込み型除細動器", "procedure"),
                              ctype="harm"), profile=ON))
        self.assertEqual(r, {"clm_0000000000000001": "keep", "clm_0000000000000002": "other_agent"})

    def test_class_word_claim_stays(self):
        r = rules_of(run(cand(1, "心房細動患者では、年齢を重ねるにつれて抗凝固薬の服用により出血しやすくなる。",
                              e("抗凝固薬"), ctype="harm"),
                         cand(2, "抗凝固療法の効果は患者背景で異なる。", e("抗凝固療法", role="subject"),
                              ctype="uncertainty"), profile=ON))
        self.assertEqual(set(r.values()), {"keep"})

    def test_other_population_guideline(self):
        r = rules_of(run(cand(1, "急性PTE患者には直接経口抗凝固薬を投与する。", e("直接経口抗凝固薬"),
                              e("急性PTE", "disease", "population")),
                         cand(2, "心房細動を合併するPTE患者では抗凝固療法を継続する。", e("抗凝固療法")),
                         profile=OFF))
        self.assertEqual(r, {"clm_0000000000000001": "other_population", "clm_0000000000000002": "keep"})

    def test_density_decides_the_population(self):
        scope = SS.build_scope(DOAC_S1)
        cfg = SS.settings()
        body = "急性肺血栓塞栓症の治療では抗凝固療法を行う。" * 400
        self.assertFalse(SS.population_profile(body, scope, cfg)["population_on"])
        self.assertTrue(SS.population_profile(body + "心房細動" * 10, scope, cfg)["population_on"])
        # the guideline's own name in every page header does not count as the population
        header = "不整脈薬物治療ガイドライン\n" * 400
        self.assertFalse(SS.population_profile(body + header, scope, cfg)["population_on"])

    def test_population_and_other_agent_judged_by_the_neighbourhood(self):
        abl = "症候性発作性心房細動に対する第一選択治療としてカテーテルアブレーションを行う。"
        cv = "心房細動の除細動に伴う血栓塞栓リスクは1〜5%と報告されている。"
        far = "〇" * 3000
        text = abl + far + "除細動前3週間はワルファリンを用いる。" + cv
        r = rules_of(run(cand(1, abl, e("カテーテルアブレーション", "procedure"), snippet=abl),
                         cand(2, cv, e("電気的除細動", "procedure"), ctype="key_number", snippet=cv),
                         text=text, profile=ON))
        self.assertEqual(r, {"clm_0000000000000001": "other_agent", "clm_0000000000000002": "keep"})

    def test_no_term_claim_near_or_far(self):
        chads = "CHADS2スコアは心不全、高血圧、年齢、糖尿病、脳卒中の既往から構成される。"
        minds = "Minds推奨グレードAは強い科学的根拠があることを示す。"
        text = minds + "〇" * 3000 + chads + "スコアに応じて直接経口抗凝固薬を用いる。"
        r = rules_of(run(cand(1, chads, e("CHADS2スコア", "concept", "subject"), ctype="definition", snippet=chads),
                         cand(2, minds, e("Minds推奨グレードA", "concept", "subject"), ctype="definition",
                              snippet=minds), text=text, profile=ON))
        self.assertEqual(r, {"clm_0000000000000001": "keep", "clm_0000000000000002": "no_subject_term"})
        # without the text, rule 5 cannot keep anything
        r = rules_of(run(cand(1, chads, e("CHADS2スコア", "concept", "subject"), ctype="definition", snippet=chads),
                         profile=ON))
        self.assertEqual(r, {"clm_0000000000000001": "no_subject_term"})

    def test_adjacent_agent_of_the_same_guideline(self):
        both = cand(1, "ダビガトラン療法中の重篤出血時にはイダルシズマブを投与する。", e("ダビガトラン", role="subject"),
                    e("イダルシズマブ"))
        alone = cand(2, "イダルシズマブ5 gを投与する。", e("イダルシズマブ"), ctype="dosage")
        self.assertEqual(set(rules_of(run(both, alone, profile=ON)).values()), {"keep"})
        self.assertEqual(rules_of(run(alone, profile=ON))["clm_0000000000000002"], "other_agent")

    def test_short_guideline_not_judged(self):
        out, dropped, tally = run(cand(1, "一次予防ICD患者の全死亡は高齢者群で高かった。", e("ICD", "procedure")),
                                  chunks=3, profile=ON)
        self.assertEqual(dropped, [])
        self.assertFalse(tally["applied"])

    def test_switched_off_by_config(self):
        cfg = dict(SS.settings(), guideline_source_types=[])
        out, dropped, tally = run(cand(1, "一次予防ICD患者の全死亡。", e("ICD", "procedure")), profile=ON, cfg=cfg)
        self.assertEqual(dropped, [])
        self.assertFalse(tally["applied"])

    def test_subject_without_agents_not_judged(self):
        s1 = {"type": "term", "entities": [{"entity_id": "ent_x", "entity_type": "scale", "name_ja": "NIHSS",
                                            "role": "subject"}]}
        scope = SS.build_scope(s1)
        self.assertFalse(scope.agent)
        ex = {"claims": [cand(1, "rt-PA静注療法を行う。", e("rt-PA"))], "discarded": {}, "discards": [], "chunks": 20}
        out, dropped, tally = SS.filter_extract(ex, GL, scope.all, scope=scope, text="", profile=ON)
        self.assertEqual(dropped, [])
        self.assertFalse(tally["applied"])

    def test_pmda_safety_rule_unchanged_with_a_scope(self):
        scope = SS.build_scope(DOAC_S1)
        ex = {"claims": [cand(1, "経口抗凝固薬で脾臓出血。", e("経口抗凝固薬")),
                         cand(2, "アミオダロンで甲状腺機能異常。", e("アミオダロン"))],
              "discarded": {}, "discards": [], "chunks": 1}
        with_scope = SS.filter_extract(ex, {"source_type": "pmda_safety"}, scope.all, scope=scope, text="")
        without = SS.filter_extract(ex, {"source_type": "pmda_safety"}, scope.all)
        self.assertEqual(with_scope[1], without[1])
        self.assertEqual([d["other_agents"] for d in without[1]], [["アミオダロン"]])

    def test_memo_not_mutated(self):
        c = cand(1, "一次予防ICD患者の全死亡。", e("ICD", "procedure"))
        ex = {"claims": [c], "discarded": {}, "discards": [], "chunks": 10}
        out, dropped, _ = SS.filter_extract(ex, GL, SS.build_scope(DOAC_S1).all, scope=SS.build_scope(DOAC_S1),
                                            profile=ON)
        self.assertEqual(len(ex["claims"]), 1)
        self.assertEqual(ex["discarded"], {})
        self.assertEqual(out["discarded"], {"off_subject": 1})


if __name__ == "__main__":
    unittest.main()
