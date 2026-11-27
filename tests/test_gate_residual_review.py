"""D-50: after the repair budget, non-number review defects stop blocking; number defects and machine checks still block."""
import tempfile
import unittest
from pathlib import Path

from harness.gate import s9_gate
from harness.services import Services
from tests.fixtures_gate.fake_ctx import FakeCtx

CONFIG = {"quality": {"gate_repair_limit": 2}}
PASSING_CHECK = {"id": "MC-3", "passed": True, "blocking": "gate", "gate": "G1", "details": []}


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

    def test_number_defect_still_blocks_after_budget(self):
        out = run([self.NUMBER], returns=2)
        self.assertFalse(out["passed"])
        self.assertIn("G2", out["failed_gates"])

    def test_machine_failure_still_blocks_after_budget(self):
        failing = dict(PASSING_CHECK, passed=False, details=["missing snippet"])
        out = run([self.MISMATCH], returns=2, checks=(failing,))
        self.assertFalse(out["passed"])


if __name__ == "__main__":
    unittest.main()
