"""THIN_FIX (D-102): the subject's profile inside a type, and the subject's names.

A *profile* is a kind of subject that a type handles with extra sufficiency
items and research steps (type file: ``[profiles.<id>]``; items carry
``profile = "<id>"``, steps ``when = "<id>"``). The first one is ``scale``:
rating scales and scores (GCS, NIHSS, MoCA, EDSS, UPDRS…) asked as a bare
abbreviation land in ``term`` by S1's rules (D-102 keeps them there) and must
then meet the same lines as a scale in ``test`` (original, scoring items,
guideline-level source, Japanese source).

Detection is deterministic and reads every name the job knows for the subject,
so it holds however the upstream output words it: the input text, S1's title,
the subject's Japanese name and entity type, and — when a CKG view is given —
the entity's English name and aliases (S4 adds source-backed aliases such as
"Glasgow Coma Scale", so S5 sees a scale even if S2 did not).
"""

from __future__ import annotations

import re
import unicodedata


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").casefold()


def _compact(text: str) -> str:
    return re.sub(r"[\s・･\-‐–—_/（）()「」『』'’‘`]", "", _norm(text))


def subject_entity(s1: dict) -> dict | None:
    return next((e for e in s1.get("entities", []) if e.get("role") == "subject"), None)


def subject_names(s1: dict, view=None, input_text: str = "") -> list[str]:
    """Every name of the subject known to the job (deduplicated, original spelling)."""
    names: list[str] = []
    subject = subject_entity(s1) or {}
    names.append(subject.get("name_ja") or "")
    record = None
    if view is not None and s1.get("subject_entity_id"):
        try:
            record = view.get("entity", s1["subject_entity_id"])
        except Exception:  # noqa: BLE001 - a missing view record only loses names
            record = None
    if record:
        names += [record.get("name_ja") or "", record.get("name_en") or ""]
        for alias in record.get("aliases") or []:
            names.append(alias.get("text") if isinstance(alias, dict) else str(alias or ""))
    text = (input_text or "").strip()
    # 「GCS とは」「NIHSSって何」: the bare subject of a short input.
    text = re.sub(r"\s*(とは何ですか|とは何か|とは|について|って何|ってなに|の意味)\s*[?？]?$", "", text)
    if 2 <= len(text) <= 40:
        names.append(text)
    title = s1.get("title") or ""
    for part in re.split(r"[（）()]", title):
        part = re.sub(r"\s*(とは|の意味)\s*$", "", part.strip())
        if 2 <= len(part) <= 60:
            names.append(part)
    out, seen = [], set()
    for n in names:
        key = _compact(n)
        if len(key) >= 2 and key not in seen:
            seen.add(key)
            out.append(n.strip())
    return out


def english_name(s1: dict, view=None, input_text: str = "") -> str:
    """An ASCII name of the subject for English searches (falls back to the first name)."""
    names = subject_names(s1, view, input_text)
    for n in names:
        if n.isascii() and len(n) > 4 and " " in n.strip():
            return n
    for n in names:
        if n.isascii():
            return n
    return names[0] if names else ""


def active_profiles(defn: dict, s1: dict, view=None, input_text: str = "") -> list[str]:
    """Profiles of the type that the job's subject belongs to (type file order).

    A profile holds when the subject's entity type is one of ``entity_types``, when
    one of the subject's names equals a ``known_names`` entry (compared without
    spaces, dots and case: 「GCS」 asked alone with an entity S1 called 「GCS」), or
    when a ``name_patterns`` regex matches any name or the title.
    """
    out = []
    subject = subject_entity(s1) or {}
    names = subject_names(s1, view, input_text)
    haystack = " ".join([_norm(n) for n in names] + [_norm(s1.get("title", ""))])
    keys = {_compact(n) for n in names}
    for pid, prof in (defn.get("profiles") or {}).items():
        kinds = set(prof.get("entity_types") or [])
        if subject.get("entity_type") in kinds:
            out.append(pid)
            continue
        if keys & {_compact(k) for k in prof.get("known_names") or []}:
            out.append(pid)
            continue
        if any(re.search(p, haystack) for p in prof.get("name_patterns") or []):
            out.append(pid)
    return out


def mentions(text: str, names: list[str]) -> bool:
    body = _compact(text)
    for n in names:
        key = _compact(n)
        if len(key) >= 2 and key in body:
            return True
    return False


_STOP = {"the", "for", "and", "with", "of", "in", "on", "to", "a", "an", "scale", "score", "criteria"}


def title_mentions(title: str, names: list[str]) -> bool:
    """A source title names the subject: a name inside it, or every content word of an English
    name (「MDS clinical diagnostic criteria for PD」 in 「MDS clinical diagnostic criteria for
    Parkinson's disease」). Generic words (scale, criteria…) alone never match."""
    if mentions(title, names):
        return True
    words = set(re.findall(r"[a-z0-9]+", _norm(title)))
    for n in names:
        if not n.isascii():
            continue
        content = [w for w in re.findall(r"[a-z0-9]+", _norm(n)) if len(w) >= 3 and w not in _STOP]
        if len(content) >= 2 and all(w in words for w in content):
            return True
    return False


