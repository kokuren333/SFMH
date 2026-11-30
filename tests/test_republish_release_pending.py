"""tools/release_pending.py (D-108) and the S11 batch guard (D-107).

Real git with a local bare origin (as tests/test_publish_s11.py). The release
tool may rename publish_pending.json only when the batch provably did nothing;
S11 must not write a batch for a render_hash failure, and must keep resuming a
batch left by an earlier run exactly as before.
"""

from dataclasses import asdict
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from harness import util
from harness.ckg.diff import DiffWriter
from harness.ckg.store import CKGStore
from harness.config import load_config
from harness.errors import PermanentError
from harness.jobs import JobDB
from harness.publish import publish_batch
from harness.services import Services
from harness.site import RenderedArticle
from tools import release_pending as RL

NOW = "2026-11-27T12:00:00+09:00"
LATER = "2026-11-30T01:23:40+09:00"


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.remote = self.root / "origin.git"
        self.repo = self.root / "site"
        self.data = self.root / "private"
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        self.env["GIT_TERMINAL_PROMPT"] = "0"
        self.git("init", "--bare", "--initial-branch=main", str(self.remote), cwd=self.root)
        self.git("clone", str(self.remote), str(self.repo), cwd=self.root)
        self.git("config", "user.name", "Unused Repository Identity")
        self.git("config", "user.email", "unused@noreply.invalid")
        self.config = load_config(util.ROOT / "config" / "sfmh.toml")
        self.config["site"]["build"].update(repo_dir=str(self.repo),
                                            author_name="Publication Bot", author_email="publication@noreply.invalid")
        self.store = CKGStore(self.data / "ckg")
        self.services = Services(self.config, self.data, ckg=self.store)
        self.db = JobDB(self.data)
        self.job = self.make_job(1)

    def git(self, *args, cwd=None):
        result = subprocess.run(["git", "-C", str(cwd or self.repo), "-c", "credential.helper=", *args],
                                env=self.env, stdin=subprocess.DEVNULL, capture_output=True,
                                encoding="utf-8", timeout=30)
        if result.returncode:
            self.fail(f"local git failed: {args[0]}: {result.stderr}")
        return result.stdout.strip()

    def make_job(self, n, *, state=None):
        job = util.new_id("job", str(n))
        slug = f"sample-{n}"
        workspace = self.data / "jobs" / job
        self.db.create(job, {"text": slug})
        DiffWriter(workspace).add({"id": util.new_id("entity", slug), "record_type": "entity", "schema_version": 1,
                                   "entity_type": "concept", "name_ja": f"合成概念 {n}", "name_en": None,
                                   "codes": {}, "aliases": []})
        self.render(job, n, "本文")
        if state:
            self.set_state(job, state)
        return job

    def render(self, job, n, text):
        article = RenderedArticle(f"sample-{n}", f"合成記事 {n}", "term",
                                  {"index.html": f"<h1>合成記事 {n}</h1><p>{text}</p>"},
                                  [{"term": f"合成語 {n}", "kind": "canonical"}], "2026-11-27", f"input-{n}")
        util.atomic_write_json(self.data / "jobs" / job / "render" / f"sample-{n}.json", asdict(article))

    def set_state(self, job, state, owner=None):
        with self.db.transaction() as conn:
            conn.execute("UPDATE jobs SET state=?, owner=?, current_stage='S11' WHERE id=?", (state, owner, job))

    def publish(self, jobs=None, clock=NOW):
        return publish_batch(jobs or [self.job], services=self.services, clock=lambda: clock)

    @property
    def pending_path(self):
        return self.data / "site_build" / "publish_pending.json"

    def progress(self, job=None):
        return util.read_json(self.data / "jobs" / (job or self.job) / "stages/S11/progress.json")


