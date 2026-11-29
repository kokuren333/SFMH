"""Recorded (synthetic) material for the 6 M2 types: one representative query each (WP-M2-01).

Search hits, source bodies, bibliographic records, scripted model outputs and a
fake S4 that writes claims for whatever S3 collected. They exist only to drive
S1-S5 offline; they are not evidence and are never published.
"""

from __future__ import annotations

from harness import util
from harness.research import common
from harness.services import FetchResult

from . import helpers as h

BLOG = "https://ameblo.jp/someone/entry-99999.html"   # tier X in every case (never evidence)


def _blog(title="体験談ブログ"):
    return {"title": title, "url": BLOG, "snippet": "", "source_hint": "blog"}


def _ent(name_ja, name_en, etype, aliases=(), role=None):
    out = {"name_ja": name_ja, "name_en": name_en, "entity_type": etype,
           "aliases": [{"text": t, "alias_type": a} for t, a in aliases]}
    if role:
        out["role"] = role
    return out


def _classify(type_id, title, slug, subject, related=()):
    return {"type": type_id, "type_candidates": [{"type": type_id, "reason": "代表クエリ"}],
            "title": title, "slug": slug, "subject": subject, "related": list(related), "pico": None}


def _q(query, purpose="efficacy", counter=False):
    return {"query": query, "purpose": purpose, "counter": counter}


def _hit(title, url, hint, snippet=""):
    return {"title": title, "url": url, "snippet": snippet, "source_hint": hint}


