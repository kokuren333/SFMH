"""Structure checks of a draft and its rendered pages (MC-4..7, MC-13, MC-14 and helpers).

The gate (WP-M1-06) calls ``run_structure_checks`` and maps results to
CheckResult. Every check returns ``{"id", "passed", "details": [str]}``.

    run_structure_checks(article, draft, rendered, ckg_view, *, type_def=None,
                         required_claim_ids=None) -> list[dict]
"""

from __future__ import annotations

import re
import unicodedata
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
    names = draft_spaced_names(body, ckg)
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
            nums = util.numbers_in(strip_identifier_numbers(strip_edition_years(DR.strip_refs(text)), names))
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


# WS-7 (MC-4; R-7-11 too since COND1_FIX3 D-96): the number of a name such as a trial or a molecule is not a quantity.
# "LUMEN-1", "COVID-19", "IL-6": letters, a hyphen, then an integer. "5-FU": an integer, a
# hyphen, then capitals. Letters directly before a number ("HbA1c", "Stage3") are already
# outside ``util.numbers_in`` (ASCII lookbehind). Kept as quantities: a decimal or grouped
# number ("WMD-2.52"), a unit after the number ("ABC-12 件"), and an effect-measure label
# before the hyphen ("HR-2", "MD-1").
_IDENT_AFTER_WORD = re.compile(r"(?<![A-Za-z])([A-Za-z][A-Za-z0-9]*)([-‐‑‒–—])(\d+)(?!\d|[.,]\d)")
_IDENT_BEFORE_CAPS = re.compile(r"(?<![0-9A-Za-z_.\-‐‑‒–—])(\d+)([-‐‑])(?=[A-Z]{2,})")
_QUANTITY_UNIT = re.compile(
    r"^\s*(?:%|パーセント|割|人|名|例|件|回|倍|錠|本|枚|施設|か国|カ国|ヶ国|点|ポイント|単位|"
    r"mg|μg|µg|g|kg|mL|ml|L|mmHg|cm|mm|日|週|か月|ヶ月|カ月|ヵ月|月|年|歳|時間|分|秒)")
_MEASURE_LABELS = {"rr", "or", "hr", "md", "smd", "wmd", "rd", "arr", "rrr", "nnt", "nnh", "irr", "ci",
                   "ahr", "aor", "p", "n", "i2"}


# COND1_FIX3 (D-96): a name written with a space before its number ("ENGAGE AF-TIMI 48",
# "DECLARE-TIMI 58"). Only a name made of capital parts joined by a hyphen ("AF-TIMI") counts
# by its shape; a single capital word ("TIMI 48") counts only when the same draft or the
# evidence of its claims writes it as the tail of such a hyphenated name (``spaced_names``).
# A single capital word + space + integer is otherwise a quantity ("INR 2", "BMI 30", "NIHSS 4").
# Kept as quantities in every case: a decimal or grouped number, a unit or a comparison / range
# after the number ("PT-INR 2〜3", "HAS-BLED 3以上", "AF-TIMI 48 例"), names containing an
# effect-measure, score or laboratory label ("HR 0.79", "n 48", "PT-INR 2", "HAS-BLED 3"), and
# names with a one-letter part ("LDL-C 100", "HAM-D 20").
_DASH = "-‐‑‒–—"
_NAME_PART = r"[A-Z][A-Z0-9]*"
_SPACED_NAME = re.compile(rf"(?<![A-Za-z0-9_.{_DASH}])({_NAME_PART}(?:[{_DASH}]{_NAME_PART})*) (\d+)(?![0-9]|[.,]\d)")
_QUANTITY_FOLLOW = re.compile(
    rf"^\s*(?:以上|以下|未満|超|を超|より|程度|前後|台|倍|〜|～|~|[{_DASH}−]\s*\d|to\s*\d|対\s*\d|[/／:：]\s*\d)", re.I)
