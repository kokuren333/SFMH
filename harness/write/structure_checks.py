"""Structure checks of a draft and its rendered pages (MC-4..7, MC-13, MC-14 and helpers).

The gate (WP-M1-06) calls ``run_structure_checks`` and maps results to
CheckResult. Every check returns ``{"id", "passed", "details": [str]}``.

    run_structure_checks(article, draft, rendered, ckg_view, *, type_def=None,
                         required_claim_ids=None) -> list[dict]
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from harness import util

from . import disclosure as D
from . import draft as DR
from . import modules as M
from .render import omitted_slots

RECOMMENDATION_WORDS = ("推奨", "勧め", "すすめ", "薦め", "すべき", "するべき", "べきである", "第一選択",
                        "望ましい", "行うべき", "控えるべき", "避けるべき", "使用を勧", "を選ぶべき")


def _result(cid: str, details: list[str]) -> dict:
    return {"id": cid, "passed": not details, "details": details}


def _body(draft: dict) -> dict:
    return draft["body"] if isinstance(draft, dict) and draft.get("record_type") == "draft" else draft


def _pages(rendered: Any) -> dict[str, str]:
    if rendered is None:
        return {}
    return rendered.pages if hasattr(rendered, "pages") else dict(rendered.get("pages", {}))


def _where(page: str, slot: str, i: int) -> str:
    return f"{page}/{slot}[{i}]"


# ---------------------------------------------------------------------------
# Draft checks
# ---------------------------------------------------------------------------

def check_schema(body: dict) -> dict:
    return _result("draft_schema", [f"下書きのスキーマ違反: {e}" for e in DR.errors(body)])


def check_required_slots(article: dict, body: dict, type_def: dict | None) -> dict:
    """Required top slots are present and non-empty (REQ 7.2, R-7-5)."""
    rules = M.slot_rules(type_def)
    top = body.get("top") or {}
    details = []
    for slot in DR.TOP_SLOTS:
        if slot not in top:
            details.append(f"スロット {slot} がない")
            continue
        if rules.get(slot) != "required" or slot in DR.MACHINE_SLOTS or slot == "caveats":
            continue
        if not top.get(slot):
            details.append(f"必須スロット {slot}（{DR.SLOT_TITLES[slot]}）が空")
    if any(p != "top" for p in article.get("pages", [])) and "cards" not in top:
        details.append("詳細ページがあるのに cards スロットがない")
    if not article.get("citations"):
        details.append("出典リンク（citations）が空")
    return _result("slots_required", details)


def check_unsourced_claims(body: dict, ckg: Any) -> dict:
    """MC-4: claim blocks have claim IDs that exist; prose has no numbers or recommendations."""
    details = []
    for page, slot, i, block in DR.iter_blocks(body):
        where = _where(page, slot, i)
        kind = block.get("type")
        if kind == "claim":
            ids = block.get("claim_ids") or []
            if not ids:
                details.append(f"{where}: claim ID のない主張ブロック")
            for cid in ids:
                c = ckg.get("claim", cid)
                if c is None:
                    details.append(f"{where}: 存在しない claim {cid}")
                elif c.get("status", "active") != "active":
                    details.append(f"{where}: 有効でない claim {cid}（{c.get('status')}）")
        elif kind == "prose":
            text = block.get("text") or ""
            if DR.ANY_REF_RE.search(text):
                details.append(f"{where}: 説明ブロックに数値参照がある（数値は主張ブロックに書く）")
            nums = util.numbers_in(strip_edition_years(DR.strip_refs(text)))
            if nums:
                details.append(f"{where}: 説明ブロックに数値 {', '.join(nums)}")
            words = [w for w in RECOMMENDATION_WORDS if w in text]
            if words:
                details.append(f"{where}: 説明ブロックに推奨の語 {', '.join(words)}")
        elif kind == "figure":
            if not block.get("claim_ids"):
                details.append(f"{where}: 図ブロックに claim ID がない")
    for i, item in enumerate((body.get("top") or {}).get("glossary") or []):
        for cid in item.get("claim_ids") or []:
            if ckg.get("claim", cid) is None:
                details.append(f"top/glossary[{i}]: 存在しない claim {cid}")
    return _result("MC-4", details)


def _claim_values(claims: Iterable[dict], snippet_lookup=None) -> list[float]:
    vals: list[float] = []

    def add(v):
        try:
            vals.append(float(str(v).replace(",", "")))
        except (TypeError, ValueError):
            pass

    for c in claims:
        num = c.get("numeric") or {}
        for key in ("value", "ci_low", "ci_high", "ci_level"):
            add(num.get(key))
        if isinstance(num.get("ci_level"), (int, float)) and num["ci_level"] < 1:
            add(num["ci_level"] * 100)
        for arm in num.get("arms") or []:
            for key in ("events", "total", "rate"):
                add(arm.get(key))
        for token in util.numbers_in(c.get("text") or ""):
            add(token)
        # R-7-11 (D-49): a number may also be checked against the claim's evidence snippets.
        for sid in c.get("evidence") or []:
            snp = snippet_lookup(sid) if snippet_lookup else None
            for token in util.numbers_in((snp or {}).get("text") or ""):
                add(token)
        for token in util.numbers_in(num.get("follow_up") or ""):
            add(token)
    return vals


_EDITION_YEAR = re.compile(r"(?:19|20)\d{2}\s*年(?:度)?(?:改訂)?版")


def strip_edition_years(text: str) -> str:
    """Edition labels such as "2011年版" are bibliographic, not clinical numbers (PL-0 C, D-63)."""
    return _EDITION_YEAR.sub("", text)


def check_direct_numbers(body: dict, ckg: Any) -> dict:
    """R-7-11: numbers written directly (not as references) must match the cited claims."""
    details = []
    for page, slot, i, block in DR.iter_blocks(body):
        if block.get("type") not in ("claim", "table"):
            continue
        claims = [c for c in (ckg.get("claim", cid) for cid in block.get("claim_ids") or []) if c]
        allowed = _claim_values(claims, lambda sid: ckg.get("snippet", sid))
        for text in DR.block_texts(block):
            for token in util.numbers_in(strip_edition_years(DR.strip_refs(text))):
                try:
                    value = float(token)
                except ValueError:
                    continue
                if not any(value == a for a in allowed):
                    details.append(f"{_where(page, slot, i)}: 直接書かれた数値 {token} が claim の値と一致しない")
    return _result("R-7-11", details)


def check_num_refs(body: dict, ckg: Any) -> dict:
    """Every number reference resolves against its claim."""
    details = []
    for page, slot, i, block in DR.iter_blocks(body):
        for text in DR.block_texts(block):
            for cid, path in DR.num_refs(text):
                claim = ckg.get("claim", cid)
                if claim is None:
                    details.append(f"{_where(page, slot, i)}: 数値参照の claim {cid} がない")
                    continue
                if block.get("type") == "claim" and cid not in (block.get("claim_ids") or []):
                    details.append(f"{_where(page, slot, i)}: 数値参照の claim {cid} がブロックの claim_ids にない")
                try:
                    DR.resolve_path(claim, path)
                except DR.NumRefError as exc:
                    details.append(f"{_where(page, slot, i)}: {exc}")
    return _result("num_refs", details)


def check_top_complete(article: dict, body: dict, ckg: Any, required_claim_ids: Iterable[str] | None) -> dict:
    """MC-6: conclusion, decisive key numbers, contraindications, severe harms are used on the top page."""
    pool = list(required_claim_ids) if required_claim_ids is not None else \
        [u["claim_id"] for u in article.get("claim_usage", []) or []]
    on_top = set(DR.claim_ids_in(body, "top"))
    details = []
    for cid in dict.fromkeys(pool):
        c = ckg.get("claim", cid)
        if not c or c.get("status", "active") != "active":
            continue
        t = c.get("claim_type")
        needed = (t == "conclusion" or t == "contraindication"
                  or (t == "key_number" and c.get("decisive")) or (t == "harm" and c.get("severe")))
        if needed and cid not in on_top:
            details.append(f"記事トップにない必須 claim {cid}（{t}）")
    return _result("MC-6", details)


def check_key_numbers(body: dict, ckg: Any) -> dict:
    """R-7-7: relative measures need an absolute measure or 「絶対値は原典に記載なし」."""
    details = []
    for i, block in enumerate((body.get("top") or {}).get("key_numbers") or []):
        if block.get("type") != "claim":
            continue
        for cid in block.get("claim_ids") or []:
            c = ckg.get("claim", cid)
            if not c or c.get("claim_type") != "key_number" or not M.is_relative(c):
                continue
            if M.has_arm_absolute(c):
                continue
            absolute = [a for a in (ckg.get("claim", x) for x in block.get("absolute_claim_ids") or []) if a]
            if any(M.is_absolute(a) for a in absolute):
                continue
            if block.get("absolute_unavailable"):
                continue
            details.append(f"top/key_numbers[{i}]: {cid} は相対指標だけ（絶対指標か「原典に記載なし」が必要）")
    return _result("R-7-7", details)


# ---------------------------------------------------------------------------
# Page checks
# ---------------------------------------------------------------------------

_CITE_RE = re.compile(r'data-cite="([^"]*)"')
_REF_RE = re.compile(r'data-ref="(\d+)"')


def check_citations(article: dict, rendered: Any) -> dict:
    """MC-5: per page, every [n] has a list entry and every entry is cited (R-7-4)."""
    details = []
    known = {c["n"] for c in article.get("citations", []) or []}
    ns = [c["n"] for c in article.get("citations", []) or []]
    if len(ns) != len(set(ns)):
        details.append("citations に重複した番号がある")
    svs = [c["source_version_id"] for c in article.get("citations", []) or []]
    if len(svs) != len(set(svs)):
        details.append("citations に同じ出典版が複数の番号で載っている")
    pages = _pages(rendered)
    used_any: set = set()
    for path, html in sorted(pages.items()):
        cited = _CITE_RE.findall(html)
        if "?" in cited:
            details.append(f"{path}: citations にない出典版を引用している（[?]）")
        cited_n = {int(x) for x in cited if x.isdigit()}
        listed = {int(x) for x in _REF_RE.findall(html)}
        used_any |= cited_n
        for n in sorted(cited_n - listed):
            details.append(f"{path}: [{n}] が出典一覧にない")
        for n in sorted(listed - cited_n):
            details.append(f"{path}: 出典一覧の [{n}] が本文から参照されていない")
        for n in sorted(cited_n - known):
            details.append(f"{path}: [{n}] が記事の citations にない")
    if pages:
        for n in sorted(known - used_any):
            details.append(f"citations の [{n}] がどのページからも参照されていない")
    return _result("MC-5", details)


def check_min_caveats(article: dict, body: dict, rendered: Any, ckg: Any) -> dict:
    """MC-7: the 3 minimum caveats exist (draft and page); certainty shown equals the claims'."""
    details = []
    caveats = body.get("conclusion_caveats") or {}
    labels = {"population": "対象集団", "japan_status": "日本の承認状態", "version_year": "基づく版の年"}
    top_html = _pages(rendered).get("index.html", "")
    for key, label in labels.items():
        value = caveats.get(key)
        if not isinstance(value, str) or not value.strip():
            details.append(f"結論ボックスの最小留保「{label}」がない")
        elif rendered is not None and f'data-caveat="{key}"' not in top_html:
            details.append(f"記事トップに最小留保「{label}」が表示されていない")
    if rendered is not None:
        shown = dict(re.findall(r'data-certainty-claim="([^"]+)" data-certainty="([^"]*)"', top_html))
        conclusion_ids = [cid for b in (body.get("top") or {}).get("conclusion") or []
                          for cid in b.get("claim_ids") or []]
        for cid in dict.fromkeys(conclusion_ids):
            c = ckg.get("claim", cid)
            if not c or c.get("claim_type") != "conclusion":
                continue
            level = (c.get("certainty") or {}).get("level", "")
            if cid not in shown:
                details.append(f"結論 {cid} の確実性が表示されていない")
            elif shown[cid] != level:
                details.append(f"結論 {cid} の確実性表示 {shown[cid]} が claim の {level} と一致しない")
    return _result("MC-7", details)


