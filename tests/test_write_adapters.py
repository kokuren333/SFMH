"""Adapters to neighbouring WPs' data shapes (type definitions WP-M1-04, S5 table)."""

import unittest

from harness.write import disclosure as D
from harness.write import modules as M
from tests.fixtures_write import world as W


class AdapterTests(unittest.TestCase):
    def test_fixture_type_rules(self):
        cq = M.slot_rules(W.type_def("cq"))
        self.assertEqual(cq["key_numbers"], "required")
        self.assertEqual(cq["caveats"], "required")
        self.assertEqual(cq["cards"], "conditional")
        std, cond = M.module_rules(W.type_def("cq"))
        self.assertEqual(std, ["pico", "trials", "effect", "certainty", "harm", "japan", "gl_compare", "counter"])
        self.assertEqual(sorted(cond), ["appraisal", "dose", "evidence_timeline"])
        crit = M.slot_rules(W.type_def("criteria"))
        self.assertEqual(crit["key_numbers"], "conditional")
        self.assertFalse(D.japan_approval_applicable(W.type_def("criteria")))
        self.assertTrue(D.japan_approval_applicable(W.type_def("cq")))

    def test_real_type_definitions_when_present(self):
        try:
            from harness import types as T
            defs = {t: T.load_type(t) for t in ("cq", "criteria")}
        except Exception as exc:  # noqa: BLE001
            self.skipTest(f"templates/types not available: {exc}")
        for tid, defn in defs.items():
            rules = M.slot_rules(defn)
            self.assertEqual(set(rules), {"conclusion", "glossary", "summary", "key_numbers", "japan_box",
                                          "caveats", "cards", "sources"})
            for slot, req in T.slot_requirements(defn).items():
                slot = M.SLOT_ALIASES.get(slot, slot)
                if slot not in M.ALWAYS_REQUIRED:
                    self.assertEqual(rules[slot], req, (tid, slot))
            std, cond = M.module_rules(defn)
            self.assertEqual(std, T.standard_modules(defn))
            self.assertEqual(set(cond), set(T.conditional_modules(defn)))

    def test_harm_section_from_s5_table(self):
        s5 = {"table": [
            {"id": "E1", "axis": "efficacy", "status": "pass", "note": ""},
            {"id": "H1", "axis": "harm", "status": "pass", "note": "", "shortfall": None},
            {"id": "H2", "axis": "harm", "status": "fail", "note": "", "shortfall": "PMDA の安全性情報を確認していない"},
            {"id": "H3", "axis": "harm", "status": "not_applicable", "note": "SR なし"}],
            "harm_not_applicable": False, "counter_evidence": {"searched": True, "found": False}}
        e = D.harm_section(s5)
        self.assertTrue(e["applicable"])
        self.assertEqual([(i["id"], i["passed"]) for i in e["items"]], [("H1", True), ("H2", False), ("H3", None)])
        self.assertEqual(D.harm_unmet({"e": e})[0]["note"], "PMDA の安全性情報を確認していない")
        self.assertEqual(D.counter_section(s5), {"searched": True, "found": False, "note": ""})
        na = D.harm_section({"table": [], "harm_not_applicable": True})
        self.assertFalse(na["applicable"])
        self.assertEqual(D.harm_unmet({"e": na}), [])

    def test_freshness_labels(self):
        base = {"retrieved_at": "2026-11-20T10:00:00+09:00"}
        self.assertEqual(D.freshness_label(dict(base, freshness={"state": "verified_latest",
                                                                 "checked_at": "2026-11-20T10:00:00+09:00"}))[0],
                         "unpatrolled")
        self.assertEqual(D.freshness_label(dict(base, freshness={"state": "verified_latest",
                                                                 "checked_at": "2026-11-26T10:00:00+09:00"}))[1],
                         "最新確認済み（2026-11-26）")
        self.assertEqual(D.freshness_label(dict(base, freshness={"state": "unknown"}))[1], "鮮度不明")
        self.assertEqual(D.freshness_label(dict(base, freshness={"state": "newer_available"}))[1], "新版あり")

    def test_misread_flags(self):
        claim = {"misread": {"subgroup": "65歳以上", "analysis_set": "per-protocol", "endpoint_kind": "surrogate",
                             "prespecified": "post-hoc", "interim": "interim"}}
        self.assertEqual(M.misread_flags(claim), ["サブグループ解析", "PP 解析", "代替エンドポイント",
                                                  "post-hoc 解析", "中間解析"])
        quiet = {"misread": {"subgroup": "not_applicable", "analysis_set": "ITT", "endpoint_kind": "clinical",
                             "prespecified": "prespecified", "interim": "final"}}
        self.assertEqual(M.misread_flags(quiet), [])


if __name__ == "__main__":
    unittest.main()
