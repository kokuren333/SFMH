"""S1-S5 under the real stage executor (WP-M1-02): S5->S3 return, round detection, outputs."""

import json
import tempfile
import unittest
from pathlib import Path

from harness.jobs import JobDB, Worker, submit
from harness.jobs.intake import run as intake
from harness.research import STAGES
from harness.util import read_json
from tests.fixtures_research import data
from tests.fixtures_research import helpers as h

H3_PASS = {"items": [{"id": "H3", "passed": True, "reason": "SR の有害事象表を確認"}]}


class ExecutorIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def pipeline(self, s4):
        def passthrough(ctx):
            return {"_built": True} if ctx.stage == "S10" else {"stage": ctx.stage}
        stages = {"S0": intake, **STAGES, "S4": s4}
        return [(f"S{i}", stages.get(f"S{i}", passthrough)) for i in range(13)]

    def test_cq_job_returns_once_and_completes(self):
        db = JobDB(self.dir, clock=lambda: data.NOW)
        services = h.cq_services(self.dir, sufficiency=[H3_PASS, H3_PASS])   # today = 2026: guideline old
        job_id = submit(db, data.CQ_TEXT)["id"]
        worker = Worker(db, self.pipeline(h.fake_s4_cq), services, sleep=lambda s: None,
                        retry_delay=lambda r: 0)
        worker.run_until_idle()
        self.assertEqual(db.get(job_id)["state"], "DONE", db.get(job_id).get("error"))
        gotos = [e for e in db.events(job_id) if e["kind"] == "goto"]
        self.assertEqual(len(gotos), 1)
        self.assertIn("guideline_old", json.loads(gotos[0]["data"])["reason"])
        workspace = db.workspace(job_id)
        s3 = read_json(workspace / "stages/S3/output.json")
        s5 = read_json(workspace / "stages/S5/output.json")
        self.assertEqual((s3["mode"], s3["round"]), ("return", 1))
        self.assertEqual(s5["s3_round"], 1)
        self.assertNotIn("_goto", s5)
        self.assertEqual([r["id"] for r in s5["table"]], ["E1", "E2", "E3", "H1", "H2", "H3"])
        searches = [c["query"] for c in services.searcher.calls]
        self.assertEqual(len(searches), len(set(searches)))      # the return added one new search only
        self.assertEqual(searches[-1], s3["shortfalls_addressed"][0]["query"])
        for stage in ("S1", "S2", "S3", "S5"):
            self.assertEqual(db.stages(job_id)[stage]["status"], "COMPLETED")

    def test_criteria_job_returns_for_the_source_floor_then_ends(self):
        # THIN_FIX (D-101/D-103): before, the criteria job ended without a return (C1-C3 met).
        # Now the floor (a source per condition) is short, S5 returns to S3 for each sharing line,
        # and research ends when the queries ran out (not at the return limit, a safety valve).
        clock = "2020-06-01T12:00:00+09:00"
        db = JobDB(self.dir, clock=lambda: clock)
        services = h.cr_services(self.dir, now=clock)
        job_id = submit(db, data.CR_TEXT)["id"]
        Worker(db, self.pipeline(h.fake_s4_criteria), services, sleep=lambda s: None,
               retry_delay=lambda r: 0).run_until_idle()
        self.assertEqual(db.get(job_id)["state"], "DONE", db.get(job_id).get("error"))
        gotos = [e for e in db.events(job_id) if e["kind"] == "goto"]
        self.assertTrue(gotos)
        self.assertLess(len(gotos), services.config["research"]["max_s5_s3_returns"])
        self.assertFalse([e for e in db.events(job_id) if e["kind"] == "return_limit"])
        s5 = read_json(db.workspace(job_id) / "stages/S5/output.json")
        self.assertEqual({r["id"]: r["status"] for r in s5["table"]},
                         {"C1": "pass", "C2": "pass", "C3": "pass", "C4": "pass", "C5": "pass", "C9": "fail",
                          "H1": "not_applicable", "H2": "not_applicable", "H3": "not_applicable"})
        self.assertEqual(s5["research_end"], "exhausted")

if __name__ == "__main__":
    unittest.main()