def _entity_terms(ent: dict) -> list[str]:
    terms = [ent.get("name_ja"), ent.get("name_en")] + [a.get("text") for a in ent.get("aliases", []) or []]
    return [t for t in terms if isinstance(t, str) and len(util.normalize_for_search(t)) >= 2]


def check_glossary(article: dict, body: dict, ckg: Any) -> dict:
    """MC-13: technical terms appearing on the top page have glossary entries (R-7-3)."""
    top = body.get("top") or {}
    texts = []
    for slot in DR.TOP_SLOTS:
        if slot in ("glossary", "sources", "cards"):
            continue
        for block in top.get(slot) or []:
            texts.extend(DR.strip_refs(t) for t in DR.block_texts(block))
    texts.extend((body.get("conclusion_caveats") or {}).values())
    haystack = util.normalize_for_search(" ".join(t for t in texts if isinstance(t, str)))
    glossary = {util.normalize_for_search(g.get("term", "")) for g in top.get("glossary") or []}
    glossary.discard("")

    entity_ids: list[str] = []
    for ref in article.get("entities", []) or []:
        entity_ids.append(ref["entity_id"])
    for cid in DR.claim_ids_in(body, "top"):
        c = ckg.get("claim", cid) or {}
        entity_ids.extend(e["entity_id"] for e in c.get("entities", []) or [])
    details = []
    for eid in dict.fromkeys(entity_ids):
        ent = ckg.get("entity", eid)
        if not ent:
            continue
        terms = _entity_terms(ent)
        norms = {util.normalize_for_search(t) for t in terms}
        appearing = [t for t in terms if util.normalize_for_search(t) in haystack]
        if appearing and not (norms & glossary):
            details.append(f"専門語「{appearing[0]}」が用語集にない")
    for term in body.get("technical_terms") or []:
        norm = util.normalize_for_search(term)
        if norm and norm in haystack and norm not in glossary:
            details.append(f"専門語「{term}」が用語集にない")
    return _result("MC-13", sorted(set(details)))


