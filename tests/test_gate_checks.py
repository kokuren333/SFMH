"""Individual machine checks not covered by the defect-injection set (MC-9..12, MC-15)."""

import copy
import tempfile
import unittest
from pathlib import Path

from harness.gate import checks as C
from harness.gate import run_checks
from harness.write import render_article
from tests.fixtures_gate import world as W

JOB = "job_00000000000000aa"


class CheckTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.w = W.World(Path(self._tmp.name) / "data", Path(self._tmp.name) / "data" / "jobs" / JOB)
        self.config = W.config()

    def results(self, rendered=None):
        art, body = self.w.assemble()
        if rendered is None:
            rendered = render_article(art, body, self.w.view(), self.config, type_def=W.type_def())
        res = run_checks(art, body, rendered, self.w.view(), self.w.cache, self.w.biblio, self.w.job_record())
        return {r["id"]: r for r in res}, art, body, rendered

    def patch_claim(self, key, **changes):
        rec = copy.deepcopy(self.w.r[f"clm_{key}"])
        rec.update(changes)
        self.w.replace(f"clm_{key}", rec)

    def test_mc9_japan_tag_needs_basis_claim_of_right_type(self):
        self.patch_claim("kn1", japan_applicability={"value": "as_is", "basis_claim_ids": []})
        self.assertFalse(self.results()[0]["MC-9"]["passed"])
        self.patch_claim("kn1", japan_applicability={"value": "as_is", "basis_claim_ids": [self.w.cid("unc")]})
        r = self.results()[0]["MC-9"]
        self.assertFalse(r["passed"])
        self.assertEqual(r["blocking"], "build")
        self.patch_claim("kn1", japan_applicability={"value": "as_is", "basis_claim_ids": [self.w.cid("reg")]})
        self.assertTrue(self.results()[0]["MC-9"]["passed"])

    def test_mc10_misread_fields_must_not_be_empty(self):
        self.assertIn("noninferiority_margin", C.misread_fields())
        self.assertEqual(len(C.misread_fields()), 8)
        mis = dict(W.MISREAD, interim="")
        self.patch_claim("kn1", misread=mis)
        r = self.results()[0]["MC-10"]
        self.assertFalse(r["passed"])
        self.assertIn("interim", r["details"][0])

    def test_mc11_figure_value_must_match_claim(self):
        res, art, body, rendered = self.results()
        pages = [p for p, h in rendered.pages.items() if "<figure" in h and "data-value" in h]
        self.assertTrue(pages, "the synthetic article has a figure with numbers")
        page = pages[0]
        html = rendered.pages[page]
        start = html.index("<figure")
        fig = html[start:html.index("</figure>", start)]
        cid = self.w.cid("kn1")
        needle = f'data-claim-id="{cid}" data-field="numeric.value" data-value="0.8"'
        self.assertIn(needle, fig)
        rendered.pages[page] = html.replace(needle, needle.replace('"0.8"', '"0.5"'), 1)
        r = self.results(rendered)[0]["MC-11"]
        self.assertFalse(r["passed"])
        self.assertEqual(r["gate"], "G2")

    def test_mc12_external_resource_fails(self):
        res, art, body, rendered = self.results()
        rendered.pages["index.html"] += '<img src="https://evil.example/x.png" alt="">'
        r = self.results(rendered)[0]["MC-12"]
        self.assertFalse(r["passed"])
        self.assertEqual(r["blocking"], "build")

    def test_mc15_tier_x_evidence_fails(self):
        src = copy.deepcopy(self.w.r["src_sr"])
        src["tier"] = "X"
        self.w.replace("src_sr", src)
        r = self.results()[0]["MC-15"]
        self.assertFalse(r["passed"])
        self.assertTrue(any("ティア X" in d for d in r["details"]))

    def test_mc15_conclusion_without_tier_a_needs_secondary_disclosure(self):
        src = copy.deepcopy(self.w.r["src_jpgl"])
        src["tier"] = "B"
        self.w.replace("src_jpgl", src)
        res, art, body, rendered = self.results()
        # S7 assembles the disclosure (d) secondary_conclusion and the page caveat: passes.
        self.assertTrue(res["MC-15"]["passed"], res["MC-15"]["details"])
        art2 = copy.deepcopy(art)
        art2["disclosure"]["d"]["secondary_conclusion"] = False
        rendered2 = render_article(art2, body, self.w.view(), self.config, type_def=W.type_def())
        r = {x["id"]: x for x in run_checks(art2, body, rendered2, self.w.view(), self.w.cache, self.w.biblio,
                                            self.w.job_record())}["MC-15"]
        self.assertFalse(r["passed"])

    def test_page_numbers_parser(self):
        html = ('<p><span class="num" data-claim-id="clm_1" data-field="numeric.value" data-value="0.8">0.8</span>'
                '<br><text data-claim-id="clm_1" data-field="numeric.ci_low" data-value="0.7">0.7</text></p>')
        items = C.page_numbers(html)
        self.assertEqual([(i["field"], i["text"]) for i in items], [("numeric.value", "0.8"), ("numeric.ci_low", "0.7")])

    def test_rate_may_appear_as_percentage(self):
        self.assertTrue(C.value_in_snippets(0.062, "numeric.arms.1.rate", ["(6.2%)"]))
        self.assertFalse(C.value_in_snippets(0.062, "numeric.value", ["(6.2%)"]))


