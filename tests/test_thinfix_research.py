"""THIN_FIX P1 (D-101〜D-104): research runs until the subject is covered; scales and terms
have sufficiency lines of their own.

本人の設計変更（2026-11-29）「調べすぎは避けなくていいわハーネス設計として」: the budgets, the
return count and the per-step caps are safety valves; research ends when every item is met
(pass / 未確認 / not applicable) or the named queries ran out. Scales asked as a bare
abbreviation stay in `term` and get the scale profile (SC1 original, SC2 scoring, SC3
guideline level); terms need a Japanese source (TM3) and a related concept (TM4); each type has a
source floor (a source of its own per counted condition).
"""

from __future__ import annotations

import copy
import math
import tempfile
import tomllib
import unittest
from pathlib import Path

from harness import types, util
from harness.models.budget import BudgetLedger
from harness.research import profiles as P
from harness.research import s1_classify, s2_plan, s3_collect, s5_sufficiency as S5
from tests.fixtures_research import helpers as h
from tests.fixtures_research import types_m2 as m2
from tests.fixtures_research.budgets import OLD_BUDGETS

ALL = ("cq", "criteria", "daily", "disease", "drug", "paper", "term", "test")


def defs():
    return {t: types.load_type(t, config=h.CONFIG) for t in ALL}


def options(item: dict) -> int:
    """How many searches one item may name in turn (its query, then its alternatives)."""
    per_profile = max([len(v) for v in (item.get("profile_queries") or {}).values()] or [0])
    return max(1 + len(item.get("alt_queries") or []), per_profile)


# ---------------------------------------------------------------------------
# D-101: budgets, returns and per-step caps are safety valves
# ---------------------------------------------------------------------------
class SafetyValveTests(unittest.TestCase):
    def test_budgets_only_grew_and_reach_the_structural_need(self):
        for tid, defn in defs().items():
            with self.subTest(tid):
                b, r = h.CONFIG["budgets"][tid], defn["research"]
                old_s, old_f = OLD_BUDGETS[tid]
                self.assertTrue(all(n >= o for n, o in zip(b["searches"], old_s)), (b, old_s))
                self.assertTrue(all(n >= o for n, o in zip(b["fetches"], old_f)), (b, old_f))
                steps = len(r["order"])
                plan_max = (steps * r["max_queries_per_step"] + len(r.get("harm_queries", []))
                            + len(r.get("counter_queries", [])) + len(r.get("follow", [])))
                # S2 never cuts a plan within the structure (lower bound = plan cap)
                self.assertGreaterEqual(b["searches"][0], plan_max)
                eff = sum(options(i) if i.get("check") != "pico_tier_a" else 4
                          for i in defn["sufficiency"]["efficacy"])
                harm = 0 if defn["sufficiency"]["harm_not_applicable"] else 3 * len(defn["sufficiency"]["harm"])
                need = plan_max + eff + harm + 2 + steps          # + deepening 2 + one search per step
                need_eff = plan_max - len(r.get("harm_queries", [])) + eff + 2 + steps
                limit = b["searches"][1]
                self.assertGreaterEqual(limit, need)
                self.assertGreaterEqual(limit - math.ceil(limit * b["harm_percent"] / 100), need_eff)
                # every search may fetch its cap without reaching the fetch limit
                self.assertGreaterEqual(b["fetches"][1], r["fetch_per_query"] * limit)

    def test_per_step_caps_and_returns_are_safety_valves(self):
        most = 0
        for tid, defn in defs().items():
            self.assertEqual(defn["research"]["max_queries_per_step"], 6, tid)
            self.assertEqual(defn["research"]["fetch_per_query"], 4, tid)
            most = max([most] + [options(i) for i in defn["sufficiency"]["efficacy"]])
        returns = h.CONFIG["research"]["max_s5_s3_returns"]
        self.assertEqual(returns, 8)
        # an item tries its options one per round, the floor then tries its lines, plus a late step
        self.assertGreaterEqual(returns, 2 * most + 1)

    def test_existing_job_budget_only_grows_and_keeps_usage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "logs" / "budget" / "job_old.json"
            path.parent.mkdir(parents=True)
            util.atomic_write_json(path, {           # a term job opened under the old table (GCS)
                "job_id": "job_old", "type_id": "term", "includes_intervention": False,
                "limits": {"search": 3, "fetch": 4}, "harm_percent": 0, "harm_scope": "not_applicable",
                "reserved": {"search": 0, "fetch": 0}, "cache_hits": 1,
                "used": {"search": {"harm": 0, "efficacy": 2, "general": 0},
                         "fetch": {"harm": 0, "efficacy": 2, "general": 0}}})
            ledger = BudgetLedger(root, h.CONFIG)
            state = ledger.open("job_old", "term", False)
            self.assertEqual(state["limits"], {"search": 60, "fetch": 240})
            self.assertEqual(state["used"]["search"]["efficacy"], 2)
            self.assertEqual(state["cache_hits"], 1)
            self.assertEqual(state["limits_history"][0]["limits"], {"search": 3, "fetch": 4})
            # a larger existing limit is never lowered
            state["limits"] = {"search": 99, "fetch": 999}
            util.atomic_write_json(path, state)
            self.assertEqual(ledger.open("job_old", "term", False)["limits"], {"search": 99, "fetch": 999})
            with self.assertRaises(ValueError):
                ledger.open("job_old", "cq", True)

    def test_redo_from_s3_runs_with_the_grown_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            case = m2.TERM
            services = m2.services(d, case)
            ctx = h.FakeCtx(d, util.new_id("job"), {"text": case["text"]}, services)
            ctx.run("S1", s1_classify.run)
            ctx.run("S2", s2_plan.run)
            path = d / "logs" / "budget" / f"{ctx.job_id}.json"
            state = util.read_json(path)
            state["limits"] = {"search": 3, "fetch": 4}           # as the job was opened before D-101
            util.atomic_write_json(path, state)
            ctx.run("S3", s3_collect.run)
            self.assertEqual(util.read_json(path)["limits"], {"search": 60, "fetch": 240})


