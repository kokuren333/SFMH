"""COND1_FIX2 D-92: S5 judges H1 per drug as S9's MC-16 does, and E2 of a CQ needs a Japanese guideline.

job_77587ca239bd4578 (NVAF, DOAC vs warfarin) passed H1 on dabigatran's insert alone
and E2 on a label's dosage / a PMDA page, so S5 did not return to S3 and S9's MC-16
blocked (COND1_FIX_STATE CP-3). The replay below uses that job's S1/S3 outputs and
CKG records (tests/fixtures_cond1fix2/job_77587.json, read only).
"""

import copy
import unittest
from unittest import mock

from harness import label_scope as LS
from harness import types as type_defs
from harness.gate import checks as C
from harness.research import common
from harness.research import s5_sufficiency as S5
from harness.research.s2_plan import template_values
from harness.write import disclosure as D
from tests.fixtures_cond1fix2 import FixtureView, load

ART = "art_27ae6a08a9c92b5a"
DRUGS_77587 = ["直接作用型経口抗凝固薬", "ダビガトラン", "リバーロキサバン", "アピキサバン", "エドキサバン", "ワルファリン"]
MISSING_77587 = ["直接作用型経口抗凝固薬", "リバーロキサバン", "アピキサバン", "エドキサバン", "ワルファリン"]


def _job():
    fx = load("job_77587.json")
    return fx, FixtureView(fx["records"])


def _evaluate(fx, view, defn=None):
    s1, s3 = fx["s1"], fx["s3"]
    defn = defn or type_defs.load_type("cq")
    ev = S5.Evidence(view, [c["source_version_id"] for c in s3["collected"]])
    return S5.evaluate(s1, s3, defn, ev, template_values(s1, ""), intervention=True)


class _Ctx:
    def __init__(self, fx, round_no=0):
        s3 = dict(fx["s3"], round=round_no)
        self._out = {"S1": fx["s1"], "S3": s3}
        self.input = {"text": ""}
        self.services = None
        self.job_id = fx["job_id"]

    def outputs(self, stage):
        return self._out[stage]

    def memo(self, key, fn):          # no undecided rows in this replay: never called
        raise AssertionError("model call in a rule-only replay")


def _run(fx, view, round_no=0):
    """S5.run on the job's data; config / budget / clock as the job had them."""
    budget = copy.deepcopy(fx["s3"]["budget"])
    ledger = mock.Mock()
    ledger.report.return_value = budget
    cfg = {"research": {"max_s5_s3_returns": 2, "guideline_old_after_years": 5}}
    with mock.patch.object(common, "load_type", lambda ctx, t: type_defs.load_type(t)), \
            mock.patch.object(common, "config", lambda ctx: cfg), \
            mock.patch.object(common, "ckg_view", lambda ctx: view), \
            mock.patch.object(common, "ledger", lambda services: ledger), \
            mock.patch.object(common, "now", lambda ctx: "2026-11-29T02:19:33+09:00"):
        return S5.run(_Ctx(fx, round_no))


class SharedDrugSetTests(unittest.TestCase):
    """S5 and MC-16 take the drugs from the same code; MC-16's verdict is unchanged."""

    def test_same_drugs_as_mc16(self):
        fx, view = _job()
        art = fx["records"]["article"][ART]
        body = fx["records"]["draft"][ART]["body"]
        # S7 wrote the article's entities from S1 with the function S5 now uses
        self.assertEqual(art["entities"], LS.article_entity_refs(fx["s1"]))
        s9_drugs = C.drug_entities(art, body, view, fx["s1"])
        s5_drugs = LS.drug_entity_ids(LS.article_entity_refs(fx["s1"]), fx["s1"], view)
        self.assertEqual(s9_drugs, s5_drugs)
        self.assertEqual([view.get("entity", d)["name_ja"] for d in s5_drugs], DRUGS_77587)

    def test_mc16_verdict_unchanged_by_the_refactor(self):
        fx, view = _job()
        art = fx["records"]["article"][ART]
        body = fx["records"]["draft"][ART]["body"]
        res = C.check_label_safety(art, body, None, view, fx["s1"], fx["s5"])
        self.assertFalse(res["passed"])
        self.assertEqual(res["gate"], "G3")
        # S9 recorded the first three details and 「ほか 6 件」
        recorded = next(p for p in fx["s9"]["_reason"].split(" / ") if "（MC-16）" in p)
        shown = recorded.split(": ", 1)[1].split(" ほか ")[0].split("；")
        self.assertEqual(res["details"][:3], shown)
        self.assertEqual(len(res["details"]), 3 + 6)
        # the moved helpers are the same objects under their old names
        self.assertIs(C.label_claims, LS.label_claims)
        self.assertIs(C.drug_related, LS.drug_related)
        self.assertIs(C.evidence_chain, LS.evidence_chain)


