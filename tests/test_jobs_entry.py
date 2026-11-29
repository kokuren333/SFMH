"""WP-M2-05: reception decision -> job intake (entry independent), R-3-3, R-3-6, R-10-13..15."""

import unittest

from harness.entry.ports import JobOutcome
from harness.jobs.entry import DedupeJobCreator, submit_event, submit_reception
from harness.jobs.intake import submit_checked
from harness.reception import ReceptionResult, parse_event, load_policy
from harness.reception.classify import store_for
from tests.fixtures_research import helpers as h
from tests.test_jobs_dedupe import CQ_TEXT, SITE, World, article
from harness.jobs import dedupe

TEMPLATE = "受け付けました（質問クエリ）。型: {type}／ジョブ: {job_id}／レーン: {lane}"


def accepted(message_id, text, kind="question"):
    return ReceptionResult(message_id=message_id, decision="accepted", reason=f"kind:{kind}", kind=kind,
                           input_kind="text", text=text,
                           reply={"send_kind": "accept", "template": TEMPLATE, "text": TEMPLATE,
                                  "slots": {"type": None, "job_id": None, "lane": None}, "notes": []})


class Event:
    channel_id = "c-1"


class SubmitReceptionTests(unittest.TestCase):
    def setUp(self):
        self.w = World(self)

    def submit(self, result):
        return submit_reception(self.w.db, result, event=Event(), ckg=self.w.store, config=h.CONFIG)

    def test_accepted_question_becomes_a_job_with_reply_material(self):
        out = self.submit(accepted("m-1", "HbA1cとは"))
        self.assertEqual((out.status, out.kind, out.lane), ("created", "question", "L1"))
        self.assertEqual(out.reply["slots"]["job_id"], out.job_id)
        self.assertIn(out.job_id, out.reply["text"])
        self.assertIn("レーン: L1", out.reply["text"])
        record = self.w.db.message("m-1")
        self.assertEqual((record["job_id"], record["data"]), (out.job_id, {"channel_id": "c-1", "reply_to": "m-1"}))

    def test_same_message_id_twice_creates_one_job(self):
        first = self.submit(accepted("m-1", "HbA1cとは"))
        second = self.submit(accepted("m-1", "HbA1cとは"))
        self.assertEqual((second.status, second.job_id), ("already_processed", first.job_id))
        self.assertEqual(len(self.w.db.list()), 1)

    def test_not_accepted_creates_nothing(self):
        result = ReceptionResult(message_id="m-1", decision="rejected", reason="case")
        self.assertEqual(self.submit(result).status, "not_accepted")
        self.assertEqual((self.w.db.list(), self.w.db.message("m-1")), ([], None))

    def test_duplicate_joined_related_and_refresh(self):
        created = self.submit(accepted("m-1", CQ_TEXT))
        joined = self.submit(accepted("m-2", CQ_TEXT + "？"))
        self.assertEqual((joined.status, joined.job_id), ("joined", created.job_id))
        self.assertEqual([t["message_id"] for t in self.w.db.report_targets(created.job_id)], ["m-1", "m-2"])
        self.w.finish_published(created.job_id, article(self.w.cq_key, "early-pd-levodopa", self.w.pd["id"]))
        dup = self.submit(accepted("m-3", CQ_TEXT))
        self.assertEqual((dup.status, dup.job_id, dup.url),
                         ("duplicate", None, dedupe.article_url(SITE, "early-pd-levodopa")))
        refresh = self.submit(accepted("m-4", CQ_TEXT + "（再調査）"))
        self.assertEqual((refresh.status, refresh.kind, refresh.lane), ("refresh", "refresh", "L3"))
        related = self.submit(accepted("m-5", "パーキンソン病の診断基準は"))
        self.assertEqual(related.status, "created")
        self.assertEqual([r["slug"] for r in related.related], ["early-pd-levodopa"])
        self.assertEqual(len(self.w.db.list()), 3)


class SubmitEventTests(unittest.TestCase):
    def test_reception_store_and_db_both_stop_a_second_job(self):
        w = World(self)
        policy = load_policy(h.CONFIG, w.dir, environ={"SFMH_DISCORD_USER_IDS": "u-1",
                                                       "SFMH_DISCORD_CHANNEL_IDS": "c-1"})
        event = parse_event({"message_id": "m-1", "channel_id": "c-1", "author_id": "u-1", "text": "HbA1cとは",
                             "mentioned": True, "received_at": "2026-11-29T10:00:00+09:00"})
        store = store_for(policy)
        first = submit_event(w.db, event, policy, store=store, config=h.CONFIG)
        second = submit_event(w.db, event, policy, store=store, config=h.CONFIG)
        self.assertEqual((first.status, first.lane), ("created", "L1"))
        self.assertEqual((second.status, second.job_id), ("already_processed", first.job_id))
        self.assertEqual(len(w.db.list()), 1)
        # Without the reception record (lost, or another receiver) the DB still refuses.
        third = submit_event(w.db, event, policy, store=None, config=h.CONFIG)
        self.assertEqual((third.status, third.job_id), ("already_processed", first.job_id))
        self.assertEqual(len(w.db.list()), 1)


class JobCreatorPortTests(unittest.TestCase):
    def test_port_outcomes(self):
        w = World(self)
        creator = DedupeJobCreator(w.db, ckg=w.store, config=h.CONFIG)
        created = creator.submit_accepted(accepted("m-1", CQ_TEXT), Event())
        self.assertIsInstance(created, JobOutcome)
        self.assertEqual(created.status, "created")
        joined = creator.submit_accepted(accepted("m-2", CQ_TEXT), Event())
        self.assertEqual((joined.status, joined.job_id), ("joined", created.job_id))
        w.finish_published(created.job_id, article(w.cq_key, "early-pd-levodopa", w.pd["id"],
                                                   title="早期PDの初期治療"))
        dup = creator.submit_accepted(accepted("m-3", CQ_TEXT), Event())
        self.assertEqual((dup.status, dup.url), ("duplicate", dedupe.article_url(SITE, "early-pd-levodopa")))
        other = creator.submit_accepted(accepted("m-4", "パーキンソン病の診断基準は"), Event())
        self.assertEqual(other.notes, [f"関連する既存記事: 早期PDの初期治療 {dup.url}"])

    def test_cli_intake_submit(self):
        import contextlib
        import io
        import json
        from harness.cli import main
        from harness.services import Services
        w = World(self)
        outputs = []
        for _ in range(2):
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = main(["intake-submit", "HbA1cとは", "--message-id", "m-1", "--data-dir", str(w.dir),
                             "--json"], services=Services(h.CONFIG, w.dir))
            self.assertEqual(code, 0)
            outputs.append(json.loads(buffer.getvalue()))
        self.assertEqual([o["outcome"] for o in outputs], ["created", "seen"])
        self.assertEqual(outputs[0]["job"]["lane"], "L1")
        self.assertEqual(len(w.db.list()), 1)

    def test_plain_intake_is_unchanged_for_non_question_kinds(self):
        w = World(self)
        out = submit_checked(w.db, "鮮度巡回 全体", kind="freshness_scan", config=h.CONFIG, message_id="m-1")
        self.assertEqual((out["outcome"], out["lane"]), ("created", "L1"))


if __name__ == "__main__":
    unittest.main()
