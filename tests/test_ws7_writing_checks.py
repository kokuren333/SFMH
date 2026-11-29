"""WS-7: writing checks WA-1..WA-4 (record only), ride-along repair hints, MC-4 identifiers.

The gate's decision (passed / blocked, returns, repairs, the return to S7) must be
the same with every WA failing, every WA passing and no WA at all (G-1).
"""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import util
from harness.gate import checks as C
from harness.gate import s9_gate
from harness.models.prompts import PromptStore
from harness.write import draft as DR
from harness.write import render as R
from harness.write import s7_write
from harness.write import structure_checks as SC
from harness.write import writing_checks as WC
from tests import test_write_s7 as T7
from tests.test_gate_stages import StageBase
from tests.fixtures_write import world as W

A = "clm_" + "a" * 16
B = "clm_" + "b" * 16
CLAIM_COPY = "ルミナタブは中等症以上の成人で年間の増悪を減らす。"


def body_of(**slots) -> dict:
    top = {s: [] for s in DR.TOP_SLOTS}
    for slot, blocks in slots.items():
        top[slot] = blocks
    return {"top": top, "modules": {}}


def prose(text):
    return {"type": "prose", "text": text}


def claim(text, *ids):
    return {"type": "claim", "text": text, "claim_ids": list(ids) or [A]}


# Every WA fails on this body.
BAD = body_of(
    conclusion=[claim("この薬は重い人で発作を少なくするとされています。")],
    summary=[claim("軽症の人では増悪を減らす効果は確かめられていません。"),
             claim(f"増悪の比は {{{{num:{A}:numeric.value}}}}、信頼区間は {{{{num:{A}:numeric.ci}}}} でした。"),
             claim(f"参加者 {{{{num:{A}:numeric.value_part.0}}}} 人、試験 {{{{num:{A}:numeric.value_part.1}}}} 件、"
                   f"期間 {{{{num:{B}:numeric.value}}}} 週でした。"),
             claim("肝障害が増えると報告されています。")],
    caveats=[claim("軽症の人では増悪を減らす効果は確かめられていません。"),
             claim("日本人での効果の大きさはまだ分からない。"),
             claim(CLAIM_COPY)],
)
# Negative control: every WA returns 0.
GOOD = body_of(
    conclusion=[claim("ルミナタブは中等症以上の成人で、増悪をおそらく減らします。")],
    summary=[prose("この記事は、ルミナタブが増悪を減らすかを見ます。"),
             claim(f"増悪の比は {{{{num:{A}:numeric.value}}}} でした。"),
             claim("重症とされる人に限って使われる薬で、日本でも承認されています。")],
    key_numbers=[claim("主要な結果")],  # a heading-like fragment: not mixed style
    caveats=[claim("日本人での効果の大きさは、まだ分かっていません。"), claim("長く使ったときの害はどうでしょうか。")],
)


def by_id(results):
    return {r["id"]: r for r in results}


