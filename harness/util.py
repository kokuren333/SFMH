"""Shared primitives used by every SFMH component.

Only standard library. Every WP must use these helpers instead of re-implementing
them, so that hashing, normalisation and atomic writes behave identically
across the CKG, the job store, the cache and the site builder.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]

# ID prefixes for CKG records and jobs (docs/M1_CONTRACTS.md §2).
ID_PREFIXES = {
    "source": "src",
    "source_version": "sv",
    "snippet": "snp",
    "entity": "ent",
    "claim": "clm",
    "article": "art",
    "revision": "rev",
    "unreached_source": "unr",
    "job": "job",
    "merge": "mrg",
}
_ID_RE = re.compile(r"^(src|sv|snp|ent|clm|art|rev|unr|job|mrg)_[0-9a-f]{16}$")


def utf8_stdio() -> None:
    """Force UTF-8 on stdout/stderr (Windows defaults to cp932, P-02)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def now_iso() -> str:
    """Current time, JST-aware ISO 8601 with seconds (e.g. 2026-11-27T13:40:00+09:00)."""
    return _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=9))).isoformat(timespec="seconds")


def canonical_json(obj: Any) -> str:
    """Deterministic JSON text: sorted keys, UTF-8 (no ASCII escaping), LF, trailing newline."""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_json(obj: Any) -> str:
    return sha256_text(canonical_json(obj))


def new_id(kind: str, *content: str) -> str:
    """Immutable ID `<prefix>_<16 hex>`.

    With `content`, the ID is derived deterministically from it (use for
    content-addressed records: source_version, snippet). Without, it is random.
    """
    prefix = ID_PREFIXES[kind]
    if content:
        digest = sha256_text("\x1f".join((kind,) + tuple(content)))[:16]
    else:
        digest = secrets.token_hex(8)
    return f"{prefix}_{digest}"


def is_valid_id(value: str, kind: str | None = None) -> bool:
    if not isinstance(value, str) or not _ID_RE.match(value):
        return False
    return kind is None or value.startswith(ID_PREFIXES[kind] + "_")


