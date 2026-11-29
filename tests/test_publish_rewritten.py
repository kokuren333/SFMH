"""tools/publish_rewritten.py (WS-9): publishing a rewritten draft of a published article.

Synthetic world (tests/fixtures_gate): the canonical CKG holds a published cq
article; a rewrite job (BUILT or GATE_BLOCKED) holds a rewritten draft.json and
its own CKG diff. Models are fakes; nothing leaves the temporary directory.
"""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from harness import util
from harness.ckg.diff import DiffWriter
from harness.ckg.store import CKGView
from harness.jobs import JobDB
from harness.models.fake import FakeModelRunner
from harness.services import Services
from harness.write import draft as DR
from harness.write.s7_write import claim_usage
from tests.fixtures_gate import world as W
from tools import publish_rewritten as PR

CLEAN = {"defects": [], "advice": []}


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data = Path(self._tmp.name) / "data"
        seed = Path(self._tmp.name) / "seed"
        self.w = W.World(self.data, seed)
        c = self.w.cid
        self.config = W.config()
        article, body = self.w.assemble()
        self.w.save_article(article, body)
        # Added after the article is assembled (so not on its machine pages): a candidate
        # claim the article does not use, an out-of-pool claim (only on the outcome entity,
        # not in the job's diff) and a claim whose value is not in its snippet.
        self.w.claim("spare", "background", ["s1"], [("drugx", "subject")], text="試験をまとめた解析がある。",
                     jurisdiction="INTL")
        self.w.claim("outside", "background", ["s1"], [("stroke", "subject")], text="脳卒中の別の話。",
                     jurisdiction="INTL")
        self.w.claim("badnum", "key_number", ["k1"], [("drugx", "subject")], text="別の相対リスク。",
                     jurisdiction="INTL",
                     numeric={"measure": "RR", "value": 0.55, "ci_low": None, "ci_high": None, "ci_level": None,
                              "unit": None, "follow_up": None, "population": None, "arms": []},
                     misread=dict(W.MISREAD), japan_applicability={"value": "unverified", "basis_claim_ids": []})
        self.store = self.w.store
        self.store.merge(seed / "ckg_diff", self.w.cache.get_text)
        self.article_id = article["id"]
        self.old_revision = article["latest_revision"]
        self.db = JobDB(self.data)
        self.rewritten = copy.deepcopy(body)
        self.rewritten["top"]["summary"][0]["text"] = "薬剤X の効果と害を順に見ていきます。"
        self.rewritten["meta"] = {"excluded_claim_ids": [], "advice_applied": True, "repairs_applied": []}
        self.job_claim_keys = [k for k in self.w.r if k.startswith("clm_") and k != "clm_outside"]
        self.c = c

    # -- fixtures -------------------------------------------------------------
    def make_job(self, *, state="BUILT", body=None, n=1):
        job_id = util.new_id("job", f"rewrite-{n}")
        self.db.create(job_id, {"text": W.TITLE}, queue=True)
        ws = self.db.workspace(job_id)
        body = copy.deepcopy(body if body is not None else self.rewritten)
        jw = DiffWriter(ws, base=self.store)
        for k in self.job_claim_keys:
            jw.add(self.w.r[k])
        canonical = self.store.get("article", self.article_id)
        with tempfile.TemporaryDirectory() as empty:
            view = CKGView(self.store, empty)
            mc = PR.machine_claims(canonical)
            usage, cites, pinned = claim_usage(copy.deepcopy(body), canonical["pages"], mc, view)
        rev = util.new_id("revision", job_id)
        article = dict(canonical, claim_usage=usage, citations=cites, pinned_source_versions=pinned,
                       latest_revision=rev)
        jw.add(article)
        jw.add(DR.to_record(self.article_id, body))
        jw.add({"id": rev, "record_type": "revision", "schema_version": 1, "article_id": self.article_id,
                "version": 1, "date": W.NOW, "trigger": "new", "summary": "新規作成",
                "changed_claim_ids": [], "correction_outcome": None})
        util.atomic_write_json(DR.draft_path(ws), body)
        for stage, out in (("S1", self.w.s1()), ("S5", W.s5_table()), ("S7", {"article_id": self.article_id})):
            util.atomic_write_json(ws / "stages" / stage / "output.json", out)
        owner = "test-owner"
        self.assertIsNotNone(self.db.claim(owner, job_id=job_id))
        with self.db.transaction() as conn:
            self.db._transition(conn, job_id, "RUNNING", state, owner=owner)
            conn.execute("UPDATE jobs SET owner=NULL WHERE id=?", (job_id,))
            for s in ("S11", "S12"):
                conn.execute("INSERT INTO stage_runs(job_id,stage,status) VALUES(?,?,'PENDING')", (job_id, s))
        return job_id

    def services(self, reviews=()):
        self.models = FakeModelRunner({"review_write": list(reviews)})
        return Services(self.config, self.data, models=self.models, biblio=self.w.biblio,
                        cache=self.w.cache, ckg=self.store)

    def run_tool(self, jobs, *, edits=None, review=False, dry_run=False, reviews=()):
        argv = ["--data-dir", str(self.data)]
        for j in jobs:
            argv += ["--job", j]
        if edits is not None:
            path = Path(self._tmp.name) / "edits.json"
            util.atomic_write_json(path, edits)
            argv += ["--edits", str(path)]
        if review:
            argv.append("--review")
        if dry_run:
            argv.append("--dry-run")
        report = Path(self._tmp.name) / "report.json"
        argv += ["--report", str(report)]
        rc = PR.main(argv, services=self.services(reviews or ([CLEAN] if review else [])))
        return rc, util.read_json(report)

    def spec(self, job_id, *edits):
        return {W.SLUG: {"job_id": job_id, "edits": list(edits)}}

    def insert(self, claim_key="spare", **kw):
        e = {"op": "insert", "page": "top", "slot": "caveats", "after_index": 0,
             "block": {"type": "claim", "text": "複数の試験をまとめた解析もあります。",
                       "claim_ids": [self.c(claim_key)]}, "why": "落ちた事実の補い"}
        e.update(kw)
        return e

    def canonical_revision(self):
        return self.store.get("article", self.article_id)["latest_revision"]

    def errors(self, rep):
        return " / ".join(rep["jobs"][0]["errors"] + rep["jobs"][0]["refusals"] + rep["errors"])