# ---------------------------------------------------------------------------
# paper: 「PMID: 25476430」風（架空の論文。番号は試験用）
# ---------------------------------------------------------------------------
P_TEXT = "PMID: 25476430"
P_URL = "https://pubmed.ncbi.nlm.nih.gov/25476430/"
P_TITLE = "Early versus delayed rasagiline in Parkinson disease: a randomized delayed-start trial"
P_GL = "https://www.neurology-jp.org/guidelinem/parkinson_2018_rasagiline.html"
P_LABEL = "https://www.pmda.go.jp/PmdaSearch/iyakuDetail/1169020"
P_SAFETY = "https://www.pmda.go.jp/safety/info-services/drugs/calling-attention/revision/0101.html"
P_SR = "https://www.cochranelibrary.com/cdsr/doi/10.1002/14651858.CD000101/full"
P_SR_TITLE = "MAO-B inhibitors for early Parkinson's disease"
P_SUBJECT = "ラサギリン早期投与試験"
PAPER = {
    "text": P_TEXT,
    "classify": _classify("paper", "ラサギリン早期投与試験の結果と位置づけ", "rasagiline-delayed-start-trial",
                          _ent(P_SUBJECT, "rasagiline delayed-start trial", "trial"),
                          [_ent("ラサギリン", "rasagiline", "drug", role="primary")]),
    "plan": {"steps": [
        {"step": 3, "looking_for": "SR", "queries": [_q("rasagiline delayed-start systematic review")]},
        {"step": 0, "looking_for": "当該論文", "queries": [_q("PMID 25476430")]},
        {"step": 1, "looking_for": "日本のガイドライン", "queries": [_q("パーキンソン病診療ガイドライン ラサギリン")]},
    ], "notes": ""},
    "hits": {
        "PMID 25476430": [_hit(P_TITLE, P_URL, "rct", "PMID: 25476430"), _blog()],
        "パーキンソン病診療ガイドライン ラサギリン": [_hit("パーキンソン病診療ガイドライン2018 MAO-B 阻害薬", P_GL, "guideline")],
        f"{P_SUBJECT} 添付文書 重大な副作用": [_hit("アジレクト錠 添付文書", P_LABEL, "label")],
        f"{P_SUBJECT} PMDA 安全性情報": [_hit("使用上の注意の改訂 ラサギリン", P_SAFETY, "pmda_safety")],
        f"{P_SUBJECT} systematic review adverse events": [_hit(P_SR_TITLE, P_SR, "sr_ma")],
    },
    "texts": {
        P_URL: "[[page 1]]\nThe early-start group had a smaller change in UPDRS (difference -1.7 points).",
        P_GL: "パーキンソン病診療ガイドライン2018\nMAO-B 阻害薬の早期開始が進行を遅らせるという結論は得られていない。",
        P_LABEL: "【重大な副作用】起立性低血圧、幻覚\n【禁忌】ペチジン投与中の患者",
        P_SAFETY: "使用上の注意の改訂について ラサギリン 衝動制御障害を追記",
        P_SR: "[[page 3]]\nAdverse events did not differ between MAO-B inhibitors and placebo.",
    },
    "biblio": {"pmids": {"25476430": {"found": True, "title": P_TITLE, "year": "2014", "journal": "Trial J",
                                      "pmid": "25476430"}},
               "dois": {"10.1002/14651858.CD000101": {"found": True, "title": P_SR_TITLE, "year": "2021",
                                                      "journal": "Cochrane", "doi": "10.1002/14651858.CD000101"}}},
    "sufficiency": [{"items": [{"id": "PP2", "passed": True, "reason": "ガイドラインが当該試験の結論を扱っている"}]}] * 3,
    "claims": {
        P_URL: [("key_number", "早期開始群の UPDRS 変化は遅延開始群より小さかった。", "difference -1.7 points",
                 {"numeric": {"measure": "平均差", "value": -1.7, "unit": "点"}, "misread": h.MISREAD,
                  "decisive": True, "japan_applicability": {"value": "unverified", "basis_claim_ids": []},
                  "double_extraction": {"status": "agree", "second_value": None, "model": "fake2", "note": None}})],
        P_GL: [("recommendation", "日本のガイドラインは早期開始の進行抑制効果を結論づけていない。",
                "MAO-B 阻害薬の早期開始が進行を遅らせるという結論は得られていない。",
                {"jurisdiction": "JP", "recommendation": {"direction": "not_stated"}})],
        # D-92: the insert's claims are about the drug (as MC-16 reads them), both kinds.
        P_LABEL: [("harm", "ラサギリンの重大な副作用に起立性低血圧がある。", "【重大な副作用】起立性低血圧、幻覚",
                   {"jurisdiction": "JP", "severe": True, "_drug": "ラサギリン"}),
                  ("contraindication", "ラサギリンはペチジン投与中の患者に禁忌である。", "【禁忌】ペチジン投与中の患者",
                   {"jurisdiction": "JP", "_drug": "ラサギリン"})],
        P_SR: [("harm", "SR では有害事象はプラセボと差がなかった。",
                "Adverse events did not differ between MAO-B inhibitors and placebo.", {})],
    },
    "expect": {"order": [0, 1, 3], "items": ["PP1", "PP2"]},
}

