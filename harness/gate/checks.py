"""Machine checks MC-1..MC-16 (REQ 9.2) and their gate classification (REQ 9.5, R-9-8).

    run_checks(article, draft, rendered, ckg_view, cache, biblio, job_record) -> [CheckResult]

``CheckResult = {"id", "passed", "blocking": "gate"|"build"|"advice", "gate": "G1".."G4"|None,
"details": [str]}``.

Existing checks are reused, not re-implemented: the structure checks of the
writer (``harness.write.run_structure_checks``: MC-4..7, MC-13, MC-14 and
helpers), the figure check (``harness.figures.check_figures``: MC-11), the
site's external resource check (MC-12), ``util.snippet_exists`` /
``util.number_in_text`` and the bibliographic lookup's ``titles_match``.

``job_record`` (all keys optional):
  ``s5``                  S5 output (sufficiency table) for MC-8 / MC-16
  ``s1``                  S1 output (PICO, entities) for MC-16
  ``type_def``            type definition (slot rules)
  ``required_claim_ids``  claims that must be on the top page (MC-6); default:
                          the job's conclusion / decisive key_number /
                          contraindication / severe harm claims (``job_claims``)
                          plus the article's claim usage and the label claims of MC-16
  ``job_claims``          claim records created by this job (CKG diff)
"""

from __future__ import annotations

import re
import tomllib
from html.parser import HTMLParser
from typing import Any, Iterable

from harness import util
from harness.sources.biblio import titles_match
from harness.write import draft as DR
from harness.write import disclosure as D
from harness.write import numbers as NP
from harness.write import run_structure_checks

MISREAD_CHECKLIST = util.ROOT / "prompts" / "misread_checklist.toml"
# Fallback when the checklist data file is absent (REQ 9.3: 7 items + the NI margin).
MISREAD_FIELDS_DEFAULT = ("subgroup", "analysis_set", "superiority", "noninferiority_margin",
                          "relative_or_absolute", "endpoint_kind", "prespecified", "interim")

# Classification (REQ 9.5 gates, R-9-8 build blockers).
GATE_OF = {"MC-1": "G1", "MC-3": "G1", "MC-2": "G2", "MC-11": "G2", "D-10": "G2",
           "MC-16": "G3", "MC-6": "G3", "MC-8": "G4"}
BUILD = {"MC-4", "MC-5", "MC-7", "MC-9", "MC-10", "MC-12", "MC-13", "MC-14", "MC-15",
         "draft_schema", "slots_required", "R-7-7", "R-14-6", "NP-1"}
# D-67: repaired while the repair budget lasts, kept as a residual afterwards (never
# blocks): participant-flow numbers of the evidence that the article does not show.
REPAIR_ONLY = {"NP-2"}
GATE_NAMES = {"G1": "G1 捏造引用", "G2": "G2 数字の誤り", "G3": "G3 禁忌・重大な害の欠落",
              "G4": "G4 害の十分性未達"}
CHECK_ORDER = [f"MC-{i}" for i in range(1, 17)] + ["D-10", "draft_schema", "slots_required", "R-7-7", "R-14-6",
                                                  "NP-1", "NP-2", "NP-3"]
# Structure-check results folded into an MC (same requirement, one report line).
FOLD_INTO = {"R-7-11": "MC-2", "num_refs": "MC-2", "R-6-13": "MC-8", "D-37": "MC-14"}

LABEL_NOT_STATED = "記載なし"
_WHERE_RE = re.compile(r"^([a-z0-9_]+)/([a-z_]+)\[(\d+)\]")


def result(cid: str, details: Iterable[str]) -> dict:
    details = list(dict.fromkeys(details))
    gate = GATE_OF.get(cid)
    blocking = "gate" if gate else ("build" if cid in BUILD else ("repair" if cid in REPAIR_ONLY else "advice"))
    return {"id": cid, "passed": not details, "blocking": blocking, "gate": gate, "details": details}


def blocking_failures(results: Iterable[dict]) -> list[dict]:
    return [r for r in results if not r["passed"] and r["blocking"] in ("gate", "build")]