# ---------------------------------------------------------------------------
# D-102: the scale profile
# ---------------------------------------------------------------------------
def s1_of(name_ja, *, etype="concept", title="", entity_id="ent_x"):
    return {"title": title or f"{name_ja}とは", "subject_entity_id": entity_id,
            "entities": [{"entity_id": entity_id, "name_ja": name_ja, "entity_type": etype, "role": "subject"}]}


class View:
    def __init__(self, records):
        self.records = records

    def get(self, rt, rid):
        return self.records.get(rid) if rt == "entity" else None


class ScaleProfileTests(unittest.TestCase):
    def setUp(self):
        self.term = types.load_type("term", config=h.CONFIG)
        self.test = types.load_type("test", config=h.CONFIG)

    def profiles(self, s1, text, view=None, defn=None):
        return P.active_profiles(defn or self.term, s1, view, text)

    def test_the_seven_subjects_as_s1_named_them(self):
        cases = [("GCS", "グラスゴー昏睡尺度", "criteria"), ("NIHSS", "米国国立衛生研究所脳卒中尺度", "concept"),
                 ("MoCA", "モントリオール認知評価", "test"), ("EDSS", "総合障害度評価尺度", "concept"),
                 ("UPDRS", "統一パーキンソン病評価尺度", "test")]
        for text, name, etype in cases:
            with self.subTest(text):
                self.assertEqual(self.profiles(s1_of(name, etype=etype, title=f"{text}（{name}）とは"), text),
                                 ["scale"])
        self.assertEqual(self.profiles(s1_of("MS（略称）", title="MSの意味"), "MS"), [])

    def test_names_and_paraphrases_of_gcs(self):
        for text, name in (("GCS", "GCS"), ("グラスゴー・コーマ・スケール", "グラスゴー・コーマ・スケール"),
                           ("Glasgow Coma Scale", "Glasgow Coma Scale"), ("GCSとは", "グラスゴー昏睡尺度"),
                           ("GCS", "グラスゴーコーマスケール"), ("ＧＣＳ", "意識障害の評価法")):
            with self.subTest(text=text, name=name):
                self.assertEqual(self.profiles(s1_of(name, title=f"{text}とは"), text), ["scale"])

    def test_the_ckg_names_rescue_a_bare_subject(self):
        # S1 named it 「意識レベルの指標」, an unknown abbreviation; S4 added the English name.
        s1 = s1_of("意識レベルの指標", title="XYZとは", entity_id="ent_g")
        self.assertEqual(self.profiles(s1, "XYZ"), [])
        view = View({"ent_g": {"name_ja": "意識レベルの指標", "name_en": "Glasgow Coma Scale",
                               "aliases": [{"text": "GCS", "alias_type": "abbr"}]}})
        self.assertEqual(self.profiles(s1, "XYZ", view), ["scale"])

    def test_ordinary_terms_do_not_get_the_profile(self):
        for text, name, etype in (("MS", "多発性硬化症", "disease"), ("MS", "MS（略称）", "concept"),
                                  ("多発性硬化症", "多発性硬化症", "disease"), ("MSA とは", "多系統萎縮症", "disease"),
                                  ("HbA1c", "ヘモグロビンA1c", "test"), ("McDonald 基準", "McDonald 診断基準", "criteria"),
                                  ("CRP", "C反応性蛋白", "test")):
            with self.subTest(text=text, name=name):
                self.assertEqual(self.profiles(s1_of(name, etype=etype), text), [])
        view = View({"ent_x": {"name_ja": "多発性硬化症", "name_en": "multiple sclerosis",
                               "aliases": [{"text": "MS", "alias_type": "abbr"}]}})
        self.assertEqual(self.profiles(s1_of("多発性硬化症", etype="disease"), "MS", view), [])

    def test_test_type_has_the_same_profile(self):
        self.assertEqual(self.profiles(s1_of("モントリオール認知評価", etype="test"), "MoCA", defn=self.test), ["scale"])
        self.assertEqual(self.profiles(s1_of("ドパミントランスポーターシンチグラフィ", etype="test"), "DAT スキャン",
                                       defn=self.test), [])
        ids = [i["id"] for i in self.test["sufficiency"]["efficacy"]]
        self.assertTrue({"SC1", "SC2", "TS4", "TS2", "TS9"} <= set(ids))
        ts2 = next(i for i in self.test["sufficiency"]["efficacy"] if i["id"] == "TS2")
        self.assertTrue(ts2["allow_unverified"])                  # (d) 日本: 未確認 with the record

    def test_english_name_for_international_searches(self):
        view = View({"ent_x": {"name_ja": "グラスゴー昏睡尺度", "name_en": "Glasgow Coma Scale", "aliases": []}})
        values = s2_plan.template_values(s1_of("グラスゴー昏睡尺度"), "GCS", view)
        self.assertEqual(values["subject_en"], "Glasgow Coma Scale")
        self.assertEqual(s2_plan.template_values(s1_of("グラスゴー昏睡尺度"), "GCS")["subject_en"], "GCS")


