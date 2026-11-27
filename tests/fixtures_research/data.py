"""Recorded (synthetic) search results, source bodies and bibliographic records.

Small offline stand-ins for what the searcher/fetcher/biblio would return.
They exist only to drive the research stages in tests; they are not evidence.
"""

from harness import util

NOW = "2026-11-27T12:00:00+09:00"

# ---------------------------------------------------------------------------
# cq: パーキンソン病の早期治療（題材の例。根拠には使わない）
# ---------------------------------------------------------------------------
CQ_TEXT = "早期パーキンソン病の運動症状に、レボドパはドパミンアゴニストより有効か"

CQ_CLASSIFY = {
    "type": "cq",
    "type_candidates": [{"type": "cq", "reason": "介入の比較を問う"}],
    "title": "早期パーキンソン病でレボドパはドパミンアゴニストより有効か",
    "slug": "early-pd-levodopa-vs-agonist",
    "subject": {"name_ja": "パーキンソン病", "name_en": "Parkinson's disease", "entity_type": "disease",
                "aliases": [{"text": "PD", "alias_type": "abbr"}]},
    "related": [{"name_ja": "運動合併症", "name_en": "motor complications", "entity_type": "concept",
                 "aliases": [], "role": "mention"}],
    "pico": {
        "population": {"name_ja": "早期パーキンソン病", "name_en": "early Parkinson's disease",
                       "entity_type": "disease", "aliases": []},
        "intervention": {"name_ja": "レボドパ", "name_en": "levodopa", "entity_type": "drug",
                         "aliases": [{"text": "L-dopa", "alias_type": "abbr"}]},
        "comparator": {"name_ja": "ドパミンアゴニスト", "name_en": "dopamine agonist", "entity_type": "drug",
                       "aliases": []},
        "outcome": {"name_ja": "運動症状", "name_en": "motor symptoms", "entity_type": "concept",
                    "aliases": []},
    },
}

Q1 = "パーキンソン病診療ガイドライン 2018 レボドパ 早期"
Q2 = "levodopa versus dopamine agonist early Parkinson randomized trial"
Q3 = "levodopa dopamine agonist systematic review Parkinson"
Q3C = "levodopa early Parkinson no benefit negative trial"
Q4 = "early Parkinson levodopa trial 2019-2026"
Q5A = "レボドパ 添付文書 重大な副作用"
Q5B = "レボドパ PMDA 安全性情報"

# Deliberately out of order + an unknown step: S2 must reorder and drop.
CQ_PLAN = {
    "steps": [
        {"step": 3, "looking_for": "SR", "queries": [
            {"query": Q3, "purpose": "efficacy", "counter": False},
            {"query": Q3C, "purpose": "efficacy", "counter": True}]},
        {"step": 1, "looking_for": "日本のガイドライン", "queries": [
            {"query": Q1, "purpose": "efficacy", "counter": False}]},
        {"step": 6, "looking_for": "ブログを片端から集める", "queries": [
            {"query": "パーキンソン 体験談 ブログ", "purpose": "efficacy", "counter": False}]},
        {"step": 5, "looking_for": "添付文書・PMDA", "queries": [
            {"query": Q5A, "purpose": "harm", "counter": False},
            {"query": Q5B, "purpose": "harm", "counter": False}]},
        {"step": 2, "looking_for": "根拠の RCT", "queries": [
            {"query": Q2, "purpose": "efficacy", "counter": False}]},
        {"step": 4, "looking_for": "新規試験", "queries": [
            {"query": Q4, "purpose": "efficacy", "counter": False}]},
    ],
    "notes": "",
}

U_JPGL = "https://www.neurology-jp.org/guidelinem/parkinson_2018.html"
U_JPGL_NEW = "https://www.neurology-jp.org/guidelinem/parkinson_2025_supplement.html"
U_BLOG = "https://ameblo.jp/someone/entry-12345.html"
U_RCT = "https://pubmed.ncbi.nlm.nih.gov/11111111/"
U_FAKE = "https://pubmed.ncbi.nlm.nih.gov/22222222/"
U_SR = "https://www.cochranelibrary.com/cdsr/doi/10.1002/14651858.CD000001/full"
U_LABEL = "https://www.pmda.go.jp/PmdaSearch/iyakuDetail/1169001"
U_SAFETY = "https://www.pmda.go.jp/safety/info-services/drugs/calling-attention/revision/0001.html"
U_NEWS = "https://news.example.com/levodopa-miracle"

T_RCT = "Levodopa versus dopamine agonist in early Parkinson disease: a randomized trial"
T_SR = "Levodopa versus dopamine agonists for early Parkinson's disease"

CQ_HITS = {
    Q1: [
        {"title": "パーキンソン病診療ガイドライン2018", "url": U_JPGL, "snippet": "日本神経学会 監修",
         "source_hint": "guideline"},
        {"title": "パーキンソン病 闘病ブログ レボドパ体験記", "url": U_BLOG, "snippet": "",
         "source_hint": "blog"},
        {"title": "パーキンソン病診療ガイドライン 2025 追補", "url": U_JPGL_NEW,
         "snippet": "2025年 追補版（会員限定）", "source_hint": "guideline"},
    ],
    Q2: [
        {"title": T_RCT, "url": U_RCT, "snippet": "PMID: 11111111", "source_hint": "rct"},
        {"title": "Fabricated levodopa megatrial in 90000 patients", "url": U_FAKE, "snippet": "",
         "source_hint": "rct"},
    ],
    Q3: [
        {"title": T_SR, "url": U_SR, "snippet": "Cochrane review", "source_hint": "sr_ma"},
        {"title": "Levodopa miracle cure, says news", "url": U_NEWS, "snippet": "", "source_hint": "news"},
    ],
    Q3C: [],
    Q4: [],
    Q5A: [{"title": "レボドパ製剤 添付文書", "url": U_LABEL, "snippet": "重大な副作用", "source_hint": "label"}],
    Q5B: [{"title": "使用上の注意の改訂 レボドパ", "url": U_SAFETY, "snippet": "", "source_hint": "pmda_safety"}],
}

