"""WP-M2-12: quality of the S8 review findings and empty review replies.

- Defects whose own description says there is no error move to ``advice``; the
  original stays in S8's record (``review_findings``). ``number`` defects are only
  marked, so S9's D-65/D-69 judgement is the same with and without the
  post-processing.
- Duplicate defects (same block, kind, claims and wording) are merged.
- An empty reply is retried once; a second empty reply is a TransientError (the
  existing content-independent failure path), and nothing is memoized.
"""

import copy
import tempfile
import unittest
from pathlib import Path

from harness import util
from harness.errors import TransientError
from harness.gate import s8_review, s9_gate
from harness.models.fake import FakeModelRunner
from harness.services import ModelResult, Services
from tests.fixtures_gate import world as W
from tests.fixtures_gate.fake_ctx import FakeCtx

JOB = "job_00000000000000aa"
CLEAN = {"defects": [], "advice": []}


def result(output, tokens):
    return ModelResult(copy.deepcopy(output), "review_write", "fake-review_write", "fake",
                       output_tokens=tokens, prompt_version="review_write.v6")


class MemoCtx(FakeCtx):
    """FakeCtx with a persistent memo (like the executor: a raising fn stores nothing)."""

    def __init__(self, *args, store=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.store = store if store is not None else {}

    def memo(self, key, fn):
        self.memo_keys.append(key)
        if key not in self.store:
            self.store[key] = fn()
        return self.store[key]


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data = Path(self._tmp.name) / "data"
        self.job_dir = self.data / "jobs" / JOB
        self.w = W.World(self.data, self.job_dir)
        self.config = W.config()
        self.limit = self.config["quality"]["gate_repair_limit"]
        self.article, self.body = self.w.assemble()
        self.w.save_article(self.article, self.body)
        self.outputs = {"S1": self.w.s1(), "S5": W.s5_table(), "S7": {"article_id": self.article["id"]}}

    def services(self, responses):
        self.models = FakeModelRunner(responses)
        return Services(self.config, self.data, models=self.models, biblio=self.w.biblio,
                        cache=self.w.cache, ckg=self.w.store)

    def run_s8(self, *replies, ctx_cls=FakeCtx, **ctx_kwargs):
        ctx = ctx_cls(self.job_dir, self.services({"review_write": list(replies)}), self.outputs,
                      stage="S8", **ctx_kwargs)
        return ctx.finish(s8_review.run(ctx))

    def run_s9(self, s8=None, returns=None):
        if s8 is not None:
            util.atomic_write_json(self.job_dir / "stages" / "S8" / "output.json", s8)
            self.outputs["S8"] = s8
        util.atomic_write_json(self.job_dir / "stages" / "S9" / "output.json",
                               {"article_id": self.article["id"],
                                "returns": self.limit if returns is None else returns})
        self.outputs.pop("S9", None)
        return s9_gate.run(FakeCtx(self.job_dir, self.services({}), self.outputs, stage="S9"))


class SelfNegationTests(Base):
    def defect(self, kind="mismatch", description="", block_ref="B0", claim=("concl",)):
        return {"block_ref": block_ref, "kind": kind, "claim_ids": [self.w.cid(c) for c in claim],
                "description": description}

    def test_self_denying_defect_moves_to_advice_and_is_recorded(self):
        denied = self.defect(description="本文「歩行が改善する」は原文 snp_c1「歩行が改善した」と一致しており、誤りはない。")
        real = self.defect(kind="overstatement", description="原文は「可能性がある」なのに本文は断定している")
        out = self.run_s8({"defects": [denied, real], "advice": [{"block_ref": "B1", "text": "短く"}]})
        self.assertEqual([d["kind"] for d in out["defects"]], ["overstatement"])
        moved = [a for a in out["advice"] if a.get("demoted_from")]
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0]["text"], denied["description"])
        self.assertEqual(moved[0]["target"], {"page": "top", "slot": "conclusion", "block_index": 0})
        rec = out["review_findings"]
        self.assertEqual(len(rec["raw_defects"]), 2)  # nothing is deleted
        self.assertEqual(rec["demoted"][0]["description"], denied["description"])
        self.assertEqual(rec["demoted"][0]["reason"], "self_negating")
        self.assertEqual(rec["counts"]["demoted_to_advice"], 1)
        self.assertEqual(rec["counts"]["raw_by_kind"], {"mismatch": 1, "overstatement": 1})
        self.assertEqual(rec["counts"]["defects_by_kind"], {"overstatement": 1})
        self.assertEqual((rec["counts"]["raw_advice"], rec["counts"]["advice"]), (1, 2))
        # The saved S8 output keeps the record too.
        saved = util.read_json(self.job_dir / "stages" / "S8" / "output.json")
        self.assertEqual(saved["review_findings"], rec)

    def test_phrases(self):
        for text in ("数値は一致。", "客観的誤りに該当しません。", "問題はない", "原文と食い違いはない。",
                     "原文にもありません。客観的誤りに該当しません。", "記載は原文どおりで正確である"):
            self.assertIsNotNone(s8_review.self_negation(text), text)
        for text in ("原文と一致しない", "数値は一致しているが、単位が抜けている", "原文は0.80で本文は0.75と異なる",
                     "原文に記載がない", "一致しているように見えるが、しかし群が違う", "対象集団を広げすぎて言い過ぎ",
                     "根拠がない主張"):
            self.assertIsNone(s8_review.self_negation(text), text)

    def test_duplicates_are_merged(self):
        d = self.defect(kind="overstatement", description="原文は「可能性」なのに断定している")
        dup = dict(d, description="原文は「可能性」なのに 断定している。")  # same after normalization
        other_block = dict(d, block_ref="B1")
        out = self.run_s8({"defects": [d, dup, other_block], "advice": []})
        self.assertEqual(len(out["defects"]), 2)
        self.assertEqual(out["defects"][0]["merged_count"], 2)
        rec = out["review_findings"]
        self.assertEqual((rec["counts"]["raw_defects"], rec["counts"]["merged"], rec["counts"]["defects"]), (3, 1, 2))
        self.assertEqual(rec["merged"][0]["description"], dup["description"])