# ---------------------------------------------------------------------------
# SC2: the scoring breakdown
# ---------------------------------------------------------------------------
GCS_BANDS = "グラスゴー昏睡尺度スコア 13〜15 は軽度、9〜12 は中等度、8 以下は重度の外傷性脳損傷に分類される。"
GCS_TOTAL = "グラスゴー昏睡尺度の総合点は各領域の点数を合計したもので、3 から 15 までの範囲である。"
GCS_ITEMS = "グラスゴー昏睡尺度は開眼・言語・運動の 3 つの要素からなる。"
GCS_ITEM_SCORES = "グラスゴー昏睡尺度では開眼を 1〜4 点、言語を 1〜5 点、運動を 1〜6 点で評価する。"


def cl(cid, text, ctype="definition", entity="ent_gcs", source="src_a", **extra):
    claim = dict({"id": cid, "claim_type": ctype, "text": text, "entities": [{"entity_id": entity}]}, **extra)
    src = {"id": source, "tier": "A", "source_type": "guideline", "jurisdiction": "INTL", "language": "en",
           "title": "Head injury", "identifiers": {}}
    return {"claim": claim, "sources": [src], "snippets": []}


def evidence(items, view=None):
    ev = S5.Evidence.__new__(S5.Evidence)
    ev.view, ev.claims = view or View({}), items
    return ev


