"""COND1_FIX3 P1 (D-95): a repair keeps the required claims of the article top.

S7's repair mode lets the writer rewrite blocks; required top claims (MC-6) that
the rewrite lost are put back mechanically (``harness.write.repair_keep``),
except the claims the gate dropped (D-59). Fake model runner, synthetic CKG.
"""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import util
from harness.ckg import DiffWriter
from harness.services import Services
from harness.write import draft as DR
from harness.write import render as R
from harness.write import render_article, repair_keep as RK, run_structure_checks, s7_write
from harness.write import structure_checks as SC
from tests.fixtures_write import world as W
from tests.test_write_s7 import FakeCtx, Runner


@mock.patch.object(R, "FIGURES_MODULE", "harness._no_such_figures_module")
class RepairKeepsRequiredTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.w = W.cq_world(self.tmp)
        body = W.cq_body(self.w)
        self.top_out = {"top": body["top"], "technical_terms": body["technical_terms"]}
        self.modules = body["modules"]
        self.s1 = {"type": "cq", "title": "薬剤X は脳卒中を減らすか", "slug": W.CQ_SLUG,
                   "article_id": W.hid("art", W.CQ_SLUG), "dedupe_key": "cq:htn|drugx|placebo|stroke",
                   "entities": [{"entity_id": self.w.r["ent_htn"]["id"], "role": "subject"},
                                {"entity_id": self.w.r["ent_drugx"]["id"], "role": "primary"}]}
        self.outputs = {"S1": self.s1, "S5": W.cq_s5(),
                        "S6": {"missing": [], "undefined_terms": ["降圧薬"], "advice": []}}
        self.required = [self.w.cid(k) for k in ("concl", "kn1", "harm", "contra")]

    def tearDown(self):
        self._tmp.cleanup()

    # -- helpers --------------------------------------------------------------
    def ctx(self, runner, generation=1, outputs=None):
        services = Services(config=W.config(), data_dir=self.tmp, models=runner, ckg=self.w.store,
                            extra={"type_defs": {"cq": W.type_def("cq")}})
        return FakeCtx(self.w.job_dir, services, outputs or self.outputs, generation)

    def first_draft(self):
        runner = Runner(self.top_out, self.modules)
        s7_write.run(self.ctx(runner))
        return runner, DR.load(self.w.job_dir)

    def repair(self, runner, replacements, repairs, generation=2, outputs=None):
        runner.repair = {"replacements": replacements}
        util.atomic_write_json(self.w.job_dir / "stages" / "S9" / "output.json",
                               {"passed": False, "repairs": repairs, "_goto": "S7", "_repair": True})
        runner.calls.clear()
        out = s7_write.run(self.ctx(runner, generation, outputs))
        self.assertEqual(out["mode"], "repair")
        return DR.load(self.w.job_dir)

    def checks(self, body):
        article = next(DiffWriter(self.w.job_dir).iter("article"))
        view = self.w.view()
        rendered = render_article(article, body, view, W.config(), type_def=W.type_def("cq"))
        results = run_structure_checks(article, body, rendered, view, type_def=W.type_def("cq"),
                                       required_claim_ids=self.required)
        return {r["id"]: r for r in results}, rendered

    def assert_publishable_structure(self, body):
        self.assertEqual(DR.errors(body), [])
        results, rendered = self.checks(body)
        self.assertTrue(results["MC-6"]["passed"], results["MC-6"]["details"])
        self.assertEqual(SC.failed(list(results.values())), [])
        self.assertIn("index.html", SC._pages(rendered))

    def last_record(self, body):
        return body["meta"]["repair_kept_required"][-1]

    # -- tests ----------------------------------------------------------------
    def test_targeted_rewrite_that_loses_claims_gets_claim_text_blocks(self):
        """A targeted block rewrite drops harm + contra: new claim blocks, not the old block."""
        runner, before = self.first_draft()
        self.assertEqual(SC.failed(list(self.checks(before)[0].values())), [])
        old = before["top"]["summary"][2]
        rewritten = {"type": "prose", "text": "安全性については詳細ページで説明します。"}
        after = self.repair(runner, [{"page": "top", "slot": "summary", "block_index": 2, "blocks": [rewritten]}],
                            [{"target": {"page": "top", "slot": "summary", "block_index": 2}, "check_id": "MC-4",
                              "instruction": "説明ブロックを直す"}])
        top_ids = set(DR.claim_ids_in(after, "top"))
        self.assertTrue({self.w.cid("harm"), self.w.cid("contra")} <= top_ids)
        self.assertIn(rewritten, after["top"]["summary"])  # the repair's rewrite is kept
        self.assertNotIn(old, after["top"]["summary"])  # the rewritten block does not come back
        new = [b for b in after["top"]["summary"] if b.get("claim_ids") in ([self.w.cid("harm")], [self.w.cid("contra")])]
        self.assertEqual(sorted(b["text"] for b in new), sorted([self.w.r["clm_harm"]["text"],
                                                                 self.w.r["clm_contra"]["text"]]))
        rec = self.last_record(after)
        self.assertEqual(sorted(rec["lost_required"]), sorted([self.w.cid("harm"), self.w.cid("contra")]))
        self.assertEqual({x["how"] for x in rec["restored"]}, {"claim_text"})
        self.assertEqual({x["from"] for x in rec["restored"]}, {"top/summary[2]"})
        self.assertEqual(rec["not_restored"], [])
        self.assert_publishable_structure(after)

    def test_whole_slot_add_only_repair_restores_the_original_block(self):
        """MC-6 opened the whole slot (add, keep the rest); the writer dropped a block: put it back."""
        runner, before = self.first_draft()
        old = before["top"]["summary"][2]
        added = {"type": "claim", "text": "日本の推奨は薬剤X です。", "claim_ids": [self.w.cid("rec_jp")]}
        after = self.repair(runner, [{"page": "top", "slot": "summary", "block_index": None,
                                      "blocks": [before["top"]["summary"][0], added]}],
                            [{"target": {"page": "top", "slot": "summary", "block_index": None}, "check_id": "MC-6",
                              "instruction": "必須の claim を足す", "drop_claim_ids": []}])
        self.assertEqual(after["top"]["summary"][2], old)
        rec = self.last_record(after)
        self.assertEqual([x["how"] for x in rec["restored"]], ["original_block"])
        self.assertEqual(sorted(rec["restored"][0]["claim_ids"]), sorted([self.w.cid("harm"), self.w.cid("contra")]))
        self.assertEqual(rec["restored"][0]["to"], "top/summary[2]")
        self.assert_publishable_structure(after)

    def test_whole_slot_opened_by_a_defect_check_does_not_restore_the_old_block(self):
        """MC-7 opened the conclusion (a defect may be in any block): a new block, never the old one."""
        runner, before = self.first_draft()
        old = before["top"]["conclusion"][0]
        new_concl = {"type": "claim", "text": "薬剤X は脳卒中を減らします（相対リスク {{num:%s:numeric.value}}）。"
                     % self.w.cid("kn1"), "claim_ids": [self.w.cid("kn1")]}
        after = self.repair(runner, [{"page": "top", "slot": "conclusion", "block_index": None, "blocks": [new_concl]}],
                            [{"target": {"page": "top", "slot": "conclusion", "block_index": None}, "check_id": "MC-7",
                              "instruction": "言い過ぎを直す"}])
        self.assertNotIn(old, after["top"]["conclusion"])
        self.assertIn(new_concl, after["top"]["conclusion"])
        self.assertIn(self.w.cid("concl"), DR.claim_ids_in(after, "top"))
        rec = self.last_record(after)
        self.assertEqual([(x["how"], x["claim_ids"]) for x in rec["restored"]],
                         [("claim_text", [self.w.cid("concl")])])
        self.assert_publishable_structure(after)

    def test_drop_claim_ids_are_never_put_back(self):
        """D-59: kn1 is dropped by the gate; the conclusion lost with it comes back without kn1."""
        runner, before = self.first_draft()
        kn1 = self.w.cid("kn1")
        after = self.repair(runner, [], [{"target": {"page": "top", "slot": "key_numbers", "block_index": 0},
                                          "check_id": "MC-2", "instruction": "使わない claim", "drop_claim_ids": [kn1]}])
        top_ids = DR.claim_ids_in(after, "top")
        self.assertNotIn(kn1, top_ids)
        self.assertIn(self.w.cid("concl"), top_ids)
        rec = self.last_record(after)
        self.assertEqual(rec["excluded"], [kn1])
        self.assertNotIn(kn1, [c for x in rec["restored"] for c in x["claim_ids"]])
        for page, slot, i, block in DR.iter_blocks(after):
            self.assertNotIn(kn1, RK.block_claim_ids(block), f"{page}/{slot}[{i}]")
        self.assertIn(kn1, after["meta"]["excluded_claim_ids"])
        # MC-6 still names kn1 (the gate is unchanged): only kn1.
        results, _ = self.checks(after)
        self.assertEqual(results["MC-6"]["details"], [f"記事トップにない必須 claim {kn1}（key_number）"])

    def test_advice_only_round_restores(self):
        """S8 advice (no S9 repair), untargeted: the rewrite of the summary lost claims; put back."""
        runner, before = self.first_draft()
        old = before["top"]["summary"][2]
        runner.repair = {"replacements": [{"page": "top", "slot": "summary", "block_index": None,
                                           "blocks": [{"type": "prose", "text": "この記事は薬剤X の効果を短くまとめます。"}]}]}
        outputs = dict(self.outputs, S8={"advice": [{"text": "もう少し平易に"}]})
        runner.calls.clear()
        self.assertEqual(s7_write.run(self.ctx(runner, 2, outputs))["mode"], "repair")
        after = DR.load(self.w.job_dir)
        self.assertTrue(after["meta"]["advice_applied"])
        self.assertIn(old, after["top"]["summary"])
        rec = self.last_record(after)
        self.assertEqual([x["how"] for x in rec["restored"]], ["original_block"])
        self.assertIn(self.w.cid("rec_jp"), rec["lost_not_required"])  # recorded, not put back
        self.assertNotIn(self.w.cid("rec_jp"), DR.claim_ids_in(after, "top"))
        self.assert_publishable_structure(after)

    def test_targeted_advice_gets_claim_text(self):
        runner, before = self.first_draft()
        runner.repair = {"replacements": [{"page": "top", "slot": "summary", "block_index": 2, "blocks": [
            {"type": "claim", "text": "血管浮腫に注意します。", "claim_ids": [self.w.cid("harm")]}]}]}
        outputs = dict(self.outputs, S8={"advice": [{"target": {"page": "top", "slot": "summary", "block_index": 2},
                                                     "text": "文を分ける"}]})
        runner.calls.clear()
        s7_write.run(self.ctx(runner, 2, outputs))
        after = DR.load(self.w.job_dir)
        rec = self.last_record(after)
        self.assertEqual(rec["lost_required"], [self.w.cid("contra")])
        self.assertEqual([(x["how"], x["claim_ids"]) for x in rec["restored"]],
                         [("claim_text", [self.w.cid("contra")])])
        self.assertNotIn(before["top"]["summary"][2], after["top"]["summary"])
        self.assert_publishable_structure(after)

    def test_nothing_lost_records_an_empty_round(self):
        runner, before = self.first_draft()
        after = self.repair(runner, [{"page": "top", "slot": "caveats", "block_index": 0, "blocks": [
            {"type": "claim", "text": "長期の効果はまだ分かっていません。", "claim_ids": [self.w.cid("unc")]}]}],
                            [{"target": {"page": "top", "slot": "caveats", "block_index": 0}, "check_id": "MC-4",
                              "instruction": "直す"}])
        rec = self.last_record(after)
        self.assertEqual((rec["lost_required"], rec["restored"], rec["not_restored"]), ([], [], []))
        self.assertEqual(after["top"]["summary"], before["top"]["summary"])

    def test_key_number_put_back_in_key_numbers_with_its_absolute_fields(self):
        """kn1 lost from conclusion and key_numbers: a key_numbers block, numbers drawn by the renderer."""
        runner, before = self.first_draft()
        kn1 = self.w.cid("kn1")
        after = self.repair(runner, [
            {"page": "top", "slot": "key_numbers", "block_index": 0,
             "blocks": [{"type": "prose", "text": "主要試験の結果は次の節で扱います。"}]},
            {"page": "top", "slot": "conclusion", "block_index": 0,
             "blocks": [{"type": "claim", "text": "高血圧の成人では、薬剤X で脳卒中が減ります。",
                         "claim_ids": [self.w.cid("concl")]}]}],
            [{"target": {"page": "top", "slot": "key_numbers", "block_index": 0}, "check_id": "NP-1", "instruction": "x"},
             {"target": {"page": "top", "slot": "conclusion", "block_index": 0}, "check_id": "MC-7", "instruction": "y"}])
        rec = self.last_record(after)
        self.assertEqual([(x["how"], x["claim_ids"], x["from"]) for x in rec["restored"]],
                         [("claim_text", [kn1], "top/key_numbers[0]")])
        block = after["top"]["key_numbers"][0]
        self.assertEqual(block["claim_ids"], [kn1])
        results, rendered = self.checks(after)
        self.assertTrue(results["MC-6"]["passed"])
        self.assertTrue(results["R-7-7"]["passed"])
        top_html = SC._pages(rendered)["index.html"]
        self.assertIn(f'data-claim-id="{kn1}"', top_html)
        self.assert_publishable_structure(after)

    def test_candidate_failing_the_block_checks_is_not_inserted(self):
        """A claim whose own text cannot pass NP-1 and whose old block was the target: recorded only."""
        self.w.claim("harm2", "harm", ["h1"], [("drugx", "subject")], severe=True,
                     text="重大な副作用は154研究、7837人で報告された。")
        top = copy.deepcopy(self.top_out)
        top["top"]["summary"].append({"type": "claim", "text": "重大な副作用の報告があります。",
                                      "claim_ids": [self.w.cid("harm2")]})
        runner = Runner(top, self.modules)
        s7_write.run(self.ctx(runner))
        after = self.repair(runner, [{"page": "top", "slot": "summary", "block_index": 3,
                                      "blocks": [{"type": "prose", "text": "副作用は詳細ページで説明します。"}]}],
                            [{"target": {"page": "top", "slot": "summary", "block_index": 3}, "check_id": "MC-4",
                              "instruction": "直す"}])
        rec = self.last_record(after)
        self.assertEqual([x["claim_id"] for x in rec["not_restored"]], [self.w.cid("harm2")])
        self.assertIn("NP-1", rec["not_restored"][0]["reason"])
        self.assertNotIn(self.w.cid("harm2"), DR.claim_ids_in(after, "top"))
        self.assertEqual(DR.errors(after), [])

    def test_no_model_call_is_added(self):
        runner, _before = self.first_draft()
        self.repair(runner, [{"page": "top", "slot": "summary", "block_index": 2,
                              "blocks": [{"type": "prose", "text": "安全性は詳細ページで説明します。"}]}],
                    [{"target": {"page": "top", "slot": "summary", "block_index": 2}, "check_id": "MC-4",
                      "instruction": "直す"}])
        self.assertEqual(runner.prompts(), ["write_repair"])


class TextWithRefsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.w = W.cq_world(Path(self._tmp.name))

    def tearDown(self):
        self._tmp.cleanup()

    def test_payload_numbers_become_references_and_pass_the_block_checks(self):
        claim = dict(self.w.r["clm_kn1"], text="薬剤X で脳卒中の相対リスクは0.8（95% CI 0.7–0.91）、3年の追跡だった。")
        text = RK.text_with_refs(claim)
        cid = claim["id"]
        self.assertIn("{{num:%s:numeric.value}}" % cid, text)
        self.assertIn("{{num:%s:numeric.ci_low}}–{{num:%s:numeric.ci_high}}" % (cid, cid), text)
        self.assertIn("95% CI", text)  # not a payload value field: left as written
        self.assertIn("3年", text)
        # The stored kn1 has another text; R-7-11 accepts 95 and 3 from the snippet / follow-up.
        block = {"type": "claim", "text": text, "claim_ids": [cid]}
        self.assertEqual(RK.block_problems(block, "conclusion", self.w.view(), set()), [])

    def test_is_required_top_is_mc6s_rule(self):
        c = self.w.r
        self.assertTrue(RK.is_required_top(c["clm_concl"]))
        self.assertTrue(RK.is_required_top(c["clm_kn1"]))
        self.assertFalse(RK.is_required_top(c["clm_kn2"]))
        self.assertTrue(RK.is_required_top(c["clm_harm"]))
        self.assertTrue(RK.is_required_top(c["clm_contra"]))
        self.assertFalse(RK.is_required_top(c["clm_rec_jp"]))
        self.assertFalse(RK.is_required_top(dict(c["clm_concl"], status="superseded")))
        self.assertFalse(RK.is_required_top(None))


if __name__ == "__main__":
    unittest.main()
