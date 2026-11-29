"""WP-M2-03: provisional types - building from a proposal, storage, type ledger, promotion.

No model, no network; every file goes to a temporary data directory.
"""

import copy
import tempfile
import threading
import tomllib
import unittest
from pathlib import Path

from harness import types as T
from harness import util
from harness.config import load_config

CONFIG = load_config(util.ROOT / "config" / "sfmh.toml")
NOW = "2026-11-29T10:00:00+09:00"


def proposal(base: dict, **changes) -> dict:
    """A valid proposal derived from `base` (the shape S1's schema asks the model for)."""
    value = {
        "slug": "rehabilitation-method",
        "name": "リハビリテーションの方法",
        "description": "疾患のリハビリテーションの内容・開始時期・効果を、日本のガイドラインを起点に整理する。",
        "base": base["id"],
        "typical_inputs": ["パーキンソン病のリハビリはいつから始めるか"],
        "keywords": ["リハビリ", "リハビリテーション"],
        "research_depth": "medium",
        "slots": [{"id": s["id"], "name": s["name"], "requirement": s["requirement"],
                   "condition": s.get("condition")} for s in base["slots"]],
        "modules": [{"id": "course", "use": "standard", "condition": None},
                    {"id": "tx_overview", "use": "standard", "condition": None},
                    {"id": "harm", "use": "conditional", "condition": "運動療法の有害事象の資料を取得できた場合"}],
    }
    value.update(changes)
    return value


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.defs = T.load_all(config=CONFIG)
        self.base = self.defs["disease"]

    def test_valid_proposal_keeps_skeleton_budget_lane_and_research_of_base(self):
        defn, notes = T.build_provisional(proposal(self.base), base=self.base, config=CONFIG)
        self.assertEqual(notes, [])
        self.assertEqual(defn["id"], "prov_rehabilitation_method")
        self.assertEqual((defn["status"], defn["use_count"], defn["lane"]), ("provisional", 0, "standard"))
        self.assertEqual(defn["budget_ref"], "disease")           # no new budget numbers
        self.assertEqual(defn["base_type"], "disease")
        self.assertEqual(defn["sufficiency"], self.base["sufficiency"])
        self.assertEqual(defn["research"], self.base["research"])
        self.assertEqual([(s["id"], s["name"]) for s in defn["slots"]], list(T.FIXED_SLOTS))
        self.assertEqual(T.standard_modules(defn), ["course", "tx_overview"])
        self.assertEqual(defn["classify"], {"keywords": ["リハビリ", "リハビリテーション"]})
        self.assertEqual(T.validate_type(defn, CONFIG), [])

    def test_provisional_ids_never_collide_with_official_ids(self):
        for tid in self.defs:
            self.assertFalse(T.is_provisional_id(tid))
            self.assertNotEqual(T.provisional_id(tid), tid)
            self.assertTrue(T.provisional_id(tid).startswith("prov_"))
        self.assertEqual(T.provisional_id("prov_x-y"), "prov_x_y")
        with self.assertRaises(T.TypeDefinitionError):
            T.provisional_id("リハビリ")                         # nothing ASCII left

    def test_reordered_slots_are_rejected(self):
        p = proposal(self.base)
        p["slots"][1], p["slots"][2] = p["slots"][2], p["slots"][1]
        with self.assertRaisesRegex(T.TypeDefinitionError, "REQ §7.2 order"):
            T.build_provisional(p, base=self.base, config=CONFIG)

    def test_renamed_slot_is_rejected(self):
        p = proposal(self.base)
        p["slots"][0]["name"] = "まとめ"
        with self.assertRaisesRegex(T.TypeDefinitionError, "slots.conclusion: name"):
            T.build_provisional(p, base=self.base, config=CONFIG)

    def test_always_required_slot_cannot_become_optional(self):
        for sid in T.ALWAYS_REQUIRED_SLOTS:
            p = proposal(self.base)
            next(s for s in p["slots"] if s["id"] == sid)["requirement"] = "optional"
            with self.assertRaisesRegex(T.TypeDefinitionError, f"slots.{sid}: required"):
                T.build_provisional(p, base=self.base, config=CONFIG)

    def test_dropping_a_slot_is_rejected(self):
        p = proposal(self.base)
        p["slots"] = [s for s in p["slots"] if s["id"] != "uncertainty"]
        with self.assertRaises(T.TypeDefinitionError):
            T.build_provisional(p, base=self.base, config=CONFIG)

    def test_gate_budget_lane_and_status_items_are_rejected(self):
        for extra in ({"gates": {"G4": False}}, {"skip_checks": ["MC-14"]}, {"disclosure": {"a": False}},
                      {"searches": [50, 60]}, {"harm_percent": 0}, {"lane": "light"},
                      {"status": "official"}, {"budget_ref": "cq"}, {"sufficiency": {}}):
            p = dict(proposal(self.base), **extra)
            with self.assertRaisesRegex(T.TypeDefinitionError, "outside REQ §4.2", msg=str(extra)):
                T.build_provisional(p, base=self.base, config=CONFIG)
        p = proposal(self.base)
        p["slots"][0]["gate"] = "off"
        with self.assertRaisesRegex(T.TypeDefinitionError, "slots.conclusion: items outside"):
            T.build_provisional(p, base=self.base, config=CONFIG)

    def test_unknown_and_fixed_modules_are_dropped_and_noted(self):
        p = proposal(self.base)
        p["modules"] += [{"id": "exercise_plan", "use": "standard", "condition": None},
                         {"id": "sources", "use": "standard", "condition": None},
                         {"id": "course", "use": "standard", "condition": None}]
        defn, notes = T.build_provisional(p, base=self.base, config=CONFIG)
        ids = [m["id"] for m in defn["modules"]]
        self.assertEqual(ids, ["course", "tx_overview", "harm"])
        self.assertEqual(len(notes), 3)
        self.assertTrue(any("exercise_plan" in n for n in notes))
        # nothing known left -> invalid definition (modules must not be empty)
        p["modules"] = [{"id": "exercise_plan", "use": "standard", "condition": None}]
        with self.assertRaisesRegex(T.TypeDefinitionError, "modules"):
            T.build_provisional(p, base=self.base, config=CONFIG)

    def test_conditional_module_needs_condition_and_depth_must_be_known(self):
        p = proposal(self.base)
        p["modules"][2]["condition"] = None
        with self.assertRaisesRegex(T.TypeDefinitionError, "adoption condition"):
            T.build_provisional(p, base=self.base, config=CONFIG)
        with self.assertRaisesRegex(T.TypeDefinitionError, "research_depth"):
            T.build_provisional(proposal(self.base, research_depth="deep"), base=self.base, config=CONFIG)

    def test_base_must_be_official_and_match(self):
        with self.assertRaisesRegex(T.TypeDefinitionError, "base"):
            T.build_provisional(dict(proposal(self.base), base="cq"), base=self.base, config=CONFIG)
        prov = dict(copy.deepcopy(self.base), status="provisional")
        with self.assertRaisesRegex(T.TypeDefinitionError, "official"):
            T.build_provisional(proposal(self.base), base=prov, config=CONFIG)

    def test_toml_round_trip_for_every_type(self):
        for tid, defn in self.defs.items():
            self.assertEqual(tomllib.loads(T.dump_toml(defn, header="見出し")), defn, tid)
        built, _ = T.build_provisional(proposal(self.base), base=self.base, config=CONFIG)
        self.assertEqual(tomllib.loads(T.dump_toml(built)), built)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.base = T.load_type("disease", config=CONFIG)
        self.defn, _ = T.build_provisional(proposal(self.base), base=self.base, config=CONFIG)

    def create(self, job="job_a", **kw):
        return T.create_provisional(self.defn, data_dir=self.dir, job_id=job, check="既存型で足りない",
                                    config=CONFIG, now=NOW, **kw)

    def test_settings_come_from_config(self):
        self.assertEqual(T.provisional_dir(self.dir, CONFIG), self.dir / CONFIG["types"]["provisional_dir"])
        self.assertEqual(T.ledger_path(self.dir, CONFIG), self.dir / CONFIG["types"]["ledger_file"])
        self.assertEqual(CONFIG["types"]["provisional_promotion_uses"], 2)

    def test_create_writes_definition_and_ledger(self):
        result = self.create(notes=["未知のモジュール 'x' を落とした"])
        self.assertTrue(result["created"])
        self.assertEqual((result["use_count"], result["status"], result["promoted"]), (1, "provisional", False))
        path = T.provisional_dir(self.dir, CONFIG) / "prov_rehabilitation_method.toml"
        self.assertTrue(path.exists())
        self.assertEqual(list(path.parent.glob(".tmp-*")), [])    # temp name renamed away
        loaded = T.load_provisional("prov_rehabilitation_method", self.dir, config=CONFIG)
        self.assertEqual(loaded["use_count"], 1)
        self.assertEqual(loaded["name"], "リハビリテーションの方法")
        rows = T.read_ledger(self.dir, CONFIG)
        self.assertEqual([r["event"] for r in rows], ["create"])
        row = rows[0]
        self.assertEqual((row["at"], row["job_id"], row["type_id"]), (NOW, "job_a", "prov_rehabilitation_method"))
        self.assertEqual(row["check"], "既存型で足りない")
        self.assertEqual(row["summary"]["standard_modules"], ["course", "tx_overview"])
        self.assertEqual(row["summary"]["research_depth"], "medium")
        self.assertIn("conclusion", row["summary"]["required_slots"])
        self.assertEqual(row["notes"], ["未知のモジュール 'x' を落とした"])
        # visible to the type registry of S1 (official + provisional)
        merged = T.load_all_with_provisional(data_dir=self.dir, config=CONFIG)
        self.assertIn("prov_rehabilitation_method", merged)
        self.assertIn("cq", merged)
        self.assertNotIn("prov_rehabilitation_method", T.registered_types())   # S0's list unchanged

    def test_promoted_on_second_distinct_job_not_on_rerun(self):
        self.create("job_a")
        again = T.record_use("prov_rehabilitation_method", data_dir=self.dir, job_id="job_a",
                             config=CONFIG, now=NOW)
        self.assertEqual((again["counted"], again["use_count"], again["status"]), (False, 1, "provisional"))
        second = T.record_use("prov_rehabilitation_method", data_dir=self.dir, job_id="job_b",
                              config=CONFIG, now=NOW)
        self.assertEqual((second["counted"], second["use_count"], second["promoted"], second["status"]),
                         (True, 2, True, "official"))
        loaded = T.load_provisional("prov_rehabilitation_method", self.dir, config=CONFIG)
        self.assertEqual((loaded["status"], loaded["use_count"]), ("official", 2))
        third = T.record_use("prov_rehabilitation_method", data_dir=self.dir, job_id="job_c",
                             config=CONFIG, now=NOW)
        self.assertEqual((third["use_count"], third["promoted"]), (3, False))
        events = [(r["event"], r["job_id"]) for r in T.read_ledger(self.dir, CONFIG)]
        self.assertEqual(events, [("create", "job_a"), ("use", "job_b"), ("promote", "job_b"),
                                  ("use", "job_c")])

    def test_same_id_from_another_job_is_a_use_not_a_second_creation(self):
        self.create("job_a")
        other = dict(copy.deepcopy(self.defn), description="別の説明")
        result = T.create_provisional(other, data_dir=self.dir, job_id="job_b", check="c", config=CONFIG)
        self.assertFalse(result["created"])
        self.assertTrue(result["promoted"])
        self.assertNotEqual(T.load_provisional(self.defn["id"], self.dir, config=CONFIG)["description"], "別の説明")
        self.assertEqual([r["event"] for r in T.read_ledger(self.dir, CONFIG)], ["create", "use", "promote"])

    def test_check_and_reject_lines(self):
        T.record_check(data_dir=self.dir, job_id="job_a", check="疾患概念＋治療の概観で足りる", sufficient=True,
                       existing_type="disease", config=CONFIG, now=NOW)
        T.record_reject(data_dir=self.dir, job_id="job_a", errors="slots: order", proposal_name="x",
                        base="disease", config=CONFIG, now=NOW)
        rows = T.read_ledger(self.dir, CONFIG)
        self.assertEqual([(r["event"], r.get("sufficient")) for r in rows], [("check", True), ("reject", None)])
        self.assertEqual(rows[0]["existing_type"], "disease")

    def test_writes_need_an_explicit_data_dir(self):
        with self.assertRaises(ValueError):
            T.record_check(data_dir=None, job_id="job_a", check="c", sufficient=True, existing_type="cq",
                           config=CONFIG)

    def test_load_type_finds_provisional_by_id_alone(self):
        """S7 / S10 call load_type(type_id) without a data directory."""
        self.create()
        T.remember_data_dir(self.dir)
        self.assertEqual(T.load_type("prov_rehabilitation_method", config=CONFIG)["status"], "provisional")

    def test_broken_provisional_file_is_skipped_by_the_registry(self):
        self.create()
        folder = T.provisional_dir(self.dir, CONFIG)
        (folder / "prov_broken.toml").write_text("id = 'prov_broken'\n", encoding="utf-8")
        self.assertEqual(sorted(T.load_provisional_all(self.dir, config=CONFIG)), ["prov_rehabilitation_method"])

    def test_concurrent_jobs_do_not_corrupt_ledger_or_definition(self):
        errors = []

        def worker(job):
            try:
                T.create_provisional(self.defn, data_dir=self.dir, job_id=job, check="c", config=CONFIG)
                T.record_use(self.defn["id"], data_dir=self.dir, job_id=job, config=CONFIG)
            except Exception as exc:  # noqa: BLE001 - reported below
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(f"job_{i}",)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        rows = T.read_ledger(self.dir, CONFIG)
        raw = T.ledger_path(self.dir, CONFIG).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(rows), len(raw))                     # every line is whole JSON
        events = [r["event"] for r in rows]
        self.assertEqual(events.count("create"), 1)
        self.assertEqual(events.count("use"), 7)
        self.assertEqual(events.count("promote"), 1)
        loaded = T.load_provisional(self.defn["id"], self.dir, config=CONFIG)
        self.assertEqual((loaded["use_count"], loaded["status"]), (8, "official"))


if __name__ == "__main__":
    unittest.main()
