import copy
import tempfile
import tomllib
import unittest
from pathlib import Path

from harness import types
from harness import util
from tests.fixtures_research.helpers import CONFIG

# REQ §7.5 型別標準モジュール表の cq・criteria 列（●=standard、○=conditional）
REQ_MODULES = {
    "cq": {"standard": {"pico", "trials", "effect", "certainty", "harm", "japan", "gl_compare", "counter"},
           "conditional": {"evidence_timeline", "dose", "appraisal"}},
    "criteria": {"standard": {"japan", "dx", "ddx", "test_char", "history"},
                 "conditional": {"gl_compare", "evidence_timeline", "counter"}},
}
# REQ §7.2 必須条件の読み（全型で必須 / cq は数値が結論を左右し介入を扱う / criteria は診断を扱う）
REQ_REQUIRED_SLOTS = {
    "cq": {"conclusion", "summary", "key_numbers", "japan_box", "uncertainty", "sources"},
    "criteria": {"conclusion", "summary", "japan_box", "uncertainty", "sources"},
}


class TypeFileTests(unittest.TestCase):
    def setUp(self):
        self.defs = types.load_all(config=CONFIG)

    def test_both_m1_types_validate(self):
        # M2: 8 型（WP-M2-01）。8 型の網羅は tests/test_types_m2.py が受け持つ
        self.assertTrue({"cq", "criteria"} <= set(self.defs))
        for defn in self.defs.values():
            self.assertEqual(types.validate_type(defn, CONFIG), [])

    def test_slots_follow_fixed_skeleton_and_required_set(self):
        for tid, defn in self.defs.items():
            self.assertEqual([(s["id"], s["name"]) for s in defn["slots"]], list(types.FIXED_SLOTS))
            if tid not in REQ_REQUIRED_SLOTS:
                continue
            required = {k for k, v in types.slot_requirements(defn).items() if v == "required"}
            self.assertEqual(required, REQ_REQUIRED_SLOTS[tid], tid)

    def test_modules_match_req_table(self):
        for tid, defn in self.defs.items():
            if tid not in REQ_MODULES:
                continue
            self.assertEqual(set(types.standard_modules(defn)), REQ_MODULES[tid]["standard"], tid)
            conditional = types.conditional_modules(defn)
            self.assertEqual(set(conditional), REQ_MODULES[tid]["conditional"], tid)
            self.assertTrue(all(c.strip() for c in conditional.values()))

    def test_sufficiency_items(self):
        cq = [(r["id"], r["axis"]) for r in types.sufficiency_items(self.defs["cq"])]
        self.assertEqual(cq, [("E1", "efficacy"), ("E2", "efficacy"), ("E3", "efficacy"),
                              ("H1", "harm"), ("H2", "harm"), ("H3", "harm")])
        cr = types.sufficiency_items(self.defs["criteria"])
        # THIN_FIX (D-102/D-103): C4 international/validation, C5 the original, C9 the source floor
        self.assertEqual([r["id"] for r in cr], ["C1", "C2", "C3", "C4", "C5", "C9", "H1", "H2", "H3"])
        self.assertIn("原典", cr[0]["label"])
        self.assertIn("指定難病", cr[1]["label"])
        self.assertIn("原表", cr[2]["label"])
        self.assertTrue(all(r.get("not_applicable") for r in cr if r["axis"] == "harm"))

    def test_budgets_come_from_config(self):
        for tid, defn in self.defs.items():
            self.assertEqual(types.budget_for(defn, CONFIG), CONFIG["budgets"][tid])
            for key in ("searches", "fetches", "harm_percent"):
                self.assertNotIn(key, defn)

    def test_research_order(self):
        self.assertEqual(self.defs["cq"]["research"]["order"], [1, 2, 3, 4, 5])
        self.assertEqual(self.defs["criteria"]["research"]["order"], [1, 2, 3, 4])
        self.assertEqual(self.defs["cq"]["lane"], "standard")
        self.assertEqual(self.defs["cq"]["status"], "official")
        self.assertEqual(self.defs["cq"]["use_count"], 0)

    def test_rule_classification(self):
        self.assertEqual(types.classify_by_rules("パーキンソン病のMDS診断基準を知りたい", self.defs)[0], "criteria")
        self.assertEqual(types.classify_by_rules("心房細動にDOACはワルファリンより有効か", self.defs)[0], "cq")
        decided, candidates = types.classify_by_rules("レボドパについて", self.defs)
        self.assertIsNone(decided)
        self.assertEqual(candidates, [])


class TypeValidationTests(unittest.TestCase):
    def setUp(self):
        with (util.ROOT / "templates/types/cq.toml").open("rb") as handle:
            self.cq = tomllib.load(handle)

    def errors(self, mutate):
        defn = copy.deepcopy(self.cq)
        mutate(defn)
        return types.validate_type(defn, CONFIG)

    def test_rejects_violations(self):
        cases = {
            "slot order": lambda d: d["slots"].reverse(),
            "always-required slot": lambda d: d["slots"][0].update(requirement="optional"),
            "budget numbers in file": lambda d: d.update(searches=[1, 2]),
            "unknown budget": lambda d: d.update(budget_ref="nope"),
            "conditional module w/o condition": lambda d: d["modules"][-1].pop("condition"),
            "fixed module listed": lambda d: d["modules"].append({"id": "sources", "use": "standard"}),
            "harm n/a with intervention": lambda d: d["sufficiency"].update(harm_not_applicable=True, harm=[]),
            "descending order": lambda d: d["research"].update(order=[2, 1]),
            "bad lane": lambda d: d.update(lane="fast"),
            "PICO items": lambda d: d["sufficiency"]["efficacy"].pop(),
        }
        for name, mutate in cases.items():
            with self.subTest(name):
                self.assertTrue(self.errors(mutate))

    def test_load_rejects_mismatched_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = (util.ROOT / "templates/types/cq.toml").read_text(encoding="utf-8")
            Path(tmp, "other.toml").write_text(text, encoding="utf-8")
            with self.assertRaises(types.TypeDefinitionError):
                types.load_type("other", tmp)
            with self.assertRaises(types.TypeDefinitionError):
                types.load_type("missing", tmp)

    def test_provisional_stub(self):
        defn = types.make_provisional("cq_like", "仮の型", "説明", base=self.cq)
        self.assertEqual(defn["status"], "provisional")
        with self.assertRaises(NotImplementedError):
            types.register_provisional(defn, data_dir=".", reason="M2")


if __name__ == "__main__":
    unittest.main()
