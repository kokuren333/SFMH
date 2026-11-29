"""WP-M2-01: the 8 type definitions as data (REQ §4.1・§4.2・§6.3〜6.5・§7.2・§7.5・§10.4)."""

import copy
import tempfile
import tomllib
import unittest
from pathlib import Path

from harness import types, util
from harness.jobs import intake
from harness.models.budget import BudgetLedger
from harness.research import s1_classify, s2_plan, s3_collect, s5_sufficiency
from tests.fixtures_research import helpers as h
from tests.fixtures_research import types_m2 as m2

ALL = ["cq", "criteria", "daily", "disease", "drug", "paper", "term", "test"]

# REQ §7.5 型別標準モジュール表（●=standard、○=conditional）
S, C = "standard", "conditional"
REQ_MODULE_TABLE = {
    "pico":              {"cq": S, "paper": S, "daily": C},
    "trials":            {"cq": S, "paper": S, "disease": C, "drug": C, "test": C},
    "effect":            {"cq": S, "paper": S, "drug": C},
    "certainty":         {"cq": S, "paper": C},
    "harm":              {"cq": S, "paper": S, "disease": C, "daily": C, "drug": S, "test": C},
    "japan":             {"cq": S, "paper": S, "disease": S, "daily": C, "criteria": S, "drug": S, "test": S},
    "gl_compare":        {"cq": S, "paper": C, "disease": C, "criteria": C, "drug": C, "test": C},
    "evidence_timeline": {"cq": C, "paper": C, "disease": C, "criteria": C, "drug": C},
    "mechanism":         {"disease": S, "daily": C, "drug": S},
    "course":            {"disease": S},
    "dx":                {"disease": S, "criteria": S},
    "ddx":               {"disease": S, "criteria": S},
    "epi":               {"disease": S},
    "tx_overview":       {"disease": S},
    "dose":              {"cq": C, "drug": S},
    "test_char":         {"criteria": S, "test": S},
    "appraisal":         {"cq": C, "paper": S},
    "counter":           {"cq": S, "paper": S, "disease": C, "daily": C, "criteria": C, "drug": C, "test": C},
    "history":           {"disease": C, "term": C, "criteria": S},
}
# REQ §6.5 予算（検索・取得・害の予約枠）
# THIN_FIX (D-101, 本人 2026-11-29): the limits are safety valves now (REQ §6.5's table is to be
# revised; the old values are kept in tests/fixtures_research/budgets.py). Harm shares unchanged.
REQ_BUDGETS = {
    "cq": ([35, 70], [35, 280], 30, "always"), "disease": ([30, 60], [30, 240], 20, "always"),
    "drug": ([25, 50], [25, 200], 40, "always"), "criteria": ([30, 60], [30, 240], 0, "not_applicable"),
    "test": ([30, 70], [30, 280], 20, "always"), "paper": ([25, 45], [25, 180], 20, "always"),
    "daily": ([20, 45], [20, 180], 20, "intervention_only"), "term": ([25, 60], [25, 240], 0, "not_applicable"),
}
# R-6-9 調査順の省略（0 = 型が定める起点: paper は当該論文、term は定義の出典）
# THIN_FIX (D-101): term walks the Japanese source, the scale's original (scale profile) and the
# international definition too (R-6-9's term row is to be revised).
REQ_ORDER = {"cq": [1, 2, 3, 4, 5], "criteria": [1, 2, 3, 4], "paper": [0, 1, 3], "term": [0, 1, 2, 3],
             "daily": [1, 3, 5], "drug": [5, 1, 3], "disease": [1, 2, 3, 5], "test": [1, 2, 3, 5]}
# §7.2 必須条件の読み（全型必須の 4 つ＋数値が結論を左右する型のキーナンバー＋介入・診断・検査の日本基準）
REQ_REQUIRED = {
    "cq": {"key_numbers", "japan_box"}, "criteria": {"japan_box"}, "paper": {"key_numbers"},
    "disease": {"japan_box"}, "term": set(), "daily": set(), "drug": {"japan_box"},
    "test": {"key_numbers", "japan_box"},
}
# THIN_FIX (D-102/D-103): the new items (scale profile SC*, Japanese / related / floor).
SUFFICIENCY_IDS = {"cq": ["E1", "E2", "E3"], "criteria": ["C1", "C2", "C3", "C4", "C5", "C9"],
                   "paper": ["PP1", "PP2"], "disease": ["DS1", "DS2", "DS9"],
                   "term": ["TM1", "TM2", "TM3", "TM4", "SC1", "SC2", "SC3", "TM9"], "daily": ["DY1"],
                   "drug": ["DR1", "DR2"], "test": ["TS1", "TS2", "TS3", "TS4", "SC1", "SC2", "TS9"]}


