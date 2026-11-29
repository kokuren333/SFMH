"""D-99: the chunks of a long guideline that S4 does not send to the model (no model call).

COND1_FIX2's third run (job_23fe41049c9e0e7c) extracted every chunk of three
Japanese guideline PDFs (JCS2020 24 chunks, JCS2024 14, JCS2025 31): 69 of S4's
85 first-extraction calls. 33 of those chunks are the guidelines' reference lists
and gave no claim; JCS2025 (pulmonary embolism / pulmonary hypertension) is about
another population, so D-98 drops every claim of it that does not name the
population.

A chunk is skipped, before any model call, when (``s4_checks.toml`` [chunk_select]):

1. ``reference_list``: it is a reference list — at least ``reference_min_entries``
   numbered entries (「123. Name AB, Name CD, …」) and at most
   ``reference_max_other_chars`` characters outside the entries (gaps between two
   entries longer than ``reference_entry_gap_chars``, and the text before the first
   / after the last). A chunk where the body ends and the list begins keeps its
   body and is extracted. A reference gives a title, never the guideline's own
   statement, so no claim of S4's kinds comes from it.
2. ``no_subject_term``: it names no subject term at all (S1's agents, their class
   words, the population / disease; Japanese or English). The guideline's own
   name does not count (it is printed in every page header).
   D-98 keeps a claim without a subject term only next to a subject agent, which
   such a chunk does not have within itself.
3. ``other_population``: the guideline is about another population (D-98 rule 1,
   the same density on the whole text) and the chunk names no population term. D-98
   then drops every claim of the chunk.

Only sources of ``source_types`` split into at least ``min_chunks`` chunks are
planned; every other source is extracted whole as before. (2) and (3) act only
where D-98 judges the claims (``subject_scope.guideline_applies``: a long
guideline and a subject with agents); elsewhere only (1) does. The plan is recorded
in the extraction (``chunks_skipped``) and in S4's output.
"""

from __future__ import annotations

import re
from typing import Any

from harness.extract import subject_scope as SS

# 「12. Sugimoto T, Hayakawa H,」 「59a. Name AB.」 「148. Latini R, …」 (numbered reference entries)
_REF_ENTRY_RE = re.compile(
    r"(?:^|\s)\d{1,4}[a-z]?\s*[.．]\s+[A-Z][A-Za-z'’\-]+(?:\s[A-Z][A-Za-z'’\-]+)?\s+[A-Z]{1,3}\s*[,，.]")


def settings(path=None) -> dict:
    return dict(SS._load(str(path or SS.SETTINGS_PATH)).get("chunk_select", {}))


def reference_profile(text: str, cfg: dict) -> dict:
    """Numbered reference entries in a chunk and the characters outside them."""
    gap = int(cfg.get("reference_entry_gap_chars", 800))
    pos = [m.start() for m in _REF_ENTRY_RE.finditer(text or "")]
    n = len(text or "")
    if not pos:
        return {"entries": 0, "other_chars": n}
    other = pos[0]
    for a, b in zip(pos, pos[1:]):
        if b - a > gap:
            other += b - a
    if n - pos[-1] > gap:
        other += n - pos[-1]
    return {"entries": len(pos), "other_chars": other}


def is_reference_list(text: str, cfg: dict) -> bool:
    prof = reference_profile(text, cfg)
    return (prof["entries"] >= int(cfg.get("reference_min_entries", 10))
            and prof["other_chars"] <= int(cfg.get("reference_max_other_chars", 3000)))


def applies(source: dict | None, n_chunks: int, cfg: dict) -> bool:
    return (bool(cfg.get("enabled", False))
            and (source or {}).get("source_type") in set(cfg.get("source_types") or [])
            and n_chunks >= int(cfg.get("min_chunks", 4)))


def screen_terms(scope: "SS.SubjectScope | None", ss_cfg: dict) -> "SS.SubjectTerms | None":
    """The terms a chunk must name to be extracted: the subject's agents, their class
    words and the population (not the guideline's own name, printed on every page)."""
    if scope is None or not (scope.agent or scope.population):
        return None
    return scope.agent.extended(SS.class_terms(scope.agent, ss_cfg) + scope.population.sorted_terms())


def plan(chunks: list, source: dict | None, text: str, scope: "SS.SubjectScope | None",
         cfg: dict | None = None, ss_cfg: dict | None = None, *,
         population_on: bool | None = None) -> list[dict]:
    """One entry per chunk: {"index", "extract", "reason", …} (reason None when extracted).

    ``population_on`` overrides D-98's density of the whole ``text`` (replay tests)."""
    cfg = settings() if cfg is None else cfg
    ss_cfg = SS.settings() if ss_cfg is None else ss_cfg
    if not applies(source, len(chunks), cfg):
        return [{"index": c.index, "extract": True, "reason": None} for c in chunks]
    # (2) and (3) follow D-98, so they act only where D-98 judges the source's claims.
    every = screen_terms(scope, ss_cfg) if SS.guideline_applies(source, len(chunks), scope, ss_cfg) else None
    if not cfg.get("skip_other_population", False) or every is None:
        population_on = True
    elif population_on is None:
        population_on = SS.population_profile(text, scope, ss_cfg)["population_on"]
    out = []
    for c in chunks:
        entry: dict[str, Any] = {"index": c.index, "extract": True, "reason": None, "chars": len(c.text)}
        if cfg.get("skip_reference_lists", False):
            prof = reference_profile(c.text, cfg)
            entry["reference_entries"] = prof["entries"]
            if (prof["entries"] >= int(cfg.get("reference_min_entries", 10))
                    and prof["other_chars"] <= int(cfg.get("reference_max_other_chars", 3000))):
                entry.update(extract=False, reason="reference_list")
        if entry["extract"] and every is not None:
            hit = every.matches(c.text)
            entry["subject_term"] = hit
            if hit is None and cfg.get("skip_without_subject_terms", False):
                entry.update(extract=False, reason="no_subject_term")
            elif not population_on and scope.population and scope.population.matches(c.text) is None:
                entry.update(extract=False, reason="other_population")
        out.append(entry)
    return out


def skipped(entries: list[dict]) -> list[dict]:
    return [{"index": e["index"], "reason": e["reason"]} for e in entries if not e["extract"]]