class ScoringTests(unittest.TestCase):
    def test_groups_of_single_claims(self):
        g = lambda t: P.scoring_groups({"text": t})          # noqa: E731
        self.assertEqual(g(GCS_BANDS), {"interpretation"})
        self.assertEqual(g(GCS_TOTAL), {"total"})
        self.assertEqual(g(GCS_ITEMS), {"items"})
        self.assertEqual(g(GCS_ITEM_SCORES), {"item_scores"})
        self.assertEqual(g("MDS-UPDRS の各項目は 0〜4 点で評価し、合計は 0〜199 点である。"), {"item_scores", "total"})
        self.assertIn("item_scores", g("NIHSS の各項目は 0〜2 点または 0〜3 点で採点する。"))
        # numbers that are not scores of a part
        self.assertNotIn("item_scores", g("UPDRS Part IV の項目 40〜42 は運動合併症を扱う。"))
        self.assertNotIn("item_scores", g("UPDRS Part III の MCID は 10 points とされた。"))
        self.assertNotIn("item_scores", g("各群の EDSS は 2.0〜6.5 だった。"))
        self.assertEqual(g("EDSS 4.5 以上が重症の基準の一つである。"), {"interpretation"})

    def sc2(self, *texts):
        s1 = s1_of("グラスゴー昏睡尺度", etype="criteria", entity_id="ent_gcs", title="GCS（グラスゴー昏睡尺度）とは")
        defn = types.load_type("term", config=h.CONFIG)
        ev = evidence([cl(f"clm_{i}", t, source=f"src_{i}") for i, t in enumerate(texts)])
        values = s2_plan.template_values(s1, "GCS")
        rows, shortfalls, _ = S5.evaluate(s1, {"collected": [], "steps": []}, defn, ev, values,
                                          intervention=False, input_text="GCS", profiles=["scale"])
        return next(r for r in rows if r["id"] == "SC2"), [s for s in shortfalls if s["item"] == "SC2"]

    def test_bands_only_or_total_only_do_not_meet_sc2(self):
        # the GCS job before THIN_FIX: bands and the total, no score per item
        row, named = self.sc2(GCS_BANDS, GCS_TOTAL, GCS_ITEMS)
        self.assertEqual(row["status"], "fail")
        self.assertIn("項目ごとの点数", row["shortfall"])
        self.assertEqual(len(named), 1)
        self.assertEqual(named[0]["step"], 2)
        self.assertTrue(named[0]["alternatives"])                 # alt_queries, tried in order
        row, _ = self.sc2(GCS_BANDS)
        self.assertEqual(row["status"], "fail")
        row, _ = self.sc2(GCS_TOTAL)
        self.assertEqual(row["status"], "fail")

    def test_scores_per_item_complete_sc2(self):
        row, named = self.sc2(GCS_BANDS, GCS_TOTAL, GCS_ITEMS, GCS_ITEM_SCORES)
        self.assertEqual(row["status"], "pass", row)
        self.assertEqual(named, [])
        self.assertIn("項目ごとの点数", row["note"])


# ---------------------------------------------------------------------------
# D-103: the source floor (TM9 / TS9 / C9 / DS9)
# ---------------------------------------------------------------------------
def row(rid, status, sources=()):
    return {"id": rid, "axis": "efficacy", "label": rid, "status": status, "decided_by": "rule",
            "evidence_claim_ids": [], "evidence_source_ids": list(sources), "shortfall": None, "note": ""}


