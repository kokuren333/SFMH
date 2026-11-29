"""WP-M2-06 `reception-check` CLI: dry run by default, --record for idempotency, no jobs."""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from harness import cli
from harness.config import load_config
from harness.jobs import JobDB
from harness.services import Services
from harness.util import ROOT

USER, CHANNEL = "100000000000000001", "200000000000000002"
ENV = {"SFMH_DISCORD_USER_IDS": USER, "SFMH_DISCORD_CHANNEL_IDS": CHANNEL}


class ReceptionCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / "data"
        self.data.mkdir()
        self.services = Services(load_config(ROOT / "config" / "sfmh.toml"), self.data)

    def write_event(self, text, message_id="m-cli", **extra):
        path = Path(self.temp.name) / f"{message_id}.json"
        path.write_text(json.dumps({
            "message_id": message_id, "channel_id": CHANNEL, "author_id": USER, "text": text,
            "mentioned": True, "received_at": "2026-11-29T10:00:00+09:00", **extra,
        }, ensure_ascii=False), encoding="utf-8")
        return path

    def invoke(self, *args, code=0):
        stream = io.StringIO()
        with mock.patch.dict(os.environ, ENV), contextlib.redirect_stdout(stream):
            self.assertEqual(cli.main([*args], services=self.services), code, stream.getvalue())
        return json.loads(stream.getvalue())

    def test_dry_run_judges_and_writes_nothing(self):
        path = self.write_event("高血圧の第一選択薬は")
        result = self.invoke("reception-check", str(path), "--data-dir", str(self.data), "--json")
        self.assertEqual((result["decision"], result["kind"], result["input_kind"]), ("accepted", "question", "text"))
        self.assertIn("質問クエリ", result["reply"]["text"])
        self.assertFalse((self.data / "reception").exists())
        self.assertEqual(JobDB(self.data).list(), [])

    def test_record_then_already_processed(self):
        path = self.write_event("PMID: 12345678", message_id="m-rec")
        first = self.invoke("reception-check", str(path), "--record", "--data-dir", str(self.data), "--json")
        self.assertEqual((first["decision"], first["input_kind"]), ("accepted", "pmid"))
        second = self.invoke("reception-check", str(path), "--data-dir", str(self.data), "--json")
        self.assertEqual(second["decision"], "already_processed")
        self.assertEqual(JobDB(self.data).list(), [])

    def test_case_consultation_record_keeps_no_text(self):
        text = "うちの患者で血圧が下がらないのですが"
        path = self.write_event(text, message_id="m-case")
        result = self.invoke("reception-check", str(path), "--record", "--data-dir", str(self.data), "--json")
        self.assertEqual(result["decision"], "rejected")
        self.assertIsNone(result["text"])
        for file in (self.data / "reception").rglob("*"):
            if file.is_file():
                self.assertNotIn("血圧", file.read_text(encoding="utf-8"))

    def test_invalid_event_is_machine_readable_error(self):
        path = Path(self.temp.name) / "bad.json"
        path.write_text('{"message_id": "x"}', encoding="utf-8")
        result = self.invoke("reception-check", str(path), "--data-dir", str(self.data), "--json", code=1)
        self.assertEqual(result["error"]["type"], "EventError")

    def test_subprocess_registration(self):
        path = self.write_event("https://x.com/a/status/1 の話は本当か", message_id="m-sub")
        env = {**os.environ, **ENV, "SFMH_DATA_DIR": str(self.data)}
        completed = subprocess.run(
            [sys.executable, "-I", "-m", "harness", "reception-check", str(path), "--json"],
            env=env, capture_output=True, encoding="utf-8", timeout=30, cwd=str(ROOT))
        self.assertEqual(completed.returncode, 0, completed.stderr)
        result = json.loads(completed.stdout)
        self.assertEqual(result["decision"], "accepted")
        self.assertTrue(result["url_tiers"][0]["trigger_only"])
        other = self.write_event("問い", message_id="m-other", author_id="999")
        completed = subprocess.run(
            [sys.executable, "-I", "-m", "harness", "reception-check", str(other), "--json"],
            env=env, capture_output=True, encoding="utf-8", timeout=30, cwd=str(ROOT))
        self.assertEqual(json.loads(completed.stdout)["decision"], "ignored")


if __name__ == "__main__":
    unittest.main()
