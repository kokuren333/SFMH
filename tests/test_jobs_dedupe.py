"""WP-M2-05: duplicate merge (REQ §10.5), message-ID idempotency (R-3-6), lanes (REQ §10.4).

Offline: temporary data directories, the prompt-keyed fake model, a seeded
canonical CKG written as record files. No network, no real model.
"""

import copy
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from harness import util
from harness.ckg import CKGStore
from harness.jobs import JobDB, Worker, dedupe
from harness.jobs.executor import Executor
from harness.jobs.intake import run as intake_run, submit, submit_checked
from harness.jobs.report import run as report_run
from harness.jobs.scheduler import LanePolicy
from harness.pipeline import build_pipeline
from harness.research.s1_classify import dedupe_key, run as s1_run
from tests.fixtures_research import data
from tests.fixtures_research import helpers as h

SITE = h.CONFIG["site"]["url"]
CQ_TEXT = "PDの初期にL-dopaとドパミン受容体作動薬はどちらが運動症状に効くか"

# The same question, worded with aliases of the seeded entities.
ALIAS_CLASSIFY = copy.deepcopy(data.CQ_CLASSIFY)
ALIAS_CLASSIFY["subject"] = {"name_ja": "PD", "name_en": None, "entity_type": "disease", "aliases": []}
ALIAS_CLASSIFY["pico"] = {
    "population": {"name_ja": "早期PD", "name_en": None, "entity_type": "disease", "aliases": []},
    "intervention": {"name_ja": "L-dopa", "name_en": None, "entity_type": "drug", "aliases": []},
    "comparator": {"name_ja": "ドパミン受容体作動薬", "name_en": None, "entity_type": "drug", "aliases": []},
    "outcome": {"name_ja": "運動症状", "name_en": None, "entity_type": "concept", "aliases": []},
}
ALIAS_CLASSIFY["related"] = []

TERM_CLASSIFY = {
    "type": "term", "type_candidates": [{"type": "term", "reason": "略語の意味"}],
    "title": "HbA1c", "slug": "hba1c",
    "subject": {"name_ja": "HbA1c", "name_en": "hemoglobin A1c", "entity_type": "test", "aliases": []},
    "related": [], "pico": None,
}


def entity(name_ja, entity_type, aliases=()):
    return {"id": util.new_id("entity"), "record_type": "entity", "schema_version": 1,
            "entity_type": entity_type, "name_ja": name_ja, "name_en": None, "codes": {},
            "aliases": [{"text": a, "alias_type": "abbr", "origin": {"job_id": None, "source_id": None},
                         "added_at": "2026-01-01"} for a in aliases],
            "same_as_candidates": []}


def article(key, slug, subject_id, *, type_id="cq", status="published", title=None):
    return {"id": util.new_id("article"), "record_type": "article", "schema_version": 1, "slug": slug,
            "article_type": type_id, "dedupe_key": key, "title": title or slug, "status": status,
            "entities": [{"entity_id": subject_id, "role": "subject"}], "updated_at": "2026-01-01"}


class World:
    """A temporary data directory with a job DB and a seeded canonical CKG."""

    def __init__(self, test):
        tmp = tempfile.TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.db = JobDB(self.dir)
        self.store = CKGStore(self.dir / "ckg")
        self.pd = entity("パーキンソン病", "disease", ["PD"])
        self.early = entity("早期パーキンソン病", "disease", ["早期PD"])
        self.levodopa = entity("レボドパ", "drug", ["L-dopa"])
        self.agonist = entity("ドパミンアゴニスト", "drug", ["ドパミン受容体作動薬"])
        self.motor = entity("運動症状", "concept")
        self.records = [self.pd, self.early, self.levodopa, self.agonist, self.motor]
        self.flush()

    @property
    def cq_key(self):
        pico = {"population": {"entity_id": self.early["id"]}, "intervention": {"entity_id": self.levodopa["id"]},
                "comparator": {"entity_id": self.agonist["id"]}, "outcome": {"entity_id": self.motor["id"]}}
        return dedupe_key("cq", [self.pd["id"]], pico)

    def add(self, record):
        self.records.append(record)
        self.flush()
        return record

    def flush(self):
        for record in self.records:
            util.atomic_write_json(self.store._record_path(record["record_type"], record["id"]), record)
        self.store.rebuild_indexes()

    def services(self, *classify):
        return h.make_services(self.dir, models=h.PromptRunner({"research_classify": list(classify)}))

    def finish_published(self, job_id, record):
        """Make ``job_id`` a DONE job whose S1 article is ``record`` (published)."""
        util.atomic_write_json(self.db.workspace(job_id) / "stages" / "S1" / "output.json",
                               {"article_id": record["id"], "slug": record["slug"],
                                "dedupe_key": record["dedupe_key"]})
        with self.db.transaction() as conn:
            conn.execute("UPDATE jobs SET state='DONE' WHERE id=?", (job_id,))
        self.add(record)


