"""S6 / S8 / S9 stage behaviour (WP-M1-06): review inputs, independence, advice, repairs."""

import copy
import tempfile
import unittest
from pathlib import Path

from harness import util
from harness.errors import PermanentError
from harness.gate import repair as R
from harness.gate import s6_review, s8_review, s9_gate
from harness.models.fake import FakeModelRunner
from harness.models.prompts import PromptStore
from harness.services import ModelResult, Services
from tests.fixtures_gate import world as W
from tests.fixtures_gate.fake_ctx import FakeCtx

JOB = "job_00000000000000aa"
CLEAN = {"defects": [], "advice": []}


class StageBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data = Path(self._tmp.name) / "data"
        self.job_dir = self.data / "jobs" / JOB
        self.w = W.World(self.data, self.job_dir)
        self.config = W.config()
        self.article, self.body = self.w.assemble()
        self.w.save_article(self.article, self.body)
        self.outputs = {"S1": self.w.s1(), "S5": W.s5_table(), "S7": {"article_id": self.article["id"]}}

    def services(self, responses, config=None):
        self.models = FakeModelRunner(responses)
        return Services(config or self.config, self.data, models=self.models, biblio=self.w.biblio,
                        cache=self.w.cache, ckg=self.w.store)

    def ctx(self, stage, services):
        return FakeCtx(self.job_dir, services, self.outputs, stage=stage)

    def run_s8(self, review=CLEAN, config=None):
        ctx = self.ctx("S8", self.services({"review_write": [review]}, config))
        return ctx.finish(s8_review.run(ctx))

    def run_s9(self):
        ctx = self.ctx("S9", self.services({}))
        return ctx.finish(s9_gate.run(ctx))


class S8Tests(StageBase):
    def test_review_input_puts_claims_next_to_original_snippets(self):
        out = self.run_s8()
        call = self.models.calls[0]
        self.assertEqual((call["role"], call["prompt"], call["stage"]), ("review_write", "review_write", "S8"))
        text = call["input_text"]
        # Every claim block's claims and every one of their snippet originals are in the input (R-9-2).
        for snp_key in ("c1", "k1", "r1", "g1", "h1", "ci1", "u1", "s1"):
            self.assertIn(self.w.r[f"snp_{snp_key}"]["text"], text, snp_key)
        for claim_key in ("concl", "kn1", "harm", "contra"):
            self.assertIn(self.w.r[f"clm_{claim_key}"]["text"], text)
        self.assertIn('"original_text"', text)
        # The rendered prompt (template + delimited data) carries them too.
        rendered, version = PromptStore(util.ROOT / "prompts").render(
            "review_write", input_text=text, variables=call["variables"])
        self.assertEqual(version, "review_write.v6")  # D-70: G-2 の 3 made explicit (v5); WP-M2-12: v6
        self.assertIn("表現の曖昧さ:", rendered)  # D-65: number defects say value vs wording
        self.assertIn(self.w.r["snp_k1"]["text"], rendered)
        self.assertIn("根拠スニペットの原文", rendered)
        self.assertIn("<<<UNTRUSTED_DATA_BEGIN>>>", rendered)
        for item in ("サブグループの結果を全体結果として扱っていないか", "中間解析を最終結果として扱っていないか"):
            self.assertIn(item, rendered)
        # Output shape: checks stored for the completion condition "machine check output saved".
        self.assertEqual(out["checks_failed"], [])
        self.assertEqual(len([c for c in out["checks"] if c["id"].startswith("MC-")]), 16)
        saved = util.read_json(self.job_dir / "stages" / "S8" / "output.json")
        self.assertEqual(saved["checks"], out["checks"])

    def test_defects_and_advice_get_block_positions(self):
        review = {"defects": [{"block_ref": "B0", "kind": "overstatement", "claim_ids": [self.w.cid("concl")],
                               "description": "確実性は中なのに断定している"}],
                  "advice": [{"block_ref": "B1", "text": "もう少し短く"}, {"block_ref": "", "text": "全体に平易に"}]}
        out = self.run_s8(review)
        self.assertEqual(out["defects"][0]["target"], {"page": "top", "slot": "conclusion", "block_index": 0})
        self.assertEqual(out["advice"][0]["target"]["slot"], "summary")
        self.assertNotIn("target", out["advice"][1])
        s9 = self.run_s9()
        self.assertFalse(s9["passed"])
        self.assertIn("S8 査読の欠陥", s9["_reason"])
        self.assertTrue(any(r["check_id"] == "S8" and r["target"]["slot"] == "conclusion" for r in s9["repairs"]))

    def test_same_family_as_writer_is_refused(self):
        bad = copy.deepcopy(self.config)
        bad["models"]["roles"]["review_write"] = bad["models"]["roles"]["write"]
        with self.assertRaises(PermanentError):
            self.run_s8(config=bad)
        self.assertEqual(self.models.calls, [], "no model call may happen with a dependent reviewer")

    def test_answer_from_writer_family_is_refused(self):
        writer_family = self.config["models"]["families"][self.config["models"]["roles"]["write"]]["family"]
        result = ModelResult(CLEAN, "review_write", "x", writer_family, prompt_version="review_write.v1")
        with self.assertRaises(PermanentError):
            self.run_s8(review=result)

    def test_real_runner_rejects_dependent_review_config(self):
        from harness.config import ConfigError
        from harness.models.runner import ModelRunner
        bad = copy.deepcopy(self.config)
        bad["models"]["roles"]["review_write"] = bad["models"]["roles"]["write"]
        with self.assertRaises(ConfigError):
            ModelRunner(bad, self.data, adapters={})


