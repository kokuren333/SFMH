"""WP-M2-07 (3): the three clarification scenes of D-33 (answer continues / 24 h withdraws)."""

import unittest

from harness.util import atomic_write_json, read_json

from tests.test_entry_fixtures import OTHER_USER, SITE, EntryTestCase


class ClarifyTestCase(EntryTestCase):
    def deliver(self, notices, prefix="d"):
        """Fake hub: every notice is sent; its Discord ID is prefix + notice id."""
        self.service.outbox_ack([{"id": n["id"], "ok": True, "discord_message_id": f"{prefix}-{n['id']}"}
                                 for n in notices])
        return {n["id"]: n for n in notices}

    def answer(self, text, reply_to, message_id, **kw):
        return self.service.submit(self.event(text, message_id=message_id, reply_to=reply_to, **kw))


class EntityScene(ClarifyTestCase):
    def setUp(self):
        super().setUp()
        res = self.service.submit(self.event("PD の初期症状は", message_id="51"))
        self.deliver(res["notices"])
        self.job = res["job_id"]
        # The job side detects split candidates and waits for the user.
        self.db.transition(self.job, "QUEUED", "RUNNING")
        self.db.transition(self.job, "RUNNING", "WAITING_USER")
        atomic_write_json(self.db.workspace(self.job) / "clarify" / "request.json",
                          {"request_id": "s1-entities", "scene": "entity",
                           "options": ["パーキンソン病（Parkinson's disease）", "パニック障害（panic disorder）"]})

    def ask(self):
        notices = self.service.outbox_pull()["notices"]
        self.assertEqual(len(notices), 1)
        n = notices[0]
        self.assertEqual((n["kind"], n["reply_to"]), ("clarify", "51"))
        self.assertIn("1. パーキンソン病", n["text"])
        self.assertIn("2. パニック障害", n["text"])
        self.deliver(notices)
        return n

    def test_number_answer_resumes_job(self):
        n = self.ask()
        self.assertEqual(self.service.outbox_pull()["notices"], [])  # asked once
        res = self.answer("１", f"d-{n['id']}", "52")
        self.assertEqual(res["decision"], "answer")
        self.assertIn("続けます", res["notices"][0]["text"])
        self.assertEqual(self.db.get(self.job)["state"], "QUEUED")
        answer = read_json(self.db.workspace(self.job) / "clarify" / "answer-s1-entities.json")
        self.assertEqual((answer["choice"], answer["label"]), (1, "パーキンソン病（Parkinson's disease）"))
        self.assertEqual(len(self.db.list()), 1)  # the answer is not a new job
        # the same answer message again is a no-op
        self.assertEqual(self.answer("１", f"d-{n['id']}", "52")["decision"], "already_processed")
        # the job continues to completion: one completion report to the original post
        self.publish_fake(self.job)
        done = self.service.outbox_pull()["notices"]
        self.assertEqual([(d["kind"], d["reply_to"]) for d in done], [("completed", "51")])

    def test_invalid_number_keeps_question_open(self):
        n = self.ask()
        res = self.answer("3", f"d-{n['id']}", "53")
        self.assertIn("1〜2 の番号", res["notices"][0]["text"])
        self.assertEqual(self.db.get(self.job)["state"], "WAITING_USER")
        ok = self.answer("2番", f"d-{n['id']}", "54")
        self.assertIn("続けます", ok["notices"][0]["text"])
        self.assertEqual(self.db.get(self.job)["state"], "QUEUED")

    def test_answer_from_other_user_is_ignored(self):
        n = self.ask()
        res = self.answer("1", f"d-{n['id']}", "55", author=OTHER_USER)
        self.assertEqual((res["decision"], res["notices"]), ("ignored", []))
        self.assertEqual(self.db.get(self.job)["state"], "WAITING_USER")

    def test_no_answer_in_24h_withdraws(self):
        self.ask()
        self.clock.advance(hours=23, seconds=3599)
        self.assertEqual(self.service.outbox_pull()["notices"], [])
        self.clock.advance(seconds=1)
        notices = self.service.outbox_pull()["notices"]
        self.assertEqual(len(notices), 1)
        self.assertIn("24時間返信がなかったため取り下げました", notices[0]["text"])
        self.assertEqual(notices[0]["reply_to"], "51")
        self.assertEqual(self.db.get(self.job)["state"], "CANCELLED")
        self.deliver(notices)
        self.assertEqual(self.service.outbox_pull()["notices"], [])  # no extra "cancelled" report

    def test_late_answer_is_told_closed(self):
        n = self.ask()
        self.clock.advance(hours=25)
        self.deliver(self.service.outbox_pull()["notices"])
        res = self.answer("1", f"d-{n['id']}", "56")
        self.assertIn("締め切っています", res["notices"][0]["text"])
        self.assertEqual(self.db.get(self.job)["state"], "CANCELLED")


