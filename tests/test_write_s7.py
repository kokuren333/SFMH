"""S7 stage tests (WP-M1-07): fake model runner, synthetic CKG, fake stage context. No network."""

import copy
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from harness import util
from harness.ckg import CKGView, DiffWriter, validate_record
from harness.errors import SchemaError
from harness.jobs import faults
from harness.services import ModelResult, Services
from harness.write import draft as DR
from harness.write import render as R
from harness.write import render_article, run_structure_checks, s7_write
from harness.write import structure_checks as SC
from tests.fixtures_write import world as W


class FakeCtx:
    """The parts of harness.jobs.executor.StageContext that S7 uses."""

    def __init__(self, workspace, services, outputs, generation=1, job_input=None):
        self.job_id = W.JOB
        self.stage = "S7"
        self.workspace = Path(workspace)
        self.services = services
        self.input = job_input or {"text": "薬剤X は脳卒中を減らすか"}
        self._outputs = outputs
        self.generation = generation
        self.checkpoints = []
        self._lock = threading.RLock()

    def outputs(self, stage):
        if stage not in self._outputs:
            raise KeyError(stage)
        return copy.deepcopy(self._outputs[stage])

    def memo(self, key, fn):
        path = self.workspace / "stages" / self.stage / "memo" / f"{key}.json"
        with self._lock:
            if path.exists():
                rec = util.read_json(path)
                if rec["generation"] == self.generation:
                    return rec["value"]
            value = fn()
            util.atomic_write_json(path, {"generation": self.generation, "value": value})
            return value

    def checkpoint(self, name):
        self.checkpoints.append(name)
        faults.maybe_fail(self.stage, name)


class Runner:
    """Thread-safe fake: answers by prompt name (and module id), records calls."""

    def __init__(self, top, modules, repair=None):
        self.top, self.modules, self.repair = top, modules, repair
        self.calls = []
        self.lock = threading.Lock()

    def call(self, role, prompt, *, input_text="", schema=None, job_id=None, stage=None,
             web_search=False, variables=None):
        with self.lock:
            self.calls.append({"role": role, "prompt": prompt, "input_text": input_text,
                               "variables": variables or {}})
        if prompt == "write_article":
            out = copy.deepcopy(self.top)
        elif prompt == "write_module":
            mid = variables["module_id"]
            out = copy.deepcopy(self.modules.get(mid) or {"title": variables["module_title"], "blocks": [
                {"type": "prose", "text": "この頁では関連する情報を表にまとめます。"}]})
        elif prompt == "write_repair":
            out = copy.deepcopy(self.repair)
        else:
            raise AssertionError(prompt)
        from harness.models.jsonschema_lite import validate
        validate(out, schema)
        return ModelResult(out, role, "fake-write", "fake", prompt_version=prompt + ".v1")

    def prompts(self):
        return [c["prompt"] for c in self.calls]


