"""GATE_FIX B-1 (D-130, replacing D-67's clause for this part): NP-1 is split in two.

* ``NP-1`` (structure part, ``BUILD``): a whole reference to a composite value that
  cannot be labelled, a converted value without its source wording, a key number
  whose value cannot be labelled. Repaired while the budget lasts, blocking after.
* ``NP-1T`` (text part, ``REPAIR_ONLY`` like NP-2): unlabelled numbers side by side
  in one sentence. Repaired while the budget lasts; after the budget it does not
  block and is kept as a residual with its place (page / slot / block index) and the
  offending sequence, for S9's record and the disclosure panel.
* MC-2, G1-G4, the D-65 / D-69 routing and the repair budget are unchanged.

B-2 (D-131): the R-7-7 note reads 「絶対値は、確認した原文の範囲に記載なし」.
"""
import copy
import tempfile
import unittest
from pathlib import Path

from harness.gate import checks as C
from harness.gate import repair as R
from harness.gate import s9_gate
from harness.services import Services
from harness.write import disclosure as D
from harness.write import structure_checks as SC
from tests.fixtures_gate import world as W
from tests.fixtures_gate.fake_ctx import FakeCtx

CONFIG = {"quality": {"gate_repair_limit": 2}}
JOB = "job_00000000000000ab"


def s9(checks, returns, defects=()):
    with tempfile.TemporaryDirectory() as d:
        ctx = FakeCtx(Path(d), Services(config=CONFIG, data_dir=Path(d)),
                      {"S8": {"article_id": "art_0000000000000001", "checks": list(checks),
                              "defects": list(defects), "advice": []},
                       "S9": {"article_id": "art_0000000000000001", "returns": returns}}, stage="S9")
        return s9_gate.run(ctx)