# ---------------------------------------------------------------------------
# disease: 「進行性核上性麻痺」
# ---------------------------------------------------------------------------
D_SUBJECT = "進行性核上性麻痺"
D_GL = "https://www.neurology-jp.org/guidelinem/psp_2020.html"
D_GL_TITLE = "進行性核上性麻痺診療ガイドライン2020"
D_QA = "https://www.neurology-jp.org/guidelinem/psp_2020_qa.html"
D_NH = "https://pubmed.ncbi.nlm.nih.gov/44444444/"
D_NH_TITLE = "Natural history of progressive supranuclear palsy: a systematic review"
D_SAFETY = "https://www.pmda.go.jp/safety/info-services/drugs/calling-attention/revision/0202.html"
D_SR = "https://www.cochranelibrary.com/cdsr/doi/10.1002/14651858.CD000202/full"
D_SR_TITLE = "Treatments for progressive supranuclear palsy"
D_INSURANCE = "https://www.mhlw.go.jp/hoken/shisetsu-kijun-psp.html"
D_OFF_TOPIC_QUERY = "進行性核上性麻痺 施設基準 リハビリテーション 算定"
DISEASE = {
    "text": D_SUBJECT,
    "classify": _classify("disease", "進行性核上性麻痺とはどんな病気か", "progressive-supranuclear-palsy",
                          _ent(D_SUBJECT, "progressive supranuclear palsy", "disease", [("PSP", "abbr")])),
    "plan": {"steps": [
        {"step": 1, "looking_for": "日本のガイドライン", "queries": [_q("進行性核上性麻痺 診療ガイドライン")]},
        {"step": 2, "looking_for": "自然歴", "queries": [_q("progressive supranuclear palsy natural history")]},
        {"step": 3, "looking_for": "SR", "queries": [_q("progressive supranuclear palsy review"),
                                                    _q("progressive supranuclear palsy misdiagnosis", counter=True)]},
        {"step": 5, "looking_for": "添付文書", "queries": [_q("進行性核上性麻痺 治療薬 添付文書 重大な副作用", "harm"),
                                                         _q(D_OFF_TOPIC_QUERY)]},
    ], "notes": ""},
    "hits": {
        "進行性核上性麻痺 診療ガイドライン": [
            _hit(D_GL_TITLE, D_GL, "guideline"),
            _hit("進行性核上性麻痺 リハビリテーション 施設基準の届出", D_INSURANCE, "insurance"), _blog()],
        f"{D_GL_TITLE} {D_SUBJECT} Q&A": [_hit(f"{D_GL_TITLE} Q&A 2-1 画像検査の限界", D_QA, "guideline")],
        "progressive supranuclear palsy natural history": [_hit(D_NH_TITLE, D_NH, "sr_ma", "PMID: 44444444")],
        "進行性核上性麻痺 治療薬 添付文書 重大な副作用": [_hit("使用上の注意の改訂 レボドパ製剤", D_SAFETY, "pmda_safety")],
        f"{D_SUBJECT} treatment adverse events systematic review": [_hit(D_SR_TITLE, D_SR, "sr_ma")],
    },
    "texts": {
        D_GL: "進行性核上性麻痺診療ガイドライン2020\n進行性核上性麻痺は垂直性核上性眼球運動障害を特徴とする。\n有病率は人口10万人あたり18人と報告されている。",
        D_QA: "Q&A 2-1\nMRI の所見だけで診断を確定しない。",
        D_NH: "[[page 2]]\nMedian survival from onset was 7 years.",
        D_SAFETY: "使用上の注意の改訂について レボドパ製剤 悪性症候群",
        D_SR: "[[page 5]]\nAdverse events were reported more often with active treatment.",
    },
    "biblio": {"pmids": {"44444444": {"found": True, "title": D_NH_TITLE, "year": "2019", "journal": "Mov J",
                                      "pmid": "44444444"}},
               "dois": {"10.1002/14651858.CD000202": {"found": True, "title": D_SR_TITLE, "year": "2022",
                                                      "journal": "Cochrane", "doi": "10.1002/14651858.CD000202"}}},
    "sufficiency": [],
    "claims": {
        D_GL: [("definition", "進行性核上性麻痺は垂直性核上性眼球運動障害を特徴とする。",
                "進行性核上性麻痺は垂直性核上性眼球運動障害を特徴とする。", {"jurisdiction": "JP"}),
               ("epidemiology", "日本の有病率は人口10万人あたり18人と報告されている。",
                "有病率は人口10万人あたり18人と報告されている。", {"jurisdiction": "JP"})],
        D_QA: [("background", "MRI の所見だけで診断を確定しない。", "MRI の所見だけで診断を確定しない。",
                {"jurisdiction": "JP"})],
        D_NH: [("background", "発症からの生存期間の中央値は7年だった。", "Median survival from onset was 7 years.", {})],
        D_SAFETY: [("harm", "レボドパ製剤で悪性症候群が注意喚起されている。", "使用上の注意の改訂について レボドパ製剤 悪性症候群",
                    {"jurisdiction": "JP"})],
        D_SR: [("harm", "治療群で有害事象が多く報告された。",
                "Adverse events were reported more often with active treatment.", {})],
    },
    "expect": {"order": [1, 2, 3, 5], "items": ["DS1", "DS2", "DS9"]},   # THIN_FIX D-103: DS9 floor
}

