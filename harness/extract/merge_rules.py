"""Whether a proposed entity may be merged into an existing entity (WP-M2-10b).

PL-0 (LEDGER §5 PL-0 所見 (4)) merged 「塩酸プラミペキソール」 into ロピニロール because
the proposal carried the alias 「塩酸ロピニロール」 and the CKG knew only ropinirole.
``alias_merge_allowed`` refuses a merge on clear lexical conflicts; correct merges
(Japanese/English, abbreviation expansion, brand name, old name) are unchanged.

The function is pure: it reads the two records and the rule values in
``rules.toml`` [merge]. It never calls a model. Checks that need the CKG (the
alias names another entity) come in through the optional ``alias_reason``
callback, so S1's resolver can use the same function with or without a CKG
lookup.

Order of the rules (the first that applies decides):
1. ``type_mismatch``: the entity types differ -> refuse.
2. ``same_name``: the normalised Japanese names are equal -> allow.
3. ``name_en_mismatch``: both sides have an English name and the proposal's
   English name, normalised (salt/hydrate words and a possessive ``'s`` removed),
   matches none of the existing record's Latin names/aliases, and neither is a
   letter subsequence of the other -> refuse. All-capital names (abbreviations)
   are not judged.
4. ``name_match``: a main name of the proposal (name_ja, name_en) equals a name or
   alias of the existing record -> allow.
5. Otherwise the match came only through the proposal's aliases. Each matching
   alias is checked (alias type vs script, abbreviation that is only a part of the
   proposal's name or whose letters do not come from its English name, salt form
   with a different stem, ``alias_reason``). If none passes -> refuse
   (``alias_only:<reason>``), else allow (``alias_match``).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Callable, Iterable

from harness import util
from harness.extract import aliases as A
from harness.extract import rules as R

AliasReason = Callable[[dict], "str | None"]


def _settings(settings: dict | None) -> dict:
    return settings if settings is not None else R.section("merge")


def _on(settings: dict, key: str) -> bool:
    return bool(settings.get(key, True))


def en_tokens(text: str | None, ignore: Iterable[str] = ()) -> tuple[str, ...]:
    """Tokens of an English name for comparison: NFKC, casefold, Latin/digit runs,
    without a possessive 's and the ignored words (salts, hydrates)."""
    s = unicodedata.normalize("NFKC", text or "").casefold().replace("’", "'")
    s = re.sub(r"'s\b", "", s)
    drop = {w.casefold() for w in ignore}
    return tuple(t for t in re.findall(r"[a-z0-9]+", s) if t not in drop)


def en_key(text: str | None, ignore: Iterable[str] = ()) -> str:
    return "".join(en_tokens(text, ignore))


def _looks_abbr(text: str) -> bool:
    s = unicodedata.normalize("NFKC", text or "")
    return bool(re.search(r"[A-Z]", s)) and not re.search(r"[a-z]", s)


def _subseq_compatible(a: tuple[str, ...], b: tuple[str, ...], min_len: int) -> bool:
    """One name is an abbreviation-like letter subsequence of the other (L-dopa / levodopa).
    A whole-word part (dopamine / dopamine agonist) is a broader or narrower term, not this."""
    short, long_ = sorted((a, b), key=lambda t: len("".join(t)))
    if A._contains_run(list(long_), list(short)):
        return False
    s, l_ = "".join(short), "".join(long_)
    return len(s) >= min_len and s[0] == l_[0] and A._subsequence(s, l_)


def name_en_conflict(existing: dict, proposal: dict, settings: dict | None = None) -> bool:
    st = _settings(settings)
    p_en = (proposal.get("name_en") or "").strip()
    e_en = (existing.get("name_en") or "").strip()
    if not p_en or not e_en or _looks_abbr(p_en) or _looks_abbr(e_en):
        return False
    ignore = st.get("en_ignore_words", [])
    pk = en_tokens(p_en, ignore)
    if not pk:
        return False
    latin = [e_en] + [a.get("text") or "" for a in existing.get("aliases") or []
                      if A._LATIN_RE.search(a.get("text") or "") and not A._JA_RE.search(a.get("text") or "")]
    keys = {en_tokens(t, ignore) for t in latin} - {()}
    if any("".join(pk) == "".join(k) for k in keys):
        return False
    min_len = int(st.get("en_subsequence_min_len", 3))
    return not any(_subseq_compatible(pk, k, min_len) for k in keys)


