"""WP-M2-10 (2c): caps on `conclusion` claims and the decisive mark, and the gate's judgement.

The caps demote the claims over the limit to an ordinary kind before records are
built. The gate rules (MC-6 / default_required_claim_ids / MC-15) are not changed;
the tests below show that, for the claims S4 still marks, the gate decides exactly
as before, and that a body that passed with every original claim still passes.
"""

import unittest

from harness.ckg import CKGView
from harness.extract import caps as C
from harness.extract import s4_extract
from harness.gate import checks as GC
from harness.write import structure_checks as SC
from tests.fixtures_extract.helpers import (
    ITT_SENTENCE, PAPER, PP_SENTENCE, SUB_SENTENCE, Env, RouterRunner, claim, itt_claim, misread, numeric, second,
)

LIMITS = {"conclusion_per_source": 2, "conclusion_per_job": 3, "decisive_per_source": 2, "decisive_per_job": 3,
          "demote_conclusion_to": "background"}


def cand(i, ctype="conclusion", *, level="moderate", origin="harness", decisive=False, mis=None, jp=False):
    return {"id": f"claim_{i:016x}", "claim": {
        "text": f"主張 {i}", "claim_type": ctype, "decisive": decisive,
        "certainty": {"level": level, "origin": origin, "note": None},
        "jurisdiction": "JP" if jp else "INTL", "misread": mis, "numeric": {"analysis_set": "ITT"}},
        "snippets": [{"text": f"s{i}", "snippet_type": "body"}]}


class ApplyCapsTests(unittest.TestCase):
    def test_per_source_and_per_job_limits(self):
        a = {"claims": [cand(1, level="low"), cand(2, level="high", origin="guideline"), cand(3), cand(4, "harm")]}
        b = {"claims": [cand(5, level="high"), cand(6, level="very_low")]}
        out, rep = C.apply_caps([{"sv_id": "sv_a", "source": {"tier": "A"}, "extract": a},
                                 {"sv_id": "sv_b", "source": {"tier": "A"}, "extract": b}], LIMITS)
        types = {c["id"]: c["claim"]["claim_type"] for ex in out.values() for c in ex["claims"]}
        kept = sorted(k for k, t in types.items() if t == "conclusion")
        # source a keeps 2 (guideline-rated high, then moderate), then the job keeps 3 of the 4 left
        self.assertEqual(kept, ["claim_0000000000000002", "claim_0000000000000003", "claim_0000000000000005"])
        self.assertEqual(types["claim_0000000000000001"], "background")
        self.assertEqual(types["claim_0000000000000004"], "harm")          # other kinds untouched
        self.assertEqual(rep["conclusion_demoted"], 2)
        self.assertEqual({d["scope"] for d in rep["demotions"]}, {"source", "job"})
        self.assertEqual(a["claims"][0]["claim"]["claim_type"], "conclusion")   # input not mutated

    def test_tier_a_conclusion_survives(self):
        b_src = {"claims": [cand(i, level="high", origin="guideline") for i in range(1, 4)]}
        a_src = {"claims": [cand(9, level="very_low")]}
        out, _ = C.apply_caps([{"sv_id": "sv_b", "source": {"tier": "B"}, "extract": b_src},
                               {"sv_id": "sv_a", "source": {"tier": "A"}, "extract": a_src}],
                              dict(LIMITS, conclusion_per_job=1))
        self.assertEqual(out["sv_a"]["claims"][0]["claim"]["claim_type"], "conclusion")
        self.assertTrue(all(c["claim"]["claim_type"] == "background" for c in out["sv_b"]["claims"]))

    def test_decisive_prefers_whole_population_prespecified_final(self):
        ex = {"claims": [
            cand(1, "key_number", decisive=True, mis=misread(subgroup="サブグループ: 75歳以上")),
            cand(2, "key_number", decisive=True, mis=misread(prespecified="post_hoc")),
            cand(3, "key_number", decisive=True, mis=misread()),
            cand(4, "key_number", decisive=True, mis=misread(interim="interim")),
            cand(5, "key_number", decisive=True, mis=misread())]}
        out, rep = C.apply_caps([{"sv_id": "sv", "source": {"tier": "A"}, "extract": ex}], LIMITS)
        decisive = [c["id"][-1] for c in out["sv"]["claims"] if c["claim"]["decisive"]]
        self.assertEqual(decisive, ["3", "5"])
        self.assertEqual(rep["decisive_demoted"], 3)
        self.assertTrue(all(c["claim"]["claim_type"] == "key_number" for c in out["sv"]["claims"]))

    def test_under_the_limit_nothing_changes(self):
        ex = {"claims": [cand(1), cand(2, "key_number", decisive=True, mis=misread())]}
        out, rep = C.apply_caps([{"sv_id": "sv", "source": {}, "extract": ex}], LIMITS)
        self.assertIs(out["sv"], ex)
        self.assertEqual(rep["demotions"], [])

    def test_limits_come_from_rules_file(self):
        from harness.extract import rules
        caps = rules.section("caps")
        for key in ("conclusion_per_source", "conclusion_per_job", "decisive_per_source", "decisive_per_job"):
            self.assertIsInstance(caps[key], int)
        self.assertEqual(caps["demote_conclusion_to"], "background")


