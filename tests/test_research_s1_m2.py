"""WP-M2-03: S1 classification over the 8 types and provisional types (fake models, temp data dir).

- rules decide each type's typical input; ambiguous inputs go to the model
- the classifier prompt lists the types from their definitions (provisional ones included)
- 「どの型にも合わない」 -> fit check line in the type ledger -> a provisional type from a valid
  proposal, or the existing / base type when the proposal is not adopted
- a second job that uses the provisional type promotes it; a re-run of the same job does not
- provisional types do not relax the skeleton (D-37 / required slots) or disclosure (a) checks
"""

import copy
import tempfile
import unittest
from pathlib import Path

from harness import types as T
from harness import util
from harness.research import common, s1_classify
from harness.write import disclosure as D
from harness.write import modules as M
from harness.write import render as R
from harness.write import structure_checks as SC
from tests.fixtures_research import data
from tests.fixtures_research import helpers as h

CONFIG = h.CONFIG
REHAB_TEXT = "パーキンソン病の運動療法プログラムを自宅で続ける工夫"
REHAB_TEXT_2 = "パーキンソン病のリハビリテーションは自宅でも続けられるか"

TYPICAL = {   # one typical input per type that the type's own rules decide (REQ §4.1 典型入力)
    "cq": data.CQ_TEXT,
    "paper": "PMID: 25476430",
    "disease": "パーキンソン病",
    "term": "ALS とは",
    "daily": "パーキンソン病は遺伝しますか",
    "criteria": data.CR_TEXT,
    "drug": "プラミペキソール",
    "test": "DaTscan の感度",
}


def entity(name, etype="concept", en=None):
    return {"name_ja": name, "name_en": en, "entity_type": etype, "aliases": []}


def classify_out(type_id, candidates=(), title="パーキンソン病の自宅での運動療法", slug="pd-home-exercise"):
    return {"type": type_id,
            "type_candidates": [{"type": t, "reason": "近い"} for t in candidates],
            "title": title, "slug": slug,
            "subject": entity("パーキンソン病", "disease", "Parkinson's disease"),
            "related": [dict(entity("運動療法", "procedure"), role="primary")],
            "pico": None}


def rehab_proposal(base, **changes):
    value = {
        "slug": "rehabilitation-method", "name": "リハビリテーションの方法",
        "description": "疾患のリハビリテーションの内容・開始時期・続け方を、日本のガイドラインを起点に整理する。",
        "base": base["id"], "typical_inputs": ["パーキンソン病のリハビリはいつから始めるか"],
        "keywords": ["リハビリテーション", "運動療法"], "research_depth": "medium",
        "slots": [{"id": s["id"], "name": s["name"], "requirement": s["requirement"],
                   "condition": s.get("condition")} for s in base["slots"]],
        "modules": [{"id": "course", "use": "standard", "condition": None},
                    {"id": "tx_overview", "use": "standard", "condition": None},
                    {"id": "harm", "use": "conditional", "condition": "運動療法の有害事象の資料を取得できた場合"}],
    }
    value.update(changes)
    return value


def fit(existing="disease", sufficient=False, proposal=None, check="疾患概念＋治療の概観では運動療法の続け方を扱えない"):
    return {"existing_type": existing, "sufficient": sufficient, "check": check, "proposal": proposal}


class S1M2Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.disease = T.load_type("disease", config=CONFIG)

    def ctx(self, text, responses, *, job_id=None):
        runner = h.PromptRunner(responses)
        services = h.make_services(self.dir, models=runner)
        ctx = h.FakeCtx(self.dir, job_id or util.new_id("job"), {"text": text, "input_kind": "text"}, services)
        return ctx, runner

    def ledger(self):
        return T.read_ledger(self.dir, CONFIG)


