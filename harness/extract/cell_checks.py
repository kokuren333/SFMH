"""S4: numbers read from bare table cells and from PDF garble are not claim values (D-119 (a), (d)).

Post-processing in phase B, over the memoised phase-A data (no model call), so
``redo --from S4`` applies it to an extraction that is reused as it is. Values
in ``s4_checks.toml`` [table_cells] and [garble].

(a) Table cells (job_f48a6127d461dbca, GCS). MHLW's 労災 report prints GCS as
    table 4-5; in the cached text the row labels and the score column are
    apart (「自発的に（spontaneous）…」 then 「Ｅ4／3／2／1」), and the motor
    response has 7 rows for 6 scores. The extraction made 13 claims whose
    evidence is a row label plus a bare digit (``['逃避（withdraws）', '3']``);
    reading the column by position shifted 4 motor scores by one. The design
    (THINFIX_DECISION §5 job 3, 2(a)): a claim resting on a number of a table
    cell alone, whose row and column headers cannot be in its evidence, is not a
    claim.

    1. ``bare_cell``: a snippet that is only numbers and separators after NFKC
       and without whitespace (「3」「4.35」「(2.63, 7.20)」「83/200 (42)」) is a
       bare cell. A letter, kana or kanji makes it a heading or a labelled
       value (「Ｅ4」: E is the column's heading; 「3点」), not a bare cell.
       A claim with a main numeric value (``number_check``'s fields) that MC-2's
       reading (``claim_value_ok``) finds in a bare cell and in no other snippet
       of the claim is discarded (reason ``table_cell_only``). A number in a
       sentence or a labelled cell keeps the claim; the bare cells next to it
       stay in its evidence (S4 never edits a kept claim's evidence: a claim
       with a canonical counterpart would then differ from it in ``evidence``,
       which is not a derived field, D-120).
    2. ``label_only_score``: a claim without a numeric payload whose text
       states a score (「4点に評価される」) that is in none of its snippets, all
       of them short headings without a sentence (the GCS English aid: evidence
       「Open before stimulus」 only). The number has no source; the claim is
       discarded the same way. Number words, years and digits written in a
       sentence (「２段階」, "half a point", 「12年以下なら1点を加える」) are not
       touched: the rule needs every snippet to be a heading.

(d) PDF garble (job_90dfba9a6e3ffe62, UPDRS). In the MDS-UPDRS paper's text the
    「=」 sign was extracted as 「5」: 「(CFI 5 0.74)」「r 5 0.96」「(N 5 195, …)」,
    52 times, and the text has no 「=」 at all. A source is garbled when the
    pattern (a word or closing bracket, a spaced 「5」, a number) occurs at
    least ``min_hits`` times and the text has at most ``max_equals`` 「=」.
    In a garbled source that 「5」 is read as an operator:

    * a claim whose main value is found in its snippets only through such a
      「5」 is discarded (reason ``garbled_operator``);
    * a ``numeric.source_expression`` containing it is removed with its
      ``conversion`` (the value itself is in the snippet; MC-2 checks it
      bare), so the page never shows 「CFI 5 0.74」 as the source wording.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from harness import util
from harness.extract import number_check as NC
from harness.extract import subject_scope as SS

TABLE_REASON = "table_cell_only"
GARBLE_REASON = "garbled_operator"
_DASH_RE = re.compile(r"[‐-―−－]")
_SENTENCE_END_RE = re.compile(r"[。．！？]|[.!?](?:\s|$)")
# A word (Latin / Greek letters) or a closing bracket / percent, a spaced 「5」, then a number.
_GARBLE_RE = re.compile(r"(?<=[A-Za-zΑ-Ωα-ω\)\]%²])(\s+)5(\s+)(?=[-−–]?\s?\.?\d)")


def settings(section: str, path=None) -> dict:
    return dict(SS._load(str(path or SS.SETTINGS_PATH)).get(section, {}))


def _flat(text: str) -> str:
    n = unicodedata.normalize("NFKC", text or "")
    n = _DASH_RE.sub("-", n)
    return "".join(ch for ch in n if not ch.isspace())


# ---------------------------------------------------------------------------
# (a) table cells
# ---------------------------------------------------------------------------

def is_bare_cell(text: str, cfg: dict | None = None) -> bool:
    """Only numbers and separators (no letter, kana or kanji): a table cell without its headings."""
    cfg = settings("table_cells") if cfg is None else cfg
    symbols = set(str(cfg.get("bare_cell_symbols", ".,+-±~〜/()%‰:;[]")))
    n = _flat(text)
    return bool(n) and any(ch.isdigit() for ch in n) and all(ch.isdigit() or ch in symbols for ch in n)


def bare_cell_values(record: dict, texts: list[str], cfg: dict | None = None) -> list[str]:
    """Main values (``"numeric.<path>=<value>"``) found only in bare-cell snippets of the claim."""
    from harness.gate.checks import claim_value_ok  # MC-2's reading (imported late, as number_check)
    cfg = settings("table_cells") if cfg is None else cfg
    numeric = record.get("numeric")
    if not isinstance(numeric, dict) or not texts:
        return []
    bare = [is_bare_cell(t, cfg) for t in texts]
    if not any(bare):
        return []
    main, _side = NC._values(numeric)
    out = []
    for path, v in main:
        in_bare = any(claim_value_ok(record, path, v, [t]) for t, b in zip(texts, bare) if b)
        in_other = any(claim_value_ok(record, path, v, [t]) for t, b in zip(texts, bare) if not b)
        if in_bare and not in_other:
            out.append(f"{path}={v}")
    return out


def is_label(text: str, max_chars: int) -> bool:
    """A short heading: at most ``max_chars`` characters (NFKC, stripped) and no sentence end."""
    n = unicodedata.normalize("NFKC", text or "").strip()
    return bool(n) and len(n) <= max_chars and not _SENTENCE_END_RE.search(n)


def _score_re(units: list[str]) -> re.Pattern:
    alts = []
    for u in sorted({unicodedata.normalize("NFKC", str(u)) for u in units if u}, key=len, reverse=True):
        alts.append(re.escape(u) + (r"\b" if u.isascii() else ""))
    return re.compile(r"(?<![0-9.,])(\d+(?:\.\d+)?)\s*(?:" + "|".join(alts) + ")", re.I)


def label_only_scores(claim_text: str, record: dict, texts: list[str], cfg: dict | None = None) -> list[str]:
    """Scores the claim's text states that no snippet has, when it has no numeric payload and only headings."""
    cfg = settings("table_cells") if cfg is None else cfg
    if not cfg.get("label_only_score", True) or isinstance(record.get("numeric"), dict) or not texts:
        return []
    if not all(is_label(t, int(cfg.get("label_max_chars", 60))) for t in texts):
        return []
    units = list(cfg.get("score_units") or ["点", "ポイント", "point", "points"])
    body = unicodedata.normalize("NFKC", claim_text or "")
    scores = [m.group(1) for m in _score_re(units).finditer(body)]
    return [f"text={s}" for s in scores if not any(util.number_in_text(s, t) for t in texts)]


