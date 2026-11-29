"""WP-M2-10b (3): claims written by S4 the way extract_claims.v3 asks are adopted by the M2 modules.

A scripted (fake) model returns claims shaped by the v3 rules (ddx comparator, year
measure, course measure, certainty note, epidemiology, treatment, dosage, mechanism,
a limitation). S4 writes them; ``modules.CATALOG[mid]["adopt"]`` must adopt each
module from S4's output. No network, no model.
"""

import unittest

from harness.extract import s4_extract
from harness.write import modules as WM
from tests.fixtures_extract.helpers import (ITT_SENTENCE, Env, RouterRunner, claim, ent, itt_claim, numeric,
                                            second)

S = {
    "ddx1": "Progressive supranuclear palsy shows early vertical supranuclear gaze palsy.",
    "ddx2": "Multiple system atrophy shows prominent autonomic failure.",
    "epi": "The prevalence was 150 per 100,000 population.",
    "tx": "Levodopa improves motor symptoms.",
    "dose": "The usual daily dose of levodopa is 300 mg.",
    "cert": ("Levodopa improved motor symptoms (moderate certainty of evidence; "
             "downgraded one level for indirectness)."),
    "mech1": "Loss of nigral dopaminergic neurons reduces striatal dopamine.",
    "mech2": "Striatal dopamine deficiency causes motor symptoms.",
    "course1": "Motor complications appear about 5 years after onset.",
    "course2": "Falls become common about 10 years after onset.",
    "year1": "The guideline was revised in 2011.",
    "year2": "The trial was reported in 2013.",
    "limit": "The follow-up of TRIAL-X was short.",
}
TEXT = "\n\n".join([ITT_SENTENCE] + list(S.values())) + "\n"

PD = ent("パーキンソン病", "subject", "disease", "Parkinson disease", aliases=[("PD", "abbr")])
PD_POP = dict(PD, role="population")
PSP = ent("進行性核上性麻痺", "comparator", "disease", "progressive supranuclear palsy", aliases=[("PSP", "abbr")])
MSA = ent("多系統萎縮症", "comparator", "disease", "multiple system atrophy", aliases=[("MSA", "abbr")])
LEVO = ent("レボドパ", "intervention", "drug", "levodopa")
MOTOR = ent("運動症状", "outcome", "concept", "motor symptoms")
DOPA = ent("線条体のドパミン低下", "outcome", "concept", "striatal dopamine deficiency")
NIGRA = ent("黒質ドパミン神経の脱落", "subject", "concept", "loss of nigral dopaminergic neurons")
GL = ent("合成ガイドライン", "subject", "guideline", "synthetic guideline")
TRIAL = ent("TRIAL-X", "subject", "trial", "TRIAL-X")


def _num(measure, value, unit=None):
    n = numeric(measure, value, None, None, unit=unit, population="パーキンソン病の人")
    n.update({"ci_level": None, "outcome": None, "intervention": None, "comparison": None,
              "analysis_set": "not_applicable"})
    return n


def v3_claims() -> list[dict]:
    """What a model following the v3 rules returns for TEXT."""
    return [
        itt_claim(decisive=False),
        claim("進行性核上性麻痺では早い時期から上下方向の眼の動きが悪くなる。", "background",
              snippets=[S["ddx1"]], entities=[PD, PSP]),
        claim("多系統萎縮症では自律神経の障害が目立つ。", "background", snippets=[S["ddx2"]], entities=[PD, MSA]),
        claim("有病率は人口10万人あたり150人と推計されている。", "epidemiology", snippets=[S["epi"]], entities=[PD],
              num=_num("有病率", 150, "人/人口10万人")),
        claim("レボドパは運動症状を改善する。", "background", snippets=[S["tx"]], entities=[PD_POP, LEVO, MOTOR]),
        claim("レボドパの通常の1日量は300 mgである。", "dosage", snippets=[S["dose"]],
              entities=[dict(LEVO, role="subject")], num=_num("1日量", 300, "mg")),
        claim("レボドパで運動症状が改善した。", "conclusion", snippets=[S["cert"]], entities=[PD_POP, LEVO, MOTOR],
              certainty={"level": "moderate", "origin": "guideline", "note": "非直接性のため 1 段階下げた"}),
        claim("黒質のドパミン神経が減ると線条体のドパミンが減る。", "mechanism", snippets=[S["mech1"]],
              entities=[NIGRA, DOPA]),
        claim("線条体のドパミンが減ると運動症状が出る。", "mechanism", snippets=[S["mech2"]],
              entities=[dict(DOPA, role="subject"), MOTOR]),
        claim("発症からおよそ5年で運動合併症が現れる。", "background", snippets=[S["course1"]], entities=[PD],
              num=_num("発症からの期間", 5, "年")),
        claim("発症からおよそ10年で転倒が多くなる。", "background", snippets=[S["course2"]], entities=[PD],
              num=_num("発症からの期間", 10, "年")),
        claim("ガイドラインが改訂された。", "background", snippets=[S["year1"]], entities=[GL],
              num=_num("年", 2011)),
        claim("TRIAL-X の結果が報告された。", "background", snippets=[S["year2"]], entities=[TRIAL],
              num=_num("年", 2013)),
        claim("TRIAL-X の主要複合エンドポイントの数字は、追跡期間が短い試験のものである。", "uncertainty",
              snippets=[S["limit"]], entities=[TRIAL, ent("主要複合エンドポイント", "outcome", "concept",
                                                         "primary composite outcome")]),
    ]