class RuleClassificationTests(S1M2Base):
    def test_each_type_typical_input_is_decided_by_rules(self):
        defs = T.load_all(config=CONFIG)
        self.assertEqual(sorted(TYPICAL), sorted(defs))
        for type_id, text in TYPICAL.items():
            decided, candidates = T.classify_by_rules(text, defs)
            self.assertEqual(decided, type_id, f"{type_id}: {text} -> {candidates}")

    def test_typical_inputs_through_s1_are_decided_by_rule(self):
        for type_id, text in TYPICAL.items():
            ctx, _ = self.ctx(text, {"research_classify": [classify_out(type_id)]})
            out = ctx.run("S1", s1_classify.run)
            self.assertEqual((out["type"], out["type_decided_by"]), (type_id, "rule"), text)
            self.assertFalse(out["type_low_confidence"])
            self.assertIsNone(out["provisional_check"])
        self.assertEqual(self.ledger(), [])                       # no provisional activity at all

    def test_ambiguous_input_goes_to_model_and_records_candidates(self):
        text = "DaTscan とは"
        decided, candidates = T.classify_by_rules(text, T.load_all(config=CONFIG))
        self.assertIsNone(decided)
        self.assertEqual(sorted(candidates), ["term", "test"])
        ctx, runner = self.ctx(text, {"research_classify": [classify_out("test", ["test", "term"])]})
        out = ctx.run("S1", s1_classify.run)
        self.assertEqual((out["type"], out["type_decided_by"]), ("test", "model"))
        self.assertTrue(out["type_low_confidence"])
        self.assertEqual(sorted(out["type_candidates"]), ["term", "test"])
        self.assertEqual(runner.calls[0]["variables"]["fixed_type"], "（未決定）")

    def test_prompt_lists_types_from_definitions(self):
        ctx, runner = self.ctx("DaTscan とは", {"research_classify": [classify_out("test", ["term"])]})
        ctx.run("S1", s1_classify.run)
        call = runner.calls[0]
        self.assertTrue(call["prompt"] == "research_classify")
        rendered = call["rendered"]
        for type_id, defn in T.load_all(config=CONFIG).items():
            self.assertIn(f"`{type_id}`: {defn['name']}", rendered)
            self.assertIn(defn["description"], rendered)
        self.assertIn("`none`", rendered)
        self.assertNotIn("{{", rendered)

    def test_model_none_is_overruled_by_rule(self):
        ctx, runner = self.ctx("パーキンソン病", {"research_classify": [classify_out("none", ["disease"])]})
        out = ctx.run("S1", s1_classify.run)
        self.assertEqual((out["type"], out["type_decided_by"]), ("disease", "rule"))
        self.assertTrue(out["type_low_confidence"])               # the disagreement is recorded
        self.assertNotIn("none", out["type_candidates"])
        self.assertEqual(len(runner.calls), 1)                    # no fit check / proposal call
        self.assertEqual(self.ledger(), [])