class PreconditionTests(Base):
    def test_unedited_built_job_passes_the_dry_run_without_model_calls(self):
        job = self.make_job()
        rc, rep = self.run_tool([job], dry_run=True)
        self.assertEqual(rc, 0, self.errors(rep))
        j = rep["jobs"][0]
        self.assertTrue(j["gate"]["passed"])
        self.assertTrue(j["gate"]["build"]["ok"])
        self.assertEqual(j["gate"]["s9"]["returns"], j["gate"]["s9"]["repair_limit"])
        self.assertEqual(self.models.calls, [])
        self.assertEqual(self.canonical_revision(), self.old_revision)
        self.assertEqual(self.db.get(job)["state"], "BUILT")

    def test_publish_pending_refuses_everything(self):
        job = self.make_job()
        util.atomic_write_json(self.data / "site_build" / "publish_pending.json", {"jobs": []})
        rc = PR.main(["--data-dir", str(self.data), "--job", job], services=self.services())
        self.assertEqual(rc, 2)
        self.assertEqual(self.canonical_revision(), self.old_revision)
        self.assertEqual(self.db.get(job)["state"], "BUILT")

    def test_wrong_state_and_missing_draft_are_refused(self):
        job = self.make_job(state="GATE_BLOCKED")
        self.db.redo(job, ["S7", "S8", "S9", "S10", "S11", "S12"])  # QUEUED
        _rc, rep = self.run_tool([job], dry_run=True)
        self.assertIn("状態が QUEUED", self.errors(rep))
        job2 = self.make_job(n=2)
        DR.draft_path(self.db.workspace(job2)).unlink()
        _rc, rep = self.run_tool([job2], dry_run=True)
        self.assertIn("draft.json が無い", self.errors(rep))

    def test_claim_missing_from_the_canonical_ckg_is_refused(self):
        body = copy.deepcopy(self.rewritten)
        body["top"]["caveats"][0]["claim_ids"].append("clm_" + "f" * 16)
        job = self.make_job(body=body)
        _rc, rep = self.run_tool([job], dry_run=True)
        self.assertIn("正本の CKG に active で無い", self.errors(rep))

    def test_job_ckg_diff_is_not_merged(self):
        job = self.make_job()
        # A claim only in the job's diff: the tool never reads it into the canonical CKG.
        extra = dict(self.w.r["clm_spare"], id="clm_" + "e" * 16)
        DiffWriter(self.db.workspace(job)).add(extra)
        rc, rep = self.run_tool([job])
        self.assertEqual(rc, 0, self.errors(rep))
        self.assertIsNone(self.store.get("claim", extra["id"]))