# ---------------------------------------------------------------------------
# term: 「MSA とは」
# ---------------------------------------------------------------------------
T_SOC = "https://www.neurology-jp.org/public/disease/msa.html"
T_NANBYOU = "https://www.mhlw.go.jp/nanbyou/msa-17.html"
TERM = {
    "text": "MSA とは",
    "classify": _classify("term", "MSA（多系統萎縮症）とは", "msa-term",
                          _ent("多系統萎縮症", "multiple system atrophy", "disease", [("MSA", "abbr")])),
    "plan": {"steps": [
        {"step": 0, "looking_for": "定義の出典", "queries": [_q("多系統萎縮症 MSA 略語 定義")]},
        {"step": 1, "looking_for": "日本のガイドライン", "queries": [_q("多系統萎縮症 指定難病 定義")]},
    ], "notes": ""},
    "hits": {
        "多系統萎縮症 MSA 略語 定義": [_hit("多系統萎縮症（MSA）とは 用語の解説", T_SOC, "society_commentary"), _blog()],
        "多系統萎縮症 指定難病 定義": [_hit("多系統萎縮症（指定難病17）", T_NANBYOU, "guideline")],
    },
    "texts": {
        T_SOC: "多系統萎縮症（multiple system atrophy: MSA）は、小脳症状・パーキンソニズム・自律神経障害を示す神経変性疾患である。",
        T_NANBYOU: "多系統萎縮症 指定難病17\n小脳性運動失調、パーキンソニズム、自律神経障害を呈する。",
    },
    "biblio": {},
    "sufficiency": [],
    "claims": {
        T_SOC: [("definition", "MSA は多系統萎縮症の略で、小脳症状・パーキンソニズム・自律神経障害を示す神経変性疾患である。",
                 "多系統萎縮症（multiple system atrophy: MSA）は、小脳症状・パーキンソニズム・自律神経障害を示す神経変性疾患である。",
                 {"jurisdiction": "JP", "_aliases": [("MSA", "abbr"), ("multiple system atrophy", "en")]})],
    },
    # THIN_FIX (D-101〜D-103): term walks 0・1・3 (2 is the scale profile's original), with TM3/TM4/TM9
    # and the scale items (not applicable to MSA).
    "expect": {"order": [0, 1, 3], "items": ["TM1", "TM2", "TM3", "TM4", "SC1", "SC2", "SC3", "TM9"]},
}

# ---------------------------------------------------------------------------
# daily: 「パーキンソン病は遺伝しますか」
# ---------------------------------------------------------------------------
Y_SOC = "https://www.neurology-jp.org/public/qa/pd_heredity.html"
Y_REV = "https://pubmed.ncbi.nlm.nih.gov/55555555/"
Y_REV_TITLE = "Genetics of Parkinson disease: a review"
DAILY = {
    "text": "パーキンソン病は遺伝しますか",
    "classify": _classify("daily", "パーキンソン病は遺伝するのか", "pd-heredity",
                          _ent("パーキンソン病", "Parkinson's disease", "disease", [("PD", "abbr")]),
                          [_ent("遺伝性パーキンソン病", "familial Parkinson's disease", "disease", role="mention")]),
    "plan": {"steps": [
        {"step": 3, "looking_for": "海外のレビュー", "queries": [_q("Parkinson disease genetics review")]},
        {"step": 1, "looking_for": "日本の解説", "queries": [_q("パーキンソン病 遺伝 日本神経学会")]},
        {"step": 5, "looking_for": "添付文書", "queries": [_q("パーキンソン病 治療薬 添付文書", "harm")]},
    ], "notes": ""},
    "hits": {
        "パーキンソン病 遺伝 日本神経学会": [_hit("パーキンソン病は遺伝しますか 学会の解説", Y_SOC, "society_commentary"), _blog()],
        "Parkinson disease genetics review": [_hit(Y_REV_TITLE, Y_REV, "review", "PMID: 55555555")],
    },
    "texts": {
        Y_SOC: "パーキンソン病の多くは遺伝しない。遺伝性のものは全体の5〜10%とされる。",
        Y_REV: "[[page 1]]\nMonogenic forms account for a minority of cases.",
    },
    "biblio": {"pmids": {"55555555": {"found": True, "title": Y_REV_TITLE, "year": "2020", "journal": "Rev J",
                                      "pmid": "55555555"}}},
    "sufficiency": [],
    "claims": {
        Y_SOC: [("background", "パーキンソン病の多くは遺伝しない。", "パーキンソン病の多くは遺伝しない。",
                 {"jurisdiction": "JP"})],
        Y_REV: [("background", "単一遺伝子による型は一部にとどまる。", "Monogenic forms account for a minority of cases.", {})],
    },
    "expect": {"order": [1, 3], "items": ["DY1"]},
}

