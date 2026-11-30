"""COND1_FIX2 D-93: R-7-7 reads the claim's own absolute-measure mark (misread.relative_or_absolute).

job_77587ca239bd4578 put an annual event rate (measure 「年間発生率」, marked "absolute")
beside each RR on the top page; the exact-name list did not know 「年間発生率」 and
R-7-7 blocked the build (COND1_FIX_STATE CP-3). R-7-7's condition itself is unchanged.
"""

import unittest
from unittest import mock

from harness.write import modules as M
from harness.write import structure_checks as SC
from tests.fixtures_cond1fix2 import FixtureView, load

ART = "art_27ae6a08a9c92b5a"


def _names_only(claim):
    return M._measure(claim) in M.ABSOLUTE_MEASURES


def kn(cid, measure, mark=None):
    misread = {"relative_or_absolute": mark} if mark is not None else {}
    return {"id": cid, "claim_type": "key_number", "status": "active", "numeric": {"measure": measure},
            "misread": misread}


class _Ckg:
    def __init__(self, *claims):
        self.claims = {c["id"]: c for c in claims}

    def get(self, rt, rid):
        return self.claims.get(rid) if rt == "claim" else None


def body(absolute_ids, unavailable=False):
    block = {"type": "claim", "claim_ids": ["c_rr"], "absolute_claim_ids": absolute_ids, "text": "x"}
    if unavailable:
        block["absolute_unavailable"] = True
    return {"top": {"key_numbers": [block]}}


class ReplayTests(unittest.TestCase):
    def setUp(self):
        fx = load("job_77587.json")
        self.fx, self.view = fx, FixtureView(fx["records"])
        self.body = fx["records"]["draft"][ART]["body"]

    def test_annual_rates_are_absolute_by_their_mark(self):
        for cid in ("clm_2c5e40520acbd155", "clm_863b18f3602fe892"):
            c = self.view.get("claim", cid)
            self.assertEqual(c["numeric"]["measure"], "年間発生率")
            self.assertEqual(c["misread"]["relative_or_absolute"], "absolute")
            self.assertTrue(M.is_absolute(c))
            self.assertFalse(_names_only(c))           # the old exact-name judgement

    def test_r77_passes_on_the_job_article(self):
        res = SC.check_key_numbers(self.body, self.view)
        self.assertTrue(res["passed"], res["details"])

    def test_old_judgement_reproduces_the_recorded_block(self):
        with mock.patch.object(M, "is_absolute", _names_only):
            res = SC.check_key_numbers(self.body, self.view)
        self.assertFalse(res["passed"])
        recorded = next(p for p in self.fx["s9"]["_reason"].split(" / ") if "（R-7-7）" in p)
        # D-131: the recorded message carried the old wording of the note
        self.assertEqual("；".join(res["details"]),
                         recorded.split(": ", 1)[1].replace("「原典に記載なし」", "「確認した原文の範囲に記載なし」"))
        self.assertIn("R-7-7", self.fx["s9"]["build_blockers"])


class MarkTests(unittest.TestCase):
    def test_relative_marked_companion_still_fails(self):
        ckg = _Ckg(kn("c_rr", "RR", "relative"), kn("c_a", "年間発生率", "relative"))
        res = SC.check_key_numbers(body(["c_a"]), ckg)
        self.assertFalse(res["passed"])
        self.assertIn("c_rr は相対指標だけ", res["details"][0])

    def test_only_relative_companions_fail(self):
        ckg = _Ckg(kn("c_rr", "RR", "relative"), kn("c_hr", "HR", "relative"), kn("c_or", "オッズ比", None))
        self.assertFalse(SC.check_key_numbers(body(["c_hr", "c_or"]), ckg)["passed"])

    def test_absolute_mark_passes(self):
        ckg = _Ckg(kn("c_rr", "RR", "relative"), kn("c_a", "年間イベント発現率", "absolute"))
        self.assertTrue(SC.check_key_numbers(body(["c_a"]), ckg)["passed"])

    def test_without_mark_the_name_list_decides(self):
        self.assertTrue(M.is_absolute(kn("c", "発生率")))
        self.assertFalse(M.is_absolute(kn("c", "年間発生率")))
        self.assertFalse(M.is_absolute(kn("c", "年間発生率", "not_applicable")))     # not a usable mark
        self.assertTrue(M.is_absolute(kn("c", "NNT", "not_reported")))

    def test_relative_name_is_never_absolute(self):
        self.assertFalse(M.is_absolute(kn("c", "RR", "absolute")))
        self.assertFalse(M.is_absolute(kn("c", "hazard ratio", "absolute")))

    def test_mark_spellings(self):
        self.assertEqual(M.relative_or_absolute_mark(kn("c", "x", " Absolute ")), "absolute")
        self.assertEqual(M.relative_or_absolute_mark(kn("c", "x", "絶対")), "absolute")
        self.assertEqual(M.relative_or_absolute_mark(kn("c", "x", "relative")), "relative")
        self.assertIsNone(M.relative_or_absolute_mark(kn("c", "x", "not_applicable")))
        self.assertIsNone(M.relative_or_absolute_mark({"misread": None}))

    def test_unavailable_flag_and_arm_rates_unchanged(self):
        ckg = _Ckg(kn("c_rr", "RR", "relative"))
        self.assertTrue(SC.check_key_numbers(body([], unavailable=True), ckg)["passed"])
        self.assertFalse(SC.check_key_numbers(body([]), ckg)["passed"])
        arm = dict(kn("c_rr", "RR", "relative"), numeric={"measure": "RR", "arms": [{"rate": 2.5}]})
        self.assertTrue(SC.check_key_numbers(body([]), _Ckg(arm))["passed"])

    def test_is_relative_unchanged(self):
        """The mark is read for absolute only: is_relative (R-7-7's trigger, the key-number renderer) keeps names."""
        self.assertFalse(M.is_relative(kn("c", "オッズ比（OR）", "relative")))
        self.assertTrue(M.is_relative(kn("c", "RR", "absolute")))


if __name__ == "__main__":
    unittest.main()
