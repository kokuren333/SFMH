"""WP-M2-11: one representative query per type through the real pipeline S0-S10 (offline).

The real stage registry (``harness.pipeline.build_pipeline``), job DB, executor,
worker, CKG store and source cache run each job; the outside world is recorded
material and a scripted model (``tests/fixtures_m2_e2e``). Every job is submitted
without a type, as the entrance does. Publication (S11) is not part of this test:
a job ends at BUILT with the S10 render.

Per type (a)-(g): S1 type, S2/S3 research order, S5 sufficiency rows, S7 slots and
standard modules (adopted, or rejected with a reason shown in disclosure (b)), S9
gate passed on the first round (the scripted draft is correct; the gate is the real
one), S10 pages (article top + one page per adopted module), disclosure (a).
Also: a provisional type through S1-S9 and its promotion (its S10 build is an expected
failure, see ProvisionalTypeEndToEndTests), the duplicate merge, the lanes with a
worker of 3 slots, and two S1 wiring checks (paper key, merge refusal).
"""

from __future__ import annotations

import copy
import html
import json
import tempfile
import threading
import unittest
from pathlib import Path

from harness import types as T
from harness import util
from harness.ckg import CKGStore
from harness.jobs import dedupe
from harness.research import s1_classify
from harness.write import draft as DR
from tests.fixtures_m2_e2e import cases as C
from tests.fixtures_m2_e2e.world import CONFIG, E2EWorld
from tests.fixtures_research import helpers as h

# Type slot ids -> draft top slots (REQ §7.2; "sources" is the citation list, "detail_cards"
# the machine-built cards).
SLOT_OF = {"conclusion": "conclusion", "glossary": "glossary", "summary": "summary",
           "key_numbers": "key_numbers", "japan_box": "japan_box", "uncertainty": "caveats"}
MACHINE_PAGES = {"sources", "revisions", "unreached"}


def page_path(module_id: str) -> str:
    return f"{module_id.replace('_', '-')}/index.html"


