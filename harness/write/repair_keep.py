"""A repair keeps the required claims of the article top (COND1_FIX3 P1, D-95).

    keep_required(before, body, ckg, *, targets, excluded) -> dict

S7's repair mode (S9 ``repairs`` and S8 ``advice``) lets the writer rewrite the
targeted blocks, or whole slots. A rewrite may lose the ID of a claim that MC-6
requires on the article top, although a repair may only add (contract G-4 の 2).
After the replacements are applied, this module checks mechanically (G-6) that
every required claim that was on the top before the repair is still there, and
puts the lost ones back. No model is called.

- "Required" is MC-6's own rule (``structure_checks.check_top_complete``): an
  active conclusion or contraindication, a decisive key number, a severe harm.
- Claims the gate told S7 to stop using (``drop_claim_ids``, D-59; collected in
  ``excluded``) are never put back.
- How a lost claim is put back, first candidate that passes the block checks:
  1. ``original_block``: the block it was in before the repair, at its old place,
     only when that block was not a repair target itself and its slot was
     opened only by add-only repairs (MC-6, MC-16, NP-2) or by advice. Those
     repairs ask to add blocks and keep the existing ones, so the block holds no
     defect the repair was fixing.
  2. ``claim_text``: a new claim block in the same slot at the old place, whose
     text is the claim's own text with every number that is a payload value
     written as a ``{{num:...}}`` reference. A key number put in ``key_numbers``
     gets its numbers drawn from the payload by the renderer, and keeps the
     absolute-measure fields of its old block (R-7-7). The rewritten block that
     dropped the claim is left as the repair wrote it, so the fixed defect
     (R-7-11, NP-1, a review finding) does not come back.
  Every candidate block must pass the deterministic block checks the gate runs
  on it (draft schema, MC-4, R-7-11, number references, NP-1, R-7-7, and the
  per-claim MC-2). A claim no candidate can carry is left out and recorded;
  MC-6 then stops as before (the gate is unchanged).
"""

from __future__ import annotations

import copy
import re
from typing import Any, Iterable

from . import draft as DR
from . import numbers as NP
from . import structure_checks as SC

#: Repairs whose only request is to add blocks while keeping the existing ones.
#: ``SCORING`` is S7's own scoring-breakdown repair (SCALE_CONTENT D-123, not a gate check).
ADD_ONLY_CHECKS = frozenset({"MC-6", "MC-16", "NP-2", "SCORING"})
ADVICE = "advice"

_NUM_TOKEN = re.compile(r"(?<![0-9A-Za-z_.])(?:\d{1,3}(?:,\d{3})+(?![0-9])(?:\.\d+)?|\d+(?:\.\d+)?)")


def is_required_top(claim: dict | None) -> bool:
    """MC-6's rule for a claim that must be on the article top."""
    if not claim or claim.get("status", "active") != "active":
        return False
    t = claim.get("claim_type")
    return (t in ("conclusion", "contraindication") or (t == "key_number" and bool(claim.get("decisive")))
            or (t == "harm" and bool(claim.get("severe"))))


def block_claim_ids(block: dict) -> list[str]:
    ids = list(block.get("claim_ids") or []) + list(block.get("absolute_claim_ids") or [])
    for text in DR.block_texts(block):
        ids += [cid for cid, _p in DR.num_refs(text)]
    return list(dict.fromkeys(ids))


def _top_locations(body: dict) -> dict[str, list[tuple[str, int, dict]]]:
    out: dict[str, list[tuple[str, int, dict]]] = {}
    for page, slot, i, block in DR.iter_blocks(body):
        if page == "top" and isinstance(block, dict):
            for cid in block_claim_ids(block):
                out.setdefault(cid, []).append((slot, i, block))
    return out


# ---------------------------------------------------------------------------
# Candidate blocks
# ---------------------------------------------------------------------------

