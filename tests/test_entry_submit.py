"""WP-M2-07 (2): submit (reception -> job creation port -> receipt), idempotency, sweep reports."""

import threading
import unittest

from harness.entry.ports import JobOutcome
from harness.entry.service import strip_mentions

from tests.test_entry_fixtures import CHANNEL, OTHER_CHANNEL, OTHER_USER, SITE, EntryTestCase


class FakeCreator:
    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = []

    def submit_accepted(self, result, event):
        self.calls.append((result.kind, event.message_id))
        return self.outcome


class SubmitTests(EntryTestCase):
    def test_accepted_question_creates_job_and_receipt(self):
        res = self.service.submit(self.event("パーキンソン病のレッドフラッグは"))
        self.assertEqual(res["decision"], "accepted")
        job = self.db.get(res["job_id"])
        self.assertEqual((job["kind"], job["state"]), ("question", "QUEUED"))
        self.assertEqual(len(res["notices"]), 1)
        notice = res["notices"][0]
        self.assertEqual((notice["id"], notice["kind"], notice["reply_to"], notice["channel_id"]),
                         ("900000000000000001.receipt", "receipt", "900000000000000001", CHANNEL))
        self.assertIn("質問クエリ", notice["text"])
        self.assertIn(res["job_id"], notice["text"])
        self.assertIn("型: 分類中", notice["text"])
        self.assertIn(f"レーン: {job['lane']}", notice["text"])
        # mention tokens are removed before the text reaches the job
        self.assertNotIn("<@", job["input"])

    def test_same_message_twice_creates_one_job(self):
        first = self.service.submit(self.event("高血圧の第一選択薬は"))
        second = self.service.submit(self.event("高血圧の第一選択薬は"))
        self.assertEqual(second["decision"], "already_processed")
        self.assertEqual(second["job_id"], first["job_id"])
        self.assertEqual(second["notices"], [])
        self.assertEqual(len(self.db.list()), 1)
        self.assertEqual(len(self.service.store.notices()), 1)

    def test_same_message_in_parallel_creates_one_job(self):
        services = [self.make_service() for _ in range(4)]
        results, barrier = [], threading.Barrier(4)

        def go(service):
            barrier.wait()
            results.append(service.submit(self.event("糖尿病の診断基準は", message_id="900000000000000077")))

        threads = [threading.Thread(target=go, args=(s,)) for s in services]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(r["decision"] for r in results).count("accepted"), 1)
        self.assertEqual(len(self.db.list()), 1)
        self.assertEqual(len(self.service.store.notices()), 1)

    def test_ignored_posts_send_nothing(self):
        cases = [self.event("高血圧の薬は", message_id="1", mentioned=False),
                 self.event("高血圧の薬は", message_id="2", author=OTHER_USER),
                 self.event("高血圧の薬は", message_id="3", channel=OTHER_CHANNEL)]
        for event in cases:
            res = self.service.submit(event)
            self.assertEqual((res["decision"], res["notices"]), ("ignored", []))
        self.assertEqual(self.service.store.notices(), [])
        self.assertEqual(self.db.list(), [])
        self.assertEqual(self.service.outbox_pull()["notices"], [])
        self.assertEqual(self.scan_for("高血圧の薬は"), [])

    def test_case_consultation_rejected_and_text_not_kept(self):
        secret = "うちの患者 72歳男性 ドネペジルをどうすれば"
        res = self.service.submit(self.event(secret))
        self.assertEqual(res["decision"], "rejected")
        self.assertIn("診療判断", res["notices"][0]["text"])
        self.assertEqual(self.db.list(), [])
        self.assertEqual(self.scan_for("ドネペジル"), [])
        self.assertEqual(self.scan_for("72歳男性"), [])

    def test_image_and_pdf_unsupported_and_text_not_kept(self):
        for mid, att, label in (("11", {"filename": "scan.png", "content_type": "image/png"}, "画像"),
                                ("12", {"filename": "paper.pdf", "content_type": "application/pdf"}, "PDF")):
            res = self.service.submit(self.event("この所見を読んでほしい秘密の文", message_id=mid, attachments=[att]))
            self.assertEqual(res["decision"], "unsupported")
            self.assertIn(label, res["notices"][0]["text"])
        self.assertEqual(self.db.list(), [])
        self.assertEqual(self.scan_for("秘密の文"), [])

    def test_bad_event_raises_event_error(self):
        from harness.reception.events import EventError
        with self.assertRaises(EventError):
            self.service.submit({"message_id": "1"})

    def test_duplicate_returns_existing_url_without_job(self):
        url = SITE + "a/hypertension-first-line/"
        creator = FakeCreator(JobOutcome("duplicate", url=url))
        service = self.make_service(creator=creator)
        res = service.submit(self.event("高血圧の第一選択薬は"))
        self.assertIsNone(res["job_id"])
        self.assertIn(url, res["notices"][0]["text"])
        self.assertEqual(self.db.list(), [])
        self.assertEqual(service.store.message("900000000000000001")["state"], "closed")
        self.assertEqual(service.outbox_pull()["swept"], {"completed": 0, "failed": 0, "clarify": 0, "withdrawn": 0})

    def test_joined_job_reports_to_both_posts(self):
        first = self.service.submit(self.event("片頭痛の予防薬は", message_id="21"))
        job_id = first["job_id"]
        creator = FakeCreator(JobOutcome("joined", job_id=job_id))
        service = self.make_service(creator=creator)
        second = service.submit(self.event("片頭痛の予防薬は？", message_id="22"))
        self.assertIn("相乗り", second["notices"][0]["text"])
        self.publish_fake(job_id)
        notices = service.outbox_pull()["notices"]
        completed = sorted((n["reply_to"], n["kind"]) for n in notices if n["kind"] == "completed")
        self.assertEqual(completed, [("21", "completed"), ("22", "completed")])

    def test_creator_failure_reports_without_crash(self):
        class Broken:
            def submit_accepted(self, result, event):
                raise RuntimeError("db locked")
        service = self.make_service(creator=Broken())
        res = service.submit(self.event("貧血の検査は"))
        self.assertIn("ジョブを作れません", res["notices"][0]["text"])

    def test_strip_mentions(self):
        self.assertEqual(strip_mentions("<@123> <@!456> 問い <@&789>"), "問い")


