"""D-68: article top as chapters, item->description tables as lists, citations once per chapter.

Owner's review of PL-1 (2026-11-27 22:46, FEEDBACK_STYLE_20261127): two-column tables collapse on a
phone, citation markers and jurisdiction tags on every block crowd the text, the top page should
read like the SFSH story articles. Only the display changes: claim usage and the citations list
(MC-5, verify_published) are the same as before.
"""

import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import util
from harness.types import load_type
from harness.write import render as R
from harness.write import render_article
from harness.write import structure_checks as SC
from tests.fixtures_write import world as W

NO_FIGURES = mock.patch.object(R, "FIGURES_MODULE", "harness._no_such_figures_module")
CITE = re.compile(r'<sup class="cite">\[(.*?)\]</sup>')


def _body(w):
    c = w.cid
    body = W.cq_body(w)
    top = body["top"]
    # An item->description table (no numbers) and a numeric comparison table.
    top["summary"].append({"type": "table", "columns": ["項目", "内容"],
                           "rows": [["血管浮腫", "重大な副作用として挙げられている"],
                                    ["妊婦", "使えない（禁忌）"]],
                           "claim_ids": [c("harm"), c("contra")]})
    top["key_numbers"].append({"type": "table", "columns": ["対象", "相対リスク"],
                               "rows": [["SR", "{{num:%s:numeric.value}}" % c("kn3")],
                                        ["高齢者", "{{num:%s:numeric.value}}" % c("kn2")]],
                               "claim_ids": [c("kn3"), c("kn2")]})
    top["summary"].append({"type": "claim", "text": "主要試験では {{num:%s:numeric.value}}倍でした。" % c("kn1"),
                           "claim_ids": [c("kn1")]})
    return body


def _render(tmp, *, type_def=None):
    w = W.cq_world(Path(tmp))
    art, body = W.build_article(w, _body(w), type_id="cq", slug=W.CQ_SLUG,
                                title="薬剤X は脳卒中を減らすか", subject="htn", s5=W.cq_s5())
    out = render_article(art, body, w.view(), W.config(), type_def=type_def or W.type_def("cq"))
    return w, art, body, out


def _section(top, slot):
    m = re.search(r'<section[^>]*data-slot="%s".*?</section>' % slot, top, re.S)
    return m.group(0) if m else ""


def _chapters(top):
    return re.findall(r'<section class="synopsis-chapter chapter" id="([^"]+)" data-slot="([^"]+)"', top)


class TopPageStyleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.w, self.art, self.body, self.out = NO_FIGURES(_render)(self._tmp.name)
        self.top = self.out.pages["index.html"]

    def tearDown(self):
        self._tmp.cleanup()

    def test_numeric_table_predicate(self):
        self.assertTrue(R.numeric_table({"rows": [["a", "{{num:clm_0123456789abcdef:numeric.value}}"]]}))
        self.assertFalse(R.numeric_table({"rows": [["a", "b"], ["c", "{{num:clm_0123456789abcdef:numeric.value}}"]]}))
        self.assertFalse(R.numeric_table({"rows": []}))

    def test_item_description_table_is_not_a_table_on_top(self):
        summary = _section(self.top, "summary")
        self.assertNotIn("<table", summary)
        lst = re.search(r'<div class="item-list" data-block="list" data-from="table".*?</div>', summary, re.S)
        self.assertIsNotNone(lst)
        for text in ("血管浮腫", "重大な副作用として挙げられている", "妊婦", "使えない（禁忌）"):
            self.assertIn(text, lst.group(0))
        self.assertIn('<strong class="item-list__term">血管浮腫</strong>', lst.group(0))
        # Only the numeric comparison table is left as a table on the top page.
        self.assertEqual(len(re.findall(r"<table", self.top)), 1)

    def test_numeric_comparison_table_stays_and_cites_each_number(self):
        kn = _section(self.top, "key_numbers")
        table = re.search(r'<table class="data-table">.*?</table>', kn, re.S)
        self.assertIsNotNone(table)
        for row in re.findall(r"<tr>(.*?)</tr>", table.group(0), re.S)[1:]:
            # WS-6: a withheld (disagreeing) value carries the short pointer to the number record
            # before its citation; the citation still follows the value display directly.
            self.assertRegex(row, r'class="num[^"]*"[^>]*>[^<]*</span>'
                                  r'(?:。<a class="withheld-ref" href="#number-record">[^<]*</a>を参照）)?'
                                  r'<sup class="cite">')
        self.assertIn('data-label="相対リスク"', table.group(0))

    def test_citations_are_gathered_once_per_chapter(self):
        for _anchor, slot in _chapters(self.top):
            sec = _section(self.top, slot)
            self.assertLessEqual(sec.count('class="section-cites"'), 1, slot)
            if 'class="section-cites"' in sec:
                self.assertTrue(sec.rstrip().endswith("</p>\n</section>") or
                                sec.index('class="section-cites"') > sec.rfind('data-block='), slot)
        summary = _section(self.top, "summary")
        # Claim blocks without numbers carry no marker of their own.
        for p in re.findall(r'<p class="claim"[^>]*>(.*?)</p>', summary, re.S):
            if 'class="num"' not in p:
                self.assertNotIn('class="cite"', p)
        self.assertIn('data-section-cites="summary"', summary)
        # The page still cites every listed source and lists every cited one (MC-5 unchanged).
        self.assertTrue(SC.check_citations(self.art, self.out)["passed"])

    def test_key_number_is_cited_right_after_the_number(self):
        kn = _section(self.top, "key_numbers")
        for dd in re.findall(r'<div class="fact key-number"[^>]*>.*?</dd>', kn, re.S):
            self.assertIn('<sup class="cite">', dd)
        # In running text the citation follows the number and its unit.
        summary = _section(self.top, "summary")
        self.assertRegex(summary, r'</span>倍でした<sup class="cite">\[<a href="#ref-\d+"')

    def test_decisive_conclusion_sentence_is_cited(self):
        concl = _section(self.top, "conclusion")
        first = re.search(r'<p class="claim"[^>]*>(.*?)</p>', concl, re.S).group(1)
        self.assertIn('<sup class="cite">', first)

    def test_jurisdiction_tag_only_at_first_occurrence_and_in_sources(self):
        for path, html in self.out.pages.items():
            tags = re.findall(r'<span class="claim-tags">(.*?)</span>', html)
            labels = [t for tag in tags for t in tag.split("／")]
            self.assertEqual(len(labels), len(set(labels)), path)
        refs = _section(self.top, "sources")
        items = re.findall(r'<li id="ref-\d+".*?</li>', refs, re.S)
        self.assertTrue(items)
        for li in items:
            self.assertRegex(li, r'data-jurisdiction="(日本|海外（[^）]+）)"')

    def test_glossary_is_a_definition_list_at_the_end(self):
        glossary = _section(self.top, "glossary")
        self.assertIn('<dl class="glossary-list">', glossary)
        self.assertNotIn("<table", glossary)
        self.assertNotIn('class="facts"', glossary)
        self.assertEqual(glossary.count('class="glossary-item"'), len(self.body["top"]["glossary"]))
        pos = {slot: self.top.index(f'data-slot="{slot}"') for slot in
               ("conclusion", "summary", "key_numbers", "japan_box", "caveats", "cards", "glossary", "sources")}
        self.assertEqual(sorted(pos, key=pos.get),
                         ["conclusion", "summary", "key_numbers", "japan_box", "caveats", "cards", "glossary", "sources"])
        self.assertLess(self.top.index('data-slot="glossary"'), self.top.index('data-panel="disclosure"'))

    def test_chapters_follow_the_conclusion(self):
        chapters = _chapters(self.top)
        self.assertEqual([s for _a, s in chapters], ["summary", "key_numbers", "japan_box", "caveats"])
        self.assertIn('<span class="synopsis-chapter__no">第1章</span>', self.top)
        self.assertIn('data-toc="chapters"', self.top)
        self.assertNotIn('class="card japan-box"', self.top)
        self.assertLess(self.top.index('data-slot="conclusion"'), self.top.index('data-toc="chapters"'))

    def test_module_pages_keep_claim_level_citations(self):
        counter = self.out.pages["counter/index.html"]
        p = re.search(r'<p class="claim"[^>]*>(.*?)</p>', counter, re.S).group(1)
        self.assertIn('<sup class="cite">', p)
        self.assertNotIn('class="section-cites"', counter)

    def test_structure_checks_unchanged(self):
        results = SC.run_structure_checks(self.art, self.body, self.out, self.w.view(), type_def=W.type_def("cq"))
        failing = {r["check_id"] if "check_id" in r else r["id"] for r in SC.failed(results)}
        self.assertNotIn("MC-5", failing)
        self.assertNotIn("D-37", failing)
        self.assertNotIn("MC-7", failing)
        self.assertNotIn("MC-14", failing)