class SplitWorldTests(unittest.TestCase):
    """The synthetic gate world: the real checks produce the two parts, S9 routes them."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name) / "data"
        self.w = W.World(data, data / "jobs" / JOB)
        kn = copy.deepcopy(self.w.r["clm_kn1"])
        kn.update(id=W.hid("clm", "pc"), decisive=False,
                  double_extraction={"status": "not_applicable", "second_value": None, "model": None, "note": None},
                  numeric={"measure": "脳卒中の人数・薬剤X群の人数", "value": "50人、1000人", "unit": "人、人",
                           "ci_low": None, "ci_high": None, "ci_level": None, "follow_up": None,
                           "population": None, "arms": []})
        self.w.add("clm_pc", kn)
        self.pc = kn["id"]

    def checks(self, text):
        body = self.w.body()
        body["top"]["summary"].append({"type": "claim", "claim_ids": [self.pc], "text": text})
        self.index = len(body["top"]["summary"]) - 1
        article, body = self.w.assemble(body)
        results = C.run_checks(article, body, None, self.w.view(), self.w.cache, self.w.biblio, self.w.job_record())
        by_id = {r["id"]: r for r in results}
        return by_id, body

    # A text-part failure: two value parts joined only by 「人、」 (the numbers are the source's).
    TEXT_ONLY = "試験では {{num:%s:numeric.value_part.0}}人、{{num:%s:numeric.value_part.1}}人だった。"
    # A structure-part failure: the composite value referenced as a whole.
    STRUCTURE = "試験の人数は {{num:%s:numeric.value}} だった。"

    def test_the_real_checks_return_the_two_parts_with_their_classes(self):
        res, _b = self.checks(self.TEXT_ONLY % (self.pc, self.pc))
        self.assertTrue(res["NP-1"]["passed"], res["NP-1"]["details"])
        self.assertFalse(res["NP-1T"]["passed"])
        self.assertEqual(res["NP-1T"]["blocking"], "repair")
        self.assertTrue(res["MC-2"]["passed"], res["MC-2"]["details"])
        self.assertNotIn(res["NP-1T"], C.blocking_failures(res.values()))
        res, _b = self.checks(self.STRUCTURE % self.pc)
        self.assertFalse(res["NP-1"]["passed"])
        self.assertEqual(res["NP-1"]["blocking"], "build")
        self.assertTrue(res["NP-1T"]["passed"], res["NP-1T"]["details"])
        ids = [r for r in C.CHECK_ORDER if r in res]
        self.assertEqual(ids[ids.index("NP-1") + 1], "NP-1T")

    def test_text_part_is_repaired_within_the_budget(self):
        res, body = self.checks(self.TEXT_ONLY % (self.pc, self.pc))
        out = s9([res["NP-1T"], res["NP-1"], res["MC-2"]], returns=0)
        self.assertEqual(out["_goto"], "S7")
        self.assertIn("NP-1T", out["failed_checks"])
        [rep] = [r for r in out["repairs"] if r["check_id"] == "NP-1T"]
        self.assertEqual(rep["target"], {"page": "top", "slot": "summary", "block_index": self.index})
        self.assertTrue(rep["instruction"].startswith(R.INSTRUCTIONS["NP-1T"]))

    def test_text_part_alone_passes_after_the_budget_with_a_located_residual(self):
        res, _b = self.checks(self.TEXT_ONLY % (self.pc, self.pc))
        out = s9([res["NP-1T"], res["NP-1"], res["MC-2"]], returns=2)
        self.assertTrue(out["passed"])
        self.assertNotIn("_goto", out)
        [residual] = out["residual_checks"]
        self.assertEqual(residual["id"], "NP-1T")
        [item] = residual["items"]
        self.assertEqual((item["page"], item["slot"], item["block_index"]), ("top", "summary", self.index))
        self.assertEqual(item["location"], f"top/summary[{self.index}]")
        self.assertEqual(item["sequence"], "50人、1000")
        # the disclosure panel rows read the same record
        [row] = D.residual_view(out["residual_checks"])
        self.assertEqual(row["check_id"], "NP-1T")
        self.assertIn(f"top/summary[{self.index}]", row["text"])
        self.assertIn("「50人、1000」", row["text"])

    def test_structure_part_still_blocks_after_the_budget(self):
        res, _b = self.checks(self.STRUCTURE % self.pc)
        out = s9([res["NP-1"], res["NP-1T"], res["MC-2"]], returns=2)
        self.assertFalse(out["passed"])
        self.assertIn("NP-1", out["build_blockers"])
        self.assertIn("ビルド不能（NP-1）", out["_reason"])
        [rep] = [r for r in out["repairs"] if r["check_id"] == "NP-1"]
        self.assertTrue(rep["instruction"].startswith(R.INSTRUCTIONS["NP-1"]))


class ResidualPanelTests(unittest.TestCase):
    """S9's residual NP-1T → the article record (S10) → the rendered disclosure panel."""

    setUp = SplitWorldTests.setUp
    TEXT_ONLY = SplitWorldTests.TEXT_ONLY

    def flow(self, text):
        """S8 checks, S9 after the budget, S10's persistence, then a render from the diff records."""
        from harness.ckg import DiffWriter
        from harness.site import s10_build
        from harness.write.render import render_article
        body = self.w.body()
        body["top"]["summary"].append({"type": "claim", "claim_ids": [self.pc], "text": text})
        index = len(body["top"]["summary"]) - 1
        article, body = self.w.assemble(body)
        self.w.save_article(article, body)
        results = C.run_checks(article, body, None, self.w.view(), self.w.cache, self.w.biblio, self.w.job_record())
        s9_out = s9([r for r in results if r["id"] in ("NP-1", "NP-1T", "MC-2")], returns=2)
        self.assertTrue(s9_out["passed"])
        ctx = FakeCtx(self.w.job_dir, None, {"S7": {"article_id": article["id"]}, "S9": s9_out}, stage="S10")
        before = DiffWriter(self.w.job_dir).get("article", article["id"])
        changed = s10_build.keep_residuals(ctx, self.w.job_dir, article["id"])
        stored = DiffWriter(self.w.job_dir).get("article", article["id"])
        self.assertFalse(s10_build.keep_residuals(ctx, self.w.job_dir, article["id"]))   # idempotent
        top = render_article(stored, body, self.w.view(), W.config(), type_def=W.type_def()).pages["index.html"]
        plain = render_article(before, body, self.w.view(), W.config(), type_def=W.type_def()).pages["index.html"]
        return changed, stored, top, plain, index

    def test_a_residual_np1t_reaches_the_panel_with_its_place_and_sequence(self):
        changed, stored, top, plain, index = self.flow(self.TEXT_ONLY % (self.pc, self.pc))
        self.assertTrue(changed)
        [kept] = stored["disclosure"][D.RESIDUALS_KEY]
        self.assertEqual(kept["id"], "NP-1T")
        self.assertEqual(D.disclosure_errors(stored["disclosure"]), [])   # MC-14's shape check
        panel = top[top.index('data-panel="disclosure"'):]
        self.assertIn('data-disclosure="residuals"', panel)
        self.assertIn(D.RESIDUALS_TITLE, panel)
        self.assertIn(f'<li data-residual="NP-1T">量のラベルのない数字の並び: top/summary[{index}]「50人、1000」</li>',
                      panel)
        self.assertNotIn('data-disclosure="residuals"', plain)

    def test_without_a_residual_the_article_and_the_panel_are_unchanged(self):
        labelled = ("薬剤X 群では脳卒中 {{num:%s:numeric.value_part.0}}人、群の人数 "
                    "{{num:%s:numeric.value_part.1}}人だった。")
        changed, stored, top, plain, _i = self.flow(labelled % (self.pc, self.pc))
        self.assertFalse(changed)
        self.assertNotIn(D.RESIDUALS_KEY, stored["disclosure"])
        self.assertEqual(top, plain)
        self.assertNotIn('data-disclosure="residuals"', top)

    def test_a_cleared_residual_is_removed(self):
        article = {"disclosure": {"a": {}, D.RESIDUALS_KEY: [{"id": "NP-1T", "details": ["x"], "items": []}]}}
        self.assertNotIn(D.RESIDUALS_KEY, D.with_residuals(article, [])["disclosure"])
        self.assertEqual(D.with_residuals({"disclosure": {"a": {}}}, None), {"disclosure": {"a": {}}})


