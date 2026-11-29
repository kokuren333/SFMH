"""WP-M2-07B (P2): the entry adapter on WP-M2-05's creator (DedupeJobCreator) and the job DB's
report targets.

- the default creator is DedupeJobCreator and keeps the reserved-ID promise
- a duplicate post gets the existing page URL and no job (R-3-3); a refresh says so
- posts that ride a job (at intake, or merged after S1) get one report each, also when the
  job they ride ends FAILED / GATE_BLOCKED / CANCELLED (M2 remaining issue 4)
- a report target recorded only in the job DB (another intake path) is answered once
"""

import json
import threading
import unittest

from harness.ckg import CKGStore
from harness.entry import runner as R
from harness.entry.ports import IntakeJobCreator, default_job_creator
from harness.jobs.entry import DedupeJobCreator
from harness.jobs.intake import submit_checked
from harness.util import atomic_write_json

from tests.test_entry_fixtures import CHANNEL, SITE, EntryTestCase, load_dispatch
from tests.test_entry_transport import FakeDiscord, discord_message

ARTICLE_ID = "article_0000000000000a01"
SLUG = "parkinson-red-flags"


class P2TestCase(EntryTestCase):
    TEXT = "パーキンソン病のレッドフラッグは"

    def post(self, text, message_id, service=None):
        res = (service or self.service).submit(self.event(text, message_id=message_id))
        (service or self.service).outbox_ack([{"id": n["id"], "ok": True, "discord_message_id": "d" + n["id"]}
                                              for n in res["notices"]])
        return res

    def pull(self):
        notices = self.service.outbox_pull()["notices"]
        self.service.outbox_ack([{"id": n["id"], "ok": True, "discord_message_id": "d" + n["id"]} for n in notices])
        return notices

    def seed_published(self, job_id):
        """Job A wrote and published SLUG: S1 output + a live canonical article, then DONE."""
        store = CKGStore(self.data / "ckg")
        atomic_write_json(store._record_path("article", ARTICLE_ID), {
            "id": ARTICLE_ID, "record_type": "article", "schema_version": 1, "slug": SLUG,
            "title": "パーキンソン病のレッドフラッグ", "article_type": "disease", "status": "published",
            "entities": [], "updated_at": "2026-11-29T10:00:00+09:00"})
        store.rebuild_indexes()
        atomic_write_json(self.db.workspace(job_id) / "stages" / "S1" / "output.json",
                          {"article_id": ARTICLE_ID, "slug": SLUG, "dedupe": {"outcome": "new"}})
        self.publish_fake(job_id, slug=SLUG)


class CreatorSwapTests(P2TestCase):
    def test_default_creator_is_dedupe_creator(self):
        self.assertIsInstance(self.service.creator, DedupeJobCreator)
        self.assertIsInstance(default_job_creator(self.db), DedupeJobCreator)
        built = R.build_service(data_dir=self.data, environ={"SFMH_DISCORD_USER_IDS": "1"}, db=self.db)
        self.assertIsInstance(built.creator, DedupeJobCreator)
        self.assertTrue(built.creator.config["site"]["url"])

    def test_reserved_job_id_is_used_and_a_retry_returns_the_same_job(self):
        from harness.reception.classify import judge
        from harness.reception.events import parse_event
        creator = default_job_creator(self.db, config=self.config)
        event = parse_event(dict(self.event(self.TEXT, message_id="7001"), text=self.TEXT))
        result = judge(event, self.service.policy)
        first = creator.submit_accepted(result, event, job_id="job_00000000000000aa")
        self.assertEqual((first.status, first.job_id), ("created", "job_00000000000000aa"))
        again = creator.submit_accepted(result, event, job_id="job_00000000000000aa")
        self.assertEqual((again.status, again.job_id), ("created", "job_00000000000000aa"))
        # a retry under another reserved ID still finds the message's job (intake_messages)
        other = creator.submit_accepted(result, event, job_id="job_00000000000000bb")
        self.assertEqual(other.job_id, "job_00000000000000aa")
        self.assertEqual([j["id"] for j in self.db.list()], ["job_00000000000000aa"])
        self.assertIs(json.loads(self.db.get("job_00000000000000aa")["input"])["interactive"], True)

    def test_retry_of_a_joined_or_duplicate_message_answers_the_same(self):
        from harness.reception.classify import judge
        from harness.reception.events import parse_event
        creator = default_job_creator(self.db, config=self.config)

        def call(mid, reserved):
            event = parse_event(dict(self.event(self.TEXT, message_id=mid), text=self.TEXT))
            return creator.submit_accepted(judge(event, self.service.policy), event, job_id=reserved)

        lead = call("7101", "job_00000000000001aa")
        joined = call("7102", "job_00000000000001bb")
        self.assertEqual((joined.status, joined.job_id), ("joined", lead.job_id))
        self.assertEqual(call("7102", "job_00000000000001bb").status, "joined")
        self.seed_published(lead.job_id)
        dup = call("7103", "job_00000000000001cc")
        self.assertEqual((dup.status, dup.url), ("duplicate", SITE + f"a/{SLUG}/"))
        again = call("7103", "job_00000000000001cc")
        self.assertEqual((again.status, again.url), ("duplicate", SITE + f"a/{SLUG}/"))
        self.assertEqual(len(self.db.list()), 1)

    def test_parallel_same_message_one_job_with_dedupe_creator(self):
        services = [self.make_service() for _ in range(4)]
        barrier, results = threading.Barrier(4), []

        def go(service):
            barrier.wait()
            results.append(service.submit(self.event("糖尿病の診断基準は", message_id="7201")))

        threads = [threading.Thread(target=go, args=(s,)) for s in services]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual([r["decision"] for r in results].count("accepted"), 1)
        self.assertEqual(len(self.db.list()), 1)
        self.assertEqual(self.db.message("7201")["job_id"], self.db.list()[0]["id"])


