"""D-67 (本人方針 2026-11-27): numbers favour source fidelity over readability.

* NP-1: numbers of different quantities in one sentence each carry their own
  label ("154研究、7837人のRCT" fails, "RCT 154件、参加者合計 7837人" passes); a
  composite value is not referenced as a whole; a converted value is written
  with its source wording. GATE_FIX B-1 (D-130) split it: NP-1 (structure part:
  composite reference, converted value, unlabelable key number) is a build check,
  repaired while the budget lasts and blocking after; NP-1T (text part: unlabelled
  numbers side by side) is repaired while the budget lasts and a residual after.
  GATE_FIX A-1 (D-127): dates (E1) and 「1子ごと」 (E2) are not separate quantities.
* Conversion of the source wording (「８割」→80%, Twenty-nine→29) is forbidden by
  the prompts and detected by the machine (MC-2 detail, S4 annotation).
* NP-2 / NP-3: participant-flow numbers of the evidence snippets (randomised,
  analysed, withdrew, 脱落 ...) that the article drops are detected — NP-2 is
  repaired while the budget lasts and kept as a residual after, NP-3 (not
  extracted) is recorded and given to the reviewer.
"""
import copy
import re
import tempfile
import unittest
from pathlib import Path


from harness import util
from harness.ckg.schema import validate_record
from harness.extract import s4_extract
from harness.gate import checks as C
from harness.gate import repair as R
from harness.gate import s9_gate
from harness.services import Services
from harness.write import draft as DR
from harness.write import numbers as NP
from harness.write import structure_checks as SC
from harness.write.render import render_article
from tests.fixtures_gate import world as W
from tests.fixtures_gate.fake_ctx import FakeCtx

JOB = "job_00000000000000ab"


class FakeCKG:
    def __init__(self, *records):
        self.r = {(rec["record_type"], rec["id"]): rec for rec in records}

    def get(self, record_type, rid):
        return self.r.get((record_type, rid))

    def iter(self, record_type):
        return [rec for (rt, _i), rec in sorted(self.r.items()) if rt == record_type]


def claim(cid, value, *, measure="対象研究数・参加者数", unit=None, evidence=("snp_0000000000000001",), **num):
    return {"id": cid, "record_type": "claim", "claim_type": "epidemiology", "text": "x", "status": "active",
            "evidence": list(evidence), "numeric": dict({"measure": measure, "value": value, "unit": unit}, **num)}


def snippet(sid, text):
    return {"id": sid, "record_type": "snippet", "text": text, "source_version_id": "sv_0000000000000001"}


C1 = "clm_00000000000000c1"
C2 = "clm_00000000000000c2"