class Calls:
    def __init__(self):
        self.stages = []

    def fake(self, ctx):
        self.stages.append(ctx.stage)
        return {"_built": True} if ctx.stage == "S10" else {"stage": ctx.stage}


def pipeline_with_fakes(calls):
    stages = [("S0", intake_run), ("S1", s1_run)]
    stages += [(f"S{i}", calls.fake) for i in range(2, 12)] + [("S12", report_run)]
    return dedupe.wire(stages)


def run_job(world, job_id, pipeline, services):
    """Execute one job (and its publication) with the real executor, whatever else is queued."""
    executor = Executor(world.db, pipeline, services, sleep=lambda s: None, retry_delay=lambda r: 0)
    job = world.db.claim("test-owner", job_id=job_id)
    assert job is not None
    executor.execute(job)
    if world.db.get(job_id)["state"] == "BUILT":
        executor.execute(world.db.claim("test-owner", job_id=job_id))
    return world.db.get(job_id)


class QueryKeyTests(unittest.TestCase):
    def test_normalization_and_refresh_markers(self):
        self.assertEqual(dedupe.query_key("  ＨｂＡ１ｃ とは？ ", None), dedupe.query_key("hba1cとは?", None))
        self.assertEqual(dedupe.query_key("再調査: HbA1cとは", None), dedupe.query_key("HbA1cとは", None))
        self.assertNotEqual(dedupe.query_key("HbA1cとは", "term"), dedupe.query_key("HbA1cとは", None))
        self.assertTrue(dedupe.is_refresh_request("HbA1cとは（更新）"))
        self.assertFalse(dedupe.is_refresh_request("HbA1cとは"))

    def test_settings_from_config(self):
        opts = dedupe.settings({"dedupe": {"refresh_markers": ["アップデート"], "related_max": 2}})
        self.assertEqual((opts["refresh_markers"], opts["related_max"]), (("アップデート",), 2))
        self.assertEqual(dedupe.settings({"dedupe": {"related_max": 9}})["related_max"], 3)


class IntakeDuplicateTests(unittest.TestCase):
    def setUp(self):
        self.w = World(self)

    def test_resubmission_rides_pending_job_then_returns_published_url(self):
        first = submit_checked(self.w.db, CQ_TEXT, config=h.CONFIG, ckg=self.w.store)
        self.assertEqual(first["outcome"], "created")
        again = submit_checked(self.w.db, "  pdの初期にl-dopaとドパミン受容体作動薬は どちらが運動症状に効くか？ ",
                               config=h.CONFIG, ckg=self.w.store, message_id="m-2")
        self.assertEqual((again["outcome"], again["job_id"]), ("joined", first["job_id"]))
        self.assertEqual(len(self.w.db.list()), 1)
        self.assertEqual([t["message_id"] for t in self.w.db.report_targets(first["job_id"])], ["m-2"])
        # The first job published its article: the same text now gets the page URL, no job.
        self.w.finish_published(first["job_id"], article(self.w.cq_key, "early-pd-levodopa", self.w.pd["id"]))
        third = submit_checked(self.w.db, CQ_TEXT, config=h.CONFIG, ckg=self.w.store)
        self.assertEqual(third["outcome"], "duplicate")
        self.assertEqual(third["url"], dedupe.article_url(SITE, "early-pd-levodopa"))
        self.assertIsNone(third["job"])
        self.assertEqual(len(self.w.db.list()), 1)

    def test_withdrawn_article_is_not_a_duplicate(self):
        first = submit_checked(self.w.db, CQ_TEXT, config=h.CONFIG, ckg=self.w.store)
        self.w.finish_published(first["job_id"], article(self.w.cq_key, "early-pd", self.w.pd["id"],
                                                         status="withdrawn"))
        self.assertEqual(submit_checked(self.w.db, CQ_TEXT, config=h.CONFIG, ckg=self.w.store)["outcome"], "created")

    def test_other_kinds_are_not_merged_by_text(self):
        a = submit_checked(self.w.db, "記事 https://example.org/a/x/ の誤り", kind="correction", config=h.CONFIG)
        b = submit_checked(self.w.db, "記事 https://example.org/a/x/ の誤り", kind="correction", config=h.CONFIG)
        self.assertEqual((a["outcome"], b["outcome"]), ("created", "created"))


