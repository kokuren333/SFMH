import copy
import tempfile
import unittest
from pathlib import Path

from harness import types, util
from harness.ckg import CKGStore, DiffWriter
from harness.models.budget import BudgetLedger
from harness.research import s1_classify, s2_plan
from tests.fixtures_research import data
from tests.fixtures_research import helpers as h


def seed_entities(data_dir: Path, specs):
    """Merge entities into the canonical CKG. specs: [(name_ja, entity_type, [(alias, type)])]."""
    store = CKGStore(Path(data_dir) / "ckg")
    seed_dir = Path(data_dir) / "seed" / util.new_id("job")
    writer = DiffWriter(seed_dir, now=data.NOW)
    ids = []
    for name, etype, aliases in specs:
        eid = util.new_id("entity")
        writer.add({"id": eid, "record_type": "entity", "schema_version": 1, "entity_type": etype,
                    "name_ja": name, "name_en": None, "codes": {}, "same_as_candidates": [],
                    "aliases": [{"text": a, "alias_type": t, "origin": {"job_id": None, "source_id": None},
                                 "added_at": data.NOW} for a, t in aliases]})
        ids.append(eid)
    store.merge(writer.dir, lambda sv: None)
    return store, ids


class S1Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def ctx(self, text, classify, *, type_=None, slug=None, store=None):
        runner = h.PromptRunner({"research_classify": [classify]})
        services = h.make_services(self.dir, models=runner)
        services.ckg = store
        ctx = h.FakeCtx(self.dir, util.new_id("job"),
                        {"text": text, "input_kind": "text", "type": type_, "slug": slug}, services)
        return ctx, runner

    def test_rule_decides_type_and_pico_resolves_to_entities(self):
        ctx, runner = self.ctx(data.CQ_TEXT, data.CQ_CLASSIFY)
        out = ctx.run("S1", s1_classify.run)
        self.assertEqual((out["type"], out["type_decided_by"]), ("cq", "rule"))
        self.assertFalse(out["type_low_confidence"])
        self.assertEqual(set(out["pico"]), {"population", "intervention", "comparator", "outcome"})
        for role, element in out["pico"].items():
            self.assertTrue(util.is_valid_id(element["entity_id"], "entity"), role)
        key = out["dedupe_key"]
        self.assertTrue(key.startswith("cq|"))
        for role in "PICO":
            self.assertIn(f"{role}={out['pico'][{'P': 'population', 'I': 'intervention', 'C': 'comparator', 'O': 'outcome'}[role]]['entity_id']}", key)
        self.assertEqual(out["slug"], "early-pd-levodopa-vs-agonist")
        self.assertTrue(util.is_valid_id(out["article_id"], "article"))
        self.assertTrue(out["drug_involved"])
        entities = h.records_in_diff(ctx.workspace, "entity")
        self.assertEqual(len(entities), 6)  # subject + related + 4 PICO
        # the classifier got the input only as delimited untrusted data
        self.assertIn("<<<UNTRUSTED_DATA_BEGIN>>>", runner.calls[0]["rendered"])
        self.assertEqual(runner.calls[0]["role"], "classify")

    def test_model_decides_ambiguous_type_and_records_low_confidence(self):
        classify = copy.deepcopy(data.CQ_CLASSIFY)
        classify["type_candidates"] = [{"type": "cq", "reason": "治療の質問"},
                                       {"type": "criteria", "reason": "診断にも触れる"}]
        ctx, _ = self.ctx("レボドパと診断について", classify)
        out = ctx.run("S1", s1_classify.run)
        self.assertEqual(out["type_decided_by"], "model")
        self.assertTrue(out["type_low_confidence"])
        self.assertEqual(set(out["type_candidates"]), {"cq", "criteria"})

    def test_input_type_wins(self):
        ctx, _ = self.ctx(data.CQ_TEXT, data.CQ_CLASSIFY, type_="cq", slug="given-slug")
        out = ctx.run("S1", s1_classify.run)
        self.assertEqual((out["type_decided_by"], out["slug"]), ("input", "given-slug"))

    def test_existing_entities_reused_ambiguous_ones_flagged(self):
        store, (pd, panic, levodopa) = seed_entities(self.dir, [
            ("パーキンソン病", "disease", [("PD", "abbr")]),
            ("パニック障害", "disease", [("PD", "abbr")]),
            ("レボドパ", "drug", [("levodopa", "en")]),
        ])
        classify = copy.deepcopy(data.CQ_CLASSIFY)
        classify["related"] = [{"name_ja": "PD", "name_en": None, "entity_type": "disease", "aliases": [],
                                "role": "mention"}]
        ctx, _ = self.ctx(data.CQ_TEXT, classify, store=store)
        out = ctx.run("S1", s1_classify.run)
        by_role = {e["role"]: e for e in out["entities"]}
        self.assertEqual(by_role["subject"]["entity_id"], pd)            # exact name among two PD hits
        self.assertEqual(out["pico"]["intervention"]["entity_id"], levodopa)
        mention = by_role["mention"]
        self.assertTrue(mention["created"])                             # unsure -> separate entity
        self.assertEqual(sorted(mention["same_as_candidates"]), sorted([pd, panic]))
        new = {e["id"]: e for e in h.records_in_diff(ctx.workspace, "entity")}
        self.assertEqual(sorted(new[mention["entity_id"]]["same_as_candidates"]), sorted([pd, panic]))
        # an alias learned from the classifier is appended to the existing entity (R-5-4)
        self.assertIn("L-dopa", [a["text"] for a in new[levodopa]["aliases"]])

    def test_dedupe_key_is_stable_for_same_resolved_entities(self):
        store, seeded = seed_entities(self.dir, [
            ("パーキンソン病", "disease", []), ("運動合併症", "concept", []),
            ("早期パーキンソン病", "disease", []), ("レボドパ", "drug", []),
            ("ドパミンアゴニスト", "drug", []), ("運動症状", "concept", [])])
        keys = []
        for _ in range(2):
            ctx, _ = self.ctx(data.CQ_TEXT, data.CQ_CLASSIFY, store=store)
            out = ctx.run("S1", s1_classify.run)
            keys.append(out["dedupe_key"])
            # no new entity: only alias updates of the seeded ones (R-5-4)
            self.assertLessEqual({e["id"] for e in h.records_in_diff(ctx.workspace, "entity")}, set(seeded))
        self.assertEqual(keys[0], keys[1])

    def test_rerun_reuses_memo(self):
        ctx, runner = self.ctx(data.CQ_TEXT, data.CQ_CLASSIFY)
        first = ctx.run("S1", s1_classify.run)
        second = ctx.run("S1", s1_classify.run)
        self.assertEqual(first, second)
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(len(h.records_in_diff(ctx.workspace, "entity")), 6)

    def test_slug_is_ascii(self):
        self.assertEqual(s1_classify.make_slug("パーキンソン", "Parkinson's Disease!"), "parkinson-s-disease")