class ReplayTests(unittest.TestCase):
    """S5 on job_77587ca239bd4578's S4 output: H1 and E2 now fail, with named shortfalls."""

    def test_recorded_s5_passed_both(self):
        fx, _ = _job()
        table = {r["id"]: r["status"] for r in fx["s5"]["table"]}
        self.assertEqual((table["H1"], table["E2"]), ("pass", "pass"))
        self.assertNotIn("_goto", fx["s5"])

    def test_h1_and_e2_fail_with_names(self):
        fx, view = _job()
        rows, shortfalls, undecided = _evaluate(fx, view)
        table = {r["id"]: r for r in rows}
        self.assertEqual(undecided, [])
        h1, e2 = table["H1"], table["E2"]
        self.assertEqual(h1["status"], "fail")
        self.assertEqual(h1["note"], "未確認の薬剤: " + "、".join(MISSING_77587))
        for name in MISSING_77587:
            self.assertIn(name, h1["shortfall"])
        self.assertIn("ワルファリン（禁忌）", h1["shortfall"])      # its severe harm: RE-LY arms in dabigatran's insert
        self.assertNotIn("ダビガトラン（", h1["shortfall"])          # dabigatran's insert covers both kinds
        self.assertTrue(h1["evidence_claim_ids"])
        self.assertEqual(e2["status"], "fail")
        self.assertEqual(e2["shortfall"], S5._GL_JP_REASON)
        # the other rows are as recorded
        for iid in ("E1", "E3", "H2", "H3"):
            self.assertEqual(table[iid]["status"], "pass", iid)
        h1_queries = [s["query"] for s in shortfalls if s["item"] == "H1"]
        self.assertEqual(h1_queries, [f"{n} 添付文書 重大な副作用 禁忌" for n in MISSING_77587])
        self.assertTrue(all(s["purpose"] == "harm" and s["step"] == 5 for s in shortfalls if s["item"] == "H1"))
        e2_short = [s for s in shortfalls if s["item"] == "E2"]
        self.assertEqual(len(e2_short), 1)
        self.assertIn("診療ガイドライン 日本", e2_short[0]["query"])
        self.assertEqual(e2_short[0]["step"], 1)

    def test_run_returns_to_s3_with_drugs_and_guideline(self):
        fx, view = _job()
        out = _run(fx, view)
        self.assertEqual(out["_goto"], "S3")
        self.assertEqual(out["_reason"], "名指しの不足: E2、H1")
        queries = [s["query"] for s in out["shortfalls"]]
        # the class name's search is S2's rule_harm query, already run in S3: not repeated (N4)
        self.assertNotIn("直接作用型経口抗凝固薬 添付文書 重大な副作用 禁忌", queries)
        self.assertIn("直接作用型経口抗凝固薬 添付文書 重大な副作用 禁忌", {q["query"] for q in fx["s3"]["steps"]})
        for name in MISSING_77587[1:]:
            self.assertIn(f"{name} 添付文書 重大な副作用 禁忌", queries)
        self.assertTrue(any("診療ガイドライン 日本" in q for q in queries))
        self.assertEqual(out["shortfalls_unaffordable"], [])
        self.assertFalse(out["harm_passed"])
        self.assertFalse(out["efficacy_passed"])
        self.assertIn("H1", out["harm_shortfall_note"])

    def test_after_the_last_return_h1_stays_unmet_and_mc16_takes_the_caveat(self):
        """Return limit reached: no _goto; the H1 caveat is the path MC-16 accepts (MC-16 unchanged)."""
        fx, view = _job()
        out = _run(fx, view, round_no=2)
        self.assertNotIn("_goto", out)
        self.assertEqual(out["returns_left"], 0)
        self.assertTrue(out["shortfalls"])                  # still named (recorded), not searched
        unmet = [i for i in D.harm_section(out)["items"] if i["passed"] is False]
        self.assertEqual([i["id"] for i in unmet], ["H1"])
        self.assertIn("直接作用型経口抗凝固薬", unmet[0]["note"])
        art = fx["records"]["article"][ART]
        body = fx["records"]["draft"][ART]["body"]
        caveat = ('<div class="harm-insufficient" data-caveat="harm-insufficient"><p><strong>害の情報は不足</strong>'
                  f'しています。未確認: H1 {D.HARM_ITEMS["H1"]}（{unmet[0]["note"]}）</p></div>')
        res = C.check_label_safety(art, body, {"pages": {"index.html": caveat}}, view, fx["s1"], out)
        self.assertTrue(res["passed"], res["details"])
        # with the recorded S5 (H1 passed) the same page is blocked: the caveat does not count
        res_old = C.check_label_safety(art, body, {"pages": {"index.html": caveat}}, view, fx["s1"], fx["s5"])
        self.assertFalse(res_old["passed"])