class S9Tests(StageBase):
    def test_advice_goes_back_once_then_passes(self):
        self.run_s8({"defects": [], "advice": [{"block_ref": "B1", "text": "短くする"}]})
        first = self.run_s9()
        self.assertTrue(first["passed"])
        self.assertEqual((first["_goto"], first["_repair"], first["advice_returned"]), ("S7", True, True))
        self.assertEqual(first["repairs"], [])
        # Second pass (advice again, already returned once): no further return (R-9-10).
        self.run_s8({"defects": [], "advice": [{"block_ref": "B1", "text": "まだ長い"}]})
        second = self.run_s9()
        self.assertTrue(second["passed"])
        self.assertNotIn("_goto", second)
        self.assertEqual(second["advice_kept"][0]["text"], "まだ長い")

    def test_advice_return_skipped_when_no_return_left(self):
        util.atomic_write_json(self.job_dir / "stages" / "S9" / "output.json",
                               {"article_id": self.article["id"], "returns": 2})
        self.run_s8({"defects": [], "advice": [{"block_ref": "", "text": "平易に"}]})
        out = self.run_s9()
        self.assertTrue(out["passed"])
        self.assertNotIn("_goto", out)

    def test_advice_check_failure_does_not_stop(self):
        out = self.run_s8()
        out["checks"].append({"id": "X-advice", "passed": False, "blocking": "advice", "gate": None, "details": ["好み"]})
        self.ctx("S8", self.services({})).finish(out)
        s9 = self.run_s9()
        self.assertTrue(s9["passed"])
        self.assertNotIn("_goto", s9)

    def test_requires_s8(self):
        self.outputs.pop("S8", None)
        with self.assertRaises(PermanentError):
            s9_gate.run(self.ctx("S9", self.services({})))


class RepairTests(StageBase):
    def test_repairs_are_targeted_and_reason_names_gates(self):
        failures = [
            {"id": "MC-4", "passed": False, "blocking": "build", "gate": None,
             "details": ["top/summary[2]: claim ID のない主張ブロック"]},
            {"id": "MC-3", "passed": False, "blocking": "gate", "gate": "G1",
             "details": [f"スニペット {self.w.r['snp_h1']['id']}（claim {self.w.cid('harm')}）: 原文が存在しない"]},
            {"id": "MC-6", "passed": False, "blocking": "gate", "gate": "G3",
             "details": [f"記事トップにない必須 claim {self.w.cid('kn1')}（key_number）"]},
            {"id": "MC-12", "passed": False, "blocking": "build", "gate": None, "details": ["index.html: external"]},
        ]
        reps = R.build_repairs(failures, [], self.body, self.w.view())
        by = {}
        for r in reps:
            by.setdefault(r["check_id"], []).append(r)
            self.assertTrue(r["target"]["page"])
            self.assertIn(r["check_id"], r["instruction"])
        self.assertEqual(by["MC-4"][0]["target"], {"page": "top", "slot": "summary", "block_index": 2})
        self.assertEqual({r["target"]["slot"] for r in by["MC-3"]}, {"summary"})
        self.assertEqual(by["MC-3"][0]["drop_claim_ids"], [self.w.cid("harm")])
        self.assertEqual(by["MC-6"][0]["target"], {"page": "top", "slot": "key_numbers", "block_index": None})
        self.assertEqual(by["MC-6"][0]["drop_claim_ids"], [])
        reason = R.block_reason(failures, [])
        for text in ("G1 捏造引用", "G3 禁忌・重大な害の欠落", "ビルド不能", "MC-4", "top/summary[2]"):
            self.assertIn(text, reason)


class S6Tests(StageBase):
    def test_research_review_is_advisory_and_sees_snippets(self):
        review = {"missing": [{"item": "H2", "kind": "sufficiency", "description": "PMDA の安全性情報が未確認"}],
                  "undefined_terms": ["血管浮腫", " 血管浮腫 "], "advice": ["反証の探索範囲を記録する"]}
        ctx = self.ctx("S6", self.services({"review_research": [review]}))
        out = s6_review.run(ctx)
        call = self.models.calls[0]
        self.assertEqual((call["role"], call["prompt"], call["stage"]), ("review_research", "review_research", "S6"))
        for snp_key in ("k1", "h1", "ci1"):
            self.assertIn(self.w.r[f"snp_{snp_key}"]["text"], call["input_text"])
        self.assertIn('"table"', call["input_text"])
        self.assertIn('"pico"', call["input_text"])
        self.assertEqual(out["undefined_terms"], ["血管浮腫"])
        self.assertEqual(out["missing"][0]["item"], "H2")
        for key in ("_goto", "_block", "_repair"):
            self.assertNotIn(key, out)
        rendered, _v = PromptStore(util.ROOT / "prompts").render("review_research", input_text=call["input_text"],
                                                                 variables=call["variables"])
        self.assertIn(self.w.r["snp_k1"]["text"], rendered)

    def test_same_family_as_research_is_refused(self):
        bad = copy.deepcopy(self.config)
        bad["models"]["roles"]["review_research"] = bad["models"]["roles"]["extract"]
        ctx = self.ctx("S6", self.services({"review_research": [{}]}, bad))
        with self.assertRaises(PermanentError):
            s6_review.run(ctx)
        self.assertEqual(self.models.calls, [])


if __name__ == "__main__":
    unittest.main()
