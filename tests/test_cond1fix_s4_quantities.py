"""COND1_FIX D-71: numeric.quantities[].value holds one finite number; words stay words.

job_996ac0bc13590ab2 failed in S8 on 「少なくとも6」「無期限」 in quantities (clm_7eb7991fef41c9ba);
clm_0309063789bcbdef (dosage) carried 「200～400」「1,200」「100～600」.
"""

import unittest

from harness.ckg import validate_record
from harness.extract import quantity_check as QC
from harness.extract import s4_extract
from harness.figures.svg import number as strict_number
from tests.fixtures_extract.helpers import Env, RouterRunner, claim, ent, numeric

DOSAGE_TEXT = ("用法及び用量\n"
               "成人には通常1日量200～400mgを1～2回に分割経口投与より開始し、通常1日600mgまで徐々に増量する。"
               "症状により1日1,200mgまで増量することができる。"
               "小児に対しては年齢、症状に応じて、通常1日100～600mgを分割経口投与する。\n")
DOSAGE_SNIPPET = DOSAGE_TEXT.split("\n")[1]
CBZ = ent("カルバマゼピン", "subject", "drug", "carbamazepine")


def q(label, value, unit=None):
    return {"label": label, "value": value, "unit": unit, "stage": "not_applicable",
            "analysis_set": None, "reason": None}


class ReadNumberTests(unittest.TestCase):
    def test_numbers_kept_or_read_exactly(self):
        self.assertEqual(QC.read_number(3), 3)
        self.assertEqual(QC.read_number(1.26), 1.26)
        self.assertEqual(QC.read_number("3"), 3)
        self.assertEqual(QC.read_number("0"), 0)
        self.assertEqual(QC.read_number("1,200"), 1200)        # the same number MC-2 reads
        self.assertEqual(QC.read_number("１２"), 12)            # NFKC
        self.assertEqual(QC.read_number("-0.5"), -0.5)
        self.assertEqual(QC.read_number("12.50"), "12.50")      # a float would lose the written digits

    def test_not_one_number(self):
        for v in ("少なくとも6", "無期限", "200～400", "100～600", "約11万", "<0.001", "6ヶ月以上",
                  "1,2", "12,00", None, True, float("nan"), float("inf"), "", "3/10"):
            self.assertIsNone(QC.read_number(v), v)

    def test_kinds_recorded(self):
        self.assertEqual(QC.kind_of("200～400"), "range")
        self.assertEqual(QC.kind_of("100～600"), "range")
        self.assertEqual(QC.kind_of("10-20"), "range")
        self.assertEqual(QC.kind_of("少なくとも6"), "inequality")
        self.assertEqual(QC.kind_of("<0.001"), "inequality")
        self.assertEqual(QC.kind_of("6ヶ月以上"), "inequality")
        self.assertEqual(QC.kind_of("約11万"), "approximate")
        self.assertEqual(QC.kind_of("無期限"), "text")


