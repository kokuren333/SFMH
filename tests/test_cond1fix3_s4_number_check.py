"""COND1_FIX3 D-100: S4 checks a claim's numbers against its snippets with MC-2's own rule.

job_23fe41049c9e0e7c: S9 dropped (D-59, MC-2 "claim の値が根拠スニペットの原文にない") four
required claims and MC-6 then stopped on them. clm_3c6c85d6 / clm_4d2ead76 carried a
``ci_level`` 95 the source does not write (「0.91（0.75，1.12）」); clm_404e145a's HR 0.86
is not in its snippet. S4 now removes such side fields and discards such claims.
"""

import unittest

from harness.ckg import validate_record
from harness.extract import number_check as NC
from harness.extract import s4_extract
from harness.gate import checks as C
from tests.fixtures_extract.helpers import Env, RouterRunner, claim, misread, numeric

RELY = "本剤110mg 1日2回群 182/6015例（1.53％）、ワルファリン群 198/6022例（1.68％）、ハザード比 0.91（0.75，1.12）"
DBS = "DBS 群で有害事象が 183 例中 65 例、BMT 群では 183 例中 13 例であった。"


def num_claim(value, lo=None, hi=None, *, ci_level=95, arms=(), quantities=(), source_expression=None):
    n = numeric("HR", value, lo, hi, arms=arms, quantities=quantities, source_expression=source_expression)
    n["ci_level"] = ci_level
    return {"id": "clm_00000000000000aa", "numeric": n}


class CheckTests(unittest.TestCase):
    def test_all_in_source(self):
        c = num_claim(0.91, 0.75, 1.12, ci_level=None,
                      arms=[{"label": "本剤", "events": 182, "total": 6015, "rate": 1.53},
                            {"label": "ワルファリン", "events": 198, "total": 6022, "rate": 1.68}])
        r = NC.check(c, [RELY])
        self.assertEqual((r.main, r.side, r.discard), ([], [], False))

    def test_ci_level_not_in_source_is_a_side_field(self):
        """clm_3c6c85d6: 95 is nowhere in 「0.91（0.75，1.12）」."""
        c = num_claim(0.91, 0.75, 1.12, ci_level=95)
        r = NC.check(c, [RELY])
        self.assertFalse(r.discard)
        self.assertEqual(r.side, [("ci_level", 95)])
        record = {"numeric": dict(c["numeric"]), "id": c["id"]}
        _r, removed = NC.apply(record, [RELY])
        self.assertIsNone(record["numeric"]["ci_level"])
        self.assertEqual(record["numeric"]["value"], 0.91)
        self.assertEqual(removed, [{"field": "ci_level", "value": 95}])

    def test_ci_level_in_source_is_kept(self):
        c = num_claim(0.91, 0.75, 1.12, ci_level=95)
        self.assertEqual(NC.check(c, ["HR 0.91 (95% CI 0.75-1.12)"]).side, [])

    def test_main_value_not_in_source_discards(self):
        """clm_404e145a: HR 0.86 (0.74-1.01) against a snippet on the lower doses."""
        snippet = "lower-dose DOACs ... (HR 1.06, 95% CI 0.95–1.19)"
        r = NC.check(num_claim(0.86, 0.74, 1.01), [snippet])
        self.assertTrue(r.discard)
        self.assertEqual(r.main, ["numeric.value=0.86", "numeric.ci_low=0.74", "numeric.ci_high=1.01"])

    def test_arm_count_not_in_source_discards(self):
        c = num_claim(0.91, 0.75, 1.12, ci_level=None,
                      arms=[{"label": "本剤", "events": 182, "total": 6000, "rate": None}])
        self.assertEqual(NC.check(c, [RELY]).main, ["numeric.arms.0.total=6000"])

    def test_computed_arm_rate_is_removed_not_discarded(self):
        """65/183 -> 0.3552: the source gives the counts only."""
        c = num_claim(None, ci_level=None, arms=[{"label": "DBS", "events": 65, "total": 183, "rate": 0.3552},
                                                 {"label": "BMT", "events": 13, "total": 183, "rate": 0.071}])
        r = NC.check(c, [DBS])
        self.assertFalse(r.discard)
        self.assertEqual(r.side, [("arms.0.rate", 0.3552), ("arms.1.rate", 0.071)])
        record = {"id": c["id"], "numeric": c["numeric"]}
        NC.apply(record, [DBS])
        self.assertEqual([a["rate"] for a in record["numeric"]["arms"]], [None, None])
        self.assertEqual([a["events"] for a in record["numeric"]["arms"]], [65, 13])

    def test_rate_without_its_counts_in_source_discards(self):
        c = num_claim(None, ci_level=None, arms=[{"label": "DBS", "events": None, "total": None, "rate": 0.3552}])
        self.assertEqual(NC.check(c, [DBS]).main, ["numeric.arms.0.rate=0.3552"])

    def test_what_mc2_lets_through_passes(self):
        """Proportion vs percent, thousands separators, a recorded verbatim source wording."""
        self.assertFalse(NC.check(num_claim(None, ci_level=None, arms=[
            {"label": "A", "events": 120, "total": 1000, "rate": 0.12}]),
            ["120 of 1000 patients (12.0%)"]).discard)
        self.assertFalse(NC.check(num_claim(18113, ci_level=None), ["18,113例"]).discard)
        conv = num_claim(80, ci_level=None, source_expression="８割")
        self.assertFalse(NC.check(conv, ["患者の８割が改善した"]).discard)
        self.assertTrue(NC.check(num_claim(80, ci_level=None), ["患者の８割が改善した"]).discard)
        # A text value (a range, a dose wording) is not checked by MC-2's payload check either.
        self.assertFalse(NC.check(num_claim("200～400", ci_level=None), ["通常1日600mg"]).discard)

    def test_same_judgement_as_the_gate(self):
        """Every value the gate's payload check (claim_number_check) fails, S4 fails, and vice versa."""
        texts = [RELY]

        class OneSnippet:
            def get(self, record_type, rid):
                return {"id": rid, "text": RELY} if record_type == "snippet" else None

        for c in (num_claim(0.91, 0.75, 1.12), num_claim(0.86, 0.75, 1.12), num_claim(0.91, 0.70, 1.12),
                  num_claim(0.91, quantities=[{"label": "参加者", "value": 6015}]),
                  num_claim(0.91, quantities=[{"label": "参加者", "value": 6016}])):
            c = dict(c, evidence=["snp_00000000000000aa"])
            _n, gate = C.claim_number_check(c, {"top": {}, "modules": {}}, OneSnippet())
            gate_paths = sorted(f.split(" ")[2].rstrip(":") for f in gate)
            s4_paths = sorted(m.split("=")[0] for m in NC.check(c, texts).main)
            self.assertEqual(s4_paths, gate_paths, c["numeric"])

    def test_no_numeric(self):
        self.assertFalse(NC.check({"id": "clm_00000000000000aa", "numeric": None}, ["x"]).discard)


