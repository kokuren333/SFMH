"""WP-M2-02 figures: certainty matrix, mechanism diagram, course timeline, evidence timeline.

For each figure: drawn from claim data only, alternative table, 360px-safe markup, no external
resources, deterministic; changing a claim changes the figure, and changing only the figure is
caught by the checks (numbers: ``check_figures`` = MC-11; certainty level and mechanism ends:
``check_figure_mapping``).
"""

import copy
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

from harness.figures import (certainty_matrix, check_figure_mapping, check_figures, course_timeline,
                             evidence_timeline, mechanism_diagram)
from tests.fixtures_write import m2_world as MW


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.w = MW.m2_world(Path(cls._tmp.name))
        cls.names = {rec["id"]: rec["name_ja"] for k, rec in cls.w.r.items() if k.startswith("ent_")}
        cls.types = {rec["id"]: rec["entity_type"] for k, rec in cls.w.r.items() if k.startswith("ent_")}

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def claims(self, *keys):
        return [copy.deepcopy(self.w.r[f"clm_{k}"]) for k in keys]

    def by_id(self, claims):
        return {c["id"]: c for c in claims}

    def html(self, fig):
        return fig.svg + fig.table_html

    def assert_common(self, fig, claims, kind):
        self.assertEqual(fig.kind, kind)
        root = ET.fromstring(fig.svg)
        self.assertEqual(root.get("width"), "100%")
        self.assertTrue(root.get("viewBox").startswith("0 0 280 "))  # 280 units: >=12px text at 360px
        self.assertIn("font-size:max(16px", fig.svg)
        self.assertIn('<details class="fig-alt"', fig.table_html)
        self.assertIn("fig-table--stack", fig.table_html)  # stacked rows below 600px
        self.assertNotRegex(self.html(fig), r"(?:href|src)=|<script|<image|url\(")
        self.assertEqual(fig.claim_ids, sorted(c["id"] for c in claims))
        for c in claims:
            self.assertIn(c["text"], fig.table_html)
        self.assertEqual(check_figures(self.html(fig), self.by_id(claims)), [])
        self.assertEqual(check_figure_mapping(self.html(fig), self.by_id(claims)), [])


class CertaintyMatrixTests(_Base):
    def render(self, claims):
        return certainty_matrix(claims, title="確実性", entity_names=self.names)

    def test_levels_and_reasons_from_claims(self):
        claims = self.claims("cert_motor", "cert_qol")
        fig = self.render(claims)
        self.assert_common(fig, claims, "certainty_matrix")
        self.assertIn('data-text-value="moderate"', fig.svg)
        self.assertIn('data-text-value="low"', fig.svg)
        self.assertIn("非直接性のため 1 段階下げた", fig.table_html)
        self.assertIn("運動症状", fig.svg)
        root = ET.fromstring(fig.svg)
        band = next(g for g in root.iter() if g.get("data-level") == "moderate")
        filled = [r for r in band.iter() if r.tag.endswith("rect") and r.get("fill") != "none"]
        self.assertEqual(len(filled), 3)
        self.assertEqual(self.render(list(reversed(claims))), fig)  # deterministic, order-free

    def test_claim_change_changes_figure_and_figure_tamper_fails(self):
        claims = self.claims("cert_motor", "cert_qol")
        before = self.render(claims)
        changed = copy.deepcopy(claims)
        changed[0]["certainty"]["level"] = "high"
        after = self.render(changed)
        self.assertNotEqual(before.svg, after.svg)
        self.assertEqual(check_figure_mapping(self.html(after), self.by_id(changed)), [])
        # Old figure against the new claim, and figure-only edits, are caught.
        self.assertTrue(check_figure_mapping(self.html(before), self.by_id(changed)))
        tampered = before.svg.replace(">中</text>", ">高</text>")
        self.assertTrue(check_figure_mapping(tampered, self.by_id(claims)))
        tampered = before.svg.replace('data-text-value="moderate"', 'data-text-value="high"')
        self.assertTrue(check_figure_mapping(tampered, self.by_id(claims)))


class MechanismDiagramTests(_Base):
    def render(self, claims):
        return mechanism_diagram(claims, title="機序", entity_names=self.names)

    def test_nodes_and_edges_come_from_claim_entities(self):
        claims = self.claims("mech1", "mech2", "mech3")
        fig = self.render(claims)
        self.assert_common(fig, claims, "mechanism_diagram")
        root = ET.fromstring(fig.svg)
        edges = [(g.get("data-from-entity-id"), g.get("data-to-entity-id"), g.get("data-claim-id"))
                 for g in root.iter() if g.get("data-from-entity-id")]
        r = self.w.r
        self.assertEqual(sorted(edges), sorted([
            (r["ent_nigra"]["id"], r["ent_dopamine"]["id"], r["clm_mech1"]["id"]),
            (r["ent_dopamine"]["id"], r["ent_motor"]["id"], r["clm_mech2"]["id"]),
            (r["ent_levodopa"]["id"], r["ent_dopamine"]["id"], r["clm_mech3"]["id"])]))
        # The chain levodopa -> dopamine -> motor is drawn as consecutive steps.
        order = [e[2] for e in edges]
        self.assertEqual(order.index(r["clm_mech2"]["id"]), order.index(r["clm_mech3"]["id"]) + 1)
        self.assertEqual(self.render(list(reversed(claims))), fig)

    def test_loose_claim_and_changes(self):
        claims = self.claims("mech1", "mech2")
        loose = copy.deepcopy(claims[0])
        loose["id"] = "clm_00000000000000ff"
        loose["entities"] = [e for e in loose["entities"] if e["role"] != "outcome"]
        fig = self.render(claims + [loose])
        self.assertIn('data-end="loose"', fig.svg)
        self.assertEqual(check_figure_mapping(self.html(fig), self.by_id(claims + [loose])), [])
        # Claim change (new downstream entity) changes the figure.
        changed = copy.deepcopy(claims)
        changed[0]["entities"] = [dict(e, entity_id=self.w.r["ent_motor"]["id"]) if e["role"] == "outcome" else e
                                  for e in changed[0]["entities"]]
        self.assertNotEqual(self.render(changed).svg, self.render(claims).svg)
        # Figure-only edits: an arrow re-pointed to another entity, a box naming a foreign entity.
        before = self.render(claims)
        motor, dopa = self.w.r["ent_motor"]["id"], self.w.r["ent_dopamine"]["id"]
        tampered = before.svg.replace(f'data-to-entity-id="{dopa}"', f'data-to-entity-id="{motor}"', 1)
        self.assertTrue(check_figure_mapping(tampered, self.by_id(claims)))
        tampered = before.svg.replace(f'data-entity-id="{dopa}"', f'data-entity-id="{self.w.r["ent_psp"]["id"]}"', 1)
        self.assertTrue(check_figure_mapping(tampered, self.by_id(claims)))
        self.assertTrue(check_figures(before.svg, {}))  # unknown claim of a node / arrow (MC-11)