class S11BatchGuardTests(Base):
    def test_render_hash_mismatch_leaves_no_batch_and_blocks_nothing(self):
        self.publish()
        head = self.git("rev-parse", "HEAD")
        before = self.progress()
        self.render(self.job, 1, "調べ直した本文")  # a published job redone: S10 output changed
        with self.assertRaisesRegex(PermanentError, "^S10 output changed after publication began; use a new job$"):
            self.publish(clock=LATER)
        self.assertFalse(self.pending_path.exists())
        self.assertEqual(self.progress(), before)  # nothing written for the refused job
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        # The next job is not blocked by a left-over batch (the THIN_FIX accident).
        second = self.make_job(2)
        self.publish([second], clock=LATER)
        self.assertFalse(self.pending_path.exists())
        self.assertTrue((self.repo / "a/sample-2/index.html").exists())

    def test_render_hash_mismatch_inside_a_new_group_writes_no_batch_for_the_others(self):
        self.publish()
        self.render(self.job, 1, "調べ直した本文")
        second = self.make_job(2)
        with self.assertRaisesRegex(PermanentError, "S10 output changed after publication began"):
            self.publish([second, self.job], clock=LATER)
        self.assertFalse(self.pending_path.exists())
        self.assertFalse((self.data / "jobs" / second / "stages/S11/progress.json").exists())

    def test_batch_left_by_an_earlier_run_is_still_resumed_first(self):
        second, third = self.make_job(2), self.make_job(3)
        util.atomic_write_json(self.pending_path, {"id": util.new_id("merge", "earlier"), "job_ids": [second],
                                                   "repo_dir": str(self.repo.resolve()), "at": NOW})
        self.publish([third])
        self.assertFalse(self.pending_path.exists())
        for n in (2, 3):
            self.assertTrue((self.repo / f"a/sample-{n}/index.html").exists())
        self.assertTrue(self.progress(second)["steps"]["verify"]["done"])

    def test_left_batch_with_changed_render_keeps_failing_as_before(self):
        self.publish()
        self.render(self.job, 1, "調べ直した本文")
        pending = {"id": util.new_id("merge", "earlier"), "job_ids": [self.job],
                   "repo_dir": str(self.repo.resolve()), "at": LATER}
        util.atomic_write_json(self.pending_path, pending)
        second = self.make_job(2)
        with self.assertRaisesRegex(PermanentError, "S10 output changed after publication began"):
            self.publish([second], clock=LATER)
        self.assertEqual(util.read_json(self.pending_path), pending)  # the resume path is unchanged


