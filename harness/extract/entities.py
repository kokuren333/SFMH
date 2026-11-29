"""Entity matching and alias appends for S4 (R-5-3, R-5-4, R-5-5).

Rules
- The extracted entity's own names (name_ja, name_en) are looked up with
  `find_entity` (normalised match over names and alias tables). Exactly one
  match of the same entity_type -> reuse it and append the new names/aliases.
- A match found only through the extracted *aliases*, or several equally good
  matches, or a match of a different type -> do not guess: create a new entity
  with `same_as_candidates` (never merge entities automatically).
- Entities created during this run are remembered locally, because the
  CKGView snapshot does not see diff writes made after it was opened.
- Aliases (and names appended as aliases) pass `aliases.AliasChecker` before they
  are written (WP-M2-10): one that names another entity, is only a part of the
  entity's own name, or does not fit its alias type is not written and is
  recorded in `alias_rejections`.
- A candidate found by the lookup is merged only if
  `merge_rules.alias_merge_allowed` allows it (WP-M2-10b): a different type, an
  English name that clearly differs, or a match carried only by aliases that fail
  the alias checks is not merged; a new entity is created with the refused
  candidate in `same_as_candidates`, and the refusal is recorded in
  `merge_refusals`. Correct merges (ja/en, abbreviation, brand, old name) are unchanged.

Not thread-safe: call from the stage's main thread only.
"""

from __future__ import annotations

from typing import Any

from harness import util
from harness.ckg.diff import alias_key, resolve_now
from harness.extract.aliases import AliasChecker
from harness.extract.merge_rules import alias_merge_allowed