def atomic_write_bytes(path: Path | str, data: bytes) -> None:
    """Write to a temp file in the same directory, fsync, then rename (R-16-7)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".part", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_text(path: Path | str, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def atomic_write_json(path: Path | str, obj: Any) -> None:
    atomic_write_text(path, canonical_json(obj))


def read_json(path: Path | str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Text normalisation
# ---------------------------------------------------------------------------

_WS_RE = re.compile(r"\s+")


def normalize_for_match(text: str) -> str:
    """Normalisation for snippet-existence checks (R-5-1, MC-3).

    NFKC (full/half width), unify whitespace/newlines to nothing, remove soft
    hyphens and zero-width characters, unify common dash/quote variants.
    Case is preserved (numbers and units matter); this is deliberately NOT as
    loose as `normalize_for_search`, so that fabricated text does not pass.
    """
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("­", "").replace("​", "").replace("﻿", "")
    text = re.sub(r"[‐-―−ー－]", "-", text)
    text = text.replace("‘", "'").replace("’", "'")
    text = text.replace("“", '"').replace("”", '"')
    # PDF extraction breaks words at line ends with "-\n"; join them.
    text = re.sub(r"-\s*\n\s*", "-", text)
    return _WS_RE.sub("", text)


def snippet_exists(snippet_text: str, source_text: str) -> bool:
    """True when the snippet occurs in the cached source text after normalisation."""
    needle = normalize_for_match(snippet_text)
    return bool(needle) and needle in normalize_for_match(source_text)


def _kata_to_hira(text: str) -> str:
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in text)


def normalize_for_search(text: str) -> str:
    """Normalisation for entity/alias matching and site search (R-5-3, R-12-17).

    NFKC, casefold, katakana -> hiragana, drop long-vowel marks, middle dots,
    hyphens and whitespace.
    """
    text = unicodedata.normalize("NFKC", text).casefold()
    text = _kata_to_hira(text)
    text = re.sub(r"[ー‐-―−\-・·・\s_/.,()（）\[\]「」『』]", "", text)
    return text


# Thousands groups only as 1-3 digits followed by exact ",ddd" groups; a comma
# after a decimal part is a separator ("RR 1.33，95% CI" after NFKC). The
# lookbehind is ASCII-only: CJK text directly before a number ("1日1500mg",
# "合計で18人") must not hide it (PL-0 A, D-57).
_NUM_RE = re.compile(r"(?<![0-9A-Za-z_.])[-+]?(?:\d{1,3}(?:,\d{3})+(?![0-9])(?:\.\d+)?|\d+(?:\.\d+)?)")


def numbers_in(text: str) -> list[str]:
    """Numeric strings in a text after NFKC (used by MC-2 / D-10 machine matching)."""
    text = unicodedata.normalize("NFKC", text).replace("−", "-")
    return [m.group(0).replace(",", "") for m in _NUM_RE.finditer(text)]


_DASHES = "-‐‑‒–—−－"

# GATE_BOUNDARY (D-111): the source side only. A number written directly after a word ending in
# two or more capital letters ("EDSS4.5 以上", "GCS8以下", "NIHSS5点") is outside ``_NUM_RE`` (its
# ASCII lookbehind keeps "HbA1c", "CD4", "Stage3" out of the body-side numbers, R-7-11 / MC-4).
# When the claim's value is looked for in a source text, such a number is read as a quantity
# only when a comparison, a score unit or a range follows it. A letter, a digit or "+" right
# after it ("CD4+", "CHA2DS2", "HbA1c") and anything else after it ("CD4 陽性", "FEV1.0%",
# "COVID19 の") keep it a name. ``_NUM_RE`` and ``numbers_in`` are unchanged.
_ACRONYM_NUM_RE = re.compile(r"(?<=[A-Z]{2})\d+(?:\.\d+)?(?![0-9A-Za-z+])")
_ACRONYM_QUANTITY_AFTER = re.compile(
    r"^\s*(?:以上|以下|未満|超|を超|より|点|ポイント|〜|～|~|[-‐‑‒–—]\s*\d|to\s*\d|"
    r"or\s+(?:more|less|higher|lower|greater|above|below|over|under|fewer)\b|"
    r"and\s+(?:above|below|over|under|higher|lower)\b|points?\b)", re.I)


def source_number_tokens(norm: str):
    """``(start, end, token)`` of the numbers of an NFKC/dash-normalised source text.

    ``_NUM_RE`` matches, plus the capital-word quantities of D-111 (unsigned). Used where a
    claim's value is looked for in its evidence (``number_in_text``, S4's ``double.number_spans``),
    never for the numbers an article body writes.
    """
    for m in _NUM_RE.finditer(norm):
        yield m.start(), m.end(), m.group(0)
    for m in _ACRONYM_NUM_RE.finditer(norm):
        if _ACRONYM_QUANTITY_AFTER.match(norm[m.end():]):
            yield m.start(), m.end(), m.group(0)


def number_in_text(value: float | int | str, text: str) -> bool:
    """True if `value` appears as a numeric string in `text` (tolerates trailing zeros).

    A negative value also matches an unsigned number directly preceded (spaces
    allowed) by a dash-like character that the tokenizer leaves unsigned:
    "WMD-2.52", "CI-1.18", "MD = – 110.74" (PL-0 B, D-57).
    `text` is a source text (a snippet): the capital-word quantities of D-111
    ("EDSS4.5 以上") count too.
    """
    try:
        target = float(str(value).replace(",", ""))
    except ValueError:
        return False
    norm = unicodedata.normalize("NFKC", text).replace("−", "-")
    for start, _end, group in source_number_tokens(norm):
        token = group.replace(",", "")
        try:
            number = float(token)
        except ValueError:
            continue
        if number == target:
            return True
        if target < 0 and number == -target and token[0] not in "+-":
            k = start - 1
            while k >= 0 and norm[k] in " 　\t":
                k -= 1
            if k >= 0 and norm[k] in _DASHES:
                k -= 1
                while k >= 0 and norm[k] in " 　\t":
                    k -= 1
                if k < 0 or not norm[k].isdigit():  # "5-10" is a range, not -10
                    return True
    return False
