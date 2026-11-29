"""WP-M2-10b (1): entity merge rules (LEDGER §5 PL-0 所見 (4)).

An alias alone must not merge two different substances (塩酸プラミペキソール with the
alias 塩酸ロピニロール into ロピニロール). A clearly different English name or a
different type refuses a merge. Correct merges (ja/en, abbreviation, brand, old
name) are unchanged.
"""

import unittest

from harness.extract import merge_rules as M
from harness.extract import s4_extract
from tests.fixtures_extract.helpers import PAPER, Env, RouterRunner, claim, ent


def _rec(name_ja, name_en=None, etype="drug", aliases=()):
    return {"id": "entity_x", "entity_type": etype, "name_ja": name_ja, "name_en": name_en,
            "aliases": [{"text": t, "alias_type": k} for t, k in aliases]}


def _prop(name_ja, name_en=None, etype="drug", aliases=()):
    return {"name_ja": name_ja, "name_en": name_en, "entity_type": etype,
            "aliases": [{"text": t, "alias_type": k} for t, k in aliases]}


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
    return rec, out, env.diff("entity")


class AliasMergeAllowedTests(unittest.TestCase):
    def test_pl0_pramipexole_with_ropinirole_alias(self):
        ropi = _rec("ロピニロール", "ropinirole", aliases=[("塩酸ロピニロール", "ja")])
        with_en = _prop("塩酸プラミペキソール", "pramipexole hydrochloride", aliases=[("塩酸ロピニロール", "ja")])
        self.assertEqual(M.alias_merge_allowed(ropi, with_en), (False, "name_en_mismatch"))
        no_en = _prop("塩酸プラミペキソール", None, aliases=[("塩酸ロピニロール", "ja")])
        self.assertEqual(M.alias_merge_allowed(ropi, no_en), (False, "alias_only:salt_stem_mismatch"))

    def test_type_mismatch(self):
        self.assertEqual(M.alias_merge_allowed(_rec("レボドパ", "levodopa", "concept"), _prop("レボドパ", "levodopa")),
                         (False, "type_mismatch"))

    def test_english_name_mismatch(self):
        ropi = _rec("ロピニロール", "ropinirole", aliases=[("非麦角系", "ja")])
        self.assertEqual(M.alias_merge_allowed(ropi, _prop("プラミペキソール", "pramipexole", aliases=[("非麦角系", "ja")])),
                         (False, "name_en_mismatch"))
        # the proposal's English name matching an existing English alias is not a conflict
        ropi2 = _rec("ロピニロール", "ropinirole", aliases=[("ropinirole hydrochloride", "en"), ("塩酸ロピニロール", "ja")])
        self.assertEqual(M.alias_merge_allowed(ropi2, _prop("ロピニロール塩酸塩", "Ropinirole HCl",
                                                            aliases=[("塩酸ロピニロール", "ja")])),
                         (True, "alias_match"))

    def test_correct_merges_allowed(self):
        levo = _rec("レボドパ", "levodopa", aliases=[("L-ドパ", "ja"), ("ドパストン", "brand")])
        cases = [
            (_prop("レボドパ", "levodopa"), "same_name"),
            (_prop("L-ドパ", "L-dopa"), "name_match"),                       # 旧称・略称の展開 (subsequence)
            (_prop("L-DOPA製剤", "L-DOPA", aliases=[("レボドパ", "ja")]), "alias_match"),  # abbreviation: not judged
            (_prop("ドパストン", None, aliases=[("レボドパ", "ja")]), "name_match"),
            (_prop("ドパコール", None, aliases=[("レボドパ", "ja")]), "alias_match"),     # brand as the main name
            (_prop("levodopa", "levodopa"), "name_match"),                  # English name
        ]
        for prop, why in cases:
            self.assertEqual(M.alias_merge_allowed(levo, prop), (True, why), prop)
        prami = _rec("プラミペキソール塩酸塩水和物", "pramipexole dihydrochloride monohydrate",
                     aliases=[("ビ・シフロール", "brand")])
        self.assertEqual(M.alias_merge_allowed(prami, _prop("塩酸プラミペキソール", "pramipexole hydrochloride",
                                                            aliases=[("ビ・シフロール", "brand")])),
                         (True, "alias_match"))
        pd = _rec("パーキンソン病", "Parkinson's disease", "disease", aliases=[("PD", "abbr")])
        self.assertEqual(M.alias_merge_allowed(pd, _prop("パーキンソン病", "Parkinson disease", "disease")),
                         (True, "same_name"))
        self.assertEqual(M.alias_merge_allowed(pd, _prop("PD", "Parkinson disease", "disease")),
                         (True, "name_match"))

    def test_alias_only_with_bad_aliases(self):
        concept = _rec("6-ヒドロキシドパミン", None, aliases=[("6-OHDA", "abbr")])
        prop = _prop("プラミペキソール", "pramipexole", aliases=[("6-OHDA", "abbr")])
        self.assertEqual(M.alias_merge_allowed(concept, prop), (False, "alias_only:abbr_not_from_name"))
        # the callback (CKG lookup) can refuse too
        ropi = _rec("ロピニロール", None, aliases=[("RP", "abbr"), ("レキップ", "brand")])
        prop = _prop("新薬", None, aliases=[("レキップ", "brand")])
        self.assertEqual(M.alias_merge_allowed(ropi, prop, alias_reason=lambda a: "other_entity_name"),
                         (False, "alias_only:other_entity_name"))
        self.assertEqual(M.alias_merge_allowed(ropi, prop), (True, "alias_match"))

    def test_switches_in_settings(self):
        ropi = _rec("ロピニロール", "ropinirole", aliases=[("塩酸ロピニロール", "ja")])
        prop = _prop("塩酸プラミペキソール", "pramipexole hydrochloride", aliases=[("塩酸ロピニロール", "ja")])
        off = {"refuse_type_mismatch": False, "refuse_name_en_mismatch": False, "refuse_bad_alias_only": False,
               "refuse_salt_stem_mismatch": False}
        self.assertEqual(M.alias_merge_allowed(ropi, prop, settings=off), (True, "alias_match"))

    def test_helpers(self):
        self.assertEqual(M.en_key("Pramipexole Dihydrochloride", ["dihydrochloride"]), "pramipexole")
        self.assertEqual(M.en_key("Parkinson's disease"), M.en_key("Parkinson disease"))
        self.assertTrue(M.salt_stem_mismatch("塩酸プラミペキソール", "塩酸ロピニロール"))
        self.assertFalse(M.salt_stem_mismatch("塩酸プラミペキソール", "プラミペキソール塩酸塩水和物"))
        self.assertFalse(M.salt_stem_mismatch("ビ・シフロール", "プラミペキソール塩酸塩"))


