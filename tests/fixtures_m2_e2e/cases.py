"""Recorded (synthetic) material for one representative query per type (WP-M2-11).

Each case: the untyped input text, the classifier's answer, the research plan,
search hits, source bodies, bibliographic records, and what the extraction model
returns for each source (claims in the ``extract_claims`` output shape, every
snippet a verbatim quote of its body). The search / source material of the six M2
types and of cq / criteria is the recorded material of the S1-S5 tests
(``tests/fixtures_research``); the claims are written here in the extraction
model's shape so that the real S4 runs. Synthetic, never evidence, never published.
"""

from __future__ import annotations

import copy

from tests.fixtures_research import data as D
from tests.fixtures_research import types_m2 as T

MISREAD = {"subgroup": "全体", "analysis_set": "ITT", "superiority": "superiority",
           "noninferiority_margin": "not_applicable", "relative_or_absolute": "absolute",
           "endpoint_kind": "clinical", "prespecified": "prespecified", "interim": "final"}
UNVERIFIED = {"value": "unverified", "basis_claim_indexes": [], "note": None}


def ent(name_ja, name_en, etype, role, aliases=()):
    return {"name_ja": name_ja, "name_en": name_en, "entity_type": etype, "role": role,
            "aliases": [{"text": t, "alias_type": a} for t, a in aliases]}


def num(measure, value, lo=None, hi=None, *, unit=None, population=None, analysis_set="not_applicable",
        ci_level=None):
    return {"measure": measure, "value": value, "ci_low": lo, "ci_high": hi,
            "ci_level": ci_level if ci_level is not None else (95 if lo is not None else None),
            "unit": unit, "follow_up": None, "arms": [], "population": population, "outcome": None,
            "intervention": None, "comparison": None, "analysis_set": analysis_set, "stage": None,
            "source_expression": None, "conversion": None, "quantities": []}


def xc(text, claim_type, snippet, entities, *, numeric=None, jurisdiction="INTL", decisive=False, severe=False,
       recommendation=None, criteria_item=None, certainty=None, population="対象の人", japan=None,
       misread=None):
    """One claim as the extraction model returns it (harness/extract/schemas/extract_claims.json)."""
    if numeric is not None and misread is None:
        misread = dict(MISREAD, analysis_set=numeric["analysis_set"] if numeric["analysis_set"] in
                       ("ITT", "mITT", "PP") else "not_applicable")
    if claim_type == "key_number" and japan is None and jurisdiction != "JP":
        japan = UNVERIFIED
    return {"text": text, "claim_type": claim_type, "entities": list(entities),
            "snippets": [{"text": snippet, "snippet_type": "body", "locator_hint": None}],
            "certainty": certainty or {"level": "moderate", "origin": "harness", "note": None},
            "jurisdiction": jurisdiction, "population": population, "numeric": numeric, "misread": misread,
            "recommendation": recommendation, "japan_applicability": japan, "decisive": decisive,
            "severe": severe, "criteria_item": criteria_item, "secondary_report": False}


def rec(target, intervention, direction="conditional", issuer="日本神経学会"):
    return {"target_name": target, "intervention_name": intervention, "direction": direction,
            "strength": None, "issuer": issuer}


def _case(type_id, text, classify, plan, hits, texts, biblio, claims, expect):
    return {"type": type_id, "text": text, "classify": copy.deepcopy(classify), "plan": copy.deepcopy(plan),
            "hits": copy.deepcopy(hits), "texts": dict(texts), "biblio": copy.deepcopy(biblio),
            "claims": claims, "expect": expect}


# ---------------------------------------------------------------------------
# cq: 「早期 PD でレボドパとドパミンアゴニストのどちらで始めるか」
# ---------------------------------------------------------------------------
_PD_POP = ent("早期パーキンソン病", "early Parkinson's disease", "disease", "population")
_LEVO = ent("レボドパ", "levodopa", "drug", "intervention", [("L-dopa", "abbr")])
_AGONIST = ent("ドパミンアゴニスト", "dopamine agonist", "drug", "comparator")
_MOTOR = ent("運動症状", "motor symptoms", "concept", "outcome")

