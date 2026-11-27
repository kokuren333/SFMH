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
from . import glossary as G
from . import modules as M
from . import numbers as NP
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


def check_glossary(article: dict, body: dict, ckg: Any) -> dict:
    """MC-13 (R-7-3, D-64): the glossary holds the article-specific technical terms.

    Fails when the glossary exceeds ``glossary.MAX_TERMS`` (15) entries, lists a
    general word (``glossary.GENERAL_TERMS``), or lacks one of the top-ranked
    terms (main entities / writer-marked technical terms on the top page that
    rank within the 15). See ``harness.write.glossary`` for the priority.
    """
    return _result("MC-13", sorted(set(G.check(article, body, ckg))))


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


# ---------------------------------------------------------------------------
# D-67: strict presentation of numbers (NP-1), participant flow (NP-2 / NP-3)
# ---------------------------------------------------------------------------

_IDENT_BEFORE = re.compile(r"[A-Za-z\u30a0-\u30ff\u3400-\u9fff第]")
_SENTENCE_BREAK = re.compile(r"[。！？!?\n]")
_SAME_QUANTITY = ({"numeric.value", "numeric.ci"}, {"numeric.value", "numeric.ci_low"},
                  {"numeric.value", "numeric.ci_high"}, {"numeric.ci_low", "numeric.ci_high"})


def _same_quantity(a: dict, b: dict) -> bool:
    """Value and its CI, or the events/total of one arm, of one claim."""
    if not a["cid"] or a["cid"] != b["cid"]:
        return False
    fa, fb = a["path"], b["path"]
    if {fa, fb} in _SAME_QUANTITY:
        return True
    m1, m2 = re.match(r"numeric\.arms\.(\d+)\.", fa), re.match(r"numeric\.arms\.(\d+)\.", fb)
    return bool(m1 and m2 and m1.group(1) == m2.group(1))


def _units(text: str, ckg: Any) -> list[list]:
    """Sentences of a text as token lists: ``("t", text)`` and ``("n", occurrence)``.

    Occurrences are the number references (a composite text value gives one
    occurrence per number, joined by its own text) and the numbers written
    directly, except numbers qualifying time ("追跡3年で") and edition years.
    """
    tokens: list[tuple[str, Any]] = []

    def plain(piece: str) -> None:
        t = NP._mask(NP._nfkc(strip_edition_years(piece)))
        pos = 0
        for m in NP._NUM_RE.finditer(t):
            if NP._TIME_AFTER.match(t[m.end():]):
                continue
            # An identifier written directly ("加算1・2", "第2", "Stage3"): attached to a word, no unit after.
            ident = m.start() > 0 and bool(_IDENT_BEFORE.match(t[m.start() - 1])) \
                and not NP._UNIT_RE.match(t[m.end():])
            tokens.append(("t", t[pos:m.start()]))
            tokens.append(("n", {"cid": None, "path": "", "num": m.group(0), "composite": None, "ident": ident}))
            pos = m.end()
        tokens.append(("t", t[pos:]))

    pos = 0
    for m in DR.NUM_REF_RE.finditer(text or ""):
        plain(text[pos:m.start()])
        cid, path = m.group(1), m.group(2)
        claim = ckg.get("claim", cid) if ckg is not None else None
        try:
            value, shown = DR.resolve_path(claim, path) if claim else (None, "")
        except DR.NumRefError:
            value, shown = None, ""
        composite = shown if isinstance(value, str) and NP.is_composite_unlabeled(value) else None
        nums, joins = NP.numbers_with_joiners(shown) if isinstance(value, str) else ([shown], [])
        nums = nums or [shown]
        for k, num in enumerate(nums):
            if k:
                tokens.append(("t", joins[k - 1]))
            tokens.append(("n", {"cid": cid, "path": path, "num": num, "composite": composite,
                                 "internal": k > 0}))
        pos = m.end()
    plain(text[pos:])
    sentences: list[list] = [[]]
    for kind, item in tokens:
        if kind == "t":
            pieces = _SENTENCE_BREAK.split(item)
            for k, piece in enumerate(pieces):
                if k:
                    sentences.append([])
                sentences[-1].append(("t", piece))
        else:
            sentences[-1].append(("n", item))
    return sentences