class EntityResolver:
    def __init__(self, view: Any, writer: Any, *, job_id: str | None, now: Any = None,
                 preferred: list[dict] | None = None):
        self.view = view
        self.writer = writer
        self.job_id = job_id
        self.now = now
        self.local: dict[str, dict] = {}            # new entities created in this run
        self.new_count = 0
        self.aliases_added = 0
        self.checker = AliasChecker(lambda text: self._find([text]), self.get)
        self._siblings: frozenset = frozenset()
        self.merge_refusals: list[dict] = []        # merges refused by alias_merge_allowed
        # S1 subject entities: {normalised name -> entity_id} (only ids that exist).
        self.preferred: dict[str, str] = {}
        for ent in preferred or []:
            eid = ent.get("entity_id") or ent.get("id")
            if not eid or self.get(eid) is None:
                continue
            for name in (ent.get("name_ja"), ent.get("name_en"), ent.get("name"), *(ent.get("aliases") or [])):
                if isinstance(name, dict):
                    name = name.get("text")
                if name and util.normalize_for_search(name):
                    self.preferred.setdefault(util.normalize_for_search(name), eid)

    # -- lookup ---------------------------------------------------------------
    def get(self, eid: str) -> dict | None:
        return self.local.get(eid) or self.writer.get("entity", eid) or self.view.get("entity", eid)

    def _names(self, rec: dict) -> set[str]:
        out = {util.normalize_for_search(rec.get("name_ja") or "")}
        if rec.get("name_en"):
            out.add(util.normalize_for_search(rec["name_en"]))
        out.update(util.normalize_for_search(a.get("text", "")) for a in rec.get("aliases", []))
        out.discard("")
        return out

    def _find(self, texts: list[str]) -> set[str]:
        texts = [t for t in texts if t and util.normalize_for_search(t)]
        found = set(self.view.find_entity(texts[0], texts[1:])) if texts else set()
        norms = {util.normalize_for_search(t) for t in texts}
        for eid, rec in self.local.items():
            if self._names(rec) & norms:
                found.add(eid)
        return found

    # -- resolve ----------------------------------------------------------------
    @property
    def alias_rejections(self) -> list[dict]:
        return self.checker.rejections

    def resolve(self, ent: dict, *, source_id: str | None, siblings: set[str] | None = None) -> str:
        """Entity id for an extracted entity. `siblings`: normalised names of the other
        entities of the same claim (an alias equal to one of them is not written)."""
        self._siblings = frozenset(siblings or ())
        try:
            return self._resolve(ent, source_id=source_id)
        finally:
            self._siblings = frozenset()

    def _resolve(self, ent: dict, *, source_id: str | None) -> str:
        name_ja = (ent.get("name_ja") or "").strip() or (ent.get("name_en") or "").strip()
        if not name_ja:
            raise ValueError("entity without a name")
        name_en = (ent.get("name_en") or "").strip() or None
        etype = ent.get("entity_type") or "concept"
        aliases = [a for a in ent.get("aliases") or [] if (a.get("text") or "").strip()]

        for n in (name_ja, name_en):
            eid = self.preferred.get(util.normalize_for_search(n or ""))
            if eid:
                rec = self.get(eid)
                if rec and rec.get("entity_type") == etype:
                    self._append(eid, name_ja, name_en, aliases, source_id)
                    return eid

        proposal = {"name_ja": name_ja, "name_en": name_en, "entity_type": etype, "aliases": aliases}
        strong = self._find([name_ja] + ([name_en] if name_en else []))
        weak = self._find([a["text"] for a in aliases]) - strong
        same_strong = sorted(e for e in strong if (self.get(e) or {}).get("entity_type") == etype)
        if same_strong:
            allowed = [e for e in same_strong if self._merge_ok(e, proposal)]
            if not allowed:
                return self._create(etype, name_ja, name_en, aliases, source_id,
                                    candidates=sorted(strong | weak))
            same_strong = allowed
        if len(same_strong) == 1:
            self._append(same_strong[0], name_ja, name_en, aliases, source_id)
            return same_strong[0]
        if len(same_strong) > 1:
            exact = [e for e in same_strong
                     if util.normalize_for_search(name_ja) == util.normalize_for_search(self.get(e)["name_ja"])]
            if len(exact) == 1:
                self._append(exact[0], name_ja, name_en, aliases, source_id)
                return exact[0]
            return self._create(etype, name_ja, name_en, aliases, source_id, candidates=same_strong)
        same_weak = sorted(e for e in weak if (self.get(e) or {}).get("entity_type") == etype)
        non_abbr = [a for a in aliases if a.get("alias_type") != "abbr"]
        if len(same_weak) == 1 and non_abbr and self._find([a["text"] for a in non_abbr]) & set(same_weak)                 and self._merge_ok(same_weak[0], proposal):
            self._append(same_weak[0], name_ja, name_en, aliases, source_id)
            return same_weak[0]
        return self._create(etype, name_ja, name_en, aliases, source_id,
                            candidates=sorted(strong | weak))

    def _merge_ok(self, eid: str, proposal: dict) -> bool:
        rec = self.get(eid) or {}

        def alias_reason(alias: dict) -> str | None:
            return self.checker.reason(alias, entity=proposal, entity_id=eid, siblings=self._siblings)

        ok, why = alias_merge_allowed(rec, proposal, alias_reason=alias_reason)
        if not ok:
            self.merge_refusals.append({"entity_id": eid, "entity": rec.get("name_ja"),
                                        "proposal": proposal["name_ja"], "reason": why})
        return ok

    # -- writes -----------------------------------------------------------------
    def _alias_dicts(self, items: list[dict], source_id: str | None) -> list[dict]:
        now = resolve_now(self.now)
        return [{"text": a["text"].strip(), "alias_type": a["alias_type"],
                 "origin": {"job_id": self.job_id, "source_id": source_id}, "added_at": now}
                for a in items]

    def _append(self, eid: str, name_ja: str, name_en: str | None, aliases: list[dict],
                source_id: str | None) -> None:
        rec = self.get(eid)
        existing = {alias_key(a) for a in rec.get("aliases", [])}
        names = {util.normalize_for_search(rec.get("name_ja") or ""),
                 util.normalize_for_search(rec.get("name_en") or "")}
        wanted = [{"text": name_ja, "alias_type": "ja"}]
        if name_en:
            wanted.append({"text": name_en, "alias_type": "en"})
        wanted += [{"text": a["text"], "alias_type": a.get("alias_type") or "ja"} for a in aliases]
        new, seen = [], set()
        for a in wanted:
            key = (util.normalize_for_search(a["text"]), a["alias_type"])
            if not key[0] or key in existing or key in seen:
                continue
            if key[0] in names and a["alias_type"] in ("ja", "en"):
                continue  # already the canonical name
            seen.add(key)
            new.append(a)
        new = self.checker.filter(new, entity=rec, entity_id=eid, siblings=self._siblings)
        if not new:
            return
        if eid in self.local:
            rec = dict(rec)
            rec["aliases"] = list(rec.get("aliases", [])) + self._alias_dicts(new, source_id)
            self.writer.add(rec)
            self.local[eid] = rec
        else:
            self.writer.add_aliases(eid, self._alias_dicts(new, source_id), source_id=source_id)
        self.aliases_added += len(new)

    def _create(self, etype: str, name_ja: str, name_en: str | None, aliases: list[dict],
                source_id: str | None, *, candidates: list[str]) -> str:
        items, seen = [], {util.normalize_for_search(name_ja), util.normalize_for_search(name_en or "")}
        for a in aliases:
            key = util.normalize_for_search(a["text"])
            if key and key not in seen:
                seen.add(key)
                items.append({"text": a["text"], "alias_type": a.get("alias_type") or "ja"})
        items = self.checker.filter(items, entity={"name_ja": name_ja, "name_en": name_en, "entity_type": etype},
                                    entity_id=None, siblings=self._siblings)
        rec = {"id": util.new_id("entity"), "record_type": "entity", "schema_version": 1,
               "entity_type": etype, "name_ja": name_ja, "name_en": name_en, "codes": {},
               "aliases": self._alias_dicts(items, source_id),
               "same_as_candidates": sorted(set(candidates))}
        self.writer.add(rec)
        self.local[rec["id"]] = rec
        self.new_count += 1
        self.aliases_added += len(items)
        return rec["id"]