class SourceFloorTests(unittest.TestCase):
    def setUp(self):
        self.term = types.load_type("term", config=h.CONFIG)
        self.values = {"subject": "グラスゴー昏睡尺度", "subject_en": "Glasgow Coma Scale"}

    def floor(self, rows, profiles):
        out, short = S5.source_floor(self.term, rows + [row("TM9", "pending")], profiles, self.values)
        return out[0], short

    def test_floors_per_type_follow_the_counted_conditions(self):
        expected = {"term": ("TM9", 3, {"scale": 4}), "test": ("TS9", 4, {"scale": 5}),
                    "criteria": ("C9", 4, {}), "disease": ("DS9", 2, {})}
        for tid, (fid, floor, by_profile) in expected.items():
            item = next(i for i in types.load_type(tid, config=h.CONFIG)["sufficiency"]["efficacy"] if i["id"] == fid)
            self.assertEqual(len(item["counts"]), floor, tid)
            self.assertEqual({k: len(v) for k, v in (item.get("profile_counts") or {}).items()}, by_profile, tid)
        for tid in ("cq", "drug", "paper", "daily"):         # no floor item: their items already name kinds
            self.assertFalse([i for i in types.load_type(tid, config=h.CONFIG)["sufficiency"]["efficacy"]
                              if i.get("check") == "source_floor"], tid)

    def test_term_floor_is_three_distinct_sources(self):
        r, short = self.floor([row("TM1", "pass", ["s1"]), row("TM3", "pass", ["s2"]), row("TM4", "pass", ["s3"])], [])
        self.assertEqual(r["status"], "pass")
        self.assertEqual(short, [])
        r, short = self.floor([row("TM1", "pass", ["s1"]), row("TM3", "pass", ["s1"]), row("TM4", "pass", ["s1", "s2"])], [])
        self.assertEqual(r["status"], "fail")
        self.assertIn("同じ出典で兼ねている条件", r["shortfall"])
        self.assertTrue(short and all(s["item"] == "TM9" for s in short))

    def test_scale_floor_is_four_and_unverified_leaves_it(self):
        rows = [row("SC1", "pass", ["a"]), row("SC2", "pass", ["b"]), row("SC3", "pass", ["c"]),
                row("TM3", "pass", ["c"])]
        r, _ = self.floor(rows, ["scale"])
        self.assertEqual(r["status"], "fail")
        self.assertIn("下限 4", r["note"])
        rows[3] = row("TM3", "unverified")                   # searched, nothing Japanese found
        r, _ = self.floor(rows, ["scale"])
        self.assertEqual(r["status"], "pass")
        self.assertIn("下限 3", r["note"])
        rows[1] = row("SC2", "fail")
        r, short = self.floor(rows, ["scale"])
        self.assertEqual((r["status"], r["waits_for"]), ("fail", ["SC2"]))
        self.assertEqual(short, [])                            # SC2 names its own search