# ---------------------------------------------------------------------------
# drug: 「サフィナミド」
# ---------------------------------------------------------------------------
G_LABEL = "https://www.pmda.go.jp/PmdaSearch/iyakuDetail/1169030"
G_SAFETY = "https://www.pmda.go.jp/safety/info-services/drugs/calling-attention/revision/0303.html"
G_GL = "https://www.neurology-jp.org/guidelinem/parkinson_2018_safinamide.html"
G_SR = "https://www.cochranelibrary.com/cdsr/doi/10.1002/14651858.CD000303/full"
G_SR_TITLE = "Safinamide for Parkinson's disease"
DRUG = {
    "text": "サフィナミド",
    "classify": _classify("drug", "サフィナミドの承認と使い方", "safinamide",
                          _ent("サフィナミド", "safinamide", "drug", [("エクフィナ", "brand")]),
                          [_ent("パーキンソン病", "Parkinson's disease", "disease", role="primary")]),
    "plan": {"steps": [
        {"step": 1, "looking_for": "日本のガイドライン", "queries": [_q("パーキンソン病診療ガイドライン サフィナミド")]},
        {"step": 5, "looking_for": "添付文書", "queries": [_q("サフィナミド 添付文書", "harm")]},
        {"step": 3, "looking_for": "SR", "queries": [_q("safinamide systematic review"),
                                                    _q("safinamide negative trial", counter=True)]},
    ], "notes": ""},
    "hits": {
        "サフィナミド 添付文書": [_hit("エクフィナ錠 添付文書", G_LABEL, "label"), _blog()],
        "サフィナミド 添付文書 重大な副作用 禁忌": [_hit("エクフィナ錠 添付文書", G_LABEL, "label")],
        "サフィナミド PMDA 安全性情報": [_hit("使用上の注意の改訂 サフィナミド", G_SAFETY, "pmda_safety")],
        "パーキンソン病診療ガイドライン サフィナミド": [_hit("パーキンソン病診療ガイドライン2018 追補 サフィナミド", G_GL, "guideline")],
        "safinamide systematic review": [_hit(G_SR_TITLE, G_SR, "sr_ma")],
    },
    "texts": {
        G_LABEL: "【効能又は効果】パーキンソン病におけるウェアリングオフ現象の改善\n【用法及び用量】1日1回50mg\n【重大な副作用】幻覚\n【禁忌】重度の肝障害",
        G_SAFETY: "使用上の注意の改訂について サフィナミド 傾眠を追記",
        G_GL: "パーキンソン病診療ガイドライン2018 追補\nウェアリングオフにサフィナミドの追加を提案する。",
        G_SR: "[[page 4]]\nSafinamide increased ON time; dyskinesia was the most common adverse event.",
    },
    "biblio": {"dois": {"10.1002/14651858.CD000303": {"found": True, "title": G_SR_TITLE, "year": "2023",
                                                      "journal": "Cochrane", "doi": "10.1002/14651858.CD000303"}}},
    "sufficiency": [],
    "claims": {
        G_LABEL: [("regulatory_jp", "サフィナミドはウェアリングオフ現象の改善を効能として日本で承認されている。",
                   "【効能又は効果】パーキンソン病におけるウェアリングオフ現象の改善", {"jurisdiction": "JP"}),
                  ("dosage", "通常は1日1回50mgを投与する。", "【用法及び用量】1日1回50mg", {"jurisdiction": "JP"}),
                  ("harm", "重大な副作用に幻覚がある。", "【重大な副作用】幻覚", {"jurisdiction": "JP", "severe": True}),
                  ("contraindication", "重度の肝障害には禁忌である。", "【禁忌】重度の肝障害", {"jurisdiction": "JP"})],
        G_GL: [("recommendation", "日本のガイドラインはウェアリングオフにサフィナミドの追加を提案している。",
                "ウェアリングオフにサフィナミドの追加を提案する。", {"jurisdiction": "JP"})],
        G_SR: [("harm", "SR で最も多い有害事象はジスキネジアだった。",
                "Safinamide increased ON time; dyskinesia was the most common adverse event.", {})],
    },
    "expect": {"order": [5, 1, 3], "items": ["DR1", "DR2"]},
}

