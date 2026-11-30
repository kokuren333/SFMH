"""SCALE_CONTENT S4 post-processing: D-119 (a) table cells, (b) term jobs, (d) PDF garble; D-120; D-121.

All of it works over the memoised phase-A data (``redo --from S4``): no model
call. The examples come from the jobs of JOB_ORCH_SCALE_CONTENT:

- (a) GCS job_f48a6127d461dbca, MHLW's 労災 report sv_81f5a20dc13eac20 (table 4-5:
  row labels and the score column apart; ``['逃避（withdraws）', '3']``) and the
  GCS English aid sv_382a7ffb2a016c50 (「…開眼反応で4点に評価される」 with the
  evidence 「Open before stimulus」 only);
- (b) the same job's nine sources (``fixtures_scale_content_s4/gcs_terms.json``,
  built by ``build.py``), replayed with S1 naming the subject in five ways;
- (d) UPDRS job_90dfba9a6e3ffe62, the MDS-UPDRS paper sv_7fedda5207bc1047
  (「(CFI 5 0.74)」: 「=」 extracted as 「5」);
- D-120 with the S4 test environment (a canonical CKG holding the records).
"""

from __future__ import annotations

import copy
import json
import re
import unittest
from functools import lru_cache
from pathlib import Path

from harness import util
from harness.ckg import DiffWriter
from harness.ckg.diff import read_manifest
from harness.extract import canonical as CN
from harness.extract import cell_checks as CC
from harness.extract import locate as L
from harness.extract import s4_extract
from harness.extract import subject_scope as SS
from tests.fixtures_extract.helpers import (
    ITT_SENTENCE, NOW, PAPER, Env, RouterRunner, claim, ent, misread, numeric, second,
)
from tests.test_extract_claims import handler, paper_claims

FIX = Path(__file__).resolve().parent / "fixtures_scale_content_s4"
MHLW, EN_AID, JA_AID = "sv_81f5a20dc13eac20", "sv_382a7ffb2a016c50", "sv_8c66831ccdbc63e6"
NICE_GL = "sv_f592d1e2f144fc4e"


def num(value, measure="得点", **kw):
    return {"measure": measure, "value": value, "ci_low": None, "ci_high": None, "ci_level": None,
            "unit": None, "follow_up": None, "arms": [], "population": None, **kw}


# ---------------------------------------------------------------------------
# D-119 (a): table cells
# ---------------------------------------------------------------------------

class BareCellTests(unittest.TestCase):
    def test_numbers_only_are_bare_cells(self):
        for t in ("3", "12", "4.5", "4.35", "-11.2", "－3", "(2.63, 7.20)", "83/200 (42)", " 3\n", "１２"):
            self.assertTrue(CC.is_bare_cell(t), t)

    def test_headings_and_labelled_values_are_not(self):
        # 「Ｅ4」: the letter is the column's heading (E = eye opening). 「NT」 has no number.
        for t in ("Ｅ4", "Ｍ6", "Ｖ5", "NT", "3点", "逃避（withdraws）", "", "Score 4", "2段階"):
            self.assertFalse(CC.is_bare_cell(t), t)

    def test_gcs_bare_digit_claim_is_discarded(self):
        # clm_0a6c53bfe49796a7: 運動応答「逃避」3 点（実際の表では 4 点。並びで読んだ読み違い）
        rec = {"numeric": num(3, "運動応答得点")}
        cell = CC.table_cell_check("グラスゴー昏睡尺度では、逃避する場合の運動応答得点は3である。", rec,
                                   ["逃避（withdraws）", "3"])
        self.assertEqual(cell, {"reason": "table_cell_only", "rule": "bare_cell", "values": ["numeric.value=3"]})

    def test_header_cell_is_not_judged_by_this_rule(self):
        # clm_7a7711b18bb9e4b8 (['自発的に（spontaneous）', 'Ｅ4'], value 4): the column heading is in the
        # evidence, so D-119 (a) keeps it (MC-2's reading does not find 4 in 「Ｅ4」: number_check drops it).
        rec = {"numeric": num(4, "開眼得点")}
        self.assertIsNone(CC.table_cell_check("自発的に開眼する場合の開眼得点は4である。", rec,
                                              ["自発的に（spontaneous）", "Ｅ4"]))

    def test_number_in_a_sentence_keeps_the_claim(self):
        rec = {"numeric": num(3, "運動応答得点")}
        texts = ["逃避（withdraws）", "3", "逃避する場合、運動の項目は 3 点と評価する。"]
        self.assertIsNone(CC.table_cell_check("逃避する場合の運動応答得点は3である。", rec, texts))
        # a labelled cell is not a bare cell: nothing for this rule (MC-2's reading decides the value)
        self.assertIsNone(CC.table_cell_check("…", rec, ["逃避（withdraws）", "M3"]))

    def test_every_main_value_counts(self):
        # UPDRS (PMDA review, 169 試験): OR 4.35 (2.63, 7.20), arms 83/200 and 27/189, all bare cells
        rec = {"numeric": num(4.35, "オッズ比", ci_low=2.63, ci_high=7.20,
                              arms=[{"label": "実薬", "events": 83, "total": 200, "rate": None},
                                    {"label": "プラセボ", "events": 27, "total": 189, "rate": None}])}
        cell = CC.table_cell_check("…", rec, ["83/200 (42)", "27/189 (14)", "4.35", "(2.63, 7.20)"])
        self.assertEqual(cell["rule"], "bare_cell")
        self.assertIn("numeric.value=4.35", cell["values"])


