"""Double extraction of decisive key numbers and the D-10 reconciliation (R-9-5〜R-9-7).

The second extractor (role `second_extract`, a different model family) gets the
same source text and only a description of *which* quantity to read (outcome,
intervention, comparison, measure kind, population). It never sees the first
value: `target_description` masks any number equal to the first value or CI.

`compare` matches value, comparison operator, CI, unit, measure kind and
analysis set (WP-M2-10; the word lists and windows are data in ``rules.toml``):
- the value is parsed into (operator, number[s], unit): 「90以上」 is ``>= 90``,
  「p=0.046」 is ``0.046``, 「1～10」 is the range 1..10, 「90%」 carries the unit %;
  an operator word in the unit field (「%以上」) counts as the operator;
- operator: both stated and different -> differ (「90以上」 vs 「90以下」). One side
  without one: the operator written next to the number in the evidence snippets
  decides. Confirmed -> agree (the stated side is right); the snippets show the
  number and no operator anywhere -> machine_resolved to the side without one;
  otherwise differ;
- unit: both stated and different -> differ. One side blank: a unit right after
  the number in the snippets (「−3.51 点」) -> agree; a unit that does not occur in
  the snippets at all is the extractor's addition -> machine_resolved to the
  blank side; otherwise differ. Parenthetical notes (「mg（単位は本文に明記なし）」)
  are not part of the unit;
- CI given on one side only counts, except when it merely restates the bounds of
  a range value (「1～10」 with CI 1–10);
- measure names count only when both name a known kind and the kinds are
  disjoint (HR vs OR). Wording (「オッズ比（OR）」 vs 「OR」, 「平均差（MD）」 vs
  「Mean difference (MD)」) and labels naming no known kind are not counted;
- analysis sets count when both are stated (ITT vs PP).

Outcome:
- nothing counted differs                     -> agree (or machine_resolved when a
  blank side was right); ``adopt_fields`` are the second extraction's values the
  record takes (e.g. the unit 「点」 the first extraction left blank)
- only value/CI differ and exactly one side's numbers all occur in the evidence
  snippets (util.number_in_text)              -> machine_resolved (that side adopted)
- otherwise                                   -> disagree (both values kept)
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from typing import Any, NamedTuple

from harness import util
from harness.extract import rules as R

NUMERIC_FIELDS = ("value", "ci_low", "ci_high")
CATEGORICAL_FIELDS = ("unit", "measure", "analysis_set")

_MEASURES = {
    "hr": "HR", "hazardratio": "HR", "ハザード比": "HR",
    "rr": "RR", "riskratio": "RR", "relativerisk": "RR", "相対リスク": "RR", "リスク比": "RR",
    "or": "OR", "oddsratio": "OR", "オッズ比": "OR",
    "ard": "ARD", "rd": "ARD", "riskdifference": "ARD", "absoluteriskdifference": "ARD",
    "絶対リスク差": "ARD", "リスク差": "ARD", "absoluteriskreduction": "ARR", "arr": "ARR",
    "絶対リスク減少": "ARR",
    "nnt": "NNT", "numberneededtotreat": "NNT", "治療必要数": "NNT",
    "nnh": "NNH", "numberneededtoharm": "NNH", "害必要数": "NNH",
    "sensitivity": "SENS", "感度": "SENS", "specificity": "SPEC", "特異度": "SPEC",
    "lr+": "LR+", "positivelikelihoodratio": "LR+", "陽性尤度比": "LR+",
    "lr-": "LR-", "negativelikelihoodratio": "LR-", "陰性尤度比": "LR-",
    "md": "MD", "meandifference": "MD", "平均差": "MD",
    "smd": "SMD", "standardizedmeandifference": "SMD", "標準化平均差": "SMD",
    "eventrate": "RATE", "rate": "RATE", "事象率": "RATE", "発生率": "RATE", "incidence": "RATE",
}
# WP-M2-10: kinds recognised inside longer measure labels (「診断特異度の目標閾値」).
_MEASURE_KINDS = dict(_MEASURES, **{
    "wmd": "MD", "weightedmeandifference": "MD", "平均加重差": "MD", "加重平均差": "MD",
    "pvalue": "P", "p値": "P",
    "threshold": "THRESHOLD", "cutoff": "THRESHOLD", "閾値": "THRESHOLD", "カットオフ": "THRESHOLD",
})
_ANALYSIS = {
    "itt": "ITT", "intentiontotreat": "ITT", "intenttotreat": "ITT", "fullanalysisset": "ITT", "fas": "ITT",
    "mitt": "mITT", "modifiedintentiontotreat": "mITT",
    "pp": "PP", "perprotocol": "PP", "pps": "PP", "perprotocolset": "PP",
    "astreated": "as_treated", "safety": "safety", "safetyset": "safety",
    "notreported": "not_reported", "notapplicable": "not_applicable",
}


def _key(text: Any) -> str:
    s = unicodedata.normalize("NFKC", str(text)).casefold()
    return re.sub(r"[\s_\-–—()（）]", "", s)


def canonical_measure(measure: Any) -> str | None:
    if measure in (None, ""):
        return None
    k = _key(measure)
    return _MEASURES.get(k, k)


def measure_kinds(measure: Any) -> set[str]:
    """Known measure kinds named in a label (longest names first; short ASCII names as whole words)."""
    if measure in (None, ""):
        return set()
    s = unicodedata.normalize("NFKC", str(measure)).casefold()
    k = _key(s)
    found: set[str] = set()
    for name in sorted(_MEASURE_KINDS, key=len, reverse=True):
        if name.isascii() and len(name) <= 4:
            continue
        if name in k:
            found.add(_MEASURE_KINDS[name])
            k = k.replace(name, "#")
    for token in re.findall(r"[a-z]+[+\-]?", s):
        if len(token) <= 4 and token in _MEASURE_KINDS:
            found.add(_MEASURE_KINDS[token])
        elif token[-1:] in "+-" and token[:-1] in _MEASURE_KINDS and len(token[:-1]) <= 4:
            found.add(_MEASURE_KINDS[token[:-1]])
    return found


def canonical_analysis(value: Any) -> str | None:
    if value in (None, "", "not_reported", "not_applicable"):
        return None  # "not stated" does not contradict a stated set
    k = _key(value)
    return _ANALYSIS.get(k, k)


def _unit_core(unit: Any) -> str:
    """The unit without parenthetical notes (「mg（単位は本文に明記なし）」 -> 「mg」)."""
    s = unicodedata.normalize("NFKC", str(unit or ""))
    s = re.sub(r"[(（][^()（）]*[)）]", "", s)
    return s.strip()


def canonical_unit(unit: Any) -> str | None:
    if unit in (None, ""):
        return None
    k = _key(_unit_core(unit))
    if not k:
        return None
    return {"percent": "%", "パーセント": "%", "人年": "personyears", "personyear": "personyears"}.get(k, k)


def _as_float(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    try:
        return float(unicodedata.normalize("NFKC", str(v)).replace(",", "").replace("−", "-").strip())
    except ValueError:
        return None


def _num_equal(a: Any, b: Any) -> bool:
    if a is None and b is None:
        return True
    fa, fb = _as_float(a), _as_float(b)
    if fa is not None and fb is not None:
        return math.isclose(fa, fb, rel_tol=1e-9, abs_tol=1e-12)
    if fa is None and fb is None and a is not None and b is not None:
        return _key(a) == _key(b)
    return False


# ---------------------------------------------------------------------------
# value parsing: operator, number(s), unit
# ---------------------------------------------------------------------------

class Parsed(NamedTuple):
    op: str | None                  # "<=", ">=", "<", ">" or None
    nums: tuple[float, ...] | None  # (value,) or (low, high) for a range; None if not parseable
    unit: str | None                # unit written inside the value string


def _rules() -> dict:
    return R.section("reconcile")


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKC", text)
    return s.replace("−", "-").replace("–", "-").replace("—", "-")


def _lookup(table: dict, word: str) -> str | None:
    return table.get(word) or table.get(word.lower())


_NUM = r"[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-+]?\d+(?:\.\d+)?"


def _alternation(words) -> str:
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


def split_unit_operator(unit: Any) -> tuple[str | None, str | None]:
    """(unit without a trailing operator word, operator) of a unit field such as 「%以上」."""
    if unit in (None, ""):
        return None, None
    u = _norm(str(unit)).strip()
    suffix = _rules().get("operator_suffix_words", {})
    if suffix:
        m = re.search(r"\s*(" + _alternation(suffix) + r")\s*$", u, re.I)
        if m:
            return (u[:m.start()].strip() or None), _lookup(suffix, m.group(1))
    return u, None


def parse_value(value: Any, unit_field: Any = None) -> Parsed:
    """(operator, numbers, unit) of a value; an operator word in the unit field counts too."""
    rules = _rules()
    symbols = rules.get("operator_symbols", {})
    prefix_words = rules.get("operator_prefix_words", {})
    suffix_words = rules.get("operator_suffix_words", {})
    _, op_from_unit = split_unit_operator(unit_field)
    if value is None or isinstance(value, bool):
        return Parsed(op_from_unit, None, None)
    if isinstance(value, (int, float)):
        return Parsed(op_from_unit, (float(value),) if math.isfinite(value) else None, None)
    s = _norm(str(value)).strip()
    pre = _alternation(list(symbols) + ["="] + list(prefix_words))
    rx = re.compile(r"^(?:p\s*(?=[=<>≤≥≦≧]))?(?P<pre>" + pre + r")?\s*(?P<a>" + _NUM + r")"
                    r"(?:\s*(?:~|〜|-|to|から)\s*(?P<b>" + _NUM + r"))?\s*(?P<rest>.*?)\s*$", re.I)
    m = rx.match(s)
    if not m:
        return Parsed(op_from_unit, None, None)
    op = None
    if m.group("pre") and m.group("pre") != "=":
        op = _lookup(symbols, m.group("pre")) or _lookup(prefix_words, m.group("pre"))
    rest = m.group("rest")
    if suffix_words and rest:
        sm = re.search(r"(" + _alternation(suffix_words) + r")$", rest, re.I)
        if sm:
            op = op or _lookup(suffix_words, sm.group(1))
            rest = rest[:sm.start()].strip()
    if re.search(r"\d", rest):
        return Parsed(op or op_from_unit, None, None)
    nums = tuple(float(x.replace(",", "")) for x in (m.group("a"), m.group("b")) if x is not None)
    return Parsed(op or op_from_unit, nums, rest or None)


def _nums_equal(a: tuple[float, ...], b: tuple[float, ...]) -> bool:
    return len(a) == len(b) and all(math.isclose(x, y, rel_tol=1e-9, abs_tol=1e-12) for x, y in zip(a, b))


# ---------------------------------------------------------------------------
# evidence lookups (snippet texts)
# ---------------------------------------------------------------------------

_TOKEN_RE = util._NUM_RE  # same tokenizer as MC-2 / util.number_in_text


def number_spans(value: float, text: str) -> list[tuple[int, int]]:
    """Spans of `value` in the NFKC/dash-normalised `text` (same matching as util.number_in_text)."""
    norm = _norm(text)
    out = []
    # D-111: the same source-side tokens as util.number_in_text ("EDSS4.5 以上" included).
    for start, end, group in util.source_number_tokens(norm):
        token = group.replace(",", "")
        try:
            number = float(token)
        except ValueError:
            continue
        if number == value:
            out.append((start, end))
        elif value < 0 and number == -value and token[0] not in "+-":
            k = start - 1
            while k >= 0 and norm[k] in " \t":
                k -= 1
            if k >= 0 and norm[k] == "-":
                j = k - 1
                while j >= 0 and norm[j] in " \t":
                    j -= 1
                if j < 0 or not norm[j].isdigit():
                    out.append((k, end))
    return out


def _in_texts(value: float, texts: list[str]) -> bool:
    return any(number_spans(value, t) for t in texts)


def unit_after(unit: str, value: float, texts: list[str]) -> bool:
    """`unit` is written right after `value` (spaces allowed) in one of the texts."""
    gap = int(_rules().get("unit_gap", 2))
    want = _norm(unit).casefold()
    if not want:
        return False
    for t in texts:
        norm = _norm(t)
        for _, end in number_spans(value, t):
            after = norm[end:end + gap + len(want)]
            stripped = after.lstrip(" \t")
            if len(after) - len(stripped) <= gap and stripped.casefold().startswith(want):
                return True
    return False


def _unit_anywhere(unit: str, texts: list[str]) -> bool:
    want = _norm(unit).casefold()
    return bool(want) and any(want in _norm(t).casefold() for t in texts)


def operators_near(value: float, texts: list[str]) -> set[str]:
    """Comparison operators written next to `value` in the texts (before it, or after it and its unit)."""
    rules = _rules()
    symbols = rules.get("operator_symbols", {})
    prefix_words = rules.get("operator_prefix_words", {})
    suffix_words = rules.get("operator_suffix_words", {})
    before_n = int(rules.get("operator_before", 14))
    after_n = int(rules.get("operator_after", 14))
    unit_gap = int(rules.get("operator_unit_gap", 6))
    pre_rx = re.compile(r"(?:" + _alternation(list(symbols) + list(prefix_words)) + r")\s*$", re.I)
    suf_rx = re.compile(r"^\s*[^\s\d<>=]{0," + str(unit_gap) + r"}?\s*(" + _alternation(suffix_words) + r")",
                        re.I) if suffix_words else None
    found: set[str] = set()
    for t in texts:
        norm = _norm(t)
        for start, end in number_spans(value, t):
            m = pre_rx.search(norm[max(0, start - before_n):start])
            if m:
                op = _lookup(symbols, m.group(0).strip()) or _lookup(prefix_words, m.group(0).strip())
                if op:
                    found.add(op)
            if suf_rx:
                m = suf_rx.match(norm[end:end + after_n])
                if m:
                    op = _lookup(suffix_words, m.group(1))
                    if op:
                        found.add(op)
    return found


def _operator_anywhere(texts: list[str]) -> bool:
    rules = _rules()
    words = list(rules.get("operator_symbols", {})) + list(rules.get("operator_prefix_words", {})) + \
        list(rules.get("operator_suffix_words", {}))
    if not words:
        return False
    rx = re.compile(_alternation(words), re.I)
    return any(rx.search(_norm(t)) for t in texts)


def first_values(numeric: dict) -> dict:
    """The comparable view of a first-extraction numeric payload."""
    return {
        "measure": numeric.get("measure"), "value": numeric.get("value"),
        "ci_low": numeric.get("ci_low"), "ci_high": numeric.get("ci_high"),
        "ci_level": numeric.get("ci_level"), "unit": numeric.get("unit"),
        "analysis_set": numeric.get("analysis_set"),
    }


def second_values(output: dict) -> dict:
    return {k: output.get(k) for k in ("measure", "value", "ci_low", "ci_high", "ci_level", "unit", "analysis_set")}


# ---------------------------------------------------------------------------
# field-by-field reconciliation
# ---------------------------------------------------------------------------

def reconcile(first: dict, second: dict, evidence_texts: list[str] | None = None) -> dict:
    """Which fields really differ, which were settled from the snippets, which differences do not count.

    Returns {"fields": [...], "confirmed": {field: side}, "corrected": {field: side},
             "adopt_fields": {field: value}, "ignored": [...]}.
    ``confirmed``: one side was blank and the snippets show the other side's value (counts as agreement).
    ``corrected``: one side stated a unit/operator the snippets do not have; the blank side is right.
    ``adopt_fields``: the second extraction's values the record takes.
    """
    texts = [t for t in (evidence_texts or []) if t]
    fields: list[str] = []
    confirmed: dict[str, str] = {}
    corrected: dict[str, str] = {}
    adopt: dict[str, Any] = {}
    ignored: list[str] = []
    pa = parse_value(first.get("value"), first.get("unit"))
    pb = parse_value(second.get("value"), second.get("unit"))

    # value: the numbers only (the operator and the unit are compared separately)
    if pa.nums is not None and pb.nums is not None:
        value_same = _nums_equal(pa.nums, pb.nums)
    else:
        value_same = _num_equal(first.get("value"), second.get("value"))
    if not value_same:
        fields.append("value")
    anchor = pa.nums[0] if pa.nums else (pb.nums[0] if pb.nums else None)
    anchored = anchor is not None and _in_texts(anchor, texts)

    # operator
    if value_same and pa.nums is not None and pb.nums is not None and pa.op != pb.op:
        if pa.op and pb.op:
            fields.append("operator")
        else:
            stated, op = ("first", pa.op) if pa.op else ("second", pb.op)
            blank = "second" if stated == "first" else "first"
            near = operators_near(anchor, texts) if anchored else set()
            if near == {op}:
                confirmed["operator"] = stated
            elif anchored and not near and not _operator_anywhere(texts):
                corrected["operator"] = blank
            else:
                fields.append("operator")
            if confirmed.get("operator") == "second" or corrected.get("operator") == "second":
                adopt["value"] = second.get("value")
                if second.get("unit") not in (None, ""):
                    adopt["unit"] = second.get("unit")

    # unit: the unit field (without a trailing operator word), else a unit written inside the value
    ua_field, _ = split_unit_operator(first.get("unit"))
    ub_field, _ = split_unit_operator(second.get("unit"))
    ua_raw = ua_field if canonical_unit(ua_field) else pa.unit
    ub_raw = ub_field if canonical_unit(ub_field) else pb.unit
    ua, ub = canonical_unit(ua_raw), canonical_unit(ub_raw)
    if ua != ub:
        if ua and ub:
            fields.append("unit")
        else:
            stated, raw = ("first", ua_raw) if ua else ("second", ub_raw)
            blank = "second" if stated == "first" else "first"
            core = _unit_core(raw)
            if anchored and unit_after(core, anchor, texts):
                confirmed["unit"] = stated
            elif anchored and not _unit_anywhere(core, texts):
                corrected["unit"] = blank
            else:
                fields.append("unit")
            if confirmed.get("unit") == "second":
                adopt.setdefault("unit", second.get("unit") if canonical_unit(ub_field) else pb.unit)
            elif corrected.get("unit") == "second":
                adopt["unit"] = None

    # CI
    for f in ("ci_low", "ci_high"):
        a, b = first.get(f), second.get(f)
        if _num_equal(a, b):
            continue
        if (a is None) != (b is None):
            nums = pa.nums if a is not None else pb.nums
            bound = nums[0 if f == "ci_low" else 1] if nums and len(nums) == 2 else None
            if bound is not None and _num_equal(a if a is not None else b, bound):
                ignored.append(f)      # the CI only restates the bounds of a range value
                continue
        fields.append(f)

    # measure kind
    ka, kb = measure_kinds(first.get("measure")), measure_kinds(second.get("measure"))
    if ka and kb and not (ka & kb):
        fields.append("measure")
    elif _key(first.get("measure") or "") != _key(second.get("measure") or ""):
        ignored.append("measure")

    # analysis set
    a, b = canonical_analysis(first.get("analysis_set")), canonical_analysis(second.get("analysis_set"))
    if a is not None and b is not None and a != b:
        fields.append("analysis_set")
    return {"fields": fields, "confirmed": confirmed, "corrected": corrected,
            "adopt_fields": adopt, "ignored": ignored}


def differing_fields(first: dict, second: dict, evidence_texts: list[str] | None = None) -> list[str]:
    return reconcile(first, second, evidence_texts)["fields"]


def numbers_supported(values: dict, texts: list[str]) -> bool:
    """All non-null value/CI numbers occur as numeric strings in the evidence texts."""
    present = []
    for f in NUMERIC_FIELDS:
        v = values.get(f)
        if v is None:
            continue
        if f == "value" and not isinstance(v, (int, float)):
            parsed = parse_value(v)
            if parsed.nums is not None:
                present.extend(parsed.nums)
                continue
        present.append(v)
    if not present:
        return False
    return all(any(util.number_in_text(v, t) for t in texts) for v in present)


def _fmt(values: dict) -> str:
    ci = ""
    if values.get("ci_low") is not None or values.get("ci_high") is not None:
        ci = f" ({values.get('ci_low')}–{values.get('ci_high')})"
    unit = f" {values['unit']}" if values.get("unit") else ""
    aset = f" [{values['analysis_set']}]" if values.get("analysis_set") else ""
    return f"{values.get('measure')} {values.get('value')}{ci}{unit}{aset}"


_FIELD_JA = {"unit": "単位", "operator": "比較の向き（以上・以下など）"}
_SIDE_JA = {"first": "第1抽出", "second": "第2抽出"}


def _settled_note(rec: dict) -> str:
    parts = [f"{_FIELD_JA.get(f, f)}は根拠スニペットにあり{_SIDE_JA[side]}の記載で一致とみなす"
             for f, side in rec["confirmed"].items()]
    parts += [f"{_FIELD_JA.get(f, f)}は根拠スニペットに記載がないため{_SIDE_JA[side]}（記載なし）に合わせた"
              for f, side in rec["corrected"].items()]
    return "、".join(parts)


def compare(first: dict, second_output: dict, evidence_texts: list[str]) -> dict:
    """D-10 reconciliation.

    Returns {status, adopted ("first"|"second"|None), second_value, note, fields,
    adopt_fields, ignored}. `evidence_texts` are the verified snippet texts of both extractions.
    """
    second = second_values(second_output)
    if not second_output.get("found") or second.get("value") is None:
        return {"status": "disagree", "adopted": None, "second_value": second, "adopt_fields": {},
                "ignored": [], "fields": ["value"],
                "note": "第2抽出で該当する値が見つからない（第1抽出: " + _fmt(first) + "）"}
    rec = reconcile(first, second, evidence_texts)
    fields, adopt, ignored = rec["fields"], rec["adopt_fields"], rec["ignored"]
    settled = _settled_note(rec)
    pair = f"（第1: {_fmt(first)} / 第2: {_fmt(second)}）"
    base = {"second_value": second, "adopt_fields": adopt, "ignored": ignored, "fields": fields}
    if not fields:
        if rec["corrected"]:
            return dict(base, status="machine_resolved", adopted=None, note=f"D-10: 数字は一致。{settled}{pair}")
        if rec["confirmed"]:
            return dict(base, status="agree", adopted=None, note=f"D-10: 一致。{settled}{pair}")
        return dict(base, status="agree", adopted=None, note=None)
    if set(fields) <= set(NUMERIC_FIELDS):
        ok_first = numbers_supported(first, evidence_texts)
        ok_second = numbers_supported(second, evidence_texts)
        if ok_first != ok_second:
            side = "first" if ok_first else "second"
            extra = f"。{settled}" if settled else ""
            return dict(base, status="machine_resolved", adopted=side,
                        note=f"D-10: 根拠スニペット内の数字と機械照合し{_SIDE_JA[side]}の値を採用{extra}{pair}")
    return dict(base, status="disagree", adopted=None,
                note=f"D-10: 不一致（{', '.join(fields)}）。機械照合で決着せず{pair}")


def target_description(numeric: dict, *, extra_population: str | None = None) -> str:
    """What to extract, for the second extractor. Never contains the first value or CI."""
    secret: list[Any] = []
    for f in NUMERIC_FIELDS:
        v = numeric.get(f)
        if v is None:
            continue
        secret.append(v)
        if isinstance(v, str):          # 「90以上」「1～10」: hide the numbers inside it too
            secret.extend(parse_value(v).nums or ())

    def mask(text: Any) -> str | None:
        if text in (None, ""):
            return None
        s = str(text)
        for token in set(util.numbers_in(s)):
            if any(_num_equal(token, v) for v in secret):
                s = re.sub(r"(?<![\w.])" + re.escape(token) + r"(?![\w])", "＊", s)
        # Also hide numbers written with full-width digits or thousands separators.
        norm = unicodedata.normalize("NFKC", s)
        if norm != s and any(util.number_in_text(v, norm) for v in secret):
            s = mask(norm) or ""
        return s

    target = {
        "アウトカム": mask(numeric.get("outcome")),
        "介入": mask(numeric.get("intervention")),
        "比較": mask(numeric.get("comparison")),
        "指標の種類": mask(numeric.get("measure")),
        "対象集団": mask(numeric.get("population") or extra_population),
        "追跡期間": mask(numeric.get("follow_up")),
    }
    return json.dumps({k: v for k, v in target.items() if v}, ensure_ascii=False, indent=2)