class CorrectionTargetScene(ClarifyTestCase):
    def setUp(self):
        super().setUp()
        # Without a site URL the rules cannot decide; the (fake) model classifier says correction.
        self.service = self.make_service(model_classify=lambda text: "correction")

    def test_reply_with_article_url_creates_correction_job(self):
        res = self.service.submit(self.event("記事の数値が間違っていると思うので訂正してほしい", message_id="61"))
        self.assertEqual(res["decision"], "accepted")
        self.assertIsNone(res["job_id"])
        self.assertEqual(self.db.list(), [])
        n = res["notices"][0]
        self.assertEqual((n["kind"], n["id"]), ("clarify", "61.clarify"))
        self.assertIn("記事のURL", n["text"])
        self.deliver(res["notices"])
        url = SITE + "a/parkinson-red-flags/"
        bad = self.answer("どの記事だったか忘れました", "d-61.clarify", "62")
        self.assertIn("URL", bad["notices"][0]["text"])
        self.assertEqual(self.db.list(), [])
        ok = self.answer(url + " の有病率", "d-61.clarify", "63")
        job = self.db.get(ok["job_id"])
        self.assertEqual(job["kind"], "correction")
        self.assertIn(url, job["input"])
        receipt = [x for x in ok["notices"] if x["kind"] == "receipt"][0]
        self.assertEqual((receipt["reply_to"], receipt["id"]), ("61", "61.receipt"))
        self.assertIn("訂正クエリ", receipt["text"])
        # the completion report goes to the original post
        self.publish_fake(ok["job_id"])
        done = self.service.outbox_pull()["notices"]
        self.assertEqual([(d["kind"], d["reply_to"]) for d in done], [("completed", "61")])

    def test_withdrawn_after_24h(self):
        res = self.service.submit(self.event("記事に誤りがあるので訂正してほしい", message_id="64"))
        self.deliver(res["notices"])
        self.clock.advance(hours=24)
        notices = self.service.outbox_pull()["notices"]
        self.assertEqual([(n["kind"], n["reply_to"]) for n in notices], [("clarify", "64")])
        self.assertIn("取り下げ", notices[0]["text"])
        self.assertEqual(self.db.list(), [])


class BatchEstimateScene(ClarifyTestCase):
    BATCH = "- 高血圧の第一選択薬\n- 糖尿病の診断基準\n- 片頭痛の予防"

    def test_estimate_then_approval_creates_job(self):
        res = self.service.submit(self.event(self.BATCH, message_id="71"))
        n = res["notices"][0]
        self.assertEqual((n["kind"], n["id"]), ("estimate", "71.estimate"))
        self.assertIn("件数: 3", n["text"])
        self.assertIn("未計測", n["text"])
        self.assertEqual(self.db.list(), [])
        self.deliver(res["notices"])
        ok = self.answer("承認します", "d-71.estimate", "72")
        job = self.db.get(ok["job_id"])
        self.assertEqual(job["kind"], "batch")
        self.assertIn("一括投入", ok["notices"][0]["text"])
        self.assertEqual(ok["notices"][0]["reply_to"], "71")

    def test_negated_approval_is_a_decline(self):
        res = self.service.submit(self.event(self.BATCH, message_id="78"))
        self.deliver(res["notices"])
        no = self.answer("承認しない", "d-78.estimate", "79")
        self.assertIn("取り下げました", no["notices"][0]["text"])
        self.assertEqual(self.db.list(), [])

    def test_decline(self):
        res = self.service.submit(self.event(self.BATCH, message_id="73"))
        self.deliver(res["notices"])
        no = self.answer("取り下げてください", "d-73.estimate", "74")
        self.assertIn("取り下げました", no["notices"][0]["text"])
        self.assertEqual(self.db.list(), [])

    def test_unclear_answer_and_24h_withdrawal(self):
        res = self.service.submit(self.event(self.BATCH, message_id="75"))
        self.deliver(res["notices"])
        unclear = self.answer("うーん", "d-75.estimate", "76")
        self.assertIn("承認", unclear["notices"][0]["text"])
        self.deliver(unclear["notices"])
        self.clock.advance(hours=24)
        notices = self.service.outbox_pull()["notices"]
        self.assertEqual([(x["kind"], x["reply_to"]) for x in notices], [("estimate", "75")])
        self.assertEqual(self.db.list(), [])
        late = self.answer("承認", "d-75.estimate", "77")
        self.assertIn("締め切っています", late["notices"][0]["text"])
        self.assertEqual(self.db.list(), [])


class NoOtherClarification(ClarifyTestCase):
    def test_freshness_without_scope_is_not_asked(self):
        res = self.service.submit(self.event("鮮度を確認して", message_id="81"))
        self.assertIsNotNone(res["job_id"])
        self.assertEqual([n["kind"] for n in res["notices"]], ["receipt"])
        self.assertEqual(self.service.store.clarifications(), [])

    def test_waiting_job_without_request_is_not_asked(self):
        res = self.service.submit(self.event("PD の治療は", message_id="82"))
        self.deliver(res["notices"])
        self.db.transition(res["job_id"], "QUEUED", "RUNNING")
        self.db.transition(res["job_id"], "RUNNING", "WAITING_USER")
        self.assertEqual(self.service.outbox_pull()["notices"], [])


if __name__ == "__main__":
    unittest.main()