if __name__ == "__main__":
    unittest.main()


class PL0GateFixTests(unittest.TestCase):
    """D-58: MC-2 composite text values and MC-16 drug linkage (PL-0 A)."""

    def test_composite_value_numbers_all_in_one_snippet(self):
        from harness.gate.checks import value_in_snippets
        snip = ["維持量（標準維持量はレボドパ量として1回200〜250mg、1日3回）"]
        self.assertTrue(value_in_snippets("レボドパ量として1回200〜250 mg、1日3回", "numeric.value", snip))
        self.assertFalse(value_in_snippets("レボドパ量として1回300 mg、1日3回", "numeric.value", snip))
        self.assertFalse(value_in_snippets("29試験、5247人", "numeric.value",
                                           ["Twenty-nine eligible trials, involving 5247 participants"]))

    def test_drug_related_by_name(self):
        from harness.gate.checks import drug_related
        ents = {"d_ld": {"entity_type": "drug", "name_ja": "レボドパ", "aliases": [{"text": "L-dopa"}]},
                "d_da": {"entity_type": "drug", "name_ja": "ドパミンアゴニスト", "aliases": [{"text": "プラミペキソール"}]},
                "p_ldc": {"entity_type": "drug", "name_ja": "レボドパ・カルビドパ水和物"},
                "p_ppx": {"entity_type": "drug", "name_ja": "プラミペキソール塩酸塩水和物"},
                "c_x": {"entity_type": "concept", "name_ja": "レボドパ誘発性ジスキネジア"}}
        ckg = type("V", (), {"get": lambda _s, t, i: ents.get(i)})()
        self.assertTrue(drug_related(ckg, "d_ld", "d_ld"))
        self.assertTrue(drug_related(ckg, "d_ld", "p_ldc"))
        self.assertTrue(drug_related(ckg, "d_da", "p_ppx"))
        self.assertFalse(drug_related(ckg, "d_ld", "p_ppx"))
        self.assertFalse(drug_related(ckg, "d_ld", "c_x"))  # not a drug entity


class MC2PayloadRepairTests(unittest.TestCase):
    def test_value_not_in_snippet_drops_claim_everywhere(self):
        from harness.gate import repair as R
        cid = "clm_" + "a" * 16
        body = {"top": {"summary": [{"kind": "claim", "text": "x", "claim_ids": [cid]}]},
                "modules": {"effect": {"blocks": [{"kind": "claim", "text": "y", "claim_ids": [cid]}]}}}
        failure = {"id": "MC-2", "gate": "G2", "passed": False,
                   "details": [f"effect/index.html {cid} numeric.value: claim の値 29試験 が根拠スニペットの原文にない"]}
        reps = R.repairs_for_check(failure, body, None)
        self.assertTrue(reps)
        self.assertTrue(all(r["drop_claim_ids"] == [cid] for r in reps))


class DropBlocksCitingTests(unittest.TestCase):
    def test_blocks_citing_dropped_claims_are_removed(self):
        from harness.write.s7_write import _drop_blocks_citing
        a, b = "clm_" + "a" * 16, "clm_" + "b" * 16
        body = {"top": {"key_numbers": [{"kind": "claim", "text": "{{num:%s:numeric.value}}" % a, "claim_ids": []},
                                        {"kind": "claim", "text": "ok", "claim_ids": [b]}],
                        "glossary": [{"term": "t", "claim_ids": [a]}]},
                "modules": {"trials": {"blocks": [{"kind": "claim", "text": "x", "claim_ids": [a]}]}}}
        _drop_blocks_citing(body, {a})
        self.assertEqual([blk["claim_ids"] for blk in body["top"]["key_numbers"]], [[b]])
        self.assertEqual(body["modules"]["trials"]["blocks"], [])
        self.assertEqual(len(body["top"]["glossary"]), 1)
