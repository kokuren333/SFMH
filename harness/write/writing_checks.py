"""Writing checks WA-1..WA-4 of a draft body (WS-7; record only, never blocking).

    run(body, claims=None, *, resolve=None, pages=("top",)) -> [WritingCheck]
    repair_hints(results) -> [hint]

``WritingCheck = {"id", "passed", "blocking": "record", "gate": None, "count",
"counts", "details": [str], "items": [...]}``. These results are never part
of S8's ``checks``: S9 records them as ``writing_checks`` and they are counted
by none of ``blocking_failures``, ``repair_only_failures`` or the advice return
(G-1: style never stops publication, and never uses a repair round).

Definitions (WS-7 CP-0 の 1; the same in SFSH and SFMH):

WA-1  near-duplicate sentences across chapters. A sentence's character
      5-gram set g (number references replaced by "#", whitespace removed)
      against one sentence h of another chapter: |g∩h|/|g| >= 0.5. Only
      sentences ending in 。！？ and with at least 8 5-grams are compared
      (the same definition as ``ws6_runs/compare/count.py`` ``grams`` / near).
WA-2  sentences with 2 / 3 / 4+ number references (``DR.ANY_REF_RE``).
      Record only; no upper limit is set (G2 の 8).
WA-3  sentence-final hedges: certainty type (とされ／と評価され／とみられ・
      と見られ／と考えられ) and source type (と報告され／と論じられ／
      と指摘され／と言われ・といわれ). SFMH defines no certainty-level phrase
      among these (``write_article.v5`` gives only 「〜をおそらく減らします」),
      so nothing is excluded (``LEVEL_PHRASES``).
WA-4  sentence endings that are not です・ます. A plain-form sentence whose
      5-gram set overlaps a used claim's text by >= 0.5 is a copy ("copy",
      record only); the others are the writer's own ("own"). Headings and
      fragments without 。！？, noun endings and questions are counted
      separately and are not mixed-style.

Repair hints (WA-3 and WA-4 own only) are attached by S9 only to a round that
already goes back to S7 for another reason, and S7 keeps only those whose
block is already being rewritten (``s7_write``).
"""

from __future__ import annotations

import re
from typing import Any, Callable, Iterable

from . import draft as DR

RECORD = "record"
CHECK_IDS = ("WA-1", "WA-2", "WA-3", "WA-4")
VERSION = "ws7/1"

# Writer chapters of the article top (machine slots and the glossary excluded).
CHAPTERS = tuple(s for s in DR.TOP_SLOTS if s not in DR.MACHINE_SLOTS and s != "glossary")

NEAR_RATIO = 0.5
MIN_GRAMS = 8  # count.py: sentences with fewer 5-grams are not compared
GRAM_N = 5

HEDGE_CERTAINTY = ("とされ", "と評価され", "とみられ", "と見られ", "と考えられ")
HEDGE_SOURCE = ("と報告され", "と論じられ", "と指摘され", "と言われ", "といわれ")
# Phrases the harness fixed as its certainty-level words (not counted). None of the
# dictionary entries is one in SFMH (write_article.v5 / contract-sfmh M-3 の 3 /
# contract-facts F-5 の 2 name no level phrase other than 「おそらく〜」).
LEVEL_PHRASES: tuple[str, ...] = ()

REPAIR_HINT = "直せるなら直す。事実・数字・数値参照・必須の claim・留保は変えず、文末の言い方だけを直す。"

_SPLIT = re.compile(r"(?<=[。！？])|\n")
_FULL = re.compile(r"[。！？]$")
_TAIL_PARENS = re.compile(r"(（[^（）]*）)+$")
_DESU = re.compile(r"(です|ます|ません|でした|ました|でしょう|ください)[）)」』]*$")
_HIRAGANA = re.compile(r"[ぁ-ゖ]")
_HEDGE_RE = re.compile("(" + "|".join(map(re.escape, HEDGE_CERTAINTY + HEDGE_SOURCE)) + r")[ぁ-ゖ]*$")


# ---------------------------------------------------------------------------
# Sentences and 5-grams
# ---------------------------------------------------------------------------

def split_sentences(text: str) -> list[str]:
    """Sentences: split after 。！？ and at line breaks; empty pieces dropped."""
    return [s.strip() for s in _SPLIT.split(text or "") if s and s.strip()]


def block_texts(block: dict) -> list[str]:
    """The writer's text of a block (a table: one text per row, cells joined by " ／ ")."""
    if block.get("type") == "table":
        return [" ／ ".join(str(x) for x in row) for row in block.get("rows") or []]
    return [block.get("text") or ""]