def presentation_problems(text: str, ckg: Any) -> list[str]:
    """NP-1 problems of one text unit (sentence-level, deterministic)."""
    problems: list[str] = []
    for sentence in _units(text, ckg):
        prev, joiner = None, ""
        for k, (kind, item) in enumerate(sentence):
            if kind == "t":
                joiner += item
                continue
            enumeration = (prev is not None and prev.get("ident") and not item["cid"]
                           and joiner.strip() in ("・", "、", "，", ",") and not NP._UNIT_RE.match(joiner))
            if enumeration:
                item = dict(item, ident=True)
            # "54人（45%）": a count and its percentage are one quantity (the n (%) form).
            after = "".join(p for kd, p in sentence[k + 1:k + 2] if kd == "t")
            n_pct = prev is not None and NP.count_with_percent(joiner, after)
            if prev is not None and not enumeration and not n_pct and not _same_quantity(prev, item) \
                    and not NP.pair_exempt(joiner) and not NP.has_label(joiner):
                if item.get("internal") and item.get("composite"):
                    problems.append(f"claim {item['cid']} の値「{item['composite']}」は複数の量を 1 つの値に"
                                    f"ラベルなしで混在（numeric.value_part.<i> か quantities で量ごとにラベルを付ける）")
                else:
                    problems.append(f"1 文に複数の量がラベルなしで並ぶ（「{prev['num']}{joiner.strip()}{item['num']}」。"
                                    f"量ごとにラベルを付ける: 例「RCT 154件、参加者合計 7837人」）")
            prev, joiner = item, ""
    return list(dict.fromkeys(problems))


def _converted_refs(text: str, ckg: Any) -> list[str]:
    """References to a converted value without the source wording in the same text."""
    out = []
    refs = DR.num_refs(text)
    for cid, path in refs:
        if path != "numeric.value":
            continue
        claim = ckg.get("claim", cid) if ckg is not None else None
        expr = ((claim or {}).get("numeric") or {}).get("source_expression")
        if expr and (cid, "numeric.source_expression") not in refs:
            out.append(f"claim {cid} の値は原文の表記「{expr}」からの換算。原文の表記 "
                       f"{{{{num:{cid}:numeric.source_expression}}}} を併記する（換算だけを書かない）")
    return out


def check_number_presentation(body: dict, ckg: Any) -> dict:
    """NP-1 (D-67): each number of a sentence is labelled with its own quantity.

    Fails on (a) two numbers of different quantities in one sentence joined only
    by a unit, punctuation or particles ("154研究、7837人のRCT"), (b) a reference
    to a composite text value mixing quantities without labels, (c) a converted
    value written without the source wording, (d) a key number whose value mixes
    quantities that neither ``quantities`` nor ``measure`` can label. Table cells
    are separate units (the column names label them).
    """
    details = []
    for page, slot, i, block in DR.iter_blocks(body):
        where = _where(page, slot, i)
        texts = [block.get("text") or "", block.get("caption") or ""]
        texts += [str(c) for row in block.get("rows", []) or [] for c in row]
        for text in [t for t in texts if t]:
            for p in presentation_problems(text, ckg) + _converted_refs(text, ckg):
                details.append(f"{where}: {p}")
        if page == "top" and slot == "key_numbers" and block.get("type") == "claim":
            for cid in block.get("claim_ids") or []:
                c = ckg.get("claim", cid) if ckg is not None else None
                if c and c.get("claim_type") == "key_number" and NP.value_unlabelable(c):
                    details.append(f"{where}: claim {cid} の値「{(c.get('numeric') or {}).get('value')}」は"
                                   f"複数の量の混在で、量ごとのラベルを付けられない（キーナンバーに使わず、"
                                   f"主張ブロックで numeric.value_part.<i> にラベルを付けて書く）")
    for k, item in enumerate((body.get("top") or {}).get("glossary") or []):
        for p in presentation_problems(item.get("definition") or "", ckg):
            details.append(f"top/glossary[{k}]: {p}")
    return _result("NP-1", list(dict.fromkeys(details)))