# ---------------------------------------------------------------------------
# Synthetic worlds
# ---------------------------------------------------------------------------

def _world(*, sources, claims, entities):
    recs = {"entity": {}, "source": {}, "source_version": {}, "snippet": {}, "claim": {}}
    for eid, (name, etype) in entities.items():
        recs["entity"][eid] = {"id": eid, "name_ja": name, "name_en": None, "entity_type": etype, "aliases": []}
    for sid, (stype, juris, lang, tier) in sources.items():
        recs["source"][sid] = {"id": sid, "source_type": stype, "jurisdiction": juris, "language": lang, "tier": tier}
        recs["source_version"]["sv_" + sid] = {"id": "sv_" + sid, "source_id": sid}
    for i, (sid, ctype, text, ents, extra) in enumerate(claims):
        snp = f"snp_{i}"
        recs["snippet"][snp] = {"id": snp, "source_version_id": "sv_" + sid, "text": text}
        recs["claim"][f"clm_{i}"] = dict({"id": f"clm_{i}", "claim_type": ctype, "text": text, "status": "active",
                                          "evidence": [snp], "entities": [{"entity_id": e, "role": r} for e, r in ents],
                                          "jurisdiction": "JP"}, **extra)
    return FixtureView(recs)


S1_TWO = {"type": "cq", "drug_involved": True, "subject_entity_id": "e_a",
          "entities": [{"entity_id": "e_a", "role": "subject", "name_ja": "薬A"},
                       {"entity_id": "e_b", "role": "primary", "name_ja": "薬B"}],
          "pico": {"intervention": {"entity_id": "e_a", "name_ja": "薬A"},
                   "comparator": {"entity_id": "e_b", "name_ja": "薬B"}}}
ENTS = {"e_a": ("薬A", "drug"), "e_b": ("薬B", "drug"), "e_x": ("疾患X", "disease")}
SRC = {"s_la": ("label", "JP", "ja", "A"), "s_lb": ("label", "JP", "ja", "A"),
       "s_gl": ("guideline", "JP", "ja", "A"), "s_pm": ("pmda_safety", "JP", "ja", "A")}


