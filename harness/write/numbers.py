"""Strict presentation of numbers (D-67: source fidelity over readability).

Deterministic helpers shared by the extractor (S4), the writer (S7), the
renderer and the gate (S8/S9):

* **labelled quantities** — a claim may carry several quantities
  (``numeric.quantities``: label, value, unit, denominator stage, analysis set,
  reason). The renderer shows every quantity with its own label, so "154
  研究、7837 人" can no longer be read as one count.
* **presentation check (NP-1)** — in one sentence, two numbers of different
  quantities must each carry a label: the text joining them may not consist only
  of the previous number's unit, punctuation and particles ("154研究、7837人のRCT").
  A reference to a composite text value that mixes several quantities without
  labels ("154研究、7837人") is the same defect. A date ("令和4年4月2日", E1) and a
  per-unit label ("1日3回", "1子ごと", E2) are not separate quantities (GATE_FIX D-127);
  ``pair_unlabeled`` is the one pair rule for written numbers, references and the
  numbers inside a composite value.
* **conversion** — the source wording of a number is kept. ``convert`` reads the
  few wordings that are converted in practice (English number words, kanji
  numerals, 「８割」) so that a converted value can be *detected* (MC-2 detail,
  S4 annotation ``numeric.source_expression``) — never silently accepted.
* **participant flow (NP-2/NP-3)** — numbers next to flow words (randomised,
  analysed, withdrew, lost to follow-up, 脱落, 解析対象 ...) in the evidence
  snippets of the article's claims. A flow number that the article never shows is
  reported, so that "only the total survives" is detected.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable

from harness import util

# ---------------------------------------------------------------------------
# Denominator stages (participant flow)
# ---------------------------------------------------------------------------

STAGES = ("enrolled", "randomized", "treated", "analyzed", "completed", "discontinued",
          "excluded", "lost_to_follow_up", "other", "not_reported", "not_applicable")
STAGE_LABELS = {
    "enrolled": "登録", "randomized": "割付", "treated": "治療実施", "analyzed": "解析対象",
    "completed": "完了", "discontinued": "脱落・治療中止", "excluded": "解析から除外",
    "lost_to_follow_up": "追跡不能", "other": "その他",
}


def stage_label(stage: Any) -> str:
    """Japanese label of a denominator stage ("" for not_reported / not_applicable / unknown)."""
    return STAGE_LABELS.get(str(stage or "").strip(), "")


def normalize_stage(stage: Any) -> str | None:
    s = str(stage or "").strip().lower().replace("-", "_").replace(" ", "_")
    if not s or s in ("none", "null"):
        return None
    return s if s in STAGES else "other"


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------

_NUM_RE = util._NUM_RE  # same tokenizer as MC-2 / R-7-11
# Leading unit of the previous number, stripped from the joining text.
_UNIT_RE = re.compile(
    r"^\s*(?:%|％|パーセント|人|名|例|件|研究|試験|報|編|回|日間|日|週間|週|か月|ヶ月|カ月|ヵ月|月|年間|年|歳|"
    r"時間|分|秒|mg|μg|g|kg|mL|ml|L|点|倍|錠|施設|か国|カ国|ヶ国|群|本|枚|単位|mmHg|cm|mm|ポイント|pt|"
    r"studies|study|trials|trials|RCTs|RCT|participants|patients|people|subjects|years?|months?|weeks?|days?)",
    re.I)
# Text that does not label a number: punctuation, spaces, particles, conjunctions.
_STOP_WORDS = ("および", "及び", "ならびに", "並びに", "または", "又は", "それぞれ", "各々", "かつ",
               "vs.", "vs", "VS", "対", "and", "or", "の", "と", "や", "も", "か", "で", "が", "は", "を",
               "に", "へ", "ね")
_STOP_CHARS = set("、，,・；;：:（）()「」『』[]［］{}【】 　\t\n.。・/／+＋=＝")
_LABEL_CHAR = re.compile(r"[A-Za-z぀-ヿ㐀-鿿Ａ-Ｚａ-ｚα-ωΑ-Ω]")
_RANGE_ONLY = re.compile(r"^\s*(?:〜|～|~|–|—|−|-|‐|から|to)\s*$")
_FRACTION_ONLY = re.compile(r"^\s*(?:/|／|人中|例中|件中|中|のうち|うち|of)\s*$")
# "1回200 mg、1日3回": "1回" / "1日" is a per-unit label, not a quantity.
# GATE_FIX E2 (D-127): "1子ごと", "1周期あたり": "1" + a counter + ごと（に）/あたり/当たり/につき
# is a per-unit label too, whatever follows it ("通算６回まで(1子ごとに)"). Only "1": "2回ごと" is
# not a per-unit label.
_PER_UNIT_COUNTER = r"(回|日|週|か月|ヶ月|カ月|月|年|錠|時間|人|例|子|児|周期)"
_PER_UNIT = re.compile(rf"(?<![0-9.])1\s*{_PER_UNIT_COUNTER}"
                       r"(?:(?:ごとに|ごと|あたり|当たり|につき)|(?=\s*[0-9]))")
# "95% CI" / "95%信頼区間": the CI level is part of the label of the interval.
_CI_LEVEL = re.compile(r"[0-9]+(?:\.[0-9]+)?\s*[%％]\s*(?=(?:CI|信頼区間|ＣＩ))", re.I)
# Direct numbers followed by a time/date unit qualify the sentence ("追跡3年で"); not quantities.
_TIME_AFTER = re.compile(r"^\s*(?:年|年度|年間|か月|ヶ月|カ月|ヵ月|月|週|週間|日|日間|時間|歳|版)")


def _nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").replace("−", "-")


def _mask(text: str) -> str:
    text = _PER_UNIT.sub(lambda m: "毎" + m.group(1), text)
    return _CI_LEVEL.sub("信頼区間水準", text)


def has_label(joiner: str) -> bool:
    """True if the text between two numbers names the second quantity."""
    rest = _UNIT_RE.sub("", _nfkc(joiner), count=1)
    for w in sorted(_STOP_WORDS, key=len, reverse=True):
        rest = rest.replace(w, " ")
    rest = "".join(ch for ch in rest if ch not in _STOP_CHARS)
    return bool(_LABEL_CHAR.search(rest))


def pair_exempt(joiner: str) -> bool:
    """Ranges ("200〜250") and fractions ("12/100", "100人中12人") are one quantity."""
    j = _nfkc(joiner)
    j2 = _UNIT_RE.sub("", j, count=1)
    return bool(_RANGE_ONLY.match(j) or _RANGE_ONLY.match(j2) or _FRACTION_ONLY.match(j) or _FRACTION_ONLY.match(j2))


_COUNT_UNIT = re.compile(r"^\s*(?:人|名|例|件|研究|試験|施設|participants|patients)\s*[（(]\s*$", re.I)


def count_with_percent(joiner: str, after: str) -> bool:
    """"54人（45%）": a count directly followed by its percentage in brackets is one quantity."""
    return bool(_COUNT_UNIT.match(_nfkc(joiner))) and _nfkc(after).lstrip().startswith("%")


def date_pair(joiner: str, after: str) -> bool:
    """GATE_FIX E1 (D-127): "N年N月" / "N月N日" is one date, not two quantities.

    The joiner is 「年」 alone and the second number is followed by 「月」, or the joiner
    is 「月」 alone and the second number is followed by 「日」. "3年5人" stays two quantities.
    """
    j, a = _nfkc(joiner).strip(), _nfkc(after).lstrip()
    return (j == "年" and a.startswith("月")) or (j == "月" and a.startswith("日"))


def pair_unlabeled(joiner: str, after: str = "") -> bool:
    """NP-1 on one adjacent number pair: True when the second number is a separate, unlabelled quantity.

    ``joiner``: the text between the two numbers; ``after``: the text after the second
    number. The one rule for every path (GATE_FIX P1, D-127): numbers written directly,
    number references and the numbers inside a composite value (``unlabeled_pairs``) are
    all judged here, so the same wording gets the same verdict. Not a separate quantity:
    a range or a fraction (``pair_exempt``), a date (``date_pair``), a count with its
    percentage (``count_with_percent``), or a joiner that names the second quantity
    (``has_label``). Per-unit labels ("1日", "1子ごと") are removed before pairing
    (``_mask``; ``per_unit_number`` for a reference).
    """
    return not (pair_exempt(joiner) or date_pair(joiner, after) or count_with_percent(joiner, after)
                or has_label(joiner))


def per_unit_number(num: str, ahead: str) -> bool:
    """A number reference showing "1" that forms a per-unit label with the text after it.

    ``ahead``: the text after the number (up to and including the next number). The
    same ``_PER_UNIT`` as the mask of written text ("{{num}}子ごと" with the reference
    showing 1 reads as "1子ごと", GATE_FIX P1).
    """
    return _nfkc(num).strip() == "1" and bool(_PER_UNIT.match("1" + _nfkc(ahead)))


def segments(text: str) -> tuple[str, list[str], list[str], str]:
    """``(head, numbers, joiners, tail)`` of a text after the per-unit / CI-level masks.

    ``head`` is the text before the first number and ``tail`` the text after the last,
    so that head + n0 + j0 + n1 ... + tail is the whole (masked) text.
    """
    t = _mask(_nfkc(text))
    nums, joins, pos, head = [], [], None, t
    for m in _NUM_RE.finditer(t):
        if pos is None:
            head = t[:m.start()]
        else:
            joins.append(t[pos:m.start()])
        nums.append(m.group(0).replace(",", ""))
        pos = m.end()
    return head if nums else t, nums, joins, t[pos:] if nums else ""


def numbers_with_joiners(text: str) -> tuple[list[str], list[str]]:
    """Numbers of a text (after the per-unit / CI-level masks) and the texts joining them."""
    _head, nums, joins, _tail = segments(text)
    return nums, joins


def unlabeled_pairs(text: str) -> list[tuple[str, str, str]]:
    """``(first, joiner, second)`` for each adjacent number pair whose second number has no label."""
    nums, joins = numbers_with_joiners(text)
    t = _mask(_nfkc(text))
    ends = [m.end() for m in _NUM_RE.finditer(t)]
    out = []
    for i, j in enumerate(joins):
        if pair_unlabeled(j, t[ends[i + 1]:] if i + 1 < len(ends) else ""):
            out.append((nums[i], j, nums[i + 1]))
    return out


def is_composite_unlabeled(value: Any) -> bool:
    """A text value that mixes several quantities without a label for each ("154研究、7837人")."""
    return isinstance(value, str) and bool(unlabeled_pairs(value))


# ---------------------------------------------------------------------------
# Labelled parts of a claim's value (renderer, deterministic)
# ---------------------------------------------------------------------------

_PART_SPLIT = re.compile(r"\s*[、，,；;]\s*|\s+(?:vs\.?|VS\.?|versus)\s+|\s*対\s*")
_MEASURE_SPLIT = re.compile(r"\s*(?:・|、|，|,|／|/|；|;|および|及び|と)\s*")


def composite_parts(numeric: dict) -> list[dict] | None:
    """Labels for the parts of an unlabelled composite value, taken from ``measure``.

    "154研究、7837人" with measure "対象研究数・参加者数" →
    ``[{"label": "対象研究数", "text": "154研究", "first": 0}, {"label": "参加者数", "text": "7837人", "first": 1}]``
    (``first``: index of the part's first number in ``numbers_in(value)``, for
    ``numeric.value_part.<i>`` references). None when the counts do not match.
    """
    value = (numeric or {}).get("value")
    if not is_composite_unlabeled(value):
        return None
    parts = [p for p in _PART_SPLIT.split(_nfkc(value).strip()) if p]
    if len(parts) < 2:
        return None
    labels = _arm_labels(numeric, parts) or \
        [p for p in _MEASURE_SPLIT.split(_nfkc(str(numeric.get("measure") or "")).strip()) if p]
    if len(parts) != len(labels):
        return None
    out, first = [], 0
    for label, part in zip(labels, parts):
        n = len(util.numbers_in(part))
        if n == 0:
            return None
        out.append({"label": label, "text": part, "first": first})
        first += n
    return out


def _arm_labels(numeric: dict, parts: list[str]) -> list[str] | None:
    """Arm labels when each part is exactly one arm's numbers ("68/124 vs 56/127" ↔ events/total)."""
    arms = [a for a in (numeric.get("arms") or []) if isinstance(a, dict) and str(a.get("label") or "").strip()]
    if len(arms) != len(parts):
        return None
    for arm, part in zip(arms, parts):
        want = [arm.get(k) for k in ("events", "total") if arm.get(k) is not None]
        if not want and arm.get("rate") is not None:
            want = [arm["rate"]]
        try:
            got = [float(t) for t in util.numbers_in(part)]
        except ValueError:
            return None
        if not want or got != [float(w) for w in want]:
            return None
    return [str(a["label"]).strip() for a in arms]