class LabelOnlyScoreTests(unittest.TestCase):
    def test_gcs_english_aid_score_without_source_is_discarded(self):
        # clm_447660e71ae317ce: no numeric payload, evidence the row label twice
        cell = CC.table_cell_check("刺激前から開眼している反応は、グラスゴー昏睡尺度の開眼反応で4点に評価される。", {},
                                   ["Open before stimulus", "Open before stimulus"])
        self.assertEqual(cell, {"reason": "table_cell_only", "rule": "label_only_score", "values": ["text=4"]})

    def test_number_in_the_evidence_keeps_the_claim(self):
        for snippets in (["自発開眼", "４"], ["Score 4 Open before stimulus"], ["４点"]):
            self.assertIsNone(CC.table_cell_check("自発開眼は4点に評価される。", {}, snippets), snippets)

    def test_sentences_number_words_and_digit_words_are_kept(self):
        cases = [
            # EDSS clm_807465dd93a554d0: "half a point" in a sentence
            ("EDSSでは、尺度の下半分での0.5点または1点の上昇は…",
             ["But an increase of half a point or a whole point in the lower half of the scale represents less."]),
            # MoCA clm_2e884172f9fe2d60
            ("MoCA Fullでは、教育年数が12年以下なら合計点に1点を加える。",
             ["MoCA Full: If the subject has 12 years or less of formal education, add one point."]),
            # GCS JA aid: 「２段階」 is no score
            ("2段階の指示に従える場合、最良の運動反応は指示に従うと評価する。", ["２段階の指示に従える"]),
        ]
        for text, snippets in cases:
            self.assertIsNone(CC.table_cell_check(text, {}, snippets), text)

    def test_a_claim_with_a_numeric_payload_is_left_to_number_check(self):
        self.assertEqual(CC.label_only_scores("自発開眼に4点を割り当てる。", {"numeric": num(4)}, ["自発開眼"]), [])


TABLE_TEXT = """[[page 1]]
表4－5 グラスゴー昏睡尺度（Glasgow Coma Scale（EVM scale））
開眼（eye opening, E）
自発的に（spontaneous）
言葉により（to speech）
痛み刺激により（to pain）
開眼しない（nil）
Ｅ4
3
2
1
運動反応は、命令にしたがう場合に 6 点と評価する。
"""
GCS_ENT = ent("グラスゴー昏睡尺度", "subject", "criteria", "Glasgow Coma Scale", aliases=[("GCS", "abbr")])


