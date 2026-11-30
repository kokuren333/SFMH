"""GATE_FIX A-2 / A-3 (D-128) and A-4 (D-129): the machine decides what it can, a repair does not regress.

job_733bcc0c2c36e6c9 was GATE_BLOCKED at S9 by R-7-7 on top/key_numbers[2]: the
writer's ``absolute_unavailable`` was there in the first draft and in repair
round 1, and repair round 2 rewrote the block (for S8's number defect on it)
without it. Now the absolute-measure note is decided by the machine
(``number_postprocess``) after the first write and after every repair round, the
source wording is added beside a converted value, and a repair that breaks a
passing block is reverted (``repair_keep.revert_regressions``) unless a
stop-level item of the round targeted the block. ``check_key_numbers`` and
``check_number_presentation`` (the gate) are unchanged.
"""

import copy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness.write import draft as DR
from harness.write import number_postprocess as NPP
from harness.write import render as R
from harness.write import repair_keep as RK
from harness.write import s7_write
from harness.write import structure_checks as SC
from tests.fixtures_gate_fix import absolute_job733 as FX
from tests.fixtures_write import world as W
from tests import test_cond1fix3_repair_keeps_required as P1

PICO = (("population", "ent_p"), ("intervention", "ent_i"), ("comparator", "ent_c"), ("outcome", "ent_o"))


def claim(cid, measure, sv="sv_a", pico=PICO, *, ctype="key_number", mark=None, status="active", **numeric):
    return {"id": cid, "record_type": "claim", "claim_type": ctype, "status": status, "text": f"{cid} の主張",
            "evidence": [f"snp_{sv}"], "entities": [{"entity_id": e, "role": r} for r, e in pico],
            "misread": {"relative_or_absolute": mark} if mark else {},
            "numeric": dict({"measure": measure, "value": 0.8, "arms": []}, **numeric)}


class Ckg:
    """get / iter / claims_for_source_version over claims and one snippet per source version."""

    def __init__(self, *claims):
        self.claims = {c["id"]: c for c in claims}
        self.snippets = {}
        for c in claims:
            for s in c.get("evidence") or []:
                self.snippets[s] = {"id": s, "record_type": "snippet", "source_version_id": s[len("snp_"):],
                                    "text": c.get("snippet_text") or ""}

    def get(self, rt, rid):
        return {"claim": self.claims, "snippet": self.snippets}.get(rt, {}).get(rid)

    def iter(self, rt):
        recs = {"claim": self.claims, "snippet": self.snippets}.get(rt, {})
        for rid in sorted(recs):
            yield recs[rid]

    def claims_for_source_version(self, sv, *, active_only=False):
        return [c["id"] for c in self.iter("claim")
                if any(self.snippets[s]["source_version_id"] == sv for s in c.get("evidence") or [])]


def body_with(*blocks):
    body = DR.empty_body("cq")
    body["top"]["key_numbers"] = [copy.deepcopy(b) for b in blocks]
    return body


def kn_block(*cids, **extra):
    return dict({"type": "claim", "text": "見出し。", "claim_ids": list(cids)}, **extra)


def r77(body, ckg):
    return SC.check_key_numbers(body, ckg)


# ---------------------------------------------------------------------------
# A-2: the absolute-measure note
# ---------------------------------------------------------------------------

