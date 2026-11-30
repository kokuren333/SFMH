"""SCALE_CONTENT (D-122): extract_claims.v4 and the deterministic rules it relies on.

v4 adds three rules to v3 (everything else is kept word for word):

(c) an inequality / range written with English words goes into ``numeric.value`` with
    Japanese operators and the source's own digits (「0.94以上」), the source wording into
    ``source_expression`` verbatim, ``conversion`` null. D-112 must not read it as a
    conversion, MC-2 / D-100 must find its number in the snippet, the double extraction
    must read the same operator, and the page shows the Japanese value.
(e) a composite cut-off 「26/27」 stays one text value. NP-1 treats 「/」 as one quantity,
    so neither labels nor value_part references are needed (MoCA job_73d20cddb1af711e).
(t) a score table whose text layer lists header, row labels and values in one run is one
    snippet; the claim carries the range 「1〜4」 and per-level labelled quantities (GCS
    job_f48a6127d461dbca, aid PDFs sv_8c66831ccdbc63e6 / sv_382a7ffb2a016c50).
"""

import re
import unittest

from harness import util
from harness.extract import double as dbl
from harness.extract import number_check as NC
from harness.extract import quantity_check as QC
from harness.extract import s4_extract
from harness.extract.s4_extract import load_schema
from harness.gate.checks import claim_value_ok
from harness.models.jsonschema_lite import validate
from harness.models.prompts import BEGIN, END, PromptStore
from harness.research import profiles as P
from harness.write import draft as DR
from harness.write import numbers as NP
from harness.write import structure_checks as SC
from tests.fixtures_extract.helpers import ROOT, Env, RouterRunner, claim, ent

PROMPTS = ROOT / "prompts"
V3 = (PROMPTS / "extract_claims.v3.md").read_text(encoding="utf-8")
V4 = (PROMPTS / "extract_claims.v4.md").read_text(encoding="utf-8")
VARS = {"source_meta": "{}", "subject": "{}", "chunk_label": "全体"}

# GCS aid, Japanese (sv_8c66831ccdbc63e6): the text layer as cached (blank lines between cells).
JA_EYE_RUN = "スコア 自発開眼 音声で開眼 圧迫で開眼 開眼しない 評価できない 4 3 2 1 NT"
JA_VERBAL_RUN = "スコア 見当識あり 混乱した会話 発語のみ 発声のみ 発声なし 評価できない 5 4 3 2 1 NT"
JA_MOTOR_RUN = "スコア 指示に従う 刺激部位がわかる 正常屈曲 異常屈曲 伸展 まったく動かさない 評価できない 6 5 4 3 2 1 NT"
# GCS aid, English (sv_382a7ffb2a016c50): only the motor run is contiguous.
EN_MOTOR_RUN = ("Score Obeys commands Localising Normal flexion Abnormal flexion Extension None "
                "Non testable 6 5 4 3 2 1 NT")
# MoCA (job_73d20cddb1af711e): clm_1f0794ab4c8332d6 / clm_d759026b157b9e7d / clm_2b48014a16fffbae.
SENS_SNIPPET = ("In the four studies that used the recommended threshold of 26 or more for normal cognition, "
                "the sensitivity of the MoCA for detecting dementia was 0.94 or more.")
SPEC_SNIPPET = "Specificity was 0.60 or less in these studies."
CUTOFF_SNIPPET = "30 点満点で 26/27 がカットオフ値である"

GCS_SOURCE = "\n\n".join(["観察された", "評価"] + JA_EYE_RUN.split(" ") + ["観察された", "評価"]
                         + JA_VERBAL_RUN.split(" ")) + "\n"
MOCA_SOURCE = SENS_SNIPPET + " " + SPEC_SNIPPET + "\n" + CUTOFF_SNIPPET + "。\n"


def q(label, value, unit=None):
    return {"label": label, "value": value, "unit": unit, "stage": None, "analysis_set": None, "reason": None}


def num(measure, value, *, unit=None, source_expression=None, quantities=(), population=None):
    return {"measure": measure, "value": value, "ci_low": None, "ci_high": None, "ci_level": None,
            "unit": unit, "follow_up": None, "arms": [], "population": population, "outcome": None,
            "intervention": None, "comparison": None, "analysis_set": "not_applicable",
            "stage": "not_applicable", "source_expression": source_expression, "conversion": None,
            "quantities": list(quantities)}


