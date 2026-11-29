"""Double extraction and D-10 reconciliation (R-9-5〜R-9-7)."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from harness.config import ConfigError, load_config
from harness.extract import double as dbl
from harness.extract import s4_extract
from harness.models.prompts import PromptStore
from tests.fixtures_extract.helpers import (
    ITT_SENTENCE, PAPER, PP_SENTENCE, ROOT, Env, RouterRunner, itt_claim, second,
)

FIRST = {"measure": "HR", "value": 0.75, "ci_low": 0.61, "ci_high": 0.92, "ci_level": 95, "unit": None,
         "analysis_set": "ITT"}


class CompareTests(unittest.TestCase):
    def test_agree_with_synonyms(self):
        r = dbl.compare(FIRST, second(0.750, 0.61, 0.92, measure="Hazard ratio", analysis_set="ITT"),
                        [ITT_SENTENCE])
        self.assertEqual(r["status"], "agree")

    def test_one_side_matches_snippet_numbers(self):
        r = dbl.compare(FIRST, second(0.57, 0.61, 0.92), [ITT_SENTENCE])
        self.assertEqual((r["status"], r["adopted"]), ("machine_resolved", "first"))
        r = dbl.compare(dict(FIRST, value=0.57), second(0.75, 0.61, 0.92), [ITT_SENTENCE])
        self.assertEqual((r["status"], r["adopted"]), ("machine_resolved", "second"))
        self.assertIn("第2抽出の値を採用", r["note"])

    def test_neither_matches(self):
        r = dbl.compare(dict(FIRST, value=0.57), second(0.58, 0.61, 0.92), [ITT_SENTENCE])
        self.assertEqual(r["status"], "disagree")
        self.assertEqual(r["second_value"]["value"], 0.58)
        self.assertIn("0.57", r["note"])
        self.assertIn("0.58", r["note"])

    def test_both_match_is_disagree(self):
        r = dbl.compare(dict(FIRST, value=0.68, ci_low=0.54, ci_high=0.86), second(0.75, 0.61, 0.92),
                        [PP_SENTENCE, ITT_SENTENCE])
        self.assertEqual(r["status"], "disagree")

    def test_categorical_mismatch_is_not_machine_resolved(self):
        for kw in ({"analysis_set": "PP"}, {"measure": "OR"}, {"unit": "%"}):
            out = second(0.75, 0.61, 0.92)
            out.update(kw)
            r = dbl.compare(FIRST, out, [ITT_SENTENCE])
            self.assertEqual(r["status"], "disagree", kw)
            self.assertIn(next(iter(kw)), r["fields"])

    def test_not_found(self):
        r = dbl.compare(FIRST, second(None, None, None, measure=None, analysis_set="not_reported", found=False),
                        [ITT_SENTENCE])
        self.assertEqual(r["status"], "disagree")

    def test_target_description_masks_first_values(self):
        num = {"measure": "HR", "value": 0.75, "ci_low": 0.61, "ci_high": 0.92,
               "outcome": "主要複合エンドポイント（HR 0.75）", "population": "ITT 0.61–0.92 の集団",
               "intervention": "ドラッグA", "comparison": "プラセボ", "follow_up": "2.5年"}
        t = dbl.target_description(num)
        for v in ("0.75", "0.61", "0.92"):
            self.assertNotIn(v, t)
        self.assertIn("2.5年", t)
        self.assertIn("プラセボ", t)


def handler_for(first_claims, second_out):
    def handler(role, prompt, input_text, variables):
        if role == "extract" and prompt == "extract_claims":
            return {"claims": first_claims}
        if role == "second_extract":
            return second_out
        raise AssertionError((role, prompt))
    return handler


class StageDoubleTests(unittest.TestCase):
    def run_case(self, first, second_out):
        env = Env(self)
        env.add_source(PAPER)
        runner = RouterRunner(handler_for([first], second_out))
        out = s4_extract.run(env.ctx(runner))
        claims = env.claims()
        self.assertEqual(len(claims), 1)
        return env, runner, out, claims[0]

    def test_agree(self):
        _, _, out, c = self.run_case(itt_claim(), second(0.75, 0.61, 0.92, snippet=ITT_SENTENCE))
        self.assertEqual(c["double_extraction"]["status"], "agree")
        self.assertEqual(c["double_extraction"]["model"], "claude-haiku-5-5")
        self.assertEqual(out["double_extraction"], {"agree": 1, "machine_resolved": 0, "disagree": 0, "total": 1})

    def test_machine_resolved_first(self):
        _, _, out, c = self.run_case(itt_claim(), second(0.57, 0.61, 0.92))
        self.assertEqual(c["double_extraction"]["status"], "machine_resolved")
        self.assertEqual(c["numeric"]["value"], 0.75)
        self.assertEqual(c["double_extraction"]["second_value"]["value"], 0.57)
        self.assertEqual(out["double_extraction"]["machine_resolved"], 1)

    def test_machine_resolved_second_value_adopted(self):
        _, _, _, c = self.run_case(itt_claim(value=0.57), second(0.75, 0.61, 0.92, snippet=ITT_SENTENCE))
        self.assertEqual(c["double_extraction"]["status"], "machine_resolved")
        self.assertEqual(c["numeric"]["value"], 0.75)
        self.assertIn("第2抽出の値を採用", c["double_extraction"]["note"])

    def test_disagree_keeps_both(self):
        # D-100: both values are written in the source (ITT and PP sentences), so neither side is
        # settled by the snippets. A first value written nowhere is discarded (number_not_in_snippet,
        # tests/test_cond1fix3_s4_number_check.py).
        _, _, out, c = self.run_case(itt_claim(), second(0.68, 0.54, 0.86, snippet=PP_SENTENCE))
        self.assertEqual(c["double_extraction"]["status"], "disagree")
        self.assertEqual(c["numeric"]["value"], 0.75)
        self.assertEqual(c["double_extraction"]["second_value"]["value"], 0.68)
        self.assertEqual(out["double_extraction"]["disagree"], 1)

    def test_pp_value_mislabelled_as_itt_is_detected(self):
        """Scripted first extraction takes the per-protocol HR and calls it ITT."""
        first = itt_claim(value=0.68, lo=0.54, hi=0.86, snippet=PP_SENTENCE, analysis_set="ITT")
        first["numeric"]["arms"] = []   # D-100: the PP sentence gives no arm counts (the ITT ones are not in it)
        _, _, out, c = self.run_case(first, second(0.75, 0.61, 0.92, snippet=ITT_SENTENCE))
        self.assertEqual(c["double_extraction"]["status"], "disagree")
        self.assertEqual(c["double_extraction"]["second_value"]["value"], 0.75)
        self.assertEqual(out["double_extraction"]["disagree"], 1)

    def test_second_prompt_never_contains_first_values(self):
        first = itt_claim()
        first["numeric"]["population"] = "HR 0.75 (0.61-0.92) の ITT 集団"
        env, runner, _, _ = self.run_case(first, second(0.75, 0.61, 0.92, snippet=ITT_SENTENCE))
        calls = [c for c in runner.calls if c["role"] == "second_extract"]
        self.assertEqual(len(calls), 1)
        rendered, version = PromptStore(ROOT / "prompts").render("extract_second", input_text="",
                                                                 variables=calls[0]["variables"])
        self.assertEqual(version, "extract_second.v1")
        for v in ("0.75", "0.61", "0.92"):
            self.assertNotIn(v, rendered)
        self.assertEqual(set(calls[0]["variables"]), {"target"})
        self.assertIn("主要複合エンドポイント", calls[0]["variables"]["target"])
        self.assertEqual(calls[0]["input_text"], PAPER)   # the same source text, as data

    def test_non_decisive_key_number_is_not_double_extracted(self):
        env = Env(self)
        env.add_source(PAPER)
        runner = RouterRunner(handler_for([itt_claim(decisive=False)], None))
        out = s4_extract.run(env.ctx(runner))
        self.assertEqual(runner.count(role="second_extract"), 0)
        self.assertEqual(env.claims()[0]["double_extraction"]["status"], "not_applicable")
        self.assertEqual(out["double_extraction"]["total"], 0)


class FamilyTests(unittest.TestCase):
    def same_family_config(self):
        cfg = copy.deepcopy(load_config(ROOT / "config" / "sfmh.toml"))
        cfg["models"]["roles"]["second_extract"] = cfg["models"]["roles"]["extract"]
        return cfg

    def test_stage_refuses_same_family(self):
        env = Env(self)
        env.config = self.same_family_config()
        env.add_source(PAPER)
        runner = RouterRunner(handler_for([itt_claim()], second(0.75, 0.61, 0.92)))
        with self.assertRaises(s4_extract.ExtractConfigError):
            s4_extract.run(env.ctx(runner))
        self.assertEqual(runner.calls, [])

    def test_config_loader_refuses_same_family(self):
        text = (ROOT / "config" / "sfmh.toml").read_text(encoding="utf-8")
        text = text.replace('second_extract = "haiku"', 'second_extract = "luna"')
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sfmh.toml"
            p.write_text(text, encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(p)

    def test_runtime_family_check(self):
        env = Env(self)
        env.add_source(PAPER)
        runner = RouterRunner(handler_for([itt_claim()], second(0.75, 0.61, 0.92)),
                              families={"second_extract": ("gpt-6-luna", "luna")})
        with self.assertRaises(s4_extract.ExtractConfigError):
            s4_extract.run(env.ctx(runner))


if __name__ == "__main__":
    unittest.main()