class PresentationRuleTests(unittest.TestCase):
    def problems(self, text, ckg=None):
        return SC.presentation_problems(text, ckg)

    def test_unlabelled_quantities_in_one_sentence_are_detected(self):
        for text in ("154研究、7837人のRCTが含まれた。", "研究数と参加者数は 154、7837 だった。",
                     "参加者 120人、45% だった。", "有害事象は 12% vs 20% だった。"):
            with self.subTest(text=text):
                self.assertTrue(self.problems(text), text)

    def test_labelled_strict_presentation_passes(self):
        for text in ("RCT 154件、参加者合計 7837人が含まれた。", "介入群 12%、対照群 20% だった。",
                     "参加者 120人のうち 54人（45%）だった。", "脱落は 30人（6%）。", "DBS群 124例中 68例、BMT群 127例中 56例だった。",
                     "レボドパ量として1回200〜250 mg、1日3回。", "RR 0.80（95% CI 0.70–0.91）。",
                     "体制強化加算1・2が廃止された。", "追跡3年で 12% だった。"):
            with self.subTest(text=text):
                self.assertEqual(self.problems(text), [], text)

    def test_composite_reference_is_detected_and_value_parts_fix_it(self):
        ckg = FakeCKG(claim(C1, "154研究、7837人"))
        bad = self.problems("このレビューには {{num:%s:numeric.value}} が含まれた。" % C1, ckg)
        self.assertEqual(len(bad), 1)
        self.assertIn("1 つの値にラベルなしで混在", bad[0])
        good = ("このレビューには RCT {{num:%s:numeric.value_part.0}}件、参加者合計 "
                "{{num:%s:numeric.value_part.1}}人が含まれた。" % (C1, C1))
        self.assertEqual(self.problems(good, ckg), [])

    def test_two_claims_joined_without_labels_are_detected(self):
        ckg = FakeCKG(claim(C1, 154, unit="件"), claim(C2, 7837, unit="人"))
        bad = "{{num:%s:numeric.value}}件、{{num:%s:numeric.value}}人のRCT。" % (C1, C2)
        good = "RCT {{num:%s:numeric.value}}件、参加者合計 {{num:%s:numeric.value}}人。" % (C1, C2)
        self.assertTrue(self.problems(bad, ckg))
        self.assertEqual(self.problems(good, ckg), [])

    def test_value_and_its_ci_or_arm_events_total_are_one_quantity(self):
        ckg = FakeCKG(claim(C1, 0.8, measure="RR", ci_low=0.7, ci_high=0.91,
                            arms=[{"label": "A", "events": 50, "total": 1000}]))
        text = ("RR {{num:%s:numeric.value}}（{{num:%s:numeric.ci}}）、A群 {{num:%s:numeric.arms.0.events}}/"
                "{{num:%s:numeric.arms.0.total}}。" % (C1, C1, C1, C1))
        self.assertEqual(self.problems(text, ckg), [])

    def test_value_part_reference(self):
        c = claim(C1, "154研究、7837人")
        self.assertEqual(DR.resolve_path(c, "numeric.value_part.0"), ("154", "154"))
        self.assertEqual(DR.resolve_path(c, "numeric.value_part.1"), ("7837", "7837"))
        with self.assertRaises(DR.NumRefError):
            DR.resolve_path(c, "numeric.value_part.2")
        with self.assertRaises(DR.NumRefError):
            DR.resolve_path(claim(C1, 0.8), "numeric.value_part.0")

    def test_composite_parts_are_labelled_from_measure_or_arms(self):
        parts = NP.composite_parts({"value": "154研究、7837人", "measure": "対象研究数・参加者数"})
        self.assertEqual([p["label"] for p in parts], ["対象研究数", "参加者数"])
        arms = [{"label": "DBS群", "events": 68, "total": 124}, {"label": "BMT群", "events": 56, "total": 127}]
        parts = NP.composite_parts({"value": "68/124 vs 56/127", "measure": "有害事象を経験した患者数",
                                    "arms": arms})
        self.assertEqual([p["label"] for p in parts], ["DBS群", "BMT群"])
        self.assertIsNone(NP.composite_parts({"value": "154研究、7837人", "measure": "人数"}))
        self.assertTrue(NP.value_unlabelable({"numeric": {"value": "154研究、7837人", "measure": "人数"}}))


FIX_733 = Path(__file__).resolve().parent / "fixtures_gate_fix" / "np1_job733.json"