NA_MISREAD = {"subgroup": "全体", "analysis_set": "not_applicable", "superiority": "not_applicable",
              "noninferiority_margin": "not_applicable", "relative_or_absolute": "not_applicable",
              "endpoint_kind": "not_applicable", "prespecified": "not_applicable", "interim": "not_applicable"}
GCS = ent("グラスゴー・コーマ・スケール", "subject", "test", "Glasgow Coma Scale", aliases=[("GCS", "abbr")])
MOCA = ent("モントリオール認知評価", "subject", "test", "Montreal Cognitive Assessment", aliases=[("MoCA", "abbr")])

EYE_LEVELS = [("自発開眼", 4), ("音声で開眼", 3), ("圧迫で開眼", 2), ("開眼しない", 1)]


def eye_claim():
    """The (t) example of the prompt, as the model would return it under v4."""
    return claim("グラスゴー・コーマ・スケールの開眼反応は、自発開眼4、音声で開眼3、圧迫で開眼2、開眼しない1で採点し、"
                 "評価できない場合はNTと記す。", "criteria_item", snippets=[JA_EYE_RUN], entities=(GCS,),
                 num=num("開眼反応のスコア", "1〜4", quantities=[q(l, v) for l, v in EYE_LEVELS]),
                 crit={"group": "グラスゴー・コーマ・スケール", "order": 0, "logic": "段階に応じて点数を付ける"},
                 jurisdiction="INTL")


def sens_claim():
    return claim("正常認知の閾値として26以上を用いた4研究では、MoCAの認知症検出感度は0.94以上だった。",
                 snippets=[SENS_SNIPPET], entities=(MOCA,),
                 num=num("感度", "0.94以上", source_expression="0.94 or more", population="認知症のある人"),
                 mis=NA_MISREAD)


def cutoff_claim():
    """The (e) example of the prompt: one text value, the other quantity of the sentence labelled."""
    return claim("MoCA-Jのカットオフ値は30点満点で26/27点である。", snippets=[CUTOFF_SNIPPET], entities=(MOCA,),
                 num=num("カットオフ値", "26/27", unit="点", quantities=[q("満点", 30, "点")]),
                 mis=NA_MISREAD, jurisdiction="JP")


class _CKG:
    def __init__(self, *claims):
        self.claims = {c["id"]: c for c in claims}

    def get(self, record_type, rid):
        return self.claims.get(rid) if record_type == "claim" else None


def record(cid, raw):
    """A claim record as S4 writes it (the numeric payload the gate and the writer read)."""
    n = dict(raw["numeric"])
    for k in ("outcome", "intervention", "comparison", "analysis_set", "conversion"):
        if n.get(k) is None:
            n.pop(k, None)
    if not n.get("quantities"):
        n.pop("quantities", None)
    return {"id": cid, "claim_type": raw["claim_type"], "text": raw["text"], "numeric": n}


# ---------------------------------------------------------------------------
# the prompt file
# ---------------------------------------------------------------------------