def repair_only_failures(results: Iterable[dict]) -> list[dict]:
    """Failures repaired while the budget lasts but never blocking (D-67 NP-2)."""
    return [r for r in results if not r["passed"] and r.get("blocking") == "repair"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _pages(rendered: Any) -> dict[str, str]:
    if rendered is None:
        return {}
    return dict(rendered.pages) if hasattr(rendered, "pages") else dict(rendered.get("pages", {}))


def _body(draft: dict) -> dict:
    return draft["body"] if isinstance(draft, dict) and draft.get("record_type") == "draft" else draft


def used_claim_ids(article: dict, body: dict) -> list[str]:
    ids: dict[str, None] = {}
    for u in article.get("claim_usage", []) or []:
        ids.setdefault(u["claim_id"], None)
    for cid in DR.claim_ids_in(body):
        ids.setdefault(cid, None)
    return list(ids)


def _claims(ckg: Any, ids: Iterable[str]) -> list[dict]:
    return [c for c in (ckg.get("claim", i) for i in ids) if c]


def evidence_chain(claim: dict, ckg: Any) -> list[tuple[str, dict | None, dict | None, dict | None]]:
    """(snippet_id, snippet, source_version, source) for every evidence item of a claim."""
    out = []
    for snp_id in claim.get("evidence", []) or []:
        snp = ckg.get("snippet", snp_id)
        sv = ckg.get("source_version", snp.get("source_version_id")) if snp else None
        src = ckg.get("source", sv.get("source_id")) if sv else None
        out.append((snp_id, snp, sv, src))
    return out


class _NumParser(HTMLParser):
    """Elements carrying numeric provenance (data-claim-id + data-field + data-value) and their text."""

    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
            "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items: list[dict] = []
        self.stack: list[dict] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        item = None
        if a.get("data-claim-id") and a.get("data-field") and a.get("data-value") is not None:
            item = {"tag": tag, "cid": a["data-claim-id"], "field": a["data-field"],
                    "value": a["data-value"], "text": [], "cls": a.get("class") or ""}
            self.items.append(item)
        if tag not in self.VOID:
            self.stack.append({"tag": tag, "item": item})

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID and self.stack and self.stack[-1]["tag"] == tag:
            self.stack.pop()

    def handle_data(self, data):
        for entry in self.stack:
            if entry["item"] is not None:
                entry["item"]["text"].append(data)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i]["tag"] == tag:
                del self.stack[i:]
                break


def page_numbers(html: str) -> list[dict]:
    p = _NumParser()
    p.feed(html)
    p.close()
    for item in p.items:
        item["text"] = "".join(item["text"]).strip()
    return p.items


def _as_float(value: Any) -> float | None:
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


_RANGE_SPLIT = re.compile(r"\s*(?:〜|～|~|–|—|−|-|から|to)\s*")


def _same_value(page: Any, claim: Any) -> bool:
    """Numbers equal as floats; non-numeric values (ranges like 80〜90) equal as normalised text."""
    a, b = _as_float(page), _as_float(claim)
    if a is not None and b is not None:
        return a == b
    return util.normalize_for_match(str(page)) == util.normalize_for_match(str(claim))


def value_in_snippets(value: Any, field: str, texts: list[str]) -> bool:
    if isinstance(value, str) and _as_float(value) is None:
        parts = [p for p in _RANGE_SPLIT.split(value.strip().rstrip("%％")) if p]
        if len(parts) >= 2 and all(_as_float(p) is not None for p in parts):
            return any(all(util.number_in_text(p, t) for p in parts) for t in texts)
        # Composite text values ("レボドパ量として1回200〜250 mg、1日3回"): every
        # number in the value must occur in one snippet (PL-0 A, D-58).
        nums = util.numbers_in(value)
        if nums:
            return any(all(util.number_in_text(n, t) for n in nums) for t in texts)
        # A wording without digits ("Twenty-nine"): verbatim in a snippet (D-67).
        return NP.expression_in(value, texts)
    return _value_in_snippets(value, field, texts)