CQ = _case(
    "cq", "早期 PD でレボドパとドパミンアゴニストのどちらで始めるか", D.CQ_CLASSIFY, D.CQ_PLAN, D.CQ_HITS,
    D.TEXTS, {"pmids": D.BIBLIO_PMIDS, "dois": D.BIBLIO_DOIS},
    {
        D.U_JPGL: [xc("日本のガイドラインは早期パーキンソン病の治療をレボドパで始めることを提案している。",
                      "recommendation", "早期パーキンソン病の治療はレボドパで開始することを提案する。",
                      [_PD_POP, _LEVO], jurisdiction="JP",
                      recommendation=rec("早期パーキンソン病", "レボドパ"))],
        D.U_RCT: [xc("運動スコアの改善はレボドパでドパミンアゴニストより大きかった。", "key_number",
                     "motor scores improved more with levodopa (mean difference 2.1, 95% CI 1.0 to 3.2)",
                     [_PD_POP, _LEVO, _AGONIST, _MOTOR], decisive=True,
                     numeric=num("平均差", 2.1, 1.0, 3.2, analysis_set="ITT", population="早期パーキンソン病"))],
        D.U_SR: [xc("SR ではレボドパのほうが運動スコアの改善が大きかった。", "conclusion",
                    "Levodopa was associated with greater improvement in motor scores than dopamine agonists.",
                    [_LEVO, _AGONIST, _MOTOR])],
        D.U_LABEL: [xc("レボドパの重大な副作用に悪性症候群がある。", "harm", "【重大な副作用】悪性症候群、幻覚、突発的睡眠",
                       [dict(_LEVO, role="subject")], jurisdiction="JP", severe=True),
                    xc("閉塞隅角緑内障の人にはレボドパを使わない。", "contraindication", "【禁忌】閉塞隅角緑内障",
                       [dict(_LEVO, role="subject")], jurisdiction="JP")],
        D.U_SAFETY: [xc("レボドパ製剤の使用上の注意に衝動制御障害が追記された。", "harm",
                        "使用上の注意の改訂について レボドパ製剤 衝動制御障害を追記",
                        [dict(_LEVO, role="subject")], jurisdiction="JP")],
    },
    {"order": [1, 2, 3, 4, 5], "items": ["E1", "E2", "E3", "H1", "H2", "H3"]},
)

# ---------------------------------------------------------------------------
# criteria: 「MDS のパーキンソン病臨床診断基準」
# ---------------------------------------------------------------------------
_MDS = ent("MDS臨床診断基準（パーキンソン病）", "MDS clinical diagnostic criteria for PD", "criteria", "subject")
_PD = ent("パーキンソン病", "Parkinson's disease", "disease", "mention")

CRITERIA = _case(
    "criteria", "MDS のパーキンソン病臨床診断基準", D.CR_CLASSIFY, D.CR_PLAN, D.CR_HITS, D.CR_TEXTS,
    {"pmids": D.CR_BIBLIO},
    {
        D.U_MDS: [xc("小脳の明らかな異常は絶対的除外基準の一つである。", "criteria_item",
                     "Absolute exclusion criteria: Unequivocal cerebellar abnormalities", [_MDS, _PD],
                     criteria_item={"group": "絶対的除外基準", "order": 1, "logic": "いずれかに該当すれば除外"}),
                  xc("下方向の垂直性核上性注視麻痺は絶対的除外基準の一つである。", "criteria_item",
                     "Absolute exclusion criteria: Downward vertical supranuclear gaze palsy", [_MDS, _PD],
                     criteria_item={"group": "絶対的除外基準", "order": 2, "logic": "いずれかに該当すれば除外"})],
        D.U_MHLW: [xc("指定難病の診断基準はパーキンソニズムがあることを求めている。", "criteria_item",
                      "1. パーキンソニズムがある。", [_MDS, _PD], jurisdiction="JP",
                      criteria_item={"group": "指定難病の基準", "order": 1, "logic": "必須"}),
                   xc("指定難病の診断基準は脳の画像で原因となる明らかな異常がないことを求めている。", "criteria_item",
                      "2. 脳CT又はMRIで原因となる明らかな異常を認めない。", [_MDS, _PD], jurisdiction="JP",
                      criteria_item={"group": "指定難病の基準", "order": 2, "logic": "必須"})],
    },
    {"order": [1, 2, 3, 4], "items": ["C1", "C2", "C3"]},
)

CASES = {"cq": CQ, "criteria": CRITERIA}


