"""Mechanically assembled parts of an article (no model involved).

Citations [n], the disclosure panel data (R-7-12 (a)-(e)), the minimum
caveats of the conclusion box (R-7-6), freshness labels (R-11-12), the rows of
the residual checks S9 kept after the repair budget (NP-1T, NP-2; D-130) and the
display labels shared by the renderer and S7. Everything here is a pure
function of CKG records so the renderer stays deterministic (R-2-5).
"""

from __future__ import annotations

import re
from typing import Any, Iterable

NOT_APPLICABLE = "該当なし"
UNKNOWN = "不明"

CERTAINTY_LABELS = {"high": "高", "moderate": "中", "low": "低",
                    "very_low": "非常に低", "not_rated": "評価なし"}
CERTAINTY_ORIGIN = {"guideline": "ガイドライン記載", "sr": "SR 記載", "harness": "ハーネス評価"}
JAPAN_APPLICABILITY = {"as_is": "日本でもそのまま使える", "conditional": "日本では条件付き",
                       "unapproved_offlabel": "日本では未承認・適応外",
                       "unverified": "日本での適用は未確認"}
JURISDICTION_LABELS = {"JP": "日本", "INTL": "国際", "US": "米国", "EU": "欧州", "OTHER": "その他"}
TIER_LABELS = {"A": "A（一次）", "B": "B（二次）", "X": "X（根拠不可）"}
DIRECTION_LABELS = {"recommend": "推奨する", "conditional": "条件つき",
                    "against": "推奨しない", "not_stated": "記載なし"}
HARM_ITEMS = {
    "H1": "添付文書の重大な副作用・禁忌",
    "H2": "PMDA の安全性情報",
    "H3": "主要 SR の有害事象",
}
DISCLOSURE_KEYS = ("a", "b", "c", "d", "e")


# ---------------------------------------------------------------------------
# CKG helpers
# ---------------------------------------------------------------------------

def get_claims(ckg: Any, claim_ids: Iterable[str]) -> list[dict]:
    out = []
    for cid in claim_ids:
        rec = ckg.get("claim", cid)
        if rec is not None:
            out.append(rec)
    return out


def evidence_source_versions(claim: dict, ckg: Any) -> list[str]:
    """Source versions behind a claim's evidence snippets, in evidence order."""
    out: list[str] = []
    for snp_id in claim.get("evidence", []) or []:
        snp = ckg.get("snippet", snp_id)
        if snp and snp.get("source_version_id") and snp["source_version_id"] not in out:
            out.append(snp["source_version_id"])
    return out


def source_of(sv: dict | None, ckg: Any) -> dict | None:
    if not sv:
        return None
    return ckg.get("source", sv.get("source_id"))


def year_of(date: str | None) -> str:
    if isinstance(date, str) and len(date) >= 4 and date[:4].isdigit():
        return date[:4]
    return ""


def date_of(value: str | None) -> str:
    return value[:10] if isinstance(value, str) and len(value) >= 10 else (value or "")


def assign_citations(claim_order: Iterable[str], ckg: Any) -> list[dict]:
    """[n] numbering by first appearance of a claim's source versions (deterministic)."""
    numbers: dict[str, int] = {}
    for cid in claim_order:
        claim = ckg.get("claim", cid)
        if not claim:
            continue
        for sv_id in evidence_source_versions(claim, ckg):
            if sv_id not in numbers:
                numbers[sv_id] = len(numbers) + 1
    return [{"n": n, "source_version_id": sv} for sv, n in numbers.items()]


def freshness_label(sv: dict) -> tuple[str, str]:
    """(state, display text) per R-11-7 / R-11-12."""
    fresh = sv.get("freshness") or {}
    state = fresh.get("state") or "unknown"
    retrieved = date_of(sv.get("retrieved_at"))
    checked = date_of(fresh.get("checked_at"))
    if state == "verified_latest":
        if not checked or (retrieved and checked <= retrieved):
            return "unpatrolled", f"取得時点（{retrieved or UNKNOWN}）で最新確認、以後未確認"
        return state, f"最新確認済み（{checked}）"
    if state == "newer_available":
        return state, "新版あり"
    return "unknown", "鮮度不明"


_FRESH_RANK = {"newer_available": 3, "unknown": 2, "unpatrolled": 1, "verified_latest": 0}