class ReleaseToolTests(Base):
    def setUp(self):
        super().setUp()
        self.publish()  # job 1 published once (11-27)
        self.render(self.job, 1, "調べ直した本文")
        self.set_state(self.job, "FAILED")
        self.pending = {"id": util.new_id("merge", "batch"), "job_ids": [self.job],
                        "repo_dir": str(self.repo.resolve()), "at": LATER}
        util.atomic_write_json(self.pending_path, self.pending)
        self.config_path = self.root / "config.json"

    def run_tool(self, *extra):
        argv = ["--data-dir", str(self.data), *extra]
        original = RL.load_config
        RL.load_config = lambda _path: self.config
        try:
            return RL.main(argv, clock=lambda: "2026-11-30T09:00:00+09:00")
        finally:
            RL.load_config = original

    def unmet(self):
        return RL.check(util.read_json(self.pending_path), data=self.data, repo=self.repo.resolve(),
                        store=self.store, db=self.db)

    def released(self):
        return sorted((self.data / "site_build" / "pending_released").glob("*.json"))

    def test_dry_run_reports_and_changes_nothing(self):
        self.assertEqual(self.unmet(), [])
        self.assertEqual(self.run_tool(), 0)
        self.assertTrue(self.pending_path.exists())
        self.assertEqual(self.released(), [])
        self.assertNotIn(RL.EVENT, [e["kind"] for e in self.db.events(self.job)])

    def test_apply_renames_the_batch_and_records_an_event(self):
        self.assertEqual(self.run_tool("--apply"), 0)
        self.assertFalse(self.pending_path.exists())
        [moved] = self.released()
        self.assertEqual(moved.name, f"{self.pending['id']}_20261130T090000.json")
        self.assertEqual(util.read_json(moved), self.pending)
        [event] = [e for e in self.db.events(self.job) if e["kind"] == RL.EVENT]
        data = json.loads(event["data"])
        self.assertEqual((data["batch_id"], data["batch_at"]), (self.pending["id"], LATER))
        # Publication works again.
        second = self.make_job(2)
        self.publish([second], clock="2026-11-30T10:00:00+09:00")
        self.assertTrue((self.repo / "a/sample-2/index.html").exists())

    def assert_refused(self, fragment):
        unmet = self.unmet()
        self.assertTrue(any(fragment in u for u in unmet), unmet)
        self.assertEqual(self.run_tool("--apply"), 1)
        self.assertTrue(self.pending_path.exists())
        self.assertEqual(self.released(), [])
        self.assertNotIn(RL.EVENT, [e["kind"] for e in self.db.events(self.job)])

    def test_push_intent_is_refused(self):
        util.atomic_write_json(self.pending_path, dict(self.pending, push_intent=self.git("rev-parse", "HEAD")))
        self.assert_refused("push_intent")

    def test_merge_recorded_after_the_batch_is_refused(self):
        progress = self.progress()
        progress["steps"]["merge"]["at"] = "2026-11-30T01:23:41+09:00"
        util.atomic_write_json(self.data / "jobs" / self.job / "stages/S11/progress.json", progress)
        self.assert_refused("merge の記録")

    def test_ckg_journal_after_the_batch_is_refused(self):
        journal = self.store._read_journal(self.progress()["merge_id"])
        journal["at"] = "2026-11-30T02:00:00+09:00"
        self.store._write_journal(journal)
        self.assert_refused("CKG 統合")

    def test_interrupted_ckg_merge_finished_by_recover_is_refused(self):
        self.store._write_journal({"merge_id": util.new_id("merge", "half"), "seq": 99, "state": "intent",
                                   "at": NOW, "diff_hash": "x", "diff_dir": "x", "ops": [], "unchanged": []})
        self.assertEqual(self.run_tool("--apply"), 1)  # refused once: recover finished something
        self.assertTrue(self.pending_path.exists())
        self.assertEqual(self.released(), [])
        self.assertEqual(self.store._read_journal(util.new_id("merge", "half"))["state"], "committed")
        self.assertEqual(self.unmet(), [])  # a second look finds nothing left to finish

    def test_ckg_merge_in_an_unknown_state_is_refused(self):
        self.store._write_journal({"merge_id": util.new_id("merge", "odd"), "seq": 99, "state": "preparing",
                                   "at": NOW, "diff_hash": "x", "diff_dir": "x", "ops": [], "unchanged": []})
        self.assert_refused("やりかけの CKG 統合")

    def test_dirty_site_checkout_is_refused(self):
        (self.repo / "stray.txt").write_text("x", encoding="utf-8")
        self.assert_refused("clean でない")

    def test_head_not_on_the_remote_is_refused(self):
        (self.repo / "local.txt").write_text("x", encoding="utf-8")
        self.git("add", "local.txt")
        self.git("commit", "-m", "local only")
        self.assert_refused("リモートの先頭と一致しない")

    def test_owned_job_is_refused(self):
        self.set_state(self.job, "FAILED", owner="host:123:abc")
        self.assert_refused("所有者がいる")

    def test_non_terminal_job_is_refused(self):
        self.set_state(self.job, "BUILT")
        self.assert_refused("終端")

    def test_other_checkout_is_refused(self):
        util.atomic_write_json(self.pending_path, dict(self.pending, repo_dir=str(self.root / "elsewhere")))
        self.assert_refused("repo_dir")

    def test_no_batch_is_a_no_op(self):
        self.pending_path.unlink()
        self.assertEqual(self.run_tool("--apply"), 0)
        self.assertEqual(self.released(), [])


if __name__ == "__main__":
    unittest.main()