def claim_value_ok(claim: dict, field: str, value: Any, texts: list[str]) -> bool:
    """MC-2 for one value of a claim (D-67: an explicit conversion is checked, never silent).

    ``numeric.value`` may differ from the source wording only when the claim
    records that wording (``numeric.source_expression``), the wording occurs in
    a snippet and converts exactly to the value (「８割」→80, "Twenty-nine"→29).
    The page then shows the wording next to the value.
    """
    if value_in_snippets(value, field, texts):
        return True
    num = claim.get("numeric") or {}
    expr = num.get("source_expression")
    if field == "numeric.value" and expr and NP.expression_in(expr, texts):
        conv = NP.convert(str(expr))
        f = _as_float(value)
        return conv is not None and f is not None and conv == f
    return False


def conversion_note(value: Any, texts: list[str]) -> str:
    """Why a value is missing from the source: a converted wording (MC-2 detail, D-67)."""
    found = NP.find_conversion(value, texts)
    if not found:
        return ""
    return (f"（原文の表記「{found[0]}」を換算した値＝{found[1]}。換算は禁止: 原文の表記で書くか、"
            f"原文の表記を source_expression に併記する）")


def _value_in_snippets(value: Any, field: str, texts: list[str]) -> bool:
    """MC-2: the claim value occurs as a number string in a snippet's original text.

    Rates stored as proportions (``arms.<i>.rate`` 0.05) may be written as a
    percentage in the source (5.0%); that one conversion is accepted.
    """
    if any(util.number_in_text(value, t) for t in texts):
        return True
    f = _as_float(value)
    if f is not None and field.endswith(".rate") and 0 <= f <= 1:
        pct = round(f * 100, 10)
        return any(util.number_in_text(pct, t) for t in texts)
    return False


def misread_fields() -> list[str]:
    try:
        with MISREAD_CHECKLIST.open("rb") as fh:
            data = tomllib.load(fh)
        fields = [f for item in data.get("items", []) for f in item.get("fields", [])]
        return list(dict.fromkeys(fields)) or list(MISREAD_FIELDS_DEFAULT)
    except (OSError, tomllib.TOMLDecodeError):
        return list(MISREAD_FIELDS_DEFAULT)


# ---------------------------------------------------------------------------
# MC-1 citation existence
# ---------------------------------------------------------------------------

def article_source_versions(article: dict, body: dict, ckg: Any) -> list[str]:
    svs: dict[str, None] = {}
    for c in article.get("citations", []) or []:
        svs.setdefault(c["source_version_id"], None)
    for claim in _claims(ckg, used_claim_ids(article, body)):
        for _sid, snp, _sv, _src in evidence_chain(claim, ckg):
            if snp and snp.get("source_version_id"):
                svs.setdefault(snp["source_version_id"], None)
    return list(svs)


def check_citation_existence(article: dict, body: dict, ckg: Any, cache: Any, biblio: Any) -> dict:
    details = []
    for sv_id in article_source_versions(article, body, ckg):
        sv = ckg.get("source_version", sv_id)
        if sv is None:
            details.append(f"出典版 {sv_id} が CKG にない")
            continue
        src = ckg.get("source", sv.get("source_id"))
        if src is None:
            details.append(f"出典版 {sv_id} の出典 {sv.get('source_id')} が CKG にない")
            continue
        ids = src.get("identifiers") or {}
        title = src.get("title") or ""
        checked = False
        for kind in ("pmid", "doi"):
            ident = ids.get(kind)
            if not ident:
                continue
            checked = True
            label = f"出典 {src['id']}（{kind.upper()} {ident}）"
            if biblio is None:
                details.append(f"{label}: 書誌照合器がないため照合できない")
                continue
            rec = biblio.lookup_pmid(str(ident)) if kind == "pmid" else biblio.lookup_doi(str(ident))
            if not rec.found:
                details.append(f"{label}: 番号が実在しない")
            elif not titles_match(title, rec.title):
                details.append(f"{label}: 番号は実在するが別の論文（記録の題名「{title}」、照合結果「{rec.title}」）")
            elif rec.retracted:
                details.append(f"{label}: 撤回された論文")
        if not checked:
            # URL-only (or other identifiers): a successful retrieval must be on record.
            ref = sv.get("cache_ref") or None
            meta = cache.get_meta(sv_id) if (cache is not None and ref) else None
            if not ref or meta is None:
                details.append(f"出典 {src['id']}（URL のみ）: 取得成功の記録（出典版のキャッシュ）がない")
    return result("MC-1", details)