class ProvisionalFlowTests(S1M2Base):
    def create_first(self, job_id=None):
        ctx, runner = self.ctx(REHAB_TEXT, {
            "research_classify": [classify_out("none", ["disease", "daily"])],
            "research_provisional": [fit(proposal=rehab_proposal(self.disease))]}, job_id=job_id)
        return ctx, runner, ctx.run("S1", s1_classify.run)

    def test_unfitting_input_creates_provisional_type_in_the_ledger(self):
        self.assertEqual(T.classify_by_rules(REHAB_TEXT, T.load_all(config=CONFIG))[0], None)
        ctx, runner, out = self.create_first()
        self.assertEqual(out["type"], "prov_rehabilitation_method")
        self.assertEqual(out["type_name"], "リハビリテーションの方法")
        self.assertEqual(out["type_decided_by"], "model")
        self.assertTrue(out["provisional_type"])
        self.assertTrue(out["dedupe_key"].startswith("prov_rehabilitation_method|"))
        self.assertIsNone(out["pico"])
        created = out["provisional_created"]                      # for the completion report (R-3-4)
        self.assertEqual((created["type_id"], created["base"]), ("prov_rehabilitation_method", "disease"))
        self.assertEqual(created["summary"]["standard_modules"], ["course", "tx_overview"])
        self.assertEqual(out["provisional_check"]["sufficient"], False)
        self.assertEqual(out["provisional_use"], {"type_id": "prov_rehabilitation_method", "use_count": 1,
                                                  "status": "provisional", "promoted": False})
        # the fit check line comes before the creation (R-4-5), both with the job ID
        rows = self.ledger()
        self.assertEqual([r["event"] for r in rows], ["check", "create"])
        self.assertEqual({r["job_id"] for r in rows}, {ctx.job_id})
        self.assertEqual(rows[0]["check"], "疾患概念＋治療の概観では運動療法の続け方を扱えない")
        self.assertEqual(rows[1]["name"], "リハビリテーションの方法")
        # second call: the fit check + proposal prompt with modules / slots / types from data
        prov_call = runner.calls[1]
        self.assertEqual((prov_call["prompt"], prov_call["role"]), ("research_provisional", "classify"))
        for mid in s1_classify.PROPOSAL_MODULE_IDS:
            self.assertIn(f"`{mid}`", prov_call["rendered"])
        for sid, name in T.FIXED_SLOTS:
            self.assertIn(f"`{sid}` {name}", prov_call["rendered"])
        self.assertNotIn("{{", prov_call["rendered"])
        # the definition is on disk and the research stages can load it
        self.assertEqual(common.load_type(ctx, out["type"])["status"], "provisional")
        self.assertEqual(T.load_type(out["type"], config=CONFIG)["base_type"], "disease")   # S10 path

    def test_second_job_promotes_rerun_of_same_job_does_not(self):
        ctx1, _, first = self.create_first()
        prov_id = first["type"]
        # re-run of the same job (redo: memo generation bumped, the model proposes again)
        ctx1.generation["S1"] += 1
        ctx1.services.models.responses["research_classify"].append(classify_out("none", ["disease"]))
        ctx1.services.models.responses["research_provisional"].append(fit(proposal=rehab_proposal(self.disease)))
        again = ctx1.run("S1", s1_classify.run)
        self.assertEqual(again["type"], prov_id)
        self.assertIsNone(again["provisional_created"])           # existing ID kept, no second creation
        self.assertEqual((again["provisional_use"]["use_count"], again["provisional_use"]["status"]),
                         (1, "provisional"))
        self.assertTrue(again["provisional_type"])
        # resume of the same generation reuses the memo: no new model call, no new ledger line
        before = len(self.ledger())
        ctx1.run("S1", s1_classify.run)
        self.assertEqual(len(self.ledger()), before)
        # another job: the classifier now sees the provisional type and picks it
        ctx2, runner2 = self.ctx(REHAB_TEXT_2, {"research_classify": [classify_out(prov_id, ["disease"])]})
        self.assertIn(f"`{prov_id}`: リハビリテーションの方法（仮型）", "".join(
            s1_classify.type_catalog(common.load_types(ctx2)).splitlines(keepends=True)))
        second = ctx2.run("S1", s1_classify.run)
        self.assertEqual(second["type"], prov_id)
        self.assertEqual(second["provisional_use"], {"type_id": prov_id, "use_count": 2, "status": "official",
                                                     "promoted": True})
        self.assertFalse(second["provisional_type"])              # official from now on
        self.assertEqual(len(runner2.calls), 1)                   # no fit check: an existing type fitted
        self.assertEqual(T.load_provisional(prov_id, self.dir, config=CONFIG)["status"], "official")
        events = [(r["event"], r["job_id"]) for r in self.ledger()]
        self.assertEqual(events[-2:], [("use", ctx2.job_id), ("promote", ctx2.job_id)])
        self.assertEqual(sum(1 for e, _ in events if e == "create"), 1)
        self.assertEqual(sum(1 for e, _ in events if e == "promote"), 1)

    def test_rules_pick_the_provisional_type_by_its_keywords(self):
        _, _, first = self.create_first()
        text = "運動療法の続け方"
        decided, _ = T.classify_by_rules(text, T.load_all_with_provisional(data_dir=self.dir, config=CONFIG))
        self.assertEqual(decided, first["type"])
        ctx2, _ = self.ctx(text, {"research_classify": [classify_out("disease")]})
        second = ctx2.run("S1", s1_classify.run)
        self.assertEqual((second["type"], second["type_decided_by"]), (first["type"], "rule"))
        self.assertTrue(second["provisional_use"]["promoted"])

    def test_sufficient_existing_type_is_used_and_check_recorded(self):
        ctx, runner = self.ctx(REHAB_TEXT, {
            "research_classify": [classify_out("none", ["disease"])],
            "research_provisional": [fit(sufficient=True, check="疾患概念＋治療の概観・臨床経過で足りる")]})
        out = ctx.run("S1", s1_classify.run)
        self.assertEqual(out["type"], "disease")
        self.assertFalse(out["provisional_type"])
        self.assertIsNone(out["provisional_created"])
        self.assertIsNone(out["provisional_use"])
        self.assertEqual(out["provisional_check"]["check"], "疾患概念＋治療の概観・臨床経過で足りる")
        self.assertEqual([(r["event"], r["sufficient"]) for r in self.ledger()], [("check", True)])
        self.assertEqual(T.list_provisional(self.dir, CONFIG), [])

    def test_invalid_proposal_is_not_adopted_and_base_type_is_used(self):
        bad = rehab_proposal(self.disease)
        bad["slots"][0], bad["slots"][2] = bad["slots"][2], bad["slots"][0]       # skeleton order changed
        ctx, _ = self.ctx(REHAB_TEXT, {"research_classify": [classify_out("none", ["daily"])],
                                       "research_provisional": [fit(existing="daily", proposal=bad)]})
        out = ctx.run("S1", s1_classify.run)
        self.assertEqual(out["type"], "disease")                  # the proposal's base
        self.assertFalse(out["provisional_type"])
        self.assertIn("REQ §7.2 order", out["provisional_check"]["rejected"])
        self.assertEqual([r["event"] for r in self.ledger()], ["check", "reject"])
        self.assertEqual(T.list_provisional(self.dir, CONFIG), [])

    def test_required_slot_made_optional_is_not_adopted(self):
        bad = rehab_proposal(self.disease)
        next(s for s in bad["slots"] if s["id"] == "uncertainty")["requirement"] = "optional"
        ctx, _ = self.ctx(REHAB_TEXT, {"research_classify": [classify_out("none")],
                                       "research_provisional": [fit(proposal=bad)]})
        out = ctx.run("S1", s1_classify.run)
        self.assertEqual(out["type"], "disease")
        self.assertIn("slots.uncertainty", out["provisional_check"]["rejected"])

    def test_schema_is_strict_shape(self):
        """Codex structured output (strict): every object lists all properties as required."""
        def walk(node, path="$"):
            types = node.get("type")
            types = [types] if isinstance(types, str) else (types or [])
            if "object" in types:
                self.assertIs(node.get("additionalProperties"), False, path)
                self.assertEqual(sorted(node["required"]), sorted(node["properties"]), path)
            for key, child in (node.get("properties") or {}).items():
                walk(child, f"{path}.{key}")
            if isinstance(node.get("items"), dict):
                walk(node["items"], f"{path}[]")
        walk(s1_classify.provisional_schema(["cq", "disease"], ["cq", "disease"]))
        walk(s1_classify.classify_schema(["cq", "disease"]))
        self.assertEqual(sorted(s1_classify.provisional_schema(["cq"], ["cq"])["properties"]["proposal"]
                                ["properties"]), sorted(T.PROPOSAL_KEYS))