TEXTS = {
    U_JPGL: "パーキンソン病診療ガイドライン2018\n[[page 12]]\n早期パーキンソン病の治療はレボドパで開始することを提案する。",
    U_RCT: "[[page 1]]\nAt 3 years, motor scores improved more with levodopa (mean difference 2.1, 95% CI 1.0 to 3.2).",
    U_SR: "[[page 4]]\nLevodopa was associated with greater improvement in motor scores than dopamine agonists.",
    U_LABEL: "【重大な副作用】悪性症候群、幻覚、突発的睡眠\n【禁忌】閉塞隅角緑内障",
    U_SAFETY: "使用上の注意の改訂について レボドパ製剤 衝動制御障害を追記",
}


def fetch_results():
    from harness.services import FetchResult
    out = {}
    for url, text in TEXTS.items():
        sv = util.new_id("source_version", url, util.sha256_text(text))
        out[url] = FetchResult(url, True, 200, sv, text, "text/html")
    out[U_JPGL_NEW] = FetchResult(U_JPGL_NEW, False, 403, None, reason="member_only")
    return out


BIBLIO_PMIDS = {
    "11111111": {"found": True, "title": T_RCT, "year": "2014", "journal": "Lancet", "pmid": "11111111"},
    "22222222": {"found": True, "title": "Dietary sodium and gastric cancer: a cohort study", "year": "2001",
                 "journal": "Other", "pmid": "22222222"},
}
BIBLIO_DOIS = {
    "10.1002/14651858.CD000001": {"found": True, "title": T_SR, "year": "2020", "journal": "Cochrane",
                                   "doi": "10.1002/14651858.CD000001"},
}

# ---------------------------------------------------------------------------
# criteria: PD の MDS 臨床診断基準（data/pilot の題材。根拠には使わない）
# ---------------------------------------------------------------------------
CR_TEXT = "パーキンソン病のMDS臨床診断基準について、除外基準を中心に知りたい"
CR_CLASSIFY = {
    "type": "criteria",
    "type_candidates": [{"type": "criteria", "reason": "診断基準"}],
    "title": "パーキンソン病の MDS 臨床診断基準",
    "slug": "parkinson-mds-criteria",
    "subject": {"name_ja": "MDS臨床診断基準（パーキンソン病）", "name_en": "MDS clinical diagnostic criteria for PD",
                "entity_type": "criteria", "aliases": [{"text": "MDS-PD criteria", "alias_type": "abbr"}]},
    "related": [{"name_ja": "パーキンソン病", "name_en": "Parkinson's disease", "entity_type": "disease",
                 "aliases": [], "role": "primary"}],
    "pico": None,
}
C1Q = "パーキンソン病 指定難病 診断基準"
C2Q = "MDS clinical diagnostic criteria Parkinson's disease"
C3Q = "Parkinson disease diagnostic criteria guideline international"
C4Q = "MDS criteria validation sensitivity specificity"
CR_PLAN = {"steps": [
    {"step": 1, "looking_for": "指定難病", "queries": [{"query": C1Q, "purpose": "efficacy", "counter": False}]},
    {"step": 2, "looking_for": "原典", "queries": [{"query": C2Q, "purpose": "efficacy", "counter": False}]},
    {"step": 3, "looking_for": "国際", "queries": [{"query": C3Q, "purpose": "harm", "counter": False}]},
    {"step": 4, "looking_for": "検証", "queries": [{"query": C4Q, "purpose": "efficacy", "counter": True}]},
], "notes": ""}
U_MHLW = "https://www.mhlw.go.jp/nanbyou/parkinson-6.html"
U_MDS = "https://pubmed.ncbi.nlm.nih.gov/33333333/"
T_MDS = "MDS clinical diagnostic criteria for Parkinson's disease"
CR_HITS = {
    C1Q: [{"title": "パーキンソン病（指定難病6）診断基準", "url": U_MHLW, "snippet": "", "source_hint": "guideline"}],
    C2Q: [{"title": T_MDS, "url": U_MDS, "snippet": "", "source_hint": "guideline"}],
    C3Q: [], C4Q: [],
}
CR_TEXTS = {
    U_MHLW: "パーキンソン病 診断基準\n1. パーキンソニズムがある。\n2. 脳CT又はMRIで原因となる明らかな異常を認めない。",
    U_MDS: "[[page 3]]\nTable 1\nAbsolute exclusion criteria: Unequivocal cerebellar abnormalities\n"
           "Absolute exclusion criteria: Downward vertical supranuclear gaze palsy",
}
CR_BIBLIO = {"33333333": {"found": True, "title": T_MDS, "year": "2015", "journal": "Mov Disord",
                          "pmid": "33333333"}}


def cr_fetch_results():
    from harness.services import FetchResult
    return {url: FetchResult(url, True, 200, util.new_id("source_version", url, util.sha256_text(text)),
                             text, "text/html") for url, text in CR_TEXTS.items()}