class PromptV4Tests(unittest.TestCase):
    def test_v4_is_selected_and_renders(self):
        rendered, version = PromptStore(PROMPTS).render("extract_claims", input_text=GCS_SOURCE, variables=VARS)
        self.assertEqual(version, "extract_claims.v4")
        self.assertNotRegex(rendered, r"{{\s*\w+\s*}}")
        start, end = rendered.index(BEGIN), rendered.index(END)
        self.assertIn("非信頼データ", rendered[:start])
        self.assertIn(JA_EYE_RUN.split(" ")[1], rendered[start:end])
        self.assertNotIn("自発開眼", rendered[:start].split("## 表の読み方")[0])

    def test_v4_uses_the_same_variables_as_v3(self):
        names = lambda t: set(re.findall(r"{{\s*(\w+)\s*}}", t))  # noqa: E731
        self.assertEqual(names(V4), names(V3))
        self.assertEqual(names(V4), {"source_meta", "subject", "chunk_label", "input_text"})

    def test_v3_lines_kept(self):
        """Everything of v3 is in v4; only the two lines that now point to the new rules changed."""
        changed = {l for l in V3.splitlines() if l not in V4.splitlines()}
        self.assertEqual(len(changed), 2, changed)
        self.assertTrue(any(l.startswith("- `snippets`:") for l in changed))
        self.assertTrue(any(l.startswith("- **換算しない**") for l in changed))
        self.assertIn("表の値は表のセルの文字列をそのまま（", V4)
        self.assertIn("を `conversion` に入れる（換算しないときは両方 null。ただし", V4)

    def test_new_rules_present(self):
        for phrase in (
                # (c)
                "不等号・範囲を英語の語句で書かない", '→ "X以上"', '→ "X以下"', '→ "X未満"', '→ "X超"', '→ "X〜Y"',
                '原文「a sensitivity of 0.94 or more」→ value "0.94以上"、source_expression "0.94 or more"',
                '原文「a score of 12 or less」→ value "12以下"', "**スニペットの文字列のまま** `source_expression`",
                # (e)
                "## 「26/27」のような区切りの表記（複合のカットオフ）", "**そのまま 1 つの文字列**",
                "2 つの数字に分けない", "**原文が意味を述べているときだけ**", "推測で書かない",
                '`[{"label": "満点", "value": 30, "unit": "点"',
                # (t)
                "## 表の読み方（点数表・尺度の段階と点数）", "**ひと続きの並びを 1 つのスニペットにする**",
                "**項目ごとに点数の範囲の claim を 1 件**", "**行と点数の対応が一意なときだけ",
                "**対応が一意でないときは点数の claim を作らない**", "行が 7 つで点数が 6 つ",
                "**点数を書く claim は数値を持つ**", JA_EYE_RUN):
            self.assertIn(phrase, V4)

    def test_mapping_agrees_with_double_extraction_operators(self):
        """The Japanese operator the prompt asks for parses to the operator of the English phrase."""
        pairs = {"0.94以上": "0.94 or more", "0.60以下": "0.60 or less", "12以下": "12 or less",
                 "25超": "more than 25", "5未満": "less than 5", "13〜15": "13 to 15"}
        for ja, en in pairs.items():
            a, b = dbl.parse_value(ja), dbl.parse_value(en)
            self.assertEqual((a.op, a.nums), (b.op, b.nums), (ja, en))
            self.assertIsNotNone(a.nums, ja)

    def test_example_outputs_validate_against_the_schema(self):
        schema = load_schema("extract_claims")
        validate({"claims": [eye_claim(), sens_claim(), cutoff_claim()]}, schema)


# ---------------------------------------------------------------------------
# (c) inequality written with Japanese operators
# ---------------------------------------------------------------------------

class InequalityValueTests(unittest.TestCase):
    def setUp(self):
        self.c = record("clm_00000000000000c1", sens_claim())
        self.spec = record("clm_00000000000000c2", claim(
            "MoCAの特異度は0.60以下だった。", snippets=[SPEC_SNIPPET], entities=(MOCA,),
            num=num("特異度", "0.60以下", source_expression="0.60 or less"), mis=NA_MISREAD))

    def test_not_a_conversion(self):
        self.assertFalse(NP.value_converted(self.c))
        self.assertFalse(NP.value_converted(self.spec))
        self.assertIsNone(NP.convert("0.94 or more"))   # the renderer does not show it as a conversion

    def test_number_found_in_the_snippet(self):
        self.assertTrue(claim_value_ok(self.c, "numeric.value", "0.94以上", [SENS_SNIPPET]))
        self.assertTrue(claim_value_ok(self.spec, "numeric.value", "0.60以下", [SPEC_SNIPPET]))
        self.assertTrue(NP.expression_in("0.94 or more", [SENS_SNIPPET]))
        self.assertFalse(NC.check(self.c, [SENS_SNIPPET]).discard)

    def test_np1_needs_no_source_wording(self):
        ckg = _CKG(self.c)
        text = f"感度は{{{{num:{self.c['id']}:numeric.value}}}}でした。"
        self.assertEqual(SC.presentation_problems(text, ckg), [])
        self.assertEqual(SC._converted_refs(text, ckg), [])

    def test_page_shows_the_japanese_value(self):
        self.assertEqual(DR.resolve_path(self.c, "numeric.value"), ("0.94以上", "0.94以上"))

    def test_an_invented_number_still_fails(self):
        bad = dict(self.c, numeric=dict(self.c["numeric"], value="0.95以上"))
        self.assertFalse(claim_value_ok(bad, "numeric.value", "0.95以上", [SENS_SNIPPET]))
        self.assertTrue(NP.value_converted(bad))