class TypeTableTests(unittest.TestCase):
    def setUp(self):
        self.defs = types.load_all(config=h.CONFIG)

    def test_all_eight_types_load_and_validate(self):
        self.assertEqual(sorted(self.defs), ALL)
        self.assertEqual(types.registered_types(), tuple(ALL))
        for tid, defn in self.defs.items():
            self.assertEqual(types.validate_type(defn, h.CONFIG), [], tid)
            self.assertEqual(defn["status"], "official")
            self.assertEqual(defn["chapters"].keys(), set(types.CHAPTER_KEYS), tid)

    def test_modules_follow_req_7_5_table(self):
        for tid, defn in self.defs.items():
            expected = {m: col[tid] for m, col in REQ_MODULE_TABLE.items() if tid in col}
            actual = {m["id"]: m["use"] for m in defn["modules"]}
            self.assertEqual(actual, expected, tid)
            self.assertTrue(all(c.strip() for c in types.conditional_modules(defn).values()), tid)

    def test_slots_skeleton_and_requirements(self):
        for tid, defn in self.defs.items():
            self.assertEqual([(s["id"], s["name"]) for s in defn["slots"]], list(types.FIXED_SLOTS))
            required = {k for k, v in types.slot_requirements(defn).items() if v == "required"}
            self.assertEqual(required, set(types.ALWAYS_REQUIRED_SLOTS) | REQ_REQUIRED[tid], tid)

    def test_budgets_from_config_match_req_6_5(self):
        for tid, defn in self.defs.items():
            budget = types.budget_for(defn, h.CONFIG)
            self.assertEqual((budget["searches"], budget["fetches"], budget["harm_percent"], budget["harm_scope"]),
                             REQ_BUDGETS[tid], tid)
            harm_na = defn["sufficiency"]["harm_not_applicable"]
            self.assertEqual(harm_na, REQ_BUDGETS[tid][3] == "not_applicable", tid)

    def test_sufficiency_items_and_research_order(self):
        for tid, defn in self.defs.items():
            rows = types.sufficiency_items(defn)
            self.assertEqual([r["id"] for r in rows], SUFFICIENCY_IDS[tid] + ["H1", "H2", "H3"], tid)
            self.assertEqual(defn["research"]["order"], REQ_ORDER[tid], tid)
        drug = self.defs["drug"]["sufficiency"]["efficacy"]
        self.assertEqual((drug[0]["check"], drug[0]["source_types"]), ("sources", ["label"]))
        self.assertIn("必須", drug[0]["label"])
        self.assertIn("略称", self.defs["term"]["sufficiency"]["efficacy"][1]["label"])
        self.assertIn("感度", self.defs["test"]["sufficiency"]["efficacy"][0]["label"])
        self.assertIn("原文", self.defs["paper"]["sufficiency"]["efficacy"][0]["label"])
        self.assertIn("指定難病", self.defs["disease"]["sufficiency"]["efficacy"][0]["label"])
        self.assertIn("日本の資料", self.defs["daily"]["sufficiency"]["efficacy"][0]["label"])
        for tid in ("term", "criteria"):
            self.assertTrue(all(r.get("not_applicable") for r in types.sufficiency_items(self.defs[tid])
                                if r["axis"] == "harm"))

    def test_lanes_match_req_10_4_and_config(self):
        light = set(h.CONFIG["lanes"]["L1"]["types"])
        standard = set(h.CONFIG["lanes"]["L2"]["types"])
        for tid, defn in self.defs.items():
            self.assertEqual(defn["lane"], "light" if tid in ("term", "daily") else "standard", tid)
            self.assertIn(tid, light if defn["lane"] == "light" else standard)

    def test_rule_classification_of_representative_queries(self):
        cases = {"PMID: 25476430": "paper", "進行性核上性麻痺": "disease", "MSA とは": "term",
                 "パーキンソン病は遺伝しますか": "daily", "サフィナミド": "drug", "DAT スキャン": "test",
                 h.data.CQ_TEXT: "cq", h.data.CR_TEXT: "criteria",
                 "10.1056/NEJMoa1234567": "paper", "多系統萎縮症の略称は？": "term"}
        for text, expected in cases.items():
            with self.subTest(text):
                self.assertEqual(types.classify_by_rules(text, self.defs)[0], expected)

    def test_rules_do_not_collide_on_m1_inputs(self):
        # Inputs the M1 tests rely on stay undecided or keep their M1 type.
        self.assertEqual(types.classify_by_rules("レボドパについて", self.defs), (None, []))
        self.assertEqual(types.classify_by_rules("レボドパと診断について", self.defs), (None, []))
        self.assertEqual(types.classify_by_rules("心房細動にDOACはワルファリンより有効か", self.defs)[0], "cq")
        self.assertEqual(types.classify_by_rules("パーキンソン病のMDS診断基準を知りたい", self.defs)[0], "criteria")
        # an ambiguous input is left to the model
        decided, candidates = types.classify_by_rules("脳MRIで異常がなければパーキンソン病ですか", self.defs)
        self.assertIsNone(decided)
        self.assertEqual(set(candidates), {"daily", "test"})

    def test_intake_accepts_registered_types_only(self):
        for tid in ALL:
            self.assertEqual(intake.validate("問い", type=tid)["type"], tid)
        with self.assertRaises(ValueError):
            intake.validate("問い", type="unknown_type")