def flow_report(article: dict, body: dict, rendered: Any, ckg: Any) -> list[dict]:
    """Participant-flow numbers in the evidence of the article's claims (D-67).

    ``status``: ``shown`` (on a page of the article), ``available`` (not shown,
    but a claim with the same evidence snippet carries it — the writer can add
    it) or ``not_extracted`` (no claim carries it; S4 left it out).
    """
    if ckg is None:
        return []
    used = list(dict.fromkeys([u.get("claim_id") for u in article.get("claim_usage") or []]
                              + DR.claim_ids_in(body)))
    shown = NP.page_number_values(_pages(rendered))
    by_snippet: dict[str, list[dict]] = {}
    claims = [c for c in (ckg.get("claim", cid) for cid in used if cid) if c]
    for c in claims:
        for sid in c.get("evidence") or []:
            by_snippet.setdefault(sid, []).append(c)
    # Other active claims on the same snippets (extracted but not used): through the
    # source-version index when the view has one (no full scan of the CKG).
    for sid in list(by_snippet):
        snp = ckg.get("snippet", sid) or {}
        if hasattr(ckg, "claims_for_source_version") and snp.get("source_version_id"):
            others = (ckg.get("claim", i) for i in ckg.claims_for_source_version(snp["source_version_id"]))
        elif hasattr(ckg, "iter"):
            others = ckg.iter("claim")
        else:
            others = ()
        for c in others:
            if c and c.get("status", "active") == "active" and sid in (c.get("evidence") or [])                     and all(c["id"] != x["id"] for x in by_snippet[sid]):
                by_snippet[sid].append(c)
    out = []
    for sid in sorted(by_snippet):
        snp = ckg.get("snippet", sid) or {}
        for f in NP.flow_numbers(snp.get("text") or ""):
            v = float(f["number"])
            carriers = [c["id"] for c in by_snippet[sid] if v in NP.claim_numbers(c)]
            status = "shown" if v in shown else ("available" if carriers else "not_extracted")
            out.append(dict(f, snippet_id=sid, status=status, claim_ids=carriers))
    return out


def check_flow_numbers(article: dict, body: dict, rendered: Any, ckg: Any) -> tuple[dict, dict]:
    """NP-2 / NP-3 (D-67): participant-flow numbers of the evidence are not dropped.

    NP-2 (repairable): a flow number (randomised, analysed, withdrew, 脱落 ...)
    of a used claim's snippet is carried by a claim but shown nowhere in the
    article. NP-3 (record only): no claim carries it (left out at extraction).
    """
    np2, np3 = [], []
    for f in flow_report(article, body, rendered, ckg):
        if f["status"] == "available":
            np2.append(f"出典の途中経過の数値 {f['number']}（{f['word']}: 「{f['context']}」{f['snippet_id']}）が記事にない。"
                       f"claim {', '.join(f['claim_ids'])} を引いて段階のラベルつきで書く")
        elif f["status"] == "not_extracted":
            np3.append(f"出典の途中経過の数値 {f['number']}（{f['word']}: 「{f['context']}」{f['snippet_id']}）が"
                       f"どの claim にもない（抽出の漏れ）")
    return _result("NP-2", list(dict.fromkeys(np2))), _result("NP-3", list(dict.fromkeys(np3)))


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
        check_number_presentation(body, ckg_view),
        *check_flow_numbers(article, body, rendered, ckg_view),
    ]


def failed(results: list[dict]) -> list[dict]:
    return [r for r in results if not r["passed"]]