# ---------------------------------------------------------------------------
# MC-2 numbers: page = claim = snippet text
# ---------------------------------------------------------------------------

def check_numbers(article: dict, body: dict, rendered: Any, ckg: Any, folded: list[str]) -> dict:
    details = list(folded)
    snippet_texts: dict[str, list[str]] = {}

    def texts_of(claim):
        if claim["id"] not in snippet_texts:
            snippet_texts[claim["id"]] = [snp.get("text") or "" for _i, snp, _v, _s in evidence_chain(claim, ckg) if snp]
        return snippet_texts[claim["id"]]

    checked: set = set()
    for path, html in sorted(_pages(rendered).items()):
        for item in page_numbers(html):
            cid, field = item["cid"], item["field"]
            claim = ckg.get("claim", cid)
            where = f"{path} {cid} {field}"
            if claim is None:
                details.append(f"{where}: ページ上の数値の claim が存在しない")
                continue
            try:
                value, shown = DR.resolve_path(claim, field)
            except DR.NumRefError as exc:
                details.append(f"{where}: ページ上の数値が claim の欄を指していない（{exc}）")
                continue
            values = value if isinstance(value, list) else [value]
            page_vals = [v for v in item["value"].split(",")] if isinstance(value, list) else [item["value"]]
            if len(page_vals) != len(values) or any(
                    not _same_value(p, v) for p, v in zip(page_vals, values)):
                details.append(f"{where}: ページの値 {item['value']} が claim の値 {shown} と一致しない")
            if "num" in item["cls"].split() and item["text"]:
                if util.normalize_for_match(item["text"]) != util.normalize_for_match(shown):
                    details.append(f"{where}: ページの表示「{item['text']}」が claim の値 {shown} と一致しない")
            key = (cid, field)
            if key in checked:
                continue
            checked.add(key)
            for v in values:
                if not claim_value_ok(claim, field, v, texts_of(claim)):
                    details.append(f"{where}: claim の値 {DR.format_number(v)} が根拠スニペットの原文にない"
                                   + conversion_note(v, texts_of(claim)))
    # Claim payloads of every used claim (also numbers not shown on a page).
    for claim in _claims(ckg, used_claim_ids(article, body)):
        num = claim.get("numeric")
        if not isinstance(num, dict):
            continue
        fields = [(f"numeric.{f}", num.get(f)) for f in ("value", "ci_low", "ci_high")]
        fields += [(f"numeric.quantities.{i}.value", (q or {}).get("value"))
                   for i, q in enumerate(num.get("quantities") or [])]
        for path, v in fields:
            if v is None or isinstance(v, bool) or (claim["id"], path) in checked:
                continue
            if isinstance(v, str) and not path.startswith("numeric.quantities."):
                continue
            if not claim_value_ok(claim, path, v, texts_of(claim)):
                shown = DR.format_number(v) if not isinstance(v, str) else v
                details.append(f"claim {claim['id']} {path}: claim の値 {shown} が根拠スニペットの原文にない"
                               + conversion_note(v, texts_of(claim)))
    return result("MC-2", details)


