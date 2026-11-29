"""WS-6: the record of disagreeing double-extracted numbers is back matter of the top page.

G2 の 10 (2026-11-28) / writing ``core-maker-info-after``・``core-no-process``・``visual-callouts``:
the record (claim text, both extracted values, citation) is not in the caveats chapter or any
chapter, but in a folded part after the sources and before the disclosure panel, without the
warning color. The text keeps only the reader-side fact (the number is not shown) and a short
pointer. Harm gaps, unreached primary sources and a secondary-based conclusion stay in the
caveats chapter. D-10 (structure check) still requires both values on the top page.
"""

import copy
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import util
from harness.site import checks as SITE
from harness.site.models import BuildError
from harness.write import render as R
from harness.write import render_article, run_structure_checks
from tests.fixtures_write import world as W

NO_FIGURES = mock.patch.object(R, "FIGURES_MODULE", "harness._no_such_figures_module")
PROCESS_WORDS = ("二重抽出", "第1抽出", "第2抽出", "抽出")


def _section(top, slot):
    m = re.search(r'<section[^>]*data-slot="%s".*?</section>' % slot, top, re.S)
    return m.group(0) if m else ""


@NO_FIGURES
class NumberRecordTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.w = W.cq_world(Path(self._tmp.name))
        self.art, self.body = W.build_article(self.w, W.cq_body(self.w), type_id="cq", slug=W.CQ_SLUG,
                                              title="薬剤X は脳卒中を減らすか", subject="htn", s5=W.cq_s5())
        self.td = W.type_def("cq")
        self.kn3 = self.w.cid("kn3")

    def tearDown(self):
        self._tmp.cleanup()

    def render(self, art=None, body=None):
        return render_article(art or self.art, body or self.body, self.w.view(), W.config(), type_def=self.td)

    def results(self, rendered, art=None, body=None):
        return {r["id"]: r for r in run_structure_checks(art or self.art, body or self.body, rendered,
                                                         self.w.view(), type_def=self.td)}

    def test_record_is_back_matter_not_in_chapters(self):
        top = self.render().pages["index.html"]
        self.assertNotIn('data-caveat="disagree"', top)
        self.assertNotIn("caveat-disagree", top)
        for slot in ("summary", "key_numbers", "japan_box", "caveats"):
            self.assertNotIn('data-record="disagree"', _section(top, slot), slot)
        record = re.search(r'<details class="number-record" id="number-record".*?</details>', top, re.S)
        self.assertIsNotNone(record)
        self.assertIn(f'data-record="disagree" data-claim-id="{self.kn3}"', record.group(0))
        self.assertIn("第1抽出: RR 0.85", record.group(0))
        self.assertIn("第2抽出: RR 0.88", record.group(0))
        self.assertIn('<sup class="cite">', record.group(0))
        # After the sources list, right before the disclosure panel.
        pos = top.index('id="number-record"')
        self.assertLess(top.index('data-slot="sources"'), pos)
        self.assertLess(pos, top.index('data-panel="disclosure"'))
        between = top[pos:top.index('data-panel="disclosure"')]
        self.assertEqual(between.count("<section"), 1)  # only the disclosure panel's own tag

    def test_text_has_fact_and_pointer_without_process_words(self):
        top = self.render().pages["index.html"]
        flow = top[:top.index('data-slot="sources"')]
        for word in PROCESS_WORDS:
            self.assertNotIn(word, flow, word)
        kn = _section(top, "key_numbers")
        self.assertIn(R.WITHHELD_TEXT, kn)
        self.assertIn('<a class="withheld-ref" href="#number-record">ページ末尾の記録</a>', kn)
        # A withheld number inside a sentence, too.
        body = copy.deepcopy(self.body)
        body["top"]["conclusion"][0]["text"] += " SR では {{num:%s:numeric.value}}。" % self.kn3
        body["top"]["conclusion"][0]["claim_ids"].append(self.kn3)
        top2 = self.render(body=body).pages["index.html"]
        conclusion = top2.split('id="conclusion"')[1].split("</section>")[0]
        self.assertIn(R.WITHHELD_TEXT, conclusion)
        self.assertIn('href="#number-record"', conclusion)
        for word in PROCESS_WORDS:
            self.assertNotIn(word, top2[:top2.index('data-slot="sources"')], word)

    def test_module_pages_point_to_the_top_record(self):
        rendered = self.render()
        for path, html in rendered.pages.items():
            if path == "index.html":
                continue
            for word in ("二重抽出", "第1抽出", "第2抽出"):
                self.assertNotIn(word, html, path)
            self.assertNotIn('href="#number-record"', html, path)
        # A detail-page value of a recorded claim links to the top page's record.
        rc = R.RenderContext(self.art, self.body, self.w.view(), W.config(), self.td)
        rc.start_page()
        html = str(R.M.value_html(self.w.r["clm_kn3"], rc))
        self.assertIn(R.WITHHELD_TEXT, html)
        self.assertIn('href="../#number-record"', html)
        # A disagreeing claim not used on the top page has no record there: no dangling link.
        body = copy.deepcopy(self.body)
        for slot in body["top"].values():
            for b in slot if isinstance(slot, list) else []:
                if isinstance(b, dict):
                    b["claim_ids"] = [c for c in b.get("claim_ids", []) or [] if c != self.kn3]
        rc = R.RenderContext(self.art, body, self.w.view(), W.config(), self.td)
        rc.start_page()
        html = str(R.M.value_html(self.w.r["clm_kn3"], rc))
        self.assertIn(R.WITHHELD_TEXT, html)
        self.assertNotIn("number-record", html)

    def test_reader_caveats_stay_in_caveats_chapter(self):
        art = copy.deepcopy(self.art)
        art["disclosure"]["d"]["secondary_conclusion"] = True
        top = self.render(art=art).pages["index.html"]
        caveats = _section(top, "caveats")
        self.assertIn('data-caveat="harm-insufficient"', caveats)
        self.assertIn("害の情報は不足", caveats)
        self.assertIn('data-caveat="unreached"', caveats)
        self.assertIn('data-caveat="secondary"', caveats)
        self.assertNotIn('data-caveat="harm-insufficient"', top[top.index('data-slot="sources"'):])

    def test_no_record_without_disagreement(self):
        claim = copy.deepcopy(self.w.r["clm_kn3"])
        claim["double_extraction"]["status"] = "agree"
        self.w.writer.update(claim)
        top = self.render().pages["index.html"]
        self.assertNotIn("number-record", top)
        self.assertNotIn(R.WITHHELD_TEXT, top)

    def test_d10_and_mc5_hold_at_the_new_place(self):
        rendered = self.render()
        res = self.results(rendered)
        self.assertTrue(res["D-10"]["passed"], res["D-10"])
        self.assertTrue(res["MC-5"]["passed"], res["MC-5"])
        # Removing the record from the page still fails D-10 (same rule as before).
        broken = copy.deepcopy(rendered)
        broken.pages["index.html"] = re.sub(r'<details class="number-record".*?</details>', "",
                                            broken.pages["index.html"], flags=re.S)
        self.assertFalse(self.results(broken)["D-10"]["passed"])

    def test_no_warning_color_on_the_record(self):
        css = (util.ROOT / "templates" / "site" / "static" / "sfmh.css").read_text(encoding="utf-8")
        self.assertNotIn("caveat-disagree", css)
        rules = re.findall(r"\.number-record[^{]*\{([^}]*)\}", css)
        self.assertTrue(rules)
        for decl in rules:
            self.assertNotIn("warning", decl)
        self.assertNotIn("caveat-disagree", SITE.WARNING_CLASSES)
        self.assertNotIn("number-record", SITE.WARNING_CLASSES)
        with self.assertRaises(BuildError):
            SITE.check_warning_colors(".number-record { border-color: var(--color-warning); }")
        SITE.check_warning_colors(css)
        top = self.render().pages["index.html"]
        record = re.search(r'<details class="number-record".*?</details>', top, re.S).group(0)
        for cls in SITE.WARNING_CLASSES:
            self.assertNotRegex(record, r'class="[^"]*\b%s\b' % re.escape(cls))


if __name__ == "__main__":
    unittest.main()