def labels_from_arms(numeric: dict) -> bool:
    """The composite parts are labelled by the arms (the arms line would repeat them)."""
    value = (numeric or {}).get("value")
    if not is_composite_unlabeled(value):
        return False
    parts = [p for p in _PART_SPLIT.split(_nfkc(value).strip()) if p]
    return _arm_labels(numeric, parts) is not None


def unit_is_composite(numeric: dict, n_parts: int) -> bool:
    unit = _nfkc(str((numeric or {}).get("unit") or "")).strip()
    return bool(unit) and len([u for u in _PART_SPLIT.split(unit) if u]) == n_parts and n_parts >= 2


def quantities(numeric: dict) -> list[dict]:
    """Structured quantities of a claim (``numeric.quantities``), well-formed ones only."""
    out = []
    for i, q in enumerate((numeric or {}).get("quantities") or []):
        if isinstance(q, dict) and str(q.get("label") or "").strip() and q.get("value") not in (None, ""):
            out.append(dict(q, index=i))
    return out


def value_unlabelable(claim: dict) -> bool:
    """The claim's main value mixes quantities and neither quantities nor measure can label them."""
    num = claim.get("numeric") or {}
    return is_composite_unlabeled(num.get("value")) and composite_parts(num) is None


# ---------------------------------------------------------------------------
# Conversion of number wordings (detection only)
# ---------------------------------------------------------------------------