class AfterS1Tests(unittest.TestCase):
    def setUp(self):
        self.w = World(self)

    def test_alias_wording_gets_same_key_and_merges_into_existing_article(self):
        existing = self.w.add(article(self.w.cq_key, "early-pd-levodopa", self.w.pd["id"]))
        services = self.w.services(ALIAS_CLASSIFY)
        job_id = submit_checked(self.w.db, CQ_TEXT, type="cq", config=h.CONFIG)["job_id"]
        # The real stage registry: S2-S11 must be skipped without any model call.
        job = run_job(self.w, job_id, build_pipeline(services), services)
        self.assertEqual(job["state"], "DONE", job["error"])
        s1 = util.read_json(self.w.db.workspace(job_id) / "stages" / "S1" / "output.json")
        self.assertEqual(s1["dedupe_key"], self.w.cq_key)            # aliases resolved to the same IDs
        self.assertEqual(s1["dedupe"]["outcome"], "existing")
        report = util.read_json(self.w.db.workspace(job_id) / "report.json")
        self.assertEqual(report["url"], dedupe.article_url(SITE, "early-pd-levodopa"))
        self.assertEqual(report["dedupe"]["article_id"], existing["id"])
        self.assertEqual([c["prompt"] for c in services.models.calls], ["research_classify"])
        for stage in ("S2", "S7", "S10", "S11"):
            out = util.read_json(self.w.db.workspace(job_id) / "stages" / stage / "output.json")
            self.assertEqual(out["skipped"], "dedupe")
        self.assertFalse((self.w.db.workspace(job_id) / "stages" / "S7" / "draft.json").exists())
        # A later identical text is answered at intake from this DONE job.
        later = submit_checked(self.w.db, CQ_TEXT, type="cq", config=h.CONFIG, ckg=self.w.store)
        self.assertEqual((later["outcome"], later["url"]), ("duplicate", report["url"]))

    def test_same_key_as_running_job_rides_it(self):
        leader = submit_checked(self.w.db, data.CQ_TEXT, type="cq", config=h.CONFIG, message_id="m-1")["job_id"]
        self.assertIsNone(self.w.db.claim_dedupe_key(leader, self.w.cq_key))   # leader holds the key
        follower = submit_checked(self.w.db, CQ_TEXT, type="cq", config=h.CONFIG, message_id="m-2")["job_id"]
        self.assertNotEqual(leader, follower)                                  # different text
        calls = Calls()
        services = self.w.services(ALIAS_CLASSIFY)
        job = run_job(self.w, follower, pipeline_with_fakes(calls), services)
        self.assertEqual(job["state"], "DONE", job["error"])
        self.assertEqual(calls.stages, [])
        report = util.read_json(self.w.db.workspace(follower) / "report.json")
        self.assertEqual((report["dedupe"]["outcome"], report["dedupe"]["job_id"]), ("joined", leader))
        self.assertEqual([t["message_id"] for t in self.w.db.report_targets(leader)], ["m-1", "m-2"])
        self.assertEqual([f["follower_ref"] for f in self.w.db.followers(leader)], [follower])
        self.assertIsNone(self.w.db.get(follower)["dedupe_key"])

    def test_same_subject_other_question_is_a_new_article_with_related(self):
        other = self.w.add(article("criteria|" + self.w.pd["id"], "pd-criteria", self.w.pd["id"],
                                   type_id="criteria", title="パーキンソン病の診断基準"))
        self.w.add(article("disease|x", "pd-withdrawn", self.w.pd["id"], status="withdrawn"))
        calls = Calls()
        services = self.w.services(ALIAS_CLASSIFY)
        created = submit_checked(self.w.db, CQ_TEXT, type="cq", config=h.CONFIG, ckg=self.w.store)
        self.assertEqual([r["article_id"] for r in created["related"]], [other["id"]])   # intake hint
        job = run_job(self.w, created["job_id"], pipeline_with_fakes(calls), services)
        self.assertEqual(job["state"], "DONE", job["error"])
        self.assertEqual(calls.stages, [f"S{i}" for i in range(2, 12)])                  # not merged
        s1 = util.read_json(self.w.db.workspace(created["job_id"]) / "stages" / "S1" / "output.json")
        self.assertEqual(s1["dedupe"]["outcome"], "new")
        self.assertEqual([(r["article_id"], r["url"]) for r in s1["dedupe"]["related"]],
                         [(other["id"], dedupe.article_url(SITE, "pd-criteria"))])
        self.assertEqual(self.w.db.get(created["job_id"])["dedupe_key"], self.w.cq_key)

    def test_related_is_limited_to_three(self):
        for i in range(5):
            self.w.add(article(f"disease|{i}", f"pd-{i}", self.w.pd["id"], type_id="disease"))
        found = dedupe.related_articles(self.w.store, self.w.pd["id"], key=self.w.cq_key, site_url=SITE)
        self.assertEqual(len(found), 3)


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.w = World(self)

    def test_update_resubmission_becomes_refresh_l3_linked_to_article(self):
        first = submit_checked(self.w.db, CQ_TEXT, config=h.CONFIG, ckg=self.w.store)
        record = article(self.w.cq_key, "early-pd-levodopa", self.w.pd["id"])
        self.w.finish_published(first["job_id"], record)
        out = submit_checked(self.w.db, "【更新】" + CQ_TEXT, config=h.CONFIG, ckg=self.w.store, message_id="m-9")
        self.assertEqual((out["outcome"], out["kind"], out["lane"]), ("created", "refresh", "L3"))
        self.assertEqual(out["article_id"], record["id"])
        services = self.w.services()                       # no scripted model response: S1 must not call it
        job = run_job(self.w, out["job_id"], pipeline_with_fakes(Calls()), services)
        self.assertEqual(job["state"], "DONE", job["error"])
        self.assertEqual(services.models.calls, [])
        report = util.read_json(self.w.db.workspace(out["job_id"]) / "report.json")
        self.assertEqual((report["dedupe"]["outcome"], report["dedupe"]["article_id"]), ("refresh", record["id"]))

    def test_refresh_marker_with_same_key_after_s1(self):
        self.w.add(article(self.w.cq_key, "early-pd-levodopa", self.w.pd["id"]))
        out = submit_checked(self.w.db, "再調査: " + CQ_TEXT, type="cq", config=h.CONFIG, ckg=self.w.store)
        self.assertEqual((out["kind"], out["lane"]), ("question", "L2"))   # no earlier job had this text
        job = run_job(self.w, out["job_id"], pipeline_with_fakes(Calls()), self.w.services(ALIAS_CLASSIFY))
        self.assertEqual((job["state"], job["kind"], job["lane"]), ("DONE", "refresh", "L3"))
        s1 = util.read_json(self.w.db.workspace(out["job_id"]) / "stages" / "S1" / "output.json")
        self.assertEqual(s1["dedupe"]["outcome"], "refresh")