class WritingCheckTests(unittest.TestCase):
    def test_every_check_fails_on_the_bad_body_and_is_record_only(self):
        res = by_id(WC.run(BAD, [CLAIM_COPY]))
        self.assertEqual(list(res), list(WC.CHECK_IDS))
        for r in res.values():
            self.assertFalse(r["passed"], r["id"])
            self.assertEqual(r["blocking"], "record")
            self.assertIsNone(r["gate"])
        self.assertEqual(res["WA-1"]["count"], 2)  # the same sentence in summary and caveats, both ways
        self.assertEqual(res["WA-2"]["counts"], {"2": 1, "3": 1, "4+": 0})
        self.assertEqual(res["WA-3"]["counts"], {"certainty": 1, "source": 1})
        self.assertEqual(res["WA-4"]["counts"]["own"], 1)
        self.assertEqual(res["WA-4"]["counts"]["copy"], 1)

    def test_negative_control_returns_zero(self):
        res = by_id(WC.run(GOOD, [CLAIM_COPY]))
        for r in res.values():
            self.assertTrue(r["passed"], (r["id"], r["details"]))
            self.assertEqual(r["count"], 0)
        # Fragments and questions are counted apart, never as mixed style.
        self.assertEqual(res["WA-4"]["counts"]["fragment"], 1)
        self.assertEqual(res["WA-4"]["counts"]["question"], 1)

    def test_wa1_matches_the_ws6_count_definition(self):
        # Same chapter: not a near duplicate. Short sentences (< 8 5-grams) are not compared.
        same = body_of(summary=[claim("軽症の人では効果は確かめられていません。"), claim("軽症の人では効果は確かめられていません。")])
        self.assertEqual(WC.run(same)[0]["count"], 0)
        short = body_of(summary=[claim("効果はありません。")], caveats=[claim("効果はありません。")])
        self.assertEqual(WC.run(short)[0]["count"], 0)
        g = WC.grams(f"比は {{{{num:{A}:numeric.value}}}} です。")
        self.assertIn("比は#です", g)  # number references become "#", whitespace removed
        # 50% boundary: |g∩h|/|g| >= 0.5.
        self.assertEqual(WC.overlap({"a", "b"}, {"a"}), 0.5)

    def test_wa3_only_sentence_final_and_types(self):
        self.assertEqual(WC.hedge_of("増悪を減らすと考えられます。"), ("certainty", "と考えられ"))
        self.assertEqual(WC.hedge_of("効果は小さいとみられています。"), ("certainty", "とみられ"))
        self.assertEqual(WC.hedge_of("差があると指摘されています（詳細ページ）。"), ("source", "と指摘され"))
        self.assertEqual(WC.hedge_of("効くといわれています。"), ("source", "といわれ"))
        self.assertIsNone(WC.hedge_of("重症とされる人では、増悪が減りました。"))  # not sentence-final
        self.assertIsNone(WC.hedge_of("増悪をおそらく減らします。"))
        self.assertIsNone(WC.hedge_of("差は見られませんでした。"))  # no と: not an attribution
        self.assertEqual(WC.LEVEL_PHRASES, ())

    def test_wa4_copy_and_own_are_split(self):
        rows = body_of(caveats=[claim(CLAIM_COPY), claim("効果の大きさはまだ分からない。")])
        wa4 = by_id(WC.run(rows, [CLAIM_COPY]))["WA-4"]
        kinds = {i["text"]: i["kind"] for i in wa4["items"]}
        self.assertEqual(kinds[CLAIM_COPY], "copy")
        self.assertEqual(kinds["効果の大きさはまだ分からない。"], "own")
        # Without the claim text the same sentence is the writer's own.
        self.assertEqual(by_id(WC.run(rows, []))["WA-4"]["counts"], dict(
            own=2, copy=0, noun=0, question=0, fragment=0))
        self.assertEqual(WC.ending_kind("主要な結果。"), "noun")
        self.assertEqual(WC.ending_kind("効くのでしょうか。"), "question")
        self.assertEqual(WC.ending_kind("減りました（参考）。"), "desu_masu")

    def test_hints_are_wa3_and_own_wa4_only(self):
        hints = WC.repair_hints(WC.run(BAD, [CLAIM_COPY]))
        self.assertEqual({h["check_id"] for h in hints}, {"WA-3", "WA-4"})
        texts = " ".join(h["instruction"] for h in hints)
        self.assertIn("日本人での効果の大きさはまだ分からない。", texts)
        self.assertNotIn(CLAIM_COPY, texts)  # copies are record only
        self.assertNotIn("確かめられていません", texts)  # WA-1 is record only
        self.assertNotIn("numeric.ci", texts)  # WA-2 is record only
        for h in hints:
            self.assertTrue(h["instruction"].startswith(WC.REPAIR_HINT))
            self.assertTrue(h["advisory"])
            self.assertNotIn("drop_claim_ids", h)
            self.assertIsInstance(h["target"]["block_index"], int)

    def test_record_class_is_outside_every_failure_list(self):
        results = [C.result(cid, ["x"]) for cid in WC.CHECK_IDS]
        self.assertEqual({r["blocking"] for r in results}, {"record"})
        self.assertEqual(C.blocking_failures(results), [])
        self.assertEqual(C.repair_only_failures(results), [])


