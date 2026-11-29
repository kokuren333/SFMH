"""D-72: values that are not numbers never bring the article render down (COND1 job_996ac0bc13590ab2).

The S8 render failed on a key_number claim whose ``numeric.quantities`` held "少なくとも6" (ヶ月間)
and "無期限". Such observations are left out of the drawing (never noted inside the SVG, never
converted), stay in the figure's table in the source wording, and are recorded in the render
diagnostics. A figure with nothing drawable is shown as its table; a figure whose drawing raises
is replaced by its fallback table. Gate rules (MC-11, MC-2) are unchanged.
"""

import copy
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from harness.figures import (Figure, check_figures, course_timeline, effect_chart, evidence_timeline)
from harness.gate import checks as C
from harness.write import render as R
from harness.write import render_article
from tests.fixtures_write import world as W

STENT_SNIPPET = ("TAXUSエクスプレス2ステント留置患者では、アスピリンを無期限に投与し、"
                 "チクロピジン塩酸塩製剤を術後少なくとも6ヶ月間投与すること。")


def stent_numeric() -> dict:
    """The numeric payload of clm_7eb7991fef41c9ba (same shape and values)."""
    return {"arms": [], "ci_high": None, "ci_level": None, "ci_low": None, "follow_up": None,
            "measure": "投与期間の推奨・投与期間の下限", "population": "TAXUSエクスプレス2ステントを留置した患者",
            "quantities": [
                {"analysis_set": None, "label": "チクロピジン塩酸塩製剤の推奨投与期間", "reason": None,
                 "stage": "not_applicable", "unit": "ヶ月間", "value": "少なくとも6"},
                {"analysis_set": None, "label": "アスピリン製剤の投与期間", "reason": None,
                 "stage": "not_applicable", "unit": None, "value": "無期限"}],
            "stage": "not_applicable", "unit": None, "value": "術後少なくとも6ヶ月間"}


def stent_claim(cid="clm_stent") -> dict:
    return {"id": cid, "claim_type": "key_number", "text": "ステント留置後の抗血小板薬の投与期間。",
            "entities": [], "evidence": [], "double_extraction": {"status": "not_applicable"},
            "numeric": stent_numeric()}


def rr_claim(cid="clm_rr", value=.8, low=.6, high=1.1) -> dict:
    return {"id": cid, "claim_type": "key_number", "text": "相対リスク。", "entities": [], "evidence": [],
            "double_extraction": {"status": "agree"},
            "numeric": {"measure": "RR", "value": value, "ci_low": low, "ci_high": high, "ci_level": 95,
                        "unit": None, "follow_up": None, "arms": []}}


def verified(_claim):
    return True