class CheckNumericTests(unittest.TestCase):
    def test_cond1_key_number_quantities(self):
        """clm_7eb7991fef41c9ba: both quantities are words; none reaches the strict renderers."""
        num = {"measure": "投与期間の推奨・投与期間の下限", "value": "術後少なくとも6ヶ月間",
               "quantities": [q("チクロピジン塩酸塩製剤の推奨投与期間", "少なくとも6", "ヶ月間"),
                              q("アスピリン製剤の投与期間", "無期限")]}
        changes = QC.check_numeric(num)
        self.assertNotIn("quantities", num)
        self.assertEqual(num["worded_quantities"], [
            {"label": "チクロピジン塩酸塩製剤の推奨投与期間", "expression": "少なくとも6", "unit": "ヶ月間",
             "kind": "inequality"},
            {"label": "アスピリン製剤の投与期間", "expression": "無期限", "unit": None, "kind": "text"}])
        self.assertEqual([c["action"] for c in changes], ["worded", "worded"])
        self.assertEqual(num["value"], "術後少なくとも6ヶ月間")     # the main value is not touched

    def test_cond1_dosage_quantities(self):
        """clm_0309063789bcbdef: ranges stay words (not split), 「1,200」 is the number 1200."""
        num = {"measure": "用量", "value": "200～400", "unit": "mg/日",
               "quantities": [q("成人の初回1日量", "200～400", "mg/日"), q("成人の通常の1日量", "600", "mg/日"),
                              q("成人の症状に応じた最大1日量", "1,200", "mg/日"),
                              q("小児の1日量", "100～600", "mg/日")]}
        QC.check_numeric(num)
        self.assertEqual([(x["label"], x["value"]) for x in num["quantities"]],
                         [("成人の通常の1日量", 600), ("成人の症状に応じた最大1日量", 1200)])
        self.assertEqual([(w["expression"], w["kind"]) for w in num["worded_quantities"]],
                         [("200～400", "range"), ("100～600", "range")])
        for x in num["quantities"]:
            strict_number(x["value"])       # the S8 failure point accepts every kept value

    def test_unit_written_in_value(self):
        num = {"measure": "例数", "value": 3, "quantities": [q("死亡例数", "3例"), q("報告例数", "5例", "例"),
                                                            q("中止例数", "4例", "人")]}
        QC.check_numeric(num)
        self.assertEqual([(x["value"], x["unit"]) for x in num["quantities"]], [(3, "例"), (5, "例")])
        self.assertEqual(num["worded_quantities"][0]["expression"], "4例")   # unit mismatch: not guessed

    def test_already_numeric_untouched(self):
        num = {"measure": "割合", "value": 67, "quantities": [q("参加者", 14789, "人"), q("合計", 22049, "人")]}
        before = [dict(x) for x in num["quantities"]]
        self.assertEqual(QC.check_numeric(num), [])
        self.assertEqual(num["quantities"], before)
        self.assertNotIn("worded_quantities", num)

    def test_record_validates_against_claim_schema(self):
        num = {"measure": "用量", "value": "200～400", "quantities": [q("初回", "200～400", "mg/日"), q("通常", "600")]}
        QC.check_numeric(num)
        record = {"id": "clm_0309063789bcbdef", "record_type": "claim", "schema_version": 1,
                  "text": "x", "claim_type": "dosage", "entities": [{"entity_id": "ent_9fda65c98702af5d",
                                                                     "role": "subject"}],
                  "evidence": ["snp_0123456789abcdef"],
                  "certainty": {"level": "not_rated", "origin": "harness", "note": None},
                  "jurisdiction": "JP", "population": "該当なし", "decisive": False, "severe": False,
                  "provenance": {"model": "m", "job_id": None, "stage": "S4", "at": "2026-11-29T00:00:00+09:00",
                                 "prompt_version": None},
                  "review_state": None, "status": "active", "superseded_by": None, "relations": [],
                  "numeric": num}
        validate_record(record, "claim")


def handler(claims):
    def fn(role, prompt, input_text, variables):
        if prompt == "extract_claims":
            return {"claims": claims}
        raise AssertionError(prompt)
    return fn


class S4StageTests(unittest.TestCase):
    def test_stage_moves_words_out_of_quantities_and_reports(self):
        env = Env(self)
        env.add_source(DOSAGE_TEXT, name="label", source_type="label", jurisdiction="JP",
                       title="テグレトール錠 電子添文")
        num = numeric("用量", "200～400", None, None, unit="mg/日", population=None, stage="not_applicable",
                      quantities=[q("成人の初回1日量", "200～400", "mg/日"), q("成人の通常の1日量", "600", "mg/日"),
                                  q("成人の症状に応じた最大1日量", "1,200", "mg/日"),
                                  q("小児の1日量", "100～600", "mg/日")])
        c = claim("成人ではカルバマゼピンを通常1日量200～400mgから開始し、1日1,200mgまで増量できる。", "dosage",
                  snippets=[DOSAGE_SNIPPET], entities=[CBZ], num=num, jurisdiction="JP")
        out = s4_extract.run(env.ctx(RouterRunner(handler([c]))))
        self.assertEqual(out["source_versions"][next(iter(out["source_versions"]))]["chunk_errors"], 0)
        (rec,) = env.claims()
        self.assertEqual([x["value"] for x in rec["numeric"]["quantities"]], [600, 1200])
        self.assertEqual([w["expression"] for w in rec["numeric"]["worded_quantities"]], ["200～400", "100～600"])
        self.assertEqual(rec["numeric"]["value"], "200～400")
        self.assertEqual(out["quantity_checks"]["changed"], 4)
        self.assertEqual({i["action"] for i in out["quantity_checks"]["items"]}, {"read_number", "worded"})
        self.assertTrue(all(i["claim_id"] == rec["id"] for i in out["quantity_checks"]["items"]))


if __name__ == "__main__":
    unittest.main()
