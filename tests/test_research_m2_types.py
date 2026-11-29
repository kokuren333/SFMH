"""WP-M2-01: one representative query per type through S1-S5 (recorded sources + fake models).

For each of the 8 types: (a) the query is classified as the type, (b) the steps
follow the type's (abbreviated) order, (c) the sufficiency table has the type's
items, (d) the budget is respected and metered (R-6-16 / R-6-17), (e) tier X never
becomes evidence.
"""

import tempfile
import unittest
from pathlib import Path

from harness import types, util
from harness.models.budget import BudgetLedger
from harness.research import s1_classify, s2_plan, s3_collect, s5_sufficiency
from tests.fixtures_research import data
from tests.fixtures_research import helpers as h
from tests.fixtures_research import types_m2 as m2

H3_PASS = {"items": [{"id": "H3", "passed": True, "reason": "SR の有害事象表を確認"}]}
RECENT = "2020-06-01T12:00:00+09:00"


class RepresentativeQueryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def drive(self, text, services, s4):
        """S1..S5 like the executor, following S5->S3 returns (at most the configured limit)."""
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": text, "input_kind": "text"}, services)
        out = {}
        for stage, fn in (("S1", s1_classify.run), ("S2", s2_plan.run), ("S3", s3_collect.run)):
            out[stage] = ctx.run(stage, fn)
        out["S3_initial"] = out["S3"]
        ctx.run("S4", s4)
        out["S5"] = ctx.run("S5", s5_sufficiency.run)
        returns = 0
        while out["S5"].get("_goto") == "S3":
            returns += 1
            self.assertLessEqual(returns, h.CONFIG["research"]["max_s5_s3_returns"])
            out["S3"] = ctx.run("S3", s3_collect.run)
            ctx.run("S4", s4)
            out["S5"] = ctx.run("S5", s5_sufficiency.run)
        out["returns"] = returns
        return ctx, out

    def check_common(self, type_id, ctx, out, expected_order, expected_items):
        defn = types.load_type(type_id, config=h.CONFIG)
        s1, s2, s3, s5 = out["S1"], out["S2"], out["S3"], out["S5"]
        # (a) classified as the type
        self.assertEqual(s1["type"], type_id)
        # (b) the plan and the initial collection follow the type's order (R-6-8 / R-6-9)
        self.assertEqual(s2["order"], expected_order)
        self.assertTrue(s2_plan.check_order(s2["steps"], defn))
        walked = list(dict.fromkeys(e["step"] for e in out["S3_initial"]["steps"]))
        self.assertEqual(walked, [s for s in expected_order if s in walked])
        self.assertEqual(out["S3_initial"]["order_followed"], expected_order)
        # (c) the sufficiency table has the type's items, then H1-H3
        self.assertEqual([r["id"] for r in s5["table"]], expected_items + ["H1", "H2", "H3"])
        self.assertEqual([r["id"] for r in s2["sufficiency_template"]], expected_items + ["H1", "H2", "H3"])
        # (d) within budget, metered per job (R-6-16 / R-6-17)
        report = BudgetLedger(self.dir, h.CONFIG).report(ctx.job_id)
        budget = h.CONFIG["budgets"][defn["budget_ref"]]
        self.assertEqual(report["limits"], {"search": budget["searches"][-1], "fetch": budget["fetches"][-1]})
        searched = sum(report["used"]["search"].values())
        self.assertLessEqual(searched, report["limits"]["search"])
        self.assertLessEqual(sum(report["used"]["fetch"].values()), report["limits"]["fetch"])
        self.assertEqual(searched, len(ctx.services.searcher.calls))
        self.assertLessEqual(report["used"]["search"]["efficacy"] + report["used"]["search"]["general"],
                             report["limits"]["search"] - report["reserved"]["search"])
        self.assertIn("cache_hits", report)
        self.assertLessEqual(s2["budget"]["search"]["planned"], report["limits"]["search"])
        # (e) tier X is only a trigger, never collected nor evidence
        self.assertTrue(all(c["tier"] in ("A", "B") for c in s3["collected"]))
        sources = {r["id"]: r for r in h.records_in_diff(ctx.workspace, "source")}
        self.assertTrue(all(src["tier"] in ("A", "B") for src in sources.values()))
        for row in s5["table"]:
            for sid in row["evidence_source_ids"]:
                self.assertIn(sources[sid]["tier"], ("A", "B"), (type_id, row["id"]))
        return defn

    # -- the 6 M2 types ----------------------------------------------------------
    def run_case(self, type_id, *, now=data.NOW):
        case = m2.CASES[type_id]
        services = m2.services(self.dir, case, now=now)
        ctx, out = self.drive(case["text"], services, m2.fake_s4(case))
        self.check_common(type_id, ctx, out, case["expect"]["order"], case["expect"]["items"])
        self.assertIn(m2.BLOG, {t["url"] for t in out["S3"]["triggers"]})
        return ctx, out

    def test_paper_pmid_query(self):
        ctx, out = self.run_case("paper")
        s1, s5 = out["S1"], out["S5"]
        self.assertEqual(s1["type_decided_by"], "rule")
        table = {r["id"]: r for r in s5["table"]}
        self.assertEqual(table["PP1"]["status"], "pass")          # the paper itself, matched by PMID
        self.assertEqual((table["PP2"]["status"], table["PP2"]["decided_by"]), ("pass", "model"))
        first = out["S3_initial"]["steps"][0]
        self.assertEqual((first["step"], first["query"]), (0, "PMID 25476430"))
        self.assertTrue(any(f.startswith("reordered_to_") for f in out["S2"]["plan_fixes"]))
        self.assertTrue(s5["harm_passed"])                         # H2/H3 filled by one S5->S3 return
        self.assertEqual(out["returns"], 1)

    def test_disease_psp(self):
        ctx, out = self.run_case("disease")
        s2, s3, s5 = out["S2"], out["S3"], out["S5"]
        self.assertEqual(out["S1"]["type_decided_by"], "rule")
        self.assertTrue(all(r["status"] in ("pass", "not_applicable") for r in s5["table"]), s5["table"])
        self.assertTrue(s5["harm_passed"])
        self.assertEqual(out["returns"], 0)
        # follow-up rules: related chapter (Q&A) after the Japanese guideline, and ddx, with reasons
        kinds = {f["kind"] for f in s2["follow"]}
        self.assertEqual(kinds, {"related_chapters", "ddx"})
        self.assertTrue(all(f["reason"] for f in s2["follow"]))
        qa = [e for e in s3["steps"] if e.get("origin") == "rule_follow" and "Q&A" in e["query"]]
        self.assertEqual(len(qa), 1)
        self.assertIn(m2.D_GL_TITLE, qa[0]["query"])               # the adopted guideline's title
        self.assertIn(m2.D_QA, {c["url"] for c in s3["collected"]})
        # off-topic: the question did not ask about insurance
        self.assertIn("dropped_off_topic_query:施設基準", s2["plan_fixes"])
        self.assertNotIn(m2.D_OFF_TOPIC_QUERY, [c["query"] for c in ctx.services.searcher.calls])
        self.assertIn("off_topic:施設基準", {d["reason"] for d in s3["dropped"] if d["url"] == m2.D_INSURANCE})
        self.assertNotIn(m2.D_INSURANCE, {c["url"] for c in s3["collected"]})

    def test_term_msa(self):
        ctx, out = self.run_case("term")
        s5 = out["S5"]
        self.assertEqual(out["S1"]["type_decided_by"], "rule")
        table = {r["id"]: r for r in s5["table"]}
        self.assertEqual([table[i]["status"] for i in ("TM1", "TM2")], ["pass", "pass"])
        self.assertIn("MSA", table["TM2"]["note"])
        self.assertTrue(s5["harm_not_applicable"])
        self.assertEqual({table[i]["status"] for i in ("H1", "H2", "H3")}, {"not_applicable"})
        self.assertEqual(out["S2"]["budget"]["search"]["harm_reserved"], 0)
        # THIN_FIX (D-102/D-103): MSA is not a scale; the Japanese source passes; the related
        # concept is searched with every query of the item, then research ends on 「問いが尽きた」.
        self.assertEqual(s5["profiles"], [])
        self.assertEqual({table[i]["status"] for i in ("SC1", "SC2", "SC3")}, {"not_applicable"})
        self.assertEqual(table["TM3"]["status"], "pass")
        self.assertEqual(table["TM4"]["status"], "fail")
        self.assertEqual(len(table["TM4"]["search_record"]), 2)          # query + alt_queries
        self.assertEqual(s5["research_end"], "exhausted")
        self.assertNotIn("_goto", s5)
        self.assertIn("skipped_step_no_profile:scale:2", out["S2"]["plan_fixes"])

    def test_daily_heredity(self):
        ctx, out = self.run_case("daily")
        s2, s5 = out["S2"], out["S5"]
        self.assertEqual(out["S1"]["type_decided_by"], "rule")
        self.assertFalse(s2["includes_intervention"])
        self.assertIn("skipped_step_no_intervention:5", s2["plan_fixes"])
        self.assertFalse(s2["harm_applicable"])
        self.assertEqual(s2["budget"]["search"]["harm_reserved"], 0)
        self.assertEqual(next(r for r in s5["table"] if r["id"] == "DY1")["status"], "pass")
        self.assertTrue(s5["harm_not_applicable"])                # disclosed as 該当なし (R-6-14)
        self.assertEqual({r["status"] for r in s5["table"] if r["axis"] == "harm"}, {"not_applicable"})

    def test_drug_safinamide(self):
        ctx, out = self.run_case("drug")
        s2, s3, s5 = out["S2"], out["S3"], out["S5"]
        self.assertEqual(out["S1"]["type_decided_by"], "rule")
        self.assertEqual(out["S3_initial"]["steps"][0]["step"], 5)  # the package insert first
        self.assertEqual(ctx.services.searcher.calls[0]["query"], "サフィナミド 添付文書")
        self.assertTrue(all(r["status"] == "pass" for r in s5["table"]), s5["table"])
        self.assertEqual(s2["budget"]["search"]["harm_reserved"], 20)  # 40% of 50 (THIN_FIX D-101)
        self.assertEqual(out["returns"], 0)

    def test_test_dat_scan(self):
        ctx, out = self.run_case("test")
        s5 = out["S5"]
        self.assertEqual(out["S1"]["type_decided_by"], "rule")
        table = {r["id"]: r for r in s5["table"]}
        self.assertEqual([table[i]["status"] for i in ("TS1", "TS2", "TS4")], ["pass"] * 3)
        self.assertTrue(table["TS1"]["evidence_claim_ids"])
        # THIN_FIX (D-102/D-103): no definition claim in the fixture -> TS3 searched with all its
        # queries and recorded; DAT is not a scale (SC1/SC2 not applicable); the floor waits.
        self.assertEqual({table[i]["status"] for i in ("SC1", "SC2")}, {"not_applicable"})
        self.assertEqual(table["TS3"]["status"], "fail")
        self.assertEqual(len(table["TS3"]["search_record"]), 3)
        self.assertEqual(table["TS9"]["status"], "fail")
        self.assertEqual(s5["research_end"], "exhausted")
        self.assertTrue(s5["harm_passed"])

    # -- the 2 M1 types (existing fixtures) ---------------------------------------
    def test_cq_levodopa(self):
        services = h.cq_services(self.dir, sufficiency=[H3_PASS, H3_PASS], now=RECENT)
        # D-92: H1 wants the insert's contraindication and severe harm of the drug (as MC-16)
        ctx, out = self.drive(data.CQ_TEXT, services, lambda c: h.fake_s4_cq(c, with_label_contra=True))
        self.check_common("cq", ctx, out, [1, 2, 3, 4, 5], ["E1", "E2", "E3"])
        self.assertTrue(all(r["status"] == "pass" for r in out["S5"]["table"]))
        self.assertIn(data.U_BLOG, {t["url"] for t in out["S3"]["triggers"]})

    def test_criteria_mds(self):
        services = h.cr_services(self.dir, now=RECENT)
        ctx, out = self.drive(data.CR_TEXT, services, h.fake_s4_criteria)
        self.check_common("criteria", ctx, out, [1, 2, 3, 4], ["C1", "C2", "C3", "C4", "C5", "C9"])
        self.assertEqual([r["status"] for r in out["S5"]["table"][:3]], ["pass"] * 3)
        # PL-1: related chapter after the Japanese guideline, and ddx searches, each with a reason
        follow = out["S2"]["follow"]
        # THIN_FIX (D-101): the budget no longer drops the second ddx rule (follow_dropped_no_budget)
        self.assertEqual([f["kind"] for f in follow], ["related_chapters", "ddx", "ddx"])
        self.assertTrue(all(f["reason"] for f in follow))
        self.assertTrue(any(e.get("origin") == "rule_follow" and e.get("reason") for e in out["S3"]["steps"]))


class FollowRuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_disease_related_chapter_skipped_without_jp_guideline(self):
        import copy
        case = copy.deepcopy(m2.DISEASE)
        case["hits"]["進行性核上性麻痺 診療ガイドライン"] = [m2._blog()]
        services = m2.services(self.dir, case)
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": case["text"]}, services)
        for stage, fn in (("S1", s1_classify.run), ("S2", s2_plan.run)):
            ctx.run(stage, fn)
        s3 = ctx.run("S3", s3_collect.run)
        skipped = [e for e in s3["steps"] if e["status"] == "skipped_no_jp_guideline"]
        self.assertEqual(len(skipped), 1)
        self.assertTrue(skipped[0]["reason"])
        self.assertFalse(any("Q&A" in c["query"] for c in services.searcher.calls))


if __name__ == "__main__":
    unittest.main()
