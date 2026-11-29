"""WP-M2-07 (1): notice keys, lease, ack, resend, attempt limit, 2000-char fit."""

import unittest

from harness.entry import texts as T
from harness.entry.store import EntryStore

from tests.test_entry_fixtures import CHANNEL, EntryTestCase


class OutboxTests(EntryTestCase):
    def add(self, key="m1.receipt", text="受け付けました"):
        return self.service.store.add_notice(key, kind="receipt", reply_to="m1", text=text, channel_id=CHANNEL)

    def pull(self, limit=None):
        return self.service.outbox_pull(limit)["notices"]

    def test_same_key_creates_one_notice(self):
        self.assertTrue(self.add())
        self.assertFalse(self.add(text="別の本文"))
        notices = self.service.store.notices()
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["text"], "受け付けました")

    def test_invalid_key_and_kind_rejected(self):
        with self.assertRaises(ValueError):
            self.service.store.add_notice("bad key/../x", kind="receipt", reply_to="m1", text="x")
        with self.assertRaises(ValueError):
            self.service.store.add_notice("ok.key", kind="progress", reply_to="m1", text="x")

    def test_pull_leases_and_success_ack_is_final_and_idempotent(self):
        self.add()
        first = self.pull()
        self.assertEqual([n["id"] for n in first], ["m1.receipt"])
        self.assertEqual(first[0]["attempt"], 1)
        self.assertEqual(self.pull(), [])  # leased: not returned again within the lease
        ack = self.service.outbox_ack([{"id": "m1.receipt", "ok": True, "discord_message_id": "777"}])
        self.assertEqual(ack["results"][0]["result"], "sent")
        again = self.service.outbox_ack([{"id": "m1.receipt", "ok": True, "discord_message_id": "777"}])
        self.assertEqual(again["results"][0]["result"], "already_sent")
        self.clock.advance(hours=1)
        self.assertEqual(self.pull(), [])
        self.assertEqual(self.service.store.notice("m1.receipt")["discord_message_id"], "777")

    def test_failed_ack_returns_the_same_notice_on_a_later_pull(self):
        self.add()
        self.pull()
        result = self.service.outbox_ack([{"id": "m1.receipt", "ok": False, "error": "HTTP 500", "attempt": 1}])
        self.assertEqual(result["results"][0]["result"], "retry")
        self.assertEqual(self.pull(), [])  # backoff (30 s) not yet over
        self.clock.advance(seconds=self.cfg.retry_backoff_seconds[0])
        again = self.pull()
        self.assertEqual([(n["id"], n["attempt"], n["text"]) for n in again], [("m1.receipt", 2, "受け付けました")])
        self.service.outbox_ack([{"id": "m1.receipt", "ok": True, "discord_message_id": "778"}])
        self.clock.advance(hours=2)
        self.assertEqual(self.pull(), [])

    def test_expired_lease_is_resent(self):
        self.add()
        self.pull()
        self.clock.advance(seconds=self.cfg.lease_seconds - 1)
        self.assertEqual(self.pull(), [])
        self.clock.advance(seconds=1)
        self.assertEqual([n["attempt"] for n in self.pull()], [2])

    def test_stale_failure_ack_after_relase_is_ignored(self):
        self.add()
        self.pull()
        self.clock.advance(seconds=self.cfg.lease_seconds)
        self.pull()  # attempt 2
        stale = self.service.outbox_ack([{"id": "m1.receipt", "ok": False, "attempt": 1}])
        self.assertEqual(stale["results"][0]["result"], "stale")
        self.assertEqual(self.service.store.notice("m1.receipt")["state"], "leased")

    def test_attempt_limit_leaves_undeliverable_and_never_touches_jobs(self):
        job = self.db.create("job_00000000000000aa", {"text": "x"}, queue=True) or "job_00000000000000aa"
        self.publish_fake(job)
        self.add()
        for attempt in range(1, self.cfg.max_attempts + 1):
            self.clock.advance(hours=1)
            notices = self.pull()
            self.assertEqual([n["attempt"] for n in notices if n["id"] == "m1.receipt"], [attempt])
            outcome = self.service.outbox_ack([{"id": "m1.receipt", "ok": False, "attempt": attempt}])
        self.assertEqual(outcome["results"][0]["result"], "undeliverable")
        self.clock.advance(hours=1)
        self.assertEqual([n for n in self.pull() if n["id"] == "m1.receipt"], [])
        row = self.service.store.notice("m1.receipt")
        self.assertEqual(row["state"], "undeliverable")
        self.assertEqual(self.db.get(job)["state"], "DONE")  # R-3-7: publication stays
        # a late success is still recorded
        self.assertEqual(self.service.outbox_ack([{"id": "m1.receipt", "ok": True}])["results"][0]["result"], "sent")

    def test_expired_lease_at_limit_becomes_undeliverable(self):
        self.add()
        for _ in range(self.cfg.max_attempts):
            self.pull()
            self.clock.advance(seconds=self.cfg.lease_seconds)
        self.assertEqual(self.pull(), [])
        self.assertEqual(self.service.store.notice("m1.receipt")["state"], "undeliverable")

    def test_pull_limit(self):
        for i in range(5):
            self.add(key=f"m{i}.receipt")
        self.assertEqual(len(self.pull(limit=2)), 2)
        self.assertEqual(len(self.pull()), 3)

    def test_unknown_ack_is_harmless(self):
        self.assertEqual(self.service.outbox_ack([{"id": "nope", "ok": True}])["results"][0]["result"], "unknown")

    def test_store_reopens_existing_file(self):
        self.add()
        again = EntryStore(self.cfg.store_path, clock=self.clock)
        self.assertEqual(len(again.notices()), 1)


class FitTests(unittest.TestCase):
    def test_short_text_unchanged(self):
        self.assertEqual(T.fit("abc", 2000, url="https://x/"), "abc")

    def test_long_text_becomes_summary_and_url(self):
        url = "https://kokuren333.github.io/sfmh-site/a/long-article/"
        text = "記事を公開しました。\n" + url + "\n" + "\n".join("結論の行 " + "あ" * 300 for _ in range(10))
        out = T.fit(text, 2000, url=url, note="（全文は記事のページにあります）")
        self.assertLessEqual(len(out), 2000)
        self.assertTrue(out.endswith(url))
        self.assertIn("記事を公開しました。", out)
        self.assertIn("…", out)
        self.assertEqual(out.count(url), 1)

    def test_single_huge_line(self):
        out = T.fit("あ" * 5000, 2000)
        self.assertLessEqual(len(out), 2000)
        self.assertTrue(out.endswith("…"))


if __name__ == "__main__":
    unittest.main()
