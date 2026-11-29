"""WP-M2-10 (1): the D-10 reconciliation treats operators and missing units as value modifiers.

Agreement: 「90以上」 vs 「90」 with the operator in another field or in the snippet,
「−3.51 点」 vs 「−3.51」 when the snippet puts 点 right after the number.
Still a disagreement: 「90以上」 vs 「90以下」, 「−3.51」 vs 「−3.15」, ITT vs PP, mg vs g, HR vs OR.
"""

import unittest

from harness.extract import double as dbl
from harness.extract import s4_extract
from tests.fixtures_extract.helpers import Env, RouterRunner, claim, misread, numeric, second


def first(measure, value, lo=None, hi=None, unit=None, aset="not_reported"):
    return {"measure": measure, "value": value, "ci_low": lo, "ci_high": hi, "ci_level": 95, "unit": unit,
            "analysis_set": aset}


SNIP_GE = "臨床的に確実な例では，診断の特異度 90% 以上を目標とした．"
SNIP_POINTS = "介入群の運動スコアは対照群より −3.51 点（95% CI −5.53〜−1.48）低かった．"
SNIP_NO_UNIT = "運動スコアについては MD −3.51（95% CI −5.53〜−1.48）で介入群が良好であった．"
SNIP_B = "アウトカム 2 については MD -14.74 (95%CI-16.10〜-13.38) で介入群で有意に改善した．"


class OperatorTests(unittest.TestCase):
    def test_operator_in_separate_field_agrees(self):
        r = dbl.compare(first("特異度の目標閾値", "90以上", unit="%"),
                        second(90, None, None, measure="特異度の目標閾値", unit="%以上",
                               analysis_set="not_applicable"), [SNIP_GE])
        self.assertEqual(r["status"], "agree", r)
        self.assertEqual(r["fields"], [])

    def test_operator_missing_on_one_side_confirmed_by_snippet(self):
        r = dbl.compare(first("診断特異度の目標閾値", "90以上", unit="%"),
                        second(90, None, None, measure="特異度の目標閾値", unit="%",
                               analysis_set="not_applicable"), [SNIP_GE])
        self.assertEqual(r["status"], "agree", r)
        self.assertEqual(r["adopt_fields"], {})          # the first value already says 以上
        self.assertIn("一致とみなす", r["note"])

    def test_operator_symbol_and_word_are_the_same(self):
        r = dbl.compare(first("特異度", "≥90", unit="%"), second("90以上", None, None, measure="特異度",
                                                               unit="%"), [SNIP_GE])
        self.assertEqual(r["status"], "agree", r)

    def test_opposite_operators_disagree(self):
        r = dbl.compare(first("特異度の目標閾値", "90以上", unit="%"),
                        second("90以下", None, None, measure="特異度の目標閾値", unit="%"), [SNIP_GE])
        self.assertEqual(r["status"], "disagree")
        self.assertIn("operator", r["fields"])

    def test_less_than_vs_at_most_disagree(self):
        r = dbl.compare(first("p値", "<0.05"), second("≤0.05", None, None, measure="p値"), ["p<0.05"])
        self.assertEqual(r["status"], "disagree")
        self.assertIn("operator", r["fields"])

    def test_operator_not_in_snippet_follows_the_side_without_one(self):
        r = dbl.compare(first("特異度の目標閾値", "90以上", unit="%"),
                        second(90, None, None, measure="特異度の目標閾値", unit="%"), ["特異度は 90% であった．"])
        self.assertEqual(r["status"], "machine_resolved", r)
        self.assertEqual(r["adopt_fields"], {"value": 90, "unit": "%"})

    def test_operator_unclear_when_snippet_has_other_operators(self):
        r = dbl.compare(first("特異度の目標閾値", "90以上", unit="%"),
                        second(90, None, None, measure="特異度の目標閾値", unit="%"),
                        ["感度は 80% 以上，特異度は 90% であった．"])
        self.assertEqual(r["status"], "disagree")
        self.assertIn("operator", r["fields"])

    def test_p_equals_is_no_operator(self):
        r = dbl.compare(first("p値", "p=0.046"), second(0.046, None, None, measure="p値"), ["p=0.046"])
        self.assertEqual(r["status"], "agree", r)


