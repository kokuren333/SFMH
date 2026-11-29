"""Synthetic CKG world for the M2 modules (WP-M2-02): one claim set per module input definition.

Disease article (Parkinson-like, synthetic): differential diseases, epidemiology, treatments,
label dosage, certainty with reasons, a limitation, mechanism steps, course points and years.
No network, no model.
"""

from __future__ import annotations

from pathlib import Path

from tests.fixtures_write import world as W

SLUG = "pd-disease-m2"
TYPE_ID = "disease_m2"
MISREAD = dict(W.MISREAD)


def m2_world(tmp: Path) -> W.World:
    w = W.World(tmp)
    w.source("gl", "パーキンソン病診療ガイドライン", year="2018")
    w.source("label", "レボドパ製剤 添付文書", stype="label", year="2023")
    w.source("rct", "合成の主要試験", jur="INTL", stype="rct", year="2013")
    w.source("review", "合成の総説", jur="INTL", stype="review", year="2020")
    snippets = [
        ("c1", "gl", "パーキンソン病は運動症状を中核とする。"),
        ("x1", "review", "PSP shows early vertical supranuclear gaze palsy."),
        ("x2", "review", "PSP shows early falls."),
        ("x3", "review", "MSA shows prominent autonomic failure."),
        ("e1", "gl", "有病率は人口10万人あたり150人。"),
        ("e2", "gl", "発症年齢は65歳前後が多い。"),
        ("t1", "gl", "レボドパを推奨する。"),
        ("t2", "review", "Levodopa improves motor symptoms."),
        ("t3", "gl", "DBS は運動合併症に用いる。"),
        ("d1", "label", "通常1日300mgを経口投与する。"),
        ("d2", "label", "閉塞隅角緑内障の患者には投与しない。"),
        ("d3", "label", "MAO阻害薬との併用で血圧上昇。"),
        ("k1", "rct", "RR 0.70 (95% CI 0.55-0.89)"),
        ("q1", "gl", "生活の質の改善の確実性は低い。"),
        ("l1", "rct", "追跡期間が短い。"),
        ("m1", "review", "Nigral dopaminergic loss reduces striatal dopamine."),
        ("m2", "review", "Striatal dopamine deficiency causes motor symptoms."),
        ("m3", "review", "Levodopa is converted to dopamine."),
        ("p1", "review", "Motor complications appear about 5 years after onset."),
        ("p2", "review", "Falls become common about 10 years after onset."),
        ("p3", "review", "Hoehn and Yahr stage 3 marks postural instability."),
        ("y1", "gl", "2011年にガイドラインが改訂された。"),
        ("y2", "rct", "The trial was reported in 2013."),
    ]
    for key, sv, text in snippets:
        w.snippet(key, sv, text)
    w.entity("pd", "パーキンソン病", "Parkinson disease", aliases=[("PD", "abbr")])
    w.entity("psp", "進行性核上性麻痺", "progressive supranuclear palsy", aliases=[("PSP", "abbr")])
    w.entity("msa", "多系統萎縮症", "multiple system atrophy", aliases=[("MSA", "abbr")])
    w.entity("levodopa", "レボドパ", "levodopa", etype="drug")
    w.entity("maoi", "MAO 阻害薬", "MAO inhibitor", etype="drug")
    w.entity("dbs", "脳深部刺激療法", "deep brain stimulation", etype="procedure")
    w.entity("nigra", "黒質ドパミン神経の変性", "nigral degeneration", etype="concept")
    w.entity("dopamine", "線条体のドパミン低下", "striatal dopamine deficiency", etype="concept")
    w.entity("motor", "運動症状", "motor symptoms", etype="concept")
    w.entity("qol", "生活の質", "quality of life", etype="concept")
    w.entity("gl", "パーキンソン病診療ガイドライン", "PD guideline", etype="guideline")
    w.entity("trial", "合成の主要試験", "SYNTH trial", etype="trial")

    w.claim("concl", "conclusion", ["c1"], [("pd", "subject")], text="パーキンソン病は運動症状を中核とする病気である。")
    # ddx: comparator-role diseases and the clues that tell them apart
    w.claim("ddx_psp1", "background", ["x1"], [("pd", "subject"), ("psp", "comparator")], jurisdiction="INTL",
            text="進行性核上性麻痺では早い時期から上下方向の眼の動きが悪くなる。")
    w.claim("ddx_psp2", "background", ["x2"], [("pd", "subject"), ("psp", "comparator")], jurisdiction="INTL",
            text="進行性核上性麻痺では早い時期から転びやすい。")
    w.claim("ddx_msa", "background", ["x3"], [("pd", "subject"), ("msa", "comparator")], jurisdiction="INTL",
            text="多系統萎縮症では自律神経の障害が目立つ。")
    # epi
    w.claim("epi_prev", "epidemiology", ["e1"], [("pd", "subject")], text="日本の有病率の推計がある。",
            numeric={"measure": "有病率", "value": 150, "unit": "人/人口10万人", "population": "日本の人口"})
    w.claim("epi_age", "epidemiology", ["e2"], [("pd", "subject")], text="発症は高齢で多い。",
            numeric={"measure": "発症年齢", "value": 65, "unit": "歳"})
    # tx_overview (intervention-role drug / procedure), JP and INTL apart
    w.claim("tx_rec", "recommendation", ["t1"], [("pd", "subject"), ("levodopa", "intervention")],
            text="日本のガイドラインはレボドパを推奨する。",
            recommendation={"target_entity_id": w.r["ent_pd"]["id"], "intervention_entity_id": w.r["ent_levodopa"]["id"],
                            "direction": "recommend", "strength": "強い", "issuer": "日本の学会"})
    w.claim("tx_intl", "background", ["t2"], [("pd", "population"), ("levodopa", "intervention")], jurisdiction="INTL",
            text="レボドパは運動症状を改善する。")
    w.claim("tx_dbs", "background", ["t3"], [("pd", "population"), ("dbs", "intervention")],
            text="脳深部刺激療法は運動合併症のある人に用いられる。")
    # dose (label)
    w.claim("dose_daily", "dosage", ["d1"], [("levodopa", "subject")], text="添付文書の通常の1日量が定められている。",
            numeric={"measure": "1日量", "value": 300, "unit": "mg"})
    w.claim("dose_contra", "contraindication", ["d2"], [("levodopa", "subject")], text="閉塞隅角緑内障の人には使わない。")
    w.claim("dose_inter", "harm", ["d3"], [("levodopa", "subject"), ("maoi", "mention")],
            text="MAO 阻害薬との併用で血圧が上がることがある。")
    # certainty (outcome x level, reason) and appraisal (key number + limitation)
    w.claim("cert_motor", "key_number", ["k1"], [("pd", "population"), ("levodopa", "intervention"), ("motor", "outcome")],
            jurisdiction="INTL", text="運動症状の悪化が減った。",
            certainty={"level": "moderate", "origin": "sr", "note": "非直接性のため 1 段階下げた"},
            numeric={"measure": "RR", "value": 0.7, "ci_low": 0.55, "ci_high": 0.89, "ci_level": 95, "unit": None},
            misread=dict(MISREAD, analysis_set="ITT", subgroup="65歳以上"),
            japan_applicability={"value": "unverified", "basis_claim_ids": []})
    w.claim("cert_qol", "conclusion", ["q1"], [("pd", "population"), ("qol", "outcome")],
            text="生活の質が良くなるかは確かでない。", certainty={"level": "low", "origin": "guideline", "note": None})
    w.claim("limit", "uncertainty", ["l1"], [("pd", "subject")], text="試験の追跡期間は短い。",
            relations=[{"type": "qualifies", "claim_id": w.cid("cert_motor")}])
    # mechanism (subject/intervention -> outcome)
    w.claim("mech1", "mechanism", ["m1"], [("nigra", "subject"), ("dopamine", "outcome")], jurisdiction="INTL",
            text="黒質のドパミン神経が減ると線条体のドパミンが減る。")
    w.claim("mech2", "mechanism", ["m2"], [("dopamine", "subject"), ("motor", "outcome")], jurisdiction="INTL",
            text="線条体のドパミンが減ると運動症状が出る。")
    w.claim("mech3", "mechanism", ["m3"], [("levodopa", "intervention"), ("dopamine", "outcome")], jurisdiction="INTL",
            text="レボドパは脳内でドパミンに変わり、不足を補う。")
    # course (time / stage numbers; different units stay in different lanes)
    w.claim("course5", "background", ["p1"], [("pd", "subject")], jurisdiction="INTL",
            text="運動合併症が現れることがある。", numeric={"measure": "発症からの期間", "value": 5, "unit": "年"})
    w.claim("course10", "background", ["p2"], [("pd", "subject")], jurisdiction="INTL",
            text="転倒が多くなる。", numeric={"measure": "発症からの期間", "value": 10, "unit": "年"})
    w.claim("course_hy", "background", ["p3"], [("pd", "subject")], jurisdiction="INTL",
            text="姿勢の不安定さが加わる。", numeric={"measure": "病期", "value": 3, "unit": "Hoehn-Yahr 重症度"})
    # evidence_timeline (years in the claim payload)
    w.claim("year_gl", "background", ["y1"], [("gl", "subject")], text="日本のガイドラインが改訂された。",
            numeric={"measure": "年", "value": 2011, "unit": None})
    w.claim("year_trial", "background", ["y2"], [("trial", "subject")], jurisdiction="INTL",
            text="主要試験の結果が報告された。", numeric={"measure": "年", "value": 2013, "unit": None})
    return w