# ---------------------------------------------------------------------------
# (e) composite cut-off 「26/27」
# ---------------------------------------------------------------------------

class CompositeCutoffTests(unittest.TestCase):
    def setUp(self):
        self.c = record("clm_00000000000000e1", cutoff_claim())
        self.ckg = _CKG(self.c)
        self.ref = f"{{{{num:{self.c['id']}:numeric.value}}}}"

    def test_one_quantity_for_np1(self):
        self.assertFalse(NP.is_composite_unlabeled("26/27"))
        self.assertFalse(NP.value_unlabelable(self.c))
        self.assertIsNone(NP.composite_parts(self.c["numeric"]))
        self.assertFalse(NP.value_converted(self.c))

    def test_whole_reference_passes_np1_without_labels(self):
        self.assertEqual(SC.presentation_problems(f"MoCA-Jのカットオフ値は{self.ref}点です。", self.ckg), [])
        full = (f"MoCA-Jは{{{{num:{self.c['id']}:numeric.quantities.0.value}}}}点満点で、"
                f"カットオフ値は{self.ref}点です。")
        self.assertEqual(SC.presentation_problems(full, self.ckg), [])

    def test_key_number_slot_accepts_it(self):
        body = {"top": {"key_numbers": [{"type": "claim", "claim_ids": [self.c["id"]], "text": ""}]}}
        res = SC.check_number_presentation(body, self.ckg)
        self.assertTrue(res["passed"], res["details"])

    def test_writer_hint_is_the_whole_value(self):
        from harness.write.s7_write import _ref_hints
        hints = _ref_hints(self.c)
        self.assertFalse(any("value_part" in h for h in hints), hints)
        self.assertTrue(hints[0].startswith(self.ref))

    def test_numbers_found_in_the_snippet(self):
        self.assertTrue(claim_value_ok(self.c, "numeric.value", "26/27", [CUTOFF_SNIPPET]))
        self.assertFalse(NC.check(self.c, [CUTOFF_SNIPPET]).discard)
        self.assertEqual(DR.resolve_path(self.c, "numeric.value"), ("26/27", "26/27"))

    def test_split_without_labels_is_what_np1_stops(self):
        """Why v4 keeps it whole: two cut-off numbers joined by a comma need labels the source lacks."""
        split = dict(self.c, numeric=dict(self.c["numeric"], value="26、27"))
        self.assertTrue(NP.value_unlabelable(split))


# ---------------------------------------------------------------------------
# (t) score table read as one run
# ---------------------------------------------------------------------------

