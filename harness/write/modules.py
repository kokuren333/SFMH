"""Module catalog (REQ 7.5), type-definition adapters and machine-built module content.

The catalog says, per module, which claims it needs and how its fixed table or
figure is drawn. Model-written blocks of a module (draft.modules[id].blocks)
come first on the page; the machine part follows. Claims of a module page are
the article's ``claim_usage`` rows for that page (S7 selects them).
"""

from __future__ import annotations

from typing import Any, Iterable

from markupsafe import Markup, escape

from . import disclosure as D
from . import numbers as NP

# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------

TEST_MEASURES = {"sensitivity", "specificity", "lr", "lr+", "lr-", "plr", "nlr", "ppv", "npv",
                 "感度", "特異度", "尤度比", "陽性尤度比", "陰性尤度比", "陽性的中率", "陰性的中率"}
RELATIVE_MEASURES = {"rr", "hr", "or", "rrr", "irr", "risk ratio", "relative risk", "hazard ratio",
                     "odds ratio", "相対リスク", "リスク比", "ハザード比", "オッズ比", "相対リスク減少"}
ABSOLUTE_MEASURES = {"ard", "arr", "ari", "rd", "risk difference", "absolute risk", "absolute risk difference",
                     "nnt", "nnh", "rate", "event rate", "incidence", "絶対リスク差", "絶対リスク",
                     "事象率", "発生率", "治療必要数", "有害必要数"}


def _measure(claim: dict) -> str:
    return str(((claim.get("numeric") or {}).get("measure") or "")).strip().lower()


def is_relative(claim: dict) -> bool:
    return _measure(claim) in RELATIVE_MEASURES


def is_absolute(claim: dict) -> bool:
    return _measure(claim) in ABSOLUTE_MEASURES


def is_test_measure(claim: dict) -> bool:
    return _measure(claim) in TEST_MEASURES


def _types(*names: str):
    return lambda c, ckg: c.get("claim_type") in names


def _trial_claim(c: dict, ckg: Any) -> bool:
    for e in c.get("entities", []) or []:
        ent = ckg.get("entity", e["entity_id"]) or {}
        if ent.get("entity_type") == "trial":
            return True
    return False


def _pico_claim(c: dict, ckg: Any) -> bool:
    return any(e.get("role") in ("population", "intervention", "comparator", "outcome")
               for e in c.get("entities", []) or [])


def _japan_claim(c: dict, ckg: Any) -> bool:
    return (c.get("jurisdiction") == "JP" and c.get("claim_type") in
            ("regulatory_jp", "recommendation", "dosage", "insurance", "uncertainty", "criteria_item", "definition"))


def _counter_claim(c: dict, ckg: Any) -> bool:
    return any(r.get("type") == "contradicts" for r in c.get("relations", []) or [])