def crit_claim(text, snippets, value):
    return claim(text, "criteria_item", snippets=snippets, entities=[GCS_ENT],
                 num=numeric("得点", value, None, None, analysis_set="not_applicable", population=None),
                 crit={"group": "開眼", "order": 1, "logic": "score"}, snippet_type="table_cell")


class TableCellStageTests(unittest.TestCase):
    def test_s4_discards_the_bare_cell_claim(self):
        env = Env(self)
        env.add_source(TABLE_TEXT, source_type="other", title="（資料）グラスゴー昏睡尺度")
        bare = crit_claim("言葉により開眼する場合の開眼得点は3である。", ["言葉により（to speech）", "3"], 3)
        header = crit_claim("自発的に開眼する場合の開眼得点は4である。", ["自発的に（spontaneous）", "Ｅ4"], 4)
        sentence = crit_claim("命令にしたがう場合の運動反応は6点である。", ["運動反応は、命令にしたがう場合に 6 点と評価する。"], 6)
        out = s4_extract.run(env.ctx(RouterRunner(handler([bare, header, sentence]))))
        reasons = {d["text"]: d["reason"] for d in out["discards"]}
        self.assertEqual(reasons[bare["text"]], "table_cell_only")
        self.assertEqual(reasons[header["text"]], "number_not_in_snippet")     # MC-2's reading, unchanged
        self.assertEqual([c["text"] for c in env.claims()], [sentence["text"]])
        self.assertEqual(out["table_cells"], {"discarded": 1})
        d = next(d for d in out["discards"] if d["reason"] == "table_cell_only")
        self.assertEqual((d["rule"], d["values"]), ("bare_cell", ["numeric.value=3"]))
        self.assertTrue(d["claim_id"].startswith("clm_"))


# ---------------------------------------------------------------------------
# D-119 (b): term jobs
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _fixture_text() -> str:
    return (FIX / "gcs_terms.json").read_text(encoding="utf-8")


def fixture() -> dict:
    return json.loads(_fixture_text())


def rebuild(length: int, segments) -> str:
    buf = ["〇"] * length
    for a, t in segments:
        buf[a:a + len(t)] = list(t)
    return "".join(buf)


class EntityView:
    def __init__(self, entity):
        self.entity = entity

    def get(self, record_type, rid):
        return self.entity if record_type == "entity" and rid == self.entity["id"] else None


def variant_s1(fx, tag):
    name = fx["variants"][tag]
    s1 = copy.deepcopy(fx["s1"])
    if name is None:
        return s1
    e = s1["entities"][0]
    for k in ("name_ja", "name_en", "name", "aliases"):
        e.pop(k, None)
    if name:
        e["name_ja"] = name
        e["entity_id"] = fx["unknown_entity"]
        s1["subject_entity_id"] = fx["unknown_entity"]
    return s1


def replay(fx, s1, cfg=None, texts=None):
    cfg = SS.settings() if cfg is None else cfg
    view = EntityView(fx["entity"])
    scope = SS.build_scope(s1, view, cfg=cfg)
    SS.with_term_terms(scope, [{"claims": s["claims"]} for s in fx["sources"].values()], cfg)
    texts = texts or {sv: rebuild(s["text_length"], s["segments"]) for sv, s in fx["sources"].items()}
    out = {}
    for sv, s in fx["sources"].items():
        ex = {"claims": s["claims"], "chunks": s["chunks"], "discarded": {}, "discards": []}
        kept, dropped, tally = SS.filter_extract(ex, {"source_type": s["source_type"]}, scope.all, cfg, scope=scope,
                                                 text=texts[sv])
        out[sv] = {"dropped": sorted(d["claim_id"] for d in dropped), "tally": tally, "kept": kept}
    return out, scope


def ids_by_text(fx, sv, pattern):
    return [c["id"] for c in fx["sources"][sv]["claims"] if re.search(pattern, c["claim"]["text"] or "")]


class TermRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fx = fixture()
        cls.texts = {sv: rebuild(s["text_length"], s["segments"]) for sv, s in cls.fx["sources"].items()}
        cls.results = {tag: replay(cls.fx, variant_s1(cls.fx, tag), texts=cls.texts)
                       for tag in cls.fx["variants"]}

    def test_decisions_as_on_the_full_texts(self):
        for tag, (res, _scope) in self.results.items():
            self.assertEqual({sv: r["dropped"] for sv, r in res.items()}, self.fx["decisions"][tag], tag)

    def test_every_variant_drops_the_same_claims(self):
        expected = self.results["actual"][0]
        for tag, (res, scope) in self.results.items():
            self.assertEqual({sv: r["dropped"] for sv, r in res.items()},
                             {sv: r["dropped"] for sv, r in expected.items()}, tag)
            # whichever name S1 used, the extraction's names of the subject join it
            for name in ("GCS", "Glasgow Coma Scale", "グラスゴー昏睡尺度"):
                self.assertTrue(scope.term.has(name), (tag, name))

    def test_mhlw_report_keeps_the_table_and_drops_the_rest(self):
        res = self.results["actual"][0][MHLW]
        self.assertEqual(len(res["dropped"]), 31)
        self.assertEqual(res["tally"]["rule"], "term")
        self.assertLess(res["tally"]["density"]["per_10k"], 1.0)
        table = ids_by_text(self.fx, MHLW, "グラスゴー昏睡尺度")
        self.assertEqual(len(table), 17)               # the definition and the 16 rows of table 4-5
        self.assertFalse(set(table) & set(res["dropped"]))
        for pattern in ("100時間を超える", "80時間を超える", "45時間を超える", "高血圧", "糖尿病", "飲酒", "脳血管疾患の発症率"):
            hit = ids_by_text(self.fx, MHLW, pattern)
            self.assertTrue(hit, pattern)
            self.assertTrue(set(hit) <= set(res["dropped"]), pattern)

    def test_no_claim_of_the_other_gcs_sources_is_dropped(self):
        for tag, (res, _scope) in self.results.items():
            for sv, r in res.items():
                if sv != MHLW:
                    self.assertEqual(r["dropped"], [], (tag, sv))
        # NICE: a sign that does not name GCS stays (the guideline names GCS densely, it is not judged)
        nice = ids_by_text(self.fx, NICE_GL, "耳または鼻")
        self.assertTrue(nice)
        kept = {c["id"] for c in self.results["actual"][0][NICE_GL]["kept"]["claims"]}
        self.assertTrue(set(nice) <= kept)
        self.assertFalse(self.results["actual"][0][NICE_GL]["tally"].get("applied"))

    def test_short_sources_are_not_judged(self):
        res = self.results["only_GCS"][0]
        for sv in (EN_AID, JA_AID):
            self.assertLess(self.fx["sources"][sv]["chunks"], 4)
            self.assertNotIn("density", res[sv]["tally"])

    def test_without_the_synonyms_one_s1_name_is_not_enough(self):
        # The lesson of D-98: with S1's 「GCS」 alone the MHLW report's table (グラスゴー昏睡尺度) would go.
        cfg = dict(SS.settings(), term_synonym_rounds=0)
        res, _ = replay(self.fx, variant_s1(self.fx, "only_GCS"), cfg, texts=self.texts)
        table = set(ids_by_text(self.fx, MHLW, "グラスゴー昏睡尺度"))
        self.assertTrue(table <= set(res[MHLW]["dropped"]))

    def test_not_applied_to_other_job_types(self):
        s1 = dict(variant_s1(self.fx, "actual"), type="criteria")
        res, scope = replay(self.fx, s1, texts=self.texts)
        self.assertIsNone(scope.term)
        self.assertTrue(all(r["dropped"] == [] for r in res.values()))

    def test_switched_off(self):
        cfg = dict(SS.settings(), term_job_types=[])
        res, _ = replay(self.fx, variant_s1(self.fx, "actual"), cfg, texts=self.texts)
        self.assertTrue(all(r["dropped"] == [] for r in res.values()))


