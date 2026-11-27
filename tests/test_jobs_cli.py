import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from harness import cli
from harness.jobs import JobDB
from harness.services import Services
from tests.fixtures_jobs.process_worker import CONFIG, pipeline


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)

    def cli(self, *args):
        env = {**os.environ, "SFMH_DATA_DIR": self.temp.name, "SFMH_TEST_PIPELINE": "1"}
        env.pop("SFMH_FAULT", None)
        completed = subprocess.run([sys.executable, "-I", "-m", "harness", *args],
                                   env=env, capture_output=True, encoding="utf-8", timeout=20)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return json.loads(completed.stdout)

    def test_subprocess_submit_worker_status_json_with_fallback(self):
        job = self.cli("submit", "調査する問い", "--type", "criteria", "--slug", "criteria-example", "--json")
        self.assertRegex(job["id"], r"^job_[0-9a-f]{16}$")
        self.assertEqual(job["input"]["text"], "調査する問い")
        result = self.cli("worker", "--until-idle", "--json")
        self.assertEqual(result["processed"], 1)
        status = self.cli("status", job["id"], "--json")
        self.assertEqual(status["state"], "DONE")
        self.assertEqual(len(status["stages"]), 13)
        self.assertEqual(len(self.cli("list", "--json")), 1)
        self.assertEqual(len(self.cli("status", "--json")), 1)
        self.assertEqual(self.cli("redo", job["id"], "--from", "S5", "--json")["state"], "QUEUED")
        self.assertEqual(self.cli("cancel", job["id"], "--json")["state"], "CANCELLED")

    def test_once_processes_one_complete_job(self):
        first = self.cli("submit", "最初の問い", "--json")
        second = self.cli("submit", "次の問い", "--json")
        self.assertEqual(self.cli("worker", "--once", "--json")["processed"], 1)
        states = [self.cli("status", job["id"], "--json")["state"] for job in (first, second)]
        self.assertCountEqual(states, ["DONE", "QUEUED"])

    def test_injected_pipeline_and_registered_extension(self):
        services = Services(CONFIG, self.folder)
        def invoke(args):
            stream = io.StringIO()
            with contextlib.redirect_stdout(stream):
                code = cli.main(args, services=services, pipeline=pipeline())
            self.assertEqual(code, 0, stream.getvalue())
            return json.loads(stream.getvalue())
        job = invoke(["submit", "試験の問い", "--json"])
        invoke(["worker", "--until-idle", "--json"])
        self.assertEqual(JobDB(self.folder).get(job["id"])["state"], "DONE")
        cli.register_command("test-extension", lambda parser: parser.add_argument("--value"),
                             lambda args, services, db: {"value": args.value})
        self.addCleanup(cli._COMMANDS.pop, "test-extension")
        self.assertEqual(invoke(["test-extension", "--value", "example", "--json"]), {"value": "example"})

    def test_machine_readable_error_and_data_dir_option(self):
        completed = subprocess.run([sys.executable, "-I", "-m", "harness", "--json", "status", "unknown",
                                    "--data-dir", str(self.folder)], capture_output=True, encoding="utf-8", timeout=20)
        self.assertEqual(completed.returncode, 1)
        self.assertEqual(json.loads(completed.stdout)["error"]["type"], "ValueError")
        self.assertTrue((self.folder / "jobs/jobs.sqlite").exists())
