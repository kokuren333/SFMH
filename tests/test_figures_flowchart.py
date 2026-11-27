import copy
import unittest
from xml.etree import ElementTree as ET

from harness.figures import check_figures, criteria_flowchart
from tools.figure_preview import synthetic_claims


class FlowchartTests(unittest.TestCase):
    def setUp(self):
        self.claims = [c for c in synthetic_claims()[0] if c["claim_type"] == "criteria_item"]

    def render(self, claims=None):
        return criteria_flowchart(self.claims if claims is None else claims, title="合成診断基準")

    def test_fixed_vertical_stages_and_balanced_group(self):
        fig = self.render()
        root = ET.fromstring(fig.svg)
        stages = [n for n in root.iter() if n.get("data-stage")]
        self.assertEqual([n.get("data-stage") for n in stages],
                         ["必須条件", "絶対的除外基準", "レッドフラッグと支持的基準", "確実度の区分・判定"])
        ys = [float(next(iter(n)).get("y")) for n in stages]
        self.assertEqual(ys, sorted(ys))
        balance = stages[2]
        self.assertEqual({n.get("data-group") for n in balance.iter() if n.get("data-claim-id")}, {"レッドフラッグ", "支持的基準"})

    def test_nodes_and_edges_trace_to_input_and_checks_pass(self):
        fig = self.render()
        root = ET.fromstring(fig.svg)
        nodes = [n for n in root.iter() if n.get("data-claim-id")]
        self.assertEqual({n.get("data-claim-id") for n in nodes}, {c["id"] for c in self.claims})
        self.assertEqual(len(nodes), len(self.claims))
        for c in self.claims:
            node = next(n for n in nodes if n.get("data-claim-id") == c["id"])
            self.assertEqual(node.get("data-logic"), c["criteria_item"]["logic"])
            self.assertIn(c["text"], fig.table_html)
            self.assertIn(c["criteria_item"]["logic"], fig.table_html)
        edges = [n for n in root.iter() if n.get("data-from-claim-id")]
        self.assertEqual(len(edges), 3)
        ids = set(fig.claim_ids)
        for n in edges:
            self.assertIn(n.get("data-from-claim-id"), ids)
            self.assertIn(n.get("data-to-claim-id"), ids)
        self.assertEqual(check_figures(fig.svg + fig.table_html, {c["id"]: c for c in self.claims}), [])

    def test_many_items_one_box_numbered_summaries_full_table(self):
        claims = []
        for i in reversed(range(10)):
            c = copy.deepcopy(self.claims[0])
            c["id"] = f"clm_{i:016x}"
            c["text"] = f"合成の長い条件 {i} " + "項目の全文を省略せず保持する。" * 8
            c["criteria_item"].update(order=i, logic=f"条件 {i} のロジック", group="支持的基準")
            claims.append(c)
        fig = self.render(claims)
        root = ET.fromstring(fig.svg)
        self.assertEqual(len([n for n in root.iter() if n.tag.endswith("rect")]), 1)
        self.assertIn("番号ごとの全文", fig.svg)
        self.assertEqual(fig.claim_ids, [f"clm_{i:016x}" for i in range(10)])
        for c in claims:
            self.assertIn(c["text"], fig.table_html)
        self.assertIn("10.", fig.table_html)

    def test_logic_and_order_changes_regenerate(self):
        before = self.render()
        claims = copy.deepcopy(self.claims)
        claims[0]["criteria_item"]["logic"] = "合成の変更条件"
        self.assertNotEqual(before.svg, self.render(claims).svg)
        extra = copy.deepcopy(claims[0])
        extra["id"] = "clm_0000000000000001"
        extra["criteria_item"]["order"] = 9
        claims.append(extra)
        one = self.render(claims)
        extra["criteria_item"]["order"] = 0
        self.assertNotEqual(one.svg, self.render(claims).svg)

    def test_deterministic_nonmutating_and_unknown_groups_not_reinterpreted(self):
        before = copy.deepcopy(self.claims)
        self.assertEqual(self.render(), self.render(list(reversed(self.claims))))
        self.assertEqual(self.claims, before)
        self.claims[0]["criteria_item"]["group"] = "独自の群"
        self.assertIn('data-stage="独自の群"', self.render().svg)

    def test_responsive_safe_and_empty(self):
        fig = self.render()
        root = ET.fromstring(fig.svg)
        self.assertEqual(root.get("width"), "100%")
        self.assertTrue(root.get("viewBox"))
        self.assertIn("font-size:max(16px", fig.svg)
        self.assertIn("fig-table--stack", fig.table_html)
        self.assertIn("<details", fig.table_html)
        self.assertNotRegex(fig.svg + fig.table_html, r"(?:href|src)=|<script|<image|url\(|warning")
        empty = self.render([])
        self.assertEqual(empty.claim_ids, [])
        self.assertIn("claim なし", "".join(ET.fromstring(empty.svg).itertext()))

    def test_escape_untrusted_text_group_logic_title(self):
        c = self.claims[0]
        c["text"] = '<script src="https://invalid.example/"></script>'
        c["criteria_item"].update(group='<img onerror="x">', logic='"/><image href="x">')
        fig = criteria_flowchart([c], title='<script>title</script>')
        for fragment in (fig.svg, fig.table_html):
            self.assertNotIn("<script", fragment)
            self.assertNotIn("<image", fragment)
            self.assertNotIn("<img", fragment)
            self.assertIn("&lt;", fragment)
        ET.fromstring(fig.svg)