TERM_TEXT_OFF = ("労働時間と疾患の関係について述べる。" * 60 + "\n\n") * 4
TERM_TEXT = (TERM_TEXT_OFF + "\n\n表1 グラスゴー昏睡尺度の判定\n開眼は 4 点が最良である。\n\n"
             + ("脳血管疾患の疫学について述べる。" * 60 + "\n\n") * 12
             + "高血圧の人の脳血管疾患のリスクは2.5倍である。\n")


class TermStageTests(unittest.TestCase):
    """S4 wiring: the term rule is applied before the double extraction and in phase B."""

    def test_off_subject_claim_dropped_without_a_second_extraction(self):
        env = Env(self)
        env.add_source(TERM_TEXT, source_type="other", title="（資料）脳・心臓疾患の認定基準")
        on = claim("グラスゴー昏睡尺度では、開眼は4点が最良である。", "criteria_item", snippets=["開眼は 4 点が最良である。"],
                   entities=[GCS_ENT], num=numeric("開眼得点", 4, None, None, analysis_set="not_applicable"),
                   crit={"group": "開眼", "order": 1, "logic": "score"})
        off = claim("高血圧の人の脳血管疾患のリスクは2.5倍である。", snippets=["高血圧の人の脳血管疾患のリスクは2.5倍である。"],
                    entities=[ent("脳血管疾患", "outcome", "disease"), ent("高血圧", "population", "concept")],
                    num=numeric("相対リスク", 2.5, None, None, analysis_set="not_applicable"),
                    mis=misread(analysis_set="not_applicable"), decisive=True)
        s1 = {"type": "term", "entities": [{"name_ja": "GCS", "entity_type": "criteria", "role": "subject"}],
              "pico": None}
        runner = RouterRunner(handler([on, off], second(2.5, None, None, measure="relative risk")))
        out = s4_extract.run(env.ctx(runner, s1=s1, extract_max_chars=2000))
        self.assertGreaterEqual(out["source_versions"][next(iter(out["source_versions"]))]["chunks"], 4)
        self.assertEqual(runner.count(prompt="extract_second"), 0)    # no double extraction of the dropped claim
        self.assertEqual([c["text"] for c in env.claims()], [on["text"]])
        drops = [d for d in out["discards"] if d["reason"] == "off_subject"]
        self.assertTrue(drops and all(d["rule"] == "no_subject_term" for d in drops))
        self.assertIn(off["text"], {d["text"] for d in drops})
        self.assertIn("グラスゴー昏睡尺度", out["subject_scope"]["term_synonyms"])


# ---------------------------------------------------------------------------
# D-119 (d): PDF garble
# ---------------------------------------------------------------------------

MDS_SNIPPET = ("Exploratory testing of the combined four parts of the MDS-UPDRS did not identify a single factor "
               "structure that could be conﬁrmed (CFI 5 0.74).")
MDS_TEXT = "\n".join([
    MDS_SNIPPET,
    "internal consistency (Cronbach’s alpha 5 0.79–0.93 across parts) and correlated with the original UPDRS (q 5 0.96).",
    "(stage I 5 63, stage II 5 467, stage III 5 174, stage IV 5 109, stage V 5 53, missing 11).",
    "Part I: Non-motor experiences of daily living (CFI 5 0.94, RMSEA 5 0.06)",
    "Part IV: Motor complications (CFI 5 1.0, RMSEA 5 0.05)",
    "(N 5 195, 22% of our total sample)",
])


