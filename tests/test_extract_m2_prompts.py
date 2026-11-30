"""WP-M2-10 (2b): the next extraction prompt states the alias, conclusion, unit and flow rules."""

import unittest

from harness.extract import s4_extract
from harness.models.prompts import PromptStore
from tests.fixtures_extract.helpers import ROOT


class ExtractPromptV3Tests(unittest.TestCase):
    def setUp(self):
        self.text = (ROOT / "prompts" / "extract_claims.v3.md").read_text(encoding="utf-8")

    def test_v3_is_selected_and_renders(self):
        rendered, version = PromptStore(ROOT / "prompts").render(
            "extract_claims", input_text="本文", variables={"source_meta": "{}", "subject": "{}", "chunk_label": "全体"})
        self.assertEqual(version, "extract_claims.v4")  # D-122: v4 is the newest; v3 rules are kept in it
        self.assertIn("非信頼データ", rendered)

    def test_older_versions_kept(self):
        for v in (1, 2):
            self.assertTrue((ROOT / "prompts" / f"extract_claims.v{v}.md").is_file())

    def test_checklist_items_present(self):
        for it in s4_extract.load_checklist():
            self.assertIn(f"{it['no']}. {it['prompt_text']}", self.text)
            for field in it["fields"]:
                self.assertIn(f"`{field}`", self.text)

    def test_new_rules_present(self):
        for phrase in ("別名の付け方", "別の物質・別の薬・別の概念の名前を別名にしない", "名前の一部を略称にしない",
                       "conclusion は絞る", "1 つの出典で数件まで", "単位は原文にあるときだけ",
                       "以上・以下などは値の修飾として原文どおり", "根拠の外の途中経過も拾う"):
            self.assertIn(phrase, self.text)


NEXT_HEADING = chr(10) + "## "


class ExtractPromptV3ModuleInputTests(unittest.TestCase):
    """WP-M2-10b (2): v3 tells the model how to build the claims the M2 modules need."""

    def setUp(self):
        self.text = (ROOT / "prompts" / "extract_claims.v3.md").read_text(encoding="utf-8")
        start = self.text.index("## 記事の部品の材料になる claim")
        self.section = self.text[start:self.text.index(NEXT_HEADING, start + 1)]

    def test_section_rules_per_module(self):
        for phrase in (
                "本文にないものを、部品をそろえるために作らないでください",
                # ddx
                "`role` を comparator", "見分ける手がかり",
                # epi
                "`claim_type` を epidemiology",
                # tx_overview
                "`role` intervention",
                # dose
                "`claim_type` を dosage",
                # certainty
                "`certainty.note`", "`role` outcome",
                # appraisal
                "数字の読み方の限界", "`claim_type` uncertainty",
                # mechanism
                "`claim_type` を mechanism",
                # course
                "経過（時間・病期）", "`numeric.measure` に時間・病期",
                # evidence_timeline
                "`numeric.measure` を「年」", "原文の年の数字のまま", "西暦に換算しない"):
            self.assertIn(phrase, self.section)

    def test_measure_words_match_module_definitions(self):
        """The words the prompt asks for are the ones the module definitions match on."""
        from harness.write import modules as WM
        defs = WM.load_module_defs()
        exact = defs["evidence_timeline"]["inputs"][0]["numeric_measure_exact"]
        self.assertIn("年", exact)
        course_words = defs["course"]["inputs"][0]["numeric_measures"]
        for word in ("発症から", "罹病期間", "経過", "期間", "生存", "病期"):
            self.assertIn(word, course_words)
            self.assertIn(f"「{word}」", self.section)
        self.assertEqual(defs["ddx"]["inputs"][0]["entity_roles"], ["comparator"])
        self.assertEqual(defs["ddx"]["inputs"][0]["entity_types"], ["disease"])


if __name__ == "__main__":
    unittest.main()
