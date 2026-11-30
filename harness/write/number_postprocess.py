"""Machine post-processing of the draft's numbers (GATE_FIX A-2 / A-3, D-128).

    apply(body, ckg, *, excluded=()) -> dict

What a writer used to declare and what can be decided from the CKG and the
draft's structured fields alone is decided here, by the machine (contract
G-6 の 2), after S7's first write and after every repair round. No model is
called. Only additions: a field is set, a fixed note is appended; the writer's
sentences are never removed, reordered or rewritten (G-4 の 2).

- **Absolute-measure note (R-7-7, A-2).** Targets are the claim blocks of the
  article top's ``key_numbers`` whose claims are ``claim_type=key_number``,
  relative (``M.is_relative``) and without arm absolutes (``M.has_arm_absolute``).
  1. An absolute claim (``M.is_absolute``) already in the block's
     ``absolute_claim_ids`` is used as it is.
  2. Otherwise the CKG is searched: candidates are active absolute claims of the
     same source version (``source_version_id`` of an evidence snippet) whose
     population / intervention / comparator / outcome entity IDs all match
     (per role, as sets). No candidate and no partial match: the machine sets
     ``absolute_unavailable``. Full-match candidates: the machine puts them in
     ``absolute_claim_ids``. Only partial matches (some of those entity IDs in
     common): nothing is done, so R-7-7 sends the block to repair as before and
     stops after the budget -- putting the absolute value of another population
     beside a subgroup's OR would be wrong.
  3. The writer's ``absolute_unavailable`` is never read: it is set or removed here.
  ``structure_checks.check_key_numbers`` (the gate) is unchanged.
- **Source wording of a converted value (NP-1 (c), A-3).** A ``numeric.value``
  reference that ``structure_checks._converted_refs`` reports (a value converted
  from its source wording, ``NP.value_converted``, written without the wording in
  the same text) gets 「（原文の表記: {{num:<id>:numeric.source_expression}}）」
  right after it. A text that already shows the wording is left alone.

What was applied is recorded in ``meta["number_postprocess"]``. The record is
the state of the body (not a log of this call), so applying twice gives the same
body and the same record: an absolute ID or a note added by an earlier call is
recognised from the previous record.
"""

from __future__ import annotations

from typing import Any, Iterable

from . import draft as DR
from . import modules as M
from . import numbers as NP

META_KEY = "number_postprocess"
PICO_ROLES = ("population", "intervention", "comparator", "outcome")
SOURCE_PATH = "numeric.source_expression"


def source_note(cid: str) -> str:
    """The note appended after a converted value reference (A-3)."""
    return "（原文の表記: {{num:%s:%s}}）" % (cid, SOURCE_PATH)


# ---------------------------------------------------------------------------
# A-2: the absolute-measure note of a relative key number
# ---------------------------------------------------------------------------

def is_target(claim: dict | None) -> bool:
    """A key number R-7-7 asks an absolute measure (or the note) for."""
    return bool(claim) and claim.get("claim_type") == "key_number" and M.is_relative(claim) \
        and not M.has_arm_absolute(claim)


def pico(claim: dict) -> dict[str, frozenset]:
    """Entity IDs of the claim per PICO role (roles without an entity are absent)."""
    out: dict[str, set] = {}
    for e in claim.get("entities") or []:
        if isinstance(e, dict) and e.get("role") in PICO_ROLES and e.get("entity_id"):
            out.setdefault(e["role"], set()).add(e["entity_id"])
    return {r: frozenset(v) for r, v in out.items()}


def source_versions(claim: dict, ckg: Any) -> set[str]:
    out = set()
    for sid in claim.get("evidence") or []:
        sv = (ckg.get("snippet", sid) or {}).get("source_version_id")
        if sv:
            out.add(sv)
    return out


def _claims_of_versions(sv_ids: set[str], ckg: Any) -> list[dict]:
    ids: set[str] = set()
    if hasattr(ckg, "claims_for_source_version"):
        for sv in sorted(sv_ids):
            ids.update(ckg.claims_for_source_version(sv))
        claims = [ckg.get("claim", i) for i in sorted(ids)]
        return [c for c in claims if c]
    return [c for c in ckg.iter("claim") if source_versions(c, ckg) & sv_ids]


def absolute_candidates(claim: dict, ckg: Any, excluded: Iterable[str] = ()) -> tuple[list[str], list[str]]:
    """(full matches, partial matches): active absolute claims of the claim's source versions.

    Full: the same entity IDs for each of population / intervention / comparator /
    outcome. Partial: at least one of those (role, entity) pairs in common. A
    claim without PICO entities can match nothing fully (every absolute claim of
    its source versions is partial).
    """
    excluded = set(excluded)
    own = pico(claim)
    own_pairs = {(r, e) for r, ids in own.items() for e in ids}
    full, partial = [], []
    for c in _claims_of_versions(source_versions(claim, ckg), ckg):
        if c["id"] == claim["id"] or c["id"] in excluded or c.get("status", "active") != "active":
            continue
        if not M.is_absolute(c):
            continue
        other = pico(c)
        pairs = {(r, e) for r, ids in other.items() for e in ids}
        if own and other == own:
            full.append(c["id"])
        elif not own or pairs & own_pairs:
            partial.append(c["id"])
    return full, partial


def _previous(meta: dict, part: str) -> list[dict]:
    rec = meta.get(META_KEY) if isinstance(meta, dict) else None
    return [e for e in ((rec or {}).get(part) or []) if isinstance(e, dict)]