_NAME_EXCLUDED = _MEASURE_LABELS | {
    "inr", "pt", "aptt", "bmi", "ldl", "hdl", "tg", "sbp", "dbp", "bp", "lvef", "ef", "egfr", "gfr", "ccr",
    "crcl", "cr", "hba1c", "bnp", "probnp", "ntprobnp", "qt", "qtc", "ps", "nihss", "mmse", "gcs", "ecog",
    "nyha", "asa", "meld", "sofa", "apache", "has", "bled", "hasbled", "chads", "chads2", "cha2ds2", "vasc",
    "ckd", "grade", "stage", "class", "score", "rct", "rcts", "sr", "ma", "nnt", "iqr", "sd", "se",
    "ck", "mb", "cd", "tsh", "ast", "alt", "psa", "crp", "wbc", "plt", "hb", "hgb", "spo2", "pao2", "fev1",
    "fvc", "vas", "nrs", "eq", "qol", "sf", "phq", "gad", "updrs", "edss", "adas", "cog", "ham", "homa", "ir",
    "madrs", "kccq", "ahi", "ess", "pasi", "das28", "haq", "mrc", "gold", "who", "ipss", "ecg", "ekg"}


def _spaced_parts(name: str) -> list[str]:
    return [p for p in re.split(f"[{_DASH}]", name) if p]


def _spaced_is_quantity(text: str, m: re.Match) -> bool:
    name = m.group(1)
    parts = _spaced_parts(name)
    if any(p.lower() in _NAME_EXCLUDED for p in parts) or "".join(parts).lower() in _NAME_EXCLUDED:
        return True
    # a one-letter part is a laboratory / scale suffix ("LDL-C", "HAM-D"), not a name
    if any(len(re.sub(r"[0-9]", "", p)) < 2 for p in parts):
        return True
    after = text[m.end():]
    return bool(_QUANTITY_UNIT.match(after) or _QUANTITY_FOLLOW.match(after))


def spaced_names(texts: Iterable[str]) -> frozenset[str]:
    """Names "<word> <integer>" attested by a hyphenated name in the texts ("AF-TIMI 48" → "TIMI 48")."""
    out: set[str] = set()
    for raw in texts:
        t = unicodedata.normalize("NFKC", raw or "")
        for m in _SPACED_NAME.finditer(t):
            parts = _spaced_parts(m.group(1))
            if len(parts) >= 2 and not _spaced_is_quantity(t, m):
                out.add(f"{m.group(1)} {m.group(2)}")
                out.add(f"{parts[-1]} {m.group(2)}")
    return frozenset(out)


def strip_identifier_numbers(text: str, names: Iterable[str] = ()) -> str:
    """Text with the numbers of names (trial / molecule identifiers) removed (MC-4, R-7-11).

    Only drops numbers that cannot be a quantity of the article: an integer written
    as part of a name, no unit after it, no effect-measure label before it.
    ``names``: spaced names attested elsewhere (``spaced_names``), so that the short
    form "TIMI 48" of "ENGAGE AF-TIMI 48" is a name too.
    """
    text = unicodedata.normalize("NFKC", text or "")
    attested = set(names or ())

    def after_word(m: re.Match) -> str:
        if m.group(1).lower() in _MEASURE_LABELS or _QUANTITY_UNIT.match(text[m.end():]):
            return m.group(0)
        return m.group(1) + m.group(2) + "#"

    def before_caps(m: re.Match) -> str:
        return "#" + m.group(2)

    text = _IDENT_BEFORE_CAPS.sub(before_caps, _IDENT_AFTER_WORD.sub(after_word, text))

    def spaced(m: re.Match) -> str:
        if _spaced_is_quantity(text, m):
            return m.group(0)
        if len(_spaced_parts(m.group(1))) >= 2 or f"{m.group(1)} {m.group(2)}" in attested:
            return m.group(1) + " #"
        return m.group(0)

    return _SPACED_NAME.sub(spaced, text)


