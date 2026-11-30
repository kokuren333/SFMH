"""Machine locator for snippets (REQ §5.3): page from `[[page N]]`, plus section/table.

The page is decided mechanically from the markers in the cached text; a
model-declared locator hint is only used when the text has no structure to go by.
"""

from __future__ import annotations

import re
import unicodedata
from array import array
from functools import lru_cache

from harness import util
from harness.extract.chunking import page_at, page_markers

# Same character rules as util.normalize_for_match, applied per character so
# that a match in normalised text can be mapped back to original offsets.
_DASH_RE = re.compile(r"[‐-―−ー－]")
_ZERO = {"­", "​", "﻿"}
_HEADING_RE = re.compile(
    r"^\s*(?:"
    r"(?:\d+(?:\.\d+)*\.?\s+\S.{0,60})"
    r"|(?:(?:Abstract|Background|Introduction|Methods?|Results?|Discussion|Conclusions?|Summary)\b.{0,40})"
    r"|(?:(?:抄録|要旨|背景|はじめに|目的|方法|結果|考察|結論|まとめ)(?:\s.{0,40}|[:：].{0,40})?)"
    r"|(?:第\s*\d+\s*[章節].{0,40})"
    r")\s*$"
)
_TABLE_RE = re.compile(r"^\s*((?:Table|表)\s*\d+[A-Za-z]?)")
_FIGURE_RE = re.compile(r"^\s*((?:Figure|Fig\.|図)\s*\d+[A-Za-z]?)")
_LOOKBACK = 3000


def _norm_char(c: str) -> str:
    n = unicodedata.normalize("NFKC", c)
    n = "".join(ch for ch in n if ch not in _ZERO)
    n = _DASH_RE.sub("-", n)
    n = n.replace("‘", "'").replace("’", "'").replace("“", '"').replace("”", '"')
    return "".join(ch for ch in n if not ch.isspace())


@lru_cache(maxsize=8)
def match_index(text: str) -> tuple[str, "array"]:
    """``text`` normalised per character like ``_norm_char``, with each character's original offset.

    D-121: built once per source text (S4 locates every snippet of a source in the
    same text; THINFIX measured about 2 hours for one article when the whole text
    was normalised again for each snippet). The cache is keyed by the text itself,
    so the result is the same as building it afresh.
    """
    chars: list[str] = []
    index = array("q")
    for i, c in enumerate(text):
        for ch in _norm_char(c):
            chars.append(ch)
            index.append(i)
    return "".join(chars), index


@lru_cache(maxsize=8)
def _page_markers(text: str) -> tuple[tuple[int, int], ...]:
    return tuple(page_markers(text))


def find_span(snippet: str, text: str) -> tuple[int, int] | None:
    """Original-text offsets of `snippet`, matched like util.snippet_exists."""
    if not util.normalize_for_match(snippet):
        return None
    pos = text.find(snippet)
    if pos >= 0:
        return pos, pos + len(snippet)
    needle = "".join(_norm_char(c) for c in snippet)
    if not needle:
        return None
    norm, index = match_index(text)
    at = norm.find(needle)
    if at < 0:
        return None
    return index[at], index[at + len(needle) - 1] + 1


def locate(snippet: str, text: str, *, snippet_type: str = "body",
           hint: str | None = None) -> str:
    """Locator such as "p.5 表2", "p.3 節「Results」", "p.4-5"."""
    hint = re.sub(r"\s+", " ", hint or "").strip()[:80]
    span = find_span(snippet, text)
    if span is None:
        return hint or "本文（所在の機械推定不可）"
    start, end = span
    markers = list(_page_markers(text))
    parts: list[str] = []
    first = page_at(text, start, markers)
    last = page_at(text, max(start, end - 1), markers)
    floor = 0
    if first is not None:
        parts.append(f"p.{first}" if last in (None, first) else f"p.{first}-{last}")
        floor = max(pos for pos, _ in markers if pos <= start)
    before = text[max(floor, start - _LOOKBACK):start].splitlines()[::-1]
    if snippet_type in ("table_cell", "figure_ref"):
        rx = _TABLE_RE if snippet_type == "table_cell" else _FIGURE_RE
        for line in before:
            m = rx.match(line)
            if m:
                label = re.sub(r"\s+", "", m.group(1))
                label = label.replace("Table", "表").replace("Figure", "図").replace("Fig.", "図")
                parts.append(label)
                break
    else:
        for line in before:
            if _HEADING_RE.match(line) and not line.lstrip().startswith("[[page"):
                parts.append(f"節「{line.strip()[:40]}」")
                break
    if not parts:
        return hint or "本文"
    if first is None and hint:
        parts.append(f"（{hint}）")
    return " ".join(parts)