class S2Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_plan_is_reordered_bounded_and_reserves_harm(self):
        services = h.cq_services(self.dir)
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": data.CQ_TEXT}, services)
        ctx.run("S1", s1_classify.run)
        out = ctx.run("S2", s2_plan.run)
        self.assertEqual(out["order"], [1, 2, 3, 4, 5])
        self.assertIn("reordered_to_ascending", out["plan_fixes"])
        self.assertTrue(any(f.startswith("dropped_steps_outside_type_order:6") for f in out["plan_fixes"]))
        self.assertTrue(s2_plan.check_order(out["steps"], types.load_type("cq")))
        queries = [q for s in out["steps"] for q in s["queries"]]
        self.assertNotIn("パーキンソン 体験談 ブログ", [q["query"] for q in queries])
        self.assertGreaterEqual(sum(q["purpose"] == "harm" for q in queries), 3)   # rule-added H3 search
        self.assertTrue(any(q["counter"] for q in queries))
        self.assertLessEqual(len(queries), h.CONFIG["budgets"]["cq"]["searches"][0])
        # R-6-16: the harm reservation is taken at S2
        # THIN_FIX (D-101): the limits are safety valves now (cq 70 / 280); the reservation keeps 30 %.
        state = BudgetLedger(self.dir, h.CONFIG).report(ctx.job_id)
        self.assertEqual(state["reserved"], {"search": 21, "fetch": 84})
        self.assertEqual(out["budget"]["search"]["efficacy_max"], 49)
        self.assertEqual([r["id"] for r in out["sufficiency_template"]], ["E1", "E2", "E3", "H1", "H2", "H3"])

    def test_bottom_up_plans_are_cut_down(self):
        flood = {"steps": [{"step": 2, "looking_for": "x", "queries": [
            {"query": f"fragment {i}", "purpose": "efficacy", "counter": False} for i in range(30)]}],
            "notes": ""}
        services = h.cq_services(self.dir, plan=flood)
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": data.CQ_TEXT}, services)
        ctx.run("S1", s1_classify.run)
        out = ctx.run("S2", s2_plan.run)
        step2 = next(s for s in out["steps"] if s["step"] == 2)
        # THIN_FIX (D-101): the per-step cap is a safety valve (6), still far below the flood of 30.
        self.assertLessEqual(sum(not q["counter"] for q in step2["queries"]),
                             types.load_type("cq")["research"]["max_queries_per_step"])
        self.assertEqual(types.load_type("cq")["research"]["max_queries_per_step"], 6)
        self.assertIn("truncated_step:2", out["plan_fixes"])
        # every step still has a top-down query (empty steps get a rule default)
        self.assertTrue(all(s["queries"] for s in out["steps"]))

    def test_criteria_plan_has_no_harm(self):
        services = h.cr_services(self.dir)
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": data.CR_TEXT}, services)
        s1 = ctx.run("S1", s1_classify.run)
        self.assertEqual(s1["type"], "criteria")
        self.assertIsNone(s1["pico"])
        out = ctx.run("S2", s2_plan.run)
        self.assertEqual(out["order"], [1, 2, 3, 4])
        self.assertFalse(out["harm_applicable"])
        self.assertTrue(all(q["purpose"] == "efficacy" for s in out["steps"] for q in s["queries"]))
        self.assertEqual({r["status"] for r in out["sufficiency_template"] if r["axis"] == "harm"},
                         {"not_applicable"})
        self.assertEqual(BudgetLedger(self.dir, h.CONFIG).report(ctx.job_id)["reserved"], {"search": 0, "fetch": 0})


if __name__ == "__main__":
    unittest.main()