def draft_spaced_names(body: dict, ckg: Any) -> frozenset[str]:
    """Spaced names attested by the draft's texts and its claims' texts and evidence snippets."""
    texts = [DR.strip_refs(t) for _p, _s, _i, b in DR.iter_blocks(body) for t in DR.block_texts(b)]
    if ckg is not None:
        for cid in DR.claim_ids_in(body):
            c = ckg.get("claim", cid)
            if not c:
                continue
            texts.append(c.get("text") or "")
            texts += [(ckg.get("snippet", sid) or {}).get("text") or "" for sid in c.get("evidence") or []]
    return spaced_names(texts)


def check_direct_numbers(body: dict, ckg: Any) -> dict:
    """R-7-11: numbers written directly (not as references) must match the cited claims.

    The number of a name ("ENGAGE AF-TIMI 48", "LUMEN-1") is not a quantity: the same
    identifier rule as MC-4 (WS-7, COND1_FIX3 D-96) removes it first.
    """
    details = []
    names = draft_spaced_names(body, ckg)
    for page, slot, i, block in DR.iter_blocks(body):
        if block.get("type") not in ("claim", "table"):
            continue
        claims = [c for c in (ckg.get("claim", cid) for cid in block.get("claim_ids") or []) if c]
        allowed = _claim_values(claims, lambda sid: ckg.get("snippet", sid))
        for text in DR.block_texts(block):
            for token in util.numbers_in(strip_identifier_numbers(strip_edition_years(DR.strip_refs(text)), names)):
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
    """R-7-7: relative measures need an absolute measure or 「絶対値は、確認した原文の範囲に記載なし」.

    GATE_FIX B-2 (D-131): the wording of the note changed from 「絶対値は原典に記載なし」; the
    decision (``absolute_claim_ids`` / ``absolute_unavailable``) is unchanged.
    """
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
            details.append(f"top/key_numbers[{i}]: {cid} は相対指標だけ（絶対指標か「確認した原文の範囲に記載なし」が必要）")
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
    """D-10: a disagreeing double-extracted number is not shown; both values are disclosed on the top
    page, in the number record at its end (WS-6: moved there from the caveats chapter; same rule)."""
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
            if f'data-record="disagree" data-claim-id="{cid}"' not in top:
                details.append(f"二重抽出が不一致の {cid} がページ末尾の数値の記録に出ていない")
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
# D-67: strict presentation of numbers (NP-1 / NP-1T), participant flow (NP-2 / NP-3)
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
    """Sentences of a text as token lists: ``("t", text)``, ``("j", text)`` and ``("n", occurrence)``.

    Occurrences are the number references (a composite text value gives one
    occurrence per number, joined by its own text, ``"j"``) and the numbers written
    directly, except numbers qualifying time ("追跡3年で") and edition years.
    GATE_FIX P1 (D-127): a text value keeps its text before the first and after the
    last number (``"j"``, "通算６回まで" → 通算 / 6 / 回まで), so the sentence reads as the
    page shows it and a reference gets the verdict of the same wording written directly.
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
        head, nums, joins, tail = NP.segments(shown) if isinstance(value, str) else ("", [shown], [], "")
        if not nums:
            head, nums, tail = "", [shown], ""
        if head:
            tokens.append(("j", head))
        for k, num in enumerate(nums):
            if k:
                tokens.append(("j", joins[k - 1]))
            tokens.append(("n", {"cid": cid, "path": path, "num": num, "composite": composite,
                                 "internal": k > 0}))
        if tail:
            tokens.append(("j", tail))
        pos = m.end()
    plain(text[pos:])
    sentences: list[list] = [[]]
    for kind, item in tokens:
        if kind in ("t", "j"):
            pieces = _SENTENCE_BREAK.split(item)
            for k, piece in enumerate(pieces):
                if k:
                    sentences.append([])
                sentences[-1].append((kind, piece))
        else:
            sentences[-1].append(("n", item))
    return sentences


# COND1_FIX3 (D-97): the source wording written next to labelled references, as NP-1's own
# repair asks ("原文の表記を併記する"). A bracket is *isolated* -- numbers inside it are not
# paired with numbers outside it, and the numbers before and after it are paired across it
# as if it were absent -- when it is
#   (a) a source bracket: it holds the marker 「原文の表記」, or a ``numeric.source_expression``
#       reference of a claim that the same sentence labels with other references; or
#   (b) a transcription bracket: its text is a verbatim part of the source wording of a
#       claim that the same sentence both labels (a reference other than the source
#       wording) and shows in its source wording (as in (a)).
# Inside a source bracket, the source wording itself (the reference, or the text after the
# marker equal to the claim's source wording) is *opaque* -- its numbers are not paired with
# each other -- only when the same sentence labels that claim with other references. A
# source wording that is the only presentation of its claim, or that stands outside a
# bracket, is judged as before (a composite one still fails); so is every pair outside.
_SOURCE_MARKER = re.compile(r"原文の?表記")
_OPEN, _CLOSE = "(", ")"  # after NFKC: （ → (, ） → )
_SOURCE_PATH = "numeric.source_expression"


def _match_text(text: str) -> str:
    return util.normalize_for_match(NP._mask(NP._nfkc(text or "")))


def _source_wording(cid: str | None, ckg: Any) -> str:
    claim = ckg.get("claim", cid) if (ckg is not None and cid) else None
    return str(((claim or {}).get("numeric") or {}).get("source_expression") or "")


def _split_brackets(sentence: list) -> list:
    out = []
    for kind, item in sentence:
        if kind != "t":
            out.append((kind, item))
            continue
        for piece in re.split(r"([()])", item):
            if piece in (_OPEN, _CLOSE):
                out.append(("b", piece))
            elif piece:
                out.append(("t", piece))
    return out


def _flat(elems: list) -> str:
    return "".join(item if kind in ("t", "j", "b") else item["num"] for kind, item in elems)


def _isolation(elems: list, ckg: Any) -> tuple[set[int], set[int]]:
    """Indexes of the bracket characters that are isolated, and of the opaque number occurrences."""
    pairs, stack = {}, []
    for k, (kind, item) in enumerate(elems):
        if kind == "b" and item == _OPEN:
            stack.append(k)
        elif kind == "b" and stack:
            pairs[stack.pop()] = k
    if not pairs:
        return set(), set()
    nums = [(k, it) for k, (kind, it) in enumerate(elems) if kind == "n"]
    labelled = {it["cid"] for _k, it in nums if it["cid"] and it["path"] != _SOURCE_PATH}
    shown_source = {it["cid"] for _k, it in nums if it["cid"] and it["path"] == _SOURCE_PATH}
    isolated: set[int] = set()
    opaque: set[int] = set()
    transcription: list[tuple[int, int, str]] = []
    for o, c in sorted(pairs.items()):
        refs = [(k, it) for k, it in nums if o < k < c and it["path"] == _SOURCE_PATH]
        marker = next((k for k in range(o + 1, c)
                       if elems[k][0] == "t" and _SOURCE_MARKER.search(elems[k][1])), None)
        if not refs and marker is None:
            transcription.append((o, c, _match_text(_flat(elems[o + 1:c]))))
            continue
        if marker is None and not any(it["cid"] in labelled for _k, it in refs):
            continue  # an unmarked source wording of a claim the sentence does not label: as before
        isolated.update((o, c))
        opaque.update(k for k, it in refs if it["cid"] in labelled)
        if marker is not None and not refs:
            head = elems[marker][1][_SOURCE_MARKER.search(elems[marker][1]).end():]
            written = _match_text(re.sub(r"^\s*[:：]?", "", head) + _flat(elems[marker + 1:c]))
            for cid in sorted(labelled):
                wording = _match_text(_source_wording(cid, ckg))
                if written and wording and written == wording:
                    opaque.update(k for k, _it in nums if marker < k < c)
                    shown_source.add(cid)
                    break
    for o, c, written in transcription:
        if not re.search(r"[0-9]", written):
            continue
        for cid in sorted(labelled & shown_source):
            wording = _match_text(_source_wording(cid, ckg))
            if wording and written in wording:
                isolated.update((o, c))
                break
    return isolated, opaque


def _ahead(elems: list, k: int) -> str:
    """Text after element ``k`` of a sentence, up to and including the next number."""
    out = ""
    for kind, item in elems[k + 1:]:
        if kind == "n":
            return out + item["num"]
        out += item
    return out


# GATE_FIX B-1 (D-130): the two parts of NP-1. ``NP-1`` (structure, blocking) judges
# the structured fields and the reference paths; ``NP-1T`` (text, repaired while the
# budget lasts and kept as a residual after, like NP-2) judges how the sentence lines
# the numbers up.
NP1_STRUCTURE, NP1_TEXT = "NP-1", "NP-1T"


def presentation_problems(text: str, ckg: Any) -> list[str]:
    """NP-1 problems of one text unit (sentence-level, deterministic), both parts."""
    return [p for _part, p in presentation_findings(text, ckg)]


def presentation_findings(text: str, ckg: Any) -> list[tuple[str, str]]:
    """``(part, problem)`` of one text unit: ``NP1_STRUCTURE`` for a reference to a composite
    value mixing quantities without labels, ``NP1_TEXT`` for unlabelled numbers side by side."""
    problems: list[tuple[str, str]] = []
    for sentence in _units(text, ckg):
        elems = _split_brackets(sentence)
        isolated, opaque = _isolation(elems, ckg)
        prev, joiner, saved = None, "", []
        for k, (kind, item) in enumerate(elems):
            if kind == "b" and k in isolated:
                if item == _OPEN:
                    saved.append((prev, joiner))
                    prev, joiner = None, ""
                elif saved:
                    prev, joiner = saved.pop()
                continue
            if kind != "n":
                if not (kind == "j" and k - 1 in opaque):
                    joiner += item
                continue
            if k in opaque:
                continue
            if item["cid"] and NP.per_unit_number(item["num"], _ahead(elems, k)):
                # E2 / P1: a reference showing "1" before 「子ごと」「回」+number ... is a per-unit
                # label, read as the mask reads the same wording written directly ("毎子ごと").
                joiner += "毎"
                continue
            enumeration = (prev is not None and prev.get("ident") and not item["cid"]
                           and joiner.strip() in ("・", "、", "，", ",") and not NP._UNIT_RE.match(joiner))
            if enumeration:
                item = dict(item, ident=True)
            # The text after the number: "54人（45%）" (a count and its percentage, the n (%) form)
            # and "4年4月" (a date, E1) are one quantity.
            after = ""
            for j in range(k + 1, len(elems)):
                kd, piece = elems[j]
                if kd == "n" or j in isolated:
                    break
                after += piece
                if after.strip():
                    break
            if prev is not None and not enumeration and not _same_quantity(prev, item) \
                    and NP.pair_unlabeled(joiner, after):
                if item.get("internal") and item.get("composite"):
                    problems.append((NP1_STRUCTURE,
                                     f"claim {item['cid']} の値「{item['composite']}」は複数の量を 1 つの値に"
                                     f"ラベルなしで混在（numeric.value_part.<i> か quantities で量ごとにラベルを付ける）"))
                else:
                    problems.append((NP1_TEXT,
                                     f"1 文に複数の量がラベルなしで並ぶ（「{prev['num']}{joiner.strip()}{item['num']}」。"
                                     f"量ごとにラベルを付ける: 例「RCT 154件、参加者合計 7837人」）"))
            prev, joiner = item, ""
    return list(dict.fromkeys(problems))


def _converted_refs(text: str, ckg: Any) -> list[str]:
    """References to a converted value without the source wording in the same text.

    GATE_BOUNDARY (D-112): "converted" is ``NP.value_converted``; a value written as in its
    recorded source wording is not a conversion and needs no wording beside it.
    """
    out = []
    refs = DR.num_refs(text)
    for cid, path in refs:
        if path != "numeric.value":
            continue
        claim = ckg.get("claim", cid) if ckg is not None else None
        expr = ((claim or {}).get("numeric") or {}).get("source_expression")
        if expr and NP.value_converted(claim) and (cid, "numeric.source_expression") not in refs:
            out.append(f"claim {cid} の値は原文の表記「{expr}」からの換算。原文の表記 "
                       f"{{{{num:{cid}:numeric.source_expression}}}} を併記する（換算だけを書かない）")
    return out


def number_presentation_results(body: dict, ckg: Any) -> tuple[dict, dict]:
    """NP-1 and NP-1T (D-67; split by GATE_FIX B-1, D-130): each number of a sentence is
    labelled with its own quantity.

    ``NP-1`` (structure part, judged from the claims' structured fields and the reference
    paths; blocking) fails on (b) a reference to a composite text value mixing quantities
    without labels, (c) a converted value written without the source wording, (d) a key
    number whose value mixes quantities that neither ``quantities`` nor ``measure`` can
    label. ``NP-1T`` (text part, a pattern over the sentence; repaired while the budget
    lasts, a residual after) fails on (a) two numbers of different quantities in one
    sentence joined only by a unit, punctuation or particles ("154研究、7837人のRCT").
    Table cells are separate units (the column names label them). Every detail starts
    with the block location (``page/slot[i]``).
    """
    found: dict[str, list[str]] = {NP1_STRUCTURE: [], NP1_TEXT: []}
    for page, slot, i, block in DR.iter_blocks(body):
        where = _where(page, slot, i)
        texts = [block.get("text") or "", block.get("caption") or ""]
        texts += [str(c) for row in block.get("rows", []) or [] for c in row]
        for text in [t for t in texts if t]:
            for part, p in presentation_findings(text, ckg):
                found[part].append(f"{where}: {p}")
            for p in _converted_refs(text, ckg):
                found[NP1_STRUCTURE].append(f"{where}: {p}")
        if page == "top" and slot == "key_numbers" and block.get("type") == "claim":
            for cid in block.get("claim_ids") or []:
                c = ckg.get("claim", cid) if ckg is not None else None
                if c and c.get("claim_type") == "key_number" and NP.value_unlabelable(c):
                    found[NP1_STRUCTURE].append(
                        f"{where}: claim {cid} の値「{(c.get('numeric') or {}).get('value')}」は"
                        f"複数の量の混在で、量ごとのラベルを付けられない（キーナンバーに使わず、"
                        f"主張ブロックで numeric.value_part.<i> にラベルを付けて書く）")
    for k, item in enumerate((body.get("top") or {}).get("glossary") or []):
        for part, p in presentation_findings(item.get("definition") or "", ckg):
            found[part].append(f"top/glossary[{k}]: {p}")
    return (_result(NP1_STRUCTURE, list(dict.fromkeys(found[NP1_STRUCTURE]))),
            _result(NP1_TEXT, list(dict.fromkeys(found[NP1_TEXT]))))


def check_number_presentation(body: dict, ckg: Any) -> dict:
    """NP-1 and NP-1T as one result (id ``NP-1``), for callers that judge a block as a whole.

    ``repair_keep.block_problems`` and the earlier tests read one result; the gate reads
    the two parts separately (``number_presentation_results``).
    """
    structure, text = number_presentation_results(body, ckg)
    return _result(NP1_STRUCTURE, list(dict.fromkeys(structure["details"] + text["details"])))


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
        *number_presentation_results(body, ckg_view),
        *check_flow_numbers(article, body, rendered, ckg_view),
    ]


def failed(results: list[dict]) -> list[dict]:
    return [r for r in results if not r["passed"]]
