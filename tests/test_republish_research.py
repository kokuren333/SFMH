"""Re-publication with new research (D-109): harness/publish/republish.py and
tools/publish_rewritten.py --with-research / --exclude-claim.

Synthetic world (tests/fixtures_gate, as tests/test_publish_rewritten.py): the
canonical CKG holds a published cq article; a job that redid the research holds
a new source / version / snippet / claim, an entity with a new alias, every
canonical claim again (identical), and a rewritten draft that uses the new
claim. Models are fakes; nothing leaves the temporary directory.
"""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from harness import util
from harness.ckg.diff import DiffWriter
from harness.ckg.store import CKGView
from harness.publish import republish as RP
from harness.write import draft as DR
from harness.write.s7_write import claim_usage
from tests.fixtures_gate import world as W
from tests.test_publish_rewritten import Base as RewriteBase
from tools import publish_rewritten as PR

NEW_URL = "https://example.org/newguide"
NEW_SNIPPET = "新しい解説でも、薬剤X は高血圧の成人の脳卒中を減らすとされた。"
EXTRA_SNIPPET = "薬剤X の服用は一日一回である。"
NEW_TEXT = "高血圧の新しい解説 2025\n本文。\n" + NEW_SNIPPET + "\n" + EXTRA_SNIPPET + "\n以上。"
NEW_ALIAS = {"text": "ドラッグX", "alias_type": "ja", "origin": {"job_id": None, "source_id": None}, "added_at": W.NOW}


