"""THIN_FIX P1: S5 replayed on the records of the 7 thin jobs (before THIN_FIX).

The replay (harness_contracts/thin_fix/replay_s5.py) copies each job of
``thin_fix/before_snapshot/`` and the canonical CKG into a temporary directory and runs the
current S5 on the old S1/S2/S3 outputs and CKG diff (the snapshot and sfmh/data are only read).
Skipped when the snapshot is not on this machine.
"""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

from harness import util
from harness.config import load_config

HC = util.ROOT.parent / "harness_contracts" / "thin_fix"
SNAP = HC / "before_snapshot"
SCALES = {"job_f48a6127d461dbca": "GCS", "job_73671f1c59338d6c": "NIHSS", "job_73d20cddb1af711e": "MoCA",
          "job_d965fb76e04a55f2": "EDSS", "job_90dfba9a6e3ffe62": "UPDRS"}
MS, PL2 = "job_a9a9f935f19a4943", "job_ced35feab4aaeb2f"


def load_replay():
    spec = importlib.util.spec_from_file_location("thinfix_replay_s5", HC / "replay_s5.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@unittest.skipUnless((HC / "replay_s5.py").exists() and SNAP.is_dir()
                     and (util.ROOT / "data" / "ckg" / "records").is_dir(), "THIN_FIX snapshot not present")
class ReplayBeforeSnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        mod = load_replay()
        config = load_config(util.ROOT / "config" / "sfmh.toml")
        cls.results = {}
        for job in list(SCALES) + [MS, PL2]:
            with tempfile.TemporaryDirectory(prefix="sfmh_replay_") as tmp:
                cls.results[job] = mod.replay(SNAP / job, Path(tmp), config)

    def status(self, job):
        return {r["id"]: r["status"] for r in self.results[job]["new"]}

    def test_the_five_scales_are_short_of_the_original_and_the_scoring(self):
        for job, label in SCALES.items():
            with self.subTest(label):
                r = self.results[job]
                self.assertEqual(r["profiles"], ["scale"])
                st = self.status(job)
                self.assertEqual((st["SC1"], st["SC2"]), ("fail", "fail"))
                self.assertFalse(r["efficacy_passed"])
                self.assertEqual(r["goto"], "S3")
                named = {s["item"] for s in r["shortfalls"]}
                self.assertTrue({"SC1", "SC2", "STEP2"} <= named, named)
                self.assertEqual(r["limits"], {"search": 60, "fetch": 240})   # a redo runs on the safety valves
                # before THIN_FIX the old S5 passed every item it had (except NIHSS) and ended
                if label != "NIHSS":
                    self.assertTrue(all(x["status"] == "pass" for x in r["old"]), r["old"])

    def test_gcs_no_longer_passes_and_lacks_the_scores_per_item(self):
        r = self.results["job_f48a6127d461dbca"]
        sc2 = next(x for x in r["new"] if x["id"] == "SC2")
        self.assertIn("項目ごとの点数", sc2["shortfall"])
        self.assertIsNone(r["old_goto"])
        self.assertFalse(r["efficacy_passed"])

    def test_ms_and_the_red_flags(self):
        ms = self.status(MS)
        self.assertEqual({ms[i] for i in ("SC1", "SC2", "SC3")}, {"not_applicable"})
        self.assertEqual(self.results[MS]["goto"], "S3")             # the floor and step 3
        pl2 = self.status(PL2)
        self.assertEqual(pl2["C5"], "fail")                            # the original (Postuma 2015) not fetched
        self.assertIn("C5", {s["item"] for s in self.results[PL2]["shortfalls"]})


if __name__ == "__main__":
    unittest.main()