class DuplicateAndRefreshTests(P2TestCase):
    def test_duplicate_post_gets_existing_url_and_no_job(self):
        lead = self.post(self.TEXT, "7301")["job_id"]
        self.seed_published(lead)
        self.pull()
        res = self.post(self.TEXT + "？", "7302")
        self.assertIsNone(res["job_id"])
        self.assertEqual([n["kind"] for n in res["notices"]], ["receipt"])
        self.assertIn(SITE + f"a/{SLUG}/", res["notices"][0]["text"])
        self.assertIn("すでにあります", res["notices"][0]["text"])
        self.assertEqual(len(self.db.list()), 1)
        self.assertEqual(self.service.store.message("7302")["state"], "closed")
        self.assertEqual(self.pull(), [])

    def test_refresh_request_is_named_in_the_receipt(self):
        lead = self.post(self.TEXT, "7311")["job_id"]
        self.seed_published(lead)
        self.pull()
        res = self.post(self.TEXT + " 更新", "7312")
        job = self.db.get(res["job_id"])
        self.assertEqual(job["kind"], "refresh")
        text = res["notices"][0]["text"]
        self.assertIn("更新の依頼として受け付けました", text)
        self.assertIn(SITE + f"a/{SLUG}/", text)
        # M2 closes a refresh job DONE without an update (M3): the report says the page did not change
        atomic_write_json(self.db.workspace(job["id"]) / "report.json",
                          {"job_id": job["id"], "state": "DONE",
                           "dedupe": {"outcome": "refresh", "url": SITE + f"a/{SLUG}/"}})
        self.set_state(job["id"], "DONE", stage="S12")
        done = self.pull()
        self.assertEqual([(n["kind"], n["reply_to"]) for n in done], [("completed", "7312")])
        self.assertIn("記事は変わっていません", done[0]["text"])