class Base(RewriteBase):
    def setUp(self):
        super().setUp()
        self.sv_new = self.w.cache.put(NEW_URL, NEW_TEXT.encode("utf-8"), NEW_TEXT, content_type="text/plain")
        self.src_new = W.hid("src", "newguide")

    # -- research records -------------------------------------------------------
    def new_source(self, src_id=None, sv_id=None, *, text=NEW_TEXT, **source):
        src_id = src_id or self.src_new
        sv_id = sv_id or self.sv_new
        src = {"id": src_id, "record_type": "source", "schema_version": 1, "source_type": "guideline",
               "title": "高血圧の新しい解説 2025", "publisher": "発行者", "tier": "A", "jurisdiction": "JP",
               "language": "ja", "identifiers": {"url": NEW_URL}, "reachability": "open"}
        src.update(source)
        sv = {"id": sv_id, "record_type": "source_version", "schema_version": 1, "source_id": src_id,
              "version_label": "2025年版", "published_date": "2025-04-01", "retrieved_at": W.NOW,
              "content_hash": util.sha256_text(text), "cache_ref": sv_id,
              "freshness": {"state": "verified_latest", "checked_at": W.NOW, "successor_id": None}}
        return src, sv

    def snippet(self, sv_id, text):
        return {"id": util.new_id("snippet", sv_id, text), "record_type": "snippet", "schema_version": 1,
                "source_version_id": sv_id, "locator": "本文", "text": text, "snippet_type": "body",
                "hash": util.sha256_text(text)}

    def claim(self, key, snippet_id, text, **kw):
        rec = {"id": W.hid("clm", key), "record_type": "claim", "schema_version": 1, "text": text,
               "claim_type": "background",
               "entities": [{"entity_id": self.w.r["ent_drugx"]["id"], "role": "subject"}],
               "evidence": [snippet_id],
               "certainty": {"level": "moderate", "origin": "guideline", "note": None},
               "jurisdiction": "JP", "population": "高血圧の成人",
               "provenance": {"model": "fake", "job_id": None, "stage": "S4", "at": W.NOW, "prompt_version": "v1"},
               "status": "active"}
        rec.update(kw)
        return rec

    def research_records(self):
        src, sv = self.new_source()
        snp = self.snippet(sv["id"], NEW_SNIPPET)
        fresh = self.claim("fresh", snp["id"], "新しい解説でも薬剤X は脳卒中を減らすとされた。")
        drugx = copy.deepcopy(self.store.get("entity", self.w.r["ent_drugx"]["id"]))
        drugx["aliases"] = drugx.get("aliases", []) + [NEW_ALIAS]
        return {"src": src, "sv": sv, "snp": snp, "fresh": fresh, "drugx": drugx}

    def research_body(self, claim_id=None):
        body = copy.deepcopy(self.rewritten)
        body["top"]["caveats"].append({"type": "claim", "text": "新しい解説でも同じ方向の結果とされています。",
                                       "claim_ids": [claim_id or W.hid("clm", "fresh")]})
        return body

    def make_research_job(self, *, state="BUILT", n=1, body=None, extra=None, records=None):
        job_id = util.new_id("job", f"research-{n}")
        self.db.create(job_id, {"text": W.TITLE}, queue=True)
        ws = self.db.workspace(job_id)
        jw = DiffWriter(ws, base=self.store)
        recs = records if records is not None else self.research_records()
        for rec in recs.values():
            jw.add(rec)
        for k in self.job_claim_keys:
            jw.add(self.w.r[k])
        if extra:
            extra(jw)
        body = body if body is not None else self.research_body()
        canonical = self.store.get("article", self.article_id)
        view = CKGView(self.store, ws / "ckg_diff")
        usage, cites, pinned = claim_usage(copy.deepcopy(body), canonical["pages"], PR.machine_claims(canonical), view)
        rev = util.new_id("revision", job_id)
        jw.add(dict(canonical, claim_usage=usage, citations=cites, pinned_source_versions=pinned,
                    latest_revision=rev))
        jw.add(DR.to_record(self.article_id, body))
        jw.add({"id": rev, "record_type": "revision", "schema_version": 1, "article_id": self.article_id,
                "version": 1, "date": W.NOW, "trigger": "new", "summary": "新規作成",
                "changed_claim_ids": [], "correction_outcome": None})
        util.atomic_write_json(DR.draft_path(ws), body)
        for stage, out in (("S1", self.w.s1()), ("S5", W.s5_table()), ("S7", {"article_id": self.article_id}),
                           ("S9", {"article_id": self.article_id, "passed": True,
                                   "draft_hash": util.sha256_json(body)})):
            util.atomic_write_json(ws / "stages" / stage / "output.json", out)
        util.atomic_write_json(ws / "render" / f"{W.SLUG}.json", {"slug": W.SLUG})
        owner = "test-owner"
        self.assertIsNotNone(self.db.claim(owner, job_id=job_id))
        with self.db.transaction() as conn:
            self.db._transition(conn, job_id, "RUNNING", state, owner=owner)
            conn.execute("UPDATE jobs SET owner=NULL, current_stage=? WHERE id=?",
                         ("S11" if state == "FAILED" else "S9", job_id))
            for s in ("S11", "S12"):
                status = "FAILED" if (state == "FAILED" and s == "S11") else "PENDING"
                conn.execute("INSERT INTO stage_runs(job_id,stage,status) VALUES(?,?,?)", (job_id, s, status))
        return job_id

    def run_research(self, jobs, *extra, dry_run=False):
        argv = ["--data-dir", str(self.data), "--with-research"]
        for j in jobs:
            argv += ["--job", j]
        argv += list(extra)
        if dry_run:
            argv.append("--dry-run")
        report = Path(self._tmp.name) / "report.json"
        argv += ["--report", str(report)]
        rc = PR.main(argv, services=self.services())
        return rc, util.read_json(report)

    def plan(self, job_id, **kw):
        work = Path(self._tmp.name) / "work"
        return RP.plan_research(job_id, self.db.workspace(job_id) / "ckg_diff", self.store, work, **kw)

    def assert_nothing_merged(self):
        self.assertEqual(self.canonical_revision(), self.old_revision)
        self.assertIsNone(self.store.get("source", self.src_new))
        self.assertIsNone(self.store.get("claim", W.hid("clm", "fresh")))