class AbsoluteNoteTests(unittest.TestCase):
    def test_no_candidate_sets_the_flag(self):
        ckg = Ckg(claim("c_or", "OR"), claim("c_bg", "", ctype="background"))
        body = body_with(kn_block("c_or"))
        self.assertFalse(r77(body, ckg)["passed"])
        rec = NPP.apply(body, ckg)
        block = body["top"]["key_numbers"][0]
        self.assertIs(block["absolute_unavailable"], True)
        self.assertNotIn("absolute_claim_ids", block)
        self.assertTrue(r77(body, ckg)["passed"])
        self.assertEqual(rec["absolute"], [{"where": "top/key_numbers[0]", "claim_ids": ["c_or"],
                                            "decision": "unavailable"}])
        self.assertEqual(body["meta"][NPP.META_KEY], rec)

    def test_full_match_candidate_is_put_in_absolute_claim_ids(self):
        ckg = Ckg(claim("c_rr", "RR"), claim("c_ard", "ARD"), claim("c_rate", "事象率", mark="absolute"),
                  claim("c_other_sv", "ARD", sv="sv_b"))
        body = body_with(kn_block("c_rr", absolute_unavailable=True))  # the writer's flag is not read
        rec = NPP.apply(body, ckg)
        block = body["top"]["key_numbers"][0]
        self.assertEqual(block["absolute_claim_ids"], ["c_ard", "c_rate"])
        self.assertNotIn("absolute_unavailable", block)
        self.assertTrue(r77(body, ckg)["passed"])
        self.assertEqual(rec["absolute"][0]["decision"], "ckg_absolute")
        self.assertEqual(rec["absolute"][0]["machine_added"], ["c_ard", "c_rate"])

    def test_partial_match_does_nothing_and_r77_still_fails(self):
        overall = (("population", "ent_all"),) + PICO[1:]          # the whole population, not the subgroup
        ckg = Ckg(claim("c_or", "OR"), claim("c_rate_all", "event rate", pico=overall))
        body = body_with(kn_block("c_or"))
        rec = NPP.apply(body, ckg)
        block = body["top"]["key_numbers"][0]
        self.assertNotIn("absolute_unavailable", block)
        self.assertNotIn("absolute_claim_ids", block)
        res = r77(body, ckg)
        self.assertFalse(res["passed"])
        self.assertIn("c_or", res["details"][0])
        self.assertEqual(rec["absolute"][0]["decision"], "partial_match")
        self.assertEqual(rec["absolute"][0]["partial_claim_ids"], ["c_rate_all"])

    def test_writer_flag_alone_does_not_pass(self):
        overall = (("population", "ent_all"),) + PICO[1:]
        ckg = Ckg(claim("c_or", "OR"), claim("c_rate_all", "event rate", pico=overall))
        body = body_with(kn_block("c_or", absolute_unavailable=True))
        self.assertTrue(r77(body, ckg)["passed"])                  # the gate alone still reads the flag
        NPP.apply(body, ckg)
        self.assertNotIn("absolute_unavailable", body["top"]["key_numbers"][0])
        self.assertFalse(r77(body, ckg)["passed"])

    def test_absolute_claim_listed_by_the_writer_is_used(self):
        ckg = Ckg(claim("c_rr", "RR"), claim("c_ard", "ARD", sv="sv_b"))
        body = body_with(kn_block("c_rr", absolute_claim_ids=["c_ard"], absolute_unavailable=True))
        rec = NPP.apply(body, ckg)
        block = body["top"]["key_numbers"][0]
        self.assertEqual(block["absolute_claim_ids"], ["c_ard"])
        self.assertNotIn("absolute_unavailable", block)
        self.assertEqual(rec["absolute"][0]["decision"], "draft_absolute")
        self.assertEqual(rec["absolute"][0]["machine_added"], [])

    def test_other_version_inactive_and_excluded_claims_are_no_candidates(self):
        ckg = Ckg(claim("c_rr", "RR"), claim("c_sv_b", "ARD", sv="sv_b"),
                  claim("c_old", "ARD", status="superseded"), claim("c_drop", "ARD"))
        self.assertEqual(NPP.absolute_candidates(ckg.get("claim", "c_rr"), ckg, {"c_drop"}), ([], []))
        body = body_with(kn_block("c_rr"))
        NPP.apply(body, ckg, excluded={"c_drop"})
        self.assertIs(body["top"]["key_numbers"][0]["absolute_unavailable"], True)

    def test_non_targets_are_left_alone(self):
        arm = claim("c_arm", "RR", arms=[{"label": "a", "rate": 0.05}])
        ckg = Ckg(arm, claim("c_md", "MD"), claim("c_harm", "RR", ctype="harm"))
        blocks = [kn_block("c_arm"), kn_block("c_md", absolute_unavailable=True), kn_block("c_harm"),
                  {"type": "prose", "text": "説明。"}]
        body = body_with(*blocks)
        rec = NPP.apply(body, ckg)
        self.assertEqual(body["top"]["key_numbers"], blocks)
        self.assertEqual(rec["absolute"], [])
        self.assertNotIn(NPP.META_KEY, body.get("meta") or {})

    def test_summary_slot_is_not_touched(self):
        ckg = Ckg(claim("c_or", "OR"))
        body = body_with()
        body["top"]["summary"] = [kn_block("c_or")]
        NPP.apply(body, ckg)
        self.assertEqual(body["top"]["summary"], [kn_block("c_or")])

    def test_applying_twice_gives_the_same_result(self):
        overall = (("population", "ent_all"),) + PICO[1:]
        ckg = Ckg(claim("c_or", "OR"), claim("c_rr", "RR", sv="sv_b"), claim("c_ard", "ARD", sv="sv_b"),
                  claim("c_hr", "HR", sv="sv_c"), claim("c_rate_all", "rate", sv="sv_c", pico=overall),
                  claim("clm_00000000000000c1", "割合", ctype="background", source_expression="８割", value=80))
        body = body_with(kn_block("c_or", absolute_unavailable=False), kn_block("c_rr"),
                         kn_block("c_hr", absolute_unavailable=True))
        body["top"]["summary"] = [{"type": "claim", "text": "{{num:clm_00000000000000c1:numeric.value}}%。",
                                   "claim_ids": ["clm_00000000000000c1"]}]
        NPP.apply(body, ckg)
        once = copy.deepcopy(body)
        rec = NPP.apply(body, ckg)
        self.assertEqual(body, once)
        self.assertEqual(rec, once["meta"][NPP.META_KEY])
        self.assertEqual([e["decision"] for e in rec["absolute"]], ["unavailable", "ckg_absolute", "partial_match"])
        self.assertEqual(rec["absolute"][1]["machine_added"], ["c_ard"])  # recognised from the earlier record
        self.assertEqual(len(rec["source_notation"]), 1)


