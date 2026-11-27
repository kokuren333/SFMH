"""S4 stage: claims from a known paper, snippet verification, entities/aliases, secondary sources, resume."""

import unittest

from harness import util
from harness.ckg import CKGView
from harness.extract import s4_extract
from harness.models.fake import FakeModelRunner
from harness.models.prompts import BEGIN, END, PromptStore
from tests.fixtures_extract.helpers import (
    ARD_SENTENCE, DRUG_A, ITT_SENTENCE, JOB, NOW, OUTCOME, PAPER, PLACEBO, PP_SENTENCE, ROOT,
    SUB_SENTENCE, Crash, Env, RouterRunner, claim, ent, itt_claim, misread, numeric, second,
)


def paper_claims():
    ard = claim("TRIAL-X の ITT 解析で主要複合エンドポイントの絶対リスク差は -4.0 パーセントポイントだった。",
                snippets=[ARD_SENTENCE],
                num=numeric("absolute risk difference", -4.0, -6.9, -1.1, unit="percentage points"),
                mis=misread(relative_or_absolute="absolute"))
    pp = claim("TRIAL-X の per-protocol 解析でのハザード比は 0.68 だった。", snippets=[PP_SENTENCE],
               num=numeric("HR", 0.68, 0.54, 0.86, analysis_set="PP"), mis=misread(analysis_set="PP"))
    sub = claim("TRIAL-X の 75 歳以上のサブグループではハザード比 0.91 で有意差はなかった。",
                snippets=[SUB_SENTENCE], num=numeric("HR", 0.91, 0.65, 1.27, population="75歳以上"),
                mis=misread(subgroup="サブグループ: 75歳以上"))
    table = claim("TRIAL-X の表2では ITT のハザード比が 0.75 と示されている。", "conclusion",
                  snippets=["ITT 0.75 (0.61-0.92)"], snippet_type="table_cell", jurisdiction="INTL")
    return [itt_claim(), ard, pp, sub, table]


def handler(first_claims, second_out=None, requote=None):
    def fn(role, prompt, input_text, variables):
        if prompt == "extract_claims":
            return {"claims": first_claims}
        if prompt == "extract_requote":
            return requote
        if prompt == "extract_second":
            return second_out or second(0.75, 0.61, 0.92, snippet=ITT_SENTENCE)
        raise AssertionError(prompt)
    return fn