def _handler(first):
    def fn(role, prompt, input_text, variables):
        if prompt == "extract_claims":
            return {"claims": first}
        if prompt == "extract_second":
            return second(0.75, 0.61, 0.92, snippet=ITT_SENTENCE)
        raise AssertionError(prompt)
    return fn


class _CKG:
    """Read view for the modules: the job diff over the canonical CKG."""

    def __init__(self, env):
        self.env = env

    def get(self, kind, rid):
        return self.env.writer.get(kind, rid) or self.env.store.get(kind, rid)


class S4ToModuleAdoptionTests(unittest.TestCase):
    def setUp(self):
        self.env = Env(self)
        self.env.add_source(TEXT, source_type="guideline", title="合成ガイドライン")
        self.out = s4_extract.run(self.env.ctx(RouterRunner(_handler(v3_claims()))))
        self.claims = self.env.claims()
        self.ckg = _CKG(self.env)

    def test_all_v3_claims_written(self):
        self.assertEqual(len(self.claims), len(v3_claims()), self.out.get("discarded_total"))

    def test_modules_adopted_from_s4_output(self):
        for mid in ("ddx", "epi", "tx_overview", "dose", "certainty", "mechanism", "course", "evidence_timeline"):
            with self.subTest(mid):
                self.assertTrue(WM.CATALOG[mid]["adopt"](self.claims, self.ckg), mid)
                self.assertTrue(WM.select_claims(mid, self.claims, self.ckg))

    def test_selected_claims_have_the_v3_shape(self):
        ddx = WM.select_claims("ddx", self.claims, self.ckg)
        self.assertEqual(len(ddx), 2)
        years = sorted(c["numeric"]["value"] for c in WM.select_claims("evidence_timeline", self.claims, self.ckg))
        self.assertEqual(years, [2011, 2013])             # the years stay the source's numbers
        course = WM.select_claims("course", self.claims, self.ckg)
        self.assertEqual(sorted(c["numeric"]["value"] for c in course), [5, 10])
        [cert] = [c for c in WM.select_claims("certainty", self.claims, self.ckg) if c["claim_type"] == "conclusion"]
        self.assertEqual(cert["certainty"]["note"], "非直接性のため 1 段階下げた")

    def test_appraisal_needs_a_qualifies_relation_s4_cannot_write(self):
        """The key number is there, but S4's output schema has no relation field and S4 writes
        ``relations: []``: appraisal is not adopted until a later WP lets S4 link the limitation
        to its number (統括への依頼)."""
        numbers, limits = WM.load_module_defs()["appraisal"]["inputs"]
        self.assertTrue(any(WM.input_matches(numbers, c, self.ckg) for c in self.claims))
        self.assertFalse(any(WM.input_matches(limits, c, self.ckg) for c in self.claims))
        self.assertFalse(WM.CATALOG["appraisal"]["adopt"](self.claims, self.ckg))
        self.assertTrue(any(c["claim_type"] == "uncertainty" for c in self.claims))


if __name__ == "__main__":
    unittest.main()