def _payload_paths(claim: dict) -> list[tuple[str, float]]:
    num = claim.get("numeric") if isinstance(claim.get("numeric"), dict) else {}
    out: list[tuple[str, Any]] = [(f"numeric.{f}", num.get(f)) for f in ("value", "ci_low", "ci_high")]
    for i, arm in enumerate(num.get("arms") or []):
        for f in ("rate", "events", "total"):
            out.append((f"numeric.arms.{i}.{f}", (arm or {}).get(f)))
    for i, q in enumerate(num.get("quantities") or []):
        out.append((f"numeric.quantities.{i}.value", (q or {}).get("value")))
    paths = []
    for path, v in out:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        paths.append((path, float(v)))
    return paths


def text_with_refs(claim: dict) -> str:
    """The claim's own text, each number that is a payload value as a number reference.

    Numbers that are no payload value (a dose in a label, an age bound, a follow-up
    time) stay as written; R-7-11 accepts them because they are in the claim's text.
    ``numeric.value`` is not referenced when it is converted from the claim's source
    wording (``NP.value_converted``, D-112), since NP-1 would then ask for the wording beside it.
    """
    text = claim.get("text") or ""
    num = claim.get("numeric") if isinstance(claim.get("numeric"), dict) else {}
    paths = _payload_paths(claim)
    if num.get("source_expression") and NP.value_converted(claim):
        paths = [p for p in paths if p[0] != "numeric.value"]

    def repl(m: re.Match) -> str:
        try:
            v = float(m.group(0).replace(",", ""))
        except ValueError:
            return m.group(0)
        for path, pv in paths:
            if pv == v:
                return "{{num:%s:%s}}" % (claim["id"], path)
        return m.group(0)

    return _NUM_TOKEN.sub(repl, text)


def claim_text_block(claim: dict, slot: str, old_block: dict | None, ckg: Any, excluded: set) -> dict:
    block: dict = {"type": "claim", "text": text_with_refs(claim), "claim_ids": [claim["id"]]}
    if slot == "key_numbers" and claim.get("claim_type") == "key_number" and old_block:
        absolute = [a for a in old_block.get("absolute_claim_ids") or []
                    if a not in excluded and (ckg.get("claim", a) or {}).get("status", "active") == "active"
                    and ckg.get("claim", a) is not None]
        if absolute:
            block["absolute_claim_ids"] = absolute
        if old_block.get("absolute_unavailable"):
            block["absolute_unavailable"] = True
    return block


def block_problems(block: dict, slot: str, ckg: Any, excluded: set, article_type: str = "cq") -> list[str]:
    """Deterministic checks the gate runs on one block (empty when it passes)."""
    from harness.gate import checks as C  # the gate's per-claim MC-2 (D-65); imported late
    mini = DR.empty_body(article_type)
    mini["top"][slot] = [block]
    problems = [f"draft_schema: {e}" for e in DR.errors(mini)]
    for cid in block_claim_ids(block):
        c = ckg.get("claim", cid)
        if cid in excluded:
            problems.append(f"claim {cid} はゲートが外すよう指示した claim")
        elif c is None or c.get("status", "active") != "active":
            problems.append(f"claim {cid} が存在しないか有効でない")
    checks = [SC.check_unsourced_claims(mini, ckg), SC.check_direct_numbers(mini, ckg),
              SC.check_num_refs(mini, ckg), SC.check_number_presentation(mini, ckg)]
    if slot == "key_numbers":
        checks.append(SC.check_key_numbers(mini, ckg))
    for r in checks:
        if not r["passed"]:
            problems += [f"{r['id']}: {d}" for d in r["details"]]
    for cid in {c for c, _p in (ref for t in DR.block_texts(block) for ref in DR.num_refs(t))}:
        claim = ckg.get("claim", cid)
        if claim is not None:
            problems += [f"MC-2: {d}" for d in C.claim_number_check(claim, mini, ckg)[1]]
    return problems


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def _slot_targets(targets: Iterable[tuple[tuple, str | None]]) -> tuple[dict, dict]:
    """(slot -> targeted block indexes, slot -> kinds that opened the whole slot) of the top page."""
    specific: dict[str, set] = {}
    whole: dict[str, set] = {}
    for (page, slot, index), kind in targets:
        if page != "top":
            continue
        if isinstance(index, int):
            specific.setdefault(slot, set()).add(index)
        else:
            whole.setdefault(slot, set()).add(kind or ADVICE)
    return specific, whole