@mock.patch.object(R, "FIGURES_MODULE", "harness._no_such_figures_module")
class S7Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.w = W.cq_world(self.tmp)
        body = W.cq_body(self.w)
        self.top_out = {"top": body["top"], "technical_terms": body["technical_terms"]}
        self.modules = body["modules"]
        self.aid = W.hid("art", W.CQ_SLUG)
        self.s1 = {"type": "cq", "title": "薬剤X は脳卒中を減らすか", "slug": W.CQ_SLUG, "article_id": self.aid,
                   "dedupe_key": "cq:htn|drugx|placebo|stroke",
                   "entities": [{"entity_id": self.w.r["ent_htn"]["id"], "role": "subject"},
                                {"entity_id": self.w.r["ent_drugx"]["id"], "role": "primary"}]}
        self.outputs = {"S1": self.s1, "S5": W.cq_s5(),
                        "S6": {"missing": [], "undefined_terms": ["降圧薬"], "advice": []}}

    def tearDown(self):
        self._tmp.cleanup()

    def services(self, runner):
        return Services(config=W.config(), data_dir=self.tmp, models=runner, ckg=self.w.store,
                        extra={"type_defs": {"cq": W.type_def("cq")}})

    def ctx(self, runner, generation=1, outputs=None):
        return FakeCtx(self.w.job_dir, self.services(runner), outputs or self.outputs, generation)

    def records(self):
        writer = DiffWriter(self.w.job_dir)
        article = next(writer.iter("article"))
        draft = next(writer.iter("draft"))
        revisions = list(writer.iter("revision"))
        return article, draft, revisions

    def test_writes_draft_and_records_and_renders(self):
        runner = Runner(self.top_out, self.modules)
        ctx = self.ctx(runner)
        out = s7_write.run(ctx)
        self.assertEqual(out["mode"], "write")
        self.assertEqual(out["article_id"], self.aid)
        self.assertIn("mid", ctx.checkpoints)
        # One top call + one call per writer-owned module page (machine-only pages get none).
        prompts = runner.prompts()
        self.assertEqual(prompts.count("write_article"), 1)
        module_ids = sorted(c["variables"]["module_id"] for c in runner.calls if c["prompt"] == "write_module")
        self.assertEqual(module_ids, ["counter", "effect", "gl_compare", "harm", "japan", "pico", "trials"])
        self.assertTrue(all(c["role"] == "write" for c in runner.calls))
        # The writer sees the original snippet text and the S6 undefined terms.
        top_input = [c for c in runner.calls if c["prompt"] == "write_article"][0]["input_text"]
        self.assertIn("RR 0.80 (95% CI 0.70-0.91)", top_input)
        self.assertIn("降圧薬", top_input)

        body = DR.load(self.w.job_dir)
        self.assertEqual(DR.errors(body), [])
        self.assertIn("降圧薬", body["technical_terms"])
        self.assertEqual(body["top"]["cards"], [])
        self.assertEqual(set(body["conclusion_caveats"]), {"population", "japan_status", "version_year"})

        article, draft, revisions = self.records()
        for rec in (article, draft, *revisions):
            validate_record(rec)
        self.assertEqual(draft["id"], self.aid)
        self.assertEqual(draft["body"], body)
        self.assertEqual([r["trigger"] for r in revisions], ["new"])
        self.assertEqual(article["latest_revision"], revisions[0]["id"])
        self.assertEqual(article["pages"][0], "top")
        self.assertIn("unreached", article["pages"])
        self.assertEqual([c["n"] for c in article["citations"]], list(range(1, len(article["citations"]) + 1)))
        self.assertEqual(article["disclosure"]["d"]["unreached"], 1)
        self.assertEqual([r["module"] for r in article["disclosure"]["b"]["rejected_modules"]], ["certainty"])
        self.assertFalse(article["disclosure"]["e"]["items"][1]["passed"])

        view = CKGView(self.w.store, self.w.job_dir / "ckg_diff")
        rendered = render_article(article, draft, view, W.config(), type_def=W.type_def("cq"))
        results = run_structure_checks(article, draft, rendered, view, type_def=W.type_def("cq"))
        self.assertEqual(SC.failed(results), [])

    def test_resume_reuses_memoised_model_output(self):
        runner = Runner(self.top_out, self.modules)
        s7_write.run(self.ctx(runner))
        n = len(runner.calls)
        first = DR.load(self.w.job_dir)
        s7_write.run(self.ctx(runner))
        self.assertEqual(len(runner.calls), n)
        self.assertEqual(DR.load(self.w.job_dir), first)
        self.assertEqual(len(list(DiffWriter(self.w.job_dir).iter("revision"))), 1)

    def test_crash_at_mid_checkpoint_then_resume(self):
        runner = Runner(self.top_out, self.modules)
        ctx = self.ctx(runner)

        class Crash(BaseException):
            pass
        with mock.patch.object(faults, "maybe_fail", side_effect=Crash):
            with self.assertRaises(Crash):
                s7_write.run(ctx)
        self.assertEqual(runner.prompts(), ["write_article"])
        s7_write.run(self.ctx(runner))
        self.assertEqual(runner.prompts().count("write_article"), 1)  # top draft came from the memo

    def test_repair_rewrites_only_targeted_block(self):
        runner = Runner(self.top_out, self.modules)
        s7_write.run(self.ctx(runner))
        before = DR.load(self.w.job_dir)
        new_block = {"type": "prose", "text": "以下で効果と安全性を説明します。"}
        runner.repair = {"replacements": [
            {"page": "top", "slot": "summary", "block_index": 0, "blocks": [new_block]},
            {"page": "top", "slot": "conclusion", "block_index": None, "blocks": [new_block]},  # not targeted
        ]}
        repairs = [{"target": {"page": "top", "slot": "summary", "block_index": 0}, "check_id": "MC-4",
                    "instruction": "説明ブロックから数値を除く"}]
        # As in the executor, S9 is no longer "completed" after S9 -> S7, but its file remains.
        util.atomic_write_json(self.w.job_dir / "stages" / "S9" / "output.json",
                               {"passed": False, "repairs": repairs, "_goto": "S7", "_repair": True})
        runner.calls.clear()
        out = s7_write.run(self.ctx(runner, generation=2))
        self.assertEqual(out["mode"], "repair")
        self.assertEqual(runner.prompts(), ["write_repair"])
        after = DR.load(self.w.job_dir)
        self.assertEqual(after["top"]["summary"][0], new_block)
        self.assertEqual(after["top"]["summary"][1:], before["top"]["summary"][1:])
        self.assertEqual(after["top"]["conclusion"], before["top"]["conclusion"])
        self.assertEqual(after["modules"], before["modules"])
        self.assertEqual(len(after["meta"]["repairs_applied"]), 1)
        repair_input = runner.calls[0]["input_text"]
        self.assertIn("説明ブロックから数値を除く", repair_input)
        self.assertIn("top/summary", repair_input)
        # Running again with the same S9 output (crash after saving) reuses the repaired draft.
        runner.calls.clear()
        out = s7_write.run(self.ctx(runner, generation=3))
        self.assertEqual(out["mode"], "reuse")
        self.assertEqual(runner.calls, [])
        self.assertEqual(DR.load(self.w.job_dir), after)
        self.assertEqual(len(list(DiffWriter(self.w.job_dir).iter("revision"))), 1)

    def test_advice_is_applied_once(self):
        runner = Runner(self.top_out, self.modules)
        s7_write.run(self.ctx(runner))
        runner.repair = {"replacements": [{"page": "top", "slot": "caveats", "block_index": None, "blocks": [
            {"type": "claim", "text": "長期の効果はまだ分かっていません。", "claim_ids": [self.w.cid("unc")]}]}]}
        outputs = dict(self.outputs, S8={"advice": [{"target": {"page": "top", "slot": "caveats"},
                                                     "text": "留保をもう少し平易に"}]})
        runner.calls.clear()
        self.assertEqual(s7_write.run(self.ctx(runner, 2, outputs))["mode"], "repair")
        body = DR.load(self.w.job_dir)
        self.assertTrue(body["meta"]["advice_applied"])
        self.assertEqual(body["top"]["caveats"][0]["text"], "長期の効果はまだ分かっていません。")
        runner.calls.clear()
        self.assertEqual(s7_write.run(self.ctx(runner, 3, outputs))["mode"], "reuse")
        self.assertEqual(runner.calls, [])

    def test_runs_without_optional_previous_stages(self):
        runner = Runner(self.top_out, self.modules)
        out = s7_write.run(self.ctx(runner, outputs={"S1": self.s1}))
        self.assertEqual(out["mode"], "write")
        article, _draft, _revs = self.records()
        self.assertFalse(article["disclosure"]["c"]["searched"])
        self.assertTrue(all(i["passed"] is False for i in article["disclosure"]["e"]["items"]))

    def test_invalid_model_draft_raises_schema_error(self):
        bad = copy.deepcopy(self.top_out)
        bad["top"]["summary"].append({"type": "claim", "text": "出典なしの主張。"})  # no claim_ids
        runner = Runner(bad, self.modules)
        with self.assertRaises(SchemaError):
            s7_write.run(self.ctx(runner))

    def test_type_definition_file_fallback(self):
        td = s7_write.load_type_def("cq", Services(config={}, data_dir=self.tmp,
                                                   extra={"type_defs": {"cq": {"id": "cq", "x": 1}}}))
        self.assertEqual(td["x"], 1)