class PlanTests(Base):
    def test_new_records_are_added_identical_ones_skipped_and_aliases_unioned(self):
        job = self.make_research_job()
        plan = self.plan(job)
        self.assertTrue(plan.ok, plan.rejected)
        r = self.research_records()
        self.assertEqual(sorted(plan.add), sorted([["source", r["src"]["id"]], ["source_version", r["sv"]["id"]],
                                                   ["snippet", r["snp"]["id"]], ["claim", r["fresh"]["id"]]]))
        self.assertEqual(plan.update, [["entity", r["drugx"]["id"]]])
        skipped = {rid for rt, rid in plan.skip if rt == "claim"}
        self.assertEqual(skipped, {self.w.r[k]["id"] for k in self.job_claim_keys})
        final = plan.records[("entity", r["drugx"]["id"])]
        canonical = self.store.get("entity", r["drugx"]["id"])
        self.assertEqual([a["text"] for a in final["aliases"]],
                         [a["text"] for a in canonical.get("aliases", [])] + ["ドラッグX"])
        self.assertEqual({k: v for k, v in final.items() if k != "aliases"},
                         {k: v for k, v in canonical.items() if k != "aliases"})
        self.assertEqual(plan.mapping, {})

    def test_entity_with_fewer_aliases_than_the_canonical_one_is_skipped(self):
        eid = self.w.r["ent_drugx"]["id"]
        seed = Path(self._tmp.name) / "alias_seed"
        DiffWriter(seed, base=self.store).add_aliases(eid, ["X 錠", "薬X"])
        self.store.merge(seed / "ckg_diff", self.w.cache.get_text)
        recs = self.research_records()
        recs["drugx"] = copy.deepcopy(self.w.r["ent_drugx"])  # the job saw the entity before the aliases
        job = self.make_research_job(records=recs)
        plan = self.plan(job)
        self.assertTrue(plan.ok, plan.rejected)
        self.assertIn(["entity", eid], plan.skip)
        self.assertNotIn(["entity", eid], plan.update)

    def test_entity_changed_beyond_its_aliases_is_refused(self):
        recs = self.research_records()
        recs["drugx"]["name_ja"] = "別の名前"
        plan = self.plan(self.make_research_job(records=recs))
        self.assertFalse(plan.ok)
        self.assertIn("別名以外", " ".join(plan.rejected))

    def test_immutable_record_differing_from_the_canonical_one_refuses_the_plan(self):
        def tamper(jw):
            claim = copy.deepcopy(self.w.r["clm_sr"])
            claim["text"] = "SR では効果が無かった。"
            util.atomic_write_json(jw._path("claim", claim["id"]), claim)
            snippet = copy.deepcopy(self.w.r["snp_k1"])
            jw.add(snippet)
            snippet["text"] = snippet["text"] + "（別の版）"  # D-116: a locator alone is no longer refused
            util.atomic_write_json(jw._path("snippet", snippet["id"]), snippet)
        plan = self.plan(self.make_research_job(extra=tamper))
        self.assertFalse(plan.ok)
        text = " ".join(plan.rejected)
        self.assertIn(f"claim/{self.c('sr')}: 不変のレコードが正本と食い違う（text）", text)
        self.assertIn("snippet/", text)

    def test_duplicate_source_is_remapped_to_the_canonical_one(self):
        # The job registered the canonical SR again under another URL / ID (D-66).
        sr_src, sr_sv = self.w.r["src_sr"], self.w.r["sv_sr"]
        text = W.source_text("sr")
        dup_sv = self.w.cache.put("https://example.org/sr-mirror", text.encode("utf-8"), text,
                                  content_type="text/plain")
        self.assertNotEqual(dup_sv, sr_sv["id"])
        dup_src = dict(sr_src, id=W.hid("src", "sr-mirror"), identifiers=dict(sr_src["identifiers"],
                                                                             url="https://example.org/sr-mirror"))
        dup_version = dict(sr_sv, id=dup_sv, source_id=dup_src["id"], cache_ref=dup_sv)
        snp = self.snippet(dup_sv, "Drug X reduced stroke compared with placebo")
        fresh = self.claim("fresh", snp["id"], "SR でも薬剤X は脳卒中を減らした（別の記載）。", jurisdiction="INTL")
        recs = {"src": dup_src, "sv": dup_version, "snp": snp, "fresh": fresh}
        job = self.make_research_job(records=recs, body=self.rewritten)
        plan = self.plan(job)
        self.assertTrue(plan.ok, plan.rejected)
        self.assertEqual(plan.mapping, {dup_src["id"]: sr_src["id"], dup_sv: sr_sv["id"]})
        added = {rt for rt, _ in plan.add}
        self.assertNotIn("source", added)
        self.assertNotIn("source_version", added)
        self.assertEqual(plan.records[("snippet", snp["id"])]["source_version_id"], sr_sv["id"])
        self.assertEqual(plan.to_dict()["source_remap"][0]["to_source_id"], sr_src["id"])
        # The job's own diff is left untouched.
        own = DiffWriter(self.db.workspace(job)).get("snippet", snp["id"])
        self.assertEqual(own["source_version_id"], dup_sv)

    def test_remap_that_would_merge_two_citations_refuses_the_plan(self):
        # D-66 refuses (unchanged) when the draft cites the canonical SR and its duplicate.
        sr_src, sr_sv = self.w.r["src_sr"], self.w.r["sv_sr"]
        text = W.source_text("sr")
        dup_sv = self.w.cache.put("https://example.org/sr-mirror", text.encode("utf-8"), text,
                                  content_type="text/plain")
        dup_src = dict(sr_src, id=W.hid("src", "sr-mirror"))
        snp = self.snippet(dup_sv, "Drug X reduced stroke compared with placebo")
        recs = {"src": dup_src, "sv": dict(sr_sv, id=dup_sv, source_id=dup_src["id"], cache_ref=dup_sv),
                "snp": snp, "fresh": self.claim("fresh", snp["id"], "SR の別の記載。", jurisdiction="INTL")}
        plan = self.plan(self.make_research_job(records=recs))
        self.assertFalse(plan.ok)
        self.assertIn("merge two citations", " ".join(plan.rejected))

    def test_excluded_claims_are_left_out_and_referring_claims_refuse(self):
        recs = self.research_records()
        extra_snp = self.snippet(self.sv_new, EXTRA_SNIPPET)
        recs["extra_snp"] = extra_snp
        recs["extra"] = self.claim("extra", extra_snp["id"], "薬剤X は一日一回のむ。")
        job = self.make_research_job(records=recs)
        plan = self.plan(job, exclude_claims=[recs["extra"]["id"]])
        self.assertTrue(plan.ok, plan.rejected)
        self.assertEqual(plan.excluded, [recs["extra"]["id"]])
        self.assertNotIn(["claim", recs["extra"]["id"]], plan.add)
        self.assertEqual(RP.unknown_exclusions([plan], [recs["extra"]["id"], "clm_" + "0" * 16]),
                         ["clm_" + "0" * 16])
        # A kept claim that points at the excluded one.
        recs["fresh"]["relations"] = [{"type": "supports", "claim_id": recs["extra"]["id"]}]
        job2 = self.make_research_job(records=recs, n=2)
        plan2 = self.plan(job2, exclude_claims=[recs["extra"]["id"]])
        self.assertFalse(plan2.ok)
        self.assertIn("統合しない claim", " ".join(plan2.rejected))