class SweepTests(EntryTestCase):
    def submit(self, text="パーキンソン病のレッドフラッグは", message_id="31"):
        res = self.service.submit(self.event(text, message_id=message_id))
        self.service.outbox_ack([{"id": n["id"], "ok": True, "discord_message_id": "d" + n["id"][:5]}
                                 for n in res["notices"]])
        return res["job_id"]

    def test_no_progress_notice_while_running(self):
        job = self.submit()
        for state in ("RUNNING", "BUILT", "PUBLISHING"):
            self.set_state(job, state, stage="S4")
            self.assertEqual(self.service.outbox_pull()["notices"], [])

    def test_completed_report_has_url_and_materials_once(self):
        job = self.submit()
        self.publish_fake(job, provisional=True)
        notices = self.service.outbox_pull()["notices"]
        self.assertEqual(len(notices), 1)
        n = notices[0]
        self.assertEqual((n["kind"], n["reply_to"], n["id"]), ("completed", "31", f"{job}.completed.31"))
        text = n["text"]
        self.assertIn(SITE + "a/parkinson-red-flags/", text)
        self.assertIn("「パーキンソン病のレッドフラッグ」", text)
        self.assertIn("結論: 早期の転倒は別の疾患を考える手がかりになります。", text)
        self.assertNotIn("ほかの所見も", text)  # one line only
        self.assertNotIn("[1]", text)
        self.assertIn("確実性: 中（ガイドライン記載）", text)
        self.assertIn("仮型を新設", text)
        self.assertIn("害の情報の不足 1 件", text)
        self.assertIn("二重抽出の不一致 1 件", text)
        self.assertIn("未取得の一次情報 2 件", text)
        self.service.outbox_ack([{"id": n["id"], "ok": True, "discord_message_id": "x"}])
        self.clock.advance(hours=3)
        self.assertEqual(self.service.outbox_pull()["notices"], [])
        self.assertEqual(len(self.service.store.notices()), 2)

    def test_missing_materials_are_unknown_not_invented(self):
        job = self.submit()
        self.set_state(job, "DONE", stage="S12")
        text = self.service.outbox_pull()["notices"][0]["text"]
        self.assertIn("「不明」", text)
        self.assertIn("結論: 不明", text)
        self.assertIn("害の情報の不足 不明", text)

    def test_gate_blocked_failure_report(self):
        job = self.submit()
        self.block_fake(job, gates=("G2", "G3"))
        n = self.service.outbox_pull()["notices"][0]
        self.assertEqual((n["kind"], n["id"]), ("failed", f"{job}.failed.31"))
        self.assertIn("S9（ゲート G2・G3）", n["text"])
        self.assertIn("結論の数値が根拠のスニペットに見つからない", n["text"])
        self.assertIn("言い換える", n["text"])

    def test_failed_and_cancelled(self):
        job = self.submit(message_id="41")
        self.set_state(job, "FAILED", stage="S3",
                       error={"stage": "S3", "type": "TransientError", "message": "HTTP 503", "attempts": 4})
        job2 = self.submit(text="てんかんの第一選択薬は", message_id="42")
        self.set_state(job2, "CANCELLED")
        notices = {n["reply_to"]: n for n in self.service.outbox_pull()["notices"]}
        self.assertIn("時間をおいて", notices["41"]["text"])
        self.assertIn("取り消されました", notices["42"]["text"])

    def test_long_report_becomes_summary_and_url(self):
        job = self.submit()
        self.publish_fake(job, title="長い題" * 900)
        text = self.service.outbox_pull()["notices"][0]["text"]
        self.assertLessEqual(len(text), 2000)
        self.assertTrue(text.endswith(SITE + "a/parkinson-red-flags/"))


if __name__ == "__main__":
    unittest.main()