class MC4IdentifierTests(unittest.TestCase):
    def mc4(self, text):
        return SC.check_unsourced_claims(body_of(summary=[prose(text)]), None)

    def test_identifier_numbers_are_not_quantities(self):
        for text in ("LUMEN-1 試験の結果は詳細ページで見ます。", "COVID-19 の流行のあとに行われた試験です。",
                     "HbA1c の変化を見た試験です。", "IL-6 を抑える薬です。", "GLP-1 受容体作動薬の一つです。",
                     "LUMEN‐2では軽症の人も対象でした。", "ＬＵＭＥＮ－１試験の参加者です。", "5-FU と併用しない薬です。",
                     "SARS-CoV-2 の感染の後を見た試験です。"):
            with self.subTest(text=text):
                self.assertTrue(self.mc4(text)["passed"], self.mc4(text)["details"])

    def test_real_quantities_are_still_detected(self):
        for text, num in (("試験は 12 件ありました。", "12"), ("脳卒中は 3 割減ります。", "3"), ("差は 0.5 でした。", "0.5"),
                          ("年に 2 回以上の増悪がある人です。", "2"), ("LUMEN-1 試験の 12 件の解析です。", "12"),
                          ("ABC-12 件の解析です。", "12"), ("WMD-2.52 の差でした。", "2.52"), ("HR-2 でした。", "2"),
                          ("12件の試験です。", "12")):
            with self.subTest(text=text):
                res = self.mc4(text)
                self.assertFalse(res["passed"])
                self.assertIn(num, res["details"][0])

    def test_mc4_stays_build_and_the_other_failures_stay(self):
        self.assertIn("MC-4", C.BUILD)
        self.assertFalse(self.mc4("LUMEN-1 試験を第一選択とすべきです。")["passed"])  # recommendation word
        self.assertFalse(self.mc4(f"値は {{{{num:{A}:numeric.value}}}} です。")["passed"])  # number reference


def all_fail(*_a, **_k):
    return WC.run(BAD, [CLAIM_COPY])


def all_pass(*_a, **_k):
    return WC.run(GOOD, [CLAIM_COPY])


def no_wa(*_a, **_k):
    return []


STRIP = ("writing_checks", "writing_hints")


