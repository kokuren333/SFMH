"""WP-M2-10 (2a): machine checks on aliases appended by S4 (PL-0 統括の所見 (4), D-64 残件 (2)).

Rejected: the name of another entity (in the CKG or in the same claim), an
abbreviation that is only a part of the entity's own name, a Latin abbreviation
whose letters do not come from the English name, an alias whose type does not fit
its script. Kept: Japanese/English names, readings and real abbreviations.
"""

import unittest

from harness.extract import aliases as A
from harness.extract import s4_extract
from tests.fixtures_extract.helpers import PAPER, Env, RouterRunner, claim, ent


def _handler(first_claims):
    def fn(role, prompt, input_text, variables):
        if prompt == "extract_claims":
            return {"claims": first_claims}
        raise AssertionError(prompt)
    return fn


def _run(env, entities):
    c = claim("背景の記載。", "background", snippets=[], entities=entities)
    out = s4_extract.run(env.ctx(RouterRunner(_handler([c]))))
    [rec] = env.claims()
    ents = env.diff("entity")
    return rec, out, ents


def _alias_texts(record):
    return {(a["text"], a["alias_type"]) for a in record.get("aliases", [])}


class PureCheckTests(unittest.TestCase):
    def test_abbr_part_of_own_name(self):
        self.assertTrue(A.abbr_part_of_name("MDS", ("MDS臨床診断基準", "MDS clinical diagnostic criteria")))
        self.assertTrue(A.abbr_part_of_name("DBS", ("視床下核脳深部刺激療法", "STN-DBS")))
        self.assertFalse(A.abbr_part_of_name("PD", ("パーキンソン病（PD）", "Parkinson's disease")))
        self.assertFalse(A.abbr_part_of_name("STN-DBS", ("STN-DBS", None)))
        self.assertFalse(A.abbr_part_of_name("UPDRS", ("統一パーキンソン病評価尺度",
                                                       "Unified Parkinson's Disease Rating Scale")))

    def test_abbr_letters_from_english_name(self):
        self.assertTrue(A.abbr_not_from_name("6-OHDA", "pramipexole"))
        for abbr, name in (("PD", "Parkinson's disease"), ("L-DOPA", "levodopa"), ("DBS", "deep brain stimulation"),
                           ("PPX", "pramipexole"), ("AF", "atrial fibrillation"), ("UPDRS",
                           "Unified Parkinson's Disease Rating Scale")):
            self.assertFalse(A.abbr_not_from_name(abbr, name), abbr)
        self.assertFalse(A.abbr_not_from_name("6-OHDA", None))   # no English name: not judged

    def test_type_script(self):
        self.assertTrue(A.type_script_mismatch("プラミペキソール", "en"))
        self.assertTrue(A.type_script_mismatch("塩酸プラミペキソール", "reading"))
        self.assertFalse(A.type_script_mismatch("pramipexole", "en"))
        self.assertFalse(A.type_script_mismatch("ぷらみぺきそーる", "reading"))
        self.assertFalse(A.type_script_mismatch("ビ・シフロール", "brand"))