class GarbleTests(unittest.TestCase):
    def test_profile(self):
        self.assertTrue(CC.garble_profile(MDS_TEXT)["garbled"])
        self.assertGreaterEqual(CC.garble_profile(MDS_TEXT)["hits"], 10)
        # a text that writes 「=」 elsewhere, or with a few such places, is not garbled
        self.assertFalse(CC.garble_profile(MDS_TEXT + "\nHR = 0.75")["garbled"])
        self.assertFalse(CC.garble_profile(MDS_SNIPPET)["garbled"])
        self.assertFalse(CC.garble_profile("aged 5 to 10 years; the 5 0.5-mg doses")["garbled"])

    def test_source_expression_with_the_garble_is_removed(self):
        # clm_1e24985f5c803dbe: value 0.74, source_expression 「CFI 5 0.74」
        rec = {"id": "clm_1e24985f5c803dbe",
               "numeric": num(0.74, "確認的因子分析のCFI", source_expression="CFI 5 0.74")}
        self.assertEqual(CC.drop_garbled_expression(rec), "CFI 5 0.74")
        self.assertNotIn("source_expression", rec["numeric"])
        self.assertEqual(CC.garbled_values(rec, [MDS_SNIPPET]), [])        # 0.74 itself is in the snippet
        keep = {"numeric": num(0.74, source_expression="CFI of 0.74")}
        self.assertIsNone(CC.drop_garbled_expression(keep))

    def test_the_operator_is_never_a_value(self):
        rec = {"numeric": num(5, "参加者数")}
        self.assertEqual(CC.garbled_values(rec, ["(N 5 195, 22% of our total sample)"]), ["numeric.value=5"])
        self.assertEqual(CC.garbled_values({"numeric": num(195)}, ["(N 5 195, 22% of our total sample)"]), [])
        # a 5 written as a number elsewhere in the snippet supports the value
        self.assertEqual(CC.garbled_values(rec, ["(N 5 195); 5 sites took part"]), [])

    def test_ungarble(self):
        self.assertEqual(CC.ungarble("(CFI 5 0.74, RMSEA 5 0.06)"), "(CFI = 0.74, RMSEA = 0.06)")
        self.assertEqual(CC.ungarble("stage I 5 63"), "stage I = 63")

    def test_stage(self):
        env = Env(self)
        env.add_source(MDS_TEXT, source_type="society_commentary", title="MDS-UPDRS clinimetric testing")
        upd = ent("統一パーキンソン病評価尺度", "subject", "test", "Unified Parkinson's Disease Rating Scale")
        cfi = claim("MDS-UPDRSの4パートを合わせたモデルのCFIは0.74だった。", snippets=[MDS_SNIPPET], entities=[upd],
                    num=numeric("CFI", 0.74, None, None, analysis_set="not_applicable", source_expression="CFI 5 0.74"),
                    mis=misread(analysis_set="not_applicable"))
        five = claim("対象の参加者は5人だった。", snippets=["(N 5 195, 22% of our total sample)"], entities=[upd],
                     num=numeric("参加者数", 5, None, None, analysis_set="not_applicable"),
                     mis=misread(analysis_set="not_applicable"))
        out = s4_extract.run(env.ctx(RouterRunner(handler([cfi, five]))))
        rec = next(c for c in env.claims() if c["text"].endswith(cfi["text"]))
        self.assertEqual(rec["numeric"]["value"], 0.74)
        self.assertNotIn("source_expression", rec["numeric"])
        self.assertEqual(len(env.claims()), 1)
        self.assertEqual(out["garble"]["discarded"], 1)
        self.assertEqual(out["garble"]["source_expressions_removed"][0]["source_expression"], "CFI 5 0.74")
        self.assertEqual([d["reason"] for d in out["discards"]], ["garbled_operator"])


# ---------------------------------------------------------------------------
# D-120: S4 uses the canonical version
# ---------------------------------------------------------------------------