_EN_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
             "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
             "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
             "nineteen": 19}
_EN_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
            "eighty": 80, "ninety": 90}
_EN_WORD = "|".join(sorted(list(_EN_UNITS) + list(_EN_TENS) + ["hundred", "thousand", "and", "a"],
                           key=len, reverse=True))
_EN_RE = re.compile(rf"\b(?:{_EN_WORD})(?:[\s-]+(?:{_EN_WORD}))*\b", re.I)
_KANJI_DIGITS = {"〇": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7,
                 "八": 8, "九": 9}
_KANJI_UNITS = {"十": 10, "百": 100, "千": 1000}
_KANJI_RE = re.compile(r"[〇零一二三四五六七八九十百千万]+")
# A kanji numeral counts only before a counter ("二十九人", "三件"), not in words like "十分".
_KANJI_COUNTED = re.compile(r"([〇零一二三四五六七八九十百千万]+)(?=人|例|名|件|研究|試験|編|報|歳|年|か月|ヶ月|カ月|週|日|回|施設|か国|カ国|%|％|パーセント)")
_WARI_RE = re.compile(r"([0-9]+(?:\.[0-9]+)?|[〇一二三四五六七八九十]+)\s*割(?:\s*([0-9]|[〇一二三四五六七八九])\s*分)?")