class NumberJudgementUnchangedTests(Base):
    """D-65/D-69: S9 judges the same number findings with or without the post-processing."""

    def number(self, claim_key, block_ref, description):
        return {"block_ref": block_ref, "kind": "number", "claim_ids": [self.w.cid(claim_key)],
                "description": description}

    def fabricate(self):
        rec = copy.deepcopy(self.w.r["clm_kn1"])
        rec["numeric"]["value"] = 0.75
        rec["double_extraction"]["second_value"] = {"value": 0.75}
        self.w.replace("clm_kn1", rec)

    def judge_both(self, defects):
        s8 = self.run_s8({"defects": defects, "advice": []})
        processed = self.run_s9()
        raw = copy.deepcopy(s8)
        raw["defects"] = [dict(d) for d in s8["review_findings"]["raw_defects"]]
        unprocessed = self.run_s9(raw)
        return s8, processed, unprocessed

    def summary(self, s9):
        return (s9["passed"], s9.get("_goto"), s9.get("failed_gates"), s9.get("defects"),
                sorted((r.get("number_check") or {}).get("status", r["kind"])
                       for r in s9.get("residual_review_defects") or []))

    def test_self_denying_number_defects_stay_defects_with_the_same_judgement(self):
        cases = {
            "verified": [self.number("kn1", "B5", "表示値は原文と一致している。誤りはない。")],
            "no_numeric": [self.number("unc", "B7", "原文にもありません。客観的誤りに該当しません。")],
            "unidentified": [self.number("defn", "B5", "数値は一致。問題はない。")],
        }
        expected_pass = {"verified": True, "no_numeric": True, "unidentified": False}
        for name, defects in cases.items():
            with self.subTest(name):
                s8, processed, unprocessed = self.judge_both(defects)
                self.assertEqual(len(s8["defects"]), 1)
                self.assertTrue(s8["defects"][0]["self_negating"])
                self.assertEqual(s8["review_findings"]["counts"]["number_self_negating_kept"], 1)
                self.assertEqual(self.summary(processed), self.summary(unprocessed))
                self.assertEqual(processed["passed"], expected_pass[name])

    def test_fabricated_number_still_blocks(self):
        self.fabricate()
        _s8, processed, unprocessed = self.judge_both(
            [self.number("kn1", "B5", "数値は一致している。")])
        self.assertFalse(processed["passed"])
        self.assertIn("MC-2", processed["failed_checks"])
        self.assertEqual(self.summary(processed), self.summary(unprocessed))

    def test_duplicate_number_defects_judge_the_same(self):
        d = self.number("defn", "B5", "値の相違: 原文は 0.80")
        s8, processed, unprocessed = self.judge_both([d, copy.deepcopy(d)])
        self.assertEqual(len(s8["defects"]), 1)
        self.assertEqual((processed["passed"], processed["failed_gates"]),
                         (unprocessed["passed"], unprocessed["failed_gates"]))
        self.assertFalse(processed["passed"])

    def test_mismatch_self_denial_while_budget_remains_does_not_send_a_repair(self):
        # Only the record and the repair input change: a self-denying mismatch is advice.
        s8 = self.run_s8({"defects": [{"block_ref": "B0", "kind": "mismatch", "claim_ids": [],
                                       "description": "原文と一致している"}], "advice": []})
        out = self.run_s9(returns=0)
        self.assertEqual(s8["defects"], [])
        self.assertTrue(out["passed"])
        self.assertEqual(out["repairs"], [])