def absolute_notes(body: dict, ckg: Any, *, excluded: Iterable[str] = ()) -> list[dict]:
    """A-2 on the article top's key numbers; mutates ``body``; returns the record entries."""
    excluded = set(excluded)
    machine_added: dict[str, set] = {}
    for e in _previous(body.get("meta") or {}, "absolute"):
        for cid in e.get("claim_ids") or []:
            machine_added.setdefault(cid, set()).update(e.get("machine_added") or [])
    entries = []
    for i, block in enumerate((body.get("top") or {}).get("key_numbers") or []):
        if not isinstance(block, dict) or block.get("type") != "claim":
            continue
        targets = [cid for cid in block.get("claim_ids") or [] if is_target(ckg.get("claim", cid))]
        if not targets:
            continue
        where = f"top/key_numbers[{i}]"
        listed = list(block.get("absolute_claim_ids") or [])
        present = [a for a in listed if M.is_absolute(ckg.get("claim", a) or {})]
        earlier = set().union(*(machine_added.get(c, set()) for c in targets))
        entry: dict = {"where": where, "claim_ids": targets}
        if present:
            block.pop("absolute_unavailable", None)
            added = [a for a in present if a in earlier]
            entry.update(decision="ckg_absolute" if added else "draft_absolute",
                         absolute_claim_ids=present, machine_added=added)
            entries.append(entry)
            continue
        found = {cid: absolute_candidates(ckg.get("claim", cid), ckg, excluded) for cid in targets}
        partial_only = [cid for cid, (full, part) in found.items() if not full and part]
        full_ids = list(dict.fromkeys(a for full, _p in found.values() for a in full))
        if partial_only:
            # Only partially matching absolute claims: left to the writer's repair (R-7-7 fails).
            block.pop("absolute_unavailable", None)
            entry.update(decision="partial_match",
                         partial_claim_ids=sorted({a for cid in partial_only for a in found[cid][1]}))
        elif full_ids:
            block["absolute_claim_ids"] = listed + [a for a in full_ids if a not in listed]
            block.pop("absolute_unavailable", None)
            entry.update(decision="ckg_absolute", absolute_claim_ids=full_ids, machine_added=full_ids)
        else:
            block["absolute_unavailable"] = True
            entry.update(decision="unavailable")
        entries.append(entry)
    return entries


# ---------------------------------------------------------------------------
# A-3: the source wording beside a converted value
# ---------------------------------------------------------------------------

def _converted(cid: str, ckg: Any) -> bool:
    claim = ckg.get("claim", cid) if ckg is not None else None
    expr = ((claim or {}).get("numeric") or {}).get("source_expression")
    return bool(expr) and NP.value_converted(claim)


def annotate_text(text: str, ckg: Any) -> tuple[str, list[str]]:
    """``text`` with the source wording after each converted value lacking it; (text, claim IDs)."""
    refs = DR.num_refs(text)
    todo = [cid for cid, path in dict.fromkeys(refs) if path == "numeric.value"
            and (cid, SOURCE_PATH) not in refs and _converted(cid, ckg)]
    added = []
    for cid in dict.fromkeys(todo):
        m = next(m for m in DR.NUM_REF_RE.finditer(text) if m.group(1) == cid and m.group(2) == "numeric.value")
        text = text[:m.end()] + source_note(cid) + text[m.end():]
        added.append(cid)
    return text, added


def _texts(block: dict) -> list[tuple[tuple, str]]:
    """(location in the block, text) of the texts NP-1 (c) reads: text, caption, table cells."""
    out = []
    for key in ("text", "caption"):
        if isinstance(block.get(key), str) and block[key]:
            out.append(((key,), block[key]))
    for r, row in enumerate(block.get("rows") or []):
        if isinstance(row, list):
            for c, cell in enumerate(row):
                if isinstance(cell, str) and cell:
                    out.append((("rows", r, c), cell))
    return out


def _set_text(block: dict, loc: tuple, text: str) -> None:
    if loc[0] == "rows":
        block["rows"][loc[1]][loc[2]] = text
    else:
        block[loc[0]] = text


def _field(loc: tuple) -> str:
    return loc[0] if loc[0] != "rows" else f"rows[{loc[1]}][{loc[2]}]"


def source_notations(body: dict, ckg: Any) -> list[dict]:
    """A-3 on every block; mutates ``body``; returns the record entries (notes the machine owns)."""
    earlier = {e.get("claim_id") for e in _previous(body.get("meta") or {}, "source_notation")}
    entries = []
    for page, slot, i, block in DR.iter_blocks(body):
        if not isinstance(block, dict):
            continue
        for loc, text in _texts(block):
            new, added = annotate_text(text, ckg)
            if added:
                _set_text(block, loc, new)
            for cid in sorted(set(added) | {c for c in earlier if c and
                                             "{{num:%s:numeric.value}}%s" % (c, source_note(c)) in new}):
                entries.append({"where": f"{page}/{slot}[{i}]", "field": _field(loc), "claim_id": cid})
    return entries


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def apply(body: dict, ckg: Any, *, excluded: Iterable[str] = ()) -> dict:
    """A-2 and A-3 on ``body`` (mutated); the record is also put in ``meta["number_postprocess"]``.

    ``excluded`` are the claims the gate told S7 to stop using (D-59); they are
    never taken as absolute candidates.
    """
    record = {"absolute": absolute_notes(body, ckg, excluded=excluded),
              "source_notation": source_notations(body, ckg)}
    meta = body.get("meta")
    if record["absolute"] or record["source_notation"]:
        body["meta"] = dict(meta or {}, **{META_KEY: record})
    elif isinstance(meta, dict) and META_KEY in meta:
        body["meta"] = {k: v for k, v in meta.items() if k != META_KEY}
    return record
