"""COND1_FIX3 P4 (D-97): NP-1 does not block the source wording written as NP-1 asks.

job_23fe41049c9e0e7c labelled each quantity of a dose with references
(``numeric.quantities.<i>.value``) and wrote the source wording next to them
("原文の表記: {{num:<cid>:numeric.source_expression}}" = 「1回150mg（75mgカプセルを
2カプセル）を1日2回」). NP-1 read the numbers inside that wording as an unlabelled
mix, and paired the last number of a bracketed source wording with the next
enumeration mark ("80 歳）、③" → "80)、3"). The six NP-1 details of the job were all
of these forms.

Boundary (both sides tested here):
* isolated (not paired with the outside): a bracket holding the marker 「原文の表記」
  or a source-wording reference of a claim the sentence labels, and a bracket whose text is a verbatim part of
  the source wording of a claim that the sentence both labels and shows in its
  source wording;
* opaque (its own numbers not paired): the source wording inside such a bracket,
  when the sentence labels the same claim with other references; written directly,
  only when it equals the claim's source wording;
* unchanged: a source wording outside a bracket or with no labelled companion, a
  composite reference that is not the source wording, every pair outside the
  bracket, and the conversion rule (``_converted_refs``).
"""
import unittest

from harness.write import structure_checks as SC
from tests.fixtures_cond1fix3 import FixtureView, load

D = "clm_00000000000000d1"   # dabigatran dose, as in the job
K = "clm_00000000000000d2"   # composite value (not a source wording)
R1, R2, R3 = "clm_00000000000000e1", "clm_00000000000000e2", "clm_00000000000000e3"
R4 = "clm_00000000000000e4"   # a source wording with no label before its number
SRC = "1回150mg（75mgカプセルを2カプセル）を1日2回"


def claim(cid, numeric):
    return {"id": cid, "record_type": "claim", "status": "active", "claim_type": "harm", "text": "x",
            "evidence": [], "numeric": numeric}


class CKG:
    def __init__(self):
        self.r = {
            D: claim(D, {"measure": "通常用量", "value": 150, "unit": "mg/回", "source_expression": SRC,
                         "quantities": [{"label": "1回量", "value": 150, "unit": "mg"},
                                        {"label": "回数", "value": 2, "unit": "回/日"},
                                        {"label": "75mgカプセル数", "value": 2, "unit": "カプセル"}]}),
            K: claim(K, {"measure": "対象研究数・参加者数", "value": "154研究、7837人"}),
            R1: claim(R1, {"value": "≧ 1.5", "source_expression": "血清 Cr ≧ 1.5 mg/dL"}),
            R2: claim(R2, {"value": "≧ 80", "source_expression": "年齢≧ 80 歳"}),
            R3: claim(R3, {"value": "≦ 60", "source_expression": "体重≦ 60 kg"}),
            R4: claim(R4, {"value": "80", "source_expression": "80 歳以上"}),
        }

    def get(self, rt, rid):
        return self.r.get(rid) if rt == "claim" else None


def ref(cid, path):
    return "{{num:%s:%s}}" % (cid, path)


Q0, Q1, Q2 = (ref(D, f"numeric.quantities.{i}.value") for i in range(3))
S = ref(D, "numeric.source_expression")


