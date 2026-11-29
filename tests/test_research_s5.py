import tempfile
import unittest
from pathlib import Path

from harness import util
from harness.models.budget import BudgetLedger
from harness.research import s1_classify, s2_plan, s3_collect, s5_sufficiency
from tests.fixtures_research import data
from tests.fixtures_research import helpers as h

H3_PASS = {"items": [{"id": "H3", "passed": True, "reason": "SR の有害事象表を確認"}]}
H3_FAIL = {"items": [{"id": "H3", "passed": False, "reason": "SR に有害事象の記載が見当たらない"}]}
RECENT = "2020-06-01T12:00:00+09:00"   # JP guideline (2018) is not yet "old"


class S5Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def cq_until_s4(self, services, **s4):
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": data.CQ_TEXT}, services)
        for stage, fn in (("S1", s1_classify.run), ("S2", s2_plan.run), ("S3", s3_collect.run)):
            ctx.run(stage, fn)
        ctx.run("S4", lambda c: h.fake_s4_cq(c, **s4))
        return ctx


class CqSufficiencyTests(S5Base):
    def test_full_table_passes_without_return(self):
        # D-92: H1 wants the insert's contraindication and severe harm of the drug (as MC-16)
        ctx = self.cq_until_s4(h.cq_services(self.dir, sufficiency=[H3_PASS], now=RECENT), with_label_contra=True)
        out = ctx.run("S5", s5_sufficiency.run)
        table = {r["id"]: r for r in out["table"]}
        self.assertEqual(list(table), ["E1", "E2", "E3", "H1", "H2", "H3"])
        self.assertTrue(all(r["status"] == "pass" for r in table.values()), table)
        self.assertEqual(table["H3"]["decided_by"], "model")
        self.assertEqual({r["decided_by"] for r in out["table"] if r["id"] != "H3"}, {"rule"})
        self.assertTrue(table["E3"]["evidence_claim_ids"])
        self.assertTrue(table["H2"]["evidence_source_ids"])
        self.assertNotIn("_goto", out)
        self.assertIsNone(out["harm_shortfall_note"])
        self.assertEqual(out["counter_evidence"], {"searched": True, "found": False})
        self.assertEqual(out["unreached_count"], 1)
        # the model only saw the undecided item
        call = next(c for c in ctx.services.models.calls if c["prompt"] == "research_sufficiency")
        self.assertEqual(call["variables"]["items"], "H3")

    def test_named_shortfall_returns_to_s3_which_searches_only_that(self):
        services = h.cq_services(self.dir, sufficiency=[H3_PASS] * 4, now=RECENT)
        ctx = self.cq_until_s4(services, with_jp=False)          # no Japanese position claim
        out = ctx.run("S5", s5_sufficiency.run)
        self.assertEqual(out["_goto"], "S3")
        self.assertIn("E2", out["_reason"])
        e2 = next(r for r in out["table"] if r["id"] == "E2")
        self.assertEqual(e2["status"], "fail")
        self.assertTrue(e2["shortfall"])
        named = [s for s in out["shortfalls"] if s["item"] == "E2"]
        self.assertEqual(len(named), 1)
        self.assertEqual(named[0]["step"], 1)
        before_search = len(services.searcher.calls)
        before_fetch = {c["url"] for c in services.fetcher.calls}
        s3 = ctx.run("S3", s3_collect.run)                       # the return
        self.assertEqual(s3["mode"], "return")
        self.assertEqual(s3["round"], 1)
        new = [c["query"] for c in services.searcher.calls[before_search:]]
        self.assertEqual(new, [s["query"] for s in out["shortfalls"]])
        # earlier collection is carried over and nothing is fetched again
        self.assertEqual(len(s3["collected"]), 5)
        later = [c["url"] for c in services.fetcher.calls if c["url"] in before_fetch]
        self.assertEqual(len(later), len(before_fetch))
        self.assertEqual(s3["shortfalls_addressed"][0]["item"], "E2")
        # THIN_FIX (D-101): the next S5 does not ask the same query again; it names the item's
        # alternatives in order (one per round), and research on E2 ends when they ran out.
        asked = [named[0]["query"]]
        for round_no in (1, 2, 3):
            ctx.run("S4", lambda c: h.fake_s4_cq(c, with_jp=False))
            again = ctx.run("S5", s5_sufficiency.run)
            self.assertEqual(again["s3_round"], round_no)
            e2_named = [s for s in again["shortfalls"] if s["item"] == "E2"]
            if round_no < 3:
                self.assertEqual(again["_goto"], "S3")
                self.assertEqual(len(e2_named), 1)
                self.assertNotIn(e2_named[0]["query"], asked)
                asked.append(e2_named[0]["query"])
                ctx.run("S3", s3_collect.run)
            else:
                self.assertNotIn("_goto", again)
                self.assertEqual(again["research_end"], "exhausted")
                row = next(r for r in again["table"] if r["id"] == "E2")
                self.assertEqual(row["status"], "fail")
                self.assertEqual([r["query"] for r in row["search_record"] if r["query"] in asked], asked)
                self.assertIn("問いが尽きた", row["note"])
        self.assertEqual(len(asked), 3)                            # query + 2 alt_queries

    def test_old_guideline_is_a_named_deepening_reason(self):
        ctx = self.cq_until_s4(h.cq_services(self.dir, sufficiency=[H3_PASS]))   # today = 2026
        out = ctx.run("S5", s5_sufficiency.run)
        self.assertEqual(out["_goto"], "S3")
        self.assertEqual([s["item"] for s in out["shortfalls"]], ["guideline_old"])
        self.assertEqual(out["shortfalls"][0]["step"], 4)

    def test_harm_shortfalls_are_kept_for_writing_and_gate(self):
        services = h.cq_services(self.dir, sufficiency=[H3_FAIL], now=RECENT)
        services.fetcher.results.pop(data.U_SAFETY)
        services.searcher.hits[data.Q5B] = []
        ctx = self.cq_until_s4(services, with_label_harm=False)
        out = ctx.run("S5", s5_sufficiency.run)
        table = {r["id"]: r for r in out["table"]}
        self.assertEqual(table["H1"]["status"], "fail")         # label fetched but no harm claim
        self.assertEqual(table["H2"]["status"], "fail")
        self.assertEqual(table["H3"]["status"], "fail")
        self.assertFalse(out["harm_passed"])
        self.assertIn("害の情報は不足", out["harm_shortfall_note"])
        for item in ("H1", "H2", "H3"):
            self.assertIn(item, out["harm_shortfall_note"])
        # H2's query was already searched in the plan, H1 is an extraction gap, H3 was judged:
        # nothing new to search, so no return; the gaps go to writing and the gate (R-6-13).
        self.assertNotIn("_goto", out)
        self.assertEqual(out["shortfalls"], [])

    def test_no_return_when_budget_cannot_cover_the_shortfall(self):
        services = h.cq_services(self.dir, sufficiency=[H3_PASS], now=RECENT)
        ctx = self.cq_until_s4(services, with_jp=False)
        ledger = BudgetLedger(self.dir, h.CONFIG)
        while True:                                       # efficacy side used up
            try:
                ledger.consume(ctx.job_id, "search", "efficacy")
            except Exception:
                break
        out = ctx.run("S5", s5_sufficiency.run)
        self.assertEqual(out["shortfalls"], [])
        self.assertEqual([s["item"] for s in out["shortfalls_unaffordable"]], ["E2"])
        self.assertNotIn("_goto", out)

    def test_return_limit_respected(self):
        services = h.cq_services(self.dir, sufficiency=[H3_PASS], now=RECENT)
        ctx = self.cq_until_s4(services, with_jp=False)
        s3 = util.read_json(ctx.workspace / "stages/S3/output.json")
        s3["round"] = h.CONFIG["research"]["max_s5_s3_returns"]
        util.atomic_write_json(ctx.workspace / "stages/S3/output.json", s3)
        out = ctx.run("S5", s5_sufficiency.run)
        self.assertTrue(out["shortfalls"])
        self.assertEqual(out["returns_left"], 0)
        self.assertNotIn("_goto", out)