if __name__ == "__main__":
    unittest.main()


class ReuseEntitiesTests(unittest.TestCase):
    def test_reuse_entities_prefers_specific_primaries(self):
        from harness.write.s7_write import reuse_entities
        refs = [{"entity_id": "pd", "role": "subject"}, {"entity_id": "pd", "role": "primary"},
                {"entity_id": "dbs", "role": "primary"}, {"entity_id": "updrs", "role": "mention"}]
        self.assertEqual(reuse_entities(refs), {"dbs"})
        self.assertEqual(reuse_entities([{"entity_id": "pd", "role": "subject"},
                                         {"entity_id": "gl", "role": "mention"}]), {"pd"})


class RedoClearsStaleOutputsTests(unittest.TestCase):
    def test_redo_moves_outputs_aside(self):
        import tempfile
        from pathlib import Path
        from harness.jobs.db import JobDB
        with tempfile.TemporaryDirectory() as tmp:
            db = JobDB(tmp)
            jid = "job_" + "0" * 16
            db.create(jid, {"input_kind": "text", "text": "q", "type": "cq"}, type="cq", queue=True)
            out = db.workspace(jid) / "stages" / "S9" / "output.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text("{}", encoding="utf-8")
            with db.transaction() as conn:
                conn.execute("UPDATE jobs SET state='GATE_BLOCKED',owner=NULL WHERE id=?", (jid,))
            self.assertTrue(db.redo(jid, ["S7", "S8", "S9"]))
            self.assertFalse(out.exists())
            self.assertTrue(out.with_name("output.before_redo.json").exists())


class ReuseEntitiesCqTests(unittest.TestCase):
    def test_cq_uses_pico_and_never_the_broad_subject(self):
        from harness.write.s7_write import reuse_entities
        refs = [{"entity_id": "pd", "role": "subject"}, {"entity_id": "updrs", "role": "mention"}]
        pico = {"intervention": {"entity_id": "ex"}, "comparator": {"entity_id": "usual"}, "population": {"entity_id": "pd"}}
        self.assertEqual(reuse_entities(refs, pico, "cq"), {"ex", "usual"})
        self.assertEqual(reuse_entities(refs, None, "cq"), set())
        self.assertEqual(reuse_entities(refs, None, "disease"), {"pd"})