class SpecTests(Base):
    def test_insert_of_a_candidate_claim_is_accepted(self):
        job = self.make_job()
        rc, rep = self.run_tool([job], edits=self.spec(job, self.insert()), dry_run=True, review=True)
        self.assertEqual(rc, 0, self.errors(rep))
        self.assertEqual(rep["jobs"][0]["edits"][0]["claims"], [self.c("spare")])
        self.assertEqual(rep["jobs"][0]["new_failures_vs_unedited"], [])

    def test_delete_or_unknown_op_is_refused(self):
        job = self.make_job()
        _rc, rep = self.run_tool([job], edits=self.spec(job, {"op": "delete", "page": "top", "slot": "caveats",
                                                              "block_index": 0, "block": {}, "why": "x"}),
                                 dry_run=True)
        self.assertIn("削除はしない", self.errors(rep))

    def test_replace_with_wrong_old_text_is_refused(self):
        job = self.make_job()
        old = self.rewritten["top"]["caveats"][0]
        e = {"op": "replace", "page": "top", "slot": "caveats", "block_index": 0, "old_text": old["text"] + "。",
             "block": dict(old, text="長期の効果はまだ分かっていません。"), "why": "x"}
        _rc, rep = self.run_tool([job], edits=self.spec(job, e), dry_run=True)
        self.assertIn("old_text が今のブロックの text と一致しない", self.errors(rep))

    def test_replace_that_drops_a_claim_is_refused(self):
        job = self.make_job()
        old = self.rewritten["top"]["caveats"][0]
        e = {"op": "replace", "page": "top", "slot": "caveats", "block_index": 0, "old_text": old["text"],
             "block": {"type": "claim", "text": "解析がある。", "claim_ids": [self.c("spare")]}, "why": "x"}
        _rc, rep = self.run_tool([job], edits=self.spec(job, e), dry_run=True)
        self.assertIn("元の claim が消える", self.errors(rep))

    def test_replace_that_keeps_and_adds_claims_is_accepted(self):
        job = self.make_job()
        old = self.rewritten["top"]["caveats"][0]
        e = {"op": "replace", "page": "top", "slot": "caveats", "block_index": 0, "old_text": old["text"],
             "block": {"type": "claim", "text": "長期の効果は分かっておらず、試験をまとめた解析もあります。",
                       "claim_ids": [self.c("unc"), self.c("spare")]}, "why": "x"}
        rc, rep = self.run_tool([job], edits=self.spec(job, e), dry_run=True, review=True)
        self.assertEqual(rc, 0, self.errors(rep))

    def test_claim_outside_the_candidate_pool_is_refused(self):
        job = self.make_job()
        _rc, rep = self.run_tool([job], edits=self.spec(job, self.insert("outside")), dry_run=True)
        self.assertIn("候補（S7 の candidate_claims）に無い", self.errors(rep))

    def test_excluded_claim_is_refused(self):
        body = copy.deepcopy(self.rewritten)
        body["meta"]["excluded_claim_ids"] = [self.c("spare")]
        job = self.make_job(body=body)
        _rc, rep = self.run_tool([job], edits=self.spec(job, self.insert()), dry_run=True)
        self.assertIn("excluded_claim_ids にある", self.errors(rep))

    def test_mc2_failure_of_an_edited_claim_is_refused(self):
        job = self.make_job()
        e = self.insert("badnum")
        e["block"]["text"] = "別の解析では相対リスク {{num:%s:numeric.value}} でした。" % self.c("badnum")
        _rc, rep = self.run_tool([job], edits=self.spec(job, e), dry_run=True)
        self.assertIn("MC-2", self.errors(rep))

    def test_schema_violation_and_out_of_range_index_are_refused(self):
        job = self.make_job()
        bad = self.insert()
        bad["block"]["type"] = "poem"
        _rc, rep = self.run_tool([job], edits=self.spec(job, bad), dry_run=True)
        self.assertIn("スキーマ", self.errors(rep))
        _rc, rep = self.run_tool([job], edits=self.spec(job, self.insert(after_index=9)), dry_run=True)
        self.assertIn("範囲外", self.errors(rep))

    def test_indexes_refer_to_the_draft_before_the_spec(self):
        job = self.make_job()
        summary = self.rewritten["top"]["summary"]
        first = self.insert(slot="summary", after_index=-1)
        second = self.insert(slot="summary", after_index=1)
        second["block"] = dict(second["block"], text="解析もあります（二つ目）。")
        repl = {"op": "replace", "page": "top", "slot": "summary", "block_index": 1,
                "old_text": summary[1]["text"], "block": dict(summary[1], text=summary[1]["text"] + "（追記）"),
                "why": "x"}
        with tempfile.TemporaryDirectory() as empty:
            jobrec = PR.load_job(self.db, self.store, self.data, job)
            body, _r, errors, index_map = PR.apply_edits(jobrec, [second, repl, first], CKGView(self.store, empty))
        self.assertEqual(errors, [])
        texts = [b["text"] for b in body["top"]["summary"]]
        self.assertEqual(texts[0], first["block"]["text"])
        self.assertEqual(texts[1], summary[0]["text"])
        self.assertEqual(texts[2], summary[1]["text"] + "（追記）")
        self.assertEqual(texts[3], second["block"]["text"])
        self.assertEqual(texts[4:], [b["text"] for b in summary[2:]])
        self.assertEqual(index_map[("top", "summary")], {0: 1, 1: 2, 2: 4, 3: 5})
        self.assertEqual(PR.remap("[MC-4] top/summary[2] 何か", index_map), "[MC-4] top/summary[4] 何か")

    def test_new_failure_caused_by_an_edit_is_refused(self):
        job = self.make_job()
        e = self.insert()
        e["block"] = {"type": "claim", "text": "相対リスクは 0.8 でした。", "claim_ids": [self.c("spare")]}
        _rc, rep = self.run_tool([job], edits=self.spec(job, e), dry_run=True, review=True)
        self.assertTrue(rep["jobs"][0]["errors"])
        self.assertEqual(self.canonical_revision(), self.old_revision)