class Job733ReplayTests(unittest.TestCase):
    """The job's key numbers: no absolute claim in the SR's source version, so the flag is set."""

    def setUp(self):
        self.fx = FX.load()
        self.view = FX.FixtureView(self.fx["records"])

    def test_the_sr_has_no_absolute_claim_for_the_subgroup_or(self):
        target = self.view.get("claim", FX.TARGET)
        self.assertTrue(NPP.is_target(target))
        self.assertEqual(NPP.absolute_candidates(target, self.view), ([], []))

    def test_final_draft_fails_r77_and_passes_after_the_postprocess(self):
        body = body_with(*self.fx["key_numbers_final"])
        res = r77(body, self.view)
        self.assertFalse(res["passed"])
        self.assertTrue(res["details"][0].startswith(f"top/key_numbers[2]: {FX.TARGET}"))
        rec = NPP.apply(body, self.view)
        self.assertTrue(r77(body, self.view)["passed"])
        self.assertIs(body["top"]["key_numbers"][2]["absolute_unavailable"], True)
        self.assertEqual({e["where"]: e["decision"] for e in rec["absolute"]},
                         {"top/key_numbers[1]": "unavailable", "top/key_numbers[2]": "unavailable"})
        self.assertEqual(body["top"]["key_numbers"][2]["text"], self.fx["key_numbers_final"][2]["text"])

    def test_repair_round_2_rewriting_the_block_keeps_the_flag(self):
        before = body_with(*self.fx["key_numbers_final"][:2], self.fx["round1_block"],
                           *self.fx["key_numbers_final"][3:])
        self.assertIs(before["top"]["key_numbers"][2].get("absolute_unavailable"), True)
        body = copy.deepcopy(before)
        units = []
        rep = {"page": "top", "slot": "key_numbers", "block_index": 2, "blocks": self.fx["round2_blocks"]}
        applied = s7_write._apply_replacements(body, [rep], {("top", "key_numbers", 2)}, units)
        self.assertEqual(applied, ["top/key_numbers[2]"])
        self.assertNotIn("absolute_unavailable", body["top"]["key_numbers"][2])  # what round 2 wrote
        self.assertFalse(r77(body, self.view)["passed"])
        NPP.apply(body, self.view)
        self.assertIs(body["top"]["key_numbers"][2]["absolute_unavailable"], True)
        self.assertTrue(r77(body, self.view)["passed"])
        # Round 2 was opened by S8's number defect on the block: stop level, never reverted.
        self.assertTrue(RK.is_stop_level(self.fx["round2_repair"]))
        stop = RK.stop_targets([self.fx["round2_repair"]])
        self.assertEqual(stop, {("top", "key_numbers", 2)})
        self.assertEqual(RK.revert_regressions(before, body, self.view, units=units, stop=stop, excluded=()), [])
        self.assertIn("3.90", body["top"]["key_numbers"][2]["text"])