class GateUnchangedTests(StageBase):
    """S9 with every WA failing / passing / absent: the same decision."""

    def s9_with(self, fake):
        with mock.patch.object(s9_gate.WC, "run_for", fake):
            return self.run_s9()

    def three(self, prepare):
        outs = {}
        for name, fake in (("fail", all_fail), ("pass", all_pass), ("none", no_wa)):
            prepare()
            outs[name] = self.s9_with(fake)
        stripped = {k: {kk: vv for kk, vv in v.items() if kk not in STRIP} for k, v in outs.items()}
        self.assertEqual(stripped["fail"], stripped["none"])
        self.assertEqual(stripped["pass"], stripped["none"])
        return outs

    def reset_s9(self, returns=0):
        path = self.job_dir / "stages" / "S9" / "output.json"
        if returns:
            util.atomic_write_json(path, {"article_id": self.article["id"], "returns": returns})
        elif path.exists():
            path.unlink()
        self.outputs.pop("S9", None)

    def test_clean_article_passes_and_never_goes_back(self):
        self.run_s8()
        outs = self.three(self.reset_s9)
        for out in outs.values():
            self.assertTrue(out["passed"])
            self.assertNotIn("_goto", out)
            self.assertNotIn("writing_hints", out)
        self.assertEqual(outs["fail"]["writing_checks"]["counts"], {"WA-1": 2, "WA-2": 2, "WA-3": 2, "WA-4": 2})

    def test_advice_return_is_unchanged_and_carries_hints(self):
        self.run_s8({"defects": [], "advice": [{"block_ref": "B1", "text": "短くする"}]})
        outs = self.three(self.reset_s9)
        for out in outs.values():
            self.assertEqual((out["passed"], out["_goto"], out["returns"], out["repairs"]), (True, "S7", 1, []))
        self.assertTrue(outs["fail"]["writing_hints"])
        self.assertNotIn("writing_hints", outs["pass"])

    def test_repair_round_is_unchanged_and_carries_hints(self):
        self.run_s8({"defects": [{"block_ref": "B0", "kind": "overstatement", "claim_ids": [],
                                  "description": "確実性より強い"}], "advice": []})
        outs = self.three(self.reset_s9)
        for out in outs.values():
            self.assertFalse(out["passed"])
            self.assertEqual((out["_goto"], out["returns"], out["repair_limit"]), ("S7", 1, 2))
        self.assertEqual(outs["fail"]["repairs"], outs["none"]["repairs"])
        self.assertTrue(all(h["check_id"] in ("WA-3", "WA-4") for h in outs["fail"]["writing_hints"]))

    def test_spent_budget_is_unchanged(self):
        self.run_s8({"defects": [{"block_ref": "B0", "kind": "overstatement", "claim_ids": [],
                                  "description": "確実性より強い"}], "advice": [{"block_ref": "", "text": "平易に"}]})
        outs = self.three(lambda: self.reset_s9(returns=2))
        for out in outs.values():  # residual review defect, no return left: passes, no hint
            self.assertTrue(out["passed"])
            self.assertNotIn("_goto", out)
            self.assertNotIn("writing_hints", out)
            self.assertEqual(out["returns"], 2)

    def test_build_failure_still_blocks_the_same_way(self):
        s8 = self.run_s8()
        s8["checks"].append(C.result("MC-4", ["top/summary[0]: 説明ブロックに数値 3"]))
        self.ctx("S8", self.services({})).finish(s8)
        outs = self.three(lambda: self.reset_s9(returns=2))
        for out in outs.values():
            self.assertFalse(out["passed"])
            self.assertEqual(out["build_blockers"], ["MC-4"])
            self.assertEqual(out["returns"], 3)  # the executor turns this into GATE_BLOCKED

    def test_real_draft_is_recorded_and_errors_do_not_change_the_gate(self):
        self.run_s8()
        out = self.run_s9()
        self.assertEqual(out["writing_checks"]["version"], WC.VERSION)
        self.assertEqual(set(out["writing_checks"]["counts"]), set(WC.CHECK_IDS))
        self.reset_s9()
        with mock.patch.object(s9_gate.WC, "run_for", side_effect=RuntimeError("boom")):
            broken = self.run_s9()
        self.assertIn("error", broken["writing_checks"])
        self.assertEqual({k: v for k, v in broken.items() if k not in STRIP},
                         {k: v for k, v in out.items() if k not in STRIP})


