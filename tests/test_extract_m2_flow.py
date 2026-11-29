"""WP-M2-10 (3): participant-flow counts outside the claim's snippet (D-67 残件 (3)).

The fixture `guideline_table_flow.txt` is a synthetic guideline page: a table whose
footnote says 「脱落例を除いた 117 例（術式 X 58 例/術式 Y 59 例）の集計」, and a result
paragraph with 「登録された 258 例のうち 22 例が追跡不能」. S4 adds those counts to the
claim's quantities with the sentence as an extra verbatim snippet; the snippet
existence check (MC-3) passes; a count in another paragraph is not taken.
"""

import unittest
from pathlib import Path

from harness import util
from harness.ckg import CKGView
from harness.extract import flow as F
from harness.extract import s4_extract
from harness.gate import checks as GC
from harness.write import numbers as NP
from tests.fixtures_extract.helpers import Env, RouterRunner, claim, ent, misread, numeric

TEXT = (Path(__file__).resolve().parent / "fixtures_extract" / "guideline_table_flow.txt").read_text(encoding="utf-8")
TABLE_CELL = "40.6（12.2）/41.9（13.0）"
RESULT = "術式 X 群と術式 Y 群の運動スコアの平均差は −2.40 点（95% CI −4.10〜−0.70）であった．"
FOOTNOTE = "＊1　脱落例を除いた 117 例（術式 X 58 例/術式 Y 59 例）の集計．"
LOST = "同じ段落の記載として，登録された 258 例のうち 22 例が追跡不能となった．"
ENTS = [ent("術式X", "intervention", "procedure", "procedure X"), ent("術式Y", "comparator", "procedure", "procedure Y")]


def _handler(first_claims):
    def fn(role, prompt, input_text, variables):
        if prompt == "extract_claims":
            return {"claims": first_claims}
        raise AssertionError(prompt)
    return fn


def table_claim():
    num = numeric("平均（標準偏差）", "40.6", None, None, analysis_set="not_reported", unit=None)
    num["outcome"] = "オフ時の運動スコア"
    return claim("STUDY-Z の術式 X 群のオフ時運動スコアは平均 40.6 であった。", snippets=[TABLE_CELL],
                 snippet_type="table_cell", num=num, mis=misread(analysis_set="not_reported"), entities=ENTS)


def result_claim():
    return claim("術式 X 群と術式 Y 群の運動スコアの平均差は −2.40 点であった。", snippets=[RESULT],
                 num=numeric("平均差", -2.40, -4.10, -0.70, analysis_set="not_reported", unit="点"),
                 mis=misread(analysis_set="not_reported"), entities=ENTS)


class StageFlowTests(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src, self.sv = self.env.add_source(TEXT, title="架空のガイドライン", source_type="guideline")
        self.out = s4_extract.run(self.env.ctx(RouterRunner(_handler([table_claim(), result_claim()]))))
        self.claims = {c["numeric"]["value"]: c for c in self.env.claims()}
        self.snippets = self.env.diff("snippet")

    def test_footnote_count_reaches_the_table_claim(self):
        c = self.claims["40.6"]
        q = {x["value"]: x for x in c["numeric"]["quantities"]}
        self.assertEqual(set(q), {117, 58, 59})
        self.assertEqual(q[117]["label"], "脱落例を除いた")
        self.assertEqual(q[117]["unit"], "例")
        self.assertIn("術式 X", q[58]["label"])
        self.assertIn("脱落例を除いた", q[58]["label"])
        self.assertIsNone(q[117]["stage"])                 # the stage is not guessed from 「脱落」
        texts = [self.snippets[s]["text"] for s in c["evidence"]]
        self.assertEqual(texts, [TABLE_CELL, FOOTNOTE])
        self.assertEqual(self.snippets[c["evidence"][1]]["snippet_type"], "table_cell")
        self.assertIn(117.0, NP.claim_numbers(c))           # NP-3 no longer reports it as unextracted

    def test_same_paragraph_counts_reach_the_result_claim(self):
        c = self.claims[-2.40]
        q = {x["value"]: x for x in c["numeric"]["quantities"]}
        self.assertEqual(set(q), {258, 22})
        self.assertEqual(q[258]["label"], "登録された")
        self.assertNotIn(400, q)                            # another paragraph (STUDY-W) is not taken
        texts = [self.snippets[s]["text"] for s in c["evidence"]]
        self.assertEqual(texts, [RESULT, LOST])

    def test_snippet_existence_check_passes(self):
        view = CKGView(self.env.store, self.env.job_dir / "ckg_diff")
        ids = [c["id"] for c in self.claims.values()]
        article = {"claim_usage": [{"claim_id": i} for i in ids]}
        res = GC.check_snippets(article, {"top": {}}, view, self.env.cache)
        self.assertTrue(res["passed"], res)
        for s in self.snippets.values():
            self.assertTrue(util.snippet_exists(s["text"], TEXT))
            self.assertNotIn("[[page", s["text"])

    def test_stage_report_and_merge(self):
        self.assertEqual(self.out["flow_counts"]["added"], 5)
        self.assertEqual({i["value"] for i in self.out["flow_counts"]["items"]}, {117, 58, 59, 258, 22})
        self.env.store.merge(self.env.job_dir / "ckg_diff", self.env.cache.get_text, now="2026-11-27T12:00:00+09:00")


class FlowUnitTests(unittest.TestCase):
    def test_counts_need_a_flow_word_and_a_count_unit(self):
        cfg = F.FlowConfig()
        self.assertEqual([c["value"] for c in F.counts_in_sentence("In total, 250 patients were randomized.", cfg)],
                         [250])
        self.assertEqual(F.counts_in_sentence("The mean age was 61 years in 250 patients.", cfg), [])
        self.assertEqual(F.counts_in_sentence("2019 年に登録が完了した．", cfg), [])
        self.assertEqual(F.counts_in_sentence("ITT 解析では 120 例で事象が起きた．", cfg), [])   # analysis-set name only

    def test_already_carried_numbers_are_not_added(self):
        c = result_claim()
        c["numeric"]["quantities"] = [{"label": "登録", "value": 258, "unit": "例", "stage": "enrolled",
                                       "analysis_set": None, "reason": None}]
        ex = {"claims": [{"id": "claim_0000000000000001", "claim": c,
                          "snippets": [dict(s) for s in c["snippets"]]}]}
        out, added = F.add_flow_counts(ex, TEXT)
        self.assertEqual([a["value"] for a in added], [22])
        self.assertEqual(len(ex["claims"][0]["claim"]["numeric"]["quantities"]), 1)   # input not mutated

    def test_claim_without_numeric_is_left_alone(self):
        c = claim("STUDY-Z は術式を比べた。", "background", snippets=[RESULT], entities=ENTS)
        ex = {"claims": [{"id": "claim_0000000000000002", "claim": c, "snippets": [dict(s) for s in c["snippets"]]}]}
        out, added = F.add_flow_counts(ex, TEXT)
        self.assertIs(out, ex)
        self.assertEqual(added, [])


if __name__ == "__main__":
    unittest.main()
