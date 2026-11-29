"""WP-M2-07 fix 4: a crash between the reception record and job creation never loses the post
and never makes two jobs. Crash points are injected through EntryService.checkpoint:

- after_reception: reception recorded the message ID; the entry store has nothing yet
- after_begin: the 「受付中」 record (reserved job ID + event) is written; no job yet
- after_job_created: the job exists under the reserved ID; not mapped, no receipt yet
"""

import threading
import unittest

from tests.test_entry_fixtures import EntryTestCase

POINTS = ("after_reception", "after_begin", "after_job_created")


class Crash(BaseException):
    """Stands for the process dying (not caught by `except Exception`)."""


def crash_at(point, times=1):
    left = {"n": times}

    def checkpoint(name):
        if name == point and left["n"] > 0:
            left["n"] -= 1
            raise Crash(point)
    return checkpoint


class RecoveryTests(EntryTestCase):
    TEXT = "パーキンソン病のレッドフラッグは"

    def crashed_submit(self, point, message_id="5001", times=1, text=None):
        service = self.make_service()
        service.checkpoint = crash_at(point, times)
        with self.assertRaises(Crash):
            service.submit(self.event(text or self.TEXT, message_id=message_id))

    def jobs(self):
        return self.db.list()

    def receipts(self, message_id="5001"):
        return [n for n in self.service.store.notices() if n["id"] == f"{message_id}.receipt"]

    def assert_one_job_mapped(self, message_id="5001"):
        jobs = self.jobs()
        self.assertEqual(len(jobs), 1)
        row = self.service.store.message(message_id)
        self.assertEqual((row["state"], row["job_id"]), ("open", jobs[0]["id"]))
        self.assertIsNone(row["payload"])  # the event is only kept while 「受付中」
        self.assertEqual(len(self.receipts(message_id)), 1)
        self.assertIn(jobs[0]["id"], self.receipts(message_id)[0]["text"])
        return jobs[0]["id"]

    def test_resend_after_each_crash_point_makes_exactly_one_job(self):
        for point in POINTS:
            with self.subTest(point=point):
                self.setUp()
                self.crashed_submit(point)
                self.assertLessEqual(len(self.jobs()), 1)
                self.clock.advance(seconds=self.cfg.takeover_seconds)
                res = self.service.submit(self.event(self.TEXT, message_id="5001"))
                self.assertEqual(res["decision"], "accepted")
                self.assertTrue(res.get("recovered"))
                job_id = self.assert_one_job_mapped()
                self.assertEqual(res["job_id"], job_id)
                self.assertEqual([n["id"] for n in res["notices"]], ["5001.receipt"])
                # further resends change nothing
                again = self.service.submit(self.event(self.TEXT, message_id="5001"))
                self.assertEqual((again["decision"], again["job_id"], again["notices"]),
                                 ("already_processed", job_id, []))
                self.assert_one_job_mapped()

    def test_sweep_recovers_without_resend_once_the_record_exists(self):
        for point in ("after_begin", "after_job_created"):
            with self.subTest(point=point):
                self.setUp()
                self.crashed_submit(point)
                self.assertEqual(self.service.outbox_pull()["notices"], [])  # within the window: not taken over
                self.clock.advance(seconds=self.cfg.takeover_seconds)
                notices = self.service.outbox_pull()["notices"]
                self.assertEqual([n["id"] for n in notices], ["5001.receipt"])
                self.assert_one_job_mapped()
                self.clock.advance(hours=1)
                self.service.outbox_pull()
                self.assert_one_job_mapped()

    def test_crash_before_any_entry_record_needs_the_resend(self):
        self.crashed_submit("after_reception")
        self.clock.advance(hours=1)
        self.assertEqual(self.service.outbox_pull()["notices"], [])
        self.assertEqual(self.jobs(), [])
        self.service.submit(self.event(self.TEXT, message_id="5001"))
        self.assert_one_job_mapped()

    def test_resend_while_the_first_call_is_in_flight_does_nothing(self):
        self.crashed_submit("after_begin")  # stands for a call that has not finished yet
        res = self.service.submit(self.event(self.TEXT, message_id="5001"))
        self.assertEqual((res["decision"], res["notices"]), ("already_processed", []))
        self.assertEqual(self.jobs(), [])

    def test_repeated_crashes_still_one_job(self):
        self.crashed_submit("after_job_created")
        for _ in range(2):
            self.clock.advance(seconds=self.cfg.takeover_seconds)
            service = self.make_service()
            service.checkpoint = crash_at("after_job_created")
            with self.assertRaises(Crash):
                service.submit(self.event(self.TEXT, message_id="5001"))
            self.assertEqual(len(self.jobs()), 1)
        self.clock.advance(seconds=self.cfg.takeover_seconds)
        self.service.outbox_pull()
        self.assert_one_job_mapped()

    def test_parallel_takeover_by_two_sweeps_creates_one_job(self):
        self.crashed_submit("after_begin")
        self.clock.advance(seconds=self.cfg.takeover_seconds)
        services = [self.make_service() for _ in range(4)]
        barrier = threading.Barrier(4)

        def go(service):
            barrier.wait()
            service.outbox_pull()

        threads = [threading.Thread(target=go, args=(s,)) for s in services]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assert_one_job_mapped()

    def test_recovered_job_reports_completion_once(self):
        self.crashed_submit("after_job_created")
        self.clock.advance(seconds=self.cfg.takeover_seconds)
        self.service.outbox_ack([{"id": n["id"], "ok": True, "discord_message_id": "x"}
                                 for n in self.service.outbox_pull()["notices"]])
        job_id = self.assert_one_job_mapped()
        self.publish_fake(job_id)
        done = self.service.outbox_pull()["notices"]
        self.assertEqual([(n["kind"], n["reply_to"]) for n in done], [("completed", "5001")])

    def test_rejected_crash_is_answered_on_resend_and_text_not_kept(self):
        secret = "うちの患者 72歳男性 ドネペジルをどうすれば"
        self.crashed_submit("after_reception", text=secret)
        res = self.service.submit(self.event(secret, message_id="5001"))
        self.assertEqual(res["decision"], "rejected")
        self.assertEqual(len(self.receipts()), 1)
        self.assertEqual(self.jobs(), [])
        self.assertEqual(self.scan_for("ドネペジル"), [])

    def test_clarification_scene_recovers_once(self):
        batch = "- 高血圧の第一選択薬\n- 糖尿病の診断基準"
        self.crashed_submit("after_begin", text=batch)
        self.clock.advance(seconds=self.cfg.takeover_seconds)
        notices = self.service.outbox_pull()["notices"]
        self.assertEqual([n["id"] for n in notices], ["5001.estimate"])
        self.assertEqual(self.service.store.message("5001")["state"], "waiting")
        self.assertEqual(len(self.service.store.clarifications()), 1)
        self.assertEqual(self.jobs(), [])


if __name__ == "__main__":
    unittest.main()