class UnitTests(unittest.TestCase):
    def test_unit_right_after_number_agrees(self):
        r = dbl.compare(first("平均差（MD）", -3.51, -5.53, -1.48, unit="点"),
                        second(-3.51, -5.53, -1.48, measure="平均差", unit=None), [SNIP_POINTS])
        self.assertEqual(r["status"], "agree", r)
        self.assertEqual(r["adopt_fields"], {})

    def test_unit_left_blank_by_first_is_taken_from_second(self):
        r = dbl.compare(first("MD", -3.51, -5.53, -1.48, unit=None),
                        second(-3.51, -5.53, -1.48, measure="MD", unit="点"), [SNIP_POINTS])
        self.assertEqual(r["status"], "agree", r)
        self.assertEqual(r["adopt_fields"], {"unit": "点"})

    def test_unit_not_in_snippet_is_dropped(self):
        r = dbl.compare(first("平均差（MD）", -14.74, -16.1, -13.38, unit="スコア"),
                        second(-14.74, -16.1, -13.38, measure="平均差（MD）", unit=None), [SNIP_B])
        self.assertEqual(r["status"], "machine_resolved", r)
        self.assertEqual(r["adopt_fields"], {"unit": None})
        self.assertIn("記載がない", r["note"])

    def test_unit_note_in_parentheses_is_not_the_unit(self):
        r = dbl.compare(first("MD", -0.81, -1.23, -0.38, unit="時間（単位は本文に明記なし）"),
                        second(-0.81, -1.23, -0.38, measure="MD", unit=None),
                        ["アウトカム 1 については MD -0.81 (95%CI-1.23〜-0.38) と有意に減少した．"])
        self.assertEqual(r["status"], "machine_resolved")
        self.assertEqual(r["adopt_fields"], {"unit": None})

    def test_unit_elsewhere_in_snippet_stays_unresolved(self):
        r = dbl.compare(first("MD", -3.51, -5.53, -1.48, unit=None),
                        second(-3.51, -5.53, -1.48, measure="MD", unit="点"),
                        ["MD −3.51（95% CI −5.53〜−1.48）．スコアは 0〜108 点で評価した．"])
        self.assertEqual(r["status"], "disagree")
        self.assertIn("unit", r["fields"])

    def test_different_units_disagree(self):
        r = dbl.compare(first("用量", 10, unit="mg"), second(10, None, None, measure="用量", unit="g"),
                        ["1 日 10 mg を投与した．"])
        self.assertEqual(r["status"], "disagree")
        self.assertIn("unit", r["fields"])

    def test_unit_inside_value_string(self):
        r = dbl.compare(first("特異度", "90%以上"), second("90以上", None, None, measure="特異度", unit="%"),
                        [SNIP_GE])
        self.assertEqual(r["status"], "agree", r)


