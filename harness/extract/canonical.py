"""S4 uses the canonical version of a record it would write again (D-120; COLLISION_DECISION §4 (2)).

A claim's ID is random, but S4's memo across generations keeps the raw
extraction with its IDs, so ``redo --from S4`` of a published job builds the
same claims (and snippets, whose ID comes from their source version and text)
again. Before this, phase B wrote them to the job's diff, and ``CKGView``
prefers the diff, so a job version that differed from the canonical record in a
derived field (the entities resolved, the cap's claim type, a locator) was what
the writer, the review and the gate saw, and the re-publication then found the
collision (D-116).

Now, for every claim and snippet S4 is about to write, the canonical CKG itself
(``services.ckg``, never the composite view) is read:

* no canonical record of that ID: the job version is written as before;
* a canonical record that is identical, or differs only in the derived fields
  of ``harness.ckg.derived`` (``DERIVED_FIELDS``; the one definition shared with
  ``harness/publish/republish.py``): the canonical record is used as it is and
  nothing is written to the diff. It is listed in S4's ``canonical_versions``
  (``fields`` empty when identical), and a canonical claim counts as a claim of
  the job (``claim_ids``);
* a canonical record that differs in any other field: the job version is
  written as before and listed in ``canonical_conflicts``; the re-publication
  will refuse it, so the orchestrator sees it at S4.

``retire_stale`` removes from the diff the claims and snippets of an earlier S4
generation that this run did not write (a canonical version, or a claim the
current post-processing discards): only S4 writes these two record types into a
job's diff, and ``redo`` does not clear the diff, so a stale job version would
otherwise stay visible through ``CKGView`` and stay a "job claim" for S7 / S8.
The files are moved, not deleted, to ``stages/S4/retired/<stamp>/``.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any, Iterable

from harness import util
from harness.ckg import derived
from harness.ckg.diff import read_manifest

S4_RECORD_TYPES = ("claim", "snippet")


def compare(canonical: Any, record: dict) -> tuple[str, list[str]]:
    """("new" | "canonical" | "conflict", differing fields) of a job record against the canonical CKG."""
    rt, rid = record.get("record_type"), record.get("id")
    old = canonical.get(rt, rid) if canonical is not None else None
    if old is None:
        return "new", []
    fields = derived.differing_fields(rt, old, record)
    if not fields:
        return "canonical", []
    if derived.derived_only(rt, old, record) is not None:
        return "canonical", fields
    return "conflict", fields


class CanonicalLedger:
    """What S4 did with records that exist in the canonical CKG (one entry per record)."""

    def __init__(self, canonical: Any):
        self.canonical = canonical
        self.versions: dict[tuple[str, str], list[str]] = {}
        self.conflicts: dict[tuple[str, str], list[str]] = {}

    def decide(self, record: dict) -> bool:
        """True when the job version is to be written to the diff."""
        status, fields = compare(self.canonical, record)
        key = (record["record_type"], record["id"])
        if status == "canonical":
            self.versions[key] = fields
            return False
        if status == "conflict":
            self.conflicts[key] = fields
        return True

    @staticmethod
    def _rows(d: dict) -> list[dict]:
        return [{"record_type": rt, "id": rid, "fields": list(f)} for (rt, rid), f in sorted(d.items())]

    def versions_list(self) -> list[dict]:
        return self._rows(self.versions)

    def conflicts_list(self) -> list[dict]:
        return self._rows(self.conflicts)


def retire_stale(workspace: Path | str, written: Iterable[tuple[str, str]], *, stamp: str,
                 record_types: tuple[str, ...] = S4_RECORD_TYPES) -> list[dict]:
    """Move the diff's records of ``record_types`` that are not in ``written`` out of the diff.

    Manifest ops and record files (also files without an op) are both handled;
    the manifest is rewritten atomically before the files are moved. Returns
    ``[{"record_type", "id"}]`` of what was moved.
    """
    workspace = Path(workspace)
    diff_dir = workspace / "ckg_diff"
    keep = set(written)
    dest = workspace / "stages" / "S4" / "retired" / re.sub(r"[^0-9A-Za-z]+", "", stamp)[:20]
    ops = list(read_manifest(diff_dir).get("ops", []))
    stale: set[tuple[str, str]] = {(o["record_type"], o["id"]) for o in ops
                                   if o.get("record_type") in record_types and (o["record_type"], o["id"]) not in keep}
    for rt in record_types:
        d = diff_dir / rt
        if d.is_dir():
            stale |= {(rt, p.stem) for p in d.glob("*.json") if (rt, p.stem) not in keep}
    if not stale:
        return []
    # The manifest first: a crash after it leaves files without an op, which the next run moves.
    kept_ops = [o for o in ops if (o.get("record_type"), o.get("id")) not in stale]
    if len(kept_ops) != len(ops):
        util.atomic_write_json(diff_dir / "manifest.json", {"ops": kept_ops})
    for rt, rid in sorted(stale):
        src = diff_dir / rt / f"{rid}.json"
        if src.exists():
            (dest / rt).mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest / rt / f"{rid}.json"))
    return [{"record_type": rt, "id": rid} for rt, rid in sorted(stale)]