class TypeFlowMixin:
    """Checks (a)-(g) of one built job against its type definition."""

    def run_case(self, case: dict) -> tuple[E2EWorld, str]:
        w = E2EWorld(self)
        out = w.submit(case)
        self.assertEqual((out["outcome"], out["type"]), ("created", None))      # untyped intake
        job = w.run_job(out["job_id"])
        self.assertEqual(job["state"], "BUILT", job["error"])
        return w, out["job_id"]

    def check_flow(self, w: E2EWorld, jid: str, type_id: str) -> dict:
        defn = T.load_type(type_id)
        s1, s2, s3, s5 = (w.output(jid, s) for s in ("S1", "S2", "S3", "S5"))
        s7, s8, s9, s10 = (w.output(jid, s) for s in ("S7", "S8", "S9", "S10"))
        article = w.article(jid)
        body = DR.load(w.workspace(jid))
        rendered = w.rendered(jid)
        top_html = html.unescape(rendered["pages"]["index.html"])

        # (a) S1 decided the expected type (no type was given at intake).
        self.assertEqual(s1["type"], type_id)
        self.assertNotEqual(s1["type_decided_by"], "input")
        self.assertEqual(w.db.get(jid)["type"], type_id)

        # (b) S2 keeps the type's research order; S3 runs the steps in that order per round.
        order = defn["research"]["order"]
        self.assertEqual(s2["type_order"], order)
        self.assertTrue(s2["order_ok"])
        self.assertEqual(s2["order"], [step for step in order if step in s2["order"]])
        for rnd in sorted({q["round"] for q in s3["steps"]}):
            ranks = [s2["order"].index(q["step"]) for q in s3["steps"] if q["round"] == rnd]
            self.assertEqual(ranks, sorted(ranks), f"S3 round {rnd}")

        # (c) S5 rows are the type's sufficiency items (efficacy items of the type + H1-H3).
        self.assertEqual([r["id"] for r in s5["table"]], [i["id"] for i in T.sufficiency_items(defn)])
        # THIN_FIX (D-101〜D-103): research ends when the subject is covered or the named queries ran
        # out. An item still unmet (the fixtures do not hold every new kind of source) carries the
        # record of what was searched; the gate (e) is unchanged and does not read these rows.
        self.assertIn(s5["research_end"], ("covered", "exhausted"))
        for r in s5["table"]:
            if r["status"] not in ("pass", "not_applicable", "unverified"):
                self.assertEqual(r["axis"], "efficacy", r)
                self.assertTrue(r.get("search_record") or r.get("waits_for"), r)
        self.assertTrue(all(r["status"] in ("pass", "not_applicable") for r in s5["table"] if r["axis"] == "harm"))

        # (d) required slots are filled; standard modules adopted or rejected with a reason (disclosure b).
        for slot, requirement in T.slot_requirements(defn).items():
            if requirement == "required" and slot in SLOT_OF:
                self.assertTrue(body["top"][SLOT_OF[slot]], f"required slot {slot} is empty")
        self.assertTrue(article["citations"])
        pages = s7["pages"]
        rejected = {r["module"]: r["reason"] for r in s7["rejected_modules"]}
        for module in T.standard_modules(defn):
            self.assertTrue(module in pages or rejected.get(module), f"standard module {module}")
        self.assertEqual(article["disclosure"]["b"]["rejected_modules"], s7["rejected_modules"])
        for reason in rejected.values():
            self.assertIn(reason, top_html)

        # (e) the real gate passed on the first round: every machine check, no repair.
        self.assertEqual([c["id"] for c in s8["checks"] if not c["passed"]], [])
        self.assertTrue(s9["passed"])
        self.assertNotIn("_goto", s9)
        self.assertEqual(s7["mode"], "write")
        self.assertNotIn("write_repair", w.models.prompts(jid))

        # (f) S10: the article top plus one page per adopted module.
        self.assertEqual(sorted(s10["pages"]), sorted(["index.html"] + [page_path(m) for m in pages[1:]]))
        for page in rendered["pages"].values():
            self.assertNotIn("figure--fallback", page)

        # (g) disclosure (a) names the type, in the record and on the page.
        self.assertEqual(article["disclosure"]["a"]["type_id"], type_id)
        self.assertEqual(article["disclosure"]["a"]["type_name"], defn["name"])
        self.assertIn(f"{defn['name']}（{type_id}）", top_html)
        self.assertNotIn("仮の型で処理", top_html)
        return {"type": type_id, "decided_by": s1["type_decided_by"], "order": s2["order"],
                "items": [r["id"] for r in s5["table"]], "modules": pages[1:],
                "rejected": sorted(rejected), "gate": s9["passed"], "pages": len(s10["pages"])}


