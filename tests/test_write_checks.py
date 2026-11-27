"""Structure-check acceptance tests (WP-M1-07): each defect is caught by its check."""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness.write import draft as DR
from harness.write import render as R
from harness.write import render_article, run_structure_checks
from harness.write import structure_checks as SC
from tests.fixtures_write import world as W


@mock.patch.object(R, "FIGURES_MODULE", "harness._no_such_figures_module")
class CheckTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.w = W.cq_world(Path(self._tmp.name))
        self.art, self.body = W.build_article(self.w, W.cq_body(self.w), type_id="cq", slug=W.CQ_SLUG,
                                              title="薬剤X は脳卒中を減らすか", subject="htn", s5=W.cq_s5())
        self.td = W.type_def("cq")

    def tearDown(self):
        self._tmp.cleanup()

    def results(self, art=None, body=None, rendered=None, **kw):
        art = self.art if art is None else art
        body = self.body if body is None else body
        if rendered is None:
            rendered = render_article(art, body, self.w.view(), W.config(), type_def=self.td)
        return {r["id"]: r for r in run_structure_checks(art, body, rendered, self.w.view(),
                                                         type_def=self.td, **kw)}

    def failed_ids(self, **kw):
        return sorted(k for k, r in self.results(**kw).items() if not r["passed"])

    def test_baseline_passes(self):
        self.assertEqual(self.failed_ids(), [])
        for r in self.results().values():
            self.assertEqual(set(r), {"id", "passed", "details"})

    def test_missing_required_slot_fails(self):
        body = copy.deepcopy(self.body)
        body["top"]["summary"] = []
        self.assertIn("slots_required", self.failed_ids(body=body))
        body = copy.deepcopy(self.body)
        body["top"]["key_numbers"] = []  # required in the cq type definition
        res = self.results(body=body)
        self.assertFalse(res["slots_required"]["passed"])
        self.assertTrue(any("key_numbers" in d for d in res["slots_required"]["details"]))
        body = copy.deepcopy(self.body)
        del body["top"]["japan_box"]
        self.assertIn("slots_required", self.failed_ids(body=body))

    def test_missing_minimum_caveat_fails(self):
        for key in ("population", "japan_status", "version_year"):
            with self.subTest(key=key):
                body = copy.deepcopy(self.body)
                del body["conclusion_caveats"][key]
                res = self.results(body=body)
                self.assertFalse(res["MC-7"]["passed"])

    def test_certainty_display_must_match_claim(self):
        rendered = render_article(self.art, self.body, self.w.view(), W.config(), type_def=self.td)
        top = rendered.pages["index.html"].replace('data-certainty="moderate"', 'data-certainty="high"')
        rendered.pages["index.html"] = top
        self.assertFalse(self.results(rendered=rendered)["MC-7"]["passed"])

    def test_missing_disclosure_item_fails(self):
        for key in ("a", "b", "c", "d", "e"):
            with self.subTest(key=key):
                art = copy.deepcopy(self.art)
                del art["disclosure"][key]
                res = self.results(art=art)
                self.assertFalse(res["MC-14"]["passed"])
                self.assertTrue(any(f"({key})" in d for d in res["MC-14"]["details"]))
        art = copy.deepcopy(self.art)
        art["disclosure"]["b"]["rejected_modules"].append({"module": "trials", "reason": ""})
        self.assertFalse(self.results(art=art)["MC-14"]["passed"])

    def test_relative_only_key_number_fails(self):
        body = copy.deepcopy(self.body)
        del body["top"]["key_numbers"][1]["absolute_unavailable"]
        res = self.results(body=body)
        self.assertFalse(res["R-7-7"]["passed"])
        body = copy.deepcopy(self.body)
        del body["top"]["key_numbers"][2]["absolute_claim_ids"]
        self.assertFalse(self.results(body=body)["R-7-7"]["passed"])
        # Arms with event rates count as absolute values (kn1 passes on its own).
        self.assertTrue(self.results()["R-7-7"]["passed"])

    def test_number_written_directly_is_detected(self):
        body = copy.deepcopy(self.body)
        body["top"]["summary"][1] = {"type": "claim", "text": "相対リスクは 0.75 でした。", "claim_ids": [self.w.cid("kn1")]}
        res = self.results(body=body)
        self.assertFalse(res["R-7-11"]["passed"])
        self.assertIn("0.75", res["R-7-11"]["details"][0])
        # The same number as the claim's payload is accepted (R-7-11: checked against the claim).
        body["top"]["summary"][1]["text"] = "相対リスクは 0.8 でした。"
        self.assertTrue(self.results(body=body)["R-7-11"]["passed"])

    def test_prose_with_number_or_recommendation_fails_mc4(self):
        for text in ("脳卒中は 3 割減ります。", "薬剤X を第一選択とすべきです。",
                     "値は {{num:%s:numeric.value}} です。" % "clm_bf1d27bee1bfcf5e"):
            with self.subTest(text=text):
                body = copy.deepcopy(self.body)
                body["top"]["summary"][0] = {"type": "prose", "text": text}
                self.assertFalse(self.results(body=body)["MC-4"]["passed"])

    def test_claim_block_without_claim_ids_fails(self):
        body = copy.deepcopy(self.body)
        body["top"]["summary"][1]["claim_ids"] = []
        res = self.results(body=body)
        self.assertFalse(res["MC-4"]["passed"])
        self.assertFalse(res["draft_schema"]["passed"])
        body = copy.deepcopy(self.body)
        body["top"]["summary"][1]["claim_ids"] = ["clm_0000000000000000"]
        self.assertFalse(self.results(body=body)["MC-4"]["passed"])

    def test_required_claim_missing_from_top_fails_mc6(self):
        body = copy.deepcopy(self.body)
        body["top"]["summary"] = body["top"]["summary"][:2]  # drop the harm/contraindication block
        pool = [self.w.cid(k) for k in ("concl", "kn1", "harm", "contra", "unc")]
        res = self.results(body=body, required_claim_ids=pool)
        self.assertFalse(res["MC-6"]["passed"])
        self.assertEqual(len(res["MC-6"]["details"]), 2)

    def test_glossary_missing_term_fails_mc13(self):
        body = copy.deepcopy(self.body)
        body["top"]["glossary"] = [g for g in body["top"]["glossary"] if g["term"] != "脳卒中"]
        res = self.results(body=body)
        self.assertFalse(res["MC-13"]["passed"])
        self.assertIn("脳卒中", " ".join(res["MC-13"]["details"]))
        body = copy.deepcopy(self.body)
        body["technical_terms"].append("降圧")
        body["top"]["summary"][0]["text"] = "降圧の話をします。"
        self.assertFalse(self.results(body=body)["MC-13"]["passed"])

    def test_glossary_general_word_and_cap_fail_mc13(self):
        """D-64: a general word (禁忌, 薬価 ...) or more than 15 entries fails MC-13."""
        body = copy.deepcopy(self.body)
        body["top"]["glossary"].append({"term": "禁忌", "definition": "使ってはいけない場合。"})
        res = self.results(body=body)
        self.assertFalse(res["MC-13"]["passed"])
        self.assertIn("一般語「禁忌」", " ".join(res["MC-13"]["details"]))
        body = copy.deepcopy(self.body)
        body["top"]["glossary"] += [{"term": f"用語{i:02d}", "definition": "説明。"} for i in range(11)]
        res = self.results(body=body)
        self.assertFalse(res["MC-13"]["passed"])
        self.assertIn("上限 15 語", " ".join(res["MC-13"]["details"]))
        body["top"]["glossary"] = body["top"]["glossary"][:15]
        self.assertTrue(self.results(body=body)["MC-13"]["passed"])

    def test_citation_mismatch_fails_mc5(self):
        rendered = render_article(self.art, self.body, self.w.view(), W.config(), type_def=self.td)
        broken = copy.deepcopy(rendered)
        broken.pages["index.html"] = broken.pages["index.html"].replace('data-ref="6"', 'data-gone="6"')
        self.assertFalse(self.results(rendered=broken)["MC-5"]["passed"])
        art = copy.deepcopy(self.art)
        art["citations"] = [c for c in art["citations"] if c["n"] != 2]
        res = self.results(art=art)
        self.assertFalse(res["MC-5"]["passed"])
        art = copy.deepcopy(self.art)
        art["citations"].append({"n": 99, "source_version_id": "sv_00000000000000ff"})
        self.assertFalse(self.results(art=art)["MC-5"]["passed"])

    def test_disagree_number_shown_is_detected(self):
        rendered = render_article(self.art, self.body, self.w.view(), W.config(), type_def=self.td)
        kn3 = self.w.cid("kn3")
        rendered.pages["index.html"] += (f'<span class="num" data-claim-id="{kn3}" data-field="numeric.value" '
                                         f'data-value="0.85">0.85</span>')
        self.assertFalse(self.results(rendered=rendered)["D-10"]["passed"])

    def test_harm_caveat_and_omitted_slot_checks(self):
        rendered = render_article(self.art, self.body, self.w.view(), W.config(), type_def=self.td)
        rendered.pages["index.html"] = rendered.pages["index.html"].replace("害の情報は不足", "")
        self.assertFalse(self.results(rendered=rendered)["R-6-13"]["passed"])

    def test_bad_number_reference_fails(self):
        body = copy.deepcopy(self.body)
        body["top"]["conclusion"][0]["text"] += "{{num:%s:numeric.arms.7.rate}}" % self.w.cid("kn1")
        self.assertFalse(self.results(body=body)["num_refs"]["passed"])

    def test_draft_helpers(self):
        body = copy.deepcopy(self.body)
        self.assertEqual(DR.errors(body), [])
        refs = DR.num_refs(body["top"]["conclusion"][0]["text"])
        self.assertEqual(refs, [(self.w.cid("kn1"), "numeric.value")])
        self.assertEqual(DR.format_number(0.0625), "0.0625")
        self.assertEqual(DR.format_number(1e-7), "0.0000001")
        self.assertEqual(DR.format_number(5.0), "5")
        self.assertEqual(DR.format_number(12), "12")
        self.assertEqual(list(body["top"]), list(DR.TOP_SLOTS))


if __name__ == "__main__":
    unittest.main()


class EditionYearTests(unittest.TestCase):
    def test_edition_year_labels_are_not_numbers(self):
        from harness.write.structure_checks import strip_edition_years
        self.assertEqual(strip_edition_years("2011年版のガイドライン"), "のガイドライン")
        self.assertEqual(strip_edition_years("2018年度改訂版"), "")
        self.assertEqual(strip_edition_years("2011年に発表"), "2011年に発表")