class GateTests(Base):
    def test_gate_failure_is_not_merged(self):
        body = copy.deepcopy(self.rewritten)
        body["top"]["summary"][2]["claim_ids"] = [self.c("harm")]  # contraindication dropped from the top
        body["top"]["summary"][2]["text"] = "重大な副作用として血管浮腫があります。"
        job = self.make_job(body=body)
        rc, rep = self.run_tool([job])
        self.assertEqual(rc, 1)
        self.assertIn("ゲート不合格", self.errors(rep))
        self.assertTrue(rep["jobs"][0]["gate"]["blocking_failures"])
        self.assertIsNone(rep["merged"])
        self.assertEqual(self.canonical_revision(), self.old_revision)
        self.assertEqual(self.db.get(job)["state"], "BUILT")

    def test_edits_need_review(self):
        job = self.make_job()
        rc, rep = self.run_tool([job], edits=self.spec(job, self.insert()))
        self.assertEqual(rc, 1)
        self.assertIn("--review が要る", self.errors(rep))
        self.assertEqual(self.canonical_revision(), self.old_revision)

    def test_gate_blocked_job_needs_review(self):
        job = self.make_job(state="GATE_BLOCKED")
        rc, rep = self.run_tool([job])
        self.assertEqual(rc, 1)
        self.assertTrue(rep["jobs"][0]["gate"]["passed"])
        self.assertIn("GATE_BLOCKED のジョブなので --review が要る", self.errors(rep))
        self.assertEqual(self.db.get(job)["state"], "GATE_BLOCKED")

    def test_review_number_defect_that_the_machine_cannot_clear_blocks(self):
        # D-69: the defect names a claim the target block does not cite (unidentified).
        # (Before D-69 this test named concl, a claim without a number field; that case
        # is now residual: test_review_number_defect_on_a_claim_without_number_field_is_residual.)
        job = self.make_job(state="GATE_BLOCKED")
        review = {"defects": [{"block_ref": "B0", "kind": "number", "claim_ids": [self.c("unc")],
                               "description": "値の相違: 数字を書いていない"}], "advice": []}
        rc, rep = self.run_tool([job], review=True, reviews=[review])
        self.assertEqual(rc, 1)
        s9 = rep["jobs"][0]["gate"]["s9"]
        self.assertFalse(s9["passed"])
        self.assertIn("特定できない", s9["block_reason"])
        self.assertEqual(self.models.calls[0]["stage"], "S8")
        self.assertEqual(self.models.calls[0]["prompt"], "review_write")
        self.assertEqual(self.canonical_revision(), self.old_revision)

    def test_review_number_defect_on_a_claim_without_number_field_is_residual(self):
        # D-69 (article C's case): concl has no numeric payload and no number reference.
        job = self.make_job(state="GATE_BLOCKED")
        review = {"defects": [{"block_ref": "B0", "kind": "number", "claim_ids": [self.c("concl")],
                               "description": "値の相違: 数字を書いていない"}], "advice": []}
        rc, rep = self.run_tool([job], review=True, dry_run=True, reviews=[review])
        self.assertEqual(rc, 0, self.errors(rep))
        s9 = rep["jobs"][0]["gate"]["s9"]
        self.assertTrue(s9["passed"])
        [res] = s9["residual_review_defects"]
        self.assertEqual(res["number_check"]["status"], "no_numeric")
        self.assertEqual(res["number_check"]["claim_ids"], [self.c("concl")])
        self.assertEqual(self.canonical_revision(), self.old_revision)

    def test_review_defects_other_than_numbers_are_residual(self):
        job = self.make_job()
        review = {"defects": [{"block_ref": "B1", "kind": "mismatch", "claim_ids": [],
                               "description": "言い過ぎ"},
                              {"block_ref": "B0", "kind": "number", "claim_ids": [self.c("kn1")],
                               "description": "表現の曖昧さ"}], "advice": []}
        rc, rep = self.run_tool([job], review=True, dry_run=True, reviews=[review])
        self.assertEqual(rc, 0, self.errors(rep))
        residual = rep["jobs"][0]["gate"]["s9"]["residual_review_defects"]
        self.assertEqual(len(residual), 2)
        self.assertEqual(residual[1]["number_check"]["status"], "verified")

    def test_review_result_is_reused_for_the_same_draft(self):
        job = self.make_job()
        rc, _rep = self.run_tool([job], review=True, dry_run=True)
        self.assertEqual(rc, 0)
        rc, rep = self.run_tool([job], review=True, dry_run=True, reviews=[CLEAN])
        self.assertEqual(rc, 0)
        self.assertTrue(rep["jobs"][0]["gate"]["review"]["cached"])
        self.assertEqual(self.models.calls, [])