def m2_body(w: W.World) -> dict:
    c = w.cid
    return {
        "format": 1, "article_type": TYPE_ID,
        "top": {
            "conclusion": [{"type": "claim", "text": "パーキンソン病は運動症状を中核とする病気です。", "claim_ids": [c("concl")]}],
            "glossary": [{"term": "パーキンソン病", "definition": "運動症状を中核とする神経の病気。",
                          "claim_ids": [c("concl")]}],
            "summary": [{"type": "claim", "text": "進行性核上性麻痺や多系統萎縮症と見分けます。",
                         "claim_ids": [c("ddx_psp1"), c("ddx_msa")]},
                        {"type": "claim", "text": "レボドパには使えない病気があります。", "claim_ids": [c("dose_contra")]}],
            "key_numbers": [],
            "japan_box": [{"type": "claim", "text": "日本のガイドラインはレボドパを勧めています。", "claim_ids": [c("tx_rec")]}],
            "caveats": [{"type": "claim", "text": "試験の追跡期間は短いです。", "claim_ids": [c("limit")]},
                        {"type": "claim", "text": "生活の質が良くなるかは確かではありません。", "claim_ids": [c("cert_qol")]}],
            "cards": [], "sources": [],
        },
        "modules": {},
        "technical_terms": [],
    }


def m2_s5() -> dict:
    return {"efficacy": {"E1": {"passed": True}}, "harm": "not_applicable", "counter": {"searched": False}}


def build(tmp: Path, world: W.World | None = None):
    w = world or m2_world(tmp)
    art, body = W.build_article(w, m2_body(w), type_id=TYPE_ID, slug=SLUG, title="パーキンソン病とは",
                                subject="pd", s5=m2_s5())
    return w, art, body
