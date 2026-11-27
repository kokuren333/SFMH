import unittest

from harness.figures import check_figures, effect_chart
from tests.test_figures_effect import effect_claim


class FigureCheckTests(unittest.TestCase):
    def setUp(self):
        self.claim = effect_claim()
        self.cid = self.claim["id"]
        self.claims = {self.cid: self.claim}

    def markup(self, content="0.8", field="numeric.value", value="0.8", tag="text"):
        return f'<{tag} data-claim-id="{self.cid}" data-field="{field}" data-value="{value}">{content}</{tag}>'

    def test_exact_match_and_equivalent_decimal(self):
        for content, value in (("0.8", ".80"), ("8e-1", ".8"), ("０．８", "0.8")):
            self.assertEqual(check_figures(self.markup(content, value=value), self.claims), [])
        self.assertEqual(check_figures("<p>Ordinary text</p>", {}), [])

    def test_unknown_claim_in_numeric_node_item_and_edge(self):
        for html in (self.markup(), f'<g data-claim-id="{self.cid}"></g>', f'<g data-from-claim-id="{self.cid}"></g>'):
            self.assertTrue(check_figures(html, {}))

    def test_nonexistent_null_and_nonnumeric_fields(self):
        for field in ("numeric.missing", "numeric.unit", "numeric.value.extra", "text"):
            self.assertTrue(check_figures(self.markup(field=field), self.claims))
        self.claim["numeric"]["ci_low"] = None
        self.assertTrue(check_figures(self.markup(field="numeric.ci_low"), self.claims))
        self.claim["numeric"]["value"] = "未到達"
        self.assertTrue(check_figures(self.markup(), self.claims))

    def test_attribute_mismatch_and_missing_provenance(self):
        for html in (self.markup(value="0.9"), '<text data-value="0.8">0.8</text>',
                     f'<text data-claim-id="{self.cid}" data-field="numeric.value">0.8</text>'):
            self.assertTrue(check_figures(html, self.claims))

    def test_text_only_tamper_empty_extra_and_nested_labels(self):
        for content in ("0.9", "", "0.8 999", "NaN", "Infinity", "<tspan>0.9</tspan>"):
            for tag in ("text", "span", "td"):
                self.assertTrue(check_figures(self.markup(content, tag=tag), self.claims), (content, tag))
        self.assertEqual(check_figures(self.markup("<tspan>0.</tspan><tspan>8</tspan>"), self.claims), [])

    def test_unclosed_label_still_checked_and_html_voids_handled(self):
        self.assertTrue(check_figures(self.markup("0.9").replace("</text>", ""), self.claims))
        self.assertEqual(check_figures('<br><hr>' + self.markup(), self.claims), [])

    def test_nonfinite_and_precision_differences_cannot_pass(self):
        for value in ("NaN", "Infinity", "-Infinity", "0.80000000000000000001"):
            self.assertTrue(check_figures(self.markup(value, value=value), self.claims))

    def test_nested_arm_fields_use_claim_payload_not_geometry(self):
        self.claim["numeric"]["arms"] = [{"label": "合成群", "events": 8}]
        self.assertEqual(check_figures(self.markup("8", field="numeric.arms.0.events", value="8"), self.claims), [])
        self.assertTrue(check_figures(self.markup("9", field="numeric.arms.0.events", value="9"), self.claims))
        self.assertTrue(check_figures(self.markup("8", field="numeric.arms.2.events", value="8"), self.claims))

    def test_disagree_numeric_markup_rejected(self):
        self.claim["double_extraction"]["status"] = "disagree"
        self.assertTrue(check_figures(self.markup(), self.claims))

    def test_alternative_visible_number_tamper_and_ci_tamper(self):
        fig = effect_chart([self.claim], title="例", entity_names={})
        table = fig.table_html.replace('>0.8</span>', '>0.9</span>', 1)
        self.assertNotEqual(table, fig.table_html)
        self.assertTrue(check_figures(table, self.claims))
        svg = fig.svg.replace('data-value="0.6"', 'data-value="0.7"', 1)
        self.assertTrue(check_figures(svg, self.claims))

    def test_results_are_deterministic_and_unique(self):
        html = self.markup(value="0.9") * 2
        a = check_figures(html, self.claims)
        self.assertEqual(a, check_figures(html, self.claims))
        self.assertEqual(len(a), len(set(a)))