def _english(words: str) -> int | None:
    total, current, seen = 0, 0, False
    for w in re.split(r"[\s-]+", words.lower()):
        if w in ("and", "a", ""):
            continue
        if w in _EN_UNITS:
            current += _EN_UNITS[w]
        elif w in _EN_TENS:
            current += _EN_TENS[w]
        elif w == "hundred":
            current = (current or 1) * 100
        elif w == "thousand":
            total += (current or 1) * 1000
            current = 0
        else:
            return None
        seen = True
    return total + current if seen else None


def _kanji(text: str) -> int | None:
    if not text or not _KANJI_RE.fullmatch(text):
        return None
    total, section, digit = 0, 0, None
    for ch in text:
        if ch in _KANJI_DIGITS:
            digit = (digit or 0) * 10 + _KANJI_DIGITS[ch] if digit is not None else _KANJI_DIGITS[ch]
        elif ch in _KANJI_UNITS:
            section += (digit if digit is not None else 1) * _KANJI_UNITS[ch]
            digit = None
        elif ch == "万":
            total += (section + (digit or 0)) * 10000
            section, digit = 0, None
    return total + section + (digit or 0)


def conversions_in(text: str) -> list[tuple[str, float, str]]:
    """``(source wording, converted value, kind)`` for every convertible wording in a text."""
    out: list[tuple[str, float, str]] = []
    t = unicodedata.normalize("NFKC", text or "")
    for m in _WARI_RE.finditer(t):
        head = m.group(1)
        n = float(head) if head[0].isdigit() else _kanji(head)
        if n is None:
            continue
        tail = m.group(2)
        bu = (float(tail) if tail and tail.isdigit() else _kanji(tail) if tail else 0) or 0
        out.append((m.group(0), round(n * 10 + bu, 10), "割を%に換算"))
    for m in _EN_RE.finditer(t):
        words = re.sub(r"^(?:a|and)[\s-]+|[\s-]+(?:a|and)$", "", m.group(0).strip(), flags=re.I)
        n = _english(words)
        if n is not None and n >= 2:  # "one"/"a" are too common to read as a converted count
            out.append((words, float(n), "英語の数詞を数字に換算"))
    for m in _KANJI_COUNTED.finditer(t):
        n = _kanji(m.group(1))
        if n is not None and n >= 2:
            out.append((m.group(1), float(n), "漢数字を算用数字に換算"))
    return out