class MergeTests(Base):
    def test_merge_records_and_job_closing_for_a_built_job(self):
        job = self.make_job()
        rc, rep = self.run_tool([job])
        self.assertEqual(rc, 0, self.errors(rep))
        self.assertTrue(rep["merged"])
        art = self.store.get("article", self.article_id)
        draft = self.store.get("draft", self.article_id)
        rev = self.store.get("revision", art["latest_revision"])
        self.assertEqual(draft["body"], self.rewritten)
        self.assertEqual((rev["version"], rev["trigger"], rev["article_id"]), (2, "template", self.article_id))
        self.assertEqual(rev["summary"], PR.SUMMARY)
        self.assertEqual(art["updated_at"], rev["date"])
        with tempfile.TemporaryDirectory() as empty:
            usage = claim_usage(copy.deepcopy(self.rewritten), art["pages"], PR.machine_claims(art),
                                CKGView(self.store, empty))
        self.assertEqual((art["claim_usage"], art["citations"], art["pinned_source_versions"]), usage)
        self.assertIsNotNone(self.store.get("revision", self.old_revision))  # history kept
        # job closed through the job DB: DONE, S11 marker + S12 report completed, event recorded
        row = self.db.get(job)
        self.assertEqual(row["state"], "DONE")
        stages = self.db.stages(job)
        self.assertEqual((stages["S11"]["status"], stages["S12"]["status"]), ("COMPLETED", "COMPLETED"))
        out = util.read_json(self.db.workspace(job) / "stages" / "S11" / "output.json")
        self.assertEqual(out["published_by"], PR.TOOL)
        self.assertEqual(out["merge_id"], rep["merged"])
        kinds = [e["kind"] for e in self.db.events(job)]
        self.assertIn(PR.EVENT, kinds)
        ev = [e for e in self.db.events(job) if e["kind"] == PR.EVENT][0]
        self.assertEqual(json.loads(ev["data"])["version"], 2)
        self.assertTrue(rep["jobs"][0]["job_closed"]["closed"])
        # no worker can take it to S11 any more
        self.assertIsNone(self.db.claim("someone"))

    def test_merge_with_edits_and_review_for_a_gate_blocked_job(self):
        job = self.make_job(state="GATE_BLOCKED")
        rc, rep = self.run_tool([job], edits=self.spec(job, self.insert()), review=True)
        self.assertEqual(rc, 0, self.errors(rep))
        art = self.store.get("article", self.article_id)
        rev = self.store.get("revision", art["latest_revision"])
        self.assertEqual(rev["summary"], PR.SUMMARY_EDITS)
        body = self.store.get("draft", self.article_id)["body"]
        self.assertEqual(body["top"]["caveats"][1]["claim_ids"], [self.c("spare")])
        self.assertIn(self.c("spare"), {u["claim_id"] for u in art["claim_usage"]})
        self.assertIn(self.c("spare"), rev["changed_claim_ids"])
        # final body written back to the job's draft.json, previous one kept
        ws = self.db.workspace(job)
        self.assertEqual(util.read_json(DR.draft_path(ws)), body)
        backup = ws / rep["jobs"][0]["draft_backup"]
        self.assertEqual(util.read_json(backup), self.rewritten)
        row = self.db.get(job)
        self.assertEqual(row["state"], "DONE")
        kinds = [e["kind"] for e in self.db.events(job)]
        self.assertIn("redo", kinds)
        self.assertIn(PR.EVENT, kinds)

    def test_nothing_is_merged_when_one_job_fails(self):
        good = self.make_job()
        bad = self.make_job(state="GATE_BLOCKED", n=2)
        rc, rep = self.run_tool([good, bad])
        self.assertEqual(rc, 1)
        self.assertIsNone(rep["merged"])
        self.assertEqual(self.canonical_revision(), self.old_revision)
        self.assertEqual(self.db.get(good)["state"], "BUILT")

    def test_spec_for_a_job_not_given_is_an_error(self):
        job = self.make_job()
        rc, rep = self.run_tool([job], edits={W.SLUG: {"job_id": "job_" + "0" * 16, "edits": []}})
        self.assertEqual(rc, 1)
        self.assertIn("--job に無い", self.errors(rep))
        self.assertEqual(self.canonical_revision(), self.old_revision)


if __name__ == "__main__":
    unittest.main()