CATALOG: dict[str, dict] = {
    "pico": {"title": "PICO と根拠対応", "desc": "対象・介入・比較・アウトカムと、それぞれを支える根拠",
             "select": _pico_claim, "needs": "対象集団・介入・比較・アウトカムに紐づく claim"},
    "trials": {"title": "主要試験", "desc": "試験ごとの対象・介入・結果",
               "select": _trial_claim, "needs": "試験に紐づく claim"},
    "effect": {"title": "効果量", "desc": "アウトカム別の効果量と信頼区間",
               "select": lambda c, ckg: c.get("claim_type") == "key_number" and not is_test_measure(c),
               "needs": "効果量の key_number claim", "figure": "effect_chart"},
    "harm": {"title": "害・安全性", "desc": "重大な副作用、禁忌、頻度",
             "select": _types("harm", "contraindication"), "needs": "harm・contraindication claim"},
    "japan": {"title": "日本の扱い", "desc": "日本のガイドライン、承認、添付文書、保険",
              "select": _japan_claim, "needs": "日本の資料に基づく claim"},
    "gl_compare": {"title": "ガイドライン比較", "desc": "国内と海外の推奨を並べて比較",
                   "select": _types("recommendation"), "needs": "recommendation claim",
                   "figure": "guideline_compare"},
    "counter": {"title": "対立見解・反証", "desc": "結論に反する知見と、その重み",
                "select": _counter_claim, "needs": "反対の知見（contradicts の関係を持つ claim）"},
    "dx": {"title": "診断基準", "desc": "基準の項目と判定の流れ",
           "select": _types("criteria_item"), "needs": "criteria_item claim", "figure": "criteria_flowchart"},
    "history": {"title": "用語の由来・旧称", "desc": "名称の変遷、略称の展開",
                "select": _types("definition", "background"), "needs": "definition・background claim"},
    "test_char": {"title": "検査特性", "desc": "感度・特異度・尤度比",
                  "select": lambda c, ckg: c.get("claim_type") == "key_number" and is_test_measure(c),
                  "needs": "感度・特異度などの key_number claim"},
    "unreached": {"title": "未取得の一次情報", "desc": "届かなかった一次情報のリンクと理由",
                  "select": None, "needs": "未取得一次情報の記録", "machine_only": True},
    "sources": {"title": "出典の詳細", "desc": "版・発行日・取得日・鮮度・ティア",
                "select": None, "needs": "", "machine_only": True},
    "revisions": {"title": "版履歴", "desc": "改訂の記録", "select": None, "needs": "",
                  "machine_only": True},
}
# Names of every module in REQ 7.5 (for disclosure lines of modules not implemented yet).
MODULE_NAMES = {
    "pico": "PICO と根拠対応", "trials": "主要試験", "effect": "効果量", "certainty": "確実性",
    "harm": "害・安全性", "japan": "日本の扱い", "gl_compare": "ガイドライン比較",
    "evidence_timeline": "エビデンス年表", "mechanism": "機序", "course": "臨床経過", "dx": "診断基準",
    "ddx": "鑑別", "epi": "疫学", "tx_overview": "治療の概観", "dose": "用法・用量", "test_char": "検査特性",
    "appraisal": "批判的吟味", "counter": "対立見解・反証", "history": "用語の由来・旧称",
    "unreached": "未取得の一次情報", "sources": "出典の詳細", "revisions": "版履歴",
}
FIXED_MODULES = ("sources", "revisions")
CATALOG_ORDER = list(CATALOG)


def module_dir(mid: str) -> str:
    """URL directory of a module page (the site builder accepts [a-z0-9-] only)."""
    return mid.replace("_", "-")


def module_title(mid: str, body: dict | None = None) -> str:
    mod = ((body or {}).get("modules") or {}).get(mid) or {}
    return mod.get("title") or CATALOG.get(mid, {}).get("title") or mid


# ---------------------------------------------------------------------------
# Type definition adapters (templates/types/*.toml, WP-M1-04)
# ---------------------------------------------------------------------------

_REQUIRED_WORDS = {"required", "必須", "always", "true", "yes"}
_OPTIONAL_WORDS = {"optional", "任意", "false", "no"}
# Slot IDs used by templates/types/*.toml (WP-M1-04) -> draft slot names.
SLOT_ALIASES = {"uncertainty": "caveats", "detail_cards": "cards", "conclusion_box": "conclusion",
                "japan": "japan_box", "key_number": "key_numbers"}
# REQ 7.2 / R-4-7: these can never be relaxed by a type definition.
ALWAYS_REQUIRED = ("conclusion", "summary", "caveats", "sources")


