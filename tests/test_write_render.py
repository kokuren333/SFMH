"""Renderer acceptance tests (WP-M1-07): determinism, numbers from claims, modules, figures."""

import copy
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from harness.write import render as R
from harness.write import render_article, run_structure_checks
from harness.write import structure_checks as SC
from tests.fixtures_write import world as W

NO_FIGURES = mock.patch.object(R, "FIGURES_MODULE", "harness._no_such_figures_module")


def cq(tmp):
    w = W.cq_world(Path(tmp))
    art, body = W.build_article(w, W.cq_body(w), type_id="cq", slug=W.CQ_SLUG,
                                title="薬剤X は脳卒中を減らすか", subject="htn", s5=W.cq_s5())
    return w, art, body


def criteria(tmp):
    w = W.criteria_world(Path(tmp))
    art, body = W.build_article(w, W.criteria_body(w), type_id="criteria", slug="pd-mds-criteria",
                                title="MDS のパーキンソン病診断基準", subject="mds", s5=W.criteria_s5())
    return w, art, body


def nums(html, cid):
    return re.findall(r'class="num" data-claim-id="%s" data-field="([^"]+)" data-value="([^"]*)"' % cid, html)


class RenderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def render(self, w, art, body, kind):
        return render_article(art, body, w.view(), W.config(), type_def=W.type_def(kind))

    @NO_FIGURES
    def test_render_is_deterministic(self):
        for maker, kind in ((cq, "cq"), (criteria, "criteria")):
            with self.subTest(kind=kind):
                w, art, body = maker(self.tmp / kind)
                a = self.render(w, art, body, kind)
                b = self.render(w, copy.deepcopy(art), copy.deepcopy(body), kind)
                self.assertEqual({k: v.encode() for k, v in a.pages.items()},
                                 {k: v.encode() for k, v in b.pages.items()})
                self.assertEqual(a.input_hash, b.input_hash)
                self.assertEqual(a.index_entries, b.index_entries)

    @NO_FIGURES
    def test_numbers_come_from_claims(self):
        w, art, body = cq(self.tmp)
        kn1 = w.cid("kn1")
        first = self.render(w, art, body, "cq")
        page = first.pages["index.html"]
        self.assertIn(("numeric.value", "0.8"), nums(page, kn1))
        self.assertIn(("numeric.ci_low", "0.7"), nums(page, kn1))
        self.assertIn(("numeric.ci_high", "0.91"), nums(page, kn1))
        changed = copy.deepcopy(w.r["clm_kn1"])
        changed["numeric"]["value"] = 0.77
        changed["numeric"]["ci_high"] = 0.88
        w.writer.update(changed)
        page2 = self.render(w, art, body, "cq")
        values = nums(page2.pages["index.html"], kn1)
        self.assertIn(("numeric.value", "0.77"), values)
        self.assertIn(("numeric.ci_high", "0.88"), values)
        self.assertNotIn(("numeric.value", "0.8"), values)
        self.assertIn(">0.77<", page2.pages["index.html"])
        self.assertNotEqual(page2.input_hash, first.input_hash)

    @NO_FIGURES
    def test_all_modules_render_for_cq_and_criteria_with_figure_fallback(self):
        expected = {
            "cq": {"index.html", "pico/index.html", "trials/index.html", "effect/index.html", "harm/index.html",
                   "japan/index.html", "gl-compare/index.html", "counter/index.html", "unreached/index.html",
                   "sources/index.html", "revisions/index.html"},
            "criteria": {"index.html", "japan/index.html", "dx/index.html", "history/index.html",
                         "test-char/index.html", "sources/index.html", "revisions/index.html"},
        }
        for maker, kind in ((cq, "cq"), (criteria, "criteria")):
            with self.subTest(kind=kind):
                w, art, body = maker(self.tmp / kind)
                rendered = self.render(w, art, body, kind)
                self.assertEqual(set(rendered.pages), expected[kind])
                for path, html in rendered.pages.items():
                    self.assertIn("<h1>", html, path)
                results = run_structure_checks(art, body, rendered, w.view(), type_def=W.type_def(kind))
                self.assertEqual(SC.failed(results), [])
                fig_page = rendered.pages["effect/index.html" if kind == "cq" else "dx/index.html"]
                self.assertIn('data-figure-fallback="true"', fig_page)
                self.assertNotIn("<svg", fig_page)

    def test_figures_module_is_used_when_available(self):
        calls = []

        def fig(kind):
            def fn(claims, **kw):
                calls.append((kind, [c["id"] for c in claims], sorted(kw)))
                return types.SimpleNamespace(kind=kind, svg='<svg class="fig-svg"></svg>',
                                             table_html="<table></table>", claim_ids=[c["id"] for c in claims])
            return fn
        fake = types.ModuleType("fake_figures")
        fake.effect_chart = fig("effect_chart")
        fake.criteria_flowchart = fig("criteria_flowchart")
        fake.guideline_compare = fig("guideline_compare")
        with mock.patch.dict(sys.modules, {"fake_figures": fake}), \
                mock.patch.object(R, "FIGURES_MODULE", "fake_figures"):
            w, art, body = cq(self.tmp)
            rendered = self.render(w, art, body, "cq")
        self.assertIn('<svg class="fig-svg">', rendered.pages["effect/index.html"])
        self.assertIn('<svg class="fig-svg">', rendered.pages["gl-compare/index.html"])
        kinds = {c[0] for c in calls}
        self.assertEqual(kinds, {"effect_chart", "guideline_compare"})
        effect_ids = [c[1] for c in calls if c[0] == "effect_chart"][0]
        self.assertNotIn(w.cid("kn3"), effect_ids)  # disagree numbers are not drawn
        self.assertIn(("guideline_compare", ["entity_names", "source_labels", "title"]),
                      [(k, kw) for k, _ids, kw in calls])

    def test_real_figures_pass_check_figures(self):
        try:
            from harness.figures import check_figures
        except ImportError:
            self.skipTest("harness.figures not available yet (WP-M1-08)")
        for maker, kind in ((cq, "cq"), (criteria, "criteria")):
            w, art, body = maker(self.tmp / kind)
            rendered = self.render(w, art, body, kind)
            claims = {k: v for k, v in ((r["id"], r) for r in w.view().iter("claim"))}
            for path, html in rendered.pages.items():
                self.assertEqual(check_figures(html, claims), [], f"{kind} {path}")

    @NO_FIGURES
    def test_disagree_number_is_withheld_and_both_values_in_number_record(self):
        # WS-6: both values are disclosed in the number record at the end of the top page
        # (formerly the caveats chapter); the D-10 rule itself is unchanged.
        w, art, body = cq(self.tmp)
        rendered = self.render(w, art, body, "cq")
        kn3 = w.cid("kn3")
        for html in rendered.pages.values():
            self.assertEqual(nums(html, kn3), [])
        top = rendered.pages["index.html"]
        conclusion = top.split('id="conclusion"')[1].split("</section>")[0]
        self.assertNotIn("0.85", conclusion)
        record = top.split('id="number-record"')[1].split("</details>")[0]
        self.assertIn(f'data-record="disagree" data-claim-id="{kn3}"', record)
        self.assertIn("0.85", record)
        self.assertIn("0.88", record)
        self.assertIn("第1抽出", record)
        # A disagreeing number referenced from the conclusion text is withheld too.
        body2 = copy.deepcopy(body)
        body2["top"]["conclusion"][0]["text"] += " SR では {{num:%s:numeric.value}}。" % kn3
        body2["top"]["conclusion"][0]["claim_ids"].append(kn3)
        top2 = self.render(w, art, body2, "cq").pages["index.html"]
        self.assertIn(f'data-claim-id="{kn3}" data-field="numeric.value" data-withheld="disagree"', top2)
        self.assertEqual(nums(top2, kn3), [])

    @NO_FIGURES
    def test_harm_insufficiency_goes_into_caveats_automatically(self):
        w, art, body = cq(self.tmp)
        top = self.render(w, art, body, "cq").pages["index.html"]
        caveats = top.split('data-slot="caveats"')[1].split("</section>")[0]
        self.assertIn('class="harm-insufficient" data-caveat="harm-insufficient"', caveats)
        self.assertIn("害の情報は不足", caveats)
        self.assertIn("H2", caveats)
        # All met -> no harm caveat.
        art2 = copy.deepcopy(art)
        for item in art2["disclosure"]["e"]["items"]:
            item["passed"] = True
        top2 = self.render(w, art2, body, "cq").pages["index.html"]
        self.assertNotIn("害の情報は不足", top2)

    @NO_FIGURES
    def test_empty_optional_slot_has_no_heading_and_is_disclosed(self):
        w, art, body = criteria(self.tmp)
        top = self.render(w, art, body, "criteria").pages["index.html"]
        self.assertNotIn('data-slot="key_numbers"', top)
        self.assertNotIn("<h2>キーナンバー</h2>", top)
        self.assertIn('data-omitted-slot="キーナンバー"', top)
        self.assertIn('data-slot="japan_box"', top)
        omitted = [s["slot"] for s in art["disclosure"]["b"]["omitted_slots"]]
        self.assertEqual(omitted, ["key_numbers"])
        # Caveats with nothing to say show 「特記なし」.
        self.assertIn('data-caveat="none">特記なし', top)
        self.assertIn("該当なし", top.split('data-caveat="japan_status"')[1][:200])

    @NO_FIGURES
    def test_citations_and_reference_list_are_one_to_one(self):
        for maker, kind in ((cq, "cq"), (criteria, "criteria")):
            w, art, body = maker(self.tmp / kind)
            rendered = self.render(w, art, body, kind)
            for path, html in rendered.pages.items():
                cited = {int(n) for n in re.findall(r'data-cite="(\d+)"', html)}
                listed = {int(n) for n in re.findall(r'data-ref="(\d+)"', html)}
                self.assertEqual(cited, listed, f"{kind} {path}")
            top = rendered.pages["index.html"]
            listed_top = [int(n) for n in re.findall(r'data-ref="(\d+)"', top)]
            self.assertEqual(listed_top, sorted(listed_top))
            self.assertEqual(listed_top, list(range(1, len(listed_top) + 1)))
            self.assertTrue(SC.check_citations(art, rendered)["passed"])

    @NO_FIGURES
    def test_key_numbers_show_absolute_values_and_misread_flags(self):
        w, art, body = cq(self.tmp)
        top = self.render(w, art, body, "cq").pages["index.html"]
        kn = top.split('data-slot="key_numbers"')[1].split("</section>")[0]
        self.assertIn('data-field="numeric.arms.0.rate" data-value="0.05"', kn)       # absolute from arms
        self.assertIn('data-absolute="unavailable">絶対値は、確認した原文の範囲に記載なし', kn)  # explicit (D-131)
        self.assertIn(f'data-absolute-claim-id="{w.cid("abs1")}"', kn)               # linked absolute
        self.assertIn("計算値", kn)                                                  # derived_from
        self.assertIn("サブグループ解析", kn)
        self.assertIn("post-hoc 解析", kn)

    @NO_FIGURES
    def test_absolute_unavailable_note_wording_d131(self):
        # D-131 (B-2): the machine only knows the source text it read, so the note says so.
        w, art, body = cq(self.tmp)
        flagged = [b for b in body["top"]["key_numbers"] if b.get("absolute_unavailable")]
        self.assertEqual(len(flagged), 1)
        rendered = self.render(w, art, body, "cq")
        kn = rendered.pages["index.html"].split('data-slot="key_numbers"')[1].split("</section>")[0]
        notes = re.findall(r'data-absolute="unavailable">([^<]*)<', kn)
        self.assertEqual(notes, ["絶対値は、確認した原文の範囲に記載なし"])
        for path, html in rendered.pages.items():
            self.assertNotIn("原典に記載なし", html, path)

    @NO_FIGURES
    def test_header_freshness_and_sources_module(self):
        w, art, body = cq(self.tmp)
        rendered = self.render(w, art, body, "cq")
        top = rendered.pages["index.html"]
        header = top.split('data-meta="header"')[1].split("</div>")[0]
        self.assertIn("高血圧治療ガイドライン 2019年版（2019年）", header)
        self.assertIn("取得時点（2026-11-20）で最新確認、以後未確認", header)
        self.assertIn("最終改訂: 2026-11-20", header)
        src = rendered.pages["sources/index.html"]
        for label in ("最新確認済み（2026-11-25）", "鮮度不明", "新版あり", "A（一次）", "B（二次）"):
            self.assertIn(label, src)
        self.assertIn("版履歴", rendered.pages["revisions/index.html"])
        self.assertIn("新規作成", rendered.pages["revisions/index.html"])
        self.assertIn("https://example.org/paywalled", rendered.pages["unreached/index.html"])
        self.assertIn("有料", rendered.pages["unreached/index.html"])

    @NO_FIGURES
    def test_long_quote_is_cut_to_limit(self):
        w, art, body = cq(self.tmp)
        snp = copy.deepcopy(w.r["snp_c1"])
        snp["text"] = "あ" * 400
        from harness import util
        snp["hash"] = util.sha256_text(snp["text"])
        w.writer.update(snp)
        top = self.render(w, art, body, "cq").pages["index.html"]
        quote = re.search(r'data-ref="1">.*?<q>(.*?)</q>', top).group(1)
        self.assertLessEqual(len(quote), 200)

    @NO_FIGURES
    def test_index_entries_and_no_internal_information(self):
        w, art, body = cq(self.tmp)
        rendered = self.render(w, art, body, "cq")
        terms = {(e["term"], e["kind"]) for e in rendered.index_entries}
        self.assertIn(("薬剤X は脳卒中を減らすか", "title"), terms)
        self.assertIn(("高血圧", "entity"), terms)
        self.assertIn(("hypertension", "entity"), terms)
        self.assertIn(("HTN", "alias"), terms)
        for html in rendered.pages.values():
            self.assertNotIn(W.JOB, html)
            self.assertNotRegex(html, r"job_[0-9a-f]{16}")
        self.assertTrue(SC.check_public(rendered)["passed"])

    @NO_FIGURES
    def test_site_builder_accepts_rendered_article(self):
        from harness.config import load_config
        from harness.site.builder import build
        from harness import util
        config = load_config(util.ROOT / "config" / "sfmh.toml")
        w, art, body = cq(self.tmp / "a")
        w2, art2, body2 = criteria(self.tmp / "b")
        r1 = render_article(art, body, w.view(), config, type_def=W.type_def("cq"))
        r2 = render_article(art2, body2, w2.view(), config, type_def=W.type_def("criteria"))
        report = build(self.tmp / "site", [r1, r2], config, self.tmp / "manifest.json")
        self.assertTrue(report.ok, report.errors)
        self.assertTrue((self.tmp / "site" / "a" / W.CQ_SLUG / "gl-compare" / "index.html").exists())