def _salt_split(text: str, affixes: list[str]) -> tuple[str, bool]:
    """(stem, had_salt) of a Japanese drug name; affixes are stripped from either end."""
    s = util.normalize_for_search(text)
    found = False
    changed = True
    while changed and s:
        changed = False
        for aff in affixes:
            if s.startswith(aff) and len(s) > len(aff):
                s, found, changed = s[len(aff):], True, True
            elif s.endswith(aff) and len(s) > len(aff):
                s, found, changed = s[:-len(aff)], True, True
    return s, found


def salt_stem_mismatch(name: str | None, alias: str, settings: dict | None = None) -> bool:
    """Both carry a salt/hydrate word and their stems differ (「塩酸プラミペキソール」 vs
    「塩酸ロピニロール」). A brand or a different-stem old name without a salt word is not judged."""
    if not name:
        return False
    st = _settings(settings)
    affixes = sorted({util.normalize_for_search(a) for a in st.get("ja_salt_affixes", [])} - {""},
                     key=len, reverse=True)
    n_stem, n_salt = _salt_split(name, affixes)
    a_stem, a_salt = _salt_split(alias, affixes)
    if not (n_salt and a_salt and n_stem and a_stem):
        return False
    return n_stem != a_stem and n_stem not in a_stem and a_stem not in n_stem


def _names(rec: dict) -> set[str]:
    out = {util.normalize_for_search(rec.get("name_ja") or ""), util.normalize_for_search(rec.get("name_en") or "")}
    out.update(util.normalize_for_search(a.get("text") or "") for a in rec.get("aliases") or [])
    out.discard("")
    return out


def alias_problem(alias: dict, proposal: dict, settings: dict | None = None,
                  alias_reason: AliasReason | None = None) -> str | None:
    """Why an alias of the proposal cannot carry a merge on its own (None = it can)."""
    st = _settings(settings)
    text = (alias.get("text") or "").strip()
    atype = alias.get("alias_type") or "ja"
    names = (proposal.get("name_ja"), proposal.get("name_en"))
    if A.type_script_mismatch(text, atype):
        return "type_script"
    if atype == "abbr":
        if A.abbr_part_of_name(text, names):
            return "abbr_part_of_name"
        if A._LATIN_RE.search(text) and A.abbr_not_from_name(text, proposal.get("name_en")):
            return "abbr_not_from_name"
    if _on(st, "refuse_salt_stem_mismatch") and salt_stem_mismatch(proposal.get("name_ja"), text, st):
        return "salt_stem_mismatch"
    if alias_reason is not None:
        why = alias_reason(alias)
        if why:
            return why
    return None


def alias_merge_allowed(existing: dict, proposal: dict, *, settings: dict | None = None,
                        alias_reason: AliasReason | None = None) -> tuple[bool, str]:
    """(allowed, reason) for merging ``proposal`` (name_ja, name_en, entity_type,
    aliases[{text, alias_type}]) into the ``existing`` entity record."""
    st = _settings(settings)
    if _on(st, "refuse_type_mismatch") and \
            (existing.get("entity_type") or "concept") != (proposal.get("entity_type") or "concept"):
        return False, "type_mismatch"
    p_ja = util.normalize_for_search(proposal.get("name_ja") or proposal.get("name_en") or "")
    if p_ja and p_ja == util.normalize_for_search(existing.get("name_ja") or ""):
        return True, "same_name"
    if _on(st, "refuse_name_en_mismatch") and name_en_conflict(existing, proposal, st):
        return False, "name_en_mismatch"
    known = _names(existing)
    main = {util.normalize_for_search(n) for n in (proposal.get("name_ja"), proposal.get("name_en")) if n}
    if main & known:
        return True, "name_match"
    matched = [a for a in proposal.get("aliases") or []
               if util.normalize_for_search(a.get("text") or "") in known]
    if not matched:
        return False, "no_match"
    if not _on(st, "refuse_bad_alias_only"):
        return True, "alias_match"
    problems = [alias_problem(a, proposal, st, alias_reason) for a in matched]
    if all(problems):
        return False, f"alias_only:{problems[0]}"
    return True, "alias_match"


__all__ = ["alias_merge_allowed", "alias_problem", "name_en_conflict", "salt_stem_mismatch", "en_key",
           "en_tokens"]
