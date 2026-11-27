import copy
import unittest
from xml.etree import ElementTree as ET

from harness.figures import Figure, check_figures, effect_chart
from tools.figure_preview import synthetic_claims


def effect_claim(measure="RR", value=.8, low=.6, high=1.1):
    claims, _, _ = synthetic_claims()
    c = copy.deepcopy(next(c for c in claims if c["claim_type"] == "key_number"))
    c["numeric"].update(measure=measure, value=value, ci_low=low, ci_high=high)
    return c


class EffectTests(unittest.TestCase):
    def render(self, claims):
        return effect_chart(claims, title="試験の効果量", entity_names={})

    def test_contract_and_provenance_match(self):
        c = effect_claim()
        fig = self.render([c])
        self.assertIsInstance(fig, Figure)
        self.assertEqual(fig.kind, "effect_chart")
        self.assertEqual(fig.claim_ids, [c["id"]])
        self.assertEqual(check_figures(fig.svg + fig.table_html, {c["id"]: c}), [])
        root = ET.fromstring(fig.svg)
        nodes = list(root.iter())
        for field in ("value", "ci_low", "ci_high"):
            elements = [n for n in nodes if n.get("data-field") == "numeric." + field]
            self.assertGreaterEqual(len(elements), 2)
            for n in elements:
                self.assertEqual(n.get("data-claim-id"), c["id"])
                self.assertEqual(float(n.get("data-value")), c["numeric"][field])

    def test_claim_change_changes_svg_and_old_figure_fails(self):
        old = effect_claim()
        new = copy.deepcopy(old)
        new["numeric"]["value"] = .9
        before, after = self.render([old]), self.render([new])
        self.assertNotEqual(before.svg, after.svg)
        self.assertNotEqual(before.table_html, after.table_html)
        self.assertTrue(check_figures(before.svg, {new["id"]: new}))

    def test_svg_data_value_tamper_fails(self):
        c = effect_claim()
        fig = self.render([c])
        tampered = fig.svg.replace('data-value="0.8"', 'data-value="0.9"', 1)
        self.assertNotEqual(fig.svg, tampered)
        self.assertTrue(check_figures(tampered, {c["id"]: c}))

    def test_visible_number_only_tamper_fails(self):
        c = effect_claim()
        fig = self.render([c])
        tampered = fig.svg.replace('>0.8</text>', '>0.9</text>', 1)
        self.assertNotEqual(tampered, fig.svg)
        self.assertTrue(any("label mismatch" in p for p in check_figures(tampered, {c["id"]: c})))

    def test_log_axis_is_logarithmic_for_each_relative_measure(self):
        for measure in ("RR", "HR", "OR", "リスク比", "hazard ratio"):
            with self.subTest(measure=measure):
                c = effect_claim(measure, 1, .25, 4)
                root = ET.fromstring(self.render([c]).svg)
                self.assertEqual(root.get("data-scale"), "log")
                ref = next(n for n in root.iter() if n.get("data-reference"))
                self.assertEqual(ref.get("data-reference"), "1")
                point = next(n for n in root.iter() if n.tag.endswith("circle"))
                endpoints = {n.get("data-field"): float(n.get("x1")) for n in root.iter() if n.get("data-field") in {"numeric.ci_low", "numeric.ci_high"} and n.tag.endswith("line")}
                self.assertAlmostEqual(float(point.get("cx")), (endpoints["numeric.ci_low"] + endpoints["numeric.ci_high"]) / 2, places=2)
                self.assertEqual(point.get("cx"), ref.get("x1"))

    def test_difference_axis_is_linear_and_zero_reference(self):
        for measure in ("絶対リスク差", "平均差", "MD", "RD"):
            with self.subTest(measure=measure):
                c = effect_claim(measure, -2, -4, 0)
                root = ET.fromstring(self.render([c]).svg)
                self.assertEqual(root.get("data-scale"), "linear")
                self.assertIn('data-reference="0"', self.render([c]).svg)
                xs = {n.get("data-field"): float(n.get("x1")) for n in root.iter() if n.tag.endswith("line") and n.get("data-field")}
                p = next(n for n in root.iter() if n.tag.endswith("circle"))
                self.assertAlmostEqual(float(p.get("cx")), (xs["numeric.ci_low"] + xs["numeric.ci_high"]) / 2, places=2)

    def test_mixed_measures_and_units_get_separate_panels(self):
        claims = []
        for i, (measure, unit) in enumerate((("RR", None), ("OR", None), ("平均差", "点"), ("平均差", "秒"))):
            c = effect_claim(measure)
            c["id"] = f"clm_{i:016x}"
            c["numeric"]["unit"] = unit
            claims.append(c)
        fig = self.render(claims)
        self.assertEqual(fig.svg.count("<svg"), 4)

    def test_no_interval_is_point_only_and_disclosed(self):
        for low, high in ((None, None), (.6, None), (None, 1.1)):
            c = effect_claim(low=low, high=high)
            fig = self.render([c])
            self.assertIn("信頼区間の記載なし", fig.table_html)
            self.assertIn("<circle", fig.svg)
            self.assertNotIn('data-field="numeric.ci_', fig.svg)

    def test_disagree_appears_only_as_non_numeric_disclosure(self):
        c = effect_claim()
        c["double_extraction"]["status"] = "disagree"
        fig = self.render([c])
        self.assertNotIn(c["id"], fig.svg)
        self.assertNotIn("<circle", fig.svg)
        self.assertIn("数値不一致のため非表示", fig.table_html)
        self.assertIn(c["id"], fig.table_html)
        self.assertNotIn("data-value", fig.table_html)
        self.assertEqual(check_figures(fig.svg + fig.table_html, {c["id"]: c}), [])

    def test_invalid_and_text_values_are_disclosed_without_fake_points(self):
        for value, low, high in ((0, None, None), (-1, None, None), ("未到達", None, None), (.8, 1, 2), (.8, 0, 2)):
            with self.subTest(value=value, low=low):
                c = effect_claim(value=value, low=low, high=high)
                fig = self.render([c])
                self.assertNotIn("<circle", fig.svg)
                self.assertIn("非表示", fig.table_html)

    def test_numeric_strings_and_precision_preserved(self):
        c = effect_claim(value="0.81234567890123456789")
        fig = self.render([c])
        self.assertIn('data-value="0.81234567890123456789"', fig.svg)
        self.assertEqual(check_figures(fig.svg + fig.table_html, {c["id"]: c}), [])

    def test_entity_labels_are_outcome_and_comparison(self):
        claims, names, _ = synthetic_claims()
        fig = effect_chart(claims, title="例", entity_names=names)
        self.assertIn("合成アウトカム", fig.svg)
        self.assertIn("合成介入 A 対 合成比較 B", fig.table_html)

    def test_canonical_deterministic_nonmutating_and_deduplicated(self):
        claims, names, _ = synthetic_claims()
        before = copy.deepcopy(claims)
        a = effect_chart(claims, title="例", entity_names=names)
        b = effect_chart(list(reversed(claims)), title="例", entity_names=dict(reversed(list(names.items()))))
        self.assertEqual(a, b)
        self.assertEqual(claims, before)
        self.assertEqual(self.render([claims[0], claims[0]]), self.render([claims[0]]))
        c = copy.deepcopy(claims[0])
        c["numeric"]["value"] = 99
        with self.assertRaises(ValueError):
            self.render([claims[0], c])

    def test_responsive_viewbox_font_floor_and_geometry_rounding(self):
        c = effect_claim()
        fig = self.render([c])
        root = ET.fromstring(fig.svg)
        self.assertEqual(root.get("width"), "100%")
        self.assertEqual(root.get("viewBox").split()[2], "280")
        self.assertIsNone(root.get("height"))
        for node in root.iter():
            if node.tag.endswith("text"):
                self.assertIn("font-size:max(16px, var(--fs-small))", node.get("style"))
                self.assertGreaterEqual(16 * 233 / 280, 12)
            for k in ("x", "y", "x1", "x2", "y1", "y2", "cx", "cy"):
                if node.get(k):
                    self.assertRegex(node.get(k), r"^-?\d+(?:\.\d{1,2})?$")

    def test_unknown_measure_uses_linear_axis_without_invented_null(self):
        fig = self.render([effect_claim("感度")])
        self.assertIn('data-scale="linear"', fig.svg)
        self.assertNotIn("data-reference", fig.svg)

    def test_no_external_resources_and_alternative(self):
        fig = self.render([effect_claim()])
        self.assertIn('<details class="fig-alt">', fig.table_html)
        self.assertIn("fig-table--stack", fig.table_html)
        self.assertNotRegex(fig.svg + fig.table_html, r"(?:href|src)=|<image|<script|<link|url\(")
        self.assertNotIn("warning", fig.svg + fig.table_html)
        self.assertNotRegex(fig.svg, r'(?i)(?:fill|stroke)="(?!var\(|none)[^\"]+"')

    def test_empty_and_unrelated_claims(self):
        fig = self.render([])
        self.assertIn("対象の key_number claim なし", "".join(ET.fromstring(fig.svg).itertext()))
        self.assertIn("<details", fig.table_html)
        self.assertEqual(fig.claim_ids, [])
        self.assertEqual(self.render([{"claim_type": "background"}]), fig)
