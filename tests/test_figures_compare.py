import copy
import unittest
from html.parser import HTMLParser

from harness.figures import check_figures, guideline_compare
from tools.figure_preview import synthetic_claims


class _Cells(HTMLParser):
    def __init__(self):
        super().__init__()
        self.cells = []
        self.side = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "td":
            self.side = a["data-label"]
        if "data-claim-id" in a:
            self.cells.append((a["data-claim-id"], self.side))


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        all_claims, self.names, self.labels = synthetic_claims()
        self.claims = [c for c in all_claims if c["claim_type"] == "recommendation"]

    def render(self, claims=None, labels=None):
        return guideline_compare(self.claims if claims is None else claims, title="比較", source_labels=self.labels if labels is None else labels, entity_names=self.names)

    def test_html_table_jp_foreign_cells_and_all_metadata_unpooled(self):
        fig = self.render()
        self.assertEqual(fig.svg, "")
        self.assertEqual(fig.kind, "guideline_compare")
        self.assertEqual(fig.table_html.count("<table"), 2)
        primary, alternative = fig.table_html.split("<details", 1)
        parser = _Cells()
        parser.feed(primary)
        self.assertEqual(len(parser.cells), len(self.claims))
        for c in self.claims:
            side = "国内（JP）" if c["jurisdiction"] == "JP" else "海外（JP 以外）"
            self.assertIn((c["id"], side), parser.cells)
            for fragment in (primary, alternative):
                self.assertIn(c["recommendation"]["strength"], fragment)
                self.assertIn(c["recommendation"]["issuer"], fragment)
                self.assertIn(self.labels[c["id"]], fragment)
                self.assertIn(c["text"], fragment)
        self.assertIn("条件つき", primary)
        self.assertIn("推奨しない", primary)
        self.assertIn("推奨する", primary)
        self.assertEqual(check_figures(fig.table_html, {c["id"]: c for c in self.claims}), [])

    def test_row_per_intervention_no_aggregation(self):
        claims = copy.deepcopy(self.claims)
        claims[0]["recommendation"]["intervention_entity_id"] = "ent_0000000000000001"
        fig = self.render(claims)
        primary = fig.table_html.split("<details", 1)[0]
        self.assertEqual(primary.count('<th data-label="推奨の対象（介入）"'), 2)
        self.assertIn("該当する推奨の記載なし", primary)

    def test_deterministic_nonmutating_and_changes_reflected(self):
        original = copy.deepcopy(self.claims)
        self.assertEqual(self.render(), self.render(list(reversed(self.claims))))
        self.assertEqual(self.claims, original)
        claims = copy.deepcopy(self.claims)
        claims[0]["recommendation"]["direction"] = "against"
        self.assertNotEqual(self.render().table_html, self.render(claims).table_html)
        labels = dict(self.labels)
        labels[self.claims[0]["id"]] = "合成指針 2026年版"
        self.assertNotEqual(self.render().table_html, self.render(labels=labels).table_html)

    def test_missing_metadata_not_inferred_and_evidence_labels_supported(self):
        c = copy.deepcopy(self.claims[0])
        c["recommendation"].update(strength=None, issuer=None, direction="not_stated")
        fig = self.render([c], labels={})
        self.assertIn("発行主体: 記載なし", fig.table_html)
        self.assertIn("強さ: 記載なし", fig.table_html)
        self.assertIn("出典・版年: 記載なし", fig.table_html)
        self.assertIn("方向: 記載なし", fig.table_html)
        self.assertNotIn("2026", fig.table_html)
        fig = self.render([c], labels={c["evidence"][0]: "合成スニペットの出典 2022年版"})
        self.assertIn("2022年版", fig.table_html)

    def test_stacked_alternative_no_external_resources_and_escaping(self):
        fig = self.render()
        self.assertIn("fig-table fig-table--stack", fig.table_html)
        self.assertIn("height:auto;min-height:var(--layout-tap)", fig.table_html)
        self.assertIn('<details class="fig-alt">', fig.table_html)
        self.assertNotRegex(fig.table_html, r"(?:href|src)=|<script|<image|<link|url\(|warning")
        c = copy.deepcopy(self.claims[0])
        c["recommendation"]["issuer"] = '<script>alert("issuer")</script>'
        fig = self.render([c], labels={c["id"]: '<img src="x">'})
        self.assertNotIn("<script", fig.table_html)
        self.assertNotIn("<img", fig.table_html)
        self.assertIn("&lt;script&gt;", fig.table_html)
        self.assertEqual(self.render([]).claim_ids, [])