class TypeEndToEndTests(TypeFlowMixin, unittest.TestCase):
    def test_cq_early_pd_levodopa_or_agonist(self):
        w, jid = self.run_case(C.CQ)
        row = self.check_flow(w, jid, "cq")
        self.assertEqual(row["decided_by"], "model")             # the rules leave this text to the model
        s1 = w.output(jid, "S1")
        self.assertTrue(all(s1["pico"][r] for r in ("population", "intervention", "comparator", "outcome")))
        self.assertIn("effect", row["modules"])
        self.assertIn("unreached", row["modules"])               # the member-only 2025 supplement

    def test_criteria_mds_pd(self):
        w, jid = self.run_case(C.CRITERIA)
        row = self.check_flow(w, jid, "criteria")
        self.assertIn("dx", row["modules"])
        self.assertIn('<figure class="fig"', w.rendered(jid)["pages"]["dx/index.html"])   # criteria flowchart

    def test_paper_pmid_25476430(self):
        w, jid = self.run_case(C.PAPER)
        row = self.check_flow(w, jid, "paper")
        s1 = w.output(jid, "S1")
        self.assertEqual(s1["input_kind"], "pmid")
        self.assertTrue(s1["dedupe_key"].endswith("|ID=pmid:25476430"), s1["dedupe_key"])
        self.assertIn("trials", row["modules"])

    def test_disease_psp_new_modules_with_figures(self):
        w, jid = self.run_case(C.DISEASE)
        row = self.check_flow(w, jid, "disease")
        new = [m for m in ("ddx", "course", "mechanism") if m in row["modules"]]
        self.assertTrue(new, row)
        drawn = [m for m in new if '<figure class="fig"' in w.rendered(jid)["pages"][page_path(m)]]
        self.assertTrue(drawn, "no new disease module was drawn with a figure")
        self.assertEqual(sorted(drawn), ["course", "mechanism"])
        # ddx is a table: one row per differential disease, the clue cited by claim
        self.assertIn("パーキンソン病", html.unescape(w.rendered(jid)["pages"]["ddx/index.html"]))

    def test_term_msa(self):
        w, jid = self.run_case(C.TERM)
        row = self.check_flow(w, jid, "term")
        # R-7-15: no detail page of its own beyond the type's one conditional module (history,
        # adopted here because the source expands the abbreviation) and the machine pages.
        self.assertTrue(set(row["modules"]) <= {"history"} | MACHINE_PAGES, row["modules"])
        self.assertEqual(w.db.get(jid)["lane"], "L1")

    def test_daily_pd_heredity(self):
        w, jid = self.run_case(C.DAILY)
        row = self.check_flow(w, jid, "daily")
        self.assertTrue(set(row["modules"]) <= MACHINE_PAGES, row["modules"])
        self.assertEqual(w.db.get(jid)["lane"], "L1")

    def test_drug_safinamide(self):
        w, jid = self.run_case(C.DRUG)
        row = self.check_flow(w, jid, "drug")
        self.assertIn("dose", row["modules"])
        self.assertIn("harm", row["modules"])

    def test_test_dat_scan(self):
        w, jid = self.run_case(C.TEST)
        row = self.check_flow(w, jid, "test")
        self.assertIn("test_char", row["modules"])


