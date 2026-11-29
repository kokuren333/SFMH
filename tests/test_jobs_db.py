import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from harness.jobs import JobDB, submit
from harness.jobs.states import TRANSITIONS
from harness.util import read_json


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = JobDB(self.temp.name, clock=lambda: "2026-01-01T00:00:00+00:00")
        self.job = submit(self.db, "調査用の問い", type="cq", slug="sample-question")
        self.job_id = self.job["id"]

    def test_schema_wal_timeout_and_append_only_events(self):
        with self.db.connection() as conn:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], 10000)
            for operation in ("DELETE FROM events", "UPDATE events SET kind='changed'"):
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(operation)

    def test_state_graph_and_stale_compare_and_swap(self):
        self.assertFalse(self.db.transition(self.job_id, "DONE", "RUNNING"))
        self.assertFalse(self.db.transition(self.job_id, "RECEIVED", "QUEUED"))
        self.assertTrue(self.db.transition(self.job_id, "QUEUED", "RUNNING"))
        self.assertFalse(self.db.transition(self.job_id, "RUNNING", "DONE"))
        self.assertIn("WAITING_USER", TRANSITIONS["RUNNING"])
        self.assertIn("DUPLICATE", TRANSITIONS["RECEIVED"])

    def test_intake_retains_original_text_and_validates(self):
        self.assertEqual(read_json(self.db.workspace(self.job_id) / "input.json")["text"], "調査用の問い")
        cases = [("10.1234/example", "doi"), ("PMID: 12345", "pmid"),
                 ("https://example.invalid/paper", "url"), ("問い", "text")]
        for text, expected in cases:
            job = submit(self.db, text)
            self.assertEqual(json.loads(job["input"])["input_kind"], expected)
        for kwargs in ({"text": " "}, {"text": "x", "type": "no_such_type"},
                       {"text": "x", "slug": "../bad"}, {"text": "https://"}):
            with self.assertRaises(ValueError):
                submit(self.db, **kwargs)
        with self.assertRaises(ValueError):
            self.db.workspace("../escape")

    def test_environment_data_dir_and_explicit_override(self):
        with patch.dict("os.environ", {"SFMH_DATA_DIR": str(Path(self.temp.name) / "env")}):
            self.assertEqual(JobDB().data_dir, (Path(self.temp.name) / "env").resolve())
            self.assertEqual(JobDB(self.temp.name).data_dir, Path(self.temp.name).resolve())

    def test_recovery_requires_old_heartbeat_and_dead_owner(self):
        self.db.claim("unknown-owner")
        self.assertEqual(self.db.recover(30, alive=lambda _: False), 0)
        self.assertEqual(self.db.recover(0, alive=lambda _: True), 0)
        self.assertEqual(self.db.recover(0, alive=lambda _: False), 1)
        self.assertEqual(self.db.get(self.job_id)["state"], "QUEUED")
        self.assertIsNone(self.db.get(self.job_id)["owner"])

    def test_cancel_only_queued_or_waiting(self):
        self.assertTrue(self.db.transition(self.job_id, "QUEUED", "CANCELLED"))
        self.assertFalse(self.db.transition(self.job_id, "CANCELLED", "RUNNING"))
        self.assertIsNone(self.db.claim("worker"))