def worst_freshness(svs: Iterable[dict]) -> tuple[str, str]:
    worst = None
    for sv in svs:
        label = freshness_label(sv)
        if worst is None or _FRESH_RANK[label[0]] > _FRESH_RANK[worst[0]]:
            worst = label
    return worst or ("unknown", "鮮度不明")


def source_label(sv: dict, ckg: Any) -> str:
    src = source_of(sv, ckg) or {}
    title = src.get("title") or UNKNOWN
    year = year_of(sv.get("published_date"))
    label = f"{title} {sv.get('version_label', '')}".strip()
    return f"{label}（{year}年）" if year else f"{label}（発行年不明）"


def has_tier_a(claim: dict, ckg: Any) -> bool:
    for sv_id in evidence_source_versions(claim, ckg):
        src = source_of(ckg.get("source_version", sv_id), ckg)
        if src and src.get("tier") == "A":
            return True
    return False


def secondary_conclusion(conclusion_claims: list[dict], ckg: Any) -> bool:
    """R-6-4: True when no conclusion claim has a tier-A source."""
    if not conclusion_claims:
        return False
    return not any(has_tier_a(c, ckg) for c in conclusion_claims)


def certainty_text(claim: dict) -> str:
    cert = claim.get("certainty") or {}
    level = CERTAINTY_LABELS.get(cert.get("level"), UNKNOWN)
    origin = CERTAINTY_ORIGIN.get(cert.get("origin"), "")
    return f"{level}（{origin}）" if origin else level


def is_disagree(claim: dict) -> bool:
    return ((claim.get("double_extraction") or {}).get("status") == "disagree")


# ---------------------------------------------------------------------------
# Conclusion box: minimum caveats (R-7-6)
# ---------------------------------------------------------------------------

def japan_approval_applicable(type_def: dict | None) -> bool:
    if not type_def:
        return True
    if type_def.get("includes_intervention") is False:
        return False
    for key in ("japan_approval", "japan_status"):
        value = type_def.get(key)
        if value in ("not_applicable", False, NOT_APPLICABLE):
            return False
    top = type_def.get("article_top") or {}
    if isinstance(top, dict) and top.get("japan_approval") in ("not_applicable", False):
        return False
    return True


def conclusion_caveats(conclusion_claims: list[dict], article_claims: list[dict],
                       ckg: Any, type_def: dict | None) -> dict:
    """Population / Japanese approval status / year of the versions relied on."""
    pops = []
    for c in conclusion_claims:
        pop = (c.get("population") or "").strip()
        if pop and pop not in pops:
            pops.append(pop)
    population = "、".join(pops) if pops else UNKNOWN

    if not japan_approval_applicable(type_def):
        japan = NOT_APPLICABLE
    else:
        regs = {c["id"]: c for c in article_claims if c.get("claim_type") == "regulatory_jp"
                and c.get("status", "active") == "active"}
        japan = " ".join(regs[k]["text"] for k in sorted(regs)) if regs else UNKNOWN

    years = []
    for c in conclusion_claims:
        for sv_id in evidence_source_versions(c, ckg):
            sv = ckg.get("source_version", sv_id) or {}
            year = year_of(sv.get("published_date"))
            src = source_of(sv, ckg) or {}
            if year:
                text = f"{src.get('title', '')} {sv.get('version_label', '')}（{year}年）".strip()
                if text not in years:
                    years.append(text)
    version_year = "、".join(years) if years else UNKNOWN
    return {"population": population, "japan_status": japan, "version_year": version_year}


# ---------------------------------------------------------------------------
# Disclosure panel data (R-7-12, R-7-13)
# ---------------------------------------------------------------------------