# ---------------------------------------------------------------------------
# (b) scoring completeness of a scale: deterministic reading of claim text
# ---------------------------------------------------------------------------
_NUM = r"\d+(?:\.\d+)?"
POINT_RE = re.compile(rf"{_NUM}\s*(?:点|points?|pts?)(?![a-z])")
RANGE_RE = re.compile(rf"({_NUM})\s*(?:点)?\s*(?:から|~|〜|～|－|-|–|—|to)\s*({_NUM})\s*(?:点|points?|まで)?")
INEQ_RE = re.compile(rf"{_NUM}\s*(?:点)?\s*(?:以下|以上|未満|超|or less|or more|or above|or below|and above|and below)"
                     rf"|[≤≥<>]\s*{_NUM}")
COUNT_ITEMS_RE = re.compile(rf"{_NUM}\s*(?:つの|個の|の)?\s*(?:項目|領域|要素|下位尺度|下位項目|下位検査|機能系|課題|"
                            r"パート|セクション|ドメイン|"
                            r"items?|domains?|subscales?|parts|sections|components?|questions?|tasks?|"
                            r"functional systems?)(?![a-z])")
ENUM_RE = re.compile(r"(からなる|から成る|からなり|から成り|で構成|から構成|の項目は|を評価する項目|"
                     r"consists? of|comprises?|composed of|made up of)")
PART_RE = re.compile(r"(?<![a-z])part\s*(?:[ivx]+|\d)(?![a-z])")
# Words that tie a score to a part of the scale (not the whole). A bare 「各」 is not one (「各群」).
ITEM_WORDS_RE = re.compile(r"(各項目|各領域|各要素|各下位|各パート|各セクション|各機能系|項目|領域|要素|下位|反応|"
                           r"パート|セクション|機能系|"
                           r"(?<![a-z])(?:each|part|section|item|domain|subscale|component|response|"
                           r"functional system)s?(?![a-z]))")
TOTAL_WORDS_RE = re.compile(r"(合計|総合点|総点|総得点|総スコア|満点|全体の点|最高点|最低点|最高|最低|"
                            r"(?<![a-z])(?:total|sum|maximum|minimum|overall|max|min)(?![a-z]))")
# Interpretation categories: words that name a class of the result. Generic words such as
# 「障害」「示す」 are not categories (「意識障害の項目は 0〜3 点」 is an item score).
INTERP_WORDS_RE = re.compile(r"(軽症|中等症|重症|最重症|軽度|中等度|重度|最重度|正常|異常|境界|疑い|"
                             r"カットオフ|区分|に分類|と判定|判定する|解釈|"
                             r"(?<![a-z])(?:cut-?off|mild|moderate|severe|normal|abnormal|borderline|"
                             r"classif\w*|categor\w*|interpret\w*)(?![a-z]))")
# A range right after these words numbers items (「項目 40〜42」「Part 1-3」), it is not a score.
NUMBERING_RE = re.compile(r"(項目|設問|問|第|no\.?|items?|parts?|sections?|questions?|セクション|パート)\s*$")
SCORING_GROUPS = (("items", "採点の項目"), ("item_scores", "項目ごとの点数"),
                  ("total", "総点の範囲"), ("interpretation", "解釈の区分"))


def claim_text(claim: dict) -> str:
    parts = [claim.get("text", "")]
    numeric = claim.get("numeric") or {}
    parts += [str(numeric.get("measure") or ""), str(numeric.get("value") or "")]
    for w in numeric.get("worded_quantities") or []:
        parts += [str(w.get("label") or ""), str(w.get("expression") or "")]
    item = claim.get("criteria_item") or {}
    parts += [str(item.get("group") or ""), str(item.get("logic") or "")]
    return _norm(" ".join(parts))


def scoring_groups(claim: dict) -> set[str]:
    """Which of the four scoring groups one claim states (machine reading of its text).

    - items: the scale's parts are named or counted (「3 つの要素からなる」「13 項目」「Part I〜IV」).
    - item_scores: a score range tied to a part (「各項目 0〜4 点」), or two or more different
      ranges outside an interpretation (「開眼 4〜1・言語 5〜1・運動 6〜1」). A claim with only
      the whole's range (「合計 3〜15 点」) or only interpretation bands does not count.
    - total: the whole's range or maximum (a total word with a score).
    - interpretation: a result class with a threshold or band (「8 点以下は重度」).
    """
    text = claim_text(claim)
    found = set()
    if COUNT_ITEMS_RE.search(text) or ENUM_RE.search(text) or len(set(PART_RE.findall(text))) >= 2:
        found.add("items")
    ranges = {(m.group(1), m.group(2)) for m in RANGE_RE.finditer(text)
              if not NUMBERING_RE.search(text[max(0, m.start() - 12):m.start()])}
    points = POINT_RE.findall(text)
    scores = len(ranges) + len(points)
    interp = bool(INTERP_WORDS_RE.search(text))
    total = bool(TOTAL_WORDS_RE.search(text))
    if scores and total:
        found.add("total")
    numeric = claim.get("numeric") or {}
    for w in numeric.get("worded_quantities") or []:
        if w.get("kind") == "range" and TOTAL_WORDS_RE.search(_norm(str(w.get("label") or ""))):
            found.add("total")
    total_only = total and len(ranges) <= 1 and len(set(points)) <= 2
    item_words = bool(ITEM_WORDS_RE.search(text))
    # a score tied to a part: a range of a part, two or more ranges, or two or more point values
    # of parts (「開眼 4 点・言語 5 点・運動 6 点」). A lone value (「MCID は 10 points」) is not one.
    if not interp and ((item_words and ranges and not total_only) or len(ranges) >= 2
                       or (item_words and not total and len(set(points)) >= 2)):
        found.add("item_scores")
    if interp and (scores or INEQ_RE.search(text)):
        found.add("interpretation")
    return found