# ---------------------------------------------------------------------------
# test: 「DAT スキャン」
# ---------------------------------------------------------------------------
S_SUBJECT = "ドパミントランスポーターシンチグラフィ"
S_GL = "https://www.neurology-jp.org/guidelinem/parkinson_2018_dat.html"
S_SR = "https://pubmed.ncbi.nlm.nih.gov/66666666/"
S_SR_TITLE = "Diagnostic accuracy of dopamine transporter SPECT in parkinsonism: a meta-analysis"
S_LABEL = "https://www.pmda.go.jp/PmdaSearch/iyakuDetail/4300010"
S_SAFETY = "https://www.pmda.go.jp/safety/info-services/drugs/calling-attention/revision/0404.html"
TEST = {
    "text": "DAT スキャン",
    "classify": _classify("test", "DAT スキャンの性能と使いどころ", "dat-scan",
                          _ent(S_SUBJECT, "dopamine transporter scintigraphy", "test",
                               [("DAT スキャン", "ja"), ("DaTSCAN", "brand")]),
                          [_ent("イオフルパン", "ioflupane", "drug", role="primary"),
                           _ent("パーキンソン病", "Parkinson's disease", "disease", role="primary")]),
    "plan": {"steps": [
        {"step": 1, "looking_for": "日本のガイドライン", "queries": [_q(f"パーキンソン病診療ガイドライン {S_SUBJECT}")]},
        {"step": 2, "looking_for": "検査特性", "queries": [_q("DAT SPECT sensitivity specificity Parkinson")]},
        {"step": 3, "looking_for": "SR", "queries": [_q("dopamine transporter imaging diagnostic accuracy meta-analysis")]},
        {"step": 5, "looking_for": "添付文書", "queries": [_q("イオフルパン 添付文書 重大な副作用", "harm")]},
    ], "notes": ""},
    "hits": {
        f"パーキンソン病診療ガイドライン {S_SUBJECT}": [_hit("パーキンソン病診療ガイドライン2018 画像検査", S_GL, "guideline"), _blog()],
        "DAT SPECT sensitivity specificity Parkinson": [_hit(S_SR_TITLE, S_SR, "sr_ma", "PMID: 66666666")],
        "イオフルパン 添付文書 重大な副作用": [_hit("ダットスキャン静注 添付文書", S_LABEL, "label")],
        f"{S_SUBJECT} 添付文書 重大な副作用": [_hit("使用上の注意の改訂 イオフルパン", S_SAFETY, "pmda_safety")],
    },
    "texts": {
        S_GL: "パーキンソン病診療ガイドライン2018\nDAT シンチグラフィは変性疾患によるパーキンソニズムの補助診断に用いることを提案する。",
        S_SR: "[[page 3]]\nPooled sensitivity 0.94; false positives occurred in vascular parkinsonism.",
        S_LABEL: "【重大な副作用】ショック、アナフィラキシー\n【禁忌】本剤の成分に対し過敏症の既往歴のある患者",
        S_SAFETY: "使用上の注意の改訂について イオフルパン 過敏症",
    },
    "biblio": {"pmids": {"66666666": {"found": True, "title": S_SR_TITLE, "year": "2021", "journal": "Nucl J",
                                      "pmid": "66666666"}}},
    "sufficiency": [],
    "claims": {
        S_GL: [("recommendation", "日本のガイドラインは補助診断としての DAT シンチグラフィを提案している。",
                "DAT シンチグラフィは変性疾患によるパーキンソニズムの補助診断に用いることを提案する。",
                {"jurisdiction": "JP"})],
        S_SR: [("key_number", "統合感度は0.94だった。", "Pooled sensitivity 0.94",
                {"numeric": {"measure": "感度", "value": 0.94}, "misread": h.MISREAD, "decisive": True,
                 "japan_applicability": {"value": "unverified", "basis_claim_ids": []},
                 "double_extraction": {"status": "agree", "second_value": None, "model": "fake2", "note": None}}),
               ("harm", "血管性パーキンソニズムで偽陽性が生じた。",
                "false positives occurred in vascular parkinsonism.", {})],
        # D-92: the insert's claims are about the drug (as MC-16 reads them), both kinds.
        S_LABEL: [("harm", "重大な副作用にショックがある。", "【重大な副作用】ショック、アナフィラキシー",
                   {"jurisdiction": "JP", "severe": True, "_drug": "イオフルパン"}),
                  ("contraindication", "本剤の成分に対し過敏症の既往歴のある患者には禁忌である。",
                   "【禁忌】本剤の成分に対し過敏症の既往歴のある患者", {"jurisdiction": "JP", "_drug": "イオフルパン"})],
    },
    "expect": {"order": [1, 2, 3, 5], "items": ["TS1", "TS2", "TS3", "TS4", "SC1", "SC2", "TS9"]},  # THIN_FIX
}