class GateFixExclusionTests(unittest.TestCase):
    """GATE_FIX A-1 (D-127): NP-1 exclusions E1 (dates) and E2 (per-unit 「1子ごと」), P1 and P2.

    Fixture: job_733bcc0c2c36e6c9, GATE_BLOCKED by 5 NP-1 details on pico/blocks[6], [7]
    (「6(1」「3(1」: the 1 of 「1子ごと」, the claim's own source wording) and [9] (「4年4」
    「4月2」「9月30」: one date written with ``value_part`` references), while blocks[10]
    wrote the same date directly and passed. Known divergence kept as is: a number written
    directly before 年/月/日 is not a quantity at all (``_TIME_AFTER``, "追跡3年で"), so
    "3年5人" written directly passes; E1 does not widen that to references.
    """

    @classmethod
    def setUpClass(cls):
        cls.fx = util.read_json(FIX_733)

    def ckg(self, *extra):
        return FakeCKG(*self.fx["claims"].values(), *extra)

    def problems(self, text, *extra):
        return SC.presentation_problems(text, self.ckg(*extra))

    def block(self, i):
        return self.fx["blocks"][str(i)]

    def test_the_job_blocks_pass_both_parts(self):
        body = {"top": {}, "modules": {"pico": {"blocks": [self.block(i) for i in (6, 7, 9, 10)]}}}
        np1, np1t = SC.number_presentation_results(body, self.ckg())
        self.assertEqual((np1["id"], np1t["id"]), ("NP-1", "NP-1T"))
        self.assertEqual(np1["details"], [])
        self.assertEqual(np1t["details"], [])
        self.assertEqual(len(self.fx["s9_np1_details"]), 5)   # what S9 reported before the fix

    def test_per_unit_one_child_passes(self):
        # E2: 「回数上限は{{num:value}}（1子ごと）」 (blocks[6], [7]) and the same with a value part
        cid = self.block(6)["claim_ids"][0]
        for text in (self.block(6)["text"], self.block(7)["text"],
                     "回数上限は{{num:%s:numeric.value_part.0}}回（1子ごと）です。" % cid,
                     "回数上限は6回（1子ごと）です。", "回数上限は通算6回まで（1子ごとに）です。",
                     "1周期あたり6回、1児につき3回。"):
            with self.subTest(text=text):
                self.assertEqual(self.problems(text), [], text)

    def test_per_unit_one_child_as_a_reference_reads_like_the_written_one(self):
        one, six = claim(C1, 1, measure="単位"), claim(C2, 6, measure="上限")
        ref = "{{num:%s:numeric.value}}子ごとに{{num:%s:numeric.value}}回まで。" % (C1, C2)
        self.assertEqual(self.problems(ref, one, six), [])
        self.assertEqual(self.problems("1子ごとに6回まで。"), [])

    def test_dates_pass_in_every_path(self):
        did = self.block(9)["claim_ids"][0]
        whole = "{{num:%s:numeric.value}}" % did
        for text in (self.block(9)["text"],                                   # value_part, 令和N年N月N日、終了は同年N月N日
                     "対象は、" + whole + "に43歳の誕生日を迎える人です。",          # the same date as a whole reference
                     self.block(10)["text"],                                  # written directly (blocks[10])
                     "期間の開始は令和4年4月2日、終了は同年9月30日です。"):
            with self.subTest(text=text):
                self.assertEqual(self.problems(text), [], text)
        self.assertFalse(NP.is_composite_unlabeled("令和４年４月２日〜同年９月30日"))
        self.assertFalse(NP.value_unlabelable(self.fx["claims"][did]))

    def test_real_mixtures_still_fail(self):
        mix = claim(C1, "3年5人", measure="期間・人数")
        cnt = claim(C2, "6回（3人）", measure="回数・人数")
        for text, extra in (("154研究、7837人のRCTが含まれた。", ()),
                            ("{{num:%s:numeric.value_part.0}}年{{num:%s:numeric.value_part.1}}人。" % (C1, C1), (mix,)),
                            ("期間と人数は{{num:%s:numeric.value}}。" % C1, (mix,)),
                            ("6回（3人）だった。", ()),
                            ("{{num:%s:numeric.value}}だった。" % C2, (cnt,))):
            with self.subTest(text=text):
                self.assertTrue(self.problems(text, *extra), text)
        self.assertEqual(NP.unlabeled_pairs("3年5人"), [("3", "年", "5")])
        self.assertTrue(NP.unlabeled_pairs("6回（3人）"))

    def test_another_unlabelled_pair_next_to_one_child_still_fails(self):
        cid = self.block(6)["claim_ids"][0]
        text = "回数上限は{{num:%s:numeric.value}}（1子ごと）で、154研究、7837人のRCTに基づきます。" % cid
        [p] = self.problems(text)
        self.assertIn("154研究、7837", p)
        self.assertEqual(len(self.problems("回数上限は6回（1子ごと）で、154研究、7837人のRCTに基づきます。")), 1)

    def test_p1_direct_and_reference_get_the_same_verdict(self):
        did, sid = self.block(9)["claim_ids"][0], self.block(6)["claim_ids"][0]
        comp = claim(C1, "154研究、7837人")
        cnt = claim(C2, "6回（3人）", measure="回数・人数")
        parts = ["{{num:%s:numeric.value_part.%d}}" % (did, i) for i in range(5)]
        pairs = (
            ("開始は令和4年4月2日、終了は同年9月30日です。",
             "開始は令和{}年{}月{}日、終了は同年{}月{}日です。".format(*parts)),
            ("期間は令和4年4月2日〜同年9月30日です。", "期間は{{num:%s:numeric.value}}です。" % did),
            ("回数上限は通算6回まで（1子ごと）です。", "回数上限は{{num:%s:numeric.value}}（1子ごと）です。" % sid),
            ("154研究、7837人が含まれた。", "{{num:%s:numeric.value}}が含まれた。" % C1),
            ("6回（3人）だった。", "{{num:%s:numeric.value}}だった。" % C2),
        )
        for direct, referenced in pairs:
            with self.subTest(direct=direct):
                self.assertEqual(bool(self.problems(direct)), bool(self.problems(referenced, comp, cnt)),
                                 (self.problems(direct), self.problems(referenced, comp, cnt)))

    def test_p2_the_recommended_forms_pass_np1(self):
        comp = claim(C1, "154研究、7837人")
        conv = claim(C2, 80, unit="%", source_expression="８割", conversion="割を%に換算")
        ckg = FakeCKG(comp, conv)
        for check_id in ("NP-1", "NP-1T"):
            examples = [e for e in re.findall(r"「([^」]*\{\{num:<id>[^」]*)」", R.INSTRUCTIONS[check_id])]
            self.assertTrue(examples, check_id)
            for example in examples:
                cid = C2 if "source_expression" in example else C1
                text = example.replace("<id>", cid) + "。"
                with self.subTest(check=check_id, text=text):
                    self.assertEqual(SC.presentation_problems(text, ckg), [])
                    self.assertEqual(SC._converted_refs(text, ckg), [])