class EffectChartTests(unittest.TestCase):
    def test_stent_claim_is_left_out_of_the_drawing_and_kept_in_the_table(self):
        c = stent_claim()
        fig = effect_chart([c], title="効果量", entity_names={}, text_verified=verified)
        # The panel is drawn as before (existing "描画可能な数値なし" panel), without a point.
        self.assertTrue(fig.drawn)
        self.assertIn("描画可能な数値なし", fig.svg)
        self.assertNotIn("<circle", fig.svg)
        self.assertNotIn(c["id"], fig.svg)
        self.assertNotIn("少なくとも6", fig.svg)
        for html in (fig.table_html,):
            self.assertIn("少なくとも6", html)
            self.assertIn("無期限", html)
            self.assertNotIn('data-value="少なくとも6"', html)
            self.assertNotIn('data-value="無期限"', html)
        self.assertEqual(check_figures(fig.table_html, {c["id"]: c}), [])
        fields = {(o["claim_id"], o["field"], o["reason"]) for o in fig.omitted}
        self.assertIn((c["id"], "numeric.quantities.0.value", "quantity_value_not_numeric"), fields)
        self.assertIn((c["id"], "numeric.quantities.1.value", "quantity_value_not_numeric"), fields)
        self.assertIn((c["id"], "numeric.value", "value_not_numeric_shown_in_table"), fields)
        by_field = {o["field"]: o["value"] for o in fig.omitted}
        self.assertEqual(by_field["numeric.quantities.0.value"], "少なくとも6")
        self.assertEqual(by_field["numeric.quantities.1.value"], "無期限")

    def test_unverified_text_value_is_not_shown_and_does_not_raise(self):
        c = stent_claim()
        fig = effect_chart([c], title="効果量", entity_names={})
        self.assertNotIn("<circle", fig.svg)
        self.assertIn("数値として描画できないため非表示", fig.table_html)
        self.assertEqual(check_figures(fig.table_html, {c["id"]: c}), [])

    def test_numeric_points_are_drawn_as_before_next_to_a_left_out_claim(self):
        rr, odd = rr_claim(), stent_claim()
        alone = effect_chart([rr], title="効果量", entity_names={})
        mixed = effect_chart([rr, odd], title="効果量", entity_names={}, text_verified=verified)
        self.assertTrue(mixed.drawn)
        self.assertIn(alone.svg, mixed.svg)  # the numeric panel is unchanged
        self.assertNotIn(odd["id"], mixed.svg)
        self.assertEqual(mixed.svg.count("<circle"), 1)
        self.assertIn(odd["id"], mixed.table_html)
        self.assertIn("無期限", mixed.table_html)
        self.assertEqual(alone.omitted, [])
        self.assertEqual(check_figures(mixed.svg + mixed.table_html, {rr["id"]: rr, odd["id"]: odd}), [])

    def test_numeric_value_with_a_text_quantity_keeps_its_point(self):
        c = rr_claim()
        c["numeric"]["quantities"] = [{"label": "追跡期間", "value": "少なくとも6", "unit": "ヶ月間"},
                                      {"label": "解析対象", "value": 120, "unit": "人"}]
        fig = effect_chart([c], title="効果量", entity_names={})
        self.assertTrue(fig.drawn)
        self.assertIn("<circle", fig.svg)
        self.assertIn("少なくとも6", fig.table_html)
        self.assertIn('data-field="numeric.quantities.1.value" data-value="120"', fig.table_html)
        self.assertEqual(check_figures(fig.svg + fig.table_html, {c["id"]: c}), [])
        self.assertEqual([o["field"] for o in fig.omitted], ["numeric.quantities.0.value"])

    def test_text_ci_level_is_shown_verbatim(self):
        c = rr_claim()
        c["numeric"]["ci_level"] = "95%"
        fig = effect_chart([c], title="効果量", entity_names={})
        self.assertIn("<circle", fig.svg)
        self.assertIn("95%", fig.table_html)
        self.assertNotIn("95%%", fig.table_html)
        self.assertEqual(check_figures(fig.svg + fig.table_html, {c["id"]: c}), [])

    def test_deterministic_and_nonmutating(self):
        claims = [rr_claim(), stent_claim()]
        before = copy.deepcopy(claims)
        a = effect_chart(claims, title="効果量", entity_names={}, text_verified=verified)
        b = effect_chart(list(reversed(claims)), title="効果量", entity_names={}, text_verified=verified)
        self.assertEqual(a, b)
        self.assertEqual(claims, before)


class TimelineTests(unittest.TestCase):
    def test_course_timeline_without_numbers_is_not_drawn(self):
        c = dict(stent_claim(), claim_type="background")
        fig = course_timeline([c], title="経過", entity_names={})
        self.assertFalse(fig.drawn)
        self.assertEqual(fig.svg, "")
        self.assertIn(c["text"], fig.primary_table)
        self.assertEqual(fig.omitted[0]["reason"], "value_not_numeric")

    def test_evidence_timeline_mixed_keeps_year_points(self):
        year = {"id": "clm_y", "claim_type": "background", "text": "試験の発表。", "entities": [],
                "numeric": {"value": 2019, "unit": "年"}}
        odd = dict(stent_claim(), claim_type="background")
        fig = evidence_timeline([year, odd], title="歴史", entity_names={})
        self.assertTrue(fig.drawn)
        self.assertIn('data-value="2019"', fig.svg)
        self.assertNotIn(odd["id"], fig.svg)
        self.assertEqual([o["claim_id"] for o in fig.omitted], [odd["id"]])