class ReportTargetTests(P2TestCase):
    def test_posts_riding_at_intake_get_one_completion_each(self):
        lead = self.post(self.TEXT, "7401")
        ride = self.post(self.TEXT + "？", "7402")
        self.assertEqual(ride["job_id"], lead["job_id"])
        self.assertIn("相乗り", ride["notices"][0]["text"])
        self.assertEqual(len(self.db.list()), 1)
        self.assertEqual(sorted(t["message_id"] for t in self.db.report_targets(lead["job_id"])), ["7401", "7402"])
        self.publish_fake(lead["job_id"])
        done = self.pull()
        self.assertEqual(sorted((n["kind"], n["reply_to"]) for n in done), [("completed", "7401"), ("completed", "7402")])
        self.assertEqual(self.pull(), [])
        self.assertEqual(len([n for n in self.service.store.notices() if n["kind"] == "completed"]), 2)

    def test_failure_of_the_ridden_job_reaches_every_post(self):
        for state in ("GATE_BLOCKED", "FAILED", "CANCELLED"):
            with self.subTest(state=state):
                self.setUp()
                lead = self.post(self.TEXT, "7411")["job_id"]
                self.post(self.TEXT, "7412")
                if state == "GATE_BLOCKED":
                    self.block_fake(lead)
                else:
                    self.set_state(lead, state, stage="S4",
                                   error={"stage": "S4", "type": "PermanentError", "message": "x"} if state == "FAILED" else None)
                done = self.pull()
                self.assertEqual(sorted((n["kind"], n["reply_to"]) for n in done), [("failed", "7411"), ("failed", "7412")])
                self.assertEqual(self.pull(), [])

    def merged_after_s1(self):
        """Two jobs from different wordings; after S1 the second rides the first (same key)."""
        a = self.post(self.TEXT, "7421")["job_id"]
        b = self.post("PD のレッドフラッグは", "7422")["job_id"]
        self.assertNotEqual(a, b)
        self.assertIsNone(self.db.claim_dedupe_key(a, "disease|ent_pd"))
        self.assertEqual(self.db.claim_dedupe_key(b, "disease|ent_pd")["id"], a)
        # b ends at once as a merged job (dedupe.guard: no article, report to the leader's targets)
        atomic_write_json(self.db.workspace(b) / "report.json",
                          {"job_id": b, "state": "DONE", "dedupe": {"outcome": "joined", "job_id": a}})
        self.set_state(b, "DONE", stage="S12")
        return a, b

    def test_post_of_a_job_merged_after_s1_waits_for_the_leader(self):
        a, b = self.merged_after_s1()
        self.assertEqual(self.db.report_root(b), a)
        self.assertEqual(self.pull(), [])  # b is DONE, but its post waits for a's article
        self.publish_fake(a)
        done = self.pull()
        self.assertEqual(sorted((n["id"], n["reply_to"]) for n in done),
                         [(f"{a}.completed.7421", "7421"), (f"{a}.completed.7422", "7422")])
        self.assertTrue(all(SITE + "a/parkinson-red-flags/" in n["text"] for n in done))
        self.assertEqual(self.pull(), [])

    def test_leader_failure_reaches_the_merged_post(self):
        a, _b = self.merged_after_s1()
        self.block_fake(a)
        done = self.pull()
        self.assertEqual(sorted((n["kind"], n["reply_to"]) for n in done), [("failed", "7421"), ("failed", "7422")])

    def test_job_db_only_target_is_answered_once(self):
        lead = self.post(self.TEXT, "7431")["job_id"]
        out = submit_checked(self.db, self.TEXT, message_id="7432", follower={"reply_to": "7432", "channel_id": CHANNEL},
                             config=self.config)
        self.assertEqual((out["outcome"], out["job_id"]), ("joined", lead))
        self.publish_fake(lead)
        done = self.pull()
        self.assertEqual(sorted(n["reply_to"] for n in done), ["7431", "7432"])
        self.assertEqual(self.pull(), [])

    def test_existing_article_found_by_s1_reports_its_url(self):
        job = self.post(self.TEXT, "7441")["job_id"]
        atomic_write_json(self.db.workspace(job) / "report.json",
                          {"job_id": job, "state": "DONE", "dedupe": {"outcome": "existing", "url": SITE + "a/x/"}})
        self.set_state(job, "DONE", stage="S12")
        done = self.pull()
        self.assertEqual([(n["kind"], n["reply_to"]) for n in done], [("completed", "7441")])
        self.assertIn("すでにありました", done[0]["text"])
        self.assertIn(SITE + "a/x/", done[0]["text"])


class MockHubP2Tests(P2TestCase):
    def setUp(self):
        super().setUp()
        self.ref = load_dispatch()
        calls = self.data / "entry" / "calls"
        transport = self.ref.LocalDirTransport(calls, lambda cid: R.run_call(cid, self.service, calls), timeout=5)
        self.discord = FakeDiscord()
        self.hub = self.ref.Dispatcher(transport, self.discord, channel_id=CHANNEL, bot_user_id="555000000000000000")

    def test_two_posts_one_job_two_reports_and_a_duplicate_after(self):
        self.hub.on_message(discord_message("7501", self.TEXT))
        self.hub.on_message(discord_message("7502", self.TEXT + "？"))
        self.assertEqual(len(self.db.list()), 1)
        self.assertEqual([s["reply_to"] for s in self.discord.sent], ["7501", "7502"])
        self.hub.poll_outbox()
        self.assertEqual(len(self.discord.sent), 2)  # nothing while the job runs
        self.seed_published(self.db.list()[0]["id"])
        self.hub.poll_outbox()
        self.assertEqual(sorted(s["reply_to"] for s in self.discord.sent[2:]), ["7501", "7502"])
        self.hub.on_message(discord_message("7503", self.TEXT))
        self.assertIn(SITE + f"a/{SLUG}/", self.discord.sent[-1]["text"])
        self.assertEqual(len(self.db.list()), 1)
        self.hub.poll_outbox()
        self.assertEqual(len(self.discord.sent), 5)


class LegacyCreatorStillWorks(P2TestCase):
    def test_intake_job_creator_is_kept(self):
        service = self.make_service(creator=IntakeJobCreator(self.db))
        res = service.submit(self.event("片頭痛の予防薬は", message_id="7601"))
        self.assertEqual(self.db.get(res["job_id"])["state"], "QUEUED")


if __name__ == "__main__":
    unittest.main()
