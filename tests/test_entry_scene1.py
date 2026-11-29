"""WP-M2-07B (3): D-33 scene 1 raised by the job (S1) and carried through the mock hub.

A real job DB, worker and executor run S0 (intake) and the real S1 (with the dedupe
wrapper) on a fake model; the stages after S1 are stubs. The CKG holds two different
concepts with the alias 「MS」. Through the entry adapter the post 「MS」 stops before any
model call, the user is asked with numbered candidates, the answer resumes the job and S1
continues with the chosen subject; no answer in 24 hours withdraws the job. A CLI
submission is not asked: S1 goes on and records the candidates (the default).
"""

import copy
import json
import unittest

from harness import util
from harness.ckg import CKGStore
from harness.entry import runner as R
from harness.jobs import dedupe, intake, report
from harness.jobs.worker import Worker
from harness.research import entity_clarify, s1_classify

from tests.fixtures_research import helpers as h
from tests.test_entry_fixtures import CHANNEL, EntryTestCase, load_dispatch
from tests.test_entry_transport import FakeDiscord, discord_message

MS_SCLEROSIS = "entity_00000000000000a1"
MS_STENOSIS = "entity_00000000000000a2"


def ckg_entity(eid, name_ja, name_en, aliases):
    return {"id": eid, "record_type": "entity", "schema_version": 1, "entity_type": "disease",
            "name_ja": name_ja, "name_en": name_en, "codes": {}, "same_as_candidates": [],
            "aliases": [{"text": t, "alias_type": "abbr", "origin": {"job_id": None, "source_id": None},
                         "added_at": "2026-01-01"} for t in aliases]}


CLASSIFY = {"type": "disease", "type_candidates": [{"type": "disease", "reason": "疾患名"}],
            "title": "多発性硬化症", "slug": "multiple-sclerosis",
            "subject": {"name_ja": "多発性硬化症", "name_en": "multiple sclerosis", "entity_type": "disease",
                        "aliases": [{"text": "MS", "alias_type": "abbr"}]},
            "related": [], "pico": None}


def stub(ctx):
    return {"stub": ctx.stage}


class Scene1Tests(EntryTestCase):
    def setUp(self):
        super().setUp()
        store = CKGStore(self.data / "ckg")
        for rec in (ckg_entity(MS_SCLEROSIS, "多発性硬化症", "multiple sclerosis", ["MS"]),
                    ckg_entity(MS_STENOSIS, "僧帽弁狭窄症", "mitral stenosis", ["MS"])):
            util.atomic_write_json(store._record_path("entity", rec["id"]), rec)
        store.rebuild_indexes()
        self.ref = load_dispatch()
        calls = self.data / "entry" / "calls"
        transport = self.ref.LocalDirTransport(calls, lambda cid: R.run_call(cid, self.service, calls), timeout=5)
        self.discord = FakeDiscord()
        self.hub = self.ref.Dispatcher(transport, self.discord, channel_id=CHANNEL, bot_user_id="555000000000000000")
        self.runner = h.PromptRunner({"research_classify": [CLASSIFY]})

    def worker(self, config=None):
        services = h.make_services(self.data, models=self.runner, config=config)
        pipeline = dedupe.wire([("S0", intake.run), ("S1", s1_classify.run)]
                               + [(f"S{i}", stub) for i in range(2, 12)] + [("S12", report.run)])
        return Worker(self.db, pipeline, services, parallel=1, heartbeat_interval=0.05)

    def job(self):
        jobs = self.db.list()
        self.assertEqual(len(jobs), 1)
        return jobs[0]

    def kinds(self):
        """(kind of each sent message) read from the outbox by the notice text sent."""
        by_text = {n["text"]: n["kind"] for n in self.service.store.notices()}
        return [by_text[s["text"]] for s in self.discord.sent]

    def ask(self):
        self.hub.on_message(discord_message("8001", "MS"))
        job = self.job()
        self.assertTrue(json.loads(job["input"])["interactive"])
        self.worker().run_until_idle()
        job = self.db.get(job["id"])
        self.assertEqual((job["state"], job["current_stage"]), ("WAITING_USER", "S1"))
        self.assertEqual(self.runner.calls, [])  # asked before any model call
        self.assertEqual(self.db.stages(job["id"])["S1"]["status"], "WAITING")
        self.hub.poll_outbox()
        clarify = self.discord.sent[-1]
        self.assertEqual(clarify["reply_to"], "8001")
        self.assertIn("複数の候補", clarify["text"])
        lines = {line.split(". ", 1)[1]: line.split(". ", 1)[0] for line in clarify["text"].splitlines()
                 if ". " in line and line.split(". ", 1)[0].isdigit()}
        self.assertEqual(set(lines), {"多発性硬化症（multiple sclerosis）", "僧帽弁狭窄症（mitral stenosis）"})
        return job["id"], clarify, lines

    def test_answer_resumes_and_s1_continues_with_the_chosen_subject(self):
        job_id, clarify, lines = self.ask()
        self.hub.poll_outbox()
        self.assertEqual(len(self.discord.sent), 2)  # asked once
        number = lines["多発性硬化症（multiple sclerosis）"]
        self.hub.on_message(discord_message("8002", number, reply_to=clarify["id"]))
        self.assertIn("続けます", self.discord.sent[-1]["text"])
        self.assertEqual(self.db.get(job_id)["state"], "QUEUED")
        self.worker().run_until_idle()
        self.assertEqual(self.db.get(job_id)["state"], "DONE")
        self.assertEqual(len(self.runner.calls), 1)
        self.assertEqual(self.runner.calls[0]["input_text"], "多発性硬化症（MS）")
        s1 = util.read_json(self.db.workspace(job_id) / "stages" / "S1" / "output.json")
        record = s1["subject_clarification"]
        self.assertEqual((record["decided_by"], record["chosen_entity_id"]), ("user", MS_SCLEROSIS))
        self.assertEqual(s1["subject_entity_id"], MS_SCLEROSIS)
        self.hub.poll_outbox()
        self.assertEqual(self.kinds(), ["receipt", "clarify", "clarify", "completed"])
        self.assertEqual([s["reply_to"] for s in self.discord.sent], ["8001", "8001", "8002", "8001"])
        self.hub.poll_outbox()
        self.assertEqual(len(self.discord.sent), 4)  # no progress notices, nothing twice
        self.assertEqual(len(self.db.list()), 1)

    def test_no_answer_in_24h_withdraws_the_job(self):
        job_id, _clarify, _lines = self.ask()
        self.clock.advance(hours=23, seconds=3599)
        self.hub.poll_outbox()
        self.assertEqual(len(self.discord.sent), 2)
        self.clock.advance(seconds=1)
        self.hub.poll_outbox()
        self.assertIn("24時間返信がなかったため取り下げました", self.discord.sent[-1]["text"])
        self.assertEqual(self.db.get(job_id)["state"], "CANCELLED")
        self.worker().run_until_idle()
        self.assertEqual(self.runner.calls, [])
        self.hub.poll_outbox()
        self.assertEqual(self.kinds(), ["receipt", "clarify", "clarify"])

    def test_cli_submission_is_not_asked_and_records_the_candidates(self):
        job = intake.submit(self.db, "MS")
        self.worker().run_until_idle()
        self.assertEqual(self.db.get(job["id"])["state"], "DONE")
        s1 = util.read_json(self.db.workspace(job["id"]) / "stages" / "S1" / "output.json")
        record = s1["subject_clarification"]
        self.assertEqual((record["decided_by"], record["reason"]), ("default", "not_interactive"))
        self.assertEqual({c["entity_id"] for c in record["candidates"]}, {MS_SCLEROSIS, MS_STENOSIS})
        self.assertEqual(record["chosen_entity_id"], MS_SCLEROSIS)  # the classifier's subject
        self.assertEqual(self.runner.calls[0]["input_text"], "MS")
        self.assertFalse((self.db.workspace(job["id"]) / "clarify").exists())

    def test_disabled_setting_does_not_ask_entry_jobs(self):
        config = copy.deepcopy(h.CONFIG)
        config["entity_clarify"] = dict(config.get("entity_clarify") or {}, enabled=False)
        self.hub.on_message(discord_message("8101", "MS"))
        self.worker(config).run_until_idle()
        job = self.job()
        self.assertEqual(job["state"], "DONE")
        s1 = util.read_json(self.db.workspace(job["id"]) / "stages" / "S1" / "output.json")
        self.assertEqual(s1["subject_clarification"]["reason"], "disabled")