class TableRunTests(unittest.TestCase):
    def setUp(self):
        self.c = record("clm_00000000000000a1", eye_claim())

    def test_run_snippet_exists_in_the_fixture_text(self):
        self.assertTrue(util.snippet_exists(JA_EYE_RUN, GCS_SOURCE))
        self.assertFalse(util.snippet_exists("自発開眼 4", GCS_SOURCE))   # a row label joined to its cell is not in the text

    def test_run_snippets_exist_in_the_cached_aid_texts(self):
        """Read-only check against the cached GCS aid PDFs (skipped where the data dir is absent)."""
        for sv, runs, absent in (("sv_8c66831ccdbc63e6", (JA_EYE_RUN, JA_VERBAL_RUN, JA_MOTOR_RUN), "自発開眼 4"),
                                 ("sv_382a7ffb2a016c50", (EN_MOTOR_RUN,), "Spontaneous 4")):
            path = ROOT / "data" / "cache" / sv / "text.txt"
            if not path.is_file():
                self.skipTest(f"{path} not present")
            text = path.read_text(encoding="utf-8")
            for run in runs:
                self.assertTrue(util.snippet_exists(run, text), (sv, run))
            self.assertFalse(util.snippet_exists(absent, text), sv)

    def test_english_eye_and_verbal_are_not_one_run_per_item(self):
        """The English aid lists eye rows, verbal rows, then both score columns: not paired by v4."""
        path = ROOT / "data" / "cache" / "sv_382a7ffb2a016c50" / "text.txt"
        if not path.is_file():
            self.skipTest(f"{path} not present")
        text = path.read_text(encoding="utf-8")
        self.assertFalse(util.snippet_exists("Score Spontaneous To sound To pressure None Non testable 4 3 2 1 NT", text))
        self.assertFalse(util.snippet_exists("Spontaneous To sound To pressure None Non testable 4 3 2 1 NT", text))

    def test_range_and_levels_pass_the_number_rules(self):
        self.assertTrue(claim_value_ok(self.c, "numeric.value", "1〜4", [JA_EYE_RUN]))
        self.assertFalse(NC.check(self.c, [JA_EYE_RUN]).discard)
        n = dict(self.c["numeric"], quantities=[dict(x) for x in self.c["numeric"]["quantities"]])
        self.assertEqual(QC.check_numeric(n), [])
        self.assertEqual([(x["label"], x["value"]) for x in NP.quantities(n)], EYE_LEVELS)

    def test_a_level_score_not_in_the_run_is_discarded(self):
        bad = dict(self.c, numeric=dict(self.c["numeric"], quantities=[q("自発開眼", 5)]))
        self.assertTrue(NC.check(bad, [JA_EYE_RUN]).discard)

    def test_bulleted_levels_pass_np1(self):
        ckg = _CKG(self.c)
        cid = self.c["id"]
        for k, (label, _v) in enumerate(EYE_LEVELS):
            line = f"{label}: {{{{num:{cid}:numeric.quantities.{k}.value}}}}点"
            self.assertEqual(SC.presentation_problems(line, ckg), [], line)
        self.assertEqual(SC.presentation_problems(f"開眼反応は{{{{num:{cid}:numeric.value}}}}点で採点します。", ckg), [])

    def test_read_as_an_item_score_by_the_scoring_reading(self):
        self.assertIn("item_scores", P.scoring_groups(self.c))


# ---------------------------------------------------------------------------
# the offline S4 plumbing with v4-shaped outputs
# ---------------------------------------------------------------------------

class S4WithV4OutputsTests(unittest.TestCase):
    def run_s4(self, text, claims, *, title):
        env = Env(self)
        _src, sv = env.add_source(text, name=title, title=title, source_type="other")

        def fn(role, prompt, input_text, variables):
            if prompt == "extract_claims":
                rendered, version = PromptStore(PROMPTS).render(prompt, input_text=input_text, variables=variables)
                self.assertEqual(version, "extract_claims.v4")
                return {"claims": claims}
            if prompt == "extract_requote":
                return {"quotes": []}
            if prompt == "extract_second":
                return {"found": False, "measure": "", "value": None, "ci_low": None, "ci_high": None,
                        "ci_level": None, "unit": None, "analysis_set": None, "snippet": None}
            raise AssertionError(prompt)

        out = s4_extract.run(env.ctx(RouterRunner(fn)))
        return env, sv, out

    def test_table_run_claim_survives_with_its_payload(self):
        env, sv, out = self.run_s4(GCS_SOURCE, [eye_claim()], title="gcs-aid")
        self.assertEqual(out["source_versions"][sv["id"]]["discarded"], {})
        (c,) = env.claims()
        self.assertEqual(c["numeric"]["value"], "1〜4")
        self.assertEqual([(x["label"], x["value"]) for x in c["numeric"]["quantities"]], EYE_LEVELS)
        (snp,) = [env.diff("snippet")[s] for s in c["evidence"]]
        self.assertEqual(snp["text"], JA_EYE_RUN)

    def test_inequality_and_cutoff_survive_verbatim(self):
        env, sv, out = self.run_s4(MOCA_SOURCE, [sens_claim(), cutoff_claim()], title="moca")
        self.assertEqual(out["source_versions"][sv["id"]]["discarded"], {})
        by_value = {c["numeric"]["value"]: c for c in env.claims()}
        self.assertEqual(set(by_value), {"0.94以上", "26/27"})
        self.assertEqual(by_value["0.94以上"]["numeric"].get("source_expression"), "0.94 or more")
        self.assertNotIn("conversion", {k for k, v in by_value["0.94以上"]["numeric"].items() if v})
        self.assertFalse(NP.value_converted(by_value["0.94以上"]))
        self.assertFalse(NP.value_unlabelable(by_value["26/27"]))


if __name__ == "__main__":
    unittest.main()