def claim_number_check(claim: dict, body: dict, ckg: Any) -> tuple[int, list[str]]:
    """MC-2 restricted to one claim (D-65): ``(values checked, failures)``.

    The values are the ones MC-2 checks for this claim: every number reference
    to it in the draft (``{{num:<id>:<path>}}``, page values come from these)
    and the numeric payload ``value`` / ``ci_low`` / ``ci_high``. Each must
    occur in the original text of the claim's evidence snippets, with the same
    matching rules as MC-2 (``value_in_snippets``: composite text values, ranges,
    proportion ↔ percent).
    """
    texts = [snp.get("text") or "" for _i, snp, _v, _s in evidence_chain(claim, ckg) if snp]
    paths: list[str] = []
    for _p, _s, _i, block in DR.iter_blocks(body):
        for text in DR.block_texts(block):
            paths += [path for cid, path in DR.num_refs(text) if cid == claim["id"]]
    for item in (body.get("top") or {}).get("glossary") or []:
        paths += [path for cid, path in DR.num_refs(item.get("definition") or "") if cid == claim["id"]]
    num = claim.get("numeric") if isinstance(claim.get("numeric"), dict) else {}
    paths += [f"numeric.{f}" for f in ("value", "ci_low", "ci_high")
              if num.get(f) is not None and not isinstance(num.get(f), (bool, str))]
    paths += [f"numeric.quantities.{i}.value" for i, q in enumerate(num.get("quantities") or [])
              if (q or {}).get("value") is not None]
    checked, failures = 0, []
    for path in dict.fromkeys(paths):
        try:
            value, _shown = DR.resolve_path(claim, path)
        except DR.NumRefError as exc:
            failures.append(f"claim {claim['id']} {path}: claim の欄を指していない（{exc}）")
            continue
        for v in (value if isinstance(value, list) else [value]):
            checked += 1
            if not claim_value_ok(claim, path, v, texts):
                failures.append(f"claim {claim['id']} {path}: claim の値 {DR.format_number(v)} が根拠スニペットの原文にない"
                                + conversion_note(v, texts))
    return checked, failures


# ---------------------------------------------------------------------------
# MC-3 snippet existence
# ---------------------------------------------------------------------------

def check_snippets(article: dict, body: dict, ckg: Any, cache: Any) -> dict:
    details = []
    seen: set = set()
    for claim in _claims(ckg, used_claim_ids(article, body)):
        for snp_id, snp, sv, _src in evidence_chain(claim, ckg):
            if snp_id in seen:
                continue
            seen.add(snp_id)
            if snp is None:
                details.append(f"claim {claim['id']}: スニペット {snp_id} が CKG にない")
                continue
            text = snp.get("text") or ""
            if snp.get("hash") and snp["hash"] != util.sha256_text(text):
                details.append(f"スニペット {snp_id}: 原文とハッシュが一致しない")
            sv_id = snp.get("source_version_id")
            source_text = cache.get_text(sv_id) if (cache is not None and sv_id) else None
            if source_text is None:
                details.append(f"スニペット {snp_id}（claim {claim['id']}）: 出典版 {sv_id} のキャッシュ本文がない")
            elif not util.snippet_exists(text, source_text):
                details.append(f"スニペット {snp_id}（claim {claim['id']}）: 原文が出典版 {sv_id} のキャッシュ本文に存在しない")
    return result("MC-3", details)


# ---------------------------------------------------------------------------
# MC-8 harm caveat
# ---------------------------------------------------------------------------

def harm_unmet(article: dict, s5: dict | None) -> list[dict]:
    """Unmet H1..H3 from the S5 table (authoritative), else from the article disclosure."""
    if s5:
        sec = D.harm_section(s5)
        return [i for i in sec.get("items", []) if sec.get("applicable") and i.get("passed") is False]
    return D.harm_unmet(article.get("disclosure") or {})


def _harm_caveat_html(top_html: str) -> str | None:
    m = re.search(r'<div[^>]*data-caveat="harm-insufficient"[^>]*>(.*?)</div>', top_html, re.S)
    return m.group(1) if m else None


def check_harm_caveat(article: dict, rendered: Any, s5: dict | None, folded: list[str]) -> dict:
    details = list(folded)
    unmet = harm_unmet(article, s5)
    if unmet:
        top = _pages(rendered).get("index.html", "")
        block = _harm_caveat_html(top)
        if block is None or "害の情報は不足" not in block:
            details.append("害の十分性で " + "・".join(i["id"] for i in unmet)
                           + " が未達なのに、留保に「害の情報は不足」がない")
        else:
            for i in unmet:
                if i["id"] not in block:
                    details.append(f"害の留保に未確認の内容（{i['id']} {D.HARM_ITEMS.get(i['id'], '')}）がない")
    return result("MC-8", details)


# ---------------------------------------------------------------------------
# MC-9 Japan applicability tag, MC-10 misread fields
# ---------------------------------------------------------------------------

JAPAN_BASIS_TYPES = {"regulatory_jp", "dosage", "insurance"}
JAPAN_TAG_TYPES = {"recommendation", "dosage", "key_number"}