CASES = {"paper": PAPER, "disease": DISEASE, "term": TERM, "daily": DAILY, "drug": DRUG, "test": TEST}


def fetch_results(case: dict) -> dict:
    return {url: FetchResult(url, True, 200, util.new_id("source_version", url, util.sha256_text(text)),
                             text, "text/html") for url, text in case["texts"].items()}


def services(data_dir, case: dict, *, now=h.data.NOW):
    runner = h.PromptRunner({"research_classify": [case["classify"]], "research_plan": [case["plan"]],
                             "research_sufficiency": list(case["sufficiency"]), "research_select": []})
    return h.make_services(data_dir, models=runner, hits=case["hits"], fetch=fetch_results(case),
                           biblio=case["biblio"], now=now)


def fake_s4(case: dict):
    """S4 stand-in: claims (and source-backed aliases) for the collected source versions."""

    def run(ctx):
        s1, s3 = ctx.outputs("S1"), ctx.outputs("S3")
        writer = common.diff_writer(ctx)
        subject = s1["subject_entity_id"]
        written = 0
        for c in s3["collected"]:
            for claim_type, text, snippet, extra in case["claims"].get(c["url"], []):
                extra = dict(extra)
                aliases = extra.pop("_aliases", [])
                drug = extra.pop("_drug", None)     # D-92: a label claim about S1's drug entity
                about = [{"entity_id": subject, "role": "subject"}]
                if drug:
                    about = [{"entity_id": e["entity_id"], "role": "intervention"} for e in s1["entities"]
                             if e.get("name_ja") == drug]
                if claim_type == "recommendation":
                    rec_field = dict({"target_entity_id": subject, "intervention_entity_id": subject,
                                      "direction": "conditional"}, **extra.get("recommendation", {}))
                    extra["recommendation"] = rec_field
                snp = h._snippet(writer, c["source_version_id"], snippet)
                rec = h.claim(ctx, claim_type, text, about, [snp], **extra)
                writer.add(rec)
                written += 1
                for alias, alias_type in aliases:
                    writer.add_aliases(subject, [alias], alias_type=alias_type, source_id=c["source_id"])
        return {"claims": written}

    return run