class MessageIdempotencyTests(unittest.TestCase):
    def setUp(self):
        self.w = World(self)

    def test_same_message_id_never_creates_a_second_job(self):
        a = submit_checked(self.w.db, "HbA1cとは", config=h.CONFIG, message_id="m-1")
        b = submit_checked(self.w.db, "別の本文でも同じメッセージ", config=h.CONFIG, message_id="m-1")
        self.assertEqual((a["outcome"], b["outcome"], b["job_id"]), ("created", "seen", a["job_id"]))
        self.assertEqual(len(self.w.db.list()), 1)
        self.assertEqual(self.w.db.message("m-1")["job_id"], a["job_id"])

    def test_message_with_no_job_is_also_remembered(self):
        first = submit_checked(self.w.db, CQ_TEXT, config=h.CONFIG, ckg=self.w.store)
        self.w.finish_published(first["job_id"], article(self.w.cq_key, "early-pd", self.w.pd["id"]))
        self.assertEqual(submit_checked(self.w.db, CQ_TEXT, config=h.CONFIG, ckg=self.w.store,
                                        message_id="m-5")["outcome"], "duplicate")
        self.assertEqual(submit_checked(self.w.db, "HbA1cとは", config=h.CONFIG, message_id="m-5")["outcome"], "seen")
        self.assertEqual(len(self.w.db.list()), 1)

    def test_parallel_submissions_of_one_message(self):
        results, errors = [], []

        def go(i):
            try:
                db = JobDB(self.w.dir)
                results.append(submit_checked(db, f"質問 {i}", config=h.CONFIG, message_id="m-same")["outcome"])
            except Exception as exc:  # pragma: no cover - surfaced below
                errors.append(exc)

        threads = [threading.Thread(target=go, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(sorted(results), ["created", "seen", "seen", "seen"])
        self.assertEqual(len(self.w.db.list()), 1)


class LaneTests(unittest.TestCase):
    def setUp(self):
        self.w = World(self)

    def test_untyped_term_is_claimed_in_l1(self):
        heavy = submit(self.w.db, data.CQ_TEXT)                # L2, queued first
        light = submit(self.w.db, "HbA1cとは")                  # no type given
        self.assertEqual((heavy["lane"], light["lane"], light["type"]), ("L2", "L1", None))
        job = self.w.db.claim("w", policy=LanePolicy.from_config(h.CONFIG))
        self.assertEqual(job["id"], light["id"])
        claimed = [json.loads(e["data"]) for e in self.w.db.events(light["id"]) if e["kind"] == "claimed"]
        self.assertEqual(claimed[0]["lane"], "L1")

    def test_s1_relanes_waiting_job_to_the_decided_type(self):
        job = submit(self.w.db, "ヘモグロビンA1cについて教えて")   # rules cannot decide
        self.assertEqual(job["lane"], "L2")
        done = run_job(self.w, job["id"], pipeline_with_fakes(Calls()), self.w.services(TERM_CLASSIFY))
        self.assertEqual((done["state"], done["type"], done["lane"]), ("DONE", "term", "L1"))
        relaned = [json.loads(e["data"]) for e in self.w.db.events(job["id"]) if e["kind"] == "relaned"]
        self.assertEqual((relaned[0]["source"], relaned[0]["target"]), ("L2", "L1"))

    def test_relane_is_guarded_on_state(self):
        job = submit(self.w.db, "ヘモグロビンA1cについて教えて")
        with self.w.db.transaction() as conn:
            conn.execute("UPDATE jobs SET state='DONE' WHERE id=?", (job["id"],))
        self.assertIsNone(self.w.db.relane(job["id"], "term"))
        self.assertEqual(self.w.db.get(job["id"])["lane"], "L2")
        self.assertEqual(self.w.db.relane(submit(self.w.db, "x について")["id"], "term"), "L1")

    def test_worker_runs_light_job_in_l1(self):
        submit(self.w.db, "HbA1cとは")
        Worker(self.w.db, pipeline_with_fakes(Calls()), self.w.services(TERM_CLASSIFY),
               sleep=lambda s: None, retry_delay=lambda r: 0, parallel=1).run_until_idle()
        job = self.w.db.list()[0]
        self.assertEqual((job["state"], job["lane"]), ("DONE", "L1"), job["error"])


class MigrationTests(unittest.TestCase):
    def test_existing_database_gains_columns_without_losing_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "jobs" / "jobs.sqlite"
            path.parent.mkdir(parents=True)
            conn = sqlite3.connect(path)
            conn.executescript("""
                CREATE TABLE jobs (id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL,
                    type TEXT, lane TEXT, input TEXT NOT NULL, current_stage TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0, error TEXT, heartbeat_at TEXT,
                    owner TEXT, next_attempt_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                INSERT INTO jobs(id,kind,state,input,created_at,updated_at)
                    VALUES('job_old','question','GATE_BLOCKED','{}','2026-01-01','2026-01-01');
            """)
            conn.commit()
            conn.close()
            db = JobDB(tmp)
            JobDB(tmp)                                          # reopening is harmless
            old = db.get("job_old")
            self.assertEqual((old["state"], old["query_key"], old["dedupe_key"]), ("GATE_BLOCKED", None, None))
            out = submit_checked(db, "HbA1cとは", config=h.CONFIG, message_id="m-1")
            self.assertEqual(out["outcome"], "created")
            self.assertEqual(len(db.list()), 2)


if __name__ == "__main__":
    unittest.main()