class ToolTests(Base):
    def test_dry_run_prints_the_plan_and_merges_nothing(self):
        job = self.make_research_job()
        rc, rep = self.run_research([job], dry_run=True)
        self.assertEqual(rc, 0, self.errors(rep))
        j = rep["jobs"][0]
        self.assertEqual(j["research"]["counts"]["add"], 4)
        self.assertEqual(j["research"]["counts"]["update"], 1)
        self.assertEqual(j["research"]["add"]["claim"], [W.hid("clm", "fresh")])
        self.assertEqual(rep["merge_check"]["violation_count"], 0)
        self.assertEqual(j["revision"]["trigger"], "refresh")
        self.assertTrue(j["gate"]["passed"])
        self.assertIsNone(rep["merged"])
        self.assert_nothing_merged()


    def test_without_research_the_new_claim_is_refused_as_before(self):
        job = self.make_research_job()
        rc, rep = self.run_tool([job], dry_run=True)
        self.assertEqual(rc, 1)
        self.assertIn("正本の CKG に active で無い", self.errors(rep))

    def test_merge_adds_the_research_and_a_new_version(self):
        job = self.make_research_job()
        rc, rep = self.run_research([job])
        self.assertEqual(rc, 0, self.errors(rep))
        self.assertTrue(rep["merged"])
        fresh = W.hid("clm", "fresh")
        self.assertIsNotNone(self.store.get("claim", fresh))
        self.assertIsNotNone(self.store.get("source", self.src_new))
        self.assertIsNotNone(self.store.get("source_version", self.sv_new))
        aliases = [a["text"] for a in self.store.get("entity", self.w.r["ent_drugx"]["id"])["aliases"]]
        self.assertIn("ドラッグX", aliases)
        art = self.store.get("article", self.article_id)
        rev = self.store.get("revision", art["latest_revision"])
        self.assertEqual((rev["version"], rev["trigger"], rev["summary"]), (2, "refresh", PR.SUMMARY_RESEARCH))
        self.assertEqual(art["updated_at"], rev["date"])
        self.assertIn(fresh, rev["changed_claim_ids"])
        self.assertIn(fresh, {u["claim_id"] for u in art["claim_usage"]})
        self.assertIn(self.sv_new, {c["source_version_id"] for c in art["citations"]})
        self.assertEqual(self.store.get("draft", self.article_id)["body"], self.research_body())
        self.assertIsNotNone(self.store.get("revision", self.old_revision))
        self.assertEqual(self.db.get(job)["state"], "DONE")
        [ev] = [e for e in self.db.events(job) if e["kind"] == PR.EVENT]
        data = json.loads(ev["data"])
        self.assertEqual((data["trigger"], data["with_research"], data["research"]["add"]), ("refresh", True, 4))
        self.assertEqual(self.store.check(self.w.cache.get_text), [])

    def test_job_failed_in_s11_after_s9_passed_is_published_and_closed(self):
        job = self.make_research_job(state="FAILED")
        rc, rep = self.run_research([job])
        self.assertEqual(rc, 0, self.errors(rep))
        self.assertEqual(rep["jobs"][0]["state"], "FAILED")
        self.assertEqual(self.db.get(job)["state"], "DONE")
        self.assertIn("redo S11,S12 (FAILED -> BUILT)", rep["jobs"][0]["job_closed"]["steps"])

    def test_failed_job_whose_draft_did_not_pass_s9_is_refused(self):
        job = self.make_research_job(state="FAILED")
        ws = self.db.workspace(job)
        util.atomic_write_json(ws / "stages" / "S9" / "output.json", {"passed": False, "draft_hash": "x"})
        rc, rep = self.run_research([job], dry_run=True)
        self.assertEqual(rc, 1)
        self.assertIn("S9 合格の後に S11 で FAILED", self.errors(rep))

    def test_immutable_mismatch_refuses_the_whole_merge(self):
        def tamper(jw):
            claim = copy.deepcopy(self.w.r["clm_sr"])
            claim["text"] = "SR では効果が無かった。"
            util.atomic_write_json(jw._path("claim", claim["id"]), claim)
        job = self.make_research_job(extra=tamper)
        rc, rep = self.run_research([job])
        self.assertEqual(rc, 1)
        self.assertIn("不変のレコードが正本と食い違う", self.errors(rep))
        self.assert_nothing_merged()
        self.assertNotEqual(self.db.get(job)["state"], "DONE")

    def test_excluded_claim_used_by_the_draft_is_refused(self):
        job = self.make_research_job()
        rc, rep = self.run_research([job], "--exclude-claim", W.hid("clm", "fresh"))
        self.assertEqual(rc, 1)
        self.assertIn("--exclude-claim の claim を使っている", self.errors(rep))
        self.assert_nothing_merged()

    def test_excluded_unused_claim_is_not_merged(self):
        recs = self.research_records()
        extra_snp = self.snippet(self.sv_new, EXTRA_SNIPPET)
        recs.update(extra_snp=extra_snp, extra=self.claim("extra", extra_snp["id"], "薬剤X は一日一回のむ。"))
        job = self.make_research_job(records=recs)
        rc, rep = self.run_research([job], "--exclude-claim", recs["extra"]["id"])
        self.assertEqual(rc, 0, self.errors(rep))
        self.assertIsNone(self.store.get("claim", recs["extra"]["id"]))
        self.assertIsNotNone(self.store.get("claim", W.hid("clm", "fresh")))
        self.assertEqual(rep["jobs"][0]["research"]["excluded"], [recs["extra"]["id"]])

    def test_unknown_exclusion_is_an_error(self):
        job = self.make_research_job()
        rc, rep = self.run_research([job], "--exclude-claim", "clm_" + "0" * 16, dry_run=True)
        self.assertEqual(rc, 1)
        self.assertIn("どのジョブの差分にも無い", self.errors(rep))

    def test_exclude_claim_needs_with_research(self):
        job = self.make_research_job()
        rc = PR.main(["--data-dir", str(self.data), "--job", job, "--exclude-claim", W.hid("clm", "fresh"),
                      "--dry-run"], services=self.services())
        self.assertEqual(rc, 1)

    def test_all_jobs_or_nothing(self):
        good = self.make_research_job()

        def tamper(jw):
            claim = copy.deepcopy(self.w.r["clm_sr"])
            claim["text"] = "SR では効果が無かった。"
            util.atomic_write_json(jw._path("claim", claim["id"]), claim)
        bad = self.make_research_job(n=2, extra=tamper)
        rc, rep = self.run_research([good, bad])
        self.assertEqual(rc, 1)
        self.assertIsNone(rep["merged"])
        self.assert_nothing_merged()
        self.assertEqual(self.db.get(good)["state"], "BUILT")

    def test_snippet_not_in_its_source_is_refused(self):
        recs = self.research_records()
        bad = self.snippet(self.sv_new, "原文にない文。")
        recs["bad_snp"] = bad
        recs["fresh"]["evidence"] = [recs["snp"]["id"], bad["id"]]
        job = self.make_research_job(records=recs)
        rc, rep = self.run_research([job])
        self.assertEqual(rc, 1)
        self.assert_nothing_merged()

    def test_merge_check_violation_refuses_everything(self):
        # A record no article uses, which only the CKG merge's own checks see.
        recs = self.research_records()
        _src, orphan = self.new_source(sv_id=util.new_id("source_version", "orphan"))
        recs["orphan"] = dict(orphan, source_id=W.hid("src", "missing"))
        job = self.make_research_job(records=recs)
        rc, rep = self.run_research([job])
        self.assertEqual(rc, 1)
        self.assertGreater(rep["merge_check"]["violation_count"], 0)
        self.assertIn("全体を拒否", self.errors(rep))
        self.assert_nothing_merged()


if __name__ == "__main__":
    unittest.main()