def _h1(view, s1=S1_TWO):
    rows, shortfalls = [], []

    def short(item, reason, query, step, purpose="efficacy"):
        shortfalls.append({"item": item, "reason": reason, "query": query, "step": step, "purpose": purpose})
        return reason
    ev = S5.Evidence(view, ["sv_" + s for s in SRC])
    drugs = LS.drug_entity_ids(LS.article_entity_refs(s1), s1, view)
    S5._h1_by_drug("H1", drugs, ev, rows, short)
    return rows[0], shortfalls


class H1ByDrugTests(unittest.TestCase):
    def test_one_drug_covered_is_not_enough(self):
        view = _world(sources=SRC, entities=ENTS, claims=[
            ("s_la", "contraindication", "薬Aは禁忌。", [("e_a", "intervention")], {}),
            ("s_la", "harm", "薬Aの重大な副作用。", [("e_a", "intervention")], {"severe": True})])
        row, shortfalls = _h1(view)
        self.assertEqual(row["status"], "fail")
        self.assertEqual(row["note"], "未確認の薬剤: 薬B")
        self.assertEqual([s["query"] for s in shortfalls], ["薬B 添付文書 重大な副作用 禁忌"])

    def test_both_drugs_both_kinds_pass(self):
        view = _world(sources=SRC, entities=ENTS, claims=[
            ("s_la", "contraindication", "薬Aは禁忌。", [("e_a", "intervention")], {}),
            ("s_la", "harm", "薬Aの重大な副作用。", [("e_a", "intervention")], {"severe": True}),
            ("s_lb", "contraindication", "薬Bは禁忌。", [("e_b", "intervention")], {}),
            ("s_lb", "harm", "薬Bの重大な副作用。", [("e_b", "intervention")], {"severe": True})])
        row, shortfalls = _h1(view)
        self.assertEqual(row["status"], "pass")
        self.assertEqual(len(row["evidence_claim_ids"]), 4)
        self.assertEqual(shortfalls, [])

    def test_not_stated_claim_covers_the_drug(self):
        view = _world(sources=SRC, entities=ENTS, claims=[
            ("s_la", "contraindication", "薬Aは禁忌。", [("e_a", "intervention")], {}),
            ("s_la", "harm", "薬Aの重大な副作用。", [("e_a", "intervention")], {"severe": True}),
            ("s_lb", "uncertainty", "薬Bの添付文書に禁忌の記載なし。", [("e_b", "subject")], {})])
        row, _ = _h1(view)
        self.assertEqual(row["status"], "pass")

    def test_read_insert_without_the_kind_is_not_searched_again(self):
        view = _world(sources=SRC, entities=ENTS, claims=[
            ("s_la", "contraindication", "薬Aは禁忌。", [("e_a", "intervention")], {}),
            ("s_la", "harm", "薬Aの重大な副作用。", [("e_a", "intervention")], {"severe": True}),
            ("s_lb", "dosage", "薬Bの用法。", [("e_b", "intervention")], {})])
        row, shortfalls = _h1(view)
        self.assertEqual(row["status"], "fail")
        self.assertIn("薬B（禁忌・重大な害、添付文書は取得済みで抽出の不足）", row["shortfall"])
        self.assertEqual(shortfalls, [])

    def test_comparator_in_another_insert_is_not_its_own_insert(self):
        view = _world(sources=SRC, entities=ENTS, claims=[
            ("s_la", "contraindication", "薬Aは禁忌。", [("e_a", "intervention")], {}),
            ("s_la", "harm", "試験で薬A群と薬B群の大出血。", [("e_a", "intervention"), ("e_b", "comparator")],
             {"severe": True})])
        row, shortfalls = _h1(view)
        self.assertEqual(row["status"], "fail")
        self.assertIn("薬B（禁忌）", row["shortfall"])           # MC-16 counts the severe harm; contraindication missing
        self.assertEqual([s["query"] for s in shortfalls], ["薬B 添付文書 重大な副作用 禁忌"])

    def test_no_drug_entity_keeps_the_old_rule(self):
        s1 = {"type": "cq", "drug_involved": True, "entities": [{"entity_id": "e_x", "role": "subject"}],
              "pico": {}}
        view = _world(sources=SRC, entities=ENTS, claims=[
            ("s_la", "harm", "重大な副作用。", [("e_x", "subject")], {"severe": True})])
        self.assertEqual(LS.drug_entity_ids(LS.article_entity_refs(s1), s1, view), [])
        defn = type_defs.load_type("cq")
        ev = S5.Evidence(view, ["sv_" + s for s in SRC])
        rows, _, _ = S5.evaluate(dict(s1, pico={}), {"collected": []}, defn, ev, {}, intervention=True)
        self.assertEqual(next(r for r in rows if r["id"] == "H1")["status"], "pass")


