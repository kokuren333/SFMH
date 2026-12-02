"""WP-M2-07 (4): runner request/response files, call IDs, start_worker, and the mock hub end to end.

The mock hub is the reference dispatch (tools/entry/hub_reference/sfmh_dispatch.py)
with the transport replaced by a local directory and a direct runner call, and a
fake Discord that records sends and fails a given number of times.
"""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest

from harness.entry import runner as R
from harness.util import ROOT

from tests.test_entry_fixtures import CHANNEL, SITE, USER, EntryTestCase, load_dispatch


class FakeDiscord:
    def __init__(self):
        self.sent = []
        self.fail_next = 0
        self.counter = 0

    def send_reply(self, channel_id, reply_to, text):
        if self.fail_next > 0:
            self.fail_next -= 1
            raise ConnectionError("discord unavailable")
        self.counter += 1
        message_id = f"80000000000000{self.counter:04d}"
        self.sent.append({"id": message_id, "channel_id": channel_id, "reply_to": reply_to, "text": text})
        return message_id


def discord_message(message_id, content, *, mention=True, reply_to=None, author=USER, attachments=None):
    msg = {"id": message_id, "channel_id": CHANNEL, "author": {"id": author},
           "content": ("<@555000000000000000> " if mention else "") + content,
           "mentions": [{"id": "555000000000000000"}] if mention else [],
           "attachments": attachments or [], "timestamp": "2026-11-29T10:00:00+09:00"}
    if reply_to:
        msg["message_reference"] = {"message_id": reply_to}
    return msg


