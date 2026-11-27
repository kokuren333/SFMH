"""Publication acceptance tests: real git, temporary clone and local bare origin."""

from dataclasses import asdict
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from harness import util
from harness.ckg.diff import DiffWriter
from harness.ckg.store import CKGStore
from harness.config import load_config
from harness.errors import PermanentError, TransientError
from harness.jobs import JobDB, Worker
from harness.publish import publish_batch, run
from harness.publish.gitops import GitOps
from harness.publish.lock import publish_lock
from harness.services import Services
from harness.site import RenderedArticle

NOW = "2026-11-27T12:00:00+09:00"


def child_publish():
    data = Path(sys.argv[1])
    services = Services(util.read_json(data / "test_config.json"), data)
    publish_batch(sys.argv[3:], services=services)


class PublicationTests(unittest.TestCase):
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
        # A local-path remote needs no SSH; assert the configured command is
        # nevertheless read and used, never inherited from a login session.
        self.git("config", "core.sshCommand", "ssh -F test-only-config")
        self.config = load_config(util.ROOT / "config" / "sfmh.toml")
        self.config["site"]["build"].update(repo_dir=str(self.repo),
            author_name="Publication Bot", author_email="publication@noreply.invalid")
        util.atomic_write_json(self.data / "test_config.json", self.config)
        self.store = CKGStore(self.data / "ckg")
        self.services = Services(self.config, self.data, ckg=self.store)
        self.job = self.make_job(1)

    def git(self, *args, cwd=None):
        result = subprocess.run(["git", "-C", str(cwd or self.repo),
                                 "-c", "credential.helper=", *args],
                                env=self.env, stdin=subprocess.DEVNULL,
                                capture_output=True, encoding="utf-8", timeout=30)
        if result.returncode:
            self.fail(f"local git failed: {args[0]}: {result.stderr}")
        return result.stdout.strip()

    def make_job(self, n, *, slug=None):
        job = util.new_id("job", str(n))
        slug = slug or f"sample-{n}"
        workspace = self.data / "jobs" / job
        entity_id = util.new_id("entity", slug)
        DiffWriter(workspace).add({"id": entity_id, "record_type": "entity", "schema_version": 1,
            "entity_type": "concept", "name_ja": f"合成概念 {n}", "name_en": None,
            "codes": {}, "aliases": []})
        article = RenderedArticle(slug, f"合成記事 {n}", "term",
            {"index.html": f"<h1>合成記事 {n}</h1><p>本文</p>"},
            [{"term": f"合成語 {n}", "kind": "canonical"}], "2026-11-27", f"input-{n}")
        util.atomic_write_json(workspace / "render" / f"{slug}.json", asdict(article))
        return job

    def publish(self, jobs=None, **options):
        return publish_batch(jobs or [self.job], services=self.services,
                             clock=lambda: NOW, **options)

    def progress(self, job=None):
        return util.read_json(self.data / "jobs" / (job or self.job) / "stages/S11/progress.json")

    def count(self):
        return int(self.git("rev-list", "--count", "HEAD"))

    def assert_published(self, job=None):
        progress = self.progress(job)
        for step in ("lock", "merge", "build", "commit", "push", "verify", "release"):
            self.assertTrue(progress["steps"][step]["done"], step)
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.git("ls-remote", "origin", "refs/heads/main").split()[0], head)
        self.assertEqual(progress["steps"]["verify"]["remote_head"], head)
        self.assertFalse((self.data / "locks/publish.lock").exists())
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_normal_merge_build_commit_push_progress_and_anonymous_identity(self):
        with patch.dict(os.environ, GIT_AUTHOR_NAME="Inherited Identity",
                        GIT_AUTHOR_EMAIL="inherited@noreply.invalid",
                        GIT_COMMITTER_NAME="Inherited Identity",
                        GIT_COMMITTER_EMAIL="inherited@noreply.invalid"):
            output = self.publish()[self.job]
        self.assert_published()
        self.assertEqual(self.count(), 1)
        self.assertEqual(len(self.store.journals()), 1)
        self.assertTrue(output["push_confirmed"])
        self.assertGreater(output["written_count"], 0)
        self.assertGreater(output["build_seconds"], 0)
        self.assertEqual(self.git("log", "-1", "--format=%an|%ae|%cn|%ce"),
                         "Publication Bot|publication@noreply.invalid|Publication Bot|publication@noreply.invalid")
        self.assertEqual(self.git("log", "-1", "--format=%B"), "Publish sample-1")
        self.assertNotIn(self.job, self.git("log", "-1", "--format=%B"))
        self.assertTrue((self.repo / ".nojekyll").exists())
        self.assertNotIn("progress.json", self.git("ls-files"))

    def test_unchanged_reexecution_does_not_build_commit_or_push(self):
        self.publish()
        first = self.git("rev-parse", "HEAD")
        with patch("harness.publish.s11_publish.build", side_effect=AssertionError("rebuild")), \
             patch.object(GitOps, "push", side_effect=AssertionError("duplicate push")):
            self.publish()
        self.assertEqual(self.git("rev-parse", "HEAD"), first)
        self.assertEqual(self.count(), 1)
        self.assert_published()

    def test_commit_message_uses_only_public_slug_and_version(self):
        workspace = self.data / "jobs" / self.job
        article_id = util.new_id("article", "sample-1")
        revision_id = util.new_id("revision", "sample-1", "3")
        writer = DiffWriter(workspace)
        writer.add({"id": article_id, "record_type": "article", "schema_version": 1,
            "slug": "sample-1", "article_type": "term", "provisional_type": False,
            "dedupe_key": "term:sample-1", "title": "合成記事", "entities": [
                {"entity_id": util.new_id("entity", "sample-1"), "role": "subject"}],
            "pages": ["top"], "claim_usage": [], "citations": [], "pinned_source_versions": [],
            "disclosure": {"a": "term", "b": [], "c": "合成", "d": {}, "e": "合成"},
            "status": "published", "latest_revision": revision_id, "updated_at": NOW})
        writer.add({"id": revision_id, "record_type": "revision", "schema_version": 1,
            "article_id": article_id, "version": 3, "date": "2026-11-27", "trigger": "new",
            "summary": "internal publication note", "changed_claim_ids": []})
        self.publish()
        self.assertEqual(self.git("log", "-1", "--format=%B"), "Publish sample-1 v3")

    def test_push_accepted_but_reply_lost_restarts_with_remote_check(self):
        real_push = GitOps.push
        def lost_reply(git):
            real_push(git)
            raise TransientError("push acknowledgement lost")
        with patch.object(GitOps, "push", lost_reply):
            with self.assertRaises(TransientError):
                self.publish()
        with patch.object(GitOps, "push", side_effect=AssertionError("duplicate push")):
            self.publish()
        self.assertEqual(self.count(), 1)
        self.assertEqual(len(self.store.journals()), 1)
        self.assert_published()

    def test_new_job_with_identical_output_does_not_create_commit(self):
        self.publish()
        second = self.make_job(2, slug="sample-1")
        original = self.data / "jobs" / self.job / "render/sample-1.json"
        util.atomic_write_json(self.data / "jobs" / second / "render/sample-1.json", util.read_json(original))
        # Empty diff is still a journaled, idempotent merge.
        diff = self.data / "jobs" / second / "ckg_diff"
        util.atomic_write_json(diff / "manifest.json", {"ops": []})
        for path in (diff / "entity").glob("*.json"):
            path.unlink()
        output = self.publish([second])[second]
        self.assertEqual(self.count(), 1)
        self.assertEqual(output["written_count"], 0)
        self.assertFalse(self.progress(second)["steps"]["commit"]["created"])

    def test_network_outage_retains_commit_and_recovers_with_one_merge(self):
        offline = self.root / "offline.git"
        self.remote.rename(offline)
        try:
            with self.assertRaises(TransientError):
                self.publish()
        finally:
            offline.rename(self.remote)
        head = self.git("rev-parse", "HEAD")
        self.assertTrue(self.progress()["steps"]["commit"]["done"])
        self.assertNotIn("verify", self.progress()["steps"])
        with patch("harness.publish.s11_publish.build", side_effect=AssertionError("rebuild")):
            self.publish()
        self.assertEqual(self.git("rev-parse", "HEAD"), head)
        self.assertEqual(self.count(), 1)
        self.assertEqual(len(self.store.journals()), 1)
        self.assert_published()

    def child(self, jobs, fault):
        env = {**self.env, "SFMH_FAULT": "S11:" + fault}
        command = [sys.executable, "-I", "-c",
            "import sys; sys.path.insert(0, sys.argv[2]); "
            "from tests.test_publish_s11 import child_publish; child_publish()",
            str(self.data), str(util.ROOT), *jobs]
        return subprocess.run(command, env=env, capture_output=True, encoding="utf-8", timeout=30)

    def test_real_process_crash_points_recover_without_duplicate_merge_or_commit(self):
        for point in ("after_merge", "before_commit", "after_git_commit", "after_commit",
                      "after_push", "after_verify"):
            with self.subTest(point=point):
                # Each iteration adds exactly one independent article/commit.
                job = self.job if point == "after_merge" else self.make_job(10 + len(self.store.journals()))
                before = len(self.store.journals())
                child = self.child([job], point)
                self.assertEqual(child.returncode, 97, child.stderr)
                self.assertTrue((self.data / "locks/publish.lock").exists())
                self.publish([job])
                self.assertEqual(len(self.store.journals()), before + 1)
                self.assertEqual(self.count(), before + 1)
                self.assert_published(job)

    def test_batch_records_order_and_pushes_once(self):
        second = self.make_job(2)
        calls = []
        real_push = GitOps.push
        def counted(git):
            calls.append(git.head())
            return real_push(git)
        with patch.object(GitOps, "push", counted):
            result = self.publish([second, self.job])
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.count(), 2)
        for job in (second, self.job):
            self.assertEqual(result[job]["batch"]["job_ids"], [second, self.job])
            self.assert_published(job)
        self.assertEqual(self.git("log", "--format=%s").splitlines(),
                         ["Publish sample-1", "Publish sample-2"])

    def test_interrupted_batch_finishes_before_new_job_preserving_articles(self):
        second = self.make_job(2)
        third = self.make_job(3)
        child = self.child([self.job, second], "after_commit")
        self.assertEqual(child.returncode, 97, child.stderr)
        self.publish([third])
        self.assertEqual(self.count(), 3)
        self.assertEqual(len(self.store.journals()), 3)
        for n in (1, 2, 3):
            self.assertTrue((self.repo / f"a/sample-{n}/index.html").exists())
        self.assert_published(third)
        self.assertTrue(self.progress(second)["steps"]["verify"]["done"])

    def test_incremental_keeps_existing_article_bytes_and_mtime(self):
        self.publish()
        path = self.repo / "a/sample-1/index.html"
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        second = self.make_job(2)
        result = self.publish([second])[second]
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)
        self.assertNotIn("a/sample-1/index.html", self.progress(second)["steps"]["build"]["report"]["written"])
        self.assertTrue(result["push_confirmed"])

    def test_ls_remote_failure_and_mismatch_are_transient_and_keep_commit(self):
        with patch.object(GitOps, "remote_head", side_effect=TransientError("offline")):
            with self.assertRaises(TransientError):
                self.publish()
        with patch.object(GitOps, "remote_head", return_value="f" * 40):
            with self.assertRaises(TransientError):
                self.publish()
        self.publish()
        self.assertEqual(self.count(), 1)
        self.assertEqual(len(self.store.journals()), 1)

    def test_git_timeout_and_noninteractive_settings(self):
        git = GitOps(self.repo)
        with patch("harness.publish.gitops.subprocess.run", side_effect=subprocess.TimeoutExpired("git", 1)):
            with self.assertRaises(TransientError):
                git.push()
            with self.assertRaises(TransientError):
                git.remote_head()
        completed = subprocess.CompletedProcess([], 0, "", "")
        with patch("harness.publish.gitops.subprocess.run", return_value=completed) as mock:
            git.push()
        args, kwargs = mock.call_args
        self.assertIn("credential.helper=", args[0])
        self.assertEqual(args[0][-3:], ["push", "origin", "main"])
        self.assertEqual(kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(kwargs["env"]["GIT_SSH_COMMAND"], "ssh -F test-only-config -oBatchMode=yes")
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)

    def test_resumed_commit_refuses_unrelated_staged_content(self):
        def stop(job_id, point):
            if point == "before_commit":
                raise InterruptedError("interrupted before commit")
        with self.assertRaises(InterruptedError):
            self.publish(checkpoint=stop)
        util.atomic_write_text(self.repo / "unrelated.txt", "private input")
        self.git("add", "unrelated.txt")
        with self.assertRaises(PermanentError):
            self.publish()
        self.assertNotIn("commit", self.progress()["steps"])
        self.git("rm", "--cached", "unrelated.txt")
        (self.repo / "unrelated.txt").unlink()
        self.publish()
        self.assertNotIn("unrelated.txt", self.git("ls-tree", "-r", "--name-only", "HEAD"))
        self.assert_published()

    def test_rejects_worktree_sharing_harness_git_directory(self):
        self.publish()
        linked = self.root / "linked-site"
        self.git("worktree", "add", "--detach", str(linked))
        with patch.object(util, "ROOT", self.repo):
            with self.assertRaisesRegex(PermanentError, "share the harness"):
                GitOps(linked)

    def test_resume_preserves_already_staged_page_deletion(self):
        path = self.data / "jobs" / self.job / "render/sample-1.json"
        rendered = util.read_json(path)
        rendered["pages"]["sources/index.html"] = "<h1>合成出典</h1>"
        util.atomic_write_json(path, rendered)
        self.publish()
        second = self.make_job(2, slug="sample-1")
        diff = self.data / "jobs" / second / "ckg_diff"
        util.atomic_write_json(diff / "manifest.json", {"ops": []})
        for record in (diff / "entity").glob("*.json"):
            record.unlink()
        def stop(job_id, point):
            if point == "before_commit":
                raise InterruptedError("interrupted with staged deletion")
        with self.assertRaises(InterruptedError):
            self.publish([second], checkpoint=stop)
        self.publish([second])
        self.assertFalse((self.repo / "a/sample-1/sources/index.html").exists())
        self.assertEqual(self.count(), 2)
        self.assert_published(second)

    def test_rejects_harness_checkout_wrong_branch_and_dirty_worktree(self):
        with self.assertRaises(PermanentError):
            GitOps(util.ROOT)
        self.git("checkout", "-b", "other")
        with self.assertRaises(PermanentError):
            self.publish()
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        util.atomic_write_text(self.repo / "unrelated.txt", "private input")
        with self.assertRaises(PermanentError):
            self.publish()
        self.assertEqual(self.store.journals(), [])

    def test_executor_returns_built_on_outage_then_publishes_after_recovery(self):
        db = JobDB(self.data)
        db.create(self.job, {}, queue=True)
        pipeline = [("S10", lambda ctx: {"_built": True}), ("S11", run)]
        worker = Worker(db, pipeline, self.services, retry_delay=lambda _: 0)
        worker.executor.execute(db.claim(worker.owner))
        self.assertEqual(db.get(self.job)["state"], "BUILT")
        offline = self.root / "offline.git"
        self.remote.rename(offline)
        try:
            self.assertTrue(worker.run_once())
            self.assertEqual(db.get(self.job)["state"], "BUILT")
            self.assertEqual(db.stages(self.job)["S11"]["status"], "RETRY")
        finally:
            offline.rename(self.remote)
        self.assertTrue(worker.run_once())
        self.assertEqual(db.get(self.job)["state"], "DONE")
        self.assertEqual(self.count(), 1)
        self.assertEqual(len(self.store.journals()), 1)


class PublicationLockTests(unittest.TestCase):
    def test_dead_owner_is_reclaimed_with_owner_and_acquisition_time(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "locks/publish.lock"
            util.atomic_write_json(path, {"owner": f"{socket.gethostname()}:0:dead", "acquired_at": "old"})
            with publish_lock(directory, clock=lambda: NOW):
                record = util.read_json(path)
                self.assertEqual(record["pid"], os.getpid())
                self.assertEqual(record["acquired_at"], NOW)
                self.assertIn(str(os.getpid()), record["owner"])
            self.assertFalse(path.exists())

    def test_live_owner_waits_until_release_and_busy_timeout_is_transient(self):
        with tempfile.TemporaryDirectory() as directory:
            entered = threading.Event()
            errors = []
            def contender():
                try:
                    with publish_lock(directory, timeout=2):
                        entered.set()
                except BaseException as exc:
                    errors.append(exc)
            with publish_lock(directory):
                with self.assertRaises(TransientError):
                    with publish_lock(directory, timeout=0.02):
                        self.fail("live owner was stolen")
                thread = threading.Thread(target=contender)
                thread.start()
                self.assertFalse(entered.wait(0.15))
            thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])
            self.assertTrue(entered.is_set())