class CriteriaSufficiencyTests(S5Base):
    def run_criteria(self, services, **s4):
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": data.CR_TEXT}, services)
        for stage, fn in (("S1", s1_classify.run), ("S2", s2_plan.run), ("S3", s3_collect.run)):
            ctx.run(stage, fn)
        ctx.run("S4", lambda c: h.fake_s4_criteria(c, **s4))
        return ctx, ctx.run("S5", s5_sufficiency.run)

    def test_criteria_table(self):
        ctx, out = self.run_criteria(h.cr_services(self.dir, now=RECENT))
        table = {r["id"]: r for r in out["table"]}
        self.assertEqual(list(table), ["C1", "C2", "C3", "C4", "C5", "C9", "H1", "H2", "H3"])
        self.assertEqual([table[c]["status"] for c in ("C1", "C2", "C3", "C4", "C5")], ["pass"] * 5)
        self.assertEqual({table[x]["status"] for x in ("H1", "H2", "H3")}, {"not_applicable"})
        self.assertTrue(out["harm_not_applicable"])
        self.assertIsNone(out["harm_shortfall_note"])
        self.assertIn("日本の資料には記載なし", table["C2"]["note"])
        # THIN_FIX (D-103): the international item and the original rest on the same paper, so the
        # floor (4 conditions, a source each) is short and names a search for each sharing line.
        self.assertEqual(table["C9"]["status"], "fail")
        self.assertIn("同じ出典で兼ねている条件", table["C9"]["shortfall"])
        self.assertEqual(out["_goto"], "S3")
        self.assertEqual({s["item"] for s in out["shortfalls"]}, {"C9"})
        collected = {c["url"]: c for c in util.read_json(ctx.workspace / "stages/S3/output.json")["collected"]}
        self.assertEqual(collected[data.U_MDS]["tier"], "A")         # verified paper -> tier A

    def test_items_not_from_table_go_to_model(self):
        services = h.cr_services(self.dir, now=RECENT, sufficiency=[
            {"items": [{"id": "C3", "passed": False, "reason": "原表ではなく本文の要約"}]}])
        _, out = self.run_criteria(services, table=False)
        c3 = next(r for r in out["table"] if r["id"] == "C3")
        self.assertEqual((c3["status"], c3["decided_by"]), ("fail", "model"))
        self.assertIn("原表", c3["shortfall"])

    def test_missing_japanese_relation_is_named(self):
        _, out = self.run_criteria(h.cr_services(self.dir, now=RECENT), with_jp=False)
        self.assertEqual(out["_goto"], "S3")
        # THIN_FIX (D-103): C2 is named with its own search; the floor waits for it (no search of its own
        # for the unmet condition) but also names the lines of the conditions sharing a source.
        c2 = [s for s in out["shortfalls"] if s["item"] == "C2"]
        self.assertEqual(len(c2), 1)
        self.assertEqual(c2[0]["step"], 1)
        self.assertTrue(set(s["item"] for s in out["shortfalls"]) <= {"C2", "C9"})
        c9 = next(r for r in out["table"] if r["id"] == "C9")
        self.assertIn("未達の条件: C2", c9["shortfall"])