class DecideUnitTests(unittest.TestCase):
    class View:
        def __init__(self, records):
            self.records = {r["id"]: r for r in records}

        def find_entity(self, name, aliases=()):
            norm = util.normalize_for_search(name)
            return sorted(i for i, r in self.records.items()
                          if norm in {util.normalize_for_search(t) for t in
                                      [r["name_ja"], r.get("name_en") or ""] + [a["text"] for a in r["aliases"]]})

        def get(self, record_type, rid):
            return self.records.get(rid)

    def view(self, *extra):
        return self.View([ckg_entity(MS_SCLEROSIS, "多発性硬化症", "multiple sclerosis", ["MS"]),
                          ckg_entity(MS_STENOSIS, "僧帽弁狭窄症", "mitral stenosis", ["MS"]), *extra])

    def test_term_extraction_and_limits(self):
        opts = entity_clarify.settings(h.CONFIG)
        self.assertEqual(entity_clarify.subject_term("MSとは？", opts), "MS")
        self.assertEqual(entity_clarify.subject_term("MS について", opts), "MS")
        self.assertIsNone(entity_clarify.subject_term("MS の再発予防に使う薬の第一選択と二番手の比較は", opts))
        self.assertEqual(len(entity_clarify.candidates(self.view(), "MS", 5)), 2)
        self.assertEqual(len(entity_clarify.candidates(self.view(), "MS", 1)), 1)

    def test_not_a_split(self):
        view = self.view()
        self.assertEqual(entity_clarify.candidates(view, "多発性硬化症", 5), [])  # one entity
        self.assertEqual(entity_clarify.candidates(view, "XYZ", 5), [])           # none
        linked = self.View([dict(ckg_entity(MS_SCLEROSIS, "多発性硬化症", "multiple sclerosis", ["MS"]),
                                 same_as_candidates=[MS_STENOSIS]),
                            ckg_entity(MS_STENOSIS, "多発性硬化症（MS）", None, ["MS"])])
        self.assertEqual(entity_clarify.candidates(linked, "MS", 5), [])          # linked as same_as
        full = self.View([ckg_entity(MS_SCLEROSIS, "MS", None, []),
                          ckg_entity(MS_STENOSIS, "僧帽弁狭窄症", "mitral stenosis", ["MS"])])
        self.assertEqual(entity_clarify.candidates(full, "MS", 5), [])            # a full name was given


if __name__ == "__main__":
    unittest.main()
