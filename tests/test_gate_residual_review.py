"""D-50 / D-65: after the repair budget, review defects stop blocking; the machine checks decide.

D-65 (本人決定 2026-11-27, replacing D-50's rule for number defects): a ``number``
defect becomes residual when its target claim passes MC-2 for that claim; a
number that is not in the source (MC-2) blocks whether the reviewer flagged it or
not; a number defect whose target claim cannot be identified blocks (safe side).
"""
import copy
import tempfile
import unittest
from pathlib import Path

from harness import util
from harness.gate import checks as C
from harness.gate import s8_review, s9_gate
from harness.models.fake import FakeModelRunner
from harness.services import Services
from tests.fixtures_gate import world as W
from tests.fixtures_gate.fake_ctx import FakeCtx

CONFIG = {"quality": {"gate_repair_limit": 2}}
PASSING_CHECK = {"id": "MC-3", "passed": True, "blocking": "gate", "gate": "G1", "details": []}
JOB = "job_00000000000000aa"


def run(defects, returns, checks=(PASSING_CHECK,)):
    with tempfile.TemporaryDirectory() as d:
        ctx = FakeCtx(Path(d), Services(config=CONFIG, data_dir=Path(d)),
                      {"S8": {"article_id": "art_0000000000000001", "checks": list(checks),
                              "defects": defects, "advice": []},
                       "S9": {"article_id": "art_0000000000000001", "returns": returns}}, stage="S9")
        return s9_gate.run(ctx)


class ResidualReviewTests(unittest.TestCase):
    MISMATCH = {"block_ref": "B1", "kind": "mismatch", "claim_ids": [], "description": "x",
                "target": {"page": "top", "slot": "summary", "block_index": 0}}
    NUMBER = dict(MISMATCH, kind="number")

    def test_defects_go_back_for_repair_while_budget_remains(self):
        out = run([self.MISMATCH], returns=1)
        self.assertEqual(out.get("_goto"), "S7")

    def test_residual_mismatch_passes_after_budget(self):
        out = run([self.MISMATCH], returns=2)
        self.assertTrue(out["passed"])
        self.assertNotIn("_goto", out)
        self.assertEqual(len(out["residual_review_defects"]), 1)

    def test_unidentifiable_number_defect_still_blocks_after_budget(self):
        # No draft / claim to check: the machine cannot clear the number (safe side, D-65).
        out = run([self.NUMBER], returns=2)
        self.assertFalse(out["passed"])
        self.assertIn("G2", out["failed_gates"])
        self.assertIn("特定できない", out["_reason"])

    def test_machine_failure_still_blocks_after_budget(self):
        failing = dict(PASSING_CHECK, passed=False, details=["missing snippet"])
        out = run([self.MISMATCH], returns=2, checks=(failing,))
        self.assertFalse(out["passed"])