class SourceWordingTests(unittest.TestCase):
    def problems(self, text):
        return SC.presentation_problems(text, CKG())

    def test_the_forms_of_the_job_pass(self):
        for text in (
                # top/japan_box[1]
                f"ダビガトランの通常用量は、成人で1回量{Q0}mgを1日{Q1}回です（75mgカプセルを{Q2}カプセル、原文の表記: {S}）。",
                # japan/blocks[14]
                f"通常、1回量{Q0}mgを1日{Q1}回（75mgカプセルを{Q2}カプセル）経口投与します（原文の表記: {S}）。",
                # pico/blocks[11]
                f"通常、1回量{Q0}mgを1日{Q1}回経口投与します（原文の表記: {S}）。",
                # japan/blocks[22], pico/blocks[15]
                "次の3項目のうち2つ以上に該当する場合に減量します。①腎機能（原文の表記: "
                + ref(R1, "numeric.source_expression") + "）、②年齢（原文の表記: " + ref(R2, "numeric.source_expression")
                + "）、③体重（原文の表記: " + ref(R3, "numeric.source_expression") + "）。",
                # the source wording written directly, equal to the claim's
                f"通常、1回量{Q0}mgを1日{Q1}回経口投与します（原文の表記: {SRC}）。",
                f"1回量{Q0}mgを1日{Q1}回です（{S}）。"):
            with self.subTest(text=text):
                self.assertEqual(self.problems(text), [], text)

    def test_source_wording_as_the_only_presentation_still_fails(self):
        for text in (f"通常用量は{S}です。", f"通常用量（原文の表記: {S}）です。", f"通常用量は（{S}）です。"):
            with self.subTest(text=text):
                self.assertTrue(any("複数の量を 1 つの値に" in p for p in self.problems(text)), text)

    def test_composite_reference_that_is_not_the_source_wording_still_fails(self):
        text = f"対象は（原文の表記: {ref(K, 'numeric.value')}）でした。"
        self.assertTrue(any("複数の量を 1 つの値に" in p for p in self.problems(text)))
        text = f"1回量{Q0}mgを1日{Q1}回です（原文の表記: {ref(K, 'numeric.value')}）。"
        self.assertTrue(any("複数の量を 1 つの値に" in p for p in self.problems(text)))

    def test_mixing_outside_the_bracket_still_fails(self):
        cases = (f"1日{Q1}回、{Q2}カプセル（原文の表記: {S}）を飲みます。",          # 回、2カプセル
                 f"{Q0}mg（原文の表記: {S}）、{Q1}回を飲みます。",                    # mg、2回 across the bracket
                 f"{Q0}mg、{Q1}回（75mgカプセルを{Q2}カプセル）経口投与します（原文の表記: {S}）。",
                 "154研究、7837人のRCTが含まれた（原文の表記: " + ref(R1, "numeric.source_expression") + "）。",
                 # an unmarked source wording of a claim the sentence does not label is not isolated
                 # (GATE_FIX D-127: a wording with no label before its number, since the text of a
                 # referenced value is now read as the page shows it -- 「年齢≧ 80 歳」 labels its 80)
                 "154研究（" + ref(R4, "numeric.source_expression") + "）のRCTが含まれた。")
        for text in cases:
            with self.subTest(text=text):
                self.assertTrue(any("ラベルなしで並ぶ" in p for p in self.problems(text)), (text, self.problems(text)))

    def test_writing_that_is_not_the_source_wording_is_judged_as_before(self):
        # directly written, not equal to the claim's source wording: its numbers are paired
        text = f"1回量{Q0}mgを1日{Q1}回です（原文の表記: 1回150mg（75mgカプセルを3カプセル）を1日2回）。"
        self.assertTrue(self.problems(text))
        # a bracket that is not a part of the source wording
        text = f"1回量{Q0}mgを1日{Q1}回（75mgを{Q2}個）経口投与します（原文の表記: {S}）。"
        self.assertTrue(any("2回(75" in p for p in self.problems(text)), self.problems(text))
        # a part of the source wording, but the sentence does not show the source wording
        text = f"1回量{Q0}mgを1日{Q1}回（75mgカプセルを{Q2}カプセル）経口投与します。"
        self.assertTrue(any("2回(75" in p for p in self.problems(text)), self.problems(text))

    def test_earlier_np1_forms_are_unchanged(self):
        for text in ("154研究、7837人のRCTが含まれた。", "参加者 120人、45% だった。", "有害事象は 12% vs 20% だった。"):
            self.assertTrue(SC.presentation_problems(text, None), text)
        for text in ("参加者 120人のうち 54人（45%）だった。", "脱落は 30人（6%）。", "RR 0.80（95% CI 0.70–0.91）。",
                     "レボドパ量として1回200〜250 mg、1日3回。", "体制強化加算1・2が廃止された。"):
            self.assertEqual(SC.presentation_problems(text, None), [], text)

    def test_conversion_rule(self):
        # D-97 did not touch _converted_refs; it then asked for the wording next to every value of a
        # claim with a source wording, even one not converted (R2: "≧ 80" in "年齢≧ 80 歳").
        # GATE_BOUNDARY D-112 (owner's approval 2026-11-30): only a converted value needs it
        # (NP.value_converted; the converted cases are in test_number_presentation and test_gate_boundary).
        self.assertEqual(SC._converted_refs(f"値は {ref(R2, 'numeric.value')} です。", CKG()), [])
        self.assertEqual(SC._converted_refs(f"値は {ref(R2, 'numeric.value')}（{ref(R2, 'numeric.source_expression')}）。",
                                            CKG()), [])
        converted = CKG()
        converted.r[R2] = claim(R2, {"value": 80, "source_expression": "年齢八十歳", "conversion": "漢数字を算用数字に換算"})
        self.assertTrue(SC._converted_refs(f"値は {ref(R2, 'numeric.value')} です。", converted))


class Job23feReplayTests(unittest.TestCase):
    def setUp(self):
        self.fx = load()
        self.view = FixtureView(self.fx["records"])
        self.body = self.fx["body"]

    def test_recorded_np1_details_were_the_source_wording(self):
        rec = self.fx["s9"]["recorded"]["NP-1"]
        self.assertEqual(len(rec), 6)
        self.assertIn("NP-1", self.fx["s9"]["build_blockers"])
        self.assertTrue(all("clm_23e96f755cd3d76d" in d or "2回(75" in d or "80)、3" in d for d in rec), rec)

    def test_np1_passes_on_the_job_draft(self):
        self.assertEqual(SC.check_number_presentation(self.body, self.view)["details"], [])

    def test_a_mix_added_outside_the_source_wording_is_still_caught(self):
        block = self.body["top"]["japan_box"][1]
        block["text"] = block["text"].replace("mgを1日", "mg、")
        details = SC.check_number_presentation(self.body, self.view)["details"]
        self.assertEqual(len(details), 1, details)
        self.assertTrue(details[0].startswith("top/japan_box[1]: 1 文に複数の量がラベルなしで並ぶ（「150mg、2」"), details)

    def test_the_source_wording_alone_is_still_caught(self):
        target = next(b for page, slot, i, b in SC.DR.iter_blocks(self.body)
                      if f"{page}/{slot}[{i}]" == "pico/blocks[11]")
        target["text"] = "ダビガトランの通常用量は{{num:clm_23e96f755cd3d76d:numeric.source_expression}}です。"
        details = SC.check_number_presentation(self.body, self.view)["details"]
        self.assertEqual(len(details), 1, details)
        self.assertIn("pico/blocks[11]: claim clm_23e96f755cd3d76d の値", details[0])


if __name__ == "__main__":
    unittest.main()
