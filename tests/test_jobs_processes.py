from collections import Counter
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from harness.jobs import FileLock, JobDB, submit
from harness.jobs.locks import owner_alive
from harness.util import read_json


class ProcessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.db = JobDB(self.folder)

    def command(self, mode, *args):
        return [sys.executable, "-I", "-m", "tests.fixtures_jobs.process_worker", mode, str(self.folder), *args]

    def run_process(self, mode, *args, fault=None):
        env = {**os.environ}
        env.pop("SFMH_FAULT", None)
        if fault:
            env["SFMH_FAULT"] = fault
        return subprocess.run(self.command(mode, *args), env=env, capture_output=True, timeout=20)

    def test_each_stage_crash_resumes_without_duplicate_completed_effects(self):
        for number in range(13):
            with self.subTest(stage=f"S{number}"), tempfile.TemporaryDirectory() as folder:
                original = self.folder
                self.folder = Path(folder)
                try:
                    db = JobDB(folder)
                    job_id = submit(db, "再開試験")["id"]
                    crashed = self.run_process("worker", fault=f"S{number}:mid")
                    self.assertEqual(crashed.returncode, 97, crashed.stderr.decode("utf-8"))
                    runs = db.stages(job_id)
                    self.assertEqual(runs[f"S{number}"]["status"], "RUNNING")
                    for previous in range(number):
                        self.assertEqual(runs[f"S{previous}"]["status"], "COMPLETED")
                    self.assertFalse(owner_alive(db.get(job_id)["owner"]))
                    resumed = self.run_process("worker")
                    self.assertEqual(resumed.returncode, 0, resumed.stderr.decode("utf-8"))
                    self.assertEqual(db.get(job_id)["state"], "DONE")
                    effects = (db.workspace(job_id) / "effects.txt").read_text(encoding="utf-8").splitlines()
                    self.assertEqual(Counter(effects), Counter({f"S{i}": 1 for i in range(13)}))
                    self.assertEqual(db.stages(job_id)[f"S{number}"]["attempt"], 2)
                finally:
                    self.folder = original

    def test_two_processes_claim_only_once(self):
        job_id = submit(self.db, "同時取得試験")["id"]
        children = [subprocess.Popen(self.command("claim", label), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    for label in ("first", "second")]
        try:
            deadline = time.monotonic() + 10
            while not all((self.folder / (label + ".ready")).exists() for label in ("first", "second")):
                if time.monotonic() > deadline:
                    self.fail("Children failed to reach barrier")
                time.sleep(0.01)
            (self.folder / "go").touch()
            for child in children:
                _, error = child.communicate(timeout=15)
                self.assertEqual(child.returncode, 0, error.decode("utf-8"))
            results = [read_json(self.folder / (label + ".result.json")) for label in ("first", "second")]
            self.assertEqual(sum(item is not None for item in results), 1)
            self.assertEqual(next(item for item in results if item)["id"], job_id)
            self.assertEqual(sum(event["kind"] == "claimed" for event in self.db.events(job_id)), 1)
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                child.communicate()

    def test_lock_live_owner_exclusion_and_dead_owner_reclamation(self):
        lock_path = self.folder / "publication.lock"
        first, second = FileLock(lock_path), FileLock(lock_path)
        self.assertTrue(first.acquire())
        self.assertTrue(owner_alive(read_json(lock_path)["owner"]))
        self.assertIn("acquired_at", read_json(lock_path))
        self.assertFalse(second.acquire())
        second.release()
        self.assertTrue(lock_path.exists())
        first.release()
        crashed = self.run_process("lock-crash")
        self.assertEqual(crashed.returncode, 97, crashed.stderr.decode("utf-8"))
        self.assertFalse(owner_alive(read_json(lock_path)["owner"]))
        with FileLock(lock_path):
            self.assertTrue(lock_path.exists())
        self.assertFalse(lock_path.exists())