def cq_with_stent(tmp: Path, *, only_stent: bool = False):
    w = W.cq_world(tmp)
    w.snippet("stent", "label", STENT_SNIPPET)
    w.claim("stent", "key_number", ["stent"], [("drugx", "intervention")],
            text="TAXUSエクスプレス2ステント留置患者には、アスピリンを無期限に投与し、"
                 "チクロピジン塩酸塩製剤を術後少なくとも6ヶ月間投与することが推奨されている。",
            numeric=stent_numeric(), double_extraction={"status": "not_applicable"},
            misread=dict(W.MISREAD))
    body = W.cq_body(w)
    block = body["modules"]["effect"]["blocks"][1]
    block["claim_ids"] = [w.cid("stent")] if only_stent else block["claim_ids"] + [w.cid("stent")]
    body["modules"]["effect"]["blocks"].append({"type": "claim", "text": "ステント留置後の投与期間。",
                                                "claim_ids": [w.cid("stent")]})
    art, body = W.build_article(w, body, type_id="cq", slug=W.CQ_SLUG, title="薬剤X は脳卒中を減らすか",
                                subject="htn", s5=W.cq_s5())
    return w, art, body


def figures_of(html: str) -> list[str]:
    return C._FIGURE_RE.findall(html)


class RenderArticleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def render(self, w, art, body, diagnostics=None):
        return render_article(art, body, w.view(), W.config(), type_def=W.type_def("cq"), diagnostics=diagnostics)

    def test_stent_claim_does_not_break_the_render(self):
        w, art, body = cq_with_stent(self.tmp)
        diag = []
        rendered = self.render(w, art, body, diag)
        page = rendered.pages["effect/index.html"]
        sid = w.cid("stent")
        figs = figures_of(page)
        self.assertEqual(len(figs), 1)
        svg = figs[0][figs[0].index("<svg"):figs[0].index("<details>")]
        self.assertIn("<circle", svg)              # the numeric claims are drawn as before
        self.assertNotIn(sid, svg)                 # the stent claim is not a point
        self.assertIn("少なくとも6", figs[0])       # ... but stays in the table, verbatim
        self.assertIn("無期限", figs[0])
        self.assertEqual(C.check_figure_values(rendered, w.view())["details"], [])
        omitted = [d for d in diag if d["kind"] == "figure_points_omitted"]
        self.assertEqual(len(omitted), 1)
        self.assertEqual(omitted[0]["page"], "effect/index.html")
        self.assertIn((sid, "numeric.quantities.0.value"),
                      {(o["claim_id"], o["field"]) for o in omitted[0]["omitted"]})
        # The claim keeps its source wording outside the figure (module text, payload in a table).
        outside = page.replace(figs[0], "")
        self.assertIn("ステント留置後の投与期間", outside)

    def test_render_without_diagnostics_argument_is_unchanged(self):
        w, art, body = cq_with_stent(self.tmp)
        a = self.render(w, art, body)
        b = self.render(w, art, body, [])
        self.assertEqual(a, b)

    def test_only_a_left_out_claim_keeps_the_existing_empty_panel(self):
        w, art, body = cq_with_stent(self.tmp, only_stent=True)
        diag = []
        rendered = self.render(w, art, body, diag)
        figs = figures_of(rendered.pages["effect/index.html"])
        self.assertEqual(len(figs), 1)
        self.assertIn("<svg", figs[0])
        self.assertIn("描画可能な数値なし", figs[0])
        self.assertNotIn("<circle", figs[0])
        self.assertIn("無期限", figs[0])
        self.assertNotIn("figure_replaced_by_table", [d["kind"] for d in diag])
        self.assertEqual(C.check_figure_values(rendered, w.view())["details"], [])

    def test_figure_without_any_panel_is_shown_as_its_table(self):
        def empty(claims, **_k):
            return Figure("effect_chart", "", "<details>alt</details>", [c["id"] for c in claims],
                          drawn=False, primary_table='<table class="fig-table"><caption>t</caption></table>')

        fake = types.ModuleType("fake_figures_d72e")
        fake.effect_chart = empty
        with mock.patch.dict(sys.modules, {"fake_figures_d72e": fake}),                 mock.patch.object(R, "FIGURES_MODULE", "fake_figures_d72e"):
            w, art, body = cq_with_stent(self.tmp, only_stent=True)
            diag = []
            rendered = self.render(w, art, body, diag)
        figs = figures_of(rendered.pages["effect/index.html"])
        self.assertEqual(len(figs), 1)
        self.assertIn('data-figure-table-only="true"', figs[0])
        self.assertIn('<table class="fig-table"><caption>t</caption></table>', figs[0])
        self.assertNotIn("<svg", figs[0])
        self.assertNotIn("準備中", figs[0])
        self.assertIn({"kind": "figure_replaced_by_table", "reason": "no_drawable_point"},
                      [{k: d.get(k) for k in ("kind", "reason")} for d in diag])

    def test_any_value_error_of_a_figure_is_replaced_by_its_table(self):
        import harness.figures as real

        def boom(*_a, **_k):
            raise ValueError("Expected a finite numeric scalar")

        def key_error(*_a, **_k):
            raise KeyError("direction")

        fake = types.ModuleType("fake_figures_d72")
        for name in ("criteria_flowchart", "certainty_matrix", "mechanism_diagram", "course_timeline",
                     "evidence_timeline", "check_figures"):
            setattr(fake, name, getattr(real, name))
        fake.effect_chart = boom
        fake.guideline_compare = key_error
        with mock.patch.dict(sys.modules, {"fake_figures_d72": fake}), \
                mock.patch.object(R, "FIGURES_MODULE", "fake_figures_d72"):
            w, art, body = cq_with_stent(self.tmp)
            diag = []
            with self.assertLogs(R.log, "WARNING") as logs:
                rendered = self.render(w, art, body, diag)
        self.assertEqual(len(logs.records), 2)
        page = rendered.pages["effect/index.html"]
        figs = figures_of(page)
        self.assertEqual(len(figs), 1)
        self.assertIn('data-figure-table-only="true"', figs[0])
        self.assertNotIn("<svg", figs[0])
        self.assertIn("無期限", figs[0])
        self.assertNotIn('data-value="無期限"', figs[0])
        self.assertIn('data-field="numeric.value" data-value="0.8"', figs[0])  # numbers keep provenance
        errors = [d for d in diag if d.get("reason") == "figure_error"]
        self.assertEqual({d["figure"] for d in errors}, {"effect_chart", "guideline_compare"})
        self.assertTrue(all(d["error"].startswith(("ValueError", "KeyError")) for d in errors))
        self.assertEqual(C.check_figure_values(rendered, w.view())["details"], [])

    def test_programming_errors_are_not_swallowed(self):
        def bug(*_a, **_k):
            raise NameError("bug")

        fake = types.ModuleType("fake_figures_d72b")
        fake.effect_chart = bug
        with mock.patch.dict(sys.modules, {"fake_figures_d72b": fake}), \
                mock.patch.object(R, "FIGURES_MODULE", "fake_figures_d72b"):
            w, art, body = cq_with_stent(self.tmp)
            with self.assertRaises(NameError):
                self.render(w, art, body)

    def test_figure_dataclass_defaults_keep_old_constructor(self):
        fig = Figure("effect_chart", "<svg></svg>", "<table></table>", [])
        self.assertTrue(fig.drawn)
        self.assertEqual((fig.omitted, fig.primary_table), ([], ""))