def handler(claims):
    def fn(role, prompt, input_text, variables):
        if prompt == "extract_claims":
            return {"claims": claims}
        if role == "second_extract":
            return {"found": False, "measure": None, "value": None, "ci_low": None, "ci_high": None,
                    "ci_level": None, "unit": None, "analysis_set": None, "snippet": None}
        raise AssertionError(prompt)
    return fn


class StageTests(unittest.TestCase):
    TEXT = ("RE-LY の結果。" + RELY + "。\n"
            "別の解析ではハザード比 1.06（95% CI 0.95–1.19）であった。\n")

    def run_stage(self, claims):
        env = Env(self)
        env.add_source(self.TEXT, name="rely", source_type="label", jurisdiction="JP", title="プラザキサ 添付文書")
        out = s4_extract.run(env.ctx(RouterRunner(handler(claims))))
        return env, out

    def test_ci_level_removed_and_recorded(self):
        n = numeric("HR", 0.91, 0.75, 1.12, arms=[{"label": "本剤110mg", "events": 182, "total": 6015, "rate": 1.53}])
        c = claim("本剤110mg群のHRは0.91だった。", snippets=[RELY], num=n, mis=misread(), jurisdiction="JP")
        env, out = self.run_stage([c])
        (rec,) = env.claims()
        self.assertIsNone(rec["numeric"]["ci_level"])
        self.assertEqual((rec["numeric"]["value"], rec["numeric"]["ci_low"]), (0.91, 0.75))
        validate_record(rec, "claim")
        self.assertEqual(out["number_check"]["fields_removed"], 1)
        self.assertEqual(out["number_check"]["items"][0]["claim_id"], rec["id"])
        self.assertEqual(out["number_check"]["items"][0]["fields"], [{"field": "ci_level", "value": 95}])
        self.assertEqual(out["number_check"]["discarded"], 0)

    def test_value_not_in_snippet_discarded_with_reason(self):
        ok = numeric("HR", 0.91, 0.75, 1.12)
        ok["ci_level"] = None
        bad = numeric("HR", 0.86, 0.74, 1.01)     # the snippet says 1.06 (0.95–1.19)
        claims = [claim("本剤のHRは0.91だった。", snippets=[RELY], num=ok, mis=misread(), jurisdiction="JP"),
                  claim("大出血のHRは0.86だった。", snippets=["別の解析ではハザード比 1.06（95% CI 0.95–1.19）であった。"],
                        num=bad, mis=misread(), jurisdiction="JP", decisive=True, severe=True)]
        env, out = self.run_stage(claims)
        self.assertEqual([r["numeric"]["value"] for r in env.claims()], [0.91])
        self.assertEqual(out["discarded_total"].get(NC.REASON), 1)
        (d,) = [d for d in out["discards"] if d["reason"] == NC.REASON]
        self.assertTrue(d["decisive"])
        self.assertEqual(d["values"], ["numeric.value=0.86", "numeric.ci_low=0.74", "numeric.ci_high=1.01"])
        self.assertEqual(out["number_check"]["discarded"], 1)
        self.assertEqual(out["claims_total"], 1)

    def test_claim_without_numbers_untouched(self):
        c = claim("本剤は腎機能を確認して使う。", "harm", snippets=[RELY], num=None, jurisdiction="JP")
        env, out = self.run_stage([c])
        self.assertEqual(len(env.claims()), 1)
        self.assertEqual(out["number_check"], {"discarded": 0, "fields_removed": 0, "items": []})


if __name__ == "__main__":
    unittest.main()