class EmptyReplyTests(Base):
    WITH_DEFECT = {"defects": [{"block_ref": "B0", "kind": "overstatement", "claim_ids": [],
                                "description": "原文は「可能性」なのに断定している"}], "advice": []}

    def test_is_empty_review(self):
        cfg = self.config
        self.assertEqual(s8_review.is_empty_review(None), "not_an_object")
        self.assertEqual(s8_review.is_empty_review({"defects": []}), "missing_advice")
        self.assertEqual(s8_review.is_empty_review({"defects": None, "advice": []}), "missing_defects")
        self.assertEqual(s8_review.is_empty_review(CLEAN, 19, cfg), "no_findings_with_19_output_tokens")
        self.assertIsNone(s8_review.is_empty_review(CLEAN, 4000, cfg))  # a reasoned clean review
        self.assertIsNone(s8_review.is_empty_review(CLEAN, 0, cfg))     # unknown count: structure only
        self.assertIsNone(s8_review.is_empty_review(self.WITH_DEFECT, 19, cfg))
        override = dict(cfg, review={"empty_reply_max_output_tokens": 10})
        self.assertIsNone(s8_review.is_empty_review(CLEAN, 19, override))

    def test_empty_reply_is_retried_once_and_the_second_answer_is_used(self):
        out = self.run_s8(result(CLEAN, 19), result(self.WITH_DEFECT, 3000))
        self.assertEqual(len(self.models.calls), 2)
        self.assertEqual(len(out["defects"]), 1)
        retry = out["review"]["empty_reply_retry"]
        self.assertEqual((retry["first_reason"], retry["first_output_tokens"]),
                         ("no_findings_with_19_output_tokens", 19))
        self.assertEqual(out["review"]["output_tokens"], 3000)

    def test_two_empty_replies_are_a_transient_failure_and_nothing_is_memoized(self):
        store = {}
        with self.assertRaises(TransientError):
            self.run_s8(result(CLEAN, 19), result(CLEAN, 12), ctx_cls=MemoCtx, store=store)
        self.assertEqual(len(self.models.calls), 2)
        self.assertEqual(store, {})
        self.assertFalse((self.job_dir / "stages" / "S8" / "output.json").exists())

    def test_clean_reasoned_review_is_not_retried(self):
        out = self.run_s8(result(CLEAN, 4200))
        self.assertEqual(len(self.models.calls), 1)
        self.assertEqual(out["defects"], [])
        self.assertNotIn("empty_reply_retry", out["review"])

    def test_empty_reply_memoized_before_the_change_is_asked_again(self):
        store = {}
        first = self.run_s8(result(self.WITH_DEFECT, 3000), ctx_cls=MemoCtx, store=store)
        [key] = list(store)
        store[key] = dict(store[key], output=copy.deepcopy(CLEAN), output_tokens=19)  # a stale empty memo
        out = self.run_s8(result(self.WITH_DEFECT, 3100), ctx_cls=MemoCtx, store=store)
        self.assertIn(key + "_empty_retry", store)
        self.assertEqual(len(out["defects"]), len(first["defects"]))

    def test_publish_rewritten_uses_the_same_judgement(self):
        # The tool's --review path calls s8_review.run, so the retry and the judgement are shared.
        import importlib.util
        spec = importlib.util.spec_from_file_location("publish_rewritten_m2_12",
                                                      util.ROOT / "tools" / "publish_rewritten.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertIs(mod.s8_review.run, s8_review.run)
        self.assertIs(mod.s8_review.is_empty_review, s8_review.is_empty_review)


class PromptV6Tests(unittest.TestCase):
    def test_v6_keeps_v5_and_adds_the_finding_rules(self):
        prompts = util.ROOT / "prompts"
        v5 = (prompts / "review_write.v5.md").read_text(encoding="utf-8").replace("\r\n", "\n").split("\n")
        v6 = (prompts / "review_write.v6.md").read_text(encoding="utf-8").replace("\r\n", "\n").split("\n")
        added = "省略を `advice` で指摘するのは、記事トップの問い（記事の題名の問い）に答えるのに要る事項が落ちている場合に限ります。問いに要らない細部の省略は指摘しないでください。"
        changed = [line for line in v5 if line not in v6]
        self.assertEqual(len(changed), 1)
        self.assertTrue(changed[0].startswith("- **省略は誤りではない**"))
        self.assertIn(changed[0].replace("場合は `advice` にしてください。", "場合は `advice` にしてください。" + added), v6)
        new = [line for line in v6 if line not in v5]
        self.assertEqual(len(new), 3)
        self.assertTrue(any(line.startswith("- **食い違いを並べて示せるものだけを `defects` にする**") for line in new))
        self.assertTrue(any(line.startswith("- **同じ指摘は 1 件にまとめる**") for line in new))
        # WS-6 order of the fragments is kept (① → ② → ③ → ④).
        text = "\n".join(v6)
        heads = [text.index(h) for h in ("# ① 事実の観点と分類", "# ② 書き方の観点", "# ③ この記事に渡す値", "# ④ 課題")]
        self.assertEqual(heads, sorted(heads))
        for var in ("{{writing_fragment}}", "{{writing_values}}", "{{input_text}}"):
            self.assertEqual(text.count(var), 1)


if __name__ == "__main__":
    unittest.main()