class ResolverMergeTests(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.env.add_source(PAPER)

    def test_pramipexole_not_merged_into_ropinirole(self):
        ropi = self.env.canonical_entity("ロピニロール", "ropinirole", "drug", aliases=[("塩酸ロピニロール", "ja")])
        prami = ent("塩酸プラミペキソール", "intervention", "drug", "pramipexole hydrochloride",
                    aliases=[("塩酸ロピニロール", "ja")])
        rec, out, ents = _run(self.env, [prami])
        eid = rec["entities"][0]["entity_id"]
        self.assertNotEqual(eid, ropi["id"])
        self.assertEqual(ents[eid]["name_ja"], "塩酸プラミペキソール")
        self.assertEqual(ents[eid]["same_as_candidates"], [ropi["id"]])
        self.assertNotIn(ropi["id"], ents)                       # ropinirole untouched

    def test_pramipexole_without_english_name_not_merged(self):
        ropi = self.env.canonical_entity("ロピニロール", None, "drug", aliases=[("塩酸ロピニロール", "ja")])
        prami = ent("塩酸プラミペキソール", "intervention", "drug", None, aliases=[("塩酸ロピニロール", "ja")])
        rec, out, ents = _run(self.env, [prami])
        self.assertNotEqual(rec["entities"][0]["entity_id"], ropi["id"])

    def test_polluted_ckg_alias_does_not_pull_strong_match(self):
        """The CKG already carries the wrong alias (PL-0): the English names still separate them."""
        ropi = self.env.canonical_entity("ロピニロール", "ropinirole", "drug", aliases=[("塩酸プラミペキソール", "ja")])
        prami = ent("塩酸プラミペキソール", "intervention", "drug", "pramipexole hydrochloride")
        rec, out, ents = _run(self.env, [prami])
        eid = rec["entities"][0]["entity_id"]
        self.assertNotEqual(eid, ropi["id"])
        self.assertIn(ropi["id"], ents[eid]["same_as_candidates"])

    def test_english_name_mismatch_creates_candidate(self):
        da = self.env.canonical_entity("ドパミンアゴニスト", "dopamine agonist", "drug", aliases=[("非麦角系", "ja")])
        mention = ent("ドパミン", "intervention", "drug", "dopamine", aliases=[("非麦角系", "ja")])
        rec, out, ents = _run(self.env, [mention])
        eid = rec["entities"][0]["entity_id"]
        self.assertNotEqual(eid, da["id"])
        self.assertEqual(ents[eid]["same_as_candidates"], [da["id"]])

    def test_type_mismatch_not_merged(self):
        concept = self.env.canonical_entity("ジスキネジア", "dyskinesia", "concept")
        mention = ent("ジスキネジア", "outcome", "disease", "dyskinesia")
        rec, out, ents = _run(self.env, [mention])
        self.assertNotEqual(rec["entities"][0]["entity_id"], concept["id"])

    def test_correct_merges_unchanged(self):
        levo = self.env.canonical_entity("レボドパ", "levodopa", "drug", aliases=[("ドパストン", "brand")])
        prami = self.env.canonical_entity("プラミペキソール塩酸塩水和物", "pramipexole dihydrochloride monohydrate",
                                          "drug", aliases=[("ビ・シフロール", "brand")])
        pd = self.env.canonical_entity("パーキンソン病", "Parkinson's disease", "disease", aliases=[("PD", "abbr")])
        stn = self.env.canonical_entity("視床下核脳深部刺激療法", "subthalamic nucleus deep brain stimulation",
                                        "procedure", aliases=[("STN-DBS", "abbr")])
        cases = [
            (ent("levodopa", "intervention", "drug", "levodopa"), levo),                         # 日英
            (ent("L-ドパ", "intervention", "drug", "L-dopa", aliases=[("レボドパ", "ja")]), levo),  # 旧称・略称
            (ent("ドパストン", "intervention", "drug", None, aliases=[("レボドパ", "ja")]), levo),   # 商品名
            (ent("塩酸プラミペキソール", "intervention", "drug", "pramipexole hydrochloride",
                 aliases=[("ビ・シフロール", "brand")]), prami),                                   # 旧称＋商品名
            (ent("PD", "subject", "disease", "Parkinson disease"), pd),                           # 略称
            (ent("STN-DBS", "intervention", "procedure", None), stn),                             # 略称
        ]
        for mention, target in cases:
            with self.subTest(mention["name_ja"]):
                env = Env(self)
                env.add_source(PAPER)
                existing = env.canonical_entity(target["name_ja"], target["name_en"], target["entity_type"],
                                                aliases=[(x["text"], x["alias_type"]) for x in target["aliases"]])
                rec, out, ents = _run(env, [mention])
                self.assertEqual(rec["entities"][0]["entity_id"], existing["id"])
