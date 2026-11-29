"""COND1_FIX3 P3 (D-96): R-7-11 and MC-4 share the identifier rule for the numbers of names.

job_23fe41049c9e0e7c was blocked by R-7-11 (MC-2) on "48" of the trial name
"ENGAGE AF-TIMI 48" in a conclusion sentence: R-7-11 did not pass through the
WS-7 identifier rule (MC-4 only), and that rule knew only "letters-hyphen-integer".

Boundary (both sides tested here):
* a name: capital parts joined by a hyphen, one space, an integer ("AF-TIMI 48",
  "DECLARE-TIMI 58", "ENGAGE AF-TIMI 48"); the short form "TIMI 48" only when the
  draft or the evidence of its claims writes it as the tail of such a name;
* a quantity (kept, still checked): a single capital word + integer without that
  attestation ("TIMI 48", "INR 2", "BMI 30"), a decimal or grouped number, a unit or a
  comparison / range after the number, names with a measure / score / laboratory
  label or a one-letter part ("HR 0.79", "n 48", "PT-INR 2", "HAS-BLED 3", "LDL-C 100").
"""
import unittest

from harness.write import structure_checks as SC
from tests.fixtures_cond1fix3 import FixtureView, load

A = "clm_00000000000000a1"
SNP = "snp_00000000000000a1"


class View:
    def __init__(self, snippet_text="Edoxaban was compared with warfarin.", value=1.24):
        self.r = {("claim", A): {"id": A, "record_type": "claim", "status": "active", "claim_type": "key_number",
                                 "text": "大消化管出血の HR は 1.24 だった。", "evidence": [SNP],
                                 "numeric": {"measure": "HR", "value": value, "ci_low": 0.98, "ci_high": 1.58}},
                  ("snippet", SNP): {"id": SNP, "record_type": "snippet", "text": snippet_text}}

    def get(self, rt, rid):
        return self.r.get((rt, rid))


def body(*blocks):
    return {"top": {"summary": list(blocks)}, "modules": {}}


def claim_block(text):
    return {"type": "claim", "claim_ids": [A], "text": text}


def prose(text):
    return {"type": "prose", "text": text}