class SplitRoutingTests(unittest.TestCase):
    NP1T = C.result("NP-1T", ["pico/blocks[9]: 1 文に複数の量がラベルなしで並ぶ（「4年4」。量ごとにラベルを付ける）"])
    NP2 = C.result("NP-2", ["出典の途中経過の数値 30（withdrew: 「30 withdrew」snp_0000000000000001）が記事にない。"
                            "claim clm_00000000000000c2 を引いて段階のラベルつきで書く"])
    MC2 = C.result("MC-2", ["index.html clm_00000000000000c1 numeric.value: claim の値 0.75 が根拠スニペットの原文にない"])

    def test_mc2_failure_still_blocks_after_the_budget(self):
        out = s9([self.MC2, self.NP1T], returns=2)
        self.assertFalse(out["passed"])
        self.assertEqual(out["failed_gates"], ["G2"])
        self.assertEqual(out["failed_checks"], ["MC-2"])     # NP-1T is not a blocker
        self.assertEqual([r["id"] for r in out["residual_checks"]], ["NP-1T"])

    def test_residuals_of_np1t_and_np2_share_one_record(self):
        out = s9([self.NP1T, self.NP2], returns=2)
        self.assertTrue(out["passed"])
        self.assertEqual([r["id"] for r in out["residual_checks"]], ["NP-1T", "NP-2"])
        rows = D.residual_view(out["residual_checks"])
        self.assertEqual([(r["location"], r["sequence"]) for r in rows],
                         [("pico/blocks[9]", "4年4"), ("", "30 withdrew")])
        self.assertEqual(rows[0]["text"], "量のラベルのない数字の並び: pico/blocks[9]「4年4」")
        # rows are derived from the details when an older record has no items
        legacy = [{"id": r["id"], "details": r["details"]} for r in out["residual_checks"]]
        self.assertEqual(D.residual_view(legacy), rows)

    def test_the_two_instructions(self):
        self.assertIn("value_part", R.INSTRUCTIONS["NP-1"])
        self.assertIn("原文の表記", R.INSTRUCTIONS["NP-1"])
        self.assertIn("量ごとにラベルを付ける", R.INSTRUCTIONS["NP-1T"])


class AbsoluteNoteWordingTests(unittest.TestCase):
    """B-2 (D-131): the R-7-7 message and repair instruction carry the new note."""

    def test_wording(self):
        note = "確認した原文の範囲に記載なし"
        self.assertIn(note, R.INSTRUCTIONS["R-7-7"])
        self.assertNotIn("原典に記載なし", R.INSTRUCTIONS["R-7-7"])
        cid = "clm_00000000000000c1"
        rel = {"id": cid, "record_type": "claim", "claim_type": "key_number", "status": "active",
               "numeric": {"measure": "OR", "value": 3.9, "arms": []}}

        class CKG:
            def get(self, rt, rid):
                return rel if (rt, rid) == ("claim", cid) else None

        body = {"top": {"key_numbers": [{"type": "claim", "claim_ids": [cid], "text": "x"}]}, "modules": {}}
        [detail] = SC.check_key_numbers(body, CKG())["details"]
        self.assertIn(f"「{note}」が必要", detail)
        body["top"]["key_numbers"][0]["absolute_unavailable"] = True   # the decision is unchanged
        self.assertTrue(SC.check_key_numbers(body, CKG())["passed"])


if __name__ == "__main__":
    unittest.main()