class ProvisionalTypeEndToEndTests(unittest.TestCase):
    """A provisional type through S1-S10 and its promotion by another job.

    The site builder accepts provisional type IDs (``prov_<slug>``) since the M2
    orchestrator's fix in ``harness/site/builder.py`` (D-78);
    ``test_provisional_type_reaches_s10_build`` checks the S10 build.
    """

    def run_first(self):
        w = E2EWorld(self)
        first = w.submit(C.PROVISIONAL)
        self.assertEqual(first["lane"], "L2")                     # no rule decides the text
        return w, first["job_id"], w.run_job(first["job_id"])

    def test_provisional_type_through_the_gate_then_promoted_by_another_job(self):
        w, jid, _job = self.run_first()
        stages = w.db.stages(jid)
        self.assertEqual([stages[f"S{i}"]["status"] for i in range(10)], ["COMPLETED"] * 10)
        s1, s7, s9 = (w.output(jid, s) for s in ("S1", "S7", "S9"))
        self.assertEqual((s1["type"], s1["model_type_suggestion"]), (C.PROVISIONAL_ID, "none"))
        self.assertTrue(s1["provisional_type"])
        self.assertEqual(s1["provisional_created"]["type_id"], C.PROVISIONAL_ID)
        self.assertEqual(s1["provisional_use"], {"type_id": C.PROVISIONAL_ID, "use_count": 1,
                                                 "status": "provisional", "promoted": False})
        self.assertTrue((T.provisional_dir(w.dir, CONFIG) / f"{C.PROVISIONAL_ID}.toml").exists())  # temp data dir
        self.assertEqual(w.output(jid, "S2")["type_order"], T.load_type("disease")["research"]["order"])  # base's
        self.assertEqual([c["id"] for c in w.output(jid, "S8")["checks"] if not c["passed"]], [])
        self.assertTrue(s9["passed"])
        self.assertNotIn("_goto", s9)
        # The provisional type's own modules: course adopted, tx_overview rejected with a reason.
        self.assertIn("course", s7["pages"])
        self.assertIn("tx_overview", {r["module"] for r in s7["rejected_modules"]})
        article = w.article(jid)
        self.assertTrue(article["provisional_type"])
        self.assertEqual(article["disclosure"]["a"], {"note": "", "provisional": True, "type_id": C.PROVISIONAL_ID,
                                                      "type_name": "リハビリテーションの方法"})
        from harness.site.s10_build import render_job_article
        rendered = render_job_article(w.services, w.workspace(jid) / "ckg_diff", article["id"])
        self.assertEqual(sorted(rendered.pages), sorted(["index.html"] + [page_path(m) for m in s7["pages"][1:]]))
        top = html.unescape(rendered.pages["index.html"])
        self.assertIn(f"リハビリテーションの方法（{C.PROVISIONAL_ID}）・仮の型で処理", top)

        # Another job uses the same provisional type: the second use promotes it (R-4-4).
        second = w.submit(C.PROVISIONAL_AGAIN)
        w.run_job(second["job_id"])
        s1b = w.output(second["job_id"], "S1")
        # The provisional type's keywords (リハビリ) now decide it by rule; the model agrees.
        self.assertEqual((s1b["type"], s1b["type_decided_by"]), (C.PROVISIONAL_ID, "rule"))
        self.assertEqual((s1b["provisional_use"]["use_count"], s1b["provisional_use"]["promoted"]), (2, True))
        self.assertEqual(T.load_provisional(C.PROVISIONAL_ID, w.dir, config=CONFIG)["status"], "official")
        ledger = [(e["event"], e.get("job_id")) for e in T.read_ledger(w.dir, CONFIG)]
        # The creating job is the first use (create, use_count 1); the other job's use promotes.
        self.assertEqual([x for x in ledger if x[0] in ("create", "use", "promote")],
                         [("create", jid), ("use", second["job_id"]), ("promote", second["job_id"])])
        self.assertIn(("check", jid), ledger)
        self.assertTrue(w.output(second["job_id"], "S9")["passed"])
        # Promoted: the second article is no longer processed as provisional.
        self.assertFalse(w.article(second["job_id"])["disclosure"]["a"]["provisional"])

    def test_provisional_type_reaches_s10_build(self):
        # M2 統括: builder.py が仮型 ID（prov_<slug>）を受けるよう直した（D-78）ので S10 まで届く。
        w, jid, job = self.run_first()
        self.assertEqual(job["state"], "BUILT", job["error"])
        self.assertTrue(w.output(jid, "S10")["_built"])


class DuplicateEndToEndTests(unittest.TestCase):
    def test_resubmission_and_alias_wording_after_s1(self):
        w = E2EWorld(self)
        first = w.submit(C.DISEASE)
        jid = first["job_id"]
        self.assertEqual(w.run_job(jid)["state"], "BUILT")
        # Re-submission while the first job is still in the system: it rides that job.
        again = w.submit(C.DISEASE, text="  進行性核上性麻痺 ", message_id="m-2")
        self.assertEqual((again["outcome"], again["job_id"]), ("joined", jid))
        self.assertEqual(len(w.db.list()), 1)
        # After publication (stand-in for S11) the same text gets the page, no job.
        article = w.publish_stand_in(jid)
        site = CONFIG["site"]["url"]
        third = w.submit(C.DISEASE)
        self.assertEqual((third["outcome"], third["url"]), ("duplicate", dedupe.article_url(site, article["slug"])))
        self.assertEqual(len(w.db.list()), 1)

        # Alias wording (PSP) is another text at intake; S1 resolves it to the same entity and
        # key, so the job is merged into the existing article without S2-S11.
        alias = copy.deepcopy(C.DISEASE)
        alias["text"] = "PSP はどんな病気"
        alias["classify"]["subject"] = {"name_ja": "PSP", "name_en": None, "entity_type": "disease", "aliases": []}
        out = w.submit(alias)
        self.assertEqual(out["outcome"], "created")
        self.assertEqual(len(w.db.list()), 2)
        job = w.run_job(out["job_id"])
        self.assertEqual(job["state"], "BUILT", job["error"])
        w.executor().execute(w.db.claim("wp-m2-11", job_id=out["job_id"]))   # S11 (skipped) and S12
        self.assertEqual(w.db.get(out["job_id"])["state"], "DONE")
        s1 = w.output(out["job_id"], "S1")
        self.assertEqual(s1["dedupe_key"], article["dedupe_key"])
        self.assertEqual((s1["dedupe"]["outcome"], s1["dedupe"]["article_id"]), ("existing", article["id"]))
        self.assertEqual(w.models.prompts(out["job_id"]), ["research_classify"])
        for stage in ("S2", "S4", "S7", "S9", "S10"):
            self.assertEqual(w.output(out["job_id"], stage)["skipped"], "dedupe")
        report = util.read_json(w.workspace(out["job_id"]) / "report.json")
        self.assertEqual(report["url"], dedupe.article_url(site, article["slug"]))