def grams(text: str, n: int = GRAM_N) -> set[str]:
    """Character n-grams with number references as "#" and whitespace removed (count.py)."""
    s = re.sub(r"\s", "", DR.ANY_REF_RE.sub("#", text or ""))
    return {s[i:i + n] for i in range(len(s) - n + 1)}


def overlap(g: set, h: set) -> float:
    return len(g & h) / len(g) if g else 0.0


def sentences_of(body: dict, pages: Iterable[str] | None = ("top",),
                 resolve: Callable[[str, str], str] | None = None) -> list[dict]:
    """One row per sentence: page, slot, block, type, raw text and the shown text."""
    wanted = set(pages) if pages is not None else None
    rows = []
    for page, slot, i, block in DR.iter_blocks(body or {}):
        if wanted is not None and page not in wanted:
            continue
        if page == "top" and slot not in CHAPTERS:
            continue
        for text in block_texts(block):
            for s in split_sentences(text):
                rows.append({"page": page, "slot": slot, "block": i, "type": block.get("type"),
                             "raw": s, "shown": shown(s, resolve), "refs": len(DR.ANY_REF_RE.findall(s))})
    return rows


def shown(text: str, resolve: Callable[[str, str], str] | None) -> str:
    if resolve is None:
        return DR.ANY_REF_RE.sub("#", text)
    return "".join(p for _m, p in DR.substitute(text, resolve)) if DR.NUM_REF_RE.search(text) else text


def _where(r: dict) -> str:
    return f"{r['page']}/{r['slot']}[{r['block']}]"


def _core_end(s: str) -> str:
    return _TAIL_PARENS.sub("", s.rstrip("。！？")).rstrip()


def _result(cid: str, count: int, details: list[str], items: list, counts: dict | None = None) -> dict:
    return {"id": cid, "passed": count == 0, "blocking": RECORD, "gate": None, "count": count,
            "counts": counts or {}, "details": details, "items": items}


# ---------------------------------------------------------------------------
# WA-1..WA-4
# ---------------------------------------------------------------------------

def check_near_duplicates(rows: list[dict]) -> dict:
    """WA-1: sentences with a near-duplicate (5-gram >= 50%) in another chapter."""
    full = [r for r in rows if _FULL.search(r["shown"])]
    chapter = lambda r: (r["page"], r["slot"])  # noqa: E731
    gs = [grams(r["raw"]) for r in full]
    items, details = [], []
    for i, r in enumerate(full):
        g = gs[i]
        if len(g) < MIN_GRAMS:
            continue
        for j, r2 in enumerate(full):
            if chapter(r2) == chapter(r):
                continue
            ratio = overlap(g, gs[j])
            if gs[j] and ratio >= NEAR_RATIO:
                items.append({"where": _where(r), "text": r["shown"], "other": _where(r2),
                              "other_text": r2["shown"], "ratio": round(ratio, 3)})
                details.append(f"{_where(r)} ≒ {_where(r2)}: {r['shown']}")
                break
    return _result("WA-1", len(items), details, items)


def check_numbers_per_sentence(rows: list[dict]) -> dict:
    """WA-2: sentences with two or more number references, by 2 / 3 / 4+."""
    buckets = {"2": 0, "3": 0, "4+": 0}
    items, details = [], []
    for r in rows:
        n = r["refs"]
        if n < 2:
            continue
        buckets["4+" if n >= 4 else str(n)] += 1
        items.append({"where": _where(r), "refs": n, "text": r["shown"]})
        details.append(f"{_where(r)} ({n}): {r['shown']}")
    return _result("WA-2", len(items), details, items, buckets)


def hedge_of(sentence: str) -> tuple[str, str] | None:
    """(type, phrase) of a sentence-final hedge, or None. type: certainty | source."""
    core = _core_end(sentence)
    if any(re.search(re.escape(p) + r"[ぁ-ゖ]*$", core) for p in LEVEL_PHRASES):
        return None
    m = _HEDGE_RE.search(core)
    if not m:
        return None
    phrase = m.group(1)
    return ("source" if phrase in HEDGE_SOURCE else "certainty"), phrase


def check_hedges(rows: list[dict]) -> dict:
    """WA-3: sentence-final passive attribution, certainty and source types counted apart."""
    counts = {"certainty": 0, "source": 0}
    items, details = [], []
    for r in rows:
        hit = hedge_of(r["shown"])
        if not hit:
            continue
        kind, phrase = hit
        counts[kind] += 1
        items.append({"where": _where(r), "target": _target(r), "kind": kind, "phrase": phrase,
                      "text": r["shown"], "raw": r["raw"]})
        details.append(f"{_where(r)} [{kind}:{phrase}]: {r['shown']}")
    return _result("WA-3", len(items), details, items, counts)