def harm_section(s5: dict | None) -> dict:
    """(e) from the S5 sufficiency table. Tolerates several table shapes."""
    if not s5:
        return {"applicable": True, "items": [{"id": k, "passed": False, "note": "判定記録なし"}
                                              for k in HARM_ITEMS]}
    if s5.get("harm_not_applicable") is True:
        return {"applicable": False, "items": [], "note": "介入を扱わない型のため害の十分性は該当なし"}
    harm = s5.get("harm")
    if harm is None and isinstance(s5.get("table"), (list, dict)):
        harm = _items_from_table(s5["table"], "H")
    if harm in ("not_applicable", NOT_APPLICABLE) or (isinstance(harm, dict) and harm.get("applicable") is False):
        return {"applicable": False, "items": [], "note": "介入を扱わない型のため害の十分性は該当なし"}
    items = []
    if isinstance(harm, dict) and isinstance(harm.get("items"), list):
        harm = harm["items"]
    if isinstance(harm, dict):
        harm = [dict(v, id=k) if isinstance(v, dict) else {"id": k, "passed": bool(v)}
                for k, v in harm.items()]
    for row in harm or []:
        if not isinstance(row, dict):
            continue
        rid = row.get("id") or row.get("item")
        if not rid or not str(rid).startswith("H"):
            continue
        if row.get("axis") not in (None, "harm"):
            continue
        passed = row.get("passed")
        if passed is None:
            passed = row.get("status") in ("passed", "pass", "met", True)
        if row.get("status") in ("not_applicable",) or row.get("applicable") is False:
            items.append({"id": rid, "passed": None, "note": row.get("note") or NOT_APPLICABLE})
            continue
        items.append({"id": rid, "passed": bool(passed),
                      "note": str(row.get("note") or row.get("shortfall") or "")})
    if not items or all(i["passed"] is None for i in items):
        return {"applicable": False, "items": items, "note": "介入を扱わない型のため害の十分性は該当なし"}
    items.sort(key=lambda r: r["id"])
    return {"applicable": True, "items": items}


def _items_from_table(table: Any, prefix: str) -> list[dict]:
    rows = table.values() if isinstance(table, dict) else table
    out = []
    for row in rows:
        if isinstance(row, dict) and str(row.get("id") or row.get("item") or "").startswith(prefix):
            out.append(row)
    return out


def harm_unmet(disclosure: dict) -> list[dict]:
    e = (disclosure or {}).get("e") or {}
    if not e.get("applicable"):
        return []
    return [i for i in e.get("items", []) if i.get("passed") is False]


def counter_section(s5: dict | None, s2: dict | None = None) -> dict:
    """(c) whether opposing views / refutations were searched for."""
    for src in (s5 or {}, s2 or {}):
        for key in ("counter_evidence", "counter", "counter_search", "refutation"):
            value = src.get(key)
            if isinstance(value, dict):
                searched = bool(value.get("searched"))
                found = value.get("found") if searched else None
                return {"searched": searched, "found": None if found is None else bool(found),
                        "note": str(value.get("note") or "")}
            if isinstance(value, bool):
                return {"searched": value, "found": None, "note": ""}
    return {"searched": False, "found": None, "note": "探索の記録なし"}


def build_disclosure(*, type_id: str, type_name: str, provisional: bool,
                     classification_note: str = "",
                     rejected_modules: list[dict], omitted_slots: list[dict],
                     counter: dict, searches: int, fetches: int, unreached: int,
                     secondary: bool, harm: dict) -> dict:
    return {
        "a": {"type_id": type_id, "type_name": type_name, "provisional": bool(provisional),
              "note": classification_note},
        "b": {"rejected_modules": rejected_modules, "omitted_slots": omitted_slots},
        "c": counter,
        "d": {"searches": int(searches), "fetches": int(fetches), "unreached": int(unreached),
              "secondary_conclusion": bool(secondary)},
        "e": harm,
    }


# ---------------------------------------------------------------------------
# Residual checks after the repair budget (S9 ``residual_checks``)
# ---------------------------------------------------------------------------

#: Checks kept as residuals after the repair budget (``checks.REPAIR_ONLY``) and their panel labels.
RESIDUAL_LABELS = {
    "NP-1T": "量のラベルのない数字の並び",   # GATE_FIX B-1 (D-130)
    "NP-2": "記事にない途中経過の数字",      # D-67
}
_RESIDUAL_WHERE = re.compile(r"^([a-z0-9_]+)/([a-z_]+)\[(\d+)\]:\s*")
_RESIDUAL_SEQUENCE = re.compile(r"「([^」]*)」")


