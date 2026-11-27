import tempfile
import unittest
from pathlib import Path

from harness import util


class UtilTests(unittest.TestCase):
    def test_ids(self):
        a = util.new_id("snippet", "sv_0000000000000000", "text")
        self.assertEqual(a, util.new_id("snippet", "sv_0000000000000000", "text"))
        self.assertTrue(util.is_valid_id(a, "snippet"))
        self.assertFalse(util.is_valid_id(a, "claim"))
        self.assertNotEqual(util.new_id("claim"), util.new_id("claim"))

    def test_snippet_exists_normalisation(self):
        source = "Hazard ratio 0.78\n(95% CI, 0.66–0.92)．全角ＡＢＣ"
        self.assertTrue(util.snippet_exists("ratio 0.78 (95% CI, 0.66-0.92)", source))
        self.assertTrue(util.snippet_exists("全角ABC", source))
        self.assertFalse(util.snippet_exists("ratio 0.87", source))
        self.assertFalse(util.snippet_exists("   ", source))

    def test_search_normalisation(self):
        self.assertEqual(util.normalize_for_search("パーキンソン病"),
                         util.normalize_for_search("ぱきんそん病"))
        self.assertEqual(util.normalize_for_search("L-DOPA"), util.normalize_for_search("ldopa"))

    def test_numbers(self):
        self.assertTrue(util.number_in_text(0.78, "HR 0.780 (0.66-0.92)"))
        self.assertTrue(util.number_in_text("1,234", "n=1234"))
        self.assertFalse(util.number_in_text(0.79, "HR 0.78"))

    def test_atomic_json_and_canonical(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x" / "a.json"
            util.atomic_write_json(p, {"b": 1, "a": "日本"})
            self.assertEqual(p.read_text(encoding="utf-8"), '{\n  "a": "日本",\n  "b": 1\n}\n')
            self.assertEqual(util.read_json(p), {"a": "日本", "b": 1})
            self.assertEqual(list(p.parent.glob(".tmp-*")), [])


if __name__ == "__main__":
    unittest.main()


class NumbersInTests(unittest.TestCase):
    """MC-2 / R-7-11 / D-10 tokenizer on Japanese source text (PL-0 A, D-57)."""

    def test_japanese_and_unicode_cases(self):
        from harness.util import numbers_in, number_in_text
        self.assertEqual(numbers_in("（RR 1.33，95% CI 1.16〜1.52）"), ["1.33", "95", "1.16", "1.52"])
        self.assertEqual(numbers_in("（MD −3.51，95% CI −5.53〜−1.48）"), ["-3.51", "95", "-5.53", "-1.48"])
        self.assertEqual(numbers_in("1日1500mgを超えない"), ["1", "1500"])
        self.assertEqual(numbers_in("合計で18人"), ["18"])
        self.assertEqual(numbers_in("involving 5,247 participants"), ["5247"])
        self.assertEqual(numbers_in("5-10 mg"), ["5", "10"])
        self.assertEqual(numbers_in("UPDRS3"), [])
        self.assertTrue(number_in_text(-3.51, "MD −3.51"))
        self.assertTrue(number_in_text(1.33, "RR 1.33，95% CI"))


class NegativeNumberTests(unittest.TestCase):
    def test_detached_minus_signs(self):
        from harness.util import number_in_text as n
        self.assertTrue(n(-2.52, "WMD-2.52 (95%CI -4.01～-1.03)"))
        self.assertTrue(n(-1.18, "(95%CI-1.18～-0.67)"))
        self.assertTrue(n(-110.74, "(MD = – 110.74 ９５％CI"))
        self.assertTrue(n(10, "5-10"))
        self.assertFalse(n(-10, "5-10"))
        self.assertFalse(n(-10, "5 – 10"))