class CanonicalVersionTests(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.src, self.sv = self.env.add_source(PAPER)
        self.first = s4_extract.run(self.env.ctx(RouterRunner(handler(paper_claims()))))
        # publish: the job's diff goes into the canonical CKG (the regular merge)
        self.assertTrue(self.env.store.merge(self.env.job_dir / "ckg_diff", self.env.cache.get_text, now=NOW))
        self.canon = {c["id"]: c for c in self.env.store.iter("claim")}

    def rerun(self):
        runner = RouterRunner(handler(paper_claims()))
        out = s4_extract.run(self.env.ctx(runner))
        self.assertEqual(runner.calls, [])                      # the memo: no model call
        return out

    def put_canonical(self, record):
        util.atomic_write_json(self.env.store._record_path(record["record_type"], record["id"]), record)

    def test_identical_records_are_canonical_versions_and_not_written(self):
        out = self.rerun()
        claims = [v for v in out["canonical_versions"] if v["record_type"] == "claim"]
        self.assertEqual(sorted(v["id"] for v in claims), sorted(self.canon))
        self.assertTrue(all(v["fields"] == [] for v in out["canonical_versions"]))
        self.assertEqual(out["canonical_conflicts"], [])
        self.assertEqual(out["claim_ids"], self.first["claim_ids"])
        self.assertEqual(out["claims_total"], self.first["claims_total"])
        # the job versions of the earlier generation left the diff
        self.assertEqual(self.env.claims(), [])
        self.assertEqual(self.env.diff("snippet"), {})
        ops = read_manifest(self.env.job_dir / "ckg_diff")["ops"]
        self.assertFalse([o for o in ops if o["record_type"] in ("claim", "snippet")])
        retired = out["canonical"]["retired_from_diff"]
        self.assertEqual(len([r for r in retired if r["record_type"] == "claim"]), len(self.canon))
        moved = list((self.env.job_dir / "stages" / "S4" / "retired").rglob("clm_*.json"))
        self.assertEqual(len(moved), len(self.canon))

    def test_derived_only_difference_uses_the_canonical_record(self):
        cid = sorted(self.canon)[0]
        rec = copy.deepcopy(self.canon[cid])
        rec["entities"] = list(reversed(rec["entities"])) + [{"entity_id": "ent_00000000000000aa", "role": "mention"}]
        rec["claim_type"] = "background" if rec["claim_type"] != "background" else "conclusion"
        self.put_canonical(rec)
        sid = rec["evidence"][0]
        snp = dict(self.env.store.get("snippet", sid), locator="p.2 （正本の所在）")
        self.put_canonical(snp)
        out = self.rerun()
        versions = {(v["record_type"], v["id"]): v["fields"] for v in out["canonical_versions"]}
        self.assertEqual(versions[("claim", cid)], ["claim_type", "entities"])
        self.assertEqual(versions[("snippet", sid)], ["locator"])
        self.assertEqual(out["canonical_conflicts"], [])
        self.assertNotIn(cid, self.env.diff("claim"))
        self.assertIn(cid, out["claim_ids"])

    def test_difference_outside_the_list_writes_the_job_version_and_reports_it(self):
        cid = sorted(self.canon)[1]
        rec = dict(self.canon[cid], text=self.canon[cid]["text"] + "（正本の版で書き換え）")
        self.put_canonical(rec)
        out = self.rerun()
        self.assertEqual(out["canonical_conflicts"], [{"record_type": "claim", "id": cid, "fields": ["text"]}])
        self.assertIn(cid, self.env.diff("claim"))
        self.assertEqual(self.env.diff("claim")[cid]["text"], self.canon[cid]["text"])
        self.assertNotIn(("claim", cid), {(v["record_type"], v["id"]) for v in out["canonical_versions"]})
        self.assertIn(cid, out["claim_ids"])

    def test_new_claims_are_written_as_before(self):
        env = Env(self)
        env.add_source(PAPER)
        out = s4_extract.run(env.ctx(RouterRunner(handler(paper_claims()))))
        self.assertEqual(out["canonical_versions"], [])
        self.assertEqual(out["canonical_conflicts"], [])
        self.assertEqual(len(env.claims()), out["claims_total"])
        self.assertEqual(out["canonical"]["retired_from_diff"], [])


class RetireTests(unittest.TestCase):
    def test_stale_claim_of_an_earlier_generation_leaves_the_diff(self):
        env = Env(self)
        env.add_source(PAPER)
        s4_extract.run(env.ctx(RouterRunner(handler(paper_claims()))))
        w = DiffWriter(env.job_dir)
        stale = dict(next(iter(env.claims())), id="clm_00000000000000ab")
        w.add(stale)
        out = s4_extract.run(env.ctx(RouterRunner(handler(paper_claims()))))
        self.assertNotIn("clm_00000000000000ab", env.diff("claim"))
        self.assertIn({"record_type": "claim", "id": "clm_00000000000000ab"}, out["canonical"]["retired_from_diff"])
        self.assertEqual(len(env.claims()), out["claims_total"])

    def test_retire_keeps_written_and_moves_orphans(self):
        env = Env(self)
        w = DiffWriter(env.job_dir)
        env.add_source(PAPER)
        out = s4_extract.run(env.ctx(RouterRunner(handler(paper_claims()))))
        keep = {("claim", c) for c in out["claim_ids"]} | {("snippet", s) for s in env.diff("snippet")}
        orphan = env.job_dir / "ckg_diff" / "claim" / "clm_00000000000000cd.json"
        util.atomic_write_json(orphan, {"id": "clm_00000000000000cd"})
        moved = CN.retire_stale(env.job_dir, keep, stamp="2026-11-30T15:00:00+09:00")
        self.assertEqual(moved, [{"record_type": "claim", "id": "clm_00000000000000cd"}])
        self.assertFalse(orphan.exists())
        self.assertEqual(len(w.ops()), len(read_manifest(env.job_dir / "ckg_diff")["ops"]))


# ---------------------------------------------------------------------------
# D-121: find_span normalises a source text once
# ---------------------------------------------------------------------------

def old_find_span(snippet, text):
    """locate.find_span before D-121 (the whole text normalised for every snippet)."""
    if not util.normalize_for_match(snippet):
        return None
    pos = text.find(snippet)
    if pos >= 0:
        return pos, pos + len(snippet)
    needle = "".join(L._norm_char(c) for c in snippet)
    chars, index = [], []
    for i, c in enumerate(text):
        for ch in L._norm_char(c):
            chars.append(ch)
            index.append(i)
    at = "".join(chars).find(needle)
    if at < 0 or not needle:
        return None
    return index[at], index[at + len(needle) - 1] + 1


class FindSpanTests(unittest.TestCase):
    def test_same_spans_as_before(self):
        fx = fixture()
        cases = [(PAPER, [ITT_SENTENCE, re.sub(r"\s+", "", ITT_SENTENCE), "absent text", "－", "  "])]
        for sv in (EN_AID, JA_AID, MHLW):
            s = fx["sources"][sv]
            text = rebuild(s["text_length"], s["segments"])
            snippets = [sn["text"] for c in s["claims"] for sn in c["snippets"]]
            squeezed = [re.sub(r"\s+", "", t) for t in snippets]
            if sv == MHLW:          # the old code normalises 144,792 characters per call: a few only
                snippets, squeezed = snippets[:3], [t for t in squeezed if t not in text][:3]
            cases.append((text, snippets + squeezed + ["表4-5 グラスゴー昏睡尺度"]))
        n = 0
        for text, snippets in cases:
            for snip in snippets:
                n += 1
                self.assertEqual(L.find_span(snip, text), old_find_span(snip, text), snip[:40])
        self.assertGreater(n, 100)

    def test_index_built_once_per_text(self):
        L.match_index.cache_clear()
        squeezed = re.sub(r"\s+", "", ITT_SENTENCE)
        for _ in range(5):
            L.find_span(squeezed, PAPER)
        info = L.match_index.cache_info()
        self.assertEqual((info.misses, info.hits), (1, 4))

    def test_locate_unchanged(self):
        squeezed = re.sub(r"\s+", "", ITT_SENTENCE)
        self.assertEqual(L.locate(squeezed, PAPER), L.locate(ITT_SENTENCE, PAPER))
        self.assertEqual(L.locate(ITT_SENTENCE, PAPER), "p.2 節「Results」")

    def test_snippet_exists_as_util(self):
        for snip in (ITT_SENTENCE, re.sub(r"\s+", "", ITT_SENTENCE), "nothing like this", ""):
            self.assertEqual(s4_extract.snippet_exists(snip, PAPER), util.snippet_exists(snip, PAPER))


if __name__ == "__main__":
    unittest.main()
