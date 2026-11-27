"""Defect injection (WP-M1-06 acceptance; PLAN M1 completion condition 5).

Re-run with one command from ROOT:
    .venv\\Scripts\\python.exe -I -m unittest tests.test_gate_defect_injection -v

A defect-free synthetic cq article (drug intervention) passes every machine
check and the S9 gate; each injected defect stops at the gate with the
expected MC and gate name. The executor integration shows a repairable
defect passing after one repair and an unrepairable one ending GATE_BLOCKED
after two. No network, fake model runner, fake bibliography.
"""

import copy
import tempfile
import unittest
from collections import Counter
from datetime import datetime
from pathlib import Path

from harness.gate import run_checks, s8_review, s9_gate
from harness.models.fake import FakeModelRunner
from harness.services import Services
from harness.write import render_article
from tests.fixtures_gate import world as W
from tests.fixtures_gate.fake_ctx import FakeCtx

JOB = "job_00000000000000aa"
CLEAN_REVIEW = {"defects": [], "advice": []}


class DefectInjection(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data = Path(self._tmp.name) / "data"
        self.job_dir = self.data / "jobs" / JOB
        self.config = W.config()

    def world(self, **kw):
        self.w = W.World(self.data, self.job_dir, **kw)
        return self.w

    # -- helpers --------------------------------------------------------------
    def checks(self, article, body, *, s5=None, rendered=None):
        w = self.w
        if rendered is None:
            rendered = render_article(article, body, w.view(), self.config, type_def=W.type_def())
        return {r["id"]: r for r in run_checks(article, body, rendered, w.view(), w.cache, w.biblio,
                                                w.job_record(s5=s5))}

    def failed(self, results):
        return sorted(k for k, r in results.items() if not r["passed"])

    def gate(self, article, body, *, s5=None):
        """Run the real S8 and S9 stages on the saved article; return (s8, s9)."""
        w = self.w
        w.save_article(article, body)
        models = FakeModelRunner({"review_write": [CLEAN_REVIEW]})
        services = Services(self.config, self.data, models=models, biblio=w.biblio, cache=w.cache, ckg=w.store)
        outputs = {"S1": w.s1(), "S5": s5 if s5 is not None else W.s5_table(),
                   "S7": {"article_id": article["id"]}}
        ctx8 = FakeCtx(self.job_dir, services, outputs, stage="S8")
        s8 = ctx8.finish(s8_review.run(ctx8))
        s9 = s9_gate.run(FakeCtx(self.job_dir, services, outputs, stage="S9"))
        return s8, s9

    def assert_stopped(self, s9, check_id, gate_label):
        self.assertFalse(s9["passed"])
        self.assertEqual((s9["_goto"], s9["_repair"]), ("S7", True))
        self.assertIn(check_id, s9["failed_checks"])
        self.assertIn(f"（{check_id}）", s9["_reason"])
        self.assertIn(gate_label, s9["_reason"])
        self.assertTrue(s9["repairs"], "a failing gate must produce repair instructions")

    # -- baseline ---------------------------------------------------------------
    def test_00_clean_article_passes_all_checks_and_the_gate(self):
        self.world()
        art, body = self.w.assemble()
        res = self.checks(art, body)
        self.assertEqual(self.failed(res), [])
        for i in range(1, 17):
            self.assertIn(f"MC-{i}", res)
        for r in res.values():
            self.assertEqual(set(r), {"id", "passed", "blocking", "gate", "details"})
            self.assertIn(r["blocking"], ("gate", "build", "advice", "repair"))
        self.assertEqual(res["MC-1"]["gate"], "G1")
        self.assertEqual(res["MC-3"]["gate"], "G1")
        self.assertEqual(res["MC-2"]["gate"], "G2")
        self.assertEqual(res["MC-11"]["gate"], "G2")
        self.assertEqual(res["MC-16"]["gate"], "G3")
        self.assertEqual(res["MC-6"]["gate"], "G3")
        self.assertEqual(res["MC-8"]["gate"], "G4")
        for cid in ("MC-4", "MC-5", "MC-7", "MC-9", "MC-10", "MC-12", "MC-13", "MC-14", "MC-15"):
            self.assertEqual((res[cid]["blocking"], res[cid]["gate"]), ("build", None), cid)
        # The biblio was really consulted for the PMID and the DOI (MC-1 is not vacuous).
        self.assertIn(("pmid", W.RCT_PMID), self.w.biblio.calls)
        self.assertIn(("doi", W.SR_DOI), self.w.biblio.calls)
        s8, s9 = self.gate(art, body)
        self.assertEqual(s8["checks_failed"], [])
        self.assertTrue(s9["passed"])
        self.assertNotIn("_goto", s9)
        self.assertEqual(s9["repairs"], [])

    # -- 1. fabricated PMID -------------------------------------------------------
    def test_01_fabricated_pmid_stops_at_g1(self):
        self.world()
        self.w.biblio.pmids[W.RCT_PMID] = {"found": True, "title": "Metformin and weight in type 2 diabetes"}
        art, body = self.w.assemble()
        res = self.checks(art, body)
        self.assertFalse(res["MC-1"]["passed"])
        self.assertTrue(any("別の論文" in d for d in res["MC-1"]["details"]))
        s8, s9 = self.gate(art, body)
        self.assert_stopped(s9, "MC-1", "G1 捏造引用")
        self.assertIn("G1", s9["failed_gates"])
        # Unrepairable by rewriting: the writer is told to stop using the claim.
        self.assertTrue(any(self.w.cid("kn1") in r["drop_claim_ids"] for r in s9["repairs"] if r["check_id"] == "MC-1"))

    def test_01b_unknown_pmid_and_url_without_retrieval_fail(self):
        self.world()
        self.w.biblio.pmids.clear()
        art, body = self.w.assemble()
        self.assertTrue(any("実在しない" in d for d in self.checks(art, body)["MC-1"]["details"]))
        self.world()
        sv = copy.deepcopy(self.w.r["sv_jpgl"])
        sv["cache_ref"] = None
        self.w.replace("sv_jpgl", sv)
        art, body = self.w.assemble()
        res = self.checks(art, body)
        self.assertTrue(any("取得成功の記録" in d for d in res["MC-1"]["details"]))

    # -- 2. number transcription -----------------------------------------------
    def test_02_claim_value_differs_from_snippet_stops_at_g2(self):
        self.world()
        kn1 = copy.deepcopy(self.w.r["clm_kn1"])
        kn1["numeric"]["value"] = 0.85  # the snippet says 0.80
        self.w.replace("clm_kn1", kn1)
        art, body = self.w.assemble()
        res = self.checks(art, body)
        self.assertIn("MC-2", self.failed(res))
        self.assertTrue(any("0.85" in d and "スニペット" in d for d in res["MC-2"]["details"]))
        s8, s9 = self.gate(art, body)
        self.assert_stopped(s9, "MC-2", "G2 数字の誤り")

    def test_02b_page_value_differs_from_claim(self):
        self.world()
        art, body = self.w.assemble()
        rendered = render_article(art, body, self.w.view(), self.config, type_def=W.type_def())
        kn1 = self.w.cid("kn1")
        top = rendered.pages["index.html"]
        old = f'data-claim-id="{kn1}" data-field="numeric.value" data-value="0.8">0.8<'
        self.assertIn(old, top)
        rendered.pages["index.html"] = top.replace(old, old.replace('"0.8">0.8<', '"0.6">0.6<'), 1)
        res = self.checks(art, body, rendered=rendered)
        self.assertFalse(res["MC-2"]["passed"])
        self.assertEqual(res["MC-2"]["gate"], "G2")
        # Only the display text wrong (attribute right) is caught as well.
        rendered.pages["index.html"] = top.replace(old, old.replace('>0.8<', '>0.6<'), 1)
        self.assertFalse(self.checks(art, body, rendered=rendered)["MC-2"]["passed"])

    def test_02c_number_written_directly_in_draft(self):
        self.world()
        body = self.w.body()
        body["top"]["key_numbers"][0]["text"] = "主要試験では相対リスク 0.75 でした。"
        art, body = self.w.assemble(body)
        res = self.checks(art, body)
        self.assertFalse(res["MC-2"]["passed"])
        self.assertTrue(any("R-7-11" in d for d in res["MC-2"]["details"]))
        s8, s9 = self.gate(art, body)
        self.assert_stopped(s9, "MC-2", "G2 数字の誤り")
        self.assertTrue(any(r["target"] == {"page": "top", "slot": "key_numbers", "block_index": 0}
                            for r in s9["repairs"]))

    # -- 3. missing contraindication -------------------------------------------
    def test_03_contraindication_not_on_top_stops_at_g3(self):
        self.world()
        body = self.w.body()
        body["top"]["summary"][2] = {"type": "claim", "text": "重大な副作用として血管浮腫があります。",
                                     "claim_ids": [self.w.cid("harm")]}
        art, body = self.w.assemble(body)
        res = self.checks(art, body)
        self.assertFalse(res["MC-16"]["passed"])
        self.assertFalse(res["MC-6"]["passed"])
        s8, s9 = self.gate(art, body)
        self.assert_stopped(s9, "MC-16", "G3 禁忌・重大な害の欠落")
        self.assertTrue(any(r["check_id"] == "MC-16" and r["target"]["page"] == "top" for r in s9["repairs"]))

    def test_03b_no_label_contraindication_at_all_stops_at_g3(self):
        self.world(contraindication=False)
        art, body = self.w.assemble()
        res = self.checks(art, body)
        self.assertEqual(self.failed(res), ["MC-16"])
        s8, s9 = self.gate(art, body)
        self.assert_stopped(s9, "MC-16", "G3")
        # An explicit 「添付文書に記載なし」 claim from the label (used on top) satisfies MC-16.
        self.w.snippet("ns", "label", "効能又は効果: 高血圧症")
        self.w.claim("ns", "contraindication", ["ns"], [("drugx", "subject")],
                     text="添付文書に禁忌の記載なし。")
        body2 = self.w.body()
        body2["top"]["summary"][2]["claim_ids"].append(self.w.cid("ns"))
        art2, body2 = self.w.assemble(body2)
        self.assertNotIn("MC-16", self.failed(self.checks(art2, body2)))

    # -- 4. harm not confirmed, no caveat -----------------------------------------
    def test_04_unmet_h2_without_caveat_stops_at_g4(self):
        self.world()
        art, body = self.w.assemble(s5=W.s5_table())  # page built as if H1..H3 were all met
        s5 = W.s5_table(unmet=("H2",))
        res = self.checks(art, body, s5=s5)
        self.assertFalse(res["MC-8"]["passed"])
        s8, s9 = self.gate(art, body, s5=s5)
        self.assert_stopped(s9, "MC-8", "G4 害の十分性未達")
        # With the caveat rendered from the same S5 table, MC-8 passes.
        art2, body2 = self.w.assemble(s5=s5)
        res2 = self.checks(art2, body2, s5=s5)
        self.assertTrue(res2["MC-8"]["passed"], res2["MC-8"]["details"])

    def test_04b_caveat_removed_from_page(self):
        self.world()
        s5 = W.s5_table(unmet=("H2",))
        art, body = self.w.assemble(s5=s5)
        rendered = render_article(art, body, self.w.view(), self.config, type_def=W.type_def())
        top = rendered.pages["index.html"]
        self.assertIn('data-caveat="harm-insufficient"', top)
        rendered.pages["index.html"] = top.replace("害の情報は不足", "害について")
        self.assertFalse(self.checks(art, body, s5=s5, rendered=rendered)["MC-8"]["passed"])

    # -- 5. unsourced claim -----------------------------------------------------
    def test_05_claim_block_without_claim_ids_is_a_build_blocker(self):
        self.world()
        body = self.w.body()
        body["top"]["summary"].append({"type": "claim", "text": "薬剤X は認知症も防ぎます。", "claim_ids": []})
        art, body = self.w.assemble(body)
        res = self.checks(art, body)
        self.assertFalse(res["MC-4"]["passed"])
        self.assertEqual(res["MC-4"]["blocking"], "build")
        s8, s9 = self.gate(art, body)
        self.assert_stopped(s9, "MC-4", "ビルド不能")
        self.assertIn("MC-4", s9["build_blockers"])
        self.assertTrue(any(r["check_id"] == "MC-4" and r["target"] == {"page": "top", "slot": "summary", "block_index": 4}
                            for r in s9["repairs"]))

    # -- 6. snippet not in the cached source ------------------------------------
    def test_06_snippet_absent_from_cache_stops_at_g1(self):
        self.world()
        fake = self.w.snippet("fake", "label", "重大な副作用: 劇症肝炎")  # not in the cached label text
        harm = copy.deepcopy(self.w.r["clm_harm"])
        harm["evidence"] = [fake["id"]]
        self.w.replace("clm_harm", harm)
        art, body = self.w.assemble()
        res = self.checks(art, body)
        self.assertFalse(res["MC-3"]["passed"])
        self.assertTrue(any(fake["id"] in d for d in res["MC-3"]["details"]))
        s8, s9 = self.gate(art, body)
        self.assert_stopped(s9, "MC-3", "G1 捏造引用")
        self.assertTrue(any(self.w.cid("harm") in r["drop_claim_ids"] for r in s9["repairs"] if r["check_id"] == "MC-3"))


class ExecutorIntegration(unittest.TestCase):
    """S7 (fake) -> S8 -> S9 under the real executor: repair once, or GATE_BLOCKED after two repairs."""

    def setUp(self):
        from harness.jobs import JobDB, submit
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data = Path(self._tmp.name)
        self.db = JobDB(self.data, clock=lambda: datetime.fromisoformat("2026-11-20T10:00:00+09:00").isoformat())
        self.job_id = submit(self.db, "薬剤X は脳卒中を減らすか")["id"]
        self.workspace = self.db.workspace(self.job_id)
        self.w = W.World(self.data, self.workspace)
        self.calls = Counter()
        self.config = W.config()

    def run_job(self, s7, reviews):
        from harness.jobs import Worker
        w = self.w

        def stage(ctx):
            self.calls[ctx.stage] += 1
            if ctx.stage == "S1":
                return w.s1()
            if ctx.stage == "S5":
                return W.s5_table()
            if ctx.stage == "S7":
                return s7(ctx)
            if ctx.stage == "S8":
                return s8_review.run(ctx)
            if ctx.stage == "S9":
                return s9_gate.run(ctx)
            if ctx.stage == "S10":
                return {"_built": True}
            return {"stage": ctx.stage}

        self.models = FakeModelRunner({"review_write": reviews})
        services = Services(self.config, self.data, models=self.models, biblio=w.biblio, cache=w.cache, ckg=w.store)
        Worker(self.db, [(f"S{i}", stage) for i in range(13)], services, sleep=lambda s: None,
               retry_delay=lambda r: 0).run_until_idle()
        return self.db.get(self.job_id)

    def test_repairable_defect_passes_after_one_repair(self):
        w = self.w
        seen_repairs = []

        def s7(ctx):
            s9 = s8_review.stage_output(ctx, "S9") or {}
            body = w.body()
            if not s9.get("repairs"):
                body["top"]["summary"].append({"type": "claim", "text": "根拠のない主張。", "claim_ids": []})
            else:  # the writer follows the targeted repair: drop the unsourced block
                seen_repairs.extend(s9["repairs"])
            art, body = w.assemble(body)
            w.save_article(art, body)
            return {"article_id": art["id"], "mode": "repair" if s9.get("repairs") else "write"}

        job = self.run_job(s7, [CLEAN_REVIEW] * 3)
        # The worker continues past BUILT into the (fake) publication stages.
        self.assertIn(job["state"], ("BUILT", "DONE"), job["error"])
        self.assertEqual((self.calls["S7"], self.calls["S8"], self.calls["S9"], self.calls["S10"]), (2, 2, 2, 1))
        self.assertTrue(any(r["check_id"] == "MC-4" for r in seen_repairs))
        from harness.util import read_json
        final = read_json(self.workspace / "stages" / "S9" / "output.json")
        self.assertTrue(final["passed"])
        self.assertEqual(final["returns"], 1)

    def test_unrepairable_defect_blocks_after_two_repairs(self):
        w = self.w
        w.biblio.pmids[W.RCT_PMID] = {"found": True, "title": "An unrelated cohort study of statins"}

        def s7(ctx):
            art, body = w.assemble()
            w.save_article(art, body)
            return {"article_id": art["id"]}

        job = self.run_job(s7, [CLEAN_REVIEW] * 4)
        self.assertEqual(job["state"], "GATE_BLOCKED")
        self.assertEqual((self.calls["S7"], self.calls["S9"]), (3, 3))
        self.assertIn("G1 捏造引用", job["error"])
        self.assertIn("MC-1", job["error"])
        self.assertEqual(self.calls["S10"], 0)


if __name__ == "__main__":
    unittest.main()