def check_japan_tags(article: dict, body: dict, ckg: Any) -> dict:
    details = []
    for c in _claims(ckg, used_claim_ids(article, body)):
        ja = c.get("japan_applicability")
        if not ja:
            if c.get("jurisdiction") not in (None, "JP") and c.get("claim_type") in JAPAN_TAG_TYPES:
                details.append(f"claim {c['id']}: 海外由来の {c.get('claim_type')} に日本適用タグがない")
            continue
        value = ja.get("value")
        if value in (None, "unverified"):
            continue
        basis = ja.get("basis_claim_ids") or []
        if not basis:
            details.append(f"claim {c['id']}: 日本適用タグ {value} に根拠 claim がない")
        for bid in basis:
            b = ckg.get("claim", bid)
            if b is None or b.get("status", "active") != "active":
                details.append(f"claim {c['id']}: 日本適用タグの根拠 claim {bid} が存在しない（または無効）")
            elif b.get("claim_type") not in JAPAN_BASIS_TYPES:
                details.append(f"claim {c['id']}: 日本適用タグの根拠 {bid} が国内承認・用量・保険の claim でない")
    return result("MC-9", details)


def check_misread(article: dict, body: dict, ckg: Any) -> dict:
    fields = misread_fields()
    details = []
    for c in _claims(ckg, used_claim_ids(article, body)):
        if c.get("claim_type") != "key_number":
            continue
        mis = c.get("misread") or {}
        empty = [f for f in fields if not (isinstance(mis.get(f), str) and mis[f].strip())]
        if empty:
            details.append(f"claim {c['id']}: 誤読パターン欄が空欄（{', '.join(empty)}）")
    return result("MC-10", details)


# ---------------------------------------------------------------------------
# MC-11 figures, MC-12 external resources
# ---------------------------------------------------------------------------

_FIGURE_RE = re.compile(r"<figure\b.*?</figure>", re.S)
_CID_RE = re.compile(r'data-(?:from-|to-)?claim-id="([^"]+)"')


def check_figure_values(rendered: Any, ckg: Any) -> dict:
    from harness.figures import check_figures
    details = []
    for path, html in sorted(_pages(rendered).items()):
        for n, fig in enumerate(_FIGURE_RE.findall(html)):
            claims = {cid: c for cid in set(_CID_RE.findall(fig)) if (c := ckg.get("claim", cid))}
            for issue in check_figures(fig, claims):
                details.append(f"{path} 図{n + 1}: {issue}")
    return result("MC-11", details)


def check_external(rendered: Any) -> dict:
    from harness.site.checks import check_external_resources
    from harness.site.models import BuildError
    details = []
    for path, html in sorted(_pages(rendered).items()):
        try:
            check_external_resources(html, ".html", location=path)
        except BuildError as exc:
            details.append(f"{path}: {exc}")
    return result("MC-12", details)


# ---------------------------------------------------------------------------
# MC-15 tiers
# ---------------------------------------------------------------------------

def check_tiers(article: dict, body: dict, rendered: Any, ckg: Any) -> dict:
    details = []
    for c in _claims(ckg, used_claim_ids(article, body)):
        for snp_id, _snp, _sv, src in evidence_chain(c, ckg):
            if src and src.get("tier") == "X":
                details.append(f"claim {c['id']}: ティア X の出典 {src['id']} を根拠にしている（スニペット {snp_id}）")
    secondary = bool(((article.get("disclosure") or {}).get("d") or {}).get("secondary_conclusion"))
    top = _pages(rendered).get("index.html", "") if rendered is not None else ""
    conclusion_ids = [cid for b in (body.get("top") or {}).get("conclusion") or [] for cid in b.get("claim_ids") or []]
    for c in _claims(ckg, dict.fromkeys(conclusion_ids)):
        if c.get("claim_type") != "conclusion" or D.has_tier_a(c, ckg):
            continue
        if not secondary:
            details.append(f"結論 {c['id']} にティア A の根拠がなく、「二次情報に基づく」の明示もない")
        elif rendered is not None and 'data-caveat="secondary"' not in top:
            details.append(f"結論 {c['id']} は二次情報に基づくが、記事トップにその明示がない")
    return result("MC-15", details)


