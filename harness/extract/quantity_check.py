"""D-71: ``numeric.quantities[].value`` holds a finite number only (S4 post-check).

COND1 (job_996ac0bc13590ab2) failed in S8 because S4 put words into
``numeric.quantities[].value`` (「少なくとも6」「無期限」, and 「200～400」 in a
dosage claim). The strict number renderers (effect chart, number rows) read
each quantity as one finite scalar.

The check keeps the source's number and never makes a new one (contract-facts
F-4, D-67 "no silent conversion"):

* a finite int/float stays as it is;
* a text that *is* one number is read as that number: plain digits (「3」),
  full-width digits (NFKC, 「１２」) and thousands groups (「1,200」 → 1200). This
  is the reading MC-2 already uses (``util.numbers_in``: NFKC, group commas
  dropped), so the same number is matched against the snippets; nothing is
  converted, rounded or summed. A decimal that a float cannot hold exactly
  (「12.50」) stays a numeric text, which the renderers read exactly;
* one number followed only by the unit (「3例」 with the unit field empty or
  「例」) becomes the number with that unit;
* anything else — a range (「200～400」), an inequality or bound (「少なくとも6」,
  「<0.001」), an approximation (「約11万」) or words (「無期限」) — is not a
  quantity's value. It leaves ``quantities`` and is kept word for word in
  ``numeric.worded_quantities`` (label, expression, unit, kind). A range is not
  split into two labelled numbers: the labels 「下限」「上限」 are not in the source
  and NP-1 already treats a range as one expression.

Every change is reported (``changes``) so that S4's output records it.
"""

from __future__ import annotations

import math
import re
import tomllib
import unicodedata
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Any

SETTINGS_PATH = Path(__file__).resolve().parent / "s4_checks.toml"
KINDS = ("range", "inequality", "approximate", "text")

_PLAIN = re.compile(r"[-+]?\d+(?:\.\d+)?")
_GROUPED = re.compile(r"[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?")
_NUM = r"[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_LEAD_NUM = re.compile(r"^(" + _NUM + r")\s*(.*?)\s*$")


@lru_cache(maxsize=4)
def _load(path: str) -> dict:
    with Path(path).open("rb") as fh:
        return tomllib.load(fh)


def settings(path: Path | str | None = None) -> dict:
    return dict(_load(str(path or SETTINGS_PATH)).get("quantities", {}))


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text).replace("−", "-").strip()


def _as_number(token: str) -> int | float | str:
    """The number written as ``token`` (digits only, group commas already removed), exactly."""
    if "." not in token:
        return int(token)
    f = float(token)
    if math.isfinite(f) and Decimal(repr(f)) == Decimal(token) and repr(f) == token.lstrip("+"):
        return f
    return token     # e.g. "12.50": kept as the numeric text (read exactly by the renderers)


def read_number(value: Any) -> int | float | str | None:
    """``value`` as one finite number, or None when it is not exactly one number."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value if math.isfinite(value) else None
    if not isinstance(value, str):
        return None
    t = _norm(value)
    if _PLAIN.fullmatch(t):
        token = t
    elif _GROUPED.fullmatch(t):
        token = t.replace(",", "")
    else:
        return None
    try:
        if not Decimal(token).is_finite():
            return None
    except InvalidOperation:
        return None
    return _as_number(token)


def _has_word(text: str, words) -> bool:
    low = text.casefold()
    for w in words:
        w = _norm(str(w)).casefold()
        if not w:
            continue
        if w.isascii() and w[0].isalpha():
            if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", low):
                return True
        elif w in low:
            return True
    return False


def kind_of(value: Any, cfg: dict | None = None) -> str:
    """What sort of wording a non-number value is (recorded only; the value is not changed)."""
    cfg = settings() if cfg is None else cfg
    t = _norm(str(value))
    joiners = sorted((_norm(str(j)) for j in cfg.get("range_joiners") or []), key=len, reverse=True)
    if joiners:
        alt = "|".join(re.escape(j) for j in joiners if j)
        if re.search(_NUM + r"\D{0,4}?(?:" + alt + r")\D{0,4}?" + _NUM, t, re.I):
            return "range"
    if _has_word(t, cfg.get("inequality_words") or []):
        return "inequality"
    if _has_word(t, cfg.get("approximate_words") or []):
        return "approximate"
    return "text"


def check_quantity(q: dict, cfg: dict | None = None) -> tuple[dict | None, dict | None, dict | None]:
    """(quantity to keep, worded quantity, change record) for one well-formed quantity."""
    value = q.get("value")
    num = read_number(value)
    label = str(q.get("label") or "").strip()
    if num is not None:
        if num is value or (type(num) is type(value) and num == value):
            return q, None, None
        return dict(q, value=num), None, {"label": label, "from": value, "to": num, "action": "read_number"}
    if isinstance(value, str):
        m = _LEAD_NUM.match(_norm(value))
        unit = q.get("unit")
        unit_n = _norm(str(unit)) if unit not in (None, "") else ""
        if m and m.group(2) and not re.search(r"\d", m.group(2)) and (not unit_n or unit_n == m.group(2)):
            n2 = read_number(m.group(1))
            if n2 is not None and kind_of(value, cfg) == "text":
                kept = dict(q, value=n2, unit=(str(unit).strip() if unit_n else m.group(2)))
                return kept, None, {"label": label, "from": value, "to": n2, "unit": kept["unit"],
                                    "action": "split_unit"}
    expression = value.strip() if isinstance(value, str) else str(value)
    worded = {"label": label, "expression": expression,
              "unit": (str(q["unit"]).strip() or None) if q.get("unit") not in (None, "") else None,
              "kind": kind_of(value, cfg) if isinstance(value, str) else "text"}
    return None, worded, {"label": label, "from": value, "action": "worded", "kind": worded["kind"]}


def check_numeric(numeric: dict, cfg: dict | None = None) -> list[dict]:
    """Apply D-71 to ``numeric`` in place. Returns the change records (empty: nothing changed)."""
    cfg = settings() if cfg is None else cfg
    quantities = numeric.get("quantities")
    if not quantities:
        return []
    kept, worded, changes = [], list(numeric.get("worded_quantities") or []), []
    for q in quantities:
        k, w, ch = check_quantity(q, cfg)
        if k is not None:
            kept.append(k)
        if w is not None:
            worded.append(w)
        if ch is not None:
            changes.append(ch)
    if kept:
        numeric["quantities"] = kept
    else:
        numeric.pop("quantities", None)
    if worded:
        numeric["worded_quantities"] = worded
    return changes