class RunnerFileTests(EntryTestCase):
    def setUp(self):
        super().setUp()
        self.calls = self.data / "entry" / "calls"
        self.calls.mkdir(parents=True)

    def put(self, call_id, request):
        path = self.calls / f"req-{call_id}.json"
        path.write_text(json.dumps(request, ensure_ascii=False), encoding="utf-8")
        return path

    def res(self, call_id):
        return json.loads((self.calls / f"res-{call_id}.json").read_text(encoding="utf-8"))

    def test_submit_call_writes_response_and_drops_request(self):
        req = self.put("c1", {"protocol": R.PROTOCOL, "action": "submit",
                              "event": self.event("脳卒中の再発予防は")})
        R.run_call("c1", self.service, self.calls)
        res = self.res("c1")
        self.assertTrue(res["ok"])
        self.assertEqual(res["decision"], "accepted")
        self.assertFalse(req.exists())  # carried the posted text
        self.assertEqual(sorted(p.name for p in self.calls.iterdir()), ["res-c1.json"])  # no temp left
        self.assertNotIn("脳卒中の再発予防は", json.dumps(res, ensure_ascii=False))
        log = self.cfg.log_file.read_text(encoding="utf-8")
        self.assertIn('"call_id": "c1"', log)
        self.assertNotIn("脳卒中", log)

    def test_invalid_call_ids_rejected(self):
        for bad in ("../x", "a b", "", "x" * 65, "req-1.json"):
            with self.assertRaises(R.RequestError):
                R.run_call(bad, self.service, self.calls)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(R.main(["--call-id", "../evil"], service=self.service), 2)
        self.assertIn("RUNNER_BAD_ID", stderr.getvalue())

    def test_bad_requests_get_error_responses(self):
        (self.calls / "req-b1.json").write_text("{not json", encoding="utf-8")
        R.run_call("b1", self.service, self.calls)
        self.assertEqual((self.res("b1")["ok"], self.res("b1")["error"]["type"]), (False, "bad_request"))
        self.put("b2", {"action": "drop_tables"})
        R.run_call("b2", self.service, self.calls)
        self.assertIn("unknown action", self.res("b2")["error"]["message"])
        self.put("b3", {"action": "submit", "event": {"message_id": "1", "text": "秘密の問い"}})
        R.run_call("b3", self.service, self.calls)
        self.assertFalse(self.res("b3")["ok"])
        self.assertNotIn("秘密の問い", json.dumps(self.res("b3"), ensure_ascii=False))
        self.put("b4", {"protocol": "sfmh-entry/9", "action": "ping"})
        R.run_call("b4", self.service, self.calls)
        self.assertFalse(self.res("b4")["ok"])

    def test_ping_status_and_start_worker(self):
        self.assertEqual(R.handle({"action": "ping"}, self.service)["pong"], self.clock())
        sub = self.service.submit(self.event("脂質異常症の目標値は", message_id="91"))
        by_msg = R.handle({"action": "status", "message_id": "91"}, self.service)
        self.assertEqual(by_msg["job"]["id"], sub["job_id"])
        self.assertEqual(by_msg["job"]["state"], "QUEUED")
        by_job = R.handle({"action": "status", "job_id": sub["job_id"]}, self.service)
        self.assertEqual(by_job["messages"], ["91"])
        self.assertFalse(R.handle({"action": "status", "message_id": "nope"}, self.service)["found"])
        self.assertEqual(R.handle({"action": "start_worker"}, self.service)["worker"], "started")
        self.assertEqual(R.handle({"action": "start_worker"}, self.service)["worker"], "already_running")
        self.launcher.current = "missing"
        self.assertEqual(R.handle({"action": "start_worker"}, self.service)["worker"], "missing")
        self.assertEqual(self.launcher.started, ["SFMHWORKER"])

    def test_calls_dir_is_outside_the_public_files(self):
        spec = importlib.util.spec_from_file_location("check_public_files_ref", ROOT / "tools" / "check_public_files.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        rel = self.cfg.calls_dir.relative_to(self.data.parent).as_posix()
        self.assertTrue(rel.startswith("data/"))
        self.assertTrue(module.is_private_path(rel + "/req-1.json"))
        self.assertTrue(module.is_private_path(self.cfg.store_path.relative_to(self.data.parent).as_posix()))
        for public in ("tools/entry/runner.ps1", "tools/entry/run_worker.bat",
                       "tools/entry/register_worker_task.ps1", "tools/entry/hub_reference/sfmh_dispatch.py",
                       "harness/entry/runner.py", "config/entry.toml", "docs/ENTRY_TRANSPORT.md"):
            self.assertFalse(module.is_private_path(public), public)
            self.assertFalse(module.is_generated_artifact(public), public)


class MockHubTests(EntryTestCase):
    def setUp(self):
        super().setUp()
        self.ref = load_dispatch()
        self.calls = self.data / "entry" / "calls"
        transport = self.ref.LocalDirTransport(self.calls, lambda cid: R.run_call(cid, self.service, self.calls),
                                               timeout=5)
        self.discord = FakeDiscord()
        self.hub = self.ref.Dispatcher(transport, self.discord, channel_id=CHANNEL, bot_user_id="555000000000000000")

    def test_post_receipt_completion(self):
        self.hub.on_message(discord_message("1001", "パーキンソン病のレッドフラッグは"))
        self.assertEqual(len(self.discord.sent), 1)
        receipt = self.discord.sent[0]
        self.assertEqual(receipt["reply_to"], "1001")
        self.assertIn("受け付けました（質問クエリ）", receipt["text"])
        self.assertEqual(self.launcher.started, ["SFMHWORKER"])  # job created -> start_worker
        job_id = self.db.list()[0]["id"]
        self.hub.poll_outbox()
        self.assertEqual(len(self.discord.sent), 1)  # nothing while the job runs
        self.publish_fake(job_id)
        self.hub.poll_outbox()
        done = self.discord.sent[1]
        self.assertEqual(done["reply_to"], "1001")
        self.assertIn(SITE + "a/parkinson-red-flags/", done["text"])
        self.hub.poll_outbox()
        self.assertEqual(len(self.discord.sent), 2)
        # responses are consumed by the hub; submit requests (posted text) are deleted on read;
        # other requests stay until the runner's 2-day housekeeping, as in SFSH
        self.assertEqual(list(self.calls.glob("res-*.json")), [])
        self.assertEqual([h for h in self.scan_for("レッドフラッグは") if h.startswith("entry")], [])

    def test_failure_report(self):
        self.hub.on_message(discord_message("1002", "多発性硬化症の再発予防は"))
        self.block_fake(self.db.list()[0]["id"])
        self.hub.poll_outbox()
        text = self.discord.sent[-1]["text"]
        self.assertIn("公開できませんでした", text)
        self.assertIn("ゲート G2", text)
        self.assertIn("できること:", text)

    def test_send_failure_is_retried_until_sent_once(self):
        self.discord.fail_next = 1
        self.hub.on_message(discord_message("1003", "片頭痛の急性期治療は"))
        self.assertEqual(self.discord.sent, [])
        self.hub.poll_outbox()
        self.assertEqual(self.discord.sent, [])  # backoff
        self.clock.advance(seconds=self.cfg.retry_backoff_seconds[0])
        self.hub.poll_outbox()
        self.assertEqual([s["reply_to"] for s in self.discord.sent], ["1003"])
        self.clock.advance(hours=2)
        self.hub.poll_outbox()
        self.assertEqual(len(self.discord.sent), 1)

    def test_duplicate_post_events_create_one_job(self):
        msg = discord_message("1004", "てんかん重積の初期治療は")
        self.hub.on_message(msg)
        self.hub.on_message(msg)
        self.assertEqual(len(self.db.list()), 1)
        self.assertEqual(len(self.discord.sent), 1)

    def test_unmentioned_and_rejected(self):
        self.hub.on_message(discord_message("1005", "雑談です", mention=False))
        self.assertEqual(self.discord.sent, [])
        self.hub.on_message(discord_message("1006", "うちの患者 80歳女性 どうすれば"))
        self.assertIn("診療判断", self.discord.sent[0]["text"])
        self.assertEqual(self.db.list(), [])
        self.assertEqual(self.scan_for("80歳女性"), [])

    def test_hub_resends_after_a_crashed_call(self):
        self.hub.resend_wait_seconds = 0
        left = {"n": 1}

        def checkpoint(name):
            if name == "after_reception" and left["n"]:
                left["n"] -= 1
                raise RuntimeError("process died")  # the runner answers ok=false (internal)
        self.service.checkpoint = checkpoint
        response = self.hub.on_message(discord_message("1010", "重症筋無力症の治療は"))
        self.assertTrue(response["ok"])
        self.assertTrue(response.get("recovered"))
        self.assertEqual(len(self.db.list()), 1)
        self.assertEqual([s["reply_to"] for s in self.discord.sent], ["1010"])

    def test_clarification_round_trip_through_hub(self):
        self.hub.on_message(discord_message("1007", "- 高血圧の第一選択薬\n- 糖尿病の診断基準"))
        estimate = self.discord.sent[0]
        self.assertIn("見積もり", estimate["text"])
        self.assertEqual(self.db.list(), [])
        self.hub.on_message(discord_message("1008", "承認", reply_to=estimate["id"]))
        self.assertEqual(self.db.list()[0]["kind"], "batch")
        self.assertEqual(self.discord.sent[1]["reply_to"], "1007")


class MockHubToolTests(EntryTestCase):
    """tools/entry/mock_hub.py (the WP-M2-08 trial helper) in process, on a temporary data dir."""

    def load(self):
        spec = importlib.util.spec_from_file_location("mock_hub_tool", ROOT / "tools" / "entry" / "mock_hub.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_post_poll_sent(self):
        tool = self.load()
        common = ["--data-dir", str(self.data), "--author", USER, "--no-worker"]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(tool.main(["post", "重症筋無力症の診断基準は", "--message-id", "4001", *common],
                                       service=self.service), 0)
        self.assertIn('"decision": "accepted"', out.getvalue())
        self.assertEqual(self.launcher.started, [])  # --no-worker
        job_id = self.db.list()[0]["id"]
        self.publish_fake(job_id)
        with contextlib.redirect_stdout(io.StringIO()):
            tool.main(["poll", *common], service=self.service)
        lines = [json.loads(line) for line in
                 (self.data / "entry" / "mock_discord.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([line["reply_to"] for line in lines], ["4001", "4001"])
        self.assertIn(SITE + "a/parkinson-red-flags/", lines[1]["text"])


class SchtasksLauncherTests(unittest.TestCase):
    def fake(self, returncode, stdout=b""):
        calls = []

        def run(args, **kw):
            calls.append(args)
            return subprocess.CompletedProcess(args, returncode, stdout, b"")
        return run, calls

    def test_states_and_start(self):
        from harness.entry.ports import SchtasksLauncher
        import locale
        enc = locale.getpreferredencoding(False)
        if enc.lower() in ("cp932", "utf-8", "utf8"):
            run, calls = self.fake(0, '"\\SFMHWORKER","N/A","実行中"\r\n'.encode(enc))
            self.assertEqual(SchtasksLauncher(run).state("SFMHWORKER"), "running")
            self.assertEqual(calls[0][:3], ["schtasks", "/Query", "/TN"])
        run, calls = self.fake(0, b'"\\SFMHWORKER","N/A","Ready"\r\n')
        self.assertEqual(SchtasksLauncher(run).state("SFMHWORKER"), "ready")
        run, calls = self.fake(0, b'"\\SFMHWORKER","N/A","Running"\r\n')
        self.assertEqual(SchtasksLauncher(run).state("SFMHWORKER"), "running")
        run, calls = self.fake(1)
        self.assertEqual(SchtasksLauncher(run).state("SFMHWORKER"), "missing")
        SchtasksLauncher(self.fake(0)[0]).start("SFMHWORKER")
        with self.assertRaises(RuntimeError):
            SchtasksLauncher(self.fake(1)[0]).start("SFMHWORKER")


class DetachedWorkerLauncherTests(unittest.TestCase):
    def test_state_and_start_via_pidfile(self):
        from harness.entry.ports import DetachedWorkerLauncher
        import tempfile
        spawned = []

        class FakeProc:
            pid = os.getpid()  # a pid that is certainly alive: this process

        def popen(args, **kw):
            spawned.append((args, kw))
            return FakeProc()

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            launcher = DetachedWorkerLauncher(root, root / "data", popen=popen)
            self.assertEqual(launcher.state("SFMHWORKER"), "ready")  # no pidfile yet
            launcher.start("SFMHWORKER")
            self.assertEqual(len(spawned), 1)
            args, kw = spawned[0]
            self.assertEqual(args[1:], ["-I", "-m", "harness", "worker", "--until-idle",
                                        "--data-dir", str(root / "data")])
            self.assertTrue(kw.get("start_new_session"))
            self.assertEqual(launcher.state("SFMHWORKER"), "running")  # pidfile points at a live pid
            launcher.start("SFMHWORKER")  # already running: no second spawn
            self.assertEqual(len(spawned), 1)
            (root / "data" / "entry" / "worker.pid").write_text("999999999", encoding="ascii")
            self.assertEqual(launcher.state("SFMHWORKER"), "ready")  # stale pid


@unittest.skipUnless(shutil.which("powershell"), "Windows PowerShell is required")
class RunnerPs1Tests(EntryTestCase):
    def run_ps1(self, *args):
        env = dict(os.environ, SFMH_DATA_DIR=str(self.data))
        return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                               str(ROOT / "tools" / "entry" / "runner.ps1"), *args],
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              env=env, timeout=120, stdin=subprocess.DEVNULL)

    def test_bad_id_and_ping(self):
        bad = self.run_ps1("..\\evil")
        self.assertEqual(bad.returncode, 2)
        self.assertIn("RUNNER_BAD_ID", bad.stdout)
        calls = self.data / "entry" / "calls"
        calls.mkdir(parents=True)
        (calls / "req-p1.json").write_text(json.dumps({"protocol": R.PROTOCOL, "action": "ping"}), encoding="utf-8")
        ok = self.run_ps1("p1")
        self.assertIn("RUNNER_DONE", ok.stdout, ok.stderr)
        res = json.loads((calls / "res-p1.json").read_text(encoding="utf-8-sig"))
        self.assertTrue(res["ok"])
        self.assertIn("pong", res)
        self.assertEqual([p.name for p in calls.glob("*.tmp")], [])


if __name__ == "__main__":
    unittest.main()