def _handler(first_claims, second_out):
    def fn(role, prompt, input_text, variables):
        if prompt == "extract_claims":
            return {"claims": first_claims}
        if prompt == "extract_second":
            return second_out
        raise AssertionError(prompt)
    return fn


class StageAndGateTests(unittest.TestCase):
    """S4 with the caps, then the gate's MC-6 / required set / MC-15 on the result."""

    def setUp(self):
        self.env = Env(self)
        self.env.add_source(PAPER)
        conclusions = [claim(f"TRIAL-X の結論 {i}。", "conclusion", snippets=[ITT_SENTENCE],
                             certainty={"level": lvl, "origin": "harness", "note": None})
                       for i, lvl in enumerate(["high", "moderate", "low", "very_low"])]
        sub = claim("サブグループのハザード比は 0.91。", snippets=[SUB_SENTENCE],
                    num=numeric("HR", 0.91, 0.65, 1.27), mis=misread(subgroup="サブグループ: 75歳以上"),
                    decisive=True)
        pp = claim("PP 解析のハザード比は 0.68。", snippets=[PP_SENTENCE],
                   num=numeric("HR", 0.68, 0.54, 0.86, analysis_set="PP"), mis=misread(analysis_set="PP"),
                   decisive=True)
        self.first = conclusions + [itt_claim(), sub, pp]
        # the second extractor reads a different value for the subgroup claim: a real split
        self.second = second(0.75, 0.61, 0.92, snippet=ITT_SENTENCE)
        self.caps = dict(LIMITS, conclusion_per_source=2, decisive_per_source=1)

    def _run(self, caps):
        import harness.extract.caps as caps_mod
        original = caps_mod.R.section

        def section(name, path=None):
            return dict(caps) if name == "caps" else original(name, path)
        caps_mod.R.section = section
        try:
            out = s4_extract.run(self.env.ctx(RouterRunner(_handler(self.first, self.second))))
        finally:
            caps_mod.R.section = original
        view = CKGView(self.env.store, self.env.job_dir / "ckg_diff")
        return out, view, self.env.claims()

    def test_stage_demotes_and_keeps_double_record(self):
        out, _view, claims = self._run(self.caps)
        kinds = [c["claim_type"] for c in claims]
        self.assertEqual(kinds.count("conclusion"), 2)
        self.assertEqual(kinds.count("background"), 2)
        decisive = [c for c in claims if c.get("decisive")]
        self.assertEqual(len(decisive), 1)
        self.assertEqual(decisive[0]["numeric"]["value"], 0.75)       # the ITT whole-population value
        # demoted key numbers that were double-extracted keep that record (a split stays a split)
        sub = next(c for c in claims if c.get("numeric", {}).get("value") == 0.91)
        self.assertFalse(sub["decisive"])
        self.assertEqual(sub["double_extraction"]["status"], "disagree")
        self.assertEqual(out["claim_caps"]["conclusion_demoted"], 2)
        self.assertEqual(out["claim_caps"]["decisive_demoted"], 2)
        kept_conc = {c["text"] for c in claims if c["claim_type"] == "conclusion"}
        self.assertEqual(kept_conc, {"TRIAL-X の結論 0。", "TRIAL-X の結論 1。"})   # highest certainty

    def test_gate_judgement_unchanged_for_marked_claims(self):
        _out, view, claims = self._run(self.caps)
        ids = [c["id"] for c in claims]
        required = GC.default_required_claim_ids({}, {"top": {}}, view, {"job_claims": ids})
        marked = sorted(c["id"] for c in claims if c["claim_type"] == "conclusion"
                        or (c["claim_type"] == "key_number" and c.get("decisive")))
        self.assertEqual(sorted(required), marked)      # the gate's rule: same kinds, fewer claims

        def top(cids):
            return {"top": {"conclusion": [{"type": "claim", "text": "x", "claim_ids": list(cids)}]}}
        # every required claim on the top -> MC-6 passes; one missing -> MC-6 fails, as before
        self.assertTrue(SC.check_top_complete({}, top(required), view, required)["passed"])
        missing = SC.check_top_complete({}, top(required[1:]), view, required)
        self.assertFalse(missing["passed"])
        self.assertEqual(len(missing["details"]), 1)
        # a body that carried every original claim still passes (demotion never adds a failure)
        self.assertTrue(SC.check_top_complete({}, top(ids), view, required)["passed"])

    def test_without_caps_the_same_body_is_judged_the_same(self):
        _o, view_all, claims_all = self._run({"conclusion_per_source": -1, "conclusion_per_job": -1,
                                              "decisive_per_source": -1, "decisive_per_job": -1})
        ids = [c["id"] for c in claims_all]
        required_all = GC.default_required_claim_ids({}, {"top": {}}, view_all, {"job_claims": ids})
        self.assertEqual(len(required_all), 7)          # 4 conclusions + 3 decisive, nothing demoted
        body = {"top": {"conclusion": [{"type": "claim", "text": "x", "claim_ids": ids}]}}
        self.assertTrue(SC.check_top_complete({}, body, view_all, required_all)["passed"])

    def test_mc15_tier_check_still_applies_to_kept_conclusions(self):
        _out, view, claims = self._run(self.caps)
        kept = [c["id"] for c in claims if c["claim_type"] == "conclusion"]
        body = {"top": {"conclusion": [{"type": "claim", "text": "x", "claim_ids": kept}]}}
        res = GC.check_tiers({"claim_usage": [{"claim_id": k} for k in kept]}, body, None, view)
        self.assertTrue(res["passed"], res)            # tier-A source: MC-15 has nothing to flag
        # the same check flags a kept conclusion from a tier-B-only source (rule unchanged)
        env = Env(self)
        env.add_source(PAPER, tier="B", source_type="review", title="Review")
        out = s4_extract.run(env.ctx(RouterRunner(_handler(
            [claim("結論。", "conclusion", snippets=[ITT_SENTENCE])], self.second))))
        view_b = CKGView(env.store, env.job_dir / "ckg_diff")
        [c] = env.claims()
        self.assertEqual(c["claim_type"], "conclusion")
        body_b = {"top": {"conclusion": [{"type": "claim", "text": "x", "claim_ids": [c["id"]]}]}}
        self.assertFalse(GC.check_tiers({"claim_usage": [{"claim_id": c["id"]}]}, body_b, None, view_b)["passed"])
        self.assertEqual(out["claim_caps"]["demotions"], [])


if __name__ == "__main__":
    unittest.main()