@mock.patch.object(R, "FIGURES_MODULE", "harness._no_such_figures_module")
class RideAlongTests(unittest.TestCase):
    """S7 passes hints only inside blocks the round rewrites anyway; no new repair call."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.w = W.cq_world(self.tmp)
        body = W.cq_body(self.w)
        self.top_out = {"top": body["top"], "technical_terms": body["technical_terms"]}
        self.modules = body["modules"]
        self.s1 = {"type": "cq", "title": "薬剤X は脳卒中を減らすか", "slug": W.CQ_SLUG,
                   "article_id": W.hid("art", W.CQ_SLUG), "dedupe_key": "cq:htn|drugx|placebo|stroke",
                   "entities": [{"entity_id": self.w.r["ent_htn"]["id"], "role": "subject"},
                                {"entity_id": self.w.r["ent_drugx"]["id"], "role": "primary"}]}
        self.outputs = {"S1": self.s1, "S5": W.cq_s5(), "S6": {"missing": [], "undefined_terms": [], "advice": []}}

    def ctx(self, runner, generation=1, outputs=None):
        from harness.services import Services
        services = Services(config=W.config(), data_dir=self.tmp, models=runner, ckg=self.w.store,
                            extra={"type_defs": {"cq": W.type_def("cq")}})
        return T7.FakeCtx(self.w.job_dir, services, outputs or self.outputs, generation)

    def hint(self, slot, index, text):
        return {"check_id": "WA-3", "advisory": True, "target": {"page": "top", "slot": slot, "block_index": index},
                "instruction": f"{WC.REPAIR_HINT}（WA-3 受け身の言い方で文を閉じた文: 「{text}」）"}

    def test_hints_ride_only_on_targeted_blocks(self):
        runner = T7.Runner(self.top_out, self.modules)
        s7_write.run(self.ctx(runner))
        before = DR.load(self.w.job_dir)
        new_block = {"type": "prose", "text": "以下で効果と安全性を説明します。"}
        runner.repair = {"replacements": [
            {"page": "top", "slot": "summary", "block_index": 0, "blocks": [new_block]},
            {"page": "top", "slot": "conclusion", "block_index": None, "blocks": [new_block]}]}
        repairs = [{"target": {"page": "top", "slot": "summary", "block_index": 0}, "check_id": "MC-4",
                    "instruction": "説明ブロックから数値を除く"}]
        hints = [self.hint("summary", 0, "要約の文とされています。"), self.hint("conclusion", 0, "結論の文とされています。")]
        util.atomic_write_json(self.w.job_dir / "stages" / "S9" / "output.json",
                               {"passed": False, "repairs": repairs, "writing_hints": hints,
                                "_goto": "S7", "_repair": True})
        runner.calls.clear()
        out = s7_write.run(self.ctx(runner, generation=2))
        self.assertEqual(out["mode"], "repair")
        self.assertEqual(runner.prompts(), ["write_repair"])  # one repair call, as without hints
        self.assertEqual(out["writing_hints_sent"], 1)
        text = runner.calls[0]["input_text"]
        self.assertIn("要約の文とされています。", text)
        self.assertIn("WA-3", text)
        self.assertNotIn("結論の文とされています。", text)  # its block is not rewritten this round
        after = DR.load(self.w.job_dir)
        self.assertEqual(after["top"]["conclusion"], before["top"]["conclusion"])  # not widened
        self.assertEqual(after["top"]["summary"][0], new_block)

    def test_without_hints_the_repair_input_is_unchanged(self):
        runner = T7.Runner(self.top_out, self.modules)
        s7_write.run(self.ctx(runner))
        runner.repair = {"replacements": []}
        repairs = [{"target": {"page": "top", "slot": "summary", "block_index": 0}, "check_id": "MC-4",
                    "instruction": "説明ブロックから数値を除く"}]
        util.atomic_write_json(self.w.job_dir / "stages" / "S9" / "output.json",
                               {"passed": False, "repairs": repairs, "_goto": "S7", "_repair": True})
        runner.calls.clear()
        out = s7_write.run(self.ctx(runner, generation=2))
        self.assertNotIn("writing_hints_sent", out)
        self.assertNotIn("WA-", runner.calls[0]["input_text"])
        self.assertEqual(s7_write._repairs_key(repairs + [], []), s7_write._repairs_key(repairs, []))

    def test_repair_prompt_names_the_ride_along_hint(self):
        text, version = PromptStore(util.ROOT / "prompts").render(
            "write_repair", input_text="{}", variables={"title": "t", "article_type": "cq", "writing_fragment": "-",
                                                         "writing_values": "-"})
        self.assertEqual(version, "write_repair.v4")
        task = text[text.index("# ④ "):]
        self.assertIn("`WA-3`・`WA-4`", task)
        self.assertIn("事実・数字・数値参照・必須の claim・留保は変えず、文末の言い方だけを直します", task)


if __name__ == "__main__":
    unittest.main()