# ---------------------------------------------------------------------------
# 未確認 with the record; S2 plans the new steps; named searches in order
# ---------------------------------------------------------------------------
class TermFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def drive(self, case, text=None):
        services = m2.services(self.dir, case)
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": text or case["text"]}, services)
        out = {}
        for stage, fn in (("S1", s1_classify.run), ("S2", s2_plan.run), ("S3", s3_collect.run)):
            out[stage] = ctx.run(stage, fn)
        ctx.run("S4", m2.fake_s4(case))
        out["S5"] = ctx.run("S5", s5_sufficiency_run)
        returns = 0
        while out["S5"].get("_goto") == "S3":
            returns += 1
            self.assertLessEqual(returns, h.CONFIG["research"]["max_s5_s3_returns"])
            ctx.run("S3", s3_collect.run)
            ctx.run("S4", m2.fake_s4(case))
            out["S5"] = ctx.run("S5", s5_sufficiency_run)
        out["returns"] = returns
        return ctx, out

    def test_japanese_source_not_found_is_unverified_with_the_record(self):
        case = copy.deepcopy(m2.TERM)
        intl = "https://www.ninds.nih.gov/health-information/disorders/multiple-system-atrophy"
        case["hits"] = {"多系統萎縮症 MSA 略語 定義": [m2._hit("Multiple System Atrophy", intl, "society_commentary")]}
        case["texts"] = {intl: "Multiple system atrophy (MSA) is a rare degenerative neurological disorder."}
        case["claims"] = {intl: [("definition", "MSA は多系統萎縮症の略で、まれな神経変性疾患である。",
                                  "Multiple system atrophy (MSA) is a rare degenerative neurological disorder.",
                                  {"_aliases": [("MSA", "abbr")]})]}
        ctx, out = self.drive(case)
        table = {r["id"]: r for r in out["S5"]["table"]}
        tm3 = table["TM3"]
        self.assertEqual(tm3["status"], "unverified")
        spec = next(i for i in types.load_type("term")["sufficiency"]["efficacy"] if i["id"] == "TM3")
        own = [s2_plan.common.fill(q, {"subject": "多系統萎縮症"}) for q in [spec["query"]] + spec["alt_queries"]]
        self.assertEqual(len(own), 3)
        recorded = {r["query"]: r for r in tm3["search_record"]}
        self.assertTrue(set(own) <= set(recorded), (own, list(recorded)))
        self.assertEqual({recorded[q]["hits"] for q in own}, {0})
        self.assertIn("未確認（探した問い", tm3["note"])
        searched = [c["query"] for c in ctx.services.searcher.calls]
        self.assertIn("多系統萎縮症 日本 ガイドライン", searched)
        self.assertLess(searched.index("多系統萎縮症 日本 ガイドライン"), searched.index("多系統萎縮症 日本語版"))
        self.assertEqual(out["S5"]["research_end"], "exhausted")
        self.assertNotIn("_goto", out["S5"])

    def test_s2_plans_the_scale_steps_of_term(self):
        case = copy.deepcopy(m2.TERM)
        case["text"] = "GCS"
        case["classify"] = m2._classify("term", "GCS（グラスゴー昏睡尺度）とは", "gcs",
                                        m2._ent("グラスゴー昏睡尺度", "Glasgow Coma Scale", "criteria", [("GCS", "abbr")]))
        case["plan"] = {"steps": [{"step": 0, "looking_for": "定義", "queries": [m2._q("GCS 定義")]}], "notes": ""}
        services = m2.services(self.dir, case)
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": "GCS"}, services)
        ctx.run("S1", s1_classify.run)
        s2 = ctx.run("S2", s2_plan.run)
        self.assertEqual(s2["profiles"], ["scale"])
        self.assertEqual(s2["order"], [0, 1, 2, 3])
        step2 = next(s for s in s2["steps"] if s["step"] == 2)
        self.assertEqual(step2["queries"][0]["query"], "Glasgow Coma Scale original publication scoring")
        self.assertEqual(next(s for s in s2["steps"] if s["step"] == 3)["queries"][0]["query"],
                         "Glasgow Coma Scale definition guideline")
        self.assertNotIn("truncated_total", " ".join(s2["plan_fixes"]))
        status = {r["id"]: r["status"] for r in s2["sufficiency_template"]}
        self.assertEqual({status[i] for i in ("SC1", "SC2", "SC3")}, {"pending"})

    def test_a_job_planned_before_gets_the_unwalked_steps_from_s5(self):
        # the old S2 output of term (order [0, 1]): S5 names steps 2 and 3, S3 walks them
        case = copy.deepcopy(m2.TERM)
        services = m2.services(self.dir, case)
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": case["text"]}, services)
        ctx.run("S1", s1_classify.run)
        s2 = ctx.run("S2", s2_plan.run)
        s2["steps"] = [s for s in s2["steps"] if s["step"] in (0, 1)]
        s2["order"] = [0, 1]
        util.atomic_write_json(ctx.workspace / "stages/S2/output.json", s2)
        ctx.run("S3", s3_collect.run)
        ctx.run("S4", m2.fake_s4(case))
        s5 = ctx.run("S5", s5_sufficiency_run)
        self.assertEqual(s5["unexplored_steps"], [3])           # 2 is the scale profile's, MSA is not one
        self.assertIn("STEP3", s5["_reason"])
        s3 = ctx.run("S3", s3_collect.run)
        self.assertIn(3, [e["step"] for e in s3["steps"] if e["round"] == 1])

    def test_an_item_the_model_judged_unmet_names_its_search(self):
        # NIHSS before THIN_FIX: TM2 failed by the model and no search followed
        case = copy.deepcopy(m2.TERM)
        case["claims"][m2.T_SOC] = [("definition", "多系統萎縮症は神経変性疾患である。", "多系統萎縮症は神経変性疾患である。",
                                     {"jurisdiction": "JP"})]
        case["sufficiency"] = [{"items": [{"id": "TM2", "passed": False, "reason": "展開が書かれていない"}]}] * 9
        services = m2.services(self.dir, case)
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": case["text"]}, services)
        for stage, fn in (("S1", s1_classify.run), ("S2", s2_plan.run), ("S3", s3_collect.run)):
            ctx.run(stage, fn)
        ctx.run("S4", m2.fake_s4(case))
        s5 = ctx.run("S5", s5_sufficiency_run)
        tm2 = next(r for r in s5["table"] if r["id"] == "TM2")
        self.assertEqual((tm2["status"], tm2["decided_by"]), ("fail", "model"))
        self.assertIn("TM2", {s["item"] for s in s5["shortfalls"]})

    def test_conflicting_recommendations_on_other_subjects_are_no_deepening_for_a_term(self):
        s1 = s1_of("米国国立衛生研究所脳卒中尺度", entity_id="ent_n")
        recs = [cl(f"clm_{d}", "x", ctype="recommendation", entity="ent_n",
                   recommendation={"direction": d, "intervention_entity_id": "ent_drug"}) for d in ("for", "against")]
        ev = evidence(recs)
        defn = types.load_type("term", config=h.CONFIG)
        import datetime as dt
        today = dt.date(2026, 11, 29)
        self.assertEqual(S5.deepening(s1, {"collected": []}, defn, ev, {}, today, 5, intervention=False), [])
        self.assertEqual([d["item"] for d in S5.deepening(s1, {"collected": []}, defn, ev, {}, today, 5)],
                         ["guideline_conflict"])