# ---------------------------------------------------------------------------
# A-3: the source wording beside a converted value
# ---------------------------------------------------------------------------

def conv_claim(cid="clm_00000000000000c1"):
    c = claim(cid, "割合", ctype="background", source_expression="８割", value=80, unit="%")
    c["text"] = "患者の８割が改善した。"
    c["snippet_text"] = "患者の８割が改善した。"
    return c


class SourceNotationTests(unittest.TestCase):
    def setUp(self):
        self.ckg = Ckg(conv_claim())
        self.ref = "{{num:clm_00000000000000c1:numeric.value}}"

    def body(self, text):
        body = DR.empty_body("cq")
        body["modules"]["effect"] = {"title": "効果量", "blocks": [{"type": "claim", "text": text,
                                                                   "claim_ids": ["clm_00000000000000c1"]}]}
        return body

    def np1(self, body):
        return SC.check_number_presentation(body, self.ckg)

    def test_converted_reference_gets_the_source_wording_and_passes_np1(self):
        body = self.body(f"改善した人は{self.ref}%でした。")
        self.assertFalse(self.np1(body)["passed"])
        rec = NPP.apply(body, self.ckg)
        text = body["modules"]["effect"]["blocks"][0]["text"]
        self.assertEqual(text, f"改善した人は{self.ref}（原文の表記: {{{{num:clm_00000000000000c1:numeric.source_expression}}}}）%でした。")
        self.assertTrue(self.np1(body)["passed"], self.np1(body)["details"])
        self.assertEqual(rec["source_notation"], [{"where": "effect/blocks[0]", "field": "text", "claim_id": "clm_00000000000000c1"}])

    def test_already_annotated_text_is_unchanged(self):
        text = f"改善した人は{self.ref}%（原文の表記 {{{{num:clm_00000000000000c1:numeric.source_expression}}}}）でした。"
        body = self.body(text)
        rec = NPP.apply(body, self.ckg)
        self.assertEqual(body["modules"]["effect"]["blocks"][0]["text"], text)
        self.assertEqual(rec["source_notation"], [])

    def test_not_converted_value_is_unchanged(self):
        c = claim("clm_00000000000000c2", "割合", ctype="background", source_expression="80%", value=80)
        ckg = Ckg(c)
        body = self.body("改善は{{num:clm_00000000000000c2:numeric.value}}%。")
        NPP.apply(body, ckg)
        self.assertEqual(body["modules"]["effect"]["blocks"][0]["text"], "改善は{{num:clm_00000000000000c2:numeric.value}}%。")

    def test_table_cells_and_twice(self):
        body = self.body("表のとおり。")
        body["modules"]["effect"]["blocks"].append({"type": "table", "columns": ["指標", "値"], "claim_ids": ["clm_00000000000000c1"],
                                                    "rows": [["改善", f"{self.ref}%"]]})
        NPP.apply(body, self.ckg)
        once = copy.deepcopy(body)
        self.assertIn("原文の表記", body["modules"]["effect"]["blocks"][1]["rows"][0][1])
        NPP.apply(body, self.ckg)
        self.assertEqual(body, once)
        self.assertEqual(once["meta"][NPP.META_KEY]["source_notation"],
                         [{"where": "effect/blocks[1]", "field": "rows[0][1]", "claim_id": "clm_00000000000000c1"}])