def _original_allowed(slot: str, index: int, specific: dict, whole: dict) -> bool:
    if index in specific.get(slot, set()):
        return False
    kinds = whole.get(slot, set())
    return all(k == ADVICE or k in ADD_ONLY_CHECKS for k in kinds)


def keep_required(before: dict, body: dict, ckg: Any, *, targets: Iterable[tuple[tuple, str | None]],
                  excluded: Iterable[str]) -> dict:
    """Put back the required top claims a repair lost; mutates ``body``; returns the record.

    ``before`` is the draft before this repair round, ``body`` after the
    replacements and the D-59 drops. ``targets`` are the ``((page, slot, index),
    kind)`` of this round's repairs and advice (``kind`` is the check ID of a
    repair, or ``"advice"``); ``index`` None opens the whole slot.
    """
    excluded = set(excluded)
    specific, whole = _slot_targets(targets)
    article_type = body.get("article_type") or before.get("article_type") or "cq"
    locations = _top_locations(before)
    before_top = DR.claim_ids_in(before, "top")
    on_after = set(DR.claim_ids_in(body, "top"))
    lost_all = [c for c in before_top if c not in on_after]
    lost = [c for c in lost_all if is_required_top(ckg.get("claim", c))]
    record: dict = {"lost_required": lost, "restored": [], "not_restored": [],
                    "excluded": [c for c in lost if c in excluded],
                    "lost_not_required": [c for c in lost_all if c not in lost]}
    inserted: list[tuple[dict, str, str, str, list[str]]] = []  # (block, slot, how, from, claim_ids)
    top = body.setdefault("top", {})
    for cid in lost:
        if cid in excluded:
            continue
        if cid in set(DR.claim_ids_in(body, "top")):
            continue  # an earlier restored block carries it too
        claim = ckg.get("claim", cid)
        locs = [(s, i, b) for s, i, b in locations.get(cid, []) if s in DR.TOP_SLOTS and s not in DR.MACHINE_SLOTS]
        if not locs:
            record["not_restored"].append({"claim_id": cid, "reason": "修復前の記事トップでの位置が本文のスロットにない"})
            continue
        if claim.get("claim_type") == "key_number":
            locs.sort(key=lambda loc: loc[0] != "key_numbers")
        candidates = []
        for slot, i, old in locs:
            if _original_allowed(slot, i, specific, whole):
                candidates.append(("original_block", slot, i, copy.deepcopy(old), old))
        slot, i, old = locs[0]
        candidates.append(("claim_text", slot, i, claim_text_block(claim, slot, old, ckg, excluded), old))
        reasons = []
        for how, slot, i, block, _old in candidates:
            problems = block_problems(block, slot, ckg, excluded, article_type)
            if problems:
                reasons.append(f"{how}: " + "；".join(problems[:3]))
                continue
            target = top.setdefault(slot, [])
            target.insert(min(i, len(target)), block)
            carried = [c for c in block_claim_ids(block) if c in lost]
            inserted.append((block, slot, how, f"top/{slot}[{i}]", carried))
            break
        else:
            record["not_restored"].append({"claim_id": cid, "reason": " / ".join(reasons)})
    for block, slot, how, origin, carried in inserted:
        index = next(k for k, b in enumerate(top.get(slot) or []) if b is block)
        record["restored"].append({"claim_ids": carried, "how": how, "from": origin, "to": f"top/{slot}[{index}]"})
    return record