class CourseTimelineTests(_Base):
    def render(self, claims):
        return course_timeline(claims, title="臨床経過", entity_names=self.names)

    def test_lanes_by_unit_and_value_order(self):
        claims = self.claims("course10", "course5", "course_hy")
        fig = self.render(claims)
        self.assert_common(fig, claims, "course_timeline")
        self.assertIn("単位: 年", fig.svg)
        self.assertIn("単位: Hoehn-Yahr 重症度", fig.svg)
        self.assertLess(fig.svg.index('data-value="5"'), fig.svg.index('data-value="10"'))
        self.assertEqual(self.render(list(reversed(claims))), fig)

    def test_claim_change_and_figure_tamper(self):
        claims = self.claims("course5", "course10")
        before = self.render(claims)
        changed = copy.deepcopy(claims)
        changed[0]["numeric"]["value"] = 12
        after = self.render(changed)
        self.assertNotEqual(before.svg, after.svg)
        self.assertLess(after.svg.index('data-value="10"'), after.svg.index('data-value="12"'))
        self.assertTrue(check_figures(self.html(before), self.by_id(changed)))
        label_only = before.svg.replace(">5</text>", ">6</text>", 1)
        both = label_only.replace('data-value="5"', 'data-value="6"', 1)
        for tampered in (label_only, both):
            self.assertNotEqual(tampered, before.svg)
            self.assertTrue(check_figures(tampered, self.by_id(claims)))

    def test_text_value_not_drawn_but_listed(self):
        claims = self.claims("course5", "course10")
        claims[1]["numeric"]["value"] = "10〜15"
        fig = self.render(claims)
        self.assertNotIn(f'data-claim-id="{claims[1]["id"]}" data-field', fig.svg)
        self.assertIn("数値でない値のため図には描かない", fig.table_html)
        self.assertEqual(check_figures(self.html(fig), self.by_id(claims)), [])


class EvidenceTimelineTests(_Base):
    def render(self, claims):
        return evidence_timeline(claims, title="年表", entity_names=self.names, entity_types=self.types)

    def test_years_in_order_with_event_kind(self):
        claims = self.claims("year_trial", "year_gl")
        fig = self.render(claims)
        self.assert_common(fig, claims, "evidence_timeline")
        self.assertLess(fig.svg.index('data-value="2011"'), fig.svg.index('data-value="2013"'))
        self.assertIn("ガイドライン（パーキンソン病診療ガイドライン）", fig.table_html)
        self.assertIn("試験（合成の主要試験）", fig.table_html)
        self.assertEqual(self.render(list(reversed(claims))), fig)

    def test_claim_change_and_figure_tamper(self):
        claims = self.claims("year_gl", "year_trial")
        before = self.render(claims)
        changed = copy.deepcopy(claims)
        changed[0]["numeric"]["value"] = 2019
        after = self.render(changed)
        self.assertNotEqual(before.svg, after.svg)
        self.assertLess(after.svg.index('data-value="2013"'), after.svg.index('data-value="2019"'))
        self.assertTrue(check_figures(self.html(before), self.by_id(changed)))
        label_only = before.svg.replace(">2011</text>", ">2012</text>", 1)
        both = label_only.replace('data-value="2011"', 'data-value="2012"', 1)
        for tampered in (label_only, both):
            self.assertNotEqual(tampered, before.svg)
            self.assertTrue(check_figures(tampered, self.by_id(claims)))

    def test_non_year_value_not_drawn(self):
        claims = self.claims("year_gl", "year_trial")
        claims[1]["numeric"]["value"] = 2013.5
        fig = self.render(claims)
        self.assertNotIn('data-value="2013.5"', fig.svg)
        self.assertIn("年として読めない値のため図には描かない", fig.table_html)

    def test_empty_inputs(self):
        for fn in (lambda c: certainty_matrix(c, title="t", entity_names={}),
                   lambda c: mechanism_diagram(c, title="t", entity_names={}),
                   lambda c: course_timeline(c, title="t", entity_names={}),
                   lambda c: evidence_timeline(c, title="t", entity_names={})):
            fig = fn([])
            self.assertEqual(fig.claim_ids, [])
            self.assertIn("claim なし", "".join(ET.fromstring(fig.svg).itertext()))


if __name__ == "__main__":
    unittest.main()