if __name__ == "__main__":
    unittest.main()


class S8DiagnosticsTests(unittest.TestCase):
    """S8 keeps going when a figure cannot be drawn and records why (gate rules unchanged)."""

    def setUp(self):
        from tests.test_gate_stages import StageBase
        self.base = StageBase("run_s8")
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)

    def test_figure_error_is_recorded_in_the_s8_output(self):
        def boom(*_a, **_k):
            raise ValueError("Expected a finite numeric scalar")

        fake = types.ModuleType("fake_figures_d72s8")
        for name in ("effect_chart", "criteria_flowchart", "guideline_compare", "certainty_matrix",
                     "mechanism_diagram", "course_timeline", "evidence_timeline"):
            setattr(fake, name, boom)
        with mock.patch.dict(sys.modules, {"fake_figures_d72s8": fake}), \
                mock.patch.object(R, "FIGURES_MODULE", "fake_figures_d72s8"), \
                self.assertLogs(R.log, "WARNING"):
            out = self.base.run_s8()
        diags = out.get("render_diagnostics") or []
        self.assertTrue(diags)
        self.assertTrue(all(d["kind"] == "figure_replaced_by_table" and d["reason"] == "figure_error"
                            for d in diags))
        mc11 = next(c for c in out["checks"] if c["id"] == "MC-11")
        self.assertTrue(mc11["passed"], mc11)

    def test_clean_render_adds_no_key(self):
        out = self.base.run_s8()
        self.assertNotIn("render_diagnostics", out)
