from collections import Counter
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

from harness.errors import GateBlocked, PermanentError, TransientError
from harness.jobs import JobDB, Worker, submit
from harness.jobs.report import run as report_stage
from harness.services import Services
from harness.util import read_json
from tests.fixtures_jobs.process_worker import CONFIG


class ExecutorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.at = datetime.fromisoformat("2026-01-01T00:00:00+00:00")
        self.db = JobDB(self.temp.name, clock=lambda: self.at.isoformat(timespec="seconds"))
        self.services = Services(CONFIG, Path(self.temp.name))
        self.job_id = submit(self.db, "調査テスト")["id"]
        self.calls = Counter()
        self.overrides = {}
        self.delays = []

    def stage(self, ctx):
        self.calls[ctx.stage] += 1
        if ctx.stage in self.overrides:
            return self.overrides[ctx.stage](ctx)
        return {"stage": ctx.stage, **({"_built": True} if ctx.stage == "S10" else {})}

    def pipeline(self):
        return [(f"S{i}", self.stage) for i in range(13)]

    def sleep(self, seconds):
        self.delays.append(seconds)
        self.at += timedelta(seconds=seconds)

    def worker(self, **options):
        return Worker(self.db, self.pipeline(), self.services, sleep=self.sleep,
                      retry_delay=lambda retry: 2 ** (retry - 1), **options)

    def test_outputs_and_completed_stages_reused(self):
        self.overrides["S1"] = lambda ctx: {"previous": ctx.outputs("S0")}
        worker = self.worker()
        self.assertEqual(worker.run_until_idle(), 1)
        self.assertEqual(self.db.get(self.job_id)["state"], "DONE")
        self.assertEqual(self.calls, Counter({f"S{i}": 1 for i in range(13)}))
        self.assertEqual(len(self.db.stages(self.job_id)), 13)
        self.assertEqual(self.db.stages(self.job_id)["S1"]["status"], "COMPLETED")
        saved = read_json(self.db.workspace(self.job_id) / "stages/S1/input.json")
        self.assertIn("S0", saved["outputs"])
        self.assertEqual(worker.run_until_idle(), 0)

    def test_transient_retries_up_to_limit_and_records_error(self):
        def failure(ctx):
            raise TransientError("temporary")
        self.overrides["S4"] = failure
        self.worker().run_until_idle()
        job = self.db.get(self.job_id)
        self.assertEqual(job["state"], "FAILED")
        self.assertEqual(self.calls["S4"], 4)
        self.assertEqual(self.delays, [1, 2, 4])
        error = json.loads(job["error"])
        self.assertEqual((error["stage"], error["type"], error["retries"]), ("S4", "TransientError", 3))
        self.assertEqual(read_json(self.db.workspace(self.job_id) / "report.json")["state"], "FAILED")

    def test_transient_success_does_not_repeat_prior_stage(self):
        def failure(ctx):
            if self.calls["S4"] < 3:
                raise TransientError("temporary")
            return {"ok": True}
        self.overrides["S4"] = failure
        self.worker().run_until_idle()
        self.assertEqual(self.db.get(self.job_id)["state"], "DONE")
        self.assertEqual((self.calls["S3"], self.calls["S4"]), (1, 3))

    def test_permanent_and_gate_error_do_not_retry(self):
        for error, expected in ((PermanentError("bad"), "FAILED"), (GateBlocked("G2"), "GATE_BLOCKED")):
            with self.subTest(expected=expected):
                self.overrides["S4"] = lambda ctx, exc=error: (_ for _ in ()).throw(exc)
                self.worker().run_until_idle()
                self.assertEqual(self.db.get(self.job_id)["state"], expected)
                self.assertEqual(self.delays, [])
                self.assertTrue(self.db.redo(self.job_id, [f"S{i}" for i in range(4, 13)]))

    def test_sufficiency_returns_are_bounded_and_memo_is_invalidated(self):
        memos = []
        def collect(ctx):
            return ctx.memo("collect", lambda: memos.append(len(memos)) or {"generation": len(memos)})
        self.overrides["S3"] = collect
        self.overrides["S5"] = lambda ctx: {"_goto": "S3", "_reason": "named shortage"}
        self.worker().run_until_idle()
        self.assertEqual(self.db.get(self.job_id)["state"], "DONE")
        self.assertEqual((self.calls["S2"], self.calls["S3"], self.calls["S5"]), (1, 3, 3))
        self.assertEqual(len(memos), 3)

    def test_gate_repair_limit_blocks_and_never_builds(self):
        self.overrides["S9"] = lambda ctx: {"_goto": "S7", "_repair": True}
        self.worker().run_until_idle()
        self.assertEqual(self.db.get(self.job_id)["state"], "GATE_BLOCKED")
        self.assertEqual((self.calls["S6"], self.calls["S7"], self.calls["S9"], self.calls["S10"]), (1, 3, 3, 0))

    def test_resume_blocked_gate_checks_it_again_before_publication(self):
        self.overrides["S9"] = lambda ctx: {"_block": "G2"}
        self.worker().run_until_idle()
        self.assertTrue(self.db.resume(self.job_id))
        self.worker().run_until_idle()
        self.assertEqual(self.db.get(self.job_id)["state"], "GATE_BLOCKED")
        self.assertEqual((self.calls["S9"], self.calls["S10"]), (2, 0))
        self.overrides.pop("S9")
        self.assertTrue(self.db.resume(self.job_id))
        self.worker().run_until_idle()
        self.assertEqual(self.db.get(self.job_id)["state"], "DONE")
        self.assertEqual(self.calls["S10"], 1)

    def test_return_counter_survives_worker_restart(self):
        def collect(ctx):
            if self.calls["S3"] == 2:
                raise SystemExit("simulated abrupt interruption")
            return {}
        self.overrides["S3"] = collect
        self.overrides["S5"] = lambda ctx: {"_goto": "S3", "_reason": "named shortage"}
        with self.assertRaises(SystemExit):
            self.worker().run_until_idle()
        self.assertEqual(self.db.recover(0, alive=lambda _: False), 1)
        self.worker().run_until_idle()
        self.assertEqual(self.db.get(self.job_id)["state"], "DONE")
        self.assertEqual(self.calls["S5"], 3)
        self.assertEqual(sum(event["kind"] == "goto" for event in self.db.events(self.job_id)), 2)

    def test_missing_input_fails_job_instead_of_stranding_lease(self):
        (self.db.workspace(self.job_id) / "input.json").unlink()
        self.worker().run_until_idle()
        self.assertEqual(self.db.get(self.job_id)["state"], "FAILED")
        self.assertIsNone(self.db.get(self.job_id)["owner"])

    def test_explicit_block_and_bad_stage_control(self):
        for result, state in (({"_block": "G1"}, "GATE_BLOCKED"),
                              ({"_goto": "S3"}, "FAILED"), ({"_built": True}, "FAILED"),
                              (["bad"], "FAILED")):
            with self.subTest(result=result):
                self.overrides["S5"] = lambda ctx, value=result: value
                self.worker().run_until_idle()
                self.assertEqual(self.db.get(self.job_id)["state"], state)
                self.assertTrue(self.db.redo(self.job_id, [f"S{i}" for i in range(5, 13)]))

    def test_publication_retry_waits_built_then_succeeds(self):
        def publish(ctx):
            if self.calls["S11"] == 1:
                raise TransientError("push unavailable")
            return {"verified": True}
        self.overrides["S11"] = publish
        self.overrides["S12"] = report_stage
        worker = self.worker()
        self.assertTrue(worker.run_once())
        job = self.db.get(self.job_id)
        self.assertEqual(job["state"], "BUILT")
        self.assertEqual(self.calls["S11"], 1)
        self.assertIsNotNone(job["next_attempt_at"])
        self.assertFalse(worker.run_once())
        self.assertFalse((self.db.workspace(self.job_id) / "report.json").exists())
        self.at += timedelta(seconds=1)
        self.assertTrue(worker.run_once())
        self.assertEqual(self.db.get(self.job_id)["state"], "DONE")
        self.assertEqual((self.calls["S10"], self.calls["S11"], self.calls["S12"]), (1, 2, 1))
        self.assertTrue(read_json(self.db.workspace(self.job_id) / "report.json")["publication"]["verified"])

    def test_publication_exhaustion_waits_for_explicit_resume(self):
        self.overrides["S11"] = lambda ctx: (_ for _ in ()).throw(TransientError("push"))
        worker = self.worker()
        worker.run_once()
        for _ in range(4):
            worker.run_once()
            self.at += timedelta(seconds=100)
        self.assertEqual(self.db.get(self.job_id)["state"], "BUILT")
        self.assertEqual(self.calls["S11"], 4)
        self.assertFalse(worker.run_once())
        self.assertEqual(read_json(self.db.workspace(self.job_id) / "report.json")["error"]["type"], "TransientError")
        self.overrides.pop("S11")
        self.assertTrue(self.db.resume(self.job_id))
        worker.run_until_idle()
        self.assertEqual(self.db.get(self.job_id)["state"], "DONE")

    def test_redo_invalidates_only_requested_tail_and_rejects_active_job(self):
        worker = self.worker()
        worker.run_until_idle()
        self.assertTrue(self.db.redo(self.job_id, [f"S{i}" for i in range(5, 13)]))
        worker.run_until_idle()
        self.assertEqual((self.calls["S4"], self.calls["S5"], self.calls["S11"]), (1, 2, 2))
        self.assertFalse(self.db.resume(self.job_id))

    def test_memo_reused_on_retry_and_rejects_paths(self):
        costs = []
        def extract(ctx):
            for key in ("../escape", "/absolute", "..", "a/b"):
                with self.assertRaises(ValueError):
                    ctx.memo(key, lambda: None)
            value = ctx.memo("call", lambda: costs.append("cost") or {"value": 3})
            if self.calls["S4"] == 1:
                raise TransientError("after saved call")
            return value
        self.overrides["S4"] = extract
        self.worker().run_until_idle()
        self.assertEqual(costs, ["cost"])

    def test_heartbeat_runs_during_slow_stage(self):
        def slow(ctx):
            with self.db.transaction() as conn:
                conn.execute("UPDATE jobs SET heartbeat_at='2000-01-01T00:00:00+00:00' WHERE id=?", (ctx.job_id,))
            deadline = time.monotonic() + 2
            while self.db.get(ctx.job_id)["heartbeat_at"].startswith("2000"):
                if time.monotonic() > deadline:
                    self.fail("No heartbeat while stage was active")
                time.sleep(0.01)
            self.assertEqual(self.db.recover(0), 0)
            return {}
        self.overrides["S4"] = slow
        self.worker(heartbeat_interval=0.02).run_until_idle()
        self.assertEqual(self.db.get(self.job_id)["state"], "DONE")

    def test_forever_stops_and_rejects_bad_poll(self):
        worker = self.worker()
        with self.assertRaises(ValueError):
            worker.run_forever(0)
        thread = threading.Thread(target=worker.run_forever, kwargs={"poll": 0.01})
        thread.start()
        try:
            deadline = time.monotonic() + 3
            while self.db.get(self.job_id)["state"] != "DONE":
                if time.monotonic() > deadline:
                    self.fail("Worker did not finish")
                time.sleep(0.01)
        finally:
            worker.stop()
            thread.join(3)
        self.assertFalse(thread.is_alive())
