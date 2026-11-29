"""Participant-flow counts next to a numeric claim's evidence (D-67 残件 (3), WP-M2-10).

B and C used a guideline table whose footnote says 「脱落例を除いた 125 例（GPi︲DBS
62 例/STN︲DBS 63 例）の集計」. The count lay outside the claim's snippet, so it
never reached the claim's numeric payload and could not be written (NP-3).

For every claim with a numeric payload, S4 looks at the paragraph of each
snippet (for a table cell: the table, from its caption 「表 N」/「Table N」 to the
next caption or page marker, which takes in the footnotes). A count there that
stands within ``window`` characters of a participant-flow word (randomised,
enrolled, withdrew, 脱落, 割付, 解析対象 ...) and is followed by a count unit
(例, 人, patients ...) and that the claim does not carry yet is added:
- to ``numeric.quantities`` with a label taken from the source wording right
  before the number (「脱落例を除いた」, 「脱落例を除いた（GPi-DBS）」) and no stage
  (the stage is not guessed from the word: 「脱落例を除いた 125 例」 is not the
  number of dropouts);
- with the sentence that holds it as an extra snippet, copied verbatim from the
  source text, so the snippet existence checks (MC-1/MC-3) see an ordinary snippet.
Word lists, windows and limits are data in ``rules.toml`` [flow].
"""

from __future__ import annotations

import copy
import re
import unicodedata
from harness import util
from harness.extract import rules as R
from harness.extract.locate import find_span
from harness.write import numbers as NP

_BLANK_LINE = re.compile(r"\n[ \t　]*\n")
_PAGE = re.compile(r"\[\[page \d+\]\]")
_CAPTION = re.compile(r"^[ \t　]*(?:Table|表)[ \t　]*\d+", re.M)
_SENTENCE_END = re.compile(r"[。．!?！？]|\.(?=\s|$)")
_LABEL_STOP = set("、，,。.;；:：（(）)/／*＊†‡#＃\n")


class FlowConfig:
    def __init__(self, settings: dict | None = None):
        cfg = settings if settings is not None else R.section("flow")
        self.units = list(cfg.get("count_units") or [])
        self.words = re.compile("|".join(f"(?:{w})" for w in cfg.get("stage_words") or ["(?!x)x"]), re.I)
        self.window = int(cfg.get("window", 40))
        self.max_per_claim = int(cfg.get("max_per_claim", 6))
        self.paragraph_max = int(cfg.get("paragraph_max_chars", 2000))
        self.table_max = int(cfg.get("table_max_chars", 3000))
        self.snippet_max = int(cfg.get("snippet_max_chars", 240))
        alt = "|".join(re.escape(u) for u in sorted(self.units, key=len, reverse=True)) or "(?!x)x"
        self.unit_re = re.compile(r"^\s*(" + alt + r")", re.I)


def _paragraph(text: str, start: int, end: int, limit: int) -> tuple[int, int]:
    lo = 0
    for m in list(_BLANK_LINE.finditer(text, 0, start)) + list(_PAGE.finditer(text, 0, start)):
        lo = max(lo, m.end())
    hi = len(text)
    for rx in (_BLANK_LINE, _PAGE):
        m = rx.search(text, end)
        if m:
            hi = min(hi, m.start())
    return max(lo, start - limit), min(hi, end + limit)


def _table(text: str, start: int, end: int, limit: int) -> tuple[int, int] | None:
    caps = [m for m in _CAPTION.finditer(text, max(0, start - limit), start + 1)]
    if not caps:
        return None
    lo = caps[-1].start()
    hi = min(len(text), lo + limit)
    nxt = _CAPTION.search(text, lo + 1, hi)
    if nxt:
        hi = nxt.start()
    page = _PAGE.search(text, end, hi)
    if page:
        hi = page.start()
    return (lo, hi) if hi >= end else None


def regions(text: str, snippet: dict, cfg: FlowConfig) -> list[tuple[int, int, str]]:
    span = find_span(snippet.get("text") or "", text)
    if span is None:
        return []
    start, end = span
    out = []
    if snippet.get("snippet_type") == "table_cell":
        t = _table(text, start, end, cfg.table_max)
        if t:
            out.append((t[0], t[1], "table_cell"))
    lo, hi = _paragraph(text, start, end, cfg.paragraph_max)
    out.append((lo, hi, snippet.get("snippet_type") or "body"))
    return out


def _sentences(text: str, lo: int, hi: int):
    """(start, end) of the sentences in text[lo:hi], never crossing a page marker."""
    pieces, pos = [], lo
    for m in _PAGE.finditer(text, lo, hi):
        pieces.append((pos, m.start()))
        pos = m.end()
    pieces.append((pos, hi))
    for a, b in pieces:
        bounds, pos = [], a
        for m in _SENTENCE_END.finditer(text, a, b):
            bounds.append((pos, m.end()))
            pos = m.end()
        bounds.append((pos, b))
        for s, e in bounds:
            while s < e and text[s].isspace():
                s += 1
            while e > s and text[e - 1].isspace():
                e -= 1
            if s < e:
                yield s, e


