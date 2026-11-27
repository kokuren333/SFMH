"""Double extraction of decisive key numbers and the D-10 reconciliation (R-9-5〜R-9-7).

The second extractor (role `second_extract`, a different model family) gets the
same source text and only a description of *which* quantity to read (outcome,
intervention, comparison, measure kind, population). It never sees the first
value: `target_description` masks any number equal to the first value or CI.

`compare` matches value, CI, unit, measure kind and analysis set:
- all equal                                   -> agree
- only value/CI differ and exactly one side's numbers all occur in the evidence
  snippets (util.number_in_text)              -> machine_resolved (that side adopted)
- otherwise                                   -> disagree (both values kept)
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from typing import Any

from harness import util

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


def canonical_analysis(value: Any) -> str | None:
    if value in (None, "", "not_reported", "not_applicable"):
        return None  # "not stated" does not contradict a stated set
    k = _key(value)
    return _ANALYSIS.get(k, k)


def canonical_unit(unit: Any) -> str | None:
    if unit in (None, ""):
        return None
    k = _key(unit)
    return {"percent": "%", "パーセント": "%", "人年": "personyears", "personyear": "personyears"}.get(k, k)


def _as_float(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    try:
        return float(unicodedata.normalize("NFKC", str(v)).replace(",", "").strip())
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


def differing_fields(first: dict, second: dict) -> list[str]:
    out = [f for f in NUMERIC_FIELDS if not _num_equal(first.get(f), second.get(f))]
    if canonical_unit(first.get("unit")) != canonical_unit(second.get("unit")):
        out.append("unit")
    if canonical_measure(first.get("measure")) != canonical_measure(second.get("measure")):
        out.append("measure")
    a, b = canonical_analysis(first.get("analysis_set")), canonical_analysis(second.get("analysis_set"))
    if a is not None and b is not None and a != b:
        out.append("analysis_set")
    return out


def numbers_supported(values: dict, texts: list[str]) -> bool:
    """All non-null value/CI numbers occur as numeric strings in the evidence texts."""
    present = [values.get(f) for f in NUMERIC_FIELDS if values.get(f) is not None]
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


def compare(first: dict, second_output: dict, evidence_texts: list[str]) -> dict:
    """D-10 reconciliation.

    Returns {status, adopted ("first"|"second"|None), second_value, note, fields}.
    `evidence_texts` are the verified snippet texts of both extractions.
    """
    second = second_values(second_output)
    if not second_output.get("found") or second.get("value") is None:
        return {"status": "disagree", "adopted": None, "second_value": second,
                "fields": ["value"], "note": "第2抽出で該当する値が見つからない（第1抽出: " + _fmt(first) + "）"}
    fields = differing_fields(first, second)
    if not fields:
        return {"status": "agree", "adopted": None, "second_value": second, "fields": [], "note": None}
    if set(fields) <= set(NUMERIC_FIELDS):
        ok_first = numbers_supported(first, evidence_texts)
        ok_second = numbers_supported(second, evidence_texts)
        if ok_first != ok_second:
            side = "first" if ok_first else "second"
            label = "第1抽出" if ok_first else "第2抽出"
            return {"status": "machine_resolved", "adopted": side, "second_value": second, "fields": fields,
                    "note": f"D-10: 根拠スニペット内の数字と機械照合し{label}の値を採用"
                            f"（第1: {_fmt(first)} / 第2: {_fmt(second)}）"}
    return {"status": "disagree", "adopted": None, "second_value": second, "fields": fields,
            "note": f"D-10: 不一致（{', '.join(fields)}）。機械照合で決着せず"
                    f"（第1: {_fmt(first)} / 第2: {_fmt(second)}）"}


def target_description(numeric: dict, *, extra_population: str | None = None) -> str:
    """What to extract, for the second extractor. Never contains the first value or CI."""
    secret = [numeric.get(f) for f in NUMERIC_FIELDS if numeric.get(f) is not None]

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