def s5_sufficiency_run(ctx):
    return S5.run(ctx)


class TypeFileTests(unittest.TestCase):
    def test_every_named_item_has_alternatives_and_valid_templates(self):
        for tid, defn in defs().items():
            for item in defn["sufficiency"]["efficacy"]:
                if item.get("check") == "pico_tier_a":
                    continue                                   # one search per missing PICO element
                with self.subTest(tid=tid, item=item["id"]):
                    self.assertGreaterEqual(options(item), 2)
                    for q in [item.get("query") or ""] + list(item.get("alt_queries") or []):
                        for name in __import__("re").findall(r"\{([a-z_]+)\}", q):
                            self.assertIn(name, {"subject", "subject_en", "intervention", "outcome", "population",
                                                 "comparator", "disease", "paper_ref"})

    def test_profile_queries_and_known_names_are_validated(self):
        raw = tomllib.loads((util.ROOT / "templates/types/term.toml").read_text(encoding="utf-8"))
        raw.setdefault("id", "term")
        self.assertEqual(types.validate_type(raw, h.CONFIG), [])
        bad = copy.deepcopy(raw)
        bad["profiles"]["scale"]["known_names"] = [""]
        self.assertTrue(types.validate_type(bad, h.CONFIG))
        bad = copy.deepcopy(raw)
        next(i for i in bad["sufficiency"]["efficacy"] if i["id"] == "TM4")["profile_queries"] = {"nope": ["x"]}
        self.assertTrue(types.validate_type(bad, h.CONFIG))
        bad = copy.deepcopy(raw)
        next(r for r in bad["research"]["steps"] if r["step"] == 2)["when"] = "nope"
        self.assertTrue(types.validate_type(bad, h.CONFIG))


if __name__ == "__main__":
    unittest.main()