# ---------------------------------------------------------------------------
# The six M2 types: the S1-S5 material of tests/fixtures_research/types_m2.py, with
# its claims rewritten in the extraction model's shape (subject entity = S1's subject).
# ---------------------------------------------------------------------------

def _subject(m2: dict, aliases=()) -> dict:
    s = m2["classify"]["subject"]
    known = [(a["text"], a["alias_type"]) for a in s["aliases"]]
    return ent(s["name_ja"], s["name_en"], s["entity_type"], "subject", known + list(aliases))


def _from_m2(m2: dict) -> dict:
    """types_m2 claim tuples -> extraction outputs per source URL."""
    out: dict[str, list] = {}
    for url, tuples in m2["claims"].items():
        for claim_type, text, snippet, extra in tuples:
            extra = dict(extra)
            subject = _subject(m2, extra.pop("_aliases", ()))
            numeric = None
            if extra.get("numeric"):
                n = extra["numeric"]
                numeric = num(n["measure"], n["value"], unit=n.get("unit"),
                              analysis_set="ITT" if claim_type == "key_number" else "not_applicable")
            recommendation = None
            if claim_type == "recommendation":
                direction = (extra.get("recommendation") or {}).get("direction", "conditional")
                recommendation = rec(subject["name_ja"], subject["name_ja"], direction)
            out.setdefault(url, []).append(xc(
                text, claim_type, snippet, [subject], numeric=numeric,
                jurisdiction=extra.get("jurisdiction", "INTL"), decisive=bool(extra.get("decisive")),
                severe=bool(extra.get("severe")), recommendation=recommendation))
    return out


def _m2_case(type_id: str, m2: dict, *, texts=None, claims=None, expect=None) -> dict:
    merged = _from_m2(m2)
    for url, extra in (claims or {}).items():
        merged.setdefault(url, []).extend(extra)
    return _case(type_id, m2["text"], m2["classify"], m2["plan"], m2["hits"], dict(m2["texts"], **(texts or {})),
                 m2["biblio"], merged, dict(m2["expect"], **(expect or {})))


# paper: the label's harm and contraindication are about the drug (MC-16 looks for them there).
_RASAGILINE = ent("ラサギリン", "rasagiline", "drug", "subject")
PAPER = _m2_case("paper", T.PAPER, claims={T.P_LABEL: [
    xc("ペチジンを使っている人にはラサギリンを使わない。", "contraindication", "【禁忌】ペチジン投与中の患者",
       [_RASAGILINE], jurisdiction="JP")]})
PAPER["claims"][T.P_LABEL][0] = xc("ラサギリンの重大な副作用に起立性低血圧がある。", "harm",
                                   "【重大な副作用】起立性低血圧、幻覚", [_RASAGILINE], jurisdiction="JP", severe=True)
TERM = _m2_case("term", T.TERM)
DAILY = _m2_case("daily", T.DAILY)
DRUG = _m2_case("drug", T.DRUG)
# test: the label of the tracer (イオフルパン) gives its severe harm and contraindication.
_IOFLUPANE = ent("イオフルパン", "ioflupane", "drug", "subject")
S_LABEL_TEXT = "【重大な副作用】ショック、アナフィラキシー\n【禁忌】本剤の成分に対し過敏症の既往歴のある患者"
TEST = _m2_case("test", T.TEST, texts={T.S_LABEL: S_LABEL_TEXT}, claims={T.S_LABEL: [
    xc("本剤の成分に過敏症の既往がある人にはイオフルパンを使わない。", "contraindication",
       "【禁忌】本剤の成分に対し過敏症の既往歴のある患者", [_IOFLUPANE], jurisdiction="JP")]})
TEST["claims"][T.S_LABEL][0] = xc("イオフルパンの重大な副作用にショックがある。", "harm",
                                  "【重大な副作用】ショック、アナフィラキシー", [_IOFLUPANE], jurisdiction="JP",
                                  severe=True)