class StageAliasTests(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.env.add_source(PAPER)

    def test_name_of_other_ckg_entity_is_rejected(self):
        ropi = self.env.canonical_entity("塩酸ロピニロール", "ropinirole hydrochloride", "drug")
        self.env.canonical_entity("塩酸プラミペキソール", "pramipexole hydrochloride", "drug")
        prami = ent("塩酸プラミペキソール", "intervention", "drug", "pramipexole hydrochloride",
                    aliases=[("塩酸ロピニロール", "ja"), ("ビ・シフロール", "brand")])
        rec, out, ents = _run(self.env, [prami])
        eid = rec["entities"][0]["entity_id"]
        self.assertNotEqual(eid, ropi["id"])
        texts = _alias_texts(ents[eid])
        self.assertNotIn(("塩酸ロピニロール", "ja"), texts)
        self.assertIn(("ビ・シフロール", "brand"), texts)
        self.assertNotIn(ropi["id"], ents)            # the other entity is not touched
        self.assertEqual(out["entities"]["aliases_added"], 1)
        self.assertEqual([(r["alias"], r["reason"]) for r in out["alias_rejections"]],
                         [("塩酸ロピニロール", "other_entity_name")])

    def test_name_of_other_entity_in_same_claim_is_rejected(self):
        prami = ent("プラミペキソール", "intervention", "drug", "pramipexole",
                    aliases=[("ロピニロール", "ja"), ("PPX", "abbr")])
        ropi = ent("ロピニロール", "comparator", "drug", "ropinirole")
        rec, out, ents = _run(self.env, [prami, ropi])
        eid = rec["entities"][0]["entity_id"]
        self.assertEqual(_alias_texts(ents[eid]), {("PPX", "abbr")})
        self.assertEqual([r["reason"] for r in out["alias_rejections"]], ["sibling_entity"])
        self.assertEqual(len({e["entity_id"] for e in rec["entities"]}), 2)

    def test_society_abbreviation_on_criteria_is_rejected(self):
        crit = ent("MDS臨床診断基準", "subject", "criteria", "MDS clinical diagnostic criteria for Parkinson's disease",
                   aliases=[("MDS", "abbr"), ("MDS-PD基準", "ja")])
        rec, out, ents = _run(self.env, [crit])
        texts = _alias_texts(ents[rec["entities"][0]["entity_id"]])
        self.assertNotIn(("MDS", "abbr"), texts)
        self.assertIn(("MDS-PD基準", "ja"), texts)
        self.assertEqual([r["reason"] for r in out["alias_rejections"]], ["abbr_part_of_name"])

    def test_abbreviation_of_another_substance_is_rejected(self):
        prami = ent("プラミペキソール", "intervention", "drug", "pramipexole", aliases=[("6-OHDA", "abbr")])
        rec, out, ents = _run(self.env, [prami])
        self.assertEqual(_alias_texts(ents[rec["entities"][0]["entity_id"]]), set())
        self.assertEqual([r["reason"] for r in out["alias_rejections"]], ["abbr_not_from_name"])

    def test_alias_of_existing_entity_appended_is_checked_too(self):
        existing = self.env.canonical_entity("プラミペキソール", "pramipexole", "drug")
        self.env.canonical_entity("6-ヒドロキシドパミン", "6-hydroxydopamine", "concept", aliases=[("6-OHDA", "abbr")])
        prami = ent("プラミペキソール", "intervention", "drug", "pramipexole",
                    aliases=[("6-OHDA", "abbr"), ("ぷらみぺきそーる", "reading")])
        rec, out, ents = _run(self.env, [prami])
        self.assertEqual(rec["entities"][0]["entity_id"], existing["id"])
        texts = _alias_texts(ents[existing["id"]])
        self.assertNotIn(("6-OHDA", "abbr"), texts)
        self.assertIn(("ぷらみぺきそーる", "reading"), texts)
        self.assertEqual(out["entities"]["aliases_added"], 1)

    def test_correct_aliases_pass(self):
        pd = ent("パーキンソン病", "subject", "disease", "Parkinson's disease",
                 aliases=[("PD", "abbr"), ("Parkinson disease", "en"), ("ぱーきんそんびょう", "reading")])
        ldopa = ent("レボドパ", "intervention", "drug", "levodopa",
                    aliases=[("L-DOPA", "abbr"), ("L-ドパ", "ja"), ("ドパストン", "brand")])
        rec, out, ents = _run(self.env, [pd, ldopa])
        by_name = {e["name_ja"]: e for e in ents.values()}
        self.assertEqual(_alias_texts(by_name["パーキンソン病"]),
                         {("PD", "abbr"), ("Parkinson disease", "en"), ("ぱーきんそんびょう", "reading")})
        self.assertEqual(_alias_texts(by_name["レボドパ"]),
                         {("L-DOPA", "abbr"), ("L-ドパ", "ja"), ("ドパストン", "brand")})
        self.assertEqual(out["alias_rejections"], [])

    def test_shared_abbreviation_of_same_type_is_kept(self):
        self.env.canonical_entity("心房粗動", "atrial flutter", "disease", aliases=[("AF", "abbr")])
        af = ent("心房細動", "subject", "disease", "atrial fibrillation", aliases=[("AF", "abbr")])
        rec, out, ents = _run(self.env, [af])
        self.assertIn(("AF", "abbr"), _alias_texts(ents[rec["entities"][0]["entity_id"]]))
        self.assertEqual(out["alias_rejections"], [])

    def test_matching_rule_unchanged_weak_alias_merge(self):
        """The resolver still merges through a non-abbreviation alias (only writes are filtered)."""
        existing = self.env.canonical_entity("レボドパ", "levodopa", "drug")
        mention = ent("L-ドパ", "intervention", "drug", None, aliases=[("レボドパ", "ja")])
        rec, out, ents = _run(self.env, [mention])
        self.assertEqual(rec["entities"][0]["entity_id"], existing["id"])
        self.assertIn(("L-ドパ", "ja"), _alias_texts(ents[existing["id"]]))


if __name__ == "__main__":
    unittest.main()
