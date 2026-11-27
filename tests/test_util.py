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