# disease: the natural-history review also gives the course (two time points), the
# mechanism (one causal step) and a differential diagnosis (comparator disease).
_PSP = _subject(T.DISEASE)
_PD_CMP = ent("パーキンソン病", "Parkinson's disease", "disease", "comparator", [("PD", "abbr")])
_TAU = ent("脳幹のタウ蓄積", "tau accumulation in the brainstem", "concept", "subject")
_GAZE = ent("垂直性核上性注視麻痺", "vertical supranuclear gaze palsy", "concept", "outcome")
D_NH_TEXT = ("[[page 2]]\nMedian survival from onset was 7 years.\n"
             "Falls began a median of 1 year after onset.\n"
             "Tau accumulation in the brainstem causes vertical supranuclear gaze palsy.\n"
             "Unlike Parkinson disease, PSP shows early falls and a poor response to levodopa.")
DISEASE = _m2_case(
    "disease", T.DISEASE, texts={T.D_NH: D_NH_TEXT},
    claims={T.D_NH: [
        xc("発症から転倒が始まるまでの期間の中央値は1年だった。", "background",
           "Falls began a median of 1 year after onset.", [_PSP],
           numeric=num("発症から転倒までの期間", 1, unit="年")),
        xc("脳幹のタウ蓄積が垂直性核上性注視麻痺を起こす。", "mechanism",
           "Tau accumulation in the brainstem causes vertical supranuclear gaze palsy.", [_TAU, _GAZE]),
        xc("パーキンソン病と違い、早い時期から転倒し、レボドパが効きにくい。", "background",
           "Unlike Parkinson disease, PSP shows early falls and a poor response to levodopa.", [_PSP, _PD_CMP]),
    ]})
# The natural-history claim of types_m2 has its number in the text only: give it the payload.
DISEASE["claims"][T.D_NH][0] = xc("発症からの生存期間の中央値は7年だった。", "background",
                                  "Median survival from onset was 7 years.", [_PSP],
                                  numeric=num("発症からの生存期間の中央値", 7, unit="年"))

CASES.update({"paper": PAPER, "disease": DISEASE, "term": TERM, "daily": DAILY, "drug": DRUG, "test": TEST})


# ---------------------------------------------------------------------------
# provisional type: an input no type fits (the classifier answers ``none``); the fit check
# proposes 「リハビリテーションの方法」 on the disease skeleton. The research material is
# the disease case's (same subject), so the provisional type's research (the base's) runs.
# ---------------------------------------------------------------------------

def provisional_proposal() -> dict:
    from harness import types as type_defs
    base = type_defs.load_type("disease")
    return {
        "slug": "rehabilitation-method", "name": "リハビリテーションの方法",
        "description": "疾患のリハビリテーションの内容・開始時期・効果を、日本のガイドラインを起点に整理する。",
        "base": "disease", "typical_inputs": ["進行性核上性麻痺のリハビリはいつから始めるか"],
        "keywords": ["リハビリ", "リハビリテーション"], "research_depth": "medium",
        "slots": [{"id": s["id"], "name": s["name"], "requirement": s["requirement"],
                   "condition": s.get("condition")} for s in base["slots"]],
        "modules": [{"id": "course", "use": "standard", "condition": None},
                    {"id": "tx_overview", "use": "standard", "condition": None},
                    {"id": "harm", "use": "conditional", "condition": "運動療法の有害事象の資料を取得できた場合"}],
    }


PROVISIONAL_ID = "prov_rehabilitation_method"
PROVISIONAL = copy.deepcopy(DISEASE)
PROVISIONAL.update(
    type=PROVISIONAL_ID, text="進行性核上性麻痺のリハビリはいつから始めるか",
    classify=dict(copy.deepcopy(DISEASE["classify"]), type="none", type_candidates=[],
                  title="進行性核上性麻痺のリハビリテーションはいつから始めるか", slug="psp-rehabilitation"),
    provisional={"existing_type": "disease", "sufficient": False,
                 "check": "疾患概念の型＋モジュールでは開始時期と方法の整理が足りない",
                 "proposal": provisional_proposal()})
# A second job that uses the same provisional type (the classifier now lists it).
PROVISIONAL_AGAIN = copy.deepcopy(PROVISIONAL)
PROVISIONAL_AGAIN.update(
    text="進行性核上性麻痺のリハビリの続け方",
    classify=dict(copy.deepcopy(PROVISIONAL["classify"]), type=PROVISIONAL_ID,
                  title="進行性核上性麻痺のリハビリテーションの続け方", slug="psp-rehabilitation-continued"))
del PROVISIONAL_AGAIN["provisional"]