class SkeletonAndDisclosureTests(S1M2Base):
    """R-4-7: a provisional type relaxes neither the skeleton nor the disclosure checks."""

    def setUp(self):
        super().setUp()
        self.prov, _ = T.build_provisional(rehab_proposal(self.disease), base=self.disease, config=CONFIG)

    def both(self, fn):
        return fn(self.disease), fn(self.prov)

    def test_required_slot_check_is_the_same(self):
        body = {"top": {slot: [] for slot in ("conclusion", "glossary", "summary", "key_numbers", "japan_box",
                                              "caveats", "cards", "sources")}}
        article = {"pages": ["top"], "citations": []}
        base, prov = self.both(lambda td: SC.check_required_slots(article, body, td))
        self.assertFalse(prov["passed"])
        self.assertEqual(base["details"], prov["details"])
        for slot in ("conclusion", "summary"):
            self.assertTrue(any(slot in d for d in prov["details"]), slot)

    def test_hand_edited_definition_still_cannot_make_always_required_slots_optional(self):
        loose = copy.deepcopy(self.prov)
        for slot in loose["slots"]:
            slot["requirement"] = "optional"
        self.assertTrue(T.validate_type(loose, CONFIG))           # the loader rejects such a file
        rules = M.slot_rules(loose)                               # and the writer / checks force them anyway
        for slot in ("conclusion", "summary", "caveats", "sources"):
            self.assertEqual(rules[slot], "required")
        body = {"top": {"conclusion": [], "summary": [], "caveats": [], "glossary": [], "key_numbers": [],
                        "japan_box": [], "cards": [], "sources": []}}
        result = SC.check_required_slots({"pages": ["top"], "citations": [{"n": 1}]}, body, loose)
        self.assertFalse(result["passed"])

    def test_d37_omitted_slot_check_is_the_same(self):
        body = {"top": {"conclusion": [{"kind": "prose", "text": "x"}], "summary": [{"kind": "prose", "text": "x"}],
                        "glossary": [], "key_numbers": [], "japan_box": [{"kind": "prose", "text": "x"}],
                        "caveats": [], "cards": [], "sources": []}}
        article = {"pages": ["top"], "citations": [{"n": 1}]}
        rendered = {"pages": {"index.html": '<section data-slot="glossary"></section>'}}
        base, prov = self.both(lambda td: SC.check_omitted_slots(article, body, rendered, td))
        self.assertFalse(prov["passed"])
        self.assertEqual(base["details"], prov["details"])
        self.assertEqual(R.omitted_slots(article, body, self.prov), R.omitted_slots(article, body, self.disease))

    def disclosure(self, type_def):
        return D.build_disclosure(
            type_id=type_def["id"], type_name=type_def["name"], provisional=M.is_provisional(type_def),
            rejected_modules=[], omitted_slots=[], counter={"searched": False, "found": None, "note": ""},
            searches=1, fetches=1, unreached=0, secondary=False, harm={"applicable": False, "note": ""})

    def test_disclosure_a_check_is_the_same_and_shows_provisional(self):
        self.assertTrue(M.is_provisional(self.prov))
        no_panel = {"pages": {"index.html": "<main></main>"}}
        base, prov = self.both(lambda td: SC.check_disclosure({"disclosure": self.disclosure(td)}, no_panel))
        self.assertFalse(prov["passed"])
        self.assertEqual(base["details"], prov["details"])
        panel = '<div data-panel="disclosure">' + "".join(
            f'<p data-disclosure="{k}"></p>' for k in D.DISCLOSURE_KEYS) + "</div>"
        ok = SC.check_disclosure({"disclosure": self.disclosure(self.prov)}, {"pages": {"index.html": panel}})
        self.assertTrue(ok["passed"], ok["details"])
        broken = self.disclosure(self.prov)
        del broken["a"]["provisional"]
        self.assertFalse(SC.check_disclosure({"disclosure": broken}, {"pages": {"index.html": panel}})["passed"])
        view = R.disclosure_view({"disclosure": self.disclosure(self.prov)}, [])
        self.assertEqual(view["a"], "リハビリテーションの方法（prov_rehabilitation_method）・仮の型で処理")
        self.assertNotIn("仮の型", R.disclosure_view({"disclosure": self.disclosure(self.disease)}, [])["a"])


if __name__ == "__main__":
    unittest.main()