class NumberDefectAfterBudgetTests(unittest.TestCase):
    """Real S8 (fake reviewer) + S9 on the synthetic gate world, repair budget spent."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data = Path(self._tmp.name) / "data"
        self.job_dir = self.data / "jobs" / JOB
        self.w = W.World(self.data, self.job_dir)
        self.config = W.config()
        self.limit = self.config["quality"]["gate_repair_limit"]
        self.article, self.body = self.w.assemble()
        self.w.save_article(self.article, self.body)
        self.outputs = {"S1": self.w.s1(), "S5": W.s5_table(), "S7": {"article_id": self.article["id"]}}

    def services(self, responses):
        return Services(self.config, self.data, models=FakeModelRunner(responses), biblio=self.w.biblio,
                        cache=self.w.cache, ckg=self.w.store)

    def gate(self, defects, *, returns=None):
        review = {"defects": defects, "advice": []}
        s8ctx = FakeCtx(self.job_dir, self.services({"review_write": [review]}), self.outputs, stage="S8")
        s8 = s8ctx.finish(s8_review.run(s8ctx))
        util.atomic_write_json(self.job_dir / "stages" / "S9" / "output.json",
                               {"article_id": self.article["id"],
                                "returns": self.limit if returns is None else returns})
        ctx = FakeCtx(self.job_dir, self.services({}), self.outputs, stage="S9")
        return s8, s9_gate.run(ctx)

    def fabricate_key_number(self, value=0.75):
        """Transcription error: the claim's RR is not in the snippet (source says 0.80)."""
        rec = copy.deepcopy(self.w.r["clm_kn1"])
        rec["numeric"]["value"] = value
        rec["double_extraction"]["second_value"] = {"value": value}
        self.w.replace("clm_kn1", rec)

    def ambiguous(self, claim_ids=None, block_ref="B5"):
        # Case C of PL-0: the numbers are those of the source, the wording is ambiguous.
        return {"block_ref": block_ref, "kind": "number",
                "claim_ids": [self.w.cid("kn1")] if claim_ids is None else claim_ids,
                "description": "表現の曖昧さ: 相対リスクと信頼区間が一続きで、どちらが主要結果か読み違えうる。値は原文どおり。"}

    def test_c_type_ambiguous_wording_is_residual_and_publishes(self):
        s8, out = self.gate([self.ambiguous()])
        self.assertEqual(s8["checks_failed"], [])
        self.assertTrue(out["passed"])
        self.assertNotIn("_goto", out)
        self.assertEqual(out["defects"], 0)
        [res] = out["residual_review_defects"]
        self.assertEqual(res["kind"], "number")
        self.assertEqual(res["number_check"]["status"], "verified")
        self.assertEqual(res["number_check"]["claim_ids"], [self.w.cid("kn1")])
        self.assertGreater(res["number_check"]["values_checked"], 0)

    def test_number_defect_without_claim_ids_uses_the_numbers_the_block_shows(self):
        _s8, out = self.gate([self.ambiguous(claim_ids=[])])
        self.assertTrue(out["passed"])
        self.assertEqual(out["residual_review_defects"][0]["number_check"]["claim_ids"], [self.w.cid("kn1")])

    def test_verified_number_defect_still_goes_back_while_budget_remains(self):
        _s8, out = self.gate([self.ambiguous()], returns=self.limit - 1)
        self.assertFalse(out["passed"])
        self.assertEqual(out["_goto"], "S7")
        self.assertTrue(any(r["check_id"] == "S8" for r in out["repairs"]))

    def test_fabricated_number_blocks_without_a_review_defect(self):
        self.fabricate_key_number()
        s8, out = self.gate([])
        self.assertIn("MC-2", s8["checks_failed"])
        self.assertFalse(out["passed"])
        self.assertIn("MC-2", out["failed_checks"])
        self.assertIn("G2", out["failed_gates"])

    def test_fabricated_number_blocks_with_a_number_defect(self):
        self.fabricate_key_number()
        _s8, out = self.gate([dict(self.ambiguous(), description="値の相違: 原文は 0.80")])
        self.assertFalse(out["passed"])
        self.assertIn("MC-2", out["failed_checks"])

    def test_per_claim_mc2_decides_even_if_stored_checks_passed(self):
        # S8 ran on correct data; the claim is wrong by the time S9 judges (e.g. stale
        # checks): the per-claim MC-2 at S9 still stops it.
        review = {"defects": [self.ambiguous()], "advice": []}
        s8ctx = FakeCtx(self.job_dir, self.services({"review_write": [review]}), self.outputs, stage="S8")
        s8ctx.finish(s8_review.run(s8ctx))
        self.fabricate_key_number()
        util.atomic_write_json(self.job_dir / "stages" / "S9" / "output.json",
                               {"article_id": self.article["id"], "returns": self.limit})
        out = s9_gate.run(FakeCtx(self.job_dir, self.services({}), self.outputs, stage="S9"))
        self.assertFalse(out["passed"])
        self.assertIn("MC-2", out["_reason"])
        self.assertEqual(out["defects"], 1)

    def test_number_defect_on_a_claim_the_block_does_not_cite_blocks(self):
        _s8, out = self.gate([self.ambiguous(claim_ids=[self.w.cid("defn")])])
        self.assertFalse(out["passed"])
        self.assertIn("特定できない", out["_reason"])

    def test_number_defect_on_a_block_without_numbers_blocks(self):
        # Caveats block cites a claim without a numeric payload: nothing to check.
        _s8, out = self.gate([self.ambiguous(claim_ids=[self.w.cid("unc")], block_ref="B7")])
        self.assertFalse(out["passed"])
        self.assertIn("照合できる数値がない", out["_reason"])

    def test_non_number_residuals_unchanged(self):
        mismatch = dict(self.ambiguous(), kind="mismatch", description="言い回しの食い違い")
        _s8, out = self.gate([mismatch, self.ambiguous()])
        self.assertTrue(out["passed"])
        self.assertEqual(sorted(d["kind"] for d in out["residual_review_defects"]), ["mismatch", "number"])
        self.assertNotIn("number_check", out["residual_review_defects"][0])


class ClaimNumberCheckTests(unittest.TestCase):
    """Per-claim MC-2 with PL-0 C's composite value ("154研究、7837人")."""

    class View:
        def __init__(self, recs):
            self.recs = {r["id"]: r for r in recs}

        def get(self, _kind, rid):
            return self.recs.get(rid)

    def claim(self, value):
        snp = {"id": "snp_00000000000000c1", "record_type": "snippet", "source_version_id": None,
               "text": "このレビューには、パーキンソン病患者7837人を含む154件のRCTが含まれた。"}
        clm = {"id": "clm_00000000000000c1", "record_type": "claim", "evidence": [snp["id"]],
               "numeric": {"value": value, "ci_low": None, "ci_high": None, "arms": []}}
        body = {"top": {"summary": [], "glossary": []},
                "modules": {"effect": {"blocks": [{"type": "claim", "claim_ids": [clm["id"]],
                                                  "text": "別のレビューでは、{{num:%s:numeric.value}}のRCT" % clm["id"]}]}}}
        return clm, body, self.View([snp, clm])

    def test_composite_value_in_source_passes(self):
        clm, body, view = self.claim("154研究、7837人")
        checked, failures = C.claim_number_check(clm, body, view)
        self.assertEqual((checked, failures), (1, []))

    def test_transcription_error_fails(self):
        clm, body, view = self.claim("154研究、7873人")
        checked, failures = C.claim_number_check(clm, body, view)
        self.assertEqual(checked, 1)
        self.assertEqual(len(failures), 1)


if __name__ == "__main__":
    unittest.main()