class LaneEndToEndTests(unittest.TestCase):
    TIMEOUT = 30.0

    def wait_until(self, predicate, what):
        pause = threading.Event()
        waited = 0.0
        while waited < self.TIMEOUT:
            if predicate():
                return
            pause.wait(0.02)
            waited += 0.02
        raise AssertionError(f"timed out waiting for {what}")

    def test_untyped_term_and_daily_start_in_l1_before_cq_with_three_slots(self):
        w = E2EWorld(self)
        ids = {}

        def state(name):
            return w.db.get(ids[name])["state"]

        def all_three_running(_job_id):
            # term / daily go on only once cq also holds a slot: three jobs at once (parallel 3).
            self.wait_until(lambda: all(state(n) != "QUEUED" for n in ("cq", "term", "daily")), "3 slots")

        def light_jobs_built(_job_id):
            # Wait point that makes the S10 order deterministic: the heavy cq job writes its
            # draft only after both light jobs have been built.
            self.wait_until(lambda: all(state(n) in ("BUILT", "PUBLISHING", "DONE") for n in ("term", "daily")),
                            "term and daily built")

        ids["cq"] = w.submit(dict(C.CQ, hooks={"write_article": light_jobs_built}))["job_id"]
        ids["term"] = w.submit(dict(C.TERM, hooks={"research_classify": all_three_running}))["job_id"]
        ids["daily"] = w.submit(dict(C.DAILY, hooks={"research_classify": all_three_running}))["job_id"]
        self.assertEqual([w.db.get(ids[n])["lane"] for n in ("cq", "term", "daily")], ["L2", "L1", "L1"])
        self.assertEqual([w.db.get(ids[n])["type"] for n in ids], [None, None, None])

        self.assertEqual(w.worker(parallel=3).run_until_idle(), 3)
        for name, jid in ids.items():
            job = w.db.get(jid)
            self.assertEqual(job["state"], "DONE", (name, job["error"]))
            self.assertTrue(w.output(jid, "S9")["passed"], name)
            self.assertTrue(w.output(jid, "S10")["_built"], name)
        self.assertEqual([w.output(ids[n], "S1")["type"] for n in ("cq", "term", "daily")], ["cq", "term", "daily"])

        def events(name, kind, stage=None):
            return [e for e in w.db.events(ids[name]) if e["kind"] == kind and (stage is None or e["stage"] == stage)]

        claimed = {n: events(n, "claimed")[0] for n in ids}
        self.assertEqual({n: json.loads(claimed[n]["data"])["lane"] for n in ids},
                         {"cq": "L2", "term": "L1", "daily": "L1"})
        # Submitted after cq, claimed before it: the light lane goes first.
        self.assertLess(claimed["term"]["id"], claimed["cq"]["id"])
        self.assertLess(claimed["daily"]["id"], claimed["cq"]["id"])
        built = {n: events(n, "stage_completed", "S10")[0]["id"] for n in ids}
        self.assertLess(built["term"], built["cq"])
        self.assertLess(built["daily"], built["cq"])


