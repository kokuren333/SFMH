"""Split long source text into model-sized chunks without losing `[[page N]]` markers.

Chunks break at paragraph boundaries (blank lines) or page markers where
possible. A chunk that starts in the middle of a page is prefixed with that
page's marker, so the model always sees which page it is reading. Offsets refer
to the original text; locators are computed on the original text (locate.py),
never on chunks.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

PAGE_RE = re.compile(r"\[\[page (\d+)\]\]")
DEFAULT_MAX_CHARS = 20000
DEFAULT_OVERLAP = 800


@dataclass(frozen=True)
class Chunk:
    index: int
    start: int          # offset in the original text (inclusive)
    end: int            # offset in the original text (exclusive)
    page: int | None    # page at `start` (None when the text has no markers)
    text: str           # text given to the model (may carry a leading page marker)

    @property
    def label(self) -> str:
        return f"第 {self.index + 1} 部分（元本文の {self.start}〜{self.end} 文字目）"


def page_markers(text: str) -> list[tuple[int, int]]:
    """[(offset, page_no)] in order of appearance."""
    return [(m.start(), int(m.group(1))) for m in PAGE_RE.finditer(text)]


def page_at(text: str, offset: int, markers: list[tuple[int, int]] | None = None) -> int | None:
    """Page number of the last marker at or before `offset` (None if before any marker)."""
    page = None
    for pos, no in markers if markers is not None else page_markers(text):
        if pos <= offset:
            page = no
        else:
            break
    return page


def _boundaries(text: str) -> list[int]:
    cuts = {0, len(text)}
    for m in re.finditer(r"\n\s*\n", text):
        cuts.add(m.end())
    for m in PAGE_RE.finditer(text):
        cuts.add(m.start())
    return sorted(cuts)


def _hard_cut(text: str, start: int, limit: int) -> int:
    """Cut inside an over-long paragraph: last newline, else sentence end, else the limit."""
    window = text[start:limit]
    for pattern in ("\n", "。", ". "):
        pos = window.rfind(pattern)
        if pos > len(window) // 2:
            return start + pos + len(pattern)
    return limit


def split_text(text: str, *, max_chars: int = DEFAULT_MAX_CHARS,
               overlap: int = DEFAULT_OVERLAP) -> list[Chunk]:
    if max_chars < 200:
        raise ValueError("max_chars too small")
    overlap = max(0, min(overlap, max_chars // 4))
    markers = page_markers(text)
    if len(text) <= max_chars:
        return [Chunk(0, 0, len(text), page_at(text, 0, markers), text)]
    cuts = _boundaries(text)
    chunks: list[Chunk] = []
    start = 0
    while start < len(text):
        limit = start + max_chars
        if limit >= len(text):
            end = len(text)
        else:
            inside = [c for c in cuts if start < c <= limit]
            end = inside[-1] if inside and inside[-1] > start + max_chars // 4 else _hard_cut(text, start, limit)
        body = text[start:end]
        page = page_at(text, start, markers)
        prefix = ""
        if page is not None and not body.lstrip().startswith("[[page "):
            prefix = f"[[page {page}]]\n"
        chunks.append(Chunk(len(chunks), start, end, page, prefix + body))
        if end >= len(text):
            break
        # The next chunk starts at a boundary shortly before `end`, so a sentence
        # that straddles the cut is whole in at least one chunk.
        back = [c for c in cuts if end - overlap <= c < end and c > start]
        start = back[0] if back else end
    return chunks