class TypeValidationM2Tests(unittest.TestCase):
    def setUp(self):
        self.defs = {t: self._raw(t) for t in ("drug", "term", "disease")}

    @staticmethod
    def _raw(type_id):
        with (util.ROOT / f"templates/types/{type_id}.toml").open("rb") as handle:
            return tomllib.load(handle)

    def errors(self, type_id, mutate):
        defn = copy.deepcopy(self.defs[type_id])
        mutate(defn)
        return types.validate_type(defn, h.CONFIG)

    def test_rejects_violations(self):
        def set_order(order):
            def go(d):
                d["research"]["order"] = order
                d["research"]["steps"] = [dict(d["research"]["steps"][0], step=s) for s in order]
            return go
        cases = {
            ("drug", "rest not ascending"): set_order([5, 3, 1]),
            ("term", "anchor not first"): set_order([1, 0]),
            ("drug", "unknown check"): lambda d: d["sufficiency"]["efficacy"][0].update(check="guess"),
            ("drug", "sources without source_types"): lambda d: d["sufficiency"]["efficacy"][0].pop("source_types"),
            ("term", "tier X counted"): lambda d: d["sufficiency"]["efficacy"][0].update(tiers=["A", "X"]),
            ("term", "claims check without query"): lambda d: d["sufficiency"]["efficacy"][0].pop("query"),
            ("term", "item id like harm"): lambda d: d["sufficiency"]["efficacy"][0].update(id="H9"),
            ("term", "item step outside order"): lambda d: d["sufficiency"]["efficacy"][0].update(step=9),
            ("term", "pico check without pico"): lambda d: d["sufficiency"]["efficacy"][0].update(check="pico_tier_a"),
            ("disease", "follow step outside order"): lambda d: d["research"]["follow"][0].update(step=4),
            ("disease", "follow without reason"): lambda d: d["research"]["follow"][0].pop("reason"),
            ("disease", "scope limits not int"): lambda d: d["research"]["scope"].update(
                source_type_limits={"insurance": "1"}),
            ("disease", "unknown chapter"): lambda d: d["chapters"].update(intro="はじめに"),
            ("drug", "detect with fixed intervention"): lambda d: d.update(
                intervention_detect={"entity_types": ["drug"]}),
            ("term", "anchor without default query"): lambda d: d["research"]["steps"][0].pop("default_query"),
            ("drug", "unknown step condition"): lambda d: d["research"]["steps"][0].update(when="always"),
            ("drug", "bad depth"): lambda d: d.update(research_depth="deep"),
        }
        for (tid, name), mutate in cases.items():
            with self.subTest(name):
                self.assertTrue(self.errors(tid, mutate), name)