class ChapterNameTests(unittest.TestCase):
    def test_type_definitions_name_the_chapters(self):
        for type_id in ("cq", "criteria"):
            names = R.chapter_titles(load_type(type_id))
            self.assertEqual(set(names), set(R.CHAPTER_SLOTS))
            self.assertNotEqual(names, R.CHAPTER_DEFAULTS, type_id)

    @NO_FIGURES
    def test_chapter_names_come_from_the_type(self):
        with tempfile.TemporaryDirectory() as tmp:
            td = dict(W.type_def("cq"))
            td["chapters"] = {"summary": "根拠をたどる"}
            top = _render(tmp, type_def=td)[3].pages["index.html"]
            self.assertIn('第1章</span>根拠をたどる</h2>', top)
            self.assertIn(f'</span>{R.CHAPTER_DEFAULTS["caveats"]}</h2>', top)


class StyleSheetTests(unittest.TestCase):
    css = (util.ROOT / "templates" / "site" / "static" / "sfmh.css").read_text(encoding="utf-8")

    def test_tables_stack_into_labelled_rows_on_a_phone(self):
        # Mobile-first: outside any media query a data table is blocks with the column name as label.
        base = re.split(r"@media", self.css.split("/* --- D-68")[1])[0]
        self.assertRegex(base, r"table\.data-table, \.data-table caption, \.data-table tbody, \.data-table tr \{ display: block")
        self.assertRegex(base, r"\.data-table thead \{ display: none; \}")
        self.assertRegex(base, r"content: attr\(data-label\)")
        wide = self.css.split("/* --- D-68")[1].split("@media (min-width: 600px)")[1]
        self.assertIn("table.data-table { display: table", wide)
        self.assertRegex(wide, r"\.data-table tr > :first-child \{ min-width: 8em")

    def test_glossary_list_is_not_a_two_column_grid(self):
        rule = re.search(r"\.glossary-list \{([^}]*)\}", self.css).group(1)
        self.assertIn("display: block", rule)
        self.assertNotIn("grid", rule)
        self.assertRegex(re.search(r"\.glossary-item > dd \{([^}]*)\}", self.css).group(1), r"margin: [^;]* 0 0")


class WriterPromptTests(unittest.TestCase):
    def latest(self, name):
        files = sorted(util.ROOT.glob(f"prompts/{name}.v*.md"), key=lambda p: int(p.stem.rsplit(".v", 1)[1]))
        return files[-1].read_text(encoding="utf-8")

    def test_writer_prompt_has_the_style_rules(self):
        text = self.latest("write_article")
        for phrase in ("章", "読み物", "数値の比較", "「項目→説明」", "引用", "管轄", "用語集", "1〜2 文"):
            self.assertIn(phrase, text)


if __name__ == "__main__":
    unittest.main()