class JapanPositionTests(unittest.TestCase):
    """E2 of a CQ needs a Japanese guideline; the other jp_position rows are unchanged."""

    def _e2(self, claims, type_id="cq"):
        view = _world(sources=SRC, entities=ENTS, claims=claims)
        ev = S5.Evidence(view, ["sv_" + s for s in SRC])
        defn = type_defs.load_type(type_id)
        spec = next(s for s in defn["sufficiency"]["efficacy"] if s.get("check") == "jp_position")
        st = tuple(spec.get("source_types") or S5.JP_POSITION_SOURCE_TYPES.get(defn["id"], ()))
        hits, silent = S5._jp_check(ev, set(spec["claim_types"]), tuple(spec.get("tiers") or ("A",)), st or None)
        return hits, silent

    def test_cq_type_file_names_guideline(self):
        spec = next(s for s in type_defs.load_type("cq")["sufficiency"]["efficacy"] if s["id"] == "E2")
        self.assertEqual(spec["source_types"], ["guideline"])

    def test_label_dosage_or_pmda_page_does_not_pass(self):
        hits, silent = self._e2([("s_la", "dosage", "薬Aの用法。", [("e_a", "intervention")], {}),
                                 ("s_pm", "regulatory_jp", "薬Aの一般名。", [("e_a", "subject")], {})])
        self.assertEqual((hits, silent), ([], []))

    def test_japanese_guideline_recommendation_passes(self):
        hits, _ = self._e2([("s_gl", "recommendation", "日本のガイドラインは薬Aを推奨。", [("e_a", "intervention")], {})])
        self.assertEqual(len(hits), 1)

    def test_not_stated_must_rest_on_the_guideline(self):
        _, silent = self._e2([("s_gl", "uncertainty", "日本のガイドラインに薬Bの記載なし。", [("e_b", "subject")], {})])
        self.assertEqual(len(silent), 1)
        _, silent = self._e2([("s_pm", "uncertainty", "日本の資料に記載なし。", [("e_b", "subject")], {})])
        self.assertEqual(silent, [])

    def test_criteria_c2_unchanged(self):
        """C2 (criteria) has no source_types: a Japanese non-guideline source still counts, as before."""
        claims = [("s_pm", "regulatory_jp", "日本の指定難病の基準。", [("e_x", "subject")], {}),
                  ("s_pm", "uncertainty", "日本の資料に記載なし。", [("e_x", "subject")], {})]
        hits, silent = self._e2(claims, "criteria")
        self.assertEqual((len(hits), len(silent)), (1, 1))
        view = _world(sources=SRC, entities=ENTS, claims=claims)
        ev = S5.Evidence(view, ["sv_" + s for s in SRC])
        old_hits = [i for i in ev.where(jurisdiction="JP", types={"regulatory_jp"})
                    if any(s.get("tier") in ("A",) for s in i["sources"])
                    and any(s.get("jurisdiction") == "JP" and s.get("language") == "ja" for s in i["sources"])]
        self.assertEqual([i["claim"]["id"] for i in hits], [i["claim"]["id"] for i in old_hits])


if __name__ == "__main__":
    unittest.main()