if __name__ == "__main__":
    unittest.main()


class CitationMarkerStyleTests(unittest.TestCase):
    """Citation markers render as a compact superscript [1] / [1,2] (owner's visual review of PL-1)."""

    @NO_FIGURES
    def test_marker_markup_is_compact(self):
        with tempfile.TemporaryDirectory() as tmp:
            w, art, body = cq(tmp)
            out = render_article(art, body, w.view(), W.config(), type_def=W.type_def("cq"))
            html = "".join(out.pages.values())
            sups = re.findall(r'<sup class="cite">(.*?)</sup>', html)
            self.assertTrue(sups)
            for s in sups:
                self.assertRegex(s, r'^\[(<a href="#ref-\d+" data-cite="\d+">\d+</a>|<span data-cite="\?">\?</span>)'
                                    r'(,(<a href="#ref-\d+" data-cite="\d+">\d+</a>|<span data-cite="\?">\?</span>))*\]$')

    def test_css_overrides_tap_target_for_cite_links(self):
        css = (R.TEMPLATE_DIR.parent / "site" / "static" / "sfmh.css").read_text(encoding="utf-8")
        rule = re.search(r"\.cite a \{([^}]*)\}", css)
        self.assertIsNotNone(rule, ".cite a rule missing: global a{min-width:44px} would stretch [1]")
        for decl in ("display: inline", "min-width: 0", "min-height: 0", "padding: 0"):
            self.assertIn(decl, rule.group(1))
        self.assertRegex(re.search(r"\.cite \{([^}]*)\}", css).group(1), r"letter-spacing: 0")