def convert(expression: str) -> float | None:
    """Value of a single source wording ("８割" → 80, "Twenty-nine" → 29, "二十九" → 29)."""
    expr = unicodedata.normalize("NFKC", expression or "").strip()
    for wording, value, _kind in conversions_in(expr):
        w = wording.strip()
        # the wording itself, or the wording plus its counter ("二十九人", "Twenty-nine trials")
        if w == expr or (expr.startswith(w) and not re.search(r"[0-9]", expr[len(w):])
                         and not conversions_in(expr[len(w):])):
            return value
    return None


def find_conversion(value: Any, texts: Iterable[str]) -> tuple[str, str] | None:
    """A wording in the snippets that converts to ``value`` (and the value itself is not there)."""
    try:
        target = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    for text in texts:
        for wording, v, kind in conversions_in(text):
            if v == target:
                return wording, kind
    return None


def expression_in(expression: str, texts: Iterable[str]) -> bool:
    e = util.normalize_for_match(expression or "")
    return bool(e) and any(e in util.normalize_for_match(t or "") for t in texts)


def value_converted(claim: dict) -> bool:
    """The claim's ``numeric.value`` is a conversion of its source wording (GATE_BOUNDARY, D-112).

    NP-1 asks for the source wording next to a converted value (D-67, D-97). A recorded
    wording alone is not a conversion: the value is converted when the claim records the
    conversion (``numeric.conversion``), or when a number of the value is not written as
    such in the wording, with MC-2's own number matching ("８割" → 80, "Twenty-nine" → 29,
    "5%" → 0.05). The value written as in the wording ("specificity of 98%" → "98%",
    "MD=−3.21" → "−3.21", "0.94 or more" → "0.94 or more") is not converted. A text value
    without a number is not converted only when it is a verbatim part of the wording.
    """
    num = claim.get("numeric") if isinstance(claim.get("numeric"), dict) else {}
    expr = str(num.get("source_expression") or "")
    if not expr.strip():
        return False
    if num.get("conversion"):
        return True
    value = num.get("value")
    if value is None or isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        return not util.number_in_text(value, expr)
    nums = util.numbers_in(str(value))
    if nums:
        return not all(util.number_in_text(n, expr) for n in nums)
    v = util.normalize_for_match(str(value))
    return not (v and v in util.normalize_for_match(expr))