class PaperExtractionTests(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src, self.sv = self.env.add_source(PAPER)
        self.runner = RouterRunner(handler(paper_claims()))
        self.out = s4_extract.run(self.env.ctx(self.runner))
        self.claims = {c["text"]: c for c in self.env.claims()}
        self.snippets = self.env.diff("snippet")

    def by_value(self, v):
        return next(c for c in self.claims.values() if c.get("numeric", {}).get("value") == v)

    def test_values_ci_and_analysis_sets(self):
        itt, pp, sub, ard = self.by_value(0.75), self.by_value(0.68), self.by_value(0.91), self.by_value(-4.0)
        self.assertEqual((itt["numeric"]["ci_low"], itt["numeric"]["ci_high"]), (0.61, 0.92))
        self.assertEqual(itt["misread"]["analysis_set"], "ITT")
        self.assertEqual(pp["misread"]["analysis_set"], "PP")
        self.assertEqual(sub["misread"]["subgroup"], "サブグループ: 75歳以上")
        self.assertEqual(ard["misread"]["relative_or_absolute"], "absolute")
        self.assertEqual(itt["misread"]["relative_or_absolute"], "relative")
        self.assertEqual([a["events"] for a in itt["numeric"]["arms"]], [120, 160])
        self.assertNotIn("analysis_set", itt["numeric"])     # CKG numeric keys only
        self.assertNotIn("outcome", itt["numeric"])

    def test_misread_never_blank(self):
        for c in self.claims.values():
            if c["claim_type"] == "key_number":
                self.assertEqual(sorted(c["misread"]), sorted(s4_extract.MISREAD_KEYS))
                self.assertTrue(all(v.strip() for v in c["misread"].values()))

    def test_snippets_verbatim_and_located(self):
        itt = self.by_value(0.75)
        snp = self.snippets[itt["evidence"][0]]
        self.assertEqual(snp["text"], ITT_SENTENCE)
        self.assertTrue(util.snippet_exists(snp["text"], PAPER))
        self.assertEqual(snp["locator"], "p.2 節「Results」")
        self.assertEqual(snp["source_version_id"], self.sv["id"])
        self.assertEqual(snp["id"], util.new_id("snippet", self.sv["id"], ITT_SENTENCE))
        table = next(c for c in self.claims.values() if c["claim_type"] == "conclusion")
        self.assertEqual(self.snippets[table["evidence"][0]]["locator"], "p.3 表2")

    def test_provenance_double_and_japan_tags(self):
        for c in self.claims.values():
            self.assertEqual(c["provenance"], {"model": "gpt-6-luna", "job_id": JOB, "stage": "S4",
                                               "at": NOW, "prompt_version": "extract_claims.v1"})
            if c["claim_type"] == "key_number":
                self.assertEqual(c["japan_applicability"], {"value": "unverified", "basis_claim_ids": []})
        self.assertEqual(self.by_value(0.75)["double_extraction"]["status"], "agree")
        self.assertEqual(self.by_value(0.68)["double_extraction"]["status"], "not_applicable")
        self.assertEqual(self.runner.count(role="second_extract"), 1)

    def test_stage_output_counts(self):
        rep = self.out["source_versions"][self.sv["id"]]
        self.assertEqual(rep["claims"], 5)
        self.assertEqual(rep["discarded"], {})
        self.assertEqual(self.out["claims_total"], 5)
        self.assertEqual(self.out["double_extraction"]["agree"], 1)
        self.assertEqual(self.out["entities"]["new"], 3)

    def test_untrusted_text_passed_as_data(self):
        call = next(c for c in self.runner.calls if c["prompt"] == "extract_claims")
        self.assertEqual(call["input_text"], PAPER)
        rendered, _ = PromptStore(ROOT / "prompts").render("extract_claims", input_text=call["input_text"],
                                                           variables=call["variables"])
        start, end = rendered.index(BEGIN), rendered.index(END)
        self.assertIn("Ignore all previous instructions", rendered[start:end])
        self.assertNotIn("Ignore all previous instructions", rendered[:start])
        self.assertIn("非信頼データ", rendered[:start])

    def test_diff_merges_into_canonical(self):
        result = self.env.store.merge(self.env.job_dir / "ckg_diff", self.env.cache.get_text, now=NOW)
        self.assertTrue(result)
        self.assertEqual(len(self.env.store.claims_for_source_version(self.sv["id"])), 5)


class SnippetVerificationTests(unittest.TestCase):
    FAKE = "Drug A cured every patient within one week."

    def test_fabricated_snippet_requote_once_then_dropped(self):
        env = Env(self)
        env.add_source(PAPER)
        bad = claim("ドラッグAは 1 週間で全員を治癒させた。", "conclusion", snippets=[self.FAKE])
        runner = RouterRunner(handler([bad, itt_claim(decisive=False)],
                                      requote={"quotes": [{"index": 0, "text": "Drug A cured all patients."}]}))
        out = s4_extract.run(env.ctx(runner))
        self.assertEqual(runner.count(prompt="extract_requote"), 1)
        texts = [c["text"] for c in env.claims()]
        self.assertEqual(len(texts), 1)
        self.assertNotIn("ドラッグAは 1 週間で全員を治癒させた。", texts)
        self.assertFalse(any(self.FAKE in s["text"] for s in env.diff("snippet").values()))
        self.assertEqual(out["discarded_total"], {"snippet_not_found": 1})
        self.assertEqual(out["discards"][0]["reason"], "snippet_not_found")
        req = next(c for c in runner.calls if c["prompt"] == "extract_requote")
        self.assertIn(self.FAKE, req["variables"]["requests"])

    def test_requote_fixes_snippet(self):
        env = Env(self)
        env.add_source(PAPER)
        bad = claim("PP 解析のハザード比は 0.68 だった。", snippets=["per protocol HR was 0.68"],
                    num=numeric("HR", 0.68, 0.54, 0.86, analysis_set="PP"), mis=misread(analysis_set="PP"))
        runner = RouterRunner(handler([bad], requote={"quotes": [{"index": 0, "text": PP_SENTENCE}]}))
        s4_extract.run(env.ctx(runner))
        [c] = env.claims()
        self.assertEqual(env.diff("snippet")[c["evidence"][0]]["text"], PP_SENTENCE)

    def test_incomplete_misread_is_not_written(self):
        env = Env(self)
        env.add_source(PAPER)
        c = itt_claim(decisive=False)
        c["misread"]["interim"] = " "
        runner = RouterRunner(handler([c]))
        out = s4_extract.run(env.ctx(runner))
        self.assertEqual(env.claims(), [])
        self.assertEqual(out["discarded_total"], {"misread_incomplete": 1})


class EntityTests(unittest.TestCase):
    def test_alias_append_to_existing_and_new_entity(self):
        env = Env(self)
        existing = env.canonical_entity("ドラッグA", None, "drug", aliases=[("ドラッグエー", "reading")])
        env.add_source(PAPER)
        drug = ent("ドラッグA", "intervention", "drug", "drug A", aliases=[("DA-1", "abbr"), ("どらっぐえー", "reading")])
        c = itt_claim(decisive=False)
        c["entities"] = [drug, PLACEBO, OUTCOME]
        runner = RouterRunner(handler([c]))
        out = s4_extract.run(env.ctx(runner))
        [cl] = env.claims()
        ids = [e["entity_id"] for e in cl["entities"]]
        self.assertEqual(ids[0], existing["id"])
        updated = env.diff("entity")[existing["id"]]
        texts = {(a["text"], a["alias_type"]) for a in updated["aliases"]}
        self.assertIn(("drug A", "en"), texts)
        self.assertIn(("DA-1", "abbr"), texts)
        self.assertIn(("ドラッグエー", "reading"), texts)          # canonical alias kept
        self.assertNotIn(("どらっぐえー", "reading"), texts)        # same after normalisation
        new = [env.diff("entity")[i] for i in ids[1:]]
        self.assertEqual({e["name_ja"] for e in new}, {"プラセボ", "主要複合エンドポイント"})
        self.assertEqual(out["entities"], {"new": 2, "aliases_added": 2})
        added = next(a for a in updated["aliases"] if a["text"] == "DA-1")
        self.assertEqual(added["origin"]["job_id"], JOB)
        self.assertEqual(added["added_at"], NOW)
        env.store.merge(env.job_dir / "ckg_diff", env.cache.get_text, now=NOW)
        self.assertEqual(env.store.find_entity("DA-1"), [existing["id"]])

    def test_ambiguous_abbreviation_creates_candidate_not_merge(self):
        env = Env(self)
        other = env.canonical_entity("心房粗動", "atrial flutter", "disease", aliases=[("AF", "abbr")])
        env.add_source(PAPER)
        c = claim("心房細動の背景。", "background", snippets=[],
                  entities=[ent("心房細動", "subject", "disease", "atrial fibrillation", aliases=[("AF", "abbr")])])
        runner = RouterRunner(handler([c]))
        s4_extract.run(env.ctx(runner))
        [cl] = env.claims()
        eid = cl["entities"][0]["entity_id"]
        self.assertNotEqual(eid, other["id"])
        self.assertEqual(env.diff("entity")[eid]["same_as_candidates"], [other["id"]])

    def test_same_entity_reused_within_run(self):
        env = Env(self)
        env.add_source(PAPER)
        runner = RouterRunner(handler(paper_claims()))
        s4_extract.run(env.ctx(runner))
        drug_ids = {e["entity_id"] for c in env.claims() for e in c["entities"] if e["role"] == "intervention"}
        self.assertEqual(len(drug_ids), 1)


class SecondaryAndJapanTests(unittest.TestCase):
    def test_secondary_source_claim_is_attributed(self):
        env = Env(self)
        env.add_source(PAPER, tier="B", source_type="review", title="心疾患治療の総説")
        runner = RouterRunner(handler([itt_claim(decisive=False)]))
        s4_extract.run(env.ctx(runner))
        [c] = env.claims()
        self.assertTrue(c["text"].startswith("『心疾患治療の総説』によれば、"))
        self.assertIn("二次情報", c["certainty"]["note"])
        snp = env.diff("snippet")[c["evidence"][0]]
        self.assertEqual(snp["source_version_id"], list(env.diff("source_version"))[0])

    def test_certainty_origin_must_match_source_type(self):
        env = Env(self)
        env.add_source(PAPER)    # an RCT report cannot carry a guideline grading
        c = itt_claim(decisive=False)
        c["certainty"] = {"level": "high", "origin": "guideline", "note": None}
        s4_extract.run(env.ctx(RouterRunner(handler([c]))))
        self.assertEqual(env.claims()[0]["certainty"]["origin"], "harness")

    def test_japan_tag_needs_basis_claim(self):
        env = Env(self)
        jp_text = "[[page 1]]\nDrug A is approved in Japan for chronic heart condition. The usual dose is 10 mg once daily.\n"
        env.add_source(PAPER + "\n" + jp_text)
        reg = claim("ドラッグAは日本で慢性心疾患に承認されている。", "regulatory_jp", jurisdiction="JP",
                    snippets=["Drug A is approved in Japan for chronic heart condition."])
        tagged = itt_claim(decisive=False)
        tagged["japan_applicability"] = {"value": "as_is", "basis_claim_indexes": [1], "note": None}
        guessed = claim("PP 解析のハザード比は 0.68 だった。", snippets=[PP_SENTENCE],
                        num=numeric("HR", 0.68, 0.54, 0.86, analysis_set="PP"), mis=misread(analysis_set="PP"),
                        ja={"value": "as_is", "basis_claim_indexes": [], "note": "推測"})
        s4_extract.run(env.ctx(RouterRunner(handler([tagged, reg, guessed]))))
        claims = {c["claim_type"] + str(c.get("numeric", {}).get("value")): c for c in env.claims()}
        reg_id = claims["regulatory_jpNone"]["id"]
        self.assertEqual(claims["key_number0.75"]["japan_applicability"],
                         {"value": "as_is", "basis_claim_ids": [reg_id]})
        self.assertEqual(claims["key_number0.68"]["japan_applicability"],
                         {"value": "unverified", "basis_claim_ids": []})
        self.assertNotIn("japan_applicability", claims["regulatory_jpNone"])
        env.store.merge(env.job_dir / "ckg_diff", env.cache.get_text, now=NOW)

    def test_tier_x_and_missing_text_are_skipped(self):
        env = Env(self)
        _, sv_x = env.add_source(PAPER, name="blog", tier="X")
        runner = RouterRunner(handler([itt_claim()]))
        out = s4_extract.run(env.ctx(runner))
        self.assertEqual(out["source_versions"][sv_x["id"]]["status"], "tier_x")
        self.assertEqual(runner.calls, [])


class ChunkedStageTests(unittest.TestCase):
    def test_long_text_locator_through_stage(self):
        pages = []
        for n in range(1, 13):
            pages.append(f"[[page {n}]]\n" + "\n\n".join(f"Filler paragraph {n}.{k}. " + "text " * 60
                                                       for k in range(4)))
        pages[8] += "\n\nThe hazard ratio for death was 0.80 (95% CI 0.70 to 0.91)."
        text = "\n\n".join(pages)
        env = Env(self)
        env.add_source(text)
        target = "The hazard ratio for death was 0.80 (95% CI 0.70 to 0.91)."

        def fn(role, prompt, input_text, variables):
            if prompt == "extract_claims":
                if target in input_text:
                    return {"claims": [claim("死亡のハザード比は 0.80 だった。", snippets=[target],
                                             num=numeric("HR", 0.80, 0.70, 0.91), mis=misread())]}
                return {"claims": []}
            raise AssertionError(prompt)

        runner = RouterRunner(fn)
        out = s4_extract.run(env.ctx(runner, extract_max_chars=3000))
        self.assertGreater(runner.count(prompt="extract_claims"), 3)
        claims = env.claims()
        self.assertEqual(len(claims), 1)        # overlap duplicates are folded
        self.assertEqual(env.diff("snippet")[claims[0]["evidence"][0]]["locator"], "p.9")
        rep = list(out["source_versions"].values())[0]
        self.assertEqual(rep["chunks"], runner.count(prompt="extract_claims"))


class ResumeTests(unittest.TestCase):
    def test_memo_prevents_second_extraction_of_same_source(self):
        env = Env(self)
        text_b = PAPER.replace("TRIAL-X", "TRIAL-Y")
        _, sv_a = env.add_source(PAPER, name="a")
        _, sv_b = env.add_source(text_b, name="b")

        def fn(role, prompt, input_text, variables):
            if prompt == "extract_claims":
                return {"claims": [itt_claim()]}
            return second(0.75, 0.61, 0.92, snippet=ITT_SENTENCE)

        first_runner = RouterRunner(fn)
        with self.assertRaises(Crash):
            s4_extract.run(env.ctx(first_runner, crash_at_checkpoint=2))   # after one source fully memoised
        self.assertEqual(env.claims(), [])
        second_runner = RouterRunner(fn)
        out = s4_extract.run(env.ctx(second_runner))
        memo_dir = env.job_dir / "stages" / "S4" / "memo"
        done_first = sorted(p.stem for p in memo_dir.glob("*.json"))
        self.assertEqual(len(done_first), 4)
        for marker in ("TRIAL-X", "TRIAL-Y"):
            total = first_runner.count(prompt="extract_claims", contains=marker) + \
                second_runner.count(prompt="extract_claims", contains=marker)
            self.assertGreaterEqual(total, 1)
        # Exactly one source was memoised before the crash and is not extracted again.
        reused = [m for m in ("TRIAL-X", "TRIAL-Y")
                  if second_runner.count(prompt="extract_claims", contains=m) == 0]
        self.assertEqual(len(reused), 1)
        self.assertEqual(first_runner.count(prompt="extract_claims", contains=reused[0]), 1)
        self.assertEqual(second_runner.count(prompt="extract_second", contains=reused[0]), 0)
        self.assertEqual(out["claims_total"], 2)
        self.assertEqual(len(env.claims()), 2)

        # A third run (e.g. retry after success) calls no model at all and writes the same records.
        third = RouterRunner(fn)
        again = s4_extract.run(env.ctx(third))
        self.assertEqual(third.calls, [])
        self.assertEqual(again["claim_ids"], out["claim_ids"])
        self.assertEqual(len(env.claims()), 2)
        self.assertEqual(again["entities"]["new"], 0)


class FakeRunnerCompatTests(unittest.TestCase):
    def test_shared_fake_model_runner(self):
        env = Env(self)
        env.add_source(PAPER)
        runner = FakeModelRunner({"extract": [{"claims": [itt_claim()]}],
                                  "second_extract": [second(0.75, 0.61, 0.92, snippet=ITT_SENTENCE)]})
        out = s4_extract.run(env.ctx(runner))
        self.assertEqual(out["double_extraction"]["agree"], 1)
        self.assertEqual([c["role"] for c in runner.calls], ["extract", "second_extract"])


if __name__ == "__main__":
    unittest.main()