def check_disclosure(article: dict, rendered: Any) -> dict:
    """MC-14: disclosure (a)-(e) in the article record and on the top page."""
    details = D.disclosure_errors(article.get("disclosure"))
    if rendered is not None:
        top_html = _pages(rendered).get("index.html", "")
        if 'data-panel="disclosure"' not in top_html:
            details.append("記事トップに開示パネルがない")
        for key in D.DISCLOSURE_KEYS:
            if f'data-disclosure="{key}"' not in top_html:
                details.append(f"記事トップに開示 ({key}) が表示されていない")
    return _result("MC-14", details)


def check_harm_caveat(article: dict, rendered: Any) -> dict:
    """R-6-13 (MC-8 helper): unmet H1-H3 -> 「害の情報は不足」 in the caveats."""
    unmet = D.harm_unmet(article.get("disclosure") or {})
    details = []
    if unmet and rendered is not None:
        html = _pages(rendered).get("index.html", "")
        if 'data-caveat="harm-insufficient"' not in html or "害の情報は不足" not in html:
            details.append("害の十分性が未達なのに留保に「害の情報は不足」がない")
    return _result("R-6-13", details)


def check_disagree(body: dict, rendered: Any, ckg: Any) -> dict:
    """D-10: a disagreeing double-extracted number is not shown; both values are in the caveats."""
    details = []
    pages = _pages(rendered)
    top = pages.get("index.html", "")
    for path, html in sorted(pages.items()):
        for cid, field, value in re.findall(
                r'class="num" data-claim-id="([^"]+)" data-field="([^"]+)" data-value="([^"]*)"', html):
            c = ckg.get("claim", cid)
            if c and D.is_disagree(c):
                details.append(f"{path}: 二重抽出が不一致の {cid} の数値が表示されている")
    for cid in DR.claim_ids_in(body, "top"):
        c = ckg.get("claim", cid)
        if c and D.is_disagree(c) and rendered is not None:
            if f'data-caveat="disagree" data-claim-id="{cid}"' not in top:
                details.append(f"二重抽出が不一致の {cid} が留保に出ていない")
    return _result("D-10", details)