def residual_items(check_id: str, details: Iterable[str]) -> list[dict]:
    """Rows of one residual check: the place and the offending sequence of each detail.

    ``details`` are the check's own details. The place is the block location they start
    with (``page/slot[i]``, structure checks); ``block_index`` is None when a detail has
    none (NP-2 is about the evidence, not a block). The sequence is the first 「…」 of the
    detail (NP-1T: the numbers and their joiner as the sentence lines them up; NP-2: the
    evidence context).
    """
    out = []
    for detail in details:
        m = _RESIDUAL_WHERE.match(detail)
        rest = detail[m.end():] if m else detail
        seq = _RESIDUAL_SEQUENCE.search(rest)
        out.append({"check_id": check_id, "label": RESIDUAL_LABELS.get(check_id, check_id),
                    "page": m.group(1) if m else None, "slot": m.group(2) if m else None,
                    "block_index": int(m.group(3)) if m else None,
                    "location": f"{m.group(1)}/{m.group(2)}[{m.group(3)}]" if m else "",
                    "sequence": seq.group(1) if seq else "", "detail": rest})
    return out


def residual_view(residual_checks: Iterable[dict] | None) -> list[dict]:
    """Display rows of the disclosure panel for the residual checks S9 kept (fixed format).

    ``residual_checks``: S9's ``residual_checks`` (``{"id", "details"[, "items"]}``).
    Each row: ``{"check_id", "label", "location", "sequence", "text"}``; ``text`` is the
    line shown to the reader ("量のラベルのない数字の並び: pico/blocks[9]「6(1」").
    """
    rows: list[dict] = []
    for rc in residual_checks or []:
        items = rc.get("items") or residual_items(rc.get("id", ""), rc.get("details") or [])
        for i in items:
            place = f" {i['location']}" if i.get("location") else ""
            seq = f"「{i['sequence']}」" if i.get("sequence") else ""
            rows.append({"check_id": i["check_id"], "label": i["label"], "location": i.get("location") or "",
                         "sequence": i.get("sequence") or "", "text": f"{i['label']}:{place}{seq}"})
    return rows


#: Key of ``article.disclosure`` that keeps S9's residual checks with the article (D-130).
RESIDUALS_KEY = "residuals"
RESIDUALS_TITLE = "修復の枠の後に残った数字の提示の指摘"


def with_residuals(article: dict, residual_checks: Iterable[dict] | None) -> dict:
    """A copy of ``article`` whose disclosure keeps S9's residual checks (D-130).

    Stored as ``disclosure.residuals`` = ``[{"id", "details", "items"}]`` so that every
    later render (S10, S11, ``tools/rerender_published.py``) shows them from the CKG
    article record. Without residuals the key is removed, so the article (and its pages)
    stays as it was. Idempotent.
    """
    out = dict(article)
    disc = dict(out.get("disclosure") or {})
    rows = [{"id": r.get("id", ""), "details": list(r.get("details") or []),
             "items": r.get("items") or residual_items(r.get("id", ""), r.get("details") or [])}
            for r in residual_checks or [] if r.get("details")]
    if rows:
        disc[RESIDUALS_KEY] = rows
    elif RESIDUALS_KEY in disc:
        del disc[RESIDUALS_KEY]
    else:
        return out
    out["disclosure"] = disc
    return out


def disclosure_errors(disclosure: Any) -> list[str]:
    """Shape problems of article.disclosure (MC-14)."""
    if not isinstance(disclosure, dict):
        return ["disclosure がない"]
    errs = []
    for key in DISCLOSURE_KEYS:
        if not isinstance(disclosure.get(key), dict):
            errs.append(f"開示 ({key}) がない")
    a = disclosure.get("a") or {}
    if isinstance(a, dict) and (not a.get("type_id") or "provisional" not in a):
        errs.append("開示 (a) に型・仮型の別がない")
    b = disclosure.get("b") or {}
    if isinstance(b, dict) and not (isinstance(b.get("rejected_modules"), list)
                                    and isinstance(b.get("omitted_slots"), list)):
        errs.append("開示 (b) に不採用モジュール・省略スロットの一覧がない")
    else:
        for row in (b.get("rejected_modules") or []) if isinstance(b, dict) else []:
            if not (isinstance(row, dict) and row.get("module") and row.get("reason")):
                errs.append("開示 (b) に理由のない不採用モジュールがある")
    c = disclosure.get("c") or {}
    if isinstance(c, dict) and "searched" not in c:
        errs.append("開示 (c) に反証探索の有無がない")
    d = disclosure.get("d") or {}
    if isinstance(d, dict):
        for key in ("searches", "fetches", "unreached", "secondary_conclusion"):
            if key not in d:
                errs.append(f"開示 (d) に {key} がない")
    e = disclosure.get("e") or {}
    if isinstance(e, dict) and "applicable" not in e:
        errs.append("開示 (e) に害の十分性の結果がない")
    return errs