class R711TrialNameTests(unittest.TestCase):
    def r711(self, *texts, view=None):
        return SC.check_direct_numbers(body(*[claim_block(t) for t in texts]), view or View())

    def mc4(self, *texts, view=None):
        return SC.check_unsourced_claims(body(*[prose(t) for t in texts]), view or View())

    def test_spaced_trial_names_are_not_quantities(self):
        for text in ("感度分析（RE-LYとENGAGE AF-TIMI 48の低用量群を除いた解析）でした。",
                     "AF-TIMI 48 試験の結果です。", "DECLARE-TIMI 58 では心不全入院が減りました。",
                     "ＥＮＧＡＧＥ　ＡＦ－ＴＩＭＩ　４８の結果です。", "（ENGAGE AF-TIMI 48）の結果です。"):
            with self.subTest(text=text):
                res = self.r711(text)
                self.assertTrue(res["passed"], res["details"])
                res = self.mc4(text)
                self.assertTrue(res["passed"], res["details"])

    def test_short_form_needs_the_full_name_in_the_draft_or_evidence(self):
        # attested by another block of the same draft
        res = self.r711("ENGAGE AF-TIMI 48 は第Xa因子阻害薬の試験です。", "TIMI 48 の低用量群を除きました。")
        self.assertTrue(res["passed"], res["details"])
        # attested by the evidence snippet of a cited claim
        view = View(snippet_text="edoxaban 60mg once daily (ENGAGE AF-TIMI 48).")
        res = self.r711("TIMI 48 の低用量群を除きました。", view=view)
        self.assertTrue(res["passed"], res["details"])
        # MC-4 shares the attestation (prose numbers through the same rule)
        res = SC.check_unsourced_claims(body(claim_block("ENGAGE AF-TIMI 48 の結果です。"),
                                             prose("TIMI 48 の低用量群は除きました。")), View())
        self.assertTrue(res["passed"], res["details"])

    def test_short_form_without_attestation_stays_a_quantity(self):
        for checker in (self.r711, self.mc4):
            with self.subTest(checker=checker.__name__):
                res = checker("TIMI 48 の低用量群を除きました。")
                self.assertFalse(res["passed"])
                self.assertIn("48", res["details"][0])
        # an attested name does not cover another number of the same word ("TIMI 3" flow grade)
        res = self.r711("ENGAGE AF-TIMI 48 の結果です。", "TIMI 3 の血流でした。")
        self.assertEqual(len(res["details"]), 1)
        self.assertIn("数値 3 ", res["details"][0])

    def test_quantities_after_a_capital_word_are_still_checked(self):
        cases = (("HR 0.79 でした。", "0.79"), ("n 48 でした。", "48"), ("48 例でした。", "48"), ("48% でした。", "48"),
                 ("48 mg でした。", "48"), ("CHADS2 スコア 2 の人です。", "2"), ("INR 2 を目標にします。", "2"),
                 ("BMI 30 の人です。", "30"), ("PT-INR 2〜3 を目標にします。", "2"), ("HAS-BLED 3以上の人です。", "3"),
                 ("HAS-BLED 3 の人です。", "3"), ("LDL-C 100 の人です。", "100"), ("NIHSS 4 の人です。", "4"),
                 ("ECOG PS 2 の人です。", "2"), ("AF-TIMI 48 例でした。", "48"), ("AF-TIMI 48% でした。", "48"),
                 ("AF-TIMI 4.8 でした。", "4.8"), ("AF-TIMI 1,048 でした。", "1048"), ("AF-TIMI 48〜50 でした。", "48"),
                 ("AF-TIMI 48 mg でした。", "48"), ("CK-MB 25 でした。", "25"), ("HAM-D 20 でした。", "20"))
        for text, num in cases:
            with self.subTest(text=text):
                for checker in (self.r711, self.mc4):
                    res = checker(text)
                    self.assertFalse(res["passed"], (checker.__name__, text))
                    self.assertTrue(any(f" {num} " in d or f"{num}," in d or d.endswith(num) for d in res["details"]),
                                    (checker.__name__, res["details"]))

    def test_r711_still_accepts_claim_values_and_rejects_others(self):
        self.assertTrue(self.r711("大消化管出血の HR は 1.24 でした。")["passed"])
        res = self.r711("大消化管出血の HR は 1.42 でした。")
        self.assertFalse(res["passed"])
        self.assertIn("1.42", res["details"][0])
        # the hyphen identifiers of WS-7 now hold for R-7-11 too; their units still keep a quantity
        self.assertTrue(self.r711("LUMEN-1 試験と COVID-19 の後の解析です。")["passed"])
        self.assertFalse(self.r711("ABC-12 件の解析です。")["passed"])

    def test_mc4_ws7_cases_are_unchanged(self):
        for text in ("LUMEN-1 試験の結果は詳細ページで見ます。", "COVID-19 の流行のあとに行われた試験です。",
                     "IL-6 を抑える薬です。", "5-FU と併用しない薬です。", "SARS-CoV-2 の感染の後を見た試験です。"):
            self.assertTrue(self.mc4(text)["passed"], text)
        for text in ("試験は 12 件ありました。", "LUMEN-1 試験の 12 件の解析です。", "WMD-2.52 の差でした。", "HR-2 でした。"):
            self.assertFalse(self.mc4(text)["passed"], text)

    def test_strip_and_names_helpers(self):
        self.assertEqual(SC.strip_identifier_numbers("ENGAGE AF-TIMI 48の"), "ENGAGE AF-TIMI #の")
        self.assertEqual(SC.strip_identifier_numbers("TIMI 48の"), "TIMI 48の")
        self.assertEqual(SC.strip_identifier_numbers("TIMI 48の", {"TIMI 48"}), "TIMI #の")
        self.assertEqual(SC.spaced_names(["ENGAGE AF-TIMI 48 trial", "PT-INR 2", "AF-TIMI 48 例"]),
                         frozenset({"AF-TIMI 48", "TIMI 48"}))


class Job23feReplayTests(unittest.TestCase):
    """The draft S9 blocked: the R-7-11 detail on "48" is gone, nothing else changes."""

    def setUp(self):
        self.fx = load()
        self.view = FixtureView(self.fx["records"])
        self.body = self.fx["body"]

    def test_recorded_block_was_the_trial_name(self):
        self.assertIn("MC-2", self.fx["s9"]["failed_checks"])
        self.assertEqual(self.fx["s9"]["recorded"]["R-7-11"],
                         ["top/conclusion[1]: 直接書かれた数値 48 が claim の値と一致しない"])
        self.assertIn("ENGAGE AF-TIMI 48", self.body["top"]["conclusion"][1]["text"])

    def test_r711_and_mc4_pass_on_the_job_draft(self):
        self.assertEqual(SC.check_direct_numbers(self.body, self.view)["details"], [])
        self.assertEqual(SC.check_unsourced_claims(self.body, self.view)["details"], [])

    def test_a_changed_number_in_the_same_sentence_is_still_caught(self):
        block = self.body["top"]["conclusion"][1]
        block["text"] = block["text"].replace("統計学的な有意差がなくなりました。", "ハザード比は 1.42 でした。")
        res = SC.check_direct_numbers(self.body, self.view)
        self.assertEqual(res["details"], ["top/conclusion[1]: 直接書かれた数値 1.42 が claim の値と一致しない"])


if __name__ == "__main__":
    unittest.main()