def check_omitted_slots(article: dict, body: dict, rendered: Any, type_def: dict | None) -> dict:
    """D-37: empty optional slots have no heading and are listed in the disclosure panel."""
    details = []
    html = _pages(rendered).get("index.html", "")
    if rendered is None:
        return _result("D-37", details)
    for slot in omitted_slots(article, body, type_def):
        if f'data-slot="{slot}"' in html:
            details.append(f"空の任意スロット {slot} の見出しが出ている")
        if f'data-omitted-slot="{DR.SLOT_TITLES[slot]}"' not in html:
            details.append(f"省略したスロット {slot} が開示に出ていない")
    return _result("D-37", details)


def check_public(rendered: Any) -> dict:
    """R-14-6: no job IDs, internal paths or Discord identifiers in pages."""
    details = []
    pat = re.compile(r"(?i)job_[0-9a-f]{16}\b|discord|data[/\\](?:jobs|logs|secrets)[/\\]")
    for path, html in sorted(_pages(rendered).items()):
        if pat.search(html):
            details.append(f"{path}: 内部情報（ジョブ ID・内部パス・Discord）が含まれる")
    return _result("R-14-6", details)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run_structure_checks(article: dict, draft: dict, rendered: Any, ckg_view: Any, *,
                         type_def: dict | None = None,
                         required_claim_ids: Iterable[str] | None = None) -> list[dict]:
    body = _body(draft)
    return [
        check_schema(body),
        check_required_slots(article, body, type_def),
        check_unsourced_claims(body, ckg_view),
        check_direct_numbers(body, ckg_view),
        check_num_refs(body, ckg_view),
        check_citations(article, rendered),
        check_top_complete(article, body, ckg_view, required_claim_ids),
        check_min_caveats(article, body, rendered, ckg_view),
        check_key_numbers(body, ckg_view),
        check_glossary(article, body, ckg_view),
        check_disclosure(article, rendered),
        check_harm_caveat(article, rendered),
        check_disagree(body, rendered, ckg_view),
        check_omitted_slots(article, body, rendered, type_def),
        check_public(rendered),
    ]


def failed(results: list[dict]) -> list[dict]:
    return [r for r in results if not r["passed"]]
