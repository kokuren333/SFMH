"""Machine checks on aliases before S4 appends them to an entity (WP-M2-10).

PL-0 found aliases that name a different substance or concept (pramipexole with
「6-OHDA」, 塩酸プラミペキソール with 「塩酸ロピニロール」, the MDS criteria with the
society's abbreviation 「MDS」). An alias that is clearly wrong is not added; the
rejection is recorded. The entity matching rules (``EntityResolver.resolve``) do
not change: these checks only filter what is written.

Rejection reasons (each can be switched off in ``rules.toml`` [aliases]):
- ``sibling_entity``: the alias is the name of another entity listed in the same claim;
- ``other_entity_name``: the alias is the name of a different entity in the CKG
  (or created in this run), or one of its aliases, except an abbreviation that is
  also an abbreviation of another entity of the same type (abbreviations are
  legitimately shared, e.g. AF);
- ``abbr_part_of_name``: an abbreviation that is only a part of the entity's own
  name (「MDS」 of 「MDS臨床診断基準」), not an abbreviation of the whole name;
- ``abbr_not_from_name``: a Latin abbreviation whose letters are not a
  subsequence of the English name (「6-OHDA」 for pramipexole);
- ``type_script``: the alias type does not fit its script (an ``en`` alias without
  Latin letters or with Japanese, a ``reading`` with kanji or Latin letters).
"""

from __future__ import annotations

import re
import unicodedata
from typing import Callable, Iterable

from harness import util
from harness.extract import rules as R

_JA_RE = re.compile(r"[぀-ヿ㐀-鿿々〆ヵヶ]")
_KANJI_RE = re.compile(r"[㐀-鿿々〆]")
_LATIN_RE = re.compile(r"[A-Za-z]")


def _strip_paren(text: str) -> str:
    s = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"[(（][^()（）]*[)）]", " ", s)


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKC", text or "").casefold())


def _contains_run(hay: list[str], needle: list[str]) -> bool:
    n = len(needle)
    return n > 0 and any(hay[i:i + n] == needle for i in range(len(hay) - n + 1))


def _subsequence(needle: str, hay: str) -> bool:
    it = iter(hay)
    return all(ch in it for ch in needle)


def abbr_part_of_name(alias: str, names: Iterable[str | None]) -> bool:
    """The abbreviation is a strict part of one of the names (parenthetical glosses removed)."""
    want = _tokens(alias)
    if not want:
        return False
    for name in names:
        if not name:
            continue
        core = _strip_paren(name)
        toks = _tokens(core)
        if toks == want and not _JA_RE.search(core):
            continue                     # the alias is the whole name
        if _contains_run(toks, want):
            return True
    return False


def abbr_not_from_name(alias: str, name_en: str | None) -> bool:
    letters = re.sub(r"[^a-z]", "", unicodedata.normalize("NFKC", alias).casefold())
    if not name_en or not letters:
        return False
    hay = re.sub(r"[^a-z]", "", unicodedata.normalize("NFKC", name_en).casefold())
    return bool(hay) and not _subsequence(letters, hay)


def type_script_mismatch(alias: str, alias_type: str) -> bool:
    s = unicodedata.normalize("NFKC", alias)
    if alias_type == "en":
        return not _LATIN_RE.search(s) or bool(_JA_RE.search(s))
    if alias_type == "reading":
        return bool(_KANJI_RE.search(s) or _LATIN_RE.search(s))
    return False


class AliasChecker:
    """Decides whether an alias may be appended to an entity.

    ``lookup(text) -> ids`` finds entities by name/alias (CKG view and this run);
    ``get(id) -> record`` reads one.
    """

    def __init__(self, lookup: Callable[[str], Iterable[str]], get: Callable[[str], dict | None],
                 settings: dict | None = None):
        self.lookup = lookup
        self.get = get
        self.settings = settings if settings is not None else R.section("aliases")
        self.rejections: list[dict] = []

    def _on(self, key: str) -> bool:
        return bool(self.settings.get(key, True))

    def reason(self, alias: dict, *, entity: dict, entity_id: str | None,
               siblings: set[str] | frozenset = frozenset()) -> str | None:
        text = (alias.get("text") or "").strip()
        atype = alias.get("alias_type") or "ja"
        key = util.normalize_for_search(text)
        if not key:
            return None
        own = {util.normalize_for_search(n) for n in (entity.get("name_ja"), entity.get("name_en")) if n}
        if key in own:
            return None
        if self._on("reject_type_script_mismatch") and type_script_mismatch(text, atype):
            return "type_script"
        if key in siblings and self._on("reject_other_entity_name"):
            return "sibling_entity"
        if atype == "abbr":
            if self._on("reject_abbr_part_of_own_name") and \
                    abbr_part_of_name(text, (entity.get("name_ja"), entity.get("name_en"))):
                return "abbr_part_of_name"
            if self._on("reject_abbr_not_from_english_name") and _LATIN_RE.search(text) and \
                    abbr_not_from_name(text, entity.get("name_en")):
                return "abbr_not_from_name"
        if self._on("reject_other_entity_name"):
            for oid in self.lookup(text):
                if oid == entity_id:
                    continue
                other = self.get(oid) or {}
                names = {util.normalize_for_search(n) for n in (other.get("name_ja"), other.get("name_en")) if n}
                if key in names:
                    return "other_entity_name"
                shared_abbr = atype == "abbr" and other.get("entity_type") == entity.get("entity_type") and all(
                    a.get("alias_type") == "abbr" for a in other.get("aliases") or []
                    if util.normalize_for_search(a.get("text") or "") == key)
                if not shared_abbr:
                    return "other_entity_name"
        return None

    def filter(self, aliases: list[dict], *, entity: dict, entity_id: str | None,
               siblings: set[str] | frozenset = frozenset()) -> list[dict]:
        kept = []
        for a in aliases:
            why = self.reason(a, entity=entity, entity_id=entity_id, siblings=siblings)
            if why:
                self.rejections.append({"entity_id": entity_id, "entity": entity.get("name_ja"),
                                        "alias": a.get("text"), "alias_type": a.get("alias_type"),
                                        "reason": why})
                continue
            kept.append(a)
        return kept


def sibling_names(entities: list[dict], index: int) -> set[str]:
    """Normalised names of the other entities listed in the same claim (minus this entity's own names)."""
    me = entities[index]
    own = {util.normalize_for_search(n) for n in (me.get("name_ja"), me.get("name_en")) if n}
    out: set[str] = set()
    for j, e in enumerate(entities):
        if j == index or not isinstance(e, dict):
            continue
        for n in (e.get("name_ja"), e.get("name_en")):
            if n and util.normalize_for_search(n):
                out.add(util.normalize_for_search(n))
    return out - own


__all__ = ["AliasChecker", "abbr_part_of_name", "abbr_not_from_name", "type_script_mismatch",
           "sibling_names"]