# ---------------------------------------------------------------------------
# A-4: a repair does not break a passing block
# ---------------------------------------------------------------------------

class RevertUnitTests(unittest.TestCase):
    """revert_regressions on the write world's CKG (the gate's block checks need real claims)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.w = W.cq_world(Path(self._tmp.name))
        self.view = self.w.view()
        self.before = W.cq_body(self.w)

    def tearDown(self):
        self._tmp.cleanup()

    def repaired(self, block, slot="summary", index=1):
        body = copy.deepcopy(self.before)
        units = []
        s7_write._apply_replacements(body, [{"page": "top", "slot": slot, "block_index": index, "blocks": [block]}],
                                     {("top", slot, index)}, units)
        return body, units

    def broken(self):
        # A direct number that is no number of the claim (R-7-11): the old block passed.
        return {"type": "claim", "text": "日本のガイドラインは薬剤X を 99 例で勧めています。", "claim_ids": [self.w.cid("rec_jp")]}

    def test_old_block_passes_the_block_checks(self):
        self.assertEqual(RK.block_failures(self.before["top"]["summary"][1], "top", "summary", self.view, set()), {})

    def test_passing_block_broken_by_a_repair_is_reverted(self):
        body, units = self.repaired(self.broken())
        rec = RK.revert_regressions(self.before, body, self.view, units=units, stop=set(), excluded=())
        self.assertEqual(body["top"]["summary"], self.before["top"]["summary"])
        self.assertEqual(len(rec), 1)
        self.assertEqual(rec[0]["where"], "top/summary[1]")
        self.assertEqual(rec[0]["failed_checks"], ["R-7-11"])

    def test_target_of_a_stop_level_item_is_not_reverted(self):
        for item in ({"check_id": "S8", "gate": "G1"}, {"check_id": "MC-4", "gate": None},
                     {"check_id": "MC-2", "gate": "G2"}):
            with self.subTest(item=item):
                body, units = self.repaired(self.broken())
                stop = RK.stop_targets([dict(item, target={"page": "top", "slot": "summary", "block_index": 1})])
                self.assertEqual(RK.revert_regressions(self.before, body, self.view, units=units, stop=stop,
                                                       excluded=()), [])
                self.assertEqual(body["top"]["summary"][1], self.broken())

    def test_whole_slot_stop_item_protects_the_slot(self):
        body, units = self.repaired(self.broken())
        stop = RK.stop_targets([{"check_id": "MC-6", "gate": "G3", "target": {"page": "top", "slot": "summary"}}])
        self.assertEqual(RK.revert_regressions(self.before, body, self.view, units=units, stop=stop, excluded=()), [])

    def test_repair_only_advice_and_hints_are_not_stop_level(self):
        for item in ({"check_id": "NP-2"}, {"check_id": "WA-3", "advisory": True}, {"check_id": "SCORING"},
                     {"text": "助言"}):
            with self.subTest(item=item):
                self.assertFalse(RK.is_stop_level(item))
        body, units = self.repaired(self.broken())
        stop = RK.stop_targets([{"check_id": "NP-2", "target": {"page": "top", "slot": "summary", "block_index": 1}}])
        self.assertEqual(len(RK.revert_regressions(self.before, body, self.view, units=units, stop=stop, excluded=())), 1)

    def test_a_repair_that_keeps_the_checks_is_kept(self):
        fine = {"type": "claim", "text": "日本の診療ガイドラインは、薬剤X を勧めています。", "claim_ids": [self.w.cid("rec_jp")]}
        body, units = self.repaired(fine)
        self.assertEqual(RK.revert_regressions(self.before, body, self.view, units=units, stop=set(), excluded=()), [])
        self.assertEqual(body["top"]["summary"][1], fine)

    def test_a_block_failing_before_is_not_a_regression(self):
        self.before["top"]["summary"][1]["text"] += "（99 例）"
        body, units = self.repaired(self.broken())
        self.assertEqual(RK.revert_regressions(self.before, body, self.view, units=units, stop=set(), excluded=()), [])

    def test_old_block_citing_a_dropped_claim_is_never_put_back(self):
        body, units = self.repaired(self.broken())
        self.assertEqual(RK.revert_regressions(self.before, body, self.view, units=units, stop=set(),
                                               excluded={self.w.cid("rec_jp")}), [])

    def test_module_page_block(self):
        before = self.before
        body = copy.deepcopy(before)
        units = []
        broken = {"type": "claim", "text": "効果がなかったとする試験が 12 件あります。", "claim_ids": [self.w.cid("counter")]}
        s7_write._apply_replacements(body, [{"page": "counter", "slot": "blocks", "block_index": 0, "blocks": [broken]}],
                                     {("counter", "blocks", 0)}, units)
        rec = RK.revert_regressions(before, body, self.view, units=units, stop=set(), excluded=())
        self.assertEqual([r["where"] for r in rec], ["counter/blocks[0]"])
        self.assertEqual(body["modules"]["counter"], before["modules"]["counter"])


@mock.patch.object(R, "FIGURES_MODULE", "harness._no_such_figures_module")
class S7RepairRoundTests(P1.RepairKeepsRequiredTests):
    """Through S7's repair mode: the revert is recorded in meta.repair_reverted, the post-process in meta."""

    def broken(self):
        return {"type": "claim", "text": "日本のガイドラインは薬剤X を 99 例で勧めています。", "claim_ids": [self.w.cid("rec_jp")]}

    def round(self, check_id, gate=None):
        runner, before = self.first_draft()
        target = {"page": "top", "slot": "summary", "block_index": 1}
        after = self.repair(runner, [dict(target, blocks=[self.broken()])],
                            [{"target": target, "check_id": check_id, "gate": gate, "instruction": "直す"}])
        return before, after

    def test_first_write_records_the_postprocess(self):
        _runner, body = self.first_draft()
        rec = body["meta"][NPP.META_KEY]
        self.assertEqual([(e["where"], e["decision"]) for e in rec["absolute"]],
                         [("top/key_numbers[1]", "unavailable"), ("top/key_numbers[2]", "draft_absolute")])

    def test_regression_is_reverted_and_recorded(self):
        before, after = self.round("NP-2")
        self.assertEqual(after["top"]["summary"][1], before["top"]["summary"][1])
        rec = after["meta"]["repair_reverted"]
        self.assertEqual(len(rec), 1)
        self.assertEqual(rec[0]["repair_key"], after["meta"]["repairs_applied"][-1])
        self.assertEqual((rec[0]["where"], rec[0]["failed_checks"]), ("top/summary[1]", ["R-7-11"]))
        self.assertIn(NPP.META_KEY, after["meta"])

    def test_stop_level_target_is_not_reverted(self):
        _before, after = self.round("S8", "G2")
        self.assertEqual(after["top"]["summary"][1], self.broken())
        self.assertNotIn("repair_reverted", after["meta"])

    def test_rewritten_key_number_gets_the_flag_back(self):
        runner, before = self.first_draft()
        self.assertIs(before["top"]["key_numbers"][1]["absolute_unavailable"], True)
        target = {"page": "top", "slot": "key_numbers", "block_index": 1}
        new = {"type": "claim", "text": "SR の結果（書き直し）。", "claim_ids": [self.w.cid("kn3")]}
        after = self.repair(runner, [dict(target, blocks=[new])],
                            [{"target": target, "check_id": "S8", "gate": "G2", "instruction": "直す"}])
        self.assertIs(after["top"]["key_numbers"][1]["absolute_unavailable"], True)
        self.assertEqual(after["top"]["key_numbers"][1]["text"], "SR の結果（書き直し）。")
        self.assertTrue(SC.check_key_numbers(after, self.w.view())["passed"])


# The inherited P1 tests run again under this class name only once (in their own module).
for _name in [n for n in dir(P1.RepairKeepsRequiredTests) if n.startswith("test_")]:
    setattr(S7RepairRoundTests, _name, None)


if __name__ == "__main__":
    unittest.main()