def ending_kind(sentence: str) -> str:
    """desu_masu | plain | noun | question | fragment."""
    s = sentence.strip()
    if not _FULL.search(s):
        return "fragment"
    core = _core_end(s)
    if s.endswith("？") or core.endswith("か") or core.endswith("?"):
        return "question"
    if _DESU.search(core):
        return "desu_masu"
    if not core or not _HIRAGANA.match(core[-1]):
        return "noun"
    return "plain"


def check_mixed_endings(rows: list[dict], claim_texts: Iterable[str] = ()) -> dict:
    """WA-4: plain-form sentence endings; copies of a claim text are counted apart."""
    claim_grams = [g for g in (grams(t) for t in claim_texts if t) if g]
    counts = {"own": 0, "copy": 0, "noun": 0, "question": 0, "fragment": 0}
    items, details = [], []
    for r in rows:
        kind = ending_kind(r["shown"])
        if kind == "desu_masu":
            continue
        if kind != "plain":
            counts[kind] += 1
            items.append({"where": _where(r), "kind": kind, "text": r["shown"]})
            continue
        g = grams(r["shown"])
        best = max((overlap(g, h) for h in claim_grams), default=0.0)
        kind = "copy" if g and best >= NEAR_RATIO else "own"
        counts[kind] += 1
        items.append({"where": _where(r), "target": _target(r), "kind": kind, "claim_overlap": round(best, 3),
                      "text": r["shown"], "raw": r["raw"]})
        details.append(f"{_where(r)} [{kind}]: {r['shown']}")
    # The mixed-style count is plain-form sentences only (own + copy).
    return _result("WA-4", counts["own"] + counts["copy"], details, items, counts)


def _target(r: dict) -> dict:
    return {"page": r["page"], "slot": r["slot"], "block_index": r["block"]}


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------

def claim_resolver(ckg: Any) -> Callable[[str, str], str]:
    def repl(cid: str, path: str) -> str:
        claim = ckg.get("claim", cid) if ckg is not None else None
        try:
            return DR.resolve_path(claim or {}, path)[1]
        except DR.NumRefError:
            return "#"
    return repl


def used_claim_texts(body: dict, ckg: Any) -> list[str]:
    texts = []
    for cid in DR.claim_ids_in(body or {}):
        claim = ckg.get("claim", cid) if ckg is not None else None
        if claim and claim.get("text"):
            texts.append(claim["text"])
    return texts


def run(body: dict, claim_texts: Iterable[str] | None = None, *,
        resolve: Callable[[str, str], str] | None = None,
        pages: Iterable[str] | None = ("top",)) -> list[dict]:
    """WA-1..WA-4 of a draft body (pure). ``pages=None`` takes every page."""
    rows = sentences_of(body, pages, resolve)
    return [check_near_duplicates([r for r in rows if r["page"] == "top"]),
            check_numbers_per_sentence(rows),
            check_hedges(rows),
            check_mixed_endings(rows, claim_texts or ())]


def run_for(body: dict, ckg: Any, **kw) -> list[dict]:
    """``run`` with the claim texts and number values taken from the CKG view."""
    return run(body, used_claim_texts(body, ckg), resolve=claim_resolver(ckg), **kw)


def record(results: list[dict]) -> dict:
    """Compact record for S9's output (``writing_checks``)."""
    return {"version": VERSION, "pages": "top",
            "counts": {r["id"]: r["count"] for r in results},
            "checks": results}


def repair_hints(results: list[dict]) -> list[dict]:
    """Ride-along hints for a repair round that already happens (WA-3, WA-4 own only).

    One hint per (check, block), in the shape of S9's ``repairs`` items
    (``check_id``, ``target``, ``instruction``) with ``advisory: True`` and no
    ``drop_claim_ids``. WA-1, WA-2 and WA-4 copies are never hints.
    """
    grouped: dict[tuple, list[str]] = {}
    for r in results:
        if r["id"] not in ("WA-3", "WA-4"):
            continue
        for item in r["items"]:
            if "target" not in item or (r["id"] == "WA-4" and item.get("kind") != "own"):
                continue
            t = item["target"]
            grouped.setdefault((r["id"], t["page"], t["slot"], t["block_index"]), []).append(item["raw"])
    out = []
    for (cid, page, slot, index), sents in grouped.items():
        what = "受け身の言い方で文を閉じた文" if cid == "WA-3" else "です・ます で終わっていない文"
        quoted = "／".join(f"「{s}」" for s in dict.fromkeys(sents))
        out.append({"check_id": cid, "advisory": True,
                    "target": {"page": page, "slot": slot, "block_index": index},
                    "instruction": f"{REPAIR_HINT}（{cid} {what}: {quoted}）"})
    return out