class NumberAndSetTests(unittest.TestCase):
    def test_different_numbers_never_agree(self):
        neither = dbl.compare(first("MD", -3.51), second(-3.15, None, None, measure="MD"), ["MD は −3.5 前後"])
        both = dbl.compare(first("MD", -3.51), second(-3.15, None, None, measure="MD"),
                           ["MD −3.51（主解析）、MD −3.15（感度分析）"])
        one = dbl.compare(first("MD", -3.51), second(-3.15, None, None, measure="MD"), [SNIP_NO_UNIT])
        self.assertEqual(neither["status"], "disagree")
        self.assertEqual(both["status"], "disagree")
        self.assertEqual((one["status"], one["adopted"]), ("machine_resolved", "first"))   # D-10 as before
        for r in (neither, both, one):
            self.assertIn("value", r["fields"])

    def test_analysis_set_mismatch_disagrees(self):
        r = dbl.compare(first("HR", 0.75, 0.61, 0.92, aset="ITT"),
                        second(0.75, 0.61, 0.92, measure="HR", analysis_set="PP"), ["hazard ratio 0.75"])
        self.assertEqual(r["status"], "disagree")
        self.assertEqual(r["fields"], ["analysis_set"])

    def test_measure_wording_is_not_counted(self):
        for a, b in (("オッズ比（OR）", "OR"), ("平均差（MD）", "Mean difference (MD)"), ("平均差（MD）", "平均差"),
                     ("診断感度および特異度の目標閾値", "感度・特異度の目標閾値")):
            r = dbl.compare(first(a, 1.31, 0.95, 1.8), second(1.31, 0.95, 1.8, measure=b), ["OR 1.31 (0.95-1.80)"])
            self.assertEqual(r["status"], "agree", (a, b, r))

    def test_measure_kind_mismatch_disagrees(self):
        for a, b in (("HR", "OR"), ("標準化平均差", "平均差"), ("感度", "特異度")):
            r = dbl.compare(first(a, 0.75), second(0.75, None, None, measure=b), ["0.75"])
            self.assertEqual(r["status"], "disagree", (a, b))
            self.assertIn("measure", r["fields"])

    def test_range_ci_restating_bounds_is_not_counted(self):
        r = dbl.compare(first("頻度の報告範囲", "1～10", 1, 10, unit="%"),
                        second("1～10", None, None, measure="頻度の報告範囲", unit="%"), ["1～10%"])
        self.assertEqual(r["status"], "agree", r)
        r = dbl.compare(first("HR", 0.75, 0.61, 0.92), second(0.75, None, None, measure="HR"),
                        ["HR 0.75 (95% CI 0.61-0.92)"])
        self.assertEqual(r["status"], "disagree")
        self.assertEqual(r["fields"], ["ci_low", "ci_high"])

    def test_target_description_hides_numbers_inside_strings(self):
        t = dbl.target_description({"measure": "特異度の目標閾値", "value": "90以上",
                                    "outcome": "特異度 90% 以上の基準", "population": "全体"})
        self.assertNotIn("90", t)


def _handler(first_claims, second_out):
    def fn(role, prompt, input_text, variables):
        if prompt == "extract_claims":
            return {"claims": first_claims}
        if prompt == "extract_second":
            return second_out
        raise AssertionError(prompt)
    return fn


class StageTests(unittest.TestCase):
    def _run(self, text, num, snippet, second_out):
        env = Env(self)
        env.add_source(text, title="架空の試験報告")
        c = claim("アウトカム 2 の平均差は -14.74 で介入群が良好であった。", snippets=[snippet], num=num,
                  mis=misread(analysis_set="not_reported"), decisive=True)
        out = s4_extract.run(env.ctx(RouterRunner(_handler([c], second_out))))
        [rec] = env.claims()
        return rec, out

    def test_unit_added_by_first_extraction_is_dropped_and_value_shown(self):
        text = "結果\n" + SNIP_B + "\n"
        num = numeric("平均差（MD）", -14.74, -16.1, -13.38, analysis_set="not_reported", unit="スコア")
        rec, out = self._run(text, num, SNIP_B, second(-14.74, -16.1, -13.38, measure="平均差（MD）",
                                                       analysis_set="not_reported", snippet=SNIP_B))
        self.assertEqual(rec["double_extraction"]["status"], "machine_resolved")
        self.assertIsNone(rec["numeric"]["unit"])
        self.assertEqual(rec["numeric"]["value"], -14.74)
        self.assertEqual(out["double_extraction"]["disagree"], 0)

    def test_unit_from_second_extraction_is_recorded(self):
        text = "結果\n" + SNIP_POINTS + "\n"
        num = numeric("MD", -3.51, -5.53, -1.48, analysis_set="not_reported", unit=None)
        rec, _ = self._run(text, num, SNIP_POINTS, second(-3.51, -5.53, -1.48, measure="MD", unit="点",
                                                          analysis_set="not_reported"))
        self.assertEqual(rec["double_extraction"]["status"], "agree")
        self.assertEqual(rec["numeric"]["unit"], "点")

    def test_true_mismatch_still_recorded_as_disagree(self):
        text = "結果\n" + SNIP_POINTS + "\n"
        num = numeric("MD", -3.51, -5.53, -1.48, analysis_set="ITT", unit="点")
        rec, out = self._run(text, num, SNIP_POINTS, second(-3.51, -5.53, -1.48, measure="MD", unit="点",
                                                            analysis_set="PP"))
        self.assertEqual(rec["double_extraction"]["status"], "disagree")
        self.assertEqual(out["double_extraction"]["disagree"], 1)


if __name__ == "__main__":
    unittest.main()