def _level(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("requirement", "required", "status", "level", "rule", "mode"):
            if key in value:
                return _level(value[key])
        return "optional"
    if isinstance(value, bool):
        return "required" if value else "optional"
    text = str(value).strip().lower()
    if text in _REQUIRED_WORDS:
        return "required"
    if text in _OPTIONAL_WORDS:
        return "optional"
    return "conditional"


def slot_rules(type_def: dict | None) -> dict[str, str]:
    """slot -> required | optional | conditional (conditional = required only when content exists)."""
    td = type_def or {}
    raw = td.get("slots") or td.get("top_slots") or (td.get("article_top") or {}).get("slots") or {}
    if isinstance(raw, list):
        raw = {r.get("id") or r.get("slot"): r for r in raw if isinstance(r, dict)}
    raw = {SLOT_ALIASES.get(k, k): v for k, v in (raw or {}).items()}
    rules = {"conclusion": "required", "glossary": "conditional", "summary": "required",
             "key_numbers": "optional", "japan_box": "optional", "caveats": "required",
             "cards": "conditional", "sources": "required"}
    for slot, value in (raw or {}).items():
        if slot in rules:
            rules[slot] = _level(value)
    for slot in ALWAYS_REQUIRED:
        rules[slot] = "required"
    return rules


def module_rules(type_def: dict | None) -> tuple[list[str], dict[str, str]]:
    """(standard module IDs, {conditional module ID: adoption condition})."""
    td = type_def or {}
    standard: list[str] = list(td.get("standard_modules") or [])
    conditional: dict[str, str] = {}
    cond = td.get("conditional_modules") or {}
    if isinstance(cond, list):
        for item in cond:
            if isinstance(item, dict):
                conditional[item.get("id") or item.get("module")] = str(item.get("condition", ""))
            else:
                conditional[str(item)] = ""
    else:
        conditional.update({k: (v.get("condition", "") if isinstance(v, dict) else str(v)) for k, v in cond.items()})
    mods = td.get("modules") or {}
    if isinstance(mods, list):
        mods = {(m.get("id") or m.get("module")): m for m in mods if isinstance(m, dict)}
    for mid, value in mods.items():
        if mid in ("standard", "conditional") and isinstance(value, list):
            (standard.extend(value) if mid == "standard" else conditional.update({v: "" for v in value}))
            continue
        level = value
        condition = ""
        if isinstance(value, dict):
            level = (value.get("use") or value.get("level") or value.get("kind") or value.get("status")
                     or value.get("mark") or "")
            condition = str(value.get("condition") or value.get("when") or "")
        level = str(level).strip().lower()
        if level in ("standard", "●", "required", "fixed"):
            standard.append(mid)
        elif level in ("conditional", "○", "optional"):
            conditional[mid] = condition
    standard = [m for i, m in enumerate(standard) if m and m not in standard[:i]]
    return standard, {k: v for k, v in conditional.items() if k and k not in standard}


def type_name(type_def: dict | None, type_id: str) -> str:
    td = type_def or {}
    return str(td.get("name") or td.get("name_ja") or td.get("label") or type_id)


def is_provisional(type_def: dict | None) -> bool:
    td = type_def or {}
    return td.get("status") in ("provisional", "仮") or td.get("provisional") is True


# ---------------------------------------------------------------------------
# Module planning (S7)
# ---------------------------------------------------------------------------

def select_claims(mid: str, claims: Iterable[dict], ckg: Any) -> list[dict]:
    fn = CATALOG.get(mid, {}).get("select")
    if fn is None:
        return []
    return [c for c in claims if fn(c, ckg)]


def plan_modules(type_def: dict | None, claims: list[dict], ckg: Any,
                 unreached_count: int) -> tuple[list[str], list[dict]]:
    """(adopted module IDs in catalog order, rejected standard modules with reasons)."""
    standard, conditional = module_rules(type_def)
    adopted, rejected = set(), []
    for mid in standard + list(conditional):
        is_standard = mid in standard
        if mid in FIXED_MODULES or mid == "unreached":
            continue
        if mid not in CATALOG:
            if is_standard:
                rejected.append({"module": mid, "reason": "このモジュールはまだ実装されていない（M1 の範囲外）"})
            continue
        if select_claims(mid, claims, ckg):
            adopted.add(mid)
        elif is_standard:
            rejected.append({"module": mid, "reason": f"必要な情報（{CATALOG[mid]['needs']}）が調査で得られなかった"})
    if unreached_count > 0:
        adopted.add("unreached")
    adopted.update(FIXED_MODULES)
    order = {m: i for i, m in enumerate(CATALOG_ORDER)}
    return sorted(adopted, key=lambda m: order[m]), rejected


# ---------------------------------------------------------------------------
# Display helpers
# ---------------------------------------------------------------------------

def value_text(numeric: dict) -> str:
    """Plain text of a numeric payload (used for the disagree caveat, both values)."""
    from .draft import format_number
    if not numeric:
        return D.UNKNOWN
    parts = []
    if numeric.get("measure"):
        parts.append(str(numeric["measure"]))
    if numeric.get("value") is not None:
        parts.append(format_number(numeric["value"]))
    if numeric.get("ci_low") is not None and numeric.get("ci_high") is not None and parts:
        parts[-1] += f"（{format_number(numeric['ci_low'])}–{format_number(numeric['ci_high'])}）"
    if numeric.get("unit"):
        parts.append(str(numeric["unit"]))
    return " ".join(parts) or D.UNKNOWN


def misread_flags(claim: dict) -> list[str]:
    """R-9-4: misreading-prone conditions shown next to the number."""
    m = claim.get("misread") or {}
    na = {"not_applicable", "overall", "全体", "none", "no", "なし", "該当なし", "itt", "final", "最終",
          "clinical", "臨床", "prespecified", "事前規定"}

    def val(key):
        return str(m.get(key) or "").strip().lower()

    flags = []
    overall = {"not_applicable", "overall", "全体", "全体集団", "none", "no", "なし", "該当なし"}
    if val("subgroup") and val("subgroup") not in overall:
        flags.append("サブグループ解析")
    aset = val("analysis_set")
    if aset in ("pp", "per_protocol", "per-protocol", "per protocol") or "per-protocol" in aset or aset.startswith("pp"):
        flags.append("PP 解析")
    if "surrogate" in val("endpoint_kind") or "代替" in val("endpoint_kind"):
        flags.append("代替エンドポイント")
    pre = val("prespecified")
    if "post" in pre or "事後" in pre:
        flags.append("post-hoc 解析")
    inter = val("interim")
    if ("interim" in inter or "中間" in inter) and inter not in na:
        flags.append("中間解析")
    return flags


def is_computed(claim: dict) -> bool:
    return any(r.get("type") == "derived_from" for r in claim.get("relations", []) or [])


def number_row(claim: dict, rc: Any) -> dict:
    """Display data of one key_number claim (value, CI, unit, arms)."""
    num = claim.get("numeric") or {}
    cid = claim["id"]
    row = {"claim_id": cid, "measure": num.get("measure") or "", "withheld": D.is_disagree(claim),
           "value": Markup(""), "ci": Markup(""), "unit": num.get("unit") or "",
           "follow_up": num.get("follow_up") or "", "arms": [], "flags": misread_flags(claim),
           "stage": "", "quantities": []}
    if row["withheld"]:
        return row
    row["value"] = rc.number(cid, "numeric.value")
    # D-67: every quantity carries its own label; a converted value shows the source wording.
    parts = NP.composite_parts(num)
    if parts:
        row["value"] = Markup("、").join(
            escape(p["label"] + " ") + _part_html(cid, p, rc) for p in parts)
        if NP.unit_is_composite(num, len(parts)):
            row["unit"] = ""
        row["arms_in_value"] = NP.labels_from_arms(num)
    elif num.get("source_expression") and NP.convert(str(num["source_expression"])) is not None:
        row["value"] = (Markup("{0}（原文の表記。{1}: ").format(num["source_expression"], num.get("conversion") or "換算")
                        + rc.number(cid, "numeric.value") + escape((" " + row["unit"]) if row["unit"] else "")
                        + Markup("）"))
        row["unit"] = ""
    row["stage"] = NP.stage_label(num.get("stage"))
    row["quantities"] = []
    for q in NP.quantities(num):
        notes = [x for x in (NP.stage_label(q.get("stage")), str(q.get("analysis_set") or "").strip()) if x]
        if str(q.get("reason") or "").strip():
            notes.append("理由: " + str(q["reason"]).strip())
        row["quantities"].append({"label": str(q["label"]).strip(), "unit": str(q.get("unit") or "").strip(),
                                  "html": rc.number(cid, f"numeric.quantities.{q['index']}.value"),
                                  "note": "、".join(notes)})
    if num.get("ci_low") is not None and num.get("ci_high") is not None:
        level = num.get("ci_level")
        from .draft import format_number
        prefix = f"{format_number(level * 100 if isinstance(level, float) and level < 1 else level)}% " if level else ""
        row["ci"] = escape(prefix + "CI ") + rc.number(cid, "numeric.ci")
    for i, arm in enumerate(num.get("arms") or []):
        parts = []
        if arm.get("events") is not None and arm.get("total") is not None:
            parts.append(rc.number(cid, f"numeric.arms.{i}.events") + Markup("/") +
                         rc.number(cid, f"numeric.arms.{i}.total"))
        if arm.get("rate") is not None:
            parts.append(Markup("率 ") + rc.number(cid, f"numeric.arms.{i}.rate"))
        if parts and not row.get("arms_in_value"):
            row["arms"].append({"label": arm.get("label", ""), "html": Markup("、").join(parts)})
    return row


def _part_html(cid: str, part: dict, rc: Any) -> Markup:
    """A composite-value part with each number as a ``numeric.value_part.<i>`` reference."""
    out, pos, k = Markup(""), 0, part["first"]
    text = part["text"]
    for m in NP._NUM_RE.finditer(text):
        out += escape(text[pos:m.start()]) + rc.number(cid, f"numeric.value_part.{k}")
        pos, k = m.end(), k + 1
    return out + escape(text[pos:])


def value_html(claim: dict, rc: Any, *, unit: bool = False) -> Markup:
    """Value (labelled parts / source wording / quantities) of a numeric claim, for machine tables."""
    row = number_row(claim, rc)
    if row["withheld"]:
        return escape("（数値は二重抽出で不一致のため非表示）")
    out = row["value"] + (escape(" " + row["unit"]) if unit and row["unit"] else Markup(""))
    if row["stage"]:
        out += escape(f"（段階: {row['stage']}）")
    if row["quantities"]:
        out += Markup("<br>内訳: ") + Markup("／").join(
            escape(q["label"] + " ") + q["html"] + escape((" " + q["unit"]) if q["unit"] else "")
            + escape(f"（{q['note']}）" if q["note"] else "") for q in row["quantities"])
    return out


def has_arm_absolute(claim: dict) -> bool:
    for arm in (claim.get("numeric") or {}).get("arms") or []:
        if arm.get("rate") is not None or (arm.get("events") is not None and arm.get("total") is not None):
            return True
    return False


def key_number_details(block: dict, rc: Any) -> Markup:
    rows = []
    for claim in rc.claims(block.get("claim_ids", [])):
        if claim.get("claim_type") != "key_number":
            continue
        row = number_row(claim, rc)
        absolute = []
        absolute_note = ""
        if is_relative(claim):
            for ac in rc.claims(block.get("absolute_claim_ids", []) or []):
                arow = number_row(ac, rc)
                origin = []
                if is_computed(ac):
                    for rel in ac.get("relations", []) or []:
                        if rel.get("type") == "derived_from":
                            src = rc.claim(rel["claim_id"])
                            if src:
                                origin.append(Markup("{0}").format(src.get("text", ""))
                                              + rc.cite([src["id"]], individual=True))
                absolute.append({"row": arow, "computed": is_computed(ac),
                                 "origin": Markup("、").join(origin),
                                 "cites": rc.cite([ac["id"]], individual=True)})
            if not absolute and not has_arm_absolute(claim) and block.get("absolute_unavailable"):
                absolute_note = "絶対値は原典に記載なし"
        # D-68: on the top page a key number is cited right after the number itself.
        cites = rc.cite([claim["id"]], individual=True) if getattr(rc, "defer", False) else Markup("")
        rows.append({"row": row, "absolute": absolute, "absolute_note": absolute_note,
                     "relative": is_relative(claim), "cites": cites})
    if not rows:
        return Markup("")
    return rc.render("key_number.html", rows=rows)


def source_link(src: dict) -> str:
    ids = src.get("identifiers") or {}
    if ids.get("url"):
        return ids["url"]
    if ids.get("doi"):
        return "https://doi.org/" + ids["doi"]
    if ids.get("pmid"):
        return "https://pubmed.ncbi.nlm.nih.gov/" + str(ids["pmid"]) + "/"
    return ""


# ---------------------------------------------------------------------------
# Figures: fallback tables (used while harness.figures is unavailable)
# ---------------------------------------------------------------------------

def _claim_cell(c: dict, rc: Any) -> Markup:
    return escape(c.get("text", "")) + rc.cite([c["id"]])


def fallback_table(kind: str, claims: list[dict], rc: Any) -> Markup:
    if kind == "effect_chart":
        columns = ["アウトカム", "指標", "値", "信頼区間", "単位"]
        rows = []
        for c in claims:
            r = number_row(c, rc)
            rows.append([_claim_cell(c, rc), escape(r["measure"]), r["value"], r["ci"], escape(r["unit"])])
    elif kind == "criteria_flowchart":
        columns = ["群", "順序", "項目", "判定"]
        rows = []
        for c in sorted(claims, key=lambda x: ((x.get("criteria_item") or {}).get("group", ""),
                                               (x.get("criteria_item") or {}).get("order", 0), x["id"])):
            ci = c.get("criteria_item") or {}
            rows.append([escape(ci.get("group", "")), escape(str(ci.get("order", ""))),
                         _claim_cell(c, rc), escape(ci.get("logic", ""))])
    else:
        columns = ["国内", "海外"]
        jp = [c for c in claims if c.get("jurisdiction") == "JP"]
        intl = [c for c in claims if c.get("jurisdiction") != "JP"]
        rows = []
        for i in range(max(len(jp), len(intl))):
            rows.append([_rec_cell(jp[i], rc) if i < len(jp) else escape("（記載なし）"),
                         _rec_cell(intl[i], rc) if i < len(intl) else escape("（記載なし）")])
    return rc.render("table.html", table={"caption": "", "columns": columns, "rows": rows, "cls": "fig-table"})


def _rec_cell(c: dict, rc: Any) -> Markup:
    rec = c.get("recommendation") or {}
    bits = [D.DIRECTION_LABELS.get(rec.get("direction"), "")]
    if rec.get("strength"):
        bits.append(f"強さ: {rec['strength']}")
    if rec.get("issuer"):
        bits.append(str(rec["issuer"]))
    meta = "（" + "・".join(b for b in bits if b) + "）" if any(bits) else ""
    return escape(c.get("text", "") + meta) + rc.cite([c["id"]])


# ---------------------------------------------------------------------------
# Machine part of each module page
# ---------------------------------------------------------------------------

def _table(rc: Any, columns: list[str], rows: list[list], caption: str = "") -> Markup:
    return rc.render("table.html", table={"caption": caption, "columns": columns, "rows": rows, "cls": ""})


def _page_claims(mid: str, rc: Any) -> list[dict]:
    return select_claims(mid, rc.claims(rc.page_claim_ids(mid)), rc.ckg)


def _m_pico(rc):
    claims = _page_claims("pico", rc)
    labels = {"population": "P（対象）", "intervention": "I（介入）", "comparator": "C（比較）", "outcome": "O（アウトカム）"}
    rows = []
    for role, label in labels.items():
        ents: dict[str, list] = {}
        for c in claims:
            for e in c.get("entities", []) or []:
                if e.get("role") == role:
                    ents.setdefault(e["entity_id"], []).append(c["id"])
        for eid, cids in sorted(ents.items()):
            rows.append([escape(label), escape(rc.entity_name(eid)),
                         Markup("<br>").join(_claim_cell(rc.claim(i), rc) for i in cids)])
        if not ents:
            rows.append([escape(label), escape("（該当なし）"), escape("")])
    return _table(rc, ["要素", "内容", "根拠となる主張"], rows)


def _m_trials(rc):
    claims = _page_claims("trials", rc)
    groups: dict[str, list[dict]] = {}
    for c in claims:
        for e in c.get("entities", []) or []:
            ent = rc.ckg.get("entity", e["entity_id"]) or {}
            if ent.get("entity_type") == "trial":
                groups.setdefault(e["entity_id"], []).append(c)
                break
    rows = []
    for eid, cs in sorted(groups.items(), key=lambda kv: (rc.entity_name(kv[0]), kv[0])):
        pops = sorted({c.get("population", "") for c in cs if c.get("population")})
        rows.append([escape(rc.entity_name(eid)), escape("、".join(pops)),
                     Markup("<br>").join(_claim_cell(c, rc) for c in cs)])
    return _table(rc, ["試験", "対象", "結果"], rows)


def _has_figure(mid: str, kind: str, rc) -> bool:
    blocks = ((rc.body.get("modules") or {}).get(mid) or {}).get("blocks") or []
    return any(b.get("type") == "figure" and b.get("figure") == kind for b in blocks)


def _m_effect(rc):
    if _has_figure("effect", "effect_chart", rc):
        return Markup("")
    claims = _page_claims("effect", rc)
    return rc.figure("effect_chart", claims, "効果量（アウトカム別）")


def _m_harm(rc):
    claims = _page_claims("harm", rc)
    rows = []
    for c in claims:
        kind = "禁忌" if c.get("claim_type") == "contraindication" else ("重大な害" if c.get("severe") else "害")
        num = c.get("numeric") or {}
        freq = value_html(c, rc) if num.get("value") is not None else escape("—")
        rows.append([escape(kind), _claim_cell(c, rc), freq])
    return Markup('<div class="harm">') + _table(rc, ["種類", "内容", "頻度など"], rows) + Markup("</div>")


def _m_japan(rc):
    claims = _page_claims("japan", rc)
    labels = {"regulatory_jp": "承認", "recommendation": "ガイドライン", "dosage": "添付文書の用量",
              "insurance": "保険", "uncertainty": "記載なし・不確実", "criteria_item": "日本の基準",
              "definition": "定義"}
    rows = [[escape(labels.get(c.get("claim_type"), c.get("claim_type", ""))), _claim_cell(c, rc)] for c in claims]
    return _table(rc, ["区分", "内容"], rows)


def _m_gl_compare(rc):
    if _has_figure("gl_compare", "guideline_compare", rc):
        return Markup("")
    claims = _page_claims("gl_compare", rc)
    return rc.figure("guideline_compare", claims, "国内と海外の推奨（平均化しない）")


def _m_counter(rc):
    claims = _page_claims("counter", rc)
    rows = []
    for c in claims:
        targets = [rc.claim(r["claim_id"]) for r in c.get("relations", []) or [] if r.get("type") == "contradicts"]
        rows.append([_claim_cell(c, rc), Markup("<br>").join(_claim_cell(t, rc) for t in targets if t),
                     escape(D.certainty_text(c))])
    return _table(rc, ["反対の知見", "反する主張", "確実性"], rows)


def _m_dx(rc):
    claims = _page_claims("dx", rc)
    fig = Markup("") if _has_figure("dx", "criteria_flowchart", rc) else         rc.figure("criteria_flowchart", claims, "判定の流れ")
    items = fallback_table("criteria_flowchart", claims, rc)
    return fig + Markup('<section class="dx-items"><h2>項目表</h2>') + items + Markup("</section>")


def _m_history(rc):
    claims = _page_claims("history", rc)
    rows = []
    for ref in rc.article.get("entities", []) or []:
        if ref.get("role") != "subject":
            continue
        ent = rc.ckg.get("entity", ref["entity_id"]) or {}
        for a in sorted(ent.get("aliases", []) or [], key=lambda a: (a.get("alias_type", ""), a.get("text", ""))):
            if a.get("alias_type") in ("former", "abbr", "en"):
                label = {"former": "旧称", "abbr": "略称", "en": "英語名"}[a["alias_type"]]
                rows.append([escape(label), escape(a.get("text", ""))])
    out = _table(rc, ["種類", "名称"], rows) if rows else Markup("")
    if claims:
        out += Markup("<ul>") + Markup("").join(Markup("<li>") + _claim_cell(c, rc) + Markup("</li>")
                                                for c in claims) + Markup("</ul>")
    return out


def _m_test_char(rc):
    claims = _page_claims("test_char", rc)
    rows = []
    for c in claims:
        r = number_row(c, rc)
        rows.append([_claim_cell(c, rc), escape(r["measure"]), r["value"], r["ci"]])
    return _table(rc, ["項目", "指標", "値", "信頼区間"], rows)


REASON_LABELS = {"paywalled": "有料", "member_only": "会員限定", "broken_link": "リンク切れ",
                 "unsupported_format": "形式未対応"}


def _m_unreached(rc):
    aid = rc.article.get("id")
    recs = [rc.ckg.track(r) for r in rc.ckg.iter("unreached_source") if aid in (r.get("article_ids") or [])]
    items = []
    for r in recs:
        src = rc.ckg.get("source", r.get("source_id")) or {}
        items.append({"title": src.get("title") or r.get("link", ""), "link": r.get("link", ""),
                      "reason": REASON_LABELS.get(r.get("reason"), r.get("reason", "")),
                      "why": r.get("why_promising", "")})
    return rc.render("unreached.html", items=items)


def _m_sources(rc):
    numbers = {c["source_version_id"]: c["n"] for c in rc.article.get("citations", []) or []}
    sv_ids = list(dict.fromkeys(list(numbers) + list(rc.article.get("pinned_source_versions", []) or [])))
    sv_ids.sort(key=lambda s: (numbers.get(s, 10 ** 9), s))
    rows = []
    for sv_id in sv_ids:
        sv = rc.ckg.get("source_version", sv_id)
        if not sv:
            continue
        src = D.source_of(sv, rc.ckg) or {}
        link = source_link(src)
        title = escape(src.get("title", D.UNKNOWN))
        if link:
            title = Markup('<a href="{0}">{1}</a>').format(link, src.get("title", D.UNKNOWN))
        rows.append([escape(str(numbers.get(sv_id, "—"))), title, escape(sv.get("version_label", "")),
                     escape(D.date_of(sv.get("published_date")) or D.UNKNOWN),
                     escape(D.date_of(sv.get("retrieved_at"))), escape(D.freshness_label(sv)[1]),
                     escape(D.TIER_LABELS.get(src.get("tier"), src.get("tier", "")))])
    return Markup('<div class="sources">') + _table(
        rc, ["番号", "出典", "版", "発行日", "取得日", "鮮度", "ティア"], rows) + Markup("</div>")


TRIGGER_LABELS = {"new": "新規", "correction": "訂正", "refresh": "鮮度更新", "batch": "バッチ",
                  "template": "型テンプレ変更"}


def _m_revisions(rc):
    aid = rc.article.get("id")
    revs = sorted((rc.ckg.track(r) for r in rc.ckg.iter("revision") if r.get("article_id") == aid),
                  key=lambda r: (r.get("version", 0), r["id"]))
    rows = [[escape(str(r.get("version", ""))), escape(D.date_of(r.get("date"))),
             escape(TRIGGER_LABELS.get(r.get("trigger"), r.get("trigger", ""))), escape(r.get("summary", ""))]
            for r in revs]
    return _table(rc, ["版", "日付", "契機", "要旨"], rows)


MACHINE = {"pico": _m_pico, "trials": _m_trials, "effect": _m_effect, "harm": _m_harm,
           "japan": _m_japan, "gl_compare": _m_gl_compare, "counter": _m_counter, "dx": _m_dx,
           "history": _m_history, "test_char": _m_test_char, "unreached": _m_unreached,
           "sources": _m_sources, "revisions": _m_revisions}


def render_machine(mid: str, rc: Any) -> Markup:
    fn = MACHINE.get(mid)
    return fn(rc) if fn else Markup("")