def table_cell_check(claim_text: str, record: dict, texts: list[str], cfg: dict | None = None) -> dict | None:
    """The discard of D-119 (a) for one built claim record, or None (kept)."""
    cfg = settings("table_cells") if cfg is None else cfg
    if not cfg.get("enabled", True):
        return None
    values = bare_cell_values(record, texts, cfg)
    if values:
        return {"reason": TABLE_REASON, "rule": "bare_cell", "values": values[:6]}
    values = label_only_scores(claim_text, record, texts, cfg)
    if values:
        return {"reason": TABLE_REASON, "rule": "label_only_score", "values": values[:6]}
    return None


# ---------------------------------------------------------------------------
# (d) PDF garble: 「=」 extracted as 「5」
# ---------------------------------------------------------------------------

@lru_cache(maxsize=8)
def _profile(text: str, min_hits: int, max_equals: int) -> tuple[int, int, bool]:
    hits = len(_GARBLE_RE.findall(text))
    equals = unicodedata.normalize("NFKC", text).count("=")
    return hits, equals, hits >= min_hits and equals <= max_equals


def garble_profile(text: str | None, cfg: dict | None = None) -> dict:
    """Whether a source text is garbled (``garbled``), with the counts that decided it."""
    cfg = settings("garble") if cfg is None else cfg
    min_hits, max_equals = int(cfg.get("min_hits", 10)), int(cfg.get("max_equals", 0))
    if not text or not cfg.get("enabled", True):
        return {"hits": 0, "equals": 0, "garbled": False}
    hits, equals, garbled = _profile(text, min_hits, max_equals)
    return {"hits": hits, "equals": equals, "garbled": garbled}


def ungarble(text: str) -> str:
    """``text`` with the operator 「5」s read as 「=」."""
    return _GARBLE_RE.sub(lambda m: m.group(1) + "=" + m.group(2), text or "")


def has_garble(text: str) -> bool:
    return bool(_GARBLE_RE.search(" " + (text or "") + " "))


def drop_garbled_expression(record: dict) -> str | None:
    """Remove ``numeric.source_expression`` (and ``conversion``) when it has the garble; returns it."""
    numeric = record.get("numeric")
    if not isinstance(numeric, dict):
        return None
    expr = numeric.get("source_expression")
    if not expr or not has_garble(str(expr)):
        return None
    numeric.pop("source_expression", None)
    numeric.pop("conversion", None)
    return str(expr)


def garbled_values(record: dict, texts: list[str]) -> list[str]:
    """Main values found in the snippets only through an operator 「5」 (``"numeric.<path>=<value>"``)."""
    from harness.gate.checks import claim_value_ok
    numeric = record.get("numeric")
    if not isinstance(numeric, dict) or not texts:
        return []
    clean = [ungarble(t) for t in texts]
    if clean == list(texts):
        return []
    main, _side = NC._values(numeric)
    return [f"{path}={v}" for path, v in main
            if claim_value_ok(record, path, v, texts) and not claim_value_ok(record, path, v, clean)]


def snippet_texts(snippets: list[dict]) -> list[str]:
    return [s.get("text") or "" for s in snippets]


__all__ = ["TABLE_REASON", "GARBLE_REASON", "is_bare_cell", "bare_cell_values", "label_only_scores",
           "table_cell_check", "garble_profile", "garbled_values", "drop_garbled_expression", "ungarble",
           "has_garble"]