def _label_before(norm: str, pos: int) -> str:
    i = pos
    while i > 0 and norm[i - 1] in " \t　":
        i -= 1
    j = i
    while j > 0 and norm[j - 1] not in _LABEL_STOP:
        j -= 1
    label = norm[j:i].strip()
    return re.sub(r"^[\d\s]+(?=\D)", "", label).strip()


def _label_after(norm: str, pos: int) -> str:
    j = pos
    while j < len(norm) and norm[j] not in _LABEL_STOP:
        j += 1
    return norm[pos:j].strip()


def _open_paren(norm: str, pos: int) -> int | None:
    depth = 0
    for i in range(pos - 1, -1, -1):
        ch = norm[i]
        if ch in ")）":
            depth += 1
        elif ch in "(（":
            if depth == 0:
                return i
            depth -= 1
    return None


def counts_in_sentence(sentence: str, cfg: FlowConfig) -> list[dict]:
    """Participant-flow counts of one sentence: [{"value", "unit", "label", "start", "end"}] (NFKC offsets)."""
    norm = unicodedata.normalize("NFKC", sentence).replace("−", "-")
    words = list(cfg.words.finditer(norm))
    if not words:
        return []
    out = []
    for m in util._NUM_RE.finditer(norm):
        token = m.group(0).replace(",", "")
        if "." in token or token.startswith(("-", "+")) or re.fullmatch(r"(?:19|20)\d\d", token):
            continue
        um = cfg.unit_re.match(norm[m.end():])
        if not um:
            continue
        if not any(w.start() - cfg.window <= m.end() and m.start() <= w.end() + cfg.window for w in words):
            continue
        label = _label_before(norm, m.start()) or _label_after(norm, m.end() + um.end())
        paren = _open_paren(norm, m.start())
        if paren is not None:
            outer = _label_before(norm, paren)
            outer = re.sub(r"\s*[\d,]+\s*(?:" + "|".join(re.escape(u) for u in cfg.units) + r")\s*$", "",
                           outer, flags=re.I).strip()
            if outer and outer != label:
                label = f"{outer}（{label}）" if label else outer
        if not label:
            label = min(words, key=lambda w: abs(w.start() - m.start())).group(0)
        out.append({"value": int(token), "unit": um.group(1), "label": label[:40],
                    "start": m.start(), "end": m.end()})
    return out


def _snippet_text(text: str, s: int, e: int, cfg: FlowConfig) -> str:
    sentence = text[s:e]
    if len(sentence) <= cfg.snippet_max:
        return sentence
    return sentence[:cfg.snippet_max].rstrip()


def add_flow_counts(extract: dict, text: str, settings: dict | None = None) -> tuple[dict, list[dict]]:
    """Return (extract with flow counts added to numeric claims, list of additions)."""
    cfg = FlowConfig(settings)
    additions: list[dict] = []
    out = None
    for idx, cand in enumerate(extract.get("claims") or []):
        claim = cand.get("claim") or {}
        num = claim.get("numeric")
        if not isinstance(num, dict) or num.get("value") in (None, "") or not (num.get("measure") or "").strip():
            continue
        have = NP.claim_numbers(claim)
        texts = [s.get("text") or "" for s in cand.get("snippets") or []]
        new_q, new_s = [], []
        seen_sentences = {util.normalize_for_match(t) for t in texts}
        for snip in list(cand.get("snippets") or []):
            for lo, hi, stype in regions(text, snip, cfg):
                for s, e in _sentences(text, lo, hi):
                    for c in counts_in_sentence(text[s:e], cfg):
                        if len(new_q) >= cfg.max_per_claim:
                            break
                        if float(c["value"]) in have:
                            continue
                        have.add(float(c["value"]))
                        new_q.append({"label": c["label"], "value": c["value"], "unit": c["unit"],
                                      "stage": None, "analysis_set": None, "reason": None})
                        quote = _snippet_text(text, s, e, cfg)
                        if not util.number_in_text(c["value"], quote):
                            quote = text[s:e]
                        key = util.normalize_for_match(quote)
                        if key not in seen_sentences and util.snippet_exists(quote, text):
                            seen_sentences.add(key)
                            new_s.append({"text": quote, "snippet_type": stype, "locator_hint": None})
                        additions.append({"claim_id": cand.get("id"), "value": c["value"], "unit": c["unit"],
                                          "label": c["label"], "snippet": quote[:200]})
        if new_q:
            if out is None:
                out = copy.deepcopy(extract)
            target = out["claims"][idx]
            target["claim"]["numeric"]["quantities"] = list(target["claim"]["numeric"].get("quantities")
                                                            or []) + new_q
            target["snippets"] = list(target.get("snippets") or []) + new_s
    return (out if out is not None else extract), additions