# ---------------------------------------------------------------------------
# Participant flow in the evidence snippets (NP-2 / NP-3)
# ---------------------------------------------------------------------------

_FLOW_WORDS = re.compile(
    r"withdr[ae]w\w*|withdrawn|withdrawals?|drop[- ]?outs?|dropped out|discontinu\w*|lost to follow[- ]?up|"
    r"excluded from (?:the )?analys[ie]s|did not complete|randomi[sz]ed|enrolled|allocated|analy[sz]ed|"
    r"completed|intention[- ]to[- ]treat|\bITT\b|\bmITT\b|per[- ]protocol|full analysis set|"
    r"脱落|治療中止|投与中止|中止例|中止した|中断|追跡不能|追跡できな|解析から除外|解析対象|解析集団|"
    r"割り?付け?|無作為化|登録|組み入れ|完了|\bFAS\b|\bPPS\b", re.I)
_EFFECT_BEFORE = re.compile(r"(?:\b(?:OR|RR|HR|MD|SMD|WMD|RD|CI|IQR|SD|SE|p|P)\b|オッズ比|リスク比|ハザード比|平均差)"
                            r"[\s=:：(（]*$")
_SENTENCE_END = re.compile(r"(?<=[.。;；!?！？])\s+|(?<=[。；！？])")
_WINDOW = 40


def flow_numbers(text: str) -> list[dict]:
    """Numbers next to participant-flow words: ``[{"number", "word", "context"}]``.

    A number counts when it lies in the same sentence within 40 characters of a
    flow word. Years (19xx/20xx followed by 年 or standing alone as 4 digits),
    numbers inside "95% CI" and decimals below 1 are ignored.
    """
    out, seen = [], set()
    for sentence in _SENTENCE_END.split(_nfkc(text)):
        words = list(_FLOW_WORDS.finditer(sentence))
        if not words:
            continue
        masked = _CI_LEVEL.sub(lambda m: " " * len(m.group(0)), sentence)
        for m in _NUM_RE.finditer(masked):
            token = m.group(0).replace(",", "")
            try:
                v = float(token)
            except ValueError:
                continue
            if v < 1 or (re.fullmatch(r"(?:19|20)\d\d", token)):
                continue
            pct = re.match(r"\s*[%％]", masked[m.end():])
            if "." in token and not pct:
                continue  # an effect size or a mean, not a count
            if _EFFECT_BEFORE.search(masked[max(0, m.start() - 12):m.start()]):
                continue
            near = [w for w in words if (w.start() - _WINDOW <= m.end() and m.start() <= w.end() + _WINDOW)]
            if not near:
                continue
            w = min(near, key=lambda w: min(abs(w.start() - m.end()), abs(m.start() - w.end())))
            key = (token, w.group(0).lower())
            if key in seen:
                continue
            seen.add(key)
            lo, hi = max(0, min(m.start(), w.start()) - 20), min(len(sentence), max(m.end(), w.end()) + 20)
            out.append({"number": token, "word": w.group(0), "context": sentence[lo:hi].strip()})
    return out


def claim_numbers(claim: dict) -> set[float]:
    """Every number a claim carries (payload, quantities, arms, text)."""
    vals: set[float] = set()

    def add(v):
        if isinstance(v, bool) or v is None:
            return
        if isinstance(v, (int, float)):
            vals.add(float(v))
            return
        for tok in util.numbers_in(str(v)):
            try:
                vals.add(float(tok))
            except ValueError:
                pass

    num = claim.get("numeric") or {}
    for key in ("value", "ci_low", "ci_high"):
        add(num.get(key))
    for arm in num.get("arms") or []:
        for key in ("events", "total"):
            add(arm.get(key))
    for q in num.get("quantities") or []:
        add((q or {}).get("value"))
    add(claim.get("text") or "")
    return vals


def page_number_values(pages: dict[str, str]) -> set[float]:
    """Numbers visible on the rendered pages (tags stripped)."""
    vals: set[float] = set()
    for html in pages.values():
        text = re.sub(r"<[^>]+>", " ", html or "")
        for tok in util.numbers_in(text):
            try:
                vals.add(float(tok))
            except ValueError:
                pass
    return vals