class ConversionTests(unittest.TestCase):
    def test_wordings_are_read_for_detection(self):
        self.assertEqual(NP.convert("８割"), 80)
        self.assertEqual(NP.convert("8割5分"), 85)
        self.assertEqual(NP.convert("Twenty-nine"), 29)
        self.assertEqual(NP.convert("二十九人"), 29)
        self.assertIsNone(NP.convert("十分"))
        self.assertEqual(NP.find_conversion(29, ["Twenty-nine eligible trials"]),
                         ("Twenty-nine", "英語の数詞を数字に換算"))

    def test_mc2_explains_a_converted_value_and_keeps_failing_without_the_source_wording(self):
        texts = ["施設基準: 患者の８割以上が…"]
        c = claim(C1, 80, unit="%")
        self.assertFalse(C.claim_value_ok(c, "numeric.value", 80, texts))
        self.assertIn("換算は禁止", C.conversion_note(80, texts))
        self.assertIn("８割", C.conversion_note(80, texts).replace("8割", "８割"))

    def test_explicit_conversion_with_source_wording_passes_mc2_and_is_shown(self):
        texts = ["Twenty-nine eligible trials (5247 participants) were included."]
        c = claim(C1, 29, unit="件", source_expression="Twenty-nine", conversion="英語の数詞を数字に換算")
        self.assertTrue(C.claim_value_ok(c, "numeric.value", 29, texts))
        wrong = dict(c, numeric=dict(c["numeric"], value=30))
        self.assertFalse(C.claim_value_ok(wrong, "numeric.value", 30, texts))
        absent = dict(c, numeric=dict(c["numeric"], source_expression="Thirty"))
        self.assertFalse(C.claim_value_ok(absent, "numeric.value", 30, texts))

    def test_converted_value_written_without_source_wording_fails_np1(self):
        ckg = FakeCKG(claim(C1, 80, unit="%", source_expression="８割", conversion="割を%に換算"))
        bad = "{{num:" + C1 + ":numeric.value}}% 以上。"
        good = "{{num:" + C1 + ":numeric.source_expression}}以上（換算 {{num:" + C1 + ":numeric.value}}%）。"
        self.assertTrue(SC._converted_refs(bad, ckg))
        self.assertEqual(SC._converted_refs(good, ckg), [])

    def test_s4_annotates_a_silent_conversion_and_keeps_new_fields(self):
        num = s4_extract._numeric({"measure": "施設基準", "value": 80, "unit": "%", "arms": [],
                                   "stage": "analyzed", "source_expression": None, "conversion": None,
                                   "quantities": [{"label": "脱落", "value": 30, "unit": "人", "stage": "discontinued",
                                                   "analysis_set": None, "reason": "有害事象"}]})
        self.assertEqual(num["stage"], "analyzed")
        self.assertEqual(num["quantities"][0]["reason"], "有害事象")
        s4_extract.annotate_conversion(num, ["患者の８割以上"])
        self.assertEqual(NP.convert(num["source_expression"]), 80)
        self.assertIn("換算", num["conversion"])
        kept = {"measure": "x", "value": 80}
        s4_extract.annotate_conversion(kept, ["80% であった"])
        self.assertNotIn("source_expression", kept)

    def test_claim_schema_accepts_quantities_stage_and_source_wording(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        w = W.World(Path(tmp.name) / "data", Path(tmp.name) / "data" / "jobs" / JOB)
        rec = copy.deepcopy(w.r["clm_kn1"])
        rec["numeric"].update(stage="analyzed", source_expression=None, conversion=None,
                              quantities=[{"label": "割付", "value": 2000, "unit": "人", "stage": "randomized"},
                                          {"label": "脱落", "value": 30, "unit": "人", "stage": "discontinued",
                                           "reason": "有害事象"}])
        validate_record(rec, "claim")


class FlowTests(unittest.TestCase):
    SNIP = ("Of 500 patients randomized, 450 completed the study and 30 withdrew because of adverse events "
            "(OR 2.49, 95% CI 2.08 to 2.98).")

    def test_flow_numbers_are_counts_next_to_flow_words(self):
        found = {f["number"] for f in NP.flow_numbers(self.SNIP)}
        self.assertEqual(found, {"500", "450", "30"})
        self.assertEqual(NP.flow_numbers("We included 154 RCTs with a total of 7837 participants."), [])

    def world(self, shown_html, carrier_values):
        snp = snippet("snp_0000000000000001", self.SNIP)
        used = claim(C1, 500, measure="割付", unit="人")
        carrier = claim(C2, carrier_values, measure="脱落", unit="人")
        ckg = FakeCKG(snp, used, carrier)
        article = {"claim_usage": [{"claim_id": C1, "page": "top", "slot": "summary"}]}
        body = {"top": {"summary": [{"type": "claim", "claim_ids": [C1], "text": "x"}]}, "modules": {}}
        return article, body, {"pages": {"index.html": shown_html}}, ckg

    def test_total_only_article_is_detected_np2_when_a_claim_carries_the_dropouts(self):
        article, body, rendered, ckg = self.world("<p>割付 500人</p>", 30)
        np2, np3 = SC.check_flow_numbers(article, body, rendered, ckg)
        self.assertFalse(np2["passed"])
        self.assertTrue(any("30" in d and C2 in d for d in np2["details"]))
        self.assertTrue(any(" 450" in d for d in np3["details"]))  # nobody extracted "450 completed"
        statuses = {f["number"]: f["status"] for f in SC.flow_report(article, body, rendered, ckg)}
        self.assertEqual(statuses, {"500": "shown", "450": "not_extracted", "30": "available"})

    def test_all_flow_numbers_shown_passes(self):
        article, body, rendered, ckg = self.world("<p>割付 500人、完了 450人、脱落 30人</p>", 30)
        np2, np3 = SC.check_flow_numbers(article, body, rendered, ckg)
        self.assertTrue(np2["passed"])
        self.assertTrue(np3["passed"])


CONFIG = {"quality": {"gate_repair_limit": 2}}


def s9(checks, returns, defects=()):
    with tempfile.TemporaryDirectory() as d:
        ctx = FakeCtx(Path(d), Services(config=CONFIG, data_dir=Path(d)),
                      {"S8": {"article_id": "art_0000000000000001", "checks": list(checks),
                              "defects": list(defects), "advice": []},
                       "S9": {"article_id": "art_0000000000000001", "returns": returns}}, stage="S9")
        return s9_gate.run(ctx)


class GateClassTests(unittest.TestCase):
    NP1 = C.result("NP-1", ["top/summary[1]: claim clm_00000000000000c1 の値「154研究、7837人」は複数の量を 1 つの値に"
                            "ラベルなしで混在（numeric.value_part.<i> か quantities で量ごとにラベルを付ける）"])
    NP1T = C.result("NP-1T", ["top/summary[1]: 1 文に複数の量がラベルなしで並ぶ（「154、7837」）"])
    NP2 = C.result("NP-2", ["出典の途中経過の数値 30（withdrew）が記事にない。claim clm_00000000000000c2 を引いて書く"])
    NP3 = C.result("NP-3", ["出典の途中経過の数値 450 がどの claim にもない"])

    def test_classes(self):
        self.assertEqual(self.NP1["blocking"], "build")
        self.assertEqual(self.NP1T["blocking"], "repair")
        self.assertEqual(self.NP2["blocking"], "repair")
        self.assertEqual(self.NP3["blocking"], "advice")

    def test_np1_goes_to_repair_and_keeps_blocking_after_the_budget(self):
        out = s9([self.NP1], returns=0)
        self.assertEqual(out["_goto"], "S7")
        [rep] = [r for r in out["repairs"] if r["check_id"] == "NP-1"]
        self.assertEqual(rep["target"], {"page": "top", "slot": "summary", "block_index": 1})
        self.assertIn("ラベル", rep["instruction"])
        after = s9([self.NP1], returns=2)
        self.assertFalse(after["passed"])
        self.assertIn("NP-1", after["failed_checks"])

    def test_np2_is_repaired_within_the_budget_and_residual_after(self):
        out = s9([self.NP2, self.NP3], returns=0)
        self.assertEqual(out["_goto"], "S7")
        self.assertTrue(any(r["check_id"] == "NP-2" for r in out["repairs"]))
        after = s9([self.NP2, self.NP3], returns=2)
        self.assertTrue(after["passed"])
        self.assertNotIn("_goto", after)
        self.assertEqual([r["id"] for r in after["residual_checks"]], ["NP-2"])

    def test_review_presentation_defect_gets_the_rewrite_instruction(self):
        target = {"page": "top", "slot": "summary", "block_index": 1}
        amb = {"kind": "number", "target": target, "claim_ids": [],
               "description": "表現の曖昧さ: 7837 人が RCT の件数に含まれるように読める"}
        flow = dict(amb, description="途中経過の省略: 原文の脱落 30 人が記事にない")
        value = dict(amb, description="値の相違: 0.75 と書いているが原文は 0.80")
        self.assertIn("提示形式", R.repairs_for_defect(amb, {})[0]["instruction"])
        self.assertIn("途中経過", R.repairs_for_defect(flow, {})[0]["instruction"])
        self.assertTrue(R.repairs_for_defect(value, {})[0]["instruction"].startswith(R.INSTRUCTIONS["S8"]))
        # D-65 is unchanged: the gate decision never depends on this wording.
        self.assertEqual(R.defect_gate(amb), "G2")


class WorldTests(unittest.TestCase):
    """The synthetic gate world: a C-type composite value through checks, repair and rendering."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / "data"
        self.w = W.World(self.data, self.data / "jobs" / JOB)
        kn = copy.deepcopy(self.w.r["clm_kn1"])
        # Numbers of the RCT snippet ("50 of 1000 patients"), extracted as one composite value.
        kn.update(id=W.hid("clm", "pc"), decisive=False,
                  double_extraction={"status": "not_applicable", "second_value": None, "model": None, "note": None},
                  numeric={"measure": "脳卒中の人数・薬剤X群の人数", "value": "50人、1000人", "unit": "人、人",
                           "ci_low": None, "ci_high": None, "ci_level": None, "follow_up": None,
                           "population": None, "arms": []})
        self.w.add("clm_pc", kn)
        self.pc = kn["id"]

    def run_checks(self, text, *, key_number=False):
        body = self.w.body()
        block = {"type": "claim", "claim_ids": [self.pc], "text": text}
        body["top"]["summary"].append(block)
        if key_number:
            body["top"]["key_numbers"].append({"type": "claim", "claim_ids": [self.pc], "text": "人数"})
        article, body = self.w.assemble(body)
        results = C.run_checks(article, body, None, self.w.view(), self.w.cache, self.w.biblio,
                               self.w.job_record())
        return {r["id"]: r for r in results}, article, body

    def test_c_type_sentence_fails_np1_and_the_repair_targets_the_block(self):
        res, _a, body = self.run_checks("試験の人数は {{num:%s:numeric.value}} だった。" % self.pc)
        self.assertFalse(res["NP-1"]["passed"])
        self.assertTrue(res["MC-2"]["passed"], res["MC-2"]["details"])   # the numbers are the source's
        self.assertIn(res["NP-1"], C.blocking_failures(res.values()))
        reps = R.build_repairs([res["NP-1"]], [], body, self.w.view())
        self.assertEqual(reps[0]["target"], {"page": "top", "slot": "summary", "block_index": 4})

    def test_labelled_rewrite_passes_np1_and_mc2(self):
        res, _a, _b = self.run_checks("薬剤X 群では脳卒中 {{num:%s:numeric.value_part.0}}人、群の人数 "
                                      "{{num:%s:numeric.value_part.1}}人だった。" % (self.pc, self.pc))
        self.assertTrue(res["NP-1"]["passed"], res["NP-1"]["details"])
        self.assertTrue(res["NP-1T"]["passed"], res["NP-1T"]["details"])
        self.assertTrue(res["MC-2"]["passed"], res["MC-2"]["details"])

    def test_key_number_renders_each_quantity_with_its_label(self):
        text = "薬剤X 群では脳卒中 {{num:%s:numeric.value_part.0}}人、群の人数 {{num:%s:numeric.value_part.1}}人。"
        res, article, body = self.run_checks(text % (self.pc, self.pc), key_number=True)
        self.assertTrue(res["NP-1"]["passed"], res["NP-1"]["details"])
        rendered = render_article(article, body, self.w.view(), W.config(), type_def=W.type_def())
        top = rendered.pages["index.html"]
        self.assertIn("脳卒中の人数 ", top)
        self.assertIn('data-field="numeric.value_part.0"', top)
        self.assertIn('data-field="numeric.value_part.1"', top)
        self.assertNotIn("1000人 人、人", top)
        checks = C.run_checks(article, body, rendered, self.w.view(), self.w.cache, self.w.biblio,
                              self.w.job_record())
        mc2 = next(r for r in checks if r["id"] == "MC-2")
        self.assertTrue(mc2["passed"], mc2["details"])


class FigureTableTests(unittest.TestCase):
    """The effect chart's alternative table: text values keep their numbers, labelled (D-67)."""

    def kn(self, value, **num):
        c = claim(C1, value, **num)
        c.update(claim_type="key_number", double_extraction={"status": "not_applicable"})
        return c

    def test_composite_text_value_is_labelled_and_mc11_accepts_value_parts(self):
        from harness.figures import effect, check
        c = self.kn("154研究、7837人", unit="研究、参加者")
        fig = effect.effect_chart([c], title="t", entity_names={}, text_verified=lambda _c: True)
        self.assertIn("対象研究数 ", fig.table_html)
        self.assertIn('data-field="numeric.value_part.1"', fig.table_html)
        self.assertIn("（値に含む）", fig.table_html)
        self.assertEqual(check.check_figures(fig.table_html, {C1: c}), [])

    def test_unverified_or_unlabelable_text_values_stay_hidden(self):
        from harness.figures import effect
        verified = effect.effect_chart([self.kn("約4〜6割", unit="割合")], title="t", entity_names={},
                                       text_verified=lambda _c: True)
        self.assertIn("約4〜6割", verified.table_html.replace('<span data-claim-id="%s" data-field="numeric.value_part.0" '
                                                               'data-value="4">4</span>' % C1, "4")
                      .replace('<span data-claim-id="%s" data-field="numeric.value_part.1" '
                               'data-value="6">6</span>' % C1, "6"))
        hidden = effect.effect_chart([self.kn("適格試験29件、5247人")], title="t", entity_names={},
                                     text_verified=lambda _c: False)   # 29 was converted from "Twenty-nine"
        self.assertNotIn("value_part", hidden.table_html)
        ambiguous = effect.effect_chart([self.kn("154研究、7837人", measure="人数")], title="t", entity_names={},
                                        text_verified=lambda _c: True)
        self.assertNotIn("value_part", ambiguous.table_html)


class PromptRuleTests(unittest.TestCase):
    """The rules are written into the latest prompts (no silent conversion, labels, flow numbers)."""

    def latest(self, name):
        files = sorted(util.ROOT.glob(f"prompts/{name}.v*.md"), key=lambda p: int(p.stem.rsplit(".v", 1)[1]))
        return files[-1].read_text(encoding="utf-8")

    def test_writer_prompt(self):
        text = self.latest("write_article")
        for phrase in ("量ごとにラベルを付ける", "換算しない", "numeric.value_part", "source_expression",
                       "途中経過", "ITT"):
            self.assertIn(phrase, text)

    def test_extractor_prompt(self):
        text = self.latest("extract_claims")
        for phrase in ("換算しない", "８割", "Twenty-nine", "quantities", "stage", "reason", "総数だけに潰さず"):
            self.assertIn(phrase, text)

    def test_repair_and_review_prompts(self):
        self.assertIn("NP-1", self.latest("write_repair"))
        self.assertIn("NP-1T", self.latest("write_repair"))   # D-130: both parts are named
        self.assertIn("NP-2", self.latest("write_repair"))
        review = self.latest("review_write")
        for phrase in ("表現の曖昧さ:", "途中経過の省略:", "flow_numbers_not_shown", "換算"):
            self.assertIn(phrase, review)


if __name__ == "__main__":
    unittest.main()
