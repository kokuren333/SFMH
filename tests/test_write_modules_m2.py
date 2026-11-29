"""WP-M2-02: the M2 modules are drawn from claims that follow their input definitions.

Each module (certainty, evidence_timeline, mechanism, course, ddx, epi, tx_overview, dose,
appraisal) has a data definition in templates/modules/*.toml; a test type definition makes all
of them standard. No network, no model, output in temporary directories (D-44).
"""

import copy
import re
import tempfile
import unittest
from pathlib import Path

from harness.gate.checks import check_external, check_figure_values, check_numbers
from harness.write import modules as M
from harness.write import render_article, run_structure_checks
from harness.write import structure_checks as SC
from tests.fixtures_write import m2_world as MW
from tests.fixtures_write import world as W

M2 = ["certainty", "evidence_timeline", "mechanism", "course", "ddx", "epi", "tx_overview", "dose", "appraisal"]


def page_of(mid: str) -> str:
    return f"{M.module_dir(mid)}/index.html"


class ModuleDefinitionTests(unittest.TestCase):
    def test_nine_modules_have_input_definitions(self):
        defs = {d["id"]: d for d in M.input_definitions()}
        self.assertEqual(set(defs), set(M2))
        for mid in M2:
            with self.subTest(mid=mid):
                self.assertTrue(defs[mid]["inputs"])
                self.assertTrue(defs[mid]["output"])
                self.assertIn(mid, M.CATALOG)
                self.assertTrue(M.CATALOG[mid]["needs"])
                self.assertTrue(M.module_guide(mid))
        self.assertEqual(defs["certainty"]["figure"], "certainty_matrix")
        self.assertEqual(defs["mechanism"]["figure"], "mechanism_diagram")
        self.assertEqual(defs["course"]["figure"], "course_timeline")
        self.assertEqual(defs["evidence_timeline"]["figure"], "evidence_timeline")
        # REQ 7.5 order, M1 modules keep their relative order.
        order = M.CATALOG_ORDER
        self.assertLess(order.index("effect"), order.index("certainty"))
        self.assertLess(order.index("certainty"), order.index("harm"))
        self.assertLess(order.index("counter"), order.index("dx"))
        self.assertEqual(order[-3:], ["unreached", "sources", "revisions"])

    def test_writer_gets_module_guide(self):
        from harness import util
        from harness.models.prompts import PromptStore
        from harness.write import s7_write

        calls = []

        class Models:
            def call(self, role, prompt, **kw):
                calls.append(kw["variables"])
                rendered, version = PromptStore(util.ROOT / "prompts").render(
                    prompt, input_text=kw["input_text"], variables=kw["variables"])
                calls.append(rendered)
                return type("R", (), {"output": {"title": "鑑別", "blocks": []}, "prompt_version": version})()

        out = s7_write._write_module(type("Ctx", (), {"job_id": "job_x"})(), Models(), "記事", "ddx", {})
        self.assertEqual(calls[0]["module_guide"], M.module_guide("ddx"))
        self.assertIn(M.module_guide("ddx"), calls[1])
        self.assertTrue(out["prompt_version"].startswith("write_module.v"))
        s7_write._write_module(type("Ctx", (), {"job_id": "job_x"})(), Models(), "記事", "effect", {})
        self.assertTrue(calls[2]["module_guide"])  # code-defined modules get the neutral text

    def test_module_added_as_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "extra.toml").write_text(
                'id = "extra"\ntitle = "追加"\ndesc = "説明"\nrender = "none"\n'
                '[[inputs]]\nname = "a"\nlabel = "背景の claim"\nclaim_types = ["background"]\n', encoding="utf-8")
            defs = M.load_module_defs(tmp)
            self.assertEqual(defs["extra"]["needs"], "背景の claim")
            group = defs["extra"]["inputs"][0]
            self.assertTrue(M.input_matches(group, {"claim_type": "background"}, None))
            self.assertFalse(M.input_matches(group, {"claim_type": "harm"}, None))
            Path(tmp, "bad.toml").write_text('id = "bad"\n[[inputs]]\nclaim_typo = ["x"]\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                M.load_module_defs(tmp)


class ModuleRenderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.w, self.art, self.body = MW.build(self.tmp / "a")
        self.td = W.type_def(MW.TYPE_ID)

    def tearDown(self):
        self._tmp.cleanup()

    def render(self, art=None, body=None, world=None):
        w = world or self.w
        return render_article(art or self.art, body or self.body, w.view(), W.config(), type_def=self.td)

    def claims(self, world=None):
        w = world or self.w
        return [rec for k, rec in sorted(w.r.items()) if k.startswith("clm_")]

    # -- adoption ----------------------------------------------------------------------
    def test_all_nine_adopted_from_matching_claims(self):
        mods, rejected = M.plan_modules(self.td, self.claims(), self.w.view(), 0)
        self.assertEqual(rejected, [])
        self.assertEqual([m for m in mods if m in M2], [m for m in M.CATALOG_ORDER if m in M2])
        self.assertEqual(self.art["pages"][0], "top")
        for mid in M2:
            self.assertIn(mid, self.art["pages"])

    def test_missing_inputs_reject_standard_module_with_reason(self):
        drop = {"certainty": {"cert_motor"},                      # the only claim with a reason
                "evidence_timeline": {"year_trial"},               # one year is not a timeline
                "mechanism": {"mech1", "mech2", "mech3"},
                "course": {"course10", "course_hy"},
                "ddx": {"ddx_psp1", "ddx_psp2", "ddx_msa"},
                "epi": {"epi_prev", "epi_age"},
                "tx_overview": {"tx_rec", "tx_intl", "tx_dbs", "cert_motor", "mech3"},
                "dose": {"dose_daily"},                            # label notes alone are not enough
                "appraisal": {"limit"}}                            # numbers without a limitation
        for mid, keys in drop.items():
            with self.subTest(mid=mid):
                claims = [c for c in self.claims() if c["id"] not in {self.w.cid(k) for k in keys}]
                mods, rejected = M.plan_modules(self.td, claims, self.w.view(), 0)
                self.assertNotIn(mid, mods)
                reasons = {r["module"]: r["reason"] for r in rejected}
                self.assertIn(M.CATALOG[mid]["needs"], reasons[mid])
        # The rejection is shown in the disclosure panel (R-7-14).
        claims = [c for c in self.claims() if c["id"] not in {self.w.cid(k) for k in drop["ddx"]}]
        mods, rejected = M.plan_modules(self.td, claims, self.w.view(), 0)
        art = dict(self.art, disclosure=copy.deepcopy(self.art["disclosure"]))
        art["disclosure"]["b"]["rejected_modules"] = rejected
        top = self.render(art=art).pages["index.html"]
        self.assertIn("鑑別", top)
        self.assertIn(M.CATALOG["ddx"]["needs"], top)

    # -- pages -------------------------------------------------------------------------
    def test_pages_render_deterministically_and_pass_checks(self):
        a, b = self.render(), self.render(copy.deepcopy(self.art), copy.deepcopy(self.body))
        self.assertEqual(a.pages, b.pages)
        self.assertEqual(a.input_hash, b.input_hash)
        for mid in M2:
            self.assertIn(page_of(mid), a.pages)
        results = run_structure_checks(self.art, self.body, a, self.w.view(), type_def=self.td)
        self.assertEqual(SC.failed(results), [])
        self.assertTrue(check_figure_values(a, self.w.view())["passed"])          # MC-11
        self.assertTrue(check_numbers(self.art, self.body, a, self.w.view(), [])["passed"])  # MC-2
        self.assertTrue(check_external(a)["passed"])                               # MC-12

    def test_ddx_rows_carry_claim_ids_per_disease(self):
        html = self.render().pages[page_of("ddx")]
        self.assertIn("<table", html)  # detail pages keep tables (D-68)
        rows = dict(re.findall(r'data-entity-id="([^"]+)" data-claim-ids="([^"]+)"', html))
        psp, msa = self.w.r["ent_psp"]["id"], self.w.r["ent_msa"]["id"]
        self.assertEqual(set(rows), {psp, msa})
        self.assertEqual(rows[psp].split(","), sorted([self.w.cid("ddx_psp1"), self.w.cid("ddx_psp2")]))
        self.assertEqual(rows[msa], self.w.cid("ddx_msa"))
        for key in ("ddx_psp1", "ddx_psp2", "ddx_msa"):
            self.assertIn(f'data-claim-ref="{self.w.cid(key)}"', html)
            self.assertIn(self.w.r[f"clm_{key}"]["text"], html)
        self.assertIn('class="cite"', html)  # each clue is cited (claim-level citation on detail pages)
        self.assertNotIn("パーキンソン病</span>", html)  # the subject is not its own differential

    def test_epi_and_dose_numbers_come_from_payload(self):
        pages = self.render().pages
        epi = pages[page_of("epi")]
        self.assertIn(f'data-claim-id="{self.w.cid("epi_prev")}" data-field="numeric.value" data-value="150"', epi)
        self.assertIn("人/人口10万人", epi)
        self.assertIn("日本の人口", epi)
        dose = pages[page_of("dose")]
        self.assertIn(f'data-claim-id="{self.w.cid("dose_daily")}" data-field="numeric.value" data-value="300"', dose)
        kinds = re.findall(r'<td data-label="区分">([^<]+)</td>', dose)
        self.assertEqual(kinds, ["用法・用量", "禁忌", "相互作用"])
        # The claim value changes, the page changes (no number is copied into the page by hand).
        w2 = MW.m2_world(self.tmp / "b")
        w2.writer.update(dict(w2.r["clm_epi_prev"], numeric=dict(w2.r["clm_epi_prev"]["numeric"], value=160)))
        _, art2, body2 = MW.build(self.tmp / "b", world=w2)
        epi2 = self.render(art2, body2, w2).pages[page_of("epi")]
        self.assertIn('data-value="160"', epi2)
        self.assertNotIn('data-value="150"', epi2)

    def test_tx_overview_keeps_japan_and_other_sources_apart(self):
        html = self.render().pages[page_of("tx_overview")]
        row = html.split(f'data-entity-id="{self.w.r["ent_levodopa"]["id"]}"')[1].split("</tr>")[0]
        jp, other = row.split('data-label="海外の資料"')
        self.assertIn(self.w.cid("tx_rec"), jp)
        self.assertIn("推奨: 推奨する", jp)
        self.assertNotIn(self.w.cid("tx_intl"), jp)
        self.assertIn(self.w.cid("tx_intl"), other)
        self.assertIn("脳深部刺激療法", html)

    def test_appraisal_lists_misread_fields_and_limits(self):
        html = self.render().pages[page_of("appraisal")]
        self.assertIn("注意: サブグループ解析", html)
        for _, label in M.MISREAD_LABELS:
            self.assertIn(label, html)
        self.assertIn("解析集団: ITT", html)
        row = html.split(f'data-claim-ref="{self.w.cid("cert_motor")}"')[1]
        self.assertIn(self.w.cid("limit"), row)

    def test_figure_modules_draw_svg_with_alternative_table(self):
        pages = self.render().pages
        expected = {"certainty": ("cert_motor", "cert_qol"), "mechanism": ("mech1", "mech2", "mech3"),
                    "course": ("course5", "course10", "course_hy"),
                    "evidence_timeline": ("year_gl", "year_trial")}
        for mid, keys in expected.items():
            with self.subTest(mid=mid):
                html = pages[page_of(mid)]
                self.assertIn('<svg', html)
                self.assertIn('class="fig-alt"', html)
                self.assertIn("<table", html)
                self.assertIn('class="fig-cites"', html)
                for key in keys:
                    self.assertIn(f'data-claim-id="{self.w.cid(key)}"', html)
        timeline = pages[page_of("evidence_timeline")]
        self.assertLess(timeline.index('data-value="2011"'), timeline.index('data-value="2013"'))

    def test_year_change_in_claim_changes_timeline(self):
        w2 = MW.m2_world(self.tmp / "c")
        w2.writer.update(dict(w2.r["clm_year_gl"], numeric=dict(w2.r["clm_year_gl"]["numeric"], value=2015)))
        _, art2, body2 = MW.build(self.tmp / "c", world=w2)
        html = self.render(art2, body2, w2).pages[page_of("evidence_timeline")]
        self.assertIn('data-value="2015"', html)
        self.assertLess(html.index('data-value="2013"'), html.index('data-value="2015"'))

    def test_model_written_figure_block_replaces_machine_figure(self):
        body = copy.deepcopy(self.body)
        body["modules"]["mechanism"] = {"title": "機序", "blocks": [
            {"type": "figure", "figure": "mechanism_diagram", "title": "機序の段",
             "claim_ids": [self.w.cid("mech1"), self.w.cid("mech2")]}]}
        html = self.render(body=body).pages[page_of("mechanism")]
        self.assertEqual(html.count("<svg"), 1)
        self.assertNotIn(self.w.cid("mech3"), html.split("</figure>")[0])


if __name__ == "__main__":
    unittest.main()