# ---------------------------------------------------------------------------
# MC-16 contraindications and severe harms of drug articles
# ---------------------------------------------------------------------------

def drug_entities(article: dict, body: dict, ckg: Any, s1: dict | None) -> list[str]:
    """Drugs that are the subject or the intervention of the article (by entity role)."""
    def is_drug(eid):
        ent = ckg.get("entity", eid)
        return bool(ent) and ent.get("entity_type") == "drug"

    out: dict[str, None] = {}
    for ref in article.get("entities", []) or []:
        if ref.get("role") in ("subject", "primary") and is_drug(ref["entity_id"]):
            out.setdefault(ref["entity_id"], None)
    pico = (s1 or {}).get("pico") or {}
    inter = pico.get("intervention") if isinstance(pico, dict) else None
    if isinstance(inter, dict) and inter.get("entity_id") and is_drug(inter["entity_id"]):
        out.setdefault(inter["entity_id"], None)
    # REQ MC-16 scopes this to the article's subject / intervention drugs. Drugs
    # merely tagged on a conclusion claim (e.g. a comparator group of a
    # meta-analysis) are not added (PL-0 A, D-58).
    return list(out)


def _drug_names(ent: dict) -> set[str]:
    names = [ent.get("name_ja"), ent.get("name_en")]
    names += [a.get("text") if isinstance(a, dict) else a for a in ent.get("aliases") or []]
    return {n for n in (util.normalize_for_match(x or "") for x in names) if len(n) >= 3}


def drug_related(ckg: Any, drug_id: str, entity_id: str) -> bool:
    """The claim entity is the drug itself, or a drug whose name contains / is contained in
    one of the drug's names (class or ingredient -> product: レボドパ -> レボドパ・カルビドパ水和物,
    ドパミンアゴニスト [alias プラミペキソール] -> プラミペキソール塩酸塩水和物)."""
    if entity_id == drug_id:
        return True
    drug, ent = ckg.get("entity", drug_id), ckg.get("entity", entity_id)
    if not drug or not ent or ent.get("entity_type") != "drug":
        return False
    mine, theirs = _drug_names(drug), _drug_names(ent)
    return any(a in b or b in a for a in mine for b in theirs)


def _from_label(claim: dict, ckg: Any) -> bool:
    return any(src and src.get("source_type") == "label" for _i, _s, _v, src in evidence_chain(claim, ckg))


def label_claims(ckg: Any, drug_id: str) -> dict[str, list[dict]]:
    """Active label-derived claims about a drug: contraindication / severe harm / 「記載なし」."""
    out: dict[str, list[dict]] = {"contraindication": [], "severe_harm": [], "not_stated": []}
    for c in ckg.iter("claim"):
        if c.get("status", "active") != "active":
            continue
        if not _from_label(c, ckg):
            continue
        if not any(drug_related(ckg, drug_id, e.get("entity_id")) for e in c.get("entities", []) or []):
            continue
        t = c.get("claim_type")
        if LABEL_NOT_STATED in (c.get("text") or "") and t in ("contraindication", "harm", "uncertainty"):
            out["not_stated"].append(c)
        elif t == "contraindication":
            out["contraindication"].append(c)
        elif t == "harm" and c.get("severe"):
            out["severe_harm"].append(c)
    return out


def required_label_claim_ids(article: dict, body: dict, ckg: Any, s1: dict | None) -> list[str]:
    ids = []
    for drug in drug_entities(article, body, ckg, s1):
        found = label_claims(ckg, drug)
        ids += [c["id"] for c in found["contraindication"] + found["severe_harm"]]
    return list(dict.fromkeys(ids))