class S1WiringTests(unittest.TestCase):
    """The orchestrator's wiring in s1_classify: the paper key and the merge refusal (S1 alone)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="sfmh-m2e2e-s1-")
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.store = CKGStore(self.dir / "ckg")

    def seed(self, *records):
        for rec in records:
            util.atomic_write_json(self.store._record_path("entity", rec["id"]), rec)
        self.store.rebuild_indexes()

    @staticmethod
    def entity(name_ja, name_en, etype, aliases=()):
        return {"id": util.new_id("entity"), "record_type": "entity", "schema_version": 1, "entity_type": etype,
                "name_ja": name_ja, "name_en": name_en, "codes": {}, "same_as_candidates": [],
                "aliases": [{"text": t, "alias_type": k, "origin": {"job_id": None, "source_id": None},
                             "added_at": "2026-01-01"} for t, k in aliases]}

    def s1(self, text, classify):
        from harness.jobs.intake import validate
        services = h.make_services(self.dir, models=h.PromptRunner({"research_classify": [classify]}))
        ctx = h.FakeCtx(self.dir, util.new_id("job"), validate(text), services)
        return ctx.run("S1", s1_classify.run)

    def test_paper_key_carries_the_input_pmid(self):
        # The trial and the drug already exist, so every job resolves to the same entities.
        self.seed(self.entity(C.T.P_SUBJECT, "rasagiline delayed-start trial", "trial"),
                  self.entity("ラサギリン", "rasagiline", "drug"))
        classify = C.PAPER["classify"]
        a = self.s1("PMID: 25476430", classify)
        b = self.s1("25476430", classify)                         # another text, the same PMID
        c = self.s1("PMID: 99999999", classify)                   # the same entities, another paper
        self.assertEqual([x["input_kind"] for x in (a, b, c)], ["pmid", "pmid", "pmid"])
        self.assertTrue(a["dedupe_key"].endswith("|ID=pmid:25476430"), a["dedupe_key"])
        self.assertEqual(a["dedupe_key"], b["dedupe_key"])
        self.assertNotEqual(a["dedupe_key"], c["dedupe_key"])
        self.assertTrue(c["dedupe_key"].endswith("|ID=pmid:99999999"), c["dedupe_key"])
        self.assertEqual(a["dedupe_key"].split("|ID=")[0], c["dedupe_key"].split("|ID=")[0])
        self.assertEqual(s1_classify.paper_identifier({"text": "doi: 10.1000/ABC", "input_kind": "doi"}),
                         "doi:10.1000/abc")
        self.assertIsNone(s1_classify.paper_identifier({"text": "MSA とは", "input_kind": "text"}))

    def test_wrong_alias_merge_is_refused_and_recorded(self):
        ropinirole = self.entity("ロピニロール", "ropinirole", "drug", [("塩酸ロピニロール", "ja")])
        self.seed(ropinirole)
        classify = {"type": "drug", "type_candidates": [{"type": "drug", "reason": "薬剤名"}],
                    "title": "塩酸プラミペキソール", "slug": "pramipexole",
                    "subject": {"name_ja": "塩酸プラミペキソール", "name_en": "pramipexole hydrochloride",
                                "entity_type": "drug", "aliases": [{"text": "塩酸ロピニロール", "alias_type": "ja"}]},
                    "related": [], "pico": None}
        out = self.s1("塩酸プラミペキソール", classify)
        self.assertNotEqual(out["subject_entity_id"], ropinirole["id"])     # a new entity, not ropinirole
        self.assertEqual(out["entity_merge_refusals"], [{"proposal": "塩酸プラミペキソール",
                                                         "entity_id": ropinirole["id"],
                                                         "reason": "name_en_mismatch"}])
        self.assertIn(ropinirole["id"], out["same_as_candidates"])
        # A correct alias match still merges into the existing entity.
        classify_ok = copy.deepcopy(classify)
        classify_ok["subject"] = {"name_ja": "ロピニロール塩酸塩", "name_en": "ropinirole hydrochloride",
                                  "entity_type": "drug", "aliases": [{"text": "塩酸ロピニロール", "alias_type": "ja"}]}
        ok = self.s1("ロピニロール塩酸塩", classify_ok)
        self.assertEqual(ok["subject_entity_id"], ropinirole["id"])
        self.assertEqual(ok["entity_merge_refusals"], [])


if __name__ == "__main__":
    unittest.main()