class NewTypeByFileTests(unittest.TestCase):
    """R-7-16 / §4.2: one more definition file, no code change -> loaded, classified, budgeted, checked."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.types_dir = self.dir / "types"
        self.types_dir.mkdir()
        for path in (util.ROOT / "templates/types").glob("*.toml"):
            (self.types_dir / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        text = (util.ROOT / "templates/types/term.toml").read_text(encoding="utf-8")
        text = text.replace('id = "term"', 'id = "sign"').replace('name = "用語・略称"', 'name = "徴候（試験用）"')
        start = text.index("[classify]")
        end = text.index("[[slots]]")
        text = text[:start] + ('[classify]\npatterns = ["徴候$"]\nkeywords = ["徴候"]\n'
                               'negative_keywords = []\n\n') + text[end:]
        (self.types_dir / "sign.toml").write_text(text, encoding="utf-8")

    def test_new_type_works_from_its_file_alone(self):
        defs = types.load_all(self.types_dir, config=h.CONFIG)
        self.assertIn("sign", defs)
        self.assertEqual(types.classify_by_rules("ジャクソン徴候", defs)[0], "sign")
        self.assertEqual(intake.validate("ジャクソン徴候", type="sign", types_dir=self.types_dir)["type"], "sign")
        with self.assertRaises(ValueError):
            intake.validate("ジャクソン徴候", type="sign")          # not in the real registry

        case = copy.deepcopy(m2.TERM)
        case["classify"]["type"] = "sign"
        case["classify"]["type_candidates"] = [{"type": "sign", "reason": "試験"}]
        services = m2.services(self.dir, case)
        services.extra["types_dir"] = self.types_dir
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": "ジャクソン徴候"}, services)
        s1 = ctx.run("S1", s1_classify.run)
        self.assertEqual((s1["type"], s1["type_decided_by"]), ("sign", "rule"))
        s2 = ctx.run("S2", s2_plan.run)
        self.assertEqual(s2["order"], [0, 1, 3])                 # THIN_FIX: 2 is the scale profile's
        report = BudgetLedger(self.dir, h.CONFIG).report(ctx.job_id)
        self.assertEqual(report["limits"], {"search": 60, "fetch": 240})   # budget_ref = term (D-101)
        ctx.run("S3", s3_collect.run)
        ctx.run("S4", m2.fake_s4(case))
        s5 = ctx.run("S5", s5_sufficiency.run)
        self.assertEqual([r["id"] for r in s5["table"]],
                         ["TM1", "TM2", "TM3", "TM4", "SC1", "SC2", "SC3", "TM9", "H1", "H2", "H3"])
        self.assertEqual([r["status"] for r in s5["table"][:2]], ["pass", "pass"])


class DailyInterventionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_daily_with_a_drug_reserves_harm_and_walks_step_5(self):
        case = copy.deepcopy(m2.DAILY)
        case["classify"]["related"].append(
            {"name_ja": "レボドパ", "name_en": "levodopa", "entity_type": "drug", "aliases": [], "role": "primary"})
        services = m2.services(self.dir, case)
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": "パーキンソン病の薬を飲んでいても大丈夫ですか"},
                        services)
        ctx.run("S1", s1_classify.run)
        s2 = ctx.run("S2", s2_plan.run)
        self.assertTrue(s2["includes_intervention"])
        self.assertEqual(s2["order"], [1, 3, 5])
        self.assertTrue(s2["harm_applicable"])
        self.assertEqual(s2["budget"]["search"]["harm_reserved"], 9)          # 20% of 45 (D-101)
        self.assertTrue(any(q["purpose"] == "harm" for s in s2["steps"] for q in s["queries"]))


class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_off_topic_kept_when_the_question_asks_for_it(self):
        case = copy.deepcopy(m2.DISEASE)
        services = m2.services(self.dir, case)
        text = "進行性核上性麻痺のリハビリは保険でどう算定されるか"
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": text}, services)
        ctx.run("S1", s1_classify.run)
        s2 = ctx.run("S2", s2_plan.run)
        self.assertTrue(s2["scope"]["asked"])
        self.assertNotIn("dropped_off_topic_query:施設基準", s2["plan_fixes"])
        self.assertIn(m2.D_OFF_TOPIC_QUERY, [q["query"] for s in s2["steps"] for q in s["queries"]])

    def test_source_type_cap_when_not_asked(self):
        defn = types.load_type("drug", config=h.CONFIG)
        self.assertEqual(types.research_scope(defn)["source_type_limits"], {"insurance": 1})
        self.assertIsNone(m2.common.off_topic_keyword("添付文書 改訂", defn))
        self.assertEqual(m2.common.off_topic_keyword("疑義解釈資料の送付について", defn), "疑義解釈")


if __name__ == "__main__":
    unittest.main()