def check_label_safety(article: dict, body: dict, rendered: Any, ckg: Any, s1: dict | None,
                       s5: dict | None) -> dict:
    details = []
    on_top = set(DR.claim_ids_in(body, "top"))
    top_html = _pages(rendered).get("index.html", "")
    caveat = _harm_caveat_html(top_html) or ""
    h1_caveat = bool(caveat) and "害の情報は不足" in caveat and "H1" in caveat \
        and any(i["id"] == "H1" for i in harm_unmet(article, s5))
    for drug in drug_entities(article, body, ckg, s1):
        ent = ckg.get("entity", drug) or {}
        name = ent.get("name_ja") or ent.get("name_en") or drug
        found = label_claims(ckg, drug)
        not_stated_on_top = [c for c in found["not_stated"] if c["id"] in on_top]
        for kind, label in (("contraindication", "禁忌"), ("severe_harm", "重大な害")):
            claims = found[kind]
            if claims:
                for c in claims:
                    if c["id"] not in on_top:
                        details.append(f"{name}: 添付文書由来の{label} claim {c['id']} が記事トップで使われていない")
            elif not not_stated_on_top and not h1_caveat:
                details.append(f"{name}: 添付文書由来の{label}の claim がなく、「添付文書に記載なし」の claim も"
                               "害の留保（H1 未確認）もない")
    return result("MC-16", details)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def default_required_claim_ids(article: dict, body: dict, ckg: Any, job_record: dict) -> list[str]:
    pool: dict[str, None] = {}
    for c in job_record.get("job_claims") or []:
        pool.setdefault(c["id"] if isinstance(c, dict) else c, None)
    for cid in used_claim_ids(article, body):
        pool.setdefault(cid, None)
    for cid in required_label_claim_ids(article, body, ckg, job_record.get("s1")):
        pool.setdefault(cid, None)
    out = []
    for c in _claims(ckg, pool):
        t = c.get("claim_type")
        if c.get("status", "active") == "active" and (
                t in ("conclusion", "contraindication") or (t == "key_number" and c.get("decisive"))
                or (t == "harm" and c.get("severe"))):
            out.append(c["id"])
    return out


def run_checks(article: dict, draft: dict, rendered: Any, ckg_view: Any, cache: Any, biblio: Any,
               job_record: dict | None = None) -> list[dict]:
    job_record = job_record or {}
    body = _body(draft)
    s5, s1 = job_record.get("s5"), job_record.get("s1")
    required = job_record.get("required_claim_ids")
    if required is None:
        required = default_required_claim_ids(article, body, ckg_view, job_record)
    structure = run_structure_checks(article, body, rendered, ckg_view, type_def=job_record.get("type_def"),
                                     required_claim_ids=required)
    folded: dict[str, list[str]] = {}
    by_id: dict[str, dict] = {}
    for r in structure:
        target = FOLD_INTO.get(r["id"])
        if target:
            folded.setdefault(target, []).extend(f"[{r['id']}] {d}" for d in r["details"])
        else:
            by_id[r["id"]] = result(r["id"], r["details"])
    by_id["MC-1"] = check_citation_existence(article, body, ckg_view, cache, biblio)
    by_id["MC-2"] = check_numbers(article, body, rendered, ckg_view, folded.get("MC-2", []))
    by_id["MC-3"] = check_snippets(article, body, ckg_view, cache)
    by_id["MC-8"] = check_harm_caveat(article, rendered, s5, folded.get("MC-8", []))
    by_id["MC-9"] = check_japan_tags(article, body, ckg_view)
    by_id["MC-10"] = check_misread(article, body, ckg_view)
    by_id["MC-11"] = check_figure_values(rendered, ckg_view)
    by_id["MC-12"] = check_external(rendered)
    mc14 = by_id.get("MC-14") or result("MC-14", [])
    by_id["MC-14"] = result("MC-14", mc14["details"] + folded.get("MC-14", []))
    by_id["MC-15"] = check_tiers(article, body, rendered, ckg_view)
    by_id["MC-16"] = check_label_safety(article, body, rendered, ckg_view, s1, s5)
    ordered = [by_id.pop(cid) for cid in CHECK_ORDER if cid in by_id]
    return ordered + [by_id[k] for k in sorted(by_id)]


def where_of(detail: str) -> tuple[str, str, int] | None:
    """Block location ``page/slot[i]`` at the start of a structure-check detail."""
    m = _WHERE_RE.match(detail.split("] ", 1)[-1] if detail.startswith("[") else detail)
    return (m.group(1), m.group(2), int(m.group(3))) if m else None
