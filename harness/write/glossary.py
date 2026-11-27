"""Glossary selection rules (R-7-3 / MC-13; owner feedback 2026-11-27, D-64).

The glossary holds only the technical terms specific to the article: terms a
medical-student-level reader needs to understand the conclusion, the numbers
and the harms (diseases, drugs, procedures, rating scales, criteria names and
abbreviations used in the article). General words (禁忌, 薬価, 標準維持量,
脱落・治療中止, 重要な基本的注意, PMDA ...) are never listed, and an article has
at most ``MAX_TERMS`` (15, owner decision) entries.

Both the writer (S7, mechanical curation after the model's draft) and the gate
(MC-13) use ``rank``, so what S7 keeps is exactly what MC-13 requires.

Priority (``Candidate.sort_key``, smaller first):

  tier 0  subject/primary entity of the article (disease, drug, procedure,
          test, criteria, trial, concept) that appears on the top page
  tier 1  term appearing in the core of the top page: the conclusion or
          key-number slots, or a block citing a conclusion / key_number /
          harm / contraindication claim
  tier 2  other term appearing on the top page
  tier 3  generic EBM / statistics vocabulary (RCT, CI, OR, メタ解析, 感度 ...):
          not article-specific, kept only when there is room
  tier 4  glossary entry whose term does not appear on the top page
  excluded: general words (``GENERAL_TERMS``)

Within a tier: terms the writer marked as technical terms (or main entities)
first, then more occurrences on the top page, then earlier first appearance,
then input order.

    rank(article_entities, body, ckg) -> [Candidate]   (deduplicated, general words removed)
    select(article_entities, body, ckg, *, allow_new=True, limit=MAX_TERMS) -> [Candidate]
    check(article, body, ckg) -> [detail str]           (MC-13 details; empty = pass)
    is_general(term) / is_generic(term) -> bool
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from harness import util

from . import draft as DR

MAX_TERMS = 15

# Words a medical-student-level reader needs no explanation for, or that are
# not technical terms at all (package-insert section names, administrative
# words). Listed in a glossary they are a defect (MC-13). Matching uses
# ``util.normalize_for_search`` on the whole term, its parts split at ・／、,
# and the term without a parenthetical.
GENERAL_TERMS = (
    # package insert / regulatory wording
    "禁忌", "原則禁忌", "併用禁忌", "併用注意", "警告", "重要な基本的注意", "慎重投与",
    "特定の背景を有する患者に関する注意", "使用上の注意", "効能・効果", "効能効果", "用法・用量",
    "用法用量", "用法", "用量", "標準維持量", "維持量", "初期量", "開始量", "最大量", "常用量",
    "添付文書", "電子添文", "PMDA", "医薬品医療機器総合機構", "承認", "保険適用", "保険収載",
    "薬価", "後発医薬品", "ジェネリック医薬品", "先発医薬品", "剤形", "錠剤",
    # trial / care wording without technical content
    "脱落", "治療中止", "脱落・治療中止", "中止", "投与", "服薬", "患者", "症状", "治療", "診断",
    "副作用", "有害事象", "有効性", "安全性", "付帯事項", "ガイドライン", "診療ガイドライン",
)

# Generic EBM / statistics vocabulary: not wrong to explain, but not specific
# to any article, so ranked below article-specific terms (tier 3).
GENERIC_TERMS = (
    "P値", "p値", "信頼区間", "95%信頼区間", "CI", "オッズ比", "OR", "相対リスク", "リスク比", "RR",
    "ハザード比", "HR", "平均差", "MD", "標準化平均差", "SMD", "平均加重差", "加重平均差", "WMD",
    "メタ解析", "メタアナリシス", "システマティックレビュー", "系統的レビュー", "SR", "RCT",
    "ランダム化比較試験", "無作為化比較試験", "GRADE", "エビデンスの質", "エビデンスの確実性",
    "エビデンスの強さ", "推奨の強さ", "推奨度", "CQ", "クリニカルクエスチョン", "感度", "特異度",
    "陽性的中率", "陰性的中率", "尤度比", "非劣性", "優越性", "同等限界", "有意差", "統計学的有意",
    "NNT", "治療必要数", "QOL", "生活の質", "ADL", "日常生活動作", "プラセボ", "二重盲検",
    "観察研究", "コホート研究", "症例対照研究", "追跡期間",
    # common clinical words a medical student knows without explanation
    "幻覚", "浮腫", "認知機能", "出血", "感染", "感染症", "発熱", "便秘", "悪心", "嘔吐", "吐き気",
    "眠気", "めまい", "頭痛", "不眠", "食欲不振", "体重減少", "転倒", "骨折", "抑うつ", "不安",
)

MAIN_ROLES = ("subject", "primary")
MAIN_ENTITY_TYPES = frozenset({"disease", "drug", "procedure", "test", "criteria", "trial", "concept"})
CORE_SLOTS = ("conclusion", "key_numbers")
CORE_CLAIM_TYPES = frozenset({"conclusion", "key_number", "harm", "contraindication"})
TEXT_SLOTS = tuple(s for s in DR.TOP_SLOTS if s not in ("glossary", "cards", "sources"))

_PAREN_RE = re.compile(r"[（(]([^（）()]*)[）)]")
_PART_SPLIT_RE = re.compile(r"[・･／/、，,]")
_N = util.normalize_for_search
_GENERAL = frozenset(_N(t) for t in GENERAL_TERMS)
_GENERIC = frozenset(_N(t) for t in GENERIC_TERMS)


def _nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").strip()


def forms(term: str) -> set[str]:
    """Normalised forms that identify a term: the whole term, the term without
    its parenthetical, and an abbreviation-like parenthetical (one with a Latin
    letter: 「オッズ比（OR）」-> {おっず比or, おっず比, or})."""
    raw = _nfkc(term)
    out = {_N(raw), _N(_PAREN_RE.sub("", raw))}
    for inner in _PAREN_RE.findall(raw):
        if re.search(r"[A-Za-z]", inner):
            out.add(_N(inner))
    return {f for f in out if len(f) >= 2}


def _in_list(term: str, normed: frozenset) -> bool:
    raw = _nfkc(term)
    base = _PAREN_RE.sub("", raw)
    if _N(raw) in normed or _N(base) in normed:
        return True
    parts = [_N(p) for p in _PART_SPLIT_RE.split(base) if _N(p)]
    return len(parts) > 1 and all(p in normed for p in parts)


def is_general(term: str) -> bool:
    """True for a general word that must not be in a glossary."""
    return _in_list(term, _GENERAL)


def is_generic(term: str) -> bool:
    """True for generic EBM / statistics vocabulary (ranked low, not excluded)."""
    if _in_list(term, _GENERIC):
        return True
    return any(f in _GENERIC for f in forms(term))


@dataclass
class Candidate:
    term: str
    forms: set[str]
    order: int
    entry: dict | None = None          # existing glossary item, if any
    sources: set[str] = field(default_factory=set)   # main / marked / glossary
    entity_type: str | None = None
    tier: int = 4
    count: int = 0
    first_pos: int = 1 << 30

    @property
    def marked(self) -> bool:
        return bool(self.sources & {"main", "marked"})

    @property
    def on_top(self) -> bool:
        return self.count > 0

    def sort_key(self) -> tuple:
        return (self.tier, 0 if self.marked else 1, -self.count, self.first_pos, self.order)


def _top_text(body: dict, ckg: Any) -> tuple[str, str]:
    """(haystack, core) normalised texts of the top page outside the glossary."""
    top = body.get("top") or {}
    every, core = [], []
    for slot in TEXT_SLOTS:
        for block in top.get(slot) or []:
            text = " ".join(DR.strip_refs(t) for t in DR.block_texts(block))
            every.append(text)
            ids = list(block.get("claim_ids") or []) + list(block.get("absolute_claim_ids") or [])
            if slot in CORE_SLOTS or any(
                    ((ckg.get("claim", cid) or {}).get("claim_type") in CORE_CLAIM_TYPES) for cid in ids):
                core.append(text)
    every.extend(v for v in (body.get("conclusion_caveats") or {}).values() if isinstance(v, str))
    return _N(" ".join(every)), _N(" ".join(core))


def _entity_terms(ent: dict) -> list[str]:
    terms = [ent.get("name_ja"), ent.get("name_en")] + [a.get("text") for a in ent.get("aliases", []) or []]
    return [t for t in terms if isinstance(t, str) and len(_N(t)) >= 2]


def rank(article_entities: list, body: dict, ckg: Any) -> list[Candidate]:
    """All glossary candidates of a draft, deduplicated, general words removed, best first.

    Candidates: the article's subject/primary entities and the writer-marked
    technical terms that appear on the top page, and every existing glossary
    entry. Terms sharing a form (「信頼区間（CI）」/「95%信頼区間（CI）」) are one
    candidate; the label of an existing glossary entry wins.
    """
    haystack, core = _top_text(body, ckg)
    top = body.get("top") or {}
    glossary = [g for g in top.get("glossary") or [] if isinstance(g, dict) and (g.get("term") or "").strip()]
    cands: list[Candidate] = []

    def find(fs: set[str]) -> Candidate | None:
        for c in cands:
            if c.forms & fs:
                return c
        return None

    def add(term: str, fs: set[str], source: str, entry: dict | None = None, etype: str | None = None):
        if not fs or is_general(term):
            return
        hit = find(fs)
        if hit is None:
            hit = Candidate(term=term, forms=set(fs), order=len(cands))
            cands.append(hit)
        else:
            hit.forms |= fs
            if hit.entry is None and entry is not None:
                hit.term = term
        hit.sources.add(source)
        if entry is not None and hit.entry is None:
            hit.entry = entry
        if etype and hit.entity_type is None:
            hit.entity_type = etype

    glossary_forms = [(g, forms(g["term"])) for g in glossary]
    for ref in article_entities or []:
        if ref.get("role") not in MAIN_ROLES:
            continue
        ent = ckg.get("entity", ref.get("entity_id")) or {}
        terms = _entity_terms(ent)
        norms = {_N(t) for t in terms}
        appearing = [t for t in terms if _N(t) in haystack]
        if not appearing:
            continue
        # An existing entry for the entity: one matching a name or a non-abbreviation
        # alias first, then one matching only an abbreviation (S4 abbreviations can be
        # shared with another entity, e.g. MDS the society and MDS criteria).
        strong = {_N(t) for t in [ent.get("name_ja"), ent.get("name_en")] if isinstance(t, str)}
        strong |= {_N(a.get("text") or "") for a in ent.get("aliases", []) or []
                   if a.get("alias_type") != "abbr"}
        match = next((g for g, fs in glossary_forms if fs & strong), None) or             next((g for g, fs in glossary_forms if fs & norms), None)
        label = match["term"].strip() if match else appearing[0]
        if is_general(label):
            continue
        add(label, norms | forms(label), "main", entry=match, etype=ent.get("entity_type"))
    for term in body.get("technical_terms") or []:
        if isinstance(term, str) and term.strip():
            fs = forms(term)
            if any(f in haystack for f in fs):
                add(term.strip(), fs, "marked")
    for g, fs in glossary_forms:
        add(g["term"].strip(), fs, "glossary", entry=g)

    def standalone(f: str, owner: Candidate, text: str) -> int:
        """Occurrences of a form not inside a longer form of another candidate
        (「ドパミン」 inside 「ドパミンアゴニスト」 does not count)."""
        n = text.count(f)
        if not n:
            return 0
        # Only main / writer-marked candidates shadow shorter forms: they do not
        # change when S7 drops entries, so the gate re-ranks the curated draft
        # exactly as S7 ranked it.
        for other in cands:
            if other is owner or not other.marked:
                continue
            for g in other.forms:
                if g != f and f in g and g not in owner.forms:
                    n -= text.count(g) * g.count(f)
        return max(n, 0)

    for c in cands:
        in_core = False
        for f in c.forms:
            n = standalone(f, c, haystack)
            if n:
                c.count = max(c.count, n)
                c.first_pos = min(c.first_pos, haystack.find(f))
                in_core = in_core or standalone(f, c, core) > 0
        if "main" in c.sources and (c.entity_type in MAIN_ENTITY_TYPES):
            c.tier = 0
        elif is_generic(c.term):
            c.tier = 3
        elif not c.on_top:
            c.tier = 4
        elif in_core:
            c.tier = 1
        else:
            c.tier = 2
    return sorted(cands, key=Candidate.sort_key)


def select(article_entities: list, body: dict, ckg: Any, *, allow_new: bool = True,
           limit: int = MAX_TERMS) -> list[Candidate]:
    """The glossary terms to keep, best first (at most ``limit``).

    ``allow_new=False`` (mechanical re-application to a published draft, no
    model call) keeps only candidates that already have a glossary entry.
    """
    ranked = rank(article_entities, body, ckg)
    if not allow_new:
        ranked = [c for c in ranked if c.entry is not None]
    return ranked[:limit]


def check(article: dict, body: dict, ckg: Any) -> list[str]:
    """MC-13 details: over the cap, a general word listed, or a top-ranked term missing.

    Required terms are the top ``MAX_TERMS`` of ``rank`` — the article's main
    entities and the writer-marked technical terms on the top page compete with
    the existing entries for the 15 places, so S7's curation (which keeps
    exactly that list) always passes, and a long draft is not stopped for the
    dozens of minor terms the pre-D-64 rule required.
    """
    glossary = [g for g in (body.get("top") or {}).get("glossary") or [] if isinstance(g, dict)]
    details = []
    if len(glossary) > MAX_TERMS:
        details.append(f"用語集が {len(glossary)} 語で上限 {MAX_TERMS} 語を超えている")
    for g in glossary:
        term = (g.get("term") or "").strip()
        if term and is_general(term):
            details.append(f"一般語「{term}」が用語集にある（記事特有の専門語に限る）")
    for c in rank(article.get("entities") or [], body, ckg)[:MAX_TERMS]:
        if c.entry is None:
            details.append(f"専門語「{c.term}」が用語集にない")
    return details


def apply(body: dict, selected: list[Candidate], new_entries: list[dict] | None = None) -> dict:
    """Replace the draft's glossary with the selected terms, in rank order.

    Existing entries are kept as they are (definition, reading, claim_ids);
    ``new_entries`` (model output ``{term, reading, definition}``) supply the
    definitions of selected terms that had none. A selected term without any
    definition is left out (MC-13 then reports it as missing).
    """
    fresh = []
    for e in new_entries or []:
        term, definition = (e.get("term") or "").strip(), (e.get("definition") or "").strip()
        if term and definition:
            item = {"term": term, "definition": definition}
            if (e.get("reading") or "").strip():
                item["reading"] = e["reading"].strip()
            fresh.append((forms(term), item))
    out, seen = [], set()
    for c in selected:
        entry = c.entry
        if entry is None:
            entry = next((item for fs, item in fresh if fs & c.forms), None)
        if entry is None or id(entry) in seen:
            continue
        seen.add(id(entry))
        out.append(entry)
    body.setdefault("top", {})["glossary"] = out
    return body
