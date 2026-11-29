"""COND1_FIX2 D-94: D-73 keeps the subject's own harms written with a class word.

job_77587ca239bd4578 (DOAC vs warfarin) lost 16 claims of PMDA's 「経口抗凝固薬の
『使用上の注意』の改訂」 (splenic rupture, anticoagulant-related nephropathy) as
off_subject. The rule now (a) adds the superordinate names found in the source's
own entity names (a proper part of a subject term) and (b) drops a claim without a
subject term only when it names another agent. job_996ac0bc13590ab2's PMDA No.236
(TAXUS, ticlopidine, amiodarone, cibenzoline, edaravone) is still dropped.
The raw S4 extractions of both jobs are in tests/fixtures_cond1fix2 (read only).
"""

import unittest

from harness.extract import subject_scope as SS
from tests.fixtures_cond1fix2 import FixtureView, load
from tests.test_cond1fix_s4_subject_scope import OFF_TOPIC_EXPECTED

CBZ_KEPT = {"clm_382e5ea7710825eb", "clm_a532ee3a920cf4fd", "clm_77e8df580add3a30"}
NO236_SV = "sv_e38549b940280874"


def raw(text, *ents, ctype="harm"):
    return {"id": "clm_x", "claim": {"text": text, "claim_type": ctype, "entities": list(ents)}}


def e(name, etype="drug", role="subject"):
    return {"name_ja": name, "name_en": None, "entity_type": etype, "role": role, "aliases": []}


def run(terms, *claims, stype="pmda_safety"):
    claims = [dict(c, id=f"clm_{i}") for i, c in enumerate(claims)]
    return SS.filter_extract({"claims": claims, "discarded": {}, "discards": []}, {"source_type": stype}, terms)


class Job77587ReplayTests(unittest.TestCase):
    def setUp(self):
        self.fx = load("job_77587.json")
        # the subject terms S4 recorded for the job (built before S4 wrote its aliases)
        self.terms = SS.SubjectTerms(self.fx["s4_subject_scope"]["terms"])
        self.recorded = {d["claim_id"] for d in self.fx["s4_discards"] if d["reason"] == "off_subject"}

    def test_terms_as_the_job_had_them(self):
        self.assertEqual(self.terms.sorted_terms(), self.fx["s4_subject_scope"]["terms"])
        # rebuilt from S1 and the entity records: the same, plus the alias S4 itself added later
        rebuilt = set(SS.build_terms(self.fx["s1"], FixtureView(self.fx["records"])).sorted_terms())
        self.assertEqual(rebuilt - set(self.terms.sorted_terms()), {"non-valvular af"})
        self.assertEqual(len(self.recorded), 16)

    def test_old_rule_reproduces_the_16_drops(self):
        old = set()
        for ex in self.fx["raw_extracts"]:
            old |= {c["id"] for c in ex["claims"] if not SS.claim_mention(c["claim"], self.terms)}
        self.assertEqual(old, self.recorded)

    def test_the_16_class_word_claims_stay(self):
        kept, dropped, broader = set(), [], set()
        for ex in self.fx["raw_extracts"]:
            out, d, tally = SS.filter_extract(ex, {"source_type": "pmda_safety"}, self.terms)
            kept |= {c["id"] for c in out["claims"]}
            dropped += d
            broader |= set(tally["superordinate_terms"])
        self.assertEqual(dropped, [])
        self.assertTrue(self.recorded <= kept)
        self.assertEqual(len(kept), 38)
        self.assertEqual(broader, {"経口抗凝固薬"})
        # the reported splenic-rupture / AKI harms of the class are among them
        for cid in ("clm_316df281062fe22b", "clm_704949afe95fec61", "clm_21b2fff10eeafea0",
                    "clm_144553dfd3b0b11f", "clm_9df21bad65617a1e", "clm_5f764d3f89c79667"):
            self.assertIn(cid, kept)

    def test_why_each_stays(self):
        by_id = {c["id"]: c["claim"] for ex in self.fx["raw_extracts"] for c in ex["claims"]}
        scope = self.terms.extended(["経口抗凝固薬"])
        by_superordinate = {cid for cid in self.recorded if SS.claim_mention(by_id[cid], scope)}
        no_agent = self.recorded - by_superordinate
        self.assertEqual(len(by_superordinate), 7)        # 「経口抗凝固薬」 in the text or as the entity
        for cid in no_agent:                             # nephropathy findings, case-series exclusions, VigiBase
            self.assertEqual(SS.other_agents(by_id[cid], scope, SS.settings()), [], cid)


