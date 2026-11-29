"""D-91: tell a fetch failure page from a document by its extracted text.

Some servers answer a failed fetch with HTTP 200/203 and an HTML page: an
error page ("URLに誤りがあります"), a cookie or JavaScript requirement, a bot
challenge. HTTP status alone cannot catch these, so the extracted text is
checked against data rules from `[fetch.failure_page]` in config/sfmh.toml.

A rule fires only when BOTH hold:
* the page is short: visible characters (whitespace excluded) <= `max_chars`;
* it carries at least `min_hits` signals: 1 if the title line (first non-empty
  line, i.e. the HTML <title>) contains one of `title_any`, plus 1 for every
  distinct entry of `phrases` found in the text.

The length condition keeps real documents safe: a package insert or a paper
page that mentions "cookie" or "JavaScript" in its footer is long and never
matches. Matching is NFKC-normalised and case-insensitive. Deterministic; no
model call.
"""
from __future__ import annotations

import re
import unicodedata

# FetchResult.reason values a rule may map to (harness.services.FetchResult).
FAILURE_REASONS = ("broken_link", "error")
_PAGE_MARK = re.compile(r"^\[\[page \d+\]\]$")


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").casefold()


def validate_rules(rules) -> tuple[dict, ...]:
    """Checked copies of the configured rules; ValueError on a malformed one."""
    if not isinstance(rules, list) or not rules:
        raise ValueError("fetch.failure_page.rules: expected a nonempty array of tables")
    out, seen = [], set()
    for index, rule in enumerate(rules):
        where = f"fetch.failure_page.rules[{index}]"
        if not isinstance(rule, dict):
            raise ValueError(f"{where}: expected a table")
        rid = rule.get("id")
        if not isinstance(rid, str) or not rid.strip() or rid in seen:
            raise ValueError(f"{where}.id: a unique nonempty string is required")
        seen.add(rid)
        if rule.get("reason") not in FAILURE_REASONS:
            raise ValueError(f"{where}.reason: must be one of {FAILURE_REASONS}")
        for key in ("max_chars", "min_hits"):
            value = rule.get(key)
            if type(value) is not int or value < 1:
                raise ValueError(f"{where}.{key}: a positive integer is required")
        title_any = rule.get("title_any")
        phrases = rule.get("phrases")
        if not isinstance(title_any, list) or not all(isinstance(t, str) and t.strip() for t in title_any):
            raise ValueError(f"{where}.title_any: an array of nonempty strings is required (may be empty)")
        if not isinstance(phrases, list) or not phrases or not all(isinstance(p, str) and p.strip() for p in phrases):
            raise ValueError(f"{where}.phrases: a nonempty array of nonempty strings is required")
        if rule["min_hits"] > len(phrases) + (1 if title_any else 0):
            raise ValueError(f"{where}.min_hits: larger than the number of possible signals")
        out.append({"id": rid, "reason": rule["reason"], "max_chars": rule["max_chars"],
                    "min_hits": rule["min_hits"], "title_any": tuple(_norm(t) for t in title_any),
                    "phrases": tuple(dict.fromkeys(_norm(p) for p in phrases))})
    return tuple(out)


def rules_from_config(config) -> tuple[dict, ...]:
    """Rules from `config["fetch"]["failure_page"]`; empty when the table is absent."""
    section = ((config or {}).get("fetch") or {}).get("failure_page")
    if not section:
        return ()
    return validate_rules(section.get("rules"))


def _title_line(text: str) -> str:
    for line in (text or "").splitlines():
        line = line.strip()
        if line and not _PAGE_MARK.match(line):
            return line
    return ""


def visible_chars(text: str) -> int:
    lines = [ln for ln in (text or "").splitlines() if not _PAGE_MARK.match(ln.strip())]
    return len(re.sub(r"\s", "", "".join(lines)))


def detect(text: str, rules) -> dict | None:
    """``{"id", "reason", "hits", "chars"}`` of the first matching rule, else None."""
    if not rules:
        return None
    chars = visible_chars(text)
    body = _norm(text)
    title = _norm(_title_line(text))
    for rule in rules:
        if chars > rule["max_chars"]:
            continue
        hits = [p for p in rule["phrases"] if p in body]
        title_hit = any(t in title for t in rule["title_any"])
        if len(hits) + (1 if title_hit else 0) >= rule["min_hits"]:
            return {"id": rule["id"], "reason": rule["reason"],
                    "hits": (["title"] if title_hit else []) + hits, "chars": chars}
    return None


def detail_of(found: dict) -> str:
    return f"failure_page:{found['id']}"