if __name__ == "__main__":
    unittest.main()


class PicoRelatedTests(unittest.TestCase):
    """E1 matches PICO elements S4 never tags verbatim (PL-0 A)."""

    def setUp(self):
        from harness.research.s5_sufficiency import pico_related
        self.related = pico_related
        ents = {"ent_pd": {"name_ja": "パーキンソン病", "name_en": "Parkinson disease", "aliases": [{"text": "PD"}]},
                "ent_mc": {"name_ja": "運動合併症", "aliases": []},
                "ent_ld": {"name_ja": "レボドパ・カルビドパ水和物"},
                "ent_x": {"name_ja": "幻覚"}}
        self.view = type("V", (), {"get": lambda _s, t, i: ents.get(i)})()

    def claim(self, *ids):
        return {"entities": [{"entity_id": i} for i in ids]}

    def test_entity_id_match(self):
        self.assertTrue(self.related(self.view, {"entity_id": "ent_x", "name_ja": "幻覚"}, self.claim("ent_x")))

    def test_broader_population_by_name(self):
        el = {"entity_id": "ent_new", "name_ja": "早期パーキンソン病"}
        self.assertTrue(self.related(self.view, el, self.claim("ent_pd")))
        self.assertFalse(self.related(self.view, el, self.claim("ent_x")))

    def test_composite_outcome_component(self):
        el = {"entity_id": "ent_o", "name_ja": "運動症状、運動合併症、有害事象および生活の質"}
        self.assertTrue(self.related(self.view, el, self.claim("ent_mc")))
        self.assertFalse(self.related(self.view, el, self.claim("ent_x")))

    def test_narrower_claim_entity_does_not_match_by_reverse_containment(self):
        el = {"entity_id": "ent_l", "name_ja": "レボドパ"}
        self.assertFalse(self.related(self.view, el, self.claim("ent_ld")))