class Job996ReplayTests(unittest.TestCase):
    """No.236's other articles are still dropped (with S4's real entities, not only the text)."""

    def setUp(self):
        self.fx = load("job_996.json")
        self.terms = SS.build_terms(self.fx["s1"], FixtureView({"entity": self.fx["entities"]}))

    def test_no236_off_subject_still_dropped(self):
        ex = next(x for x in self.fx["raw_extracts"] if x["sv_id"] == NO236_SV)
        out, dropped, tally = SS.filter_extract(ex, {"source_type": "pmda_safety"}, self.terms)
        gone = {d["claim_id"] for d in dropped}
        self.assertTrue(OFF_TOPIC_EXPECTED <= gone)
        self.assertEqual({c["id"] for c in out["claims"]}, CBZ_KEPT)
        self.assertEqual((tally["judged"], tally["dropped"]), (26, 23))
        self.assertEqual(tally["superordinate_terms"], [])
        others = {n for d in dropped for n in d["other_agents"]}
        for name in ("TAXUSエクスプレス2ステント", "チクロピジン塩酸塩製剤", "塩酸アミオダロン（経口剤）",
                     "コハク酸シベンゾリン（経口剤）", "エダラボン"):
            self.assertIn(name, others)
        self.assertTrue(all(d["other_agents"] for d in dropped))

    def test_levetiracetam_notice_kept(self):
        for ex in self.fx["raw_extracts"]:
            if ex["sv_id"] == NO236_SV:
                continue
            src = self.fx["sources"][ex["source_id"]]
            out, dropped, _ = SS.filter_extract(ex, src, self.terms)
            self.assertEqual(dropped, [], src)


DOAC_TERMS = SS.SubjectTerms(["直接作用型経口抗凝固薬", "ダビガトラン", "ワルファリン", "非弁膜症性心房細動"])


class RuleTests(unittest.TestCase):
    def test_superordinate_from_the_source_entities(self):
        out, dropped, tally = run(DOAC_TERMS, raw("経口抗凝固薬の重大な副作用に急性腎障害が追記された。", e("経口抗凝固薬")),
                                  raw("経口抗凝固薬5成分で報告が多かった。", e("経口抗凝固薬5成分")))
        self.assertEqual(dropped, [])
        self.assertEqual(tally["superordinate_terms"], ["経口抗凝固薬"])

    def test_short_parts_are_not_superordinate(self):
        self.assertIsNone(DOAC_TERMS.part_of_term("抗凝固", min_chars=4))     # 3 chars
        self.assertEqual(DOAC_TERMS.part_of_term("心房細動", min_chars=4), "心房細動")
        self.assertIsNone(DOAC_TERMS.part_of_term("ワルファリン", min_chars=4))   # equal, not a proper part

    def test_other_drug_dropped_even_next_to_a_kept_class_claim(self):
        out, dropped, _ = run(DOAC_TERMS, raw("経口抗凝固薬で脾臓出血。", e("経口抗凝固薬")),
                              raw("アミオダロンで甲状腺機能異常。", e("アミオダロン"), e("甲状腺機能異常", "disease", "outcome")))
        self.assertEqual([d["other_agents"] for d in dropped], [["アミオダロン"]])
        self.assertEqual(len(out["claims"]), 1)

    def test_claim_naming_no_agent_stays(self):
        _, dropped, tally = run(DOAC_TERMS, raw("抗凝固薬関連腎症では血尿を認める。", e("抗凝固薬関連腎症", "concept"),
                                                e("血尿", "concept", "outcome")))
        self.assertEqual(dropped, [])
        self.assertEqual(tally["kept_no_other_agent"], 1)

    def test_mention_role_drug_is_not_an_agent(self):
        _, dropped, _ = run(DOAC_TERMS, raw("報告された事象と医薬品の因果関係は不明。", e("医薬品", role="mention"),
                                            e("VigiBase", "concept")))
        self.assertEqual(dropped, [])

    def test_procedure_is_an_agent(self):
        _, dropped, _ = run(DOAC_TERMS, raw("ステント留置後は抗血小板療法を行う。", e("TAXUSステント", "procedure", "intervention")))
        self.assertEqual(len(dropped), 1)

    def test_no_entities_judged_by_text_as_before(self):
        _, dropped, _ = run(DOAC_TERMS, raw("抗凝固薬関連腎症では血尿を認める。"))
        self.assertEqual(len(dropped), 1)

    def test_ascii_superordinate_on_word_boundaries(self):
        terms = SS.SubjectTerms(["focal epilepsy", "levetiracetam"])
        self.assertEqual(terms.part_of_term("Epilepsy", min_chars=4), "epilepsy")
        self.assertIsNone(terms.part_of_term("leve", min_chars=4))
        _, dropped, _ = run(terms, raw("Epilepsy drugs carry a warning.", e("epilepsy", "disease")),
                            raw("Amiodarone caused thyroid disease.", e("amiodarone")))
        self.assertEqual([d["claim_id"] for d in dropped], ["clm_1"])

    def test_single_topic_sources_untouched(self):
        _, dropped, tally = run(DOAC_TERMS, raw("アミオダロンで甲状腺機能異常。", e("アミオダロン")), stype="label")
        self.assertEqual(dropped, [])
        self.assertFalse(tally["applied"])

    def test_known_limit_class_word_not_inside_a_subject_name(self):
        """「抗てんかん薬」 is not a part of 「焦点てんかん」/LEV/CBZ: a PMDA claim about the class alone is
        still dropped (no per-subject dictionary; recorded as a residual)."""
        terms = SS.SubjectTerms(["焦点てんかん", "レベチラセタム", "カルバマゼピン"])
        _, dropped, _ = run(terms, raw("抗てんかん薬で自殺念慮。", e("抗てんかん薬")))
        self.assertEqual(len(dropped), 1)


if __name__ == "__main__":
    unittest.main()
