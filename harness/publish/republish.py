"""Re-publication with new research: lay a job's CKG diff onto the canonical CKG (D-109).

THINFIX_DECISION §2 (b). A job that re-researched an already published article
(``redo`` from S2/S3/S4) holds new sources, versions, snippets, claims and
entities in its CKG diff, but every record is written as ``add``; the regular
S11 merge refuses an ``add`` of an existing record with other content and
cannot publish the job. This module plans the research part of such a diff
against the canonical CKG (or a composite view) so that a caller can merge it
together with its own article / draft / revision records:

* ``source``, ``source_version``, ``snippet``, ``claim``, ``entity`` and
  ``unreached_source`` records absent from the base are added;
* records identical to the base are skipped;
* an entity that differs only in its aliases / same-as candidates is updated
  with the union (the merge's own rule for entity updates); other entity
  differences are refused;
* a claim or snippet that has the ID of a canonical record and differs from
  it only in the fields a re-derivation of the same extraction may change
  (``harness.ckg.derived.DERIVED_FIELDS``: a claim's entities, claim_type and
  the entity IDs of its recommendation; a snippet's locator) uses the
  canonical version (D-116; COLLISION_DECISION §2): it is listed in
  ``canonical`` and not merged, so the composite and the merge show the
  canonical record unchanged. Only a record of the canonical CKG itself
  counts, not one another job of the same run adds;
* any other record that differs from the base (claims, snippets and source
  versions are immutable in the CKG, ``merge.py``; a source change would
  re-tier other articles) refuses the whole plan: that is a problem of the job,
  not something to re-publish;
* duplicate sources are first re-pointed to the canonical ones with the D-66
  remap (``source_identity.plan`` / ``write_mapped_diff``), unchanged;
* claims named in ``exclude_claims`` are not merged; a merged claim that refers
  to an excluded one refuses the plan; a name found in no job's diff is
  reported by ``unknown_exclusions`` (the caller refuses).

``article``, ``draft`` and ``revision`` records of the job diff are left to the
caller (they are updated / added as a new version, never taken as they are).
Nothing here writes to the canonical CKG; the caller merges under the publish
lock with ``CKGStore.merge`` (which re-runs every merge check).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path

from harness.ckg import derived
from harness.ckg.diff import DiffWriter, iter_diff, union_aliases
from harness.errors import PermanentError

from . import source_identity

RESEARCH_TYPES = ("source", "source_version", "snippet", "entity", "claim", "unreached_source")
CALLER_TYPES = ("article", "draft", "revision")
ENTITY_MERGED_FIELDS = ("aliases", "same_as_candidates")


@dataclass
class ResearchPlan:
    job_id: str
    add: list[list[str]] = field(default_factory=list)       # [record_type, id]
    update: list[list[str]] = field(default_factory=list)
    skip: list[list[str]] = field(default_factory=list)      # identical to the base
    excluded: list[str] = field(default_factory=list)        # claim IDs not merged
    rejected: list[str] = field(default_factory=list)        # reasons; any -> nothing is merged
    remap: dict = field(default_factory=dict)                # D-66 RemapPlan.to_dict()
    mapping: dict[str, str] = field(default_factory=dict)    # D-66 old ID -> canonical ID
    diff_dir: str = ""                                       # the (remapped) diff that was planned
    records: dict[tuple[str, str], dict] = field(default_factory=dict, repr=False)  # final add/update records
    own: list[list[str]] = field(default_factory=list)       # every research key of the job (minus excluded)
    excluded_in_base: list[str] = field(default_factory=list)  # excluded, but already in the base (not removable)
    # D-116: same ID as a canonical record, differing only in derived fields -> the canonical version is used
    canonical: list[dict] = field(default_factory=list)      # {"record_type", "id", "fields"}
    # entities the plan adds that no claim of the job refers to (claims as the composite shows them),
    # and the part of those the job's own version of a ``canonical`` claim referred to
    unreferenced_entities: list[str] = field(default_factory=list)
    unreferenced_by_canonical: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.rejected

    def counts(self) -> dict:
        return {"add": len(self.add), "update": len(self.update), "skip": len(self.skip),
                "canonical": len(self.canonical),
                "excluded": len(self.excluded), "rejected": len(self.rejected),
                "remapped_sources": len(self.remap.get("records") or [])}

    def to_dict(self) -> dict:
        def by_type(keys):
            out: dict[str, list[str]] = {}
            for rt, rid in keys:
                out.setdefault(rt, []).append(rid)
            return {rt: sorted(ids) for rt, ids in sorted(out.items())}
        return {"job_id": self.job_id, "counts": self.counts(), "add": by_type(self.add),
                "update": by_type(self.update), "skip": by_type(self.skip),
                "canonical": sorted(({"record_type": c["record_type"], "id": c["id"], "fields": list(c["fields"])}
                                     for c in self.canonical), key=lambda c: (c["record_type"], c["id"])),
                "unreferenced_entities": list(self.unreferenced_entities),
                "unreferenced_by_canonical": list(self.unreferenced_by_canonical),
                "excluded": sorted(self.excluded), "excluded_in_base": list(self.excluded_in_base),
                "rejected": list(self.rejected),
                "source_remap": [{k: r.get(k) for k in ("from_source_id", "to_source_id", "from_title", "to_title")}
                                 for r in self.remap.get("records") or []],
                "diff_dir": self.diff_dir}


def _differing(old: dict, new: dict) -> list[str]:
    return sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))


def _entity_refs(claim: dict) -> set[str]:
    ids = {e.get("entity_id") for e in claim.get("entities") or []}
    rec = claim.get("recommendation") or {}
    if isinstance(rec, dict):
        ids |= {rec.get("target_entity_id"), rec.get("intervention_entity_id")}
    return {i for i in ids if i}


def _claim_refs(claim: dict) -> set[str]:
    refs = {r.get("claim_id") for r in claim.get("relations") or []}
    refs |= set((claim.get("japan_applicability") or {}).get("basis_claim_ids") or [])
    refs.add(claim.get("superseded_by"))
    return {r for r in refs if r}


def plan_research(job_id: str, diff_dir: Path | str, base, work_dir: Path | str, *,
                  exclude_claims=()) -> ResearchPlan:
    """Plan the research records of ``diff_dir`` against ``base`` (a CKGStore or CKGView; read only).

    ``work_dir`` receives the D-66 remapped copy of the diff when a remap is
    needed, as ``<work_dir>/<job_id>/ckg_diff`` (a ``DiffWriter`` job folder;
    the job's own diff is never modified). The canonical CKG is ``base.store``
    for a view, ``base`` itself otherwise.
    """
    diff_dir, work_dir = Path(diff_dir), Path(work_dir)
    canonical_store = getattr(base, "store", base)
    plan = ResearchPlan(job_id=job_id)
    remap = source_identity.plan(diff_dir, base)
    plan.remap, plan.mapping = remap.to_dict(), dict(remap.mapping)
    source = diff_dir
    if remap.mapping or remap.drop:
        try:
            source = source_identity.write_mapped_diff(diff_dir, work_dir / job_id / "ckg_diff", remap)
        except PermanentError as exc:  # D-66's own refusals (unchanged): nothing to merge
            plan.rejected.append(f"出典の付け替え（D-66）が拒否した: {exc}")
            return plan
    plan.diff_dir = str(source)
    excluded = set(exclude_claims)
    kept_claims: dict[str, dict] = {}
    for op, rec in iter_diff(source):
        rt, rid, kind = op.get("record_type"), op.get("id"), op.get("op")
        where = f"{rt}/{rid}"
        if rt in CALLER_TYPES:
            continue
        if rt not in RESEARCH_TYPES:
            plan.rejected.append(f"{where}: 載せ直しで扱わないレコードの種類")
            continue
        if rec is None or rec.get("id") != rid or rec.get("record_type") != rt:
            plan.rejected.append(f"{where}: 差分のレコードが無いか、id・record_type が manifest と違う")
            continue
        if kind not in ("add", "update"):
            plan.rejected.append(f"{where}: 不明な op {kind!r}")
            continue
        if rt == "claim":
            if rid in excluded:
                plan.excluded.append(rid)
                continue
            kept_claims[rid] = rec
        plan.own.append([rt, rid])
        old = base.get(rt, rid)
        if old is None:
            if kind == "update":
                plan.rejected.append(f"{where}: 正本に無いレコードの update")
                continue
            plan.add.append([rt, rid])
            plan.records[(rt, rid)] = rec
            continue
        if rt == "entity":
            other = [k for k in _differing(old, rec) if k not in ENTITY_MERGED_FIELDS]
            if other:
                plan.rejected.append(f"{where}: 実体が正本と別名以外でも違う（{', '.join(other)}）")
                continue
            final = copy.deepcopy(old)
            final["aliases"] = union_aliases(old.get("aliases", []), rec.get("aliases", []))
            cands = list(old.get("same_as_candidates", []))
            cands += [c for c in rec.get("same_as_candidates", []) if c not in cands]
            if cands or "same_as_candidates" in old or "same_as_candidates" in rec:
                final["same_as_candidates"] = cands
            if final == old:
                plan.skip.append([rt, rid])
            else:
                plan.update.append([rt, rid])
                plan.records[(rt, rid)] = final
            continue
        if old == rec:
            plan.skip.append([rt, rid])
            continue
        fields = derived.derived_only(rt, old, rec)
        if fields is not None:
            if canonical_store.get(rt, rid) == old:  # D-116: the canonical version is the correct one
                plan.canonical.append({"record_type": rt, "id": rid, "fields": fields})
                continue
            plan.rejected.append(f"{where}: 導出の欄（{', '.join(fields)}）だけが違うが、相手が正本のレコードでなく"
                                 "同じ実行の他のジョブの差分にある")
            continue
        plan.rejected.append(f"{where}: 不変のレコードが正本と食い違う（{', '.join(_differing(old, rec))}）")
    plan.excluded_in_base = sorted(c for c in plan.excluded if base.get("claim", c) is not None)
    for cid, claim in sorted(kept_claims.items()):
        hit = sorted(_claim_refs(claim) & excluded)
        if hit:
            plan.rejected.append(f"claim/{cid}: 統合しない claim {hit} を参照している")
    added_entities = {rid for rt, rid in plan.add if rt == "entity"}
    if added_entities:
        canonical_claims = {c["id"] for c in plan.canonical if c["record_type"] == "claim"}
        referenced: set[str] = set()
        for cid, claim in kept_claims.items():
            shown = base.get("claim", cid) if cid in canonical_claims else claim
            referenced |= _entity_refs(shown or {})
        by_job_version = set().union(*(_entity_refs(kept_claims[c]) for c in canonical_claims if c in kept_claims))
        plan.unreferenced_entities = sorted(added_entities - referenced)
        plan.unreferenced_by_canonical = sorted((added_entities & by_job_version) - referenced)
    return plan


def unknown_exclusions(plans, exclude_claims) -> list[str]:
    """Excluded claim IDs found in none of the plans' diffs (a typo must not pass silently)."""
    found = {c for p in plans for c in p.excluded}
    return sorted(set(exclude_claims) - found)


def write_research(plan: ResearchPlan, writer: DiffWriter, base) -> None:
    """Write the plan's add / update records into ``writer`` (``base``: what the merge will compare with)."""
    for rt, rid in plan.add + plan.update:
        rec = plan.records[(rt, rid)]
        (writer.update if base.get(rt, rid) is not None else writer.add)(rec)


def write_own(plan: ResearchPlan, writer: DiffWriter, view, base) -> int:
    """Write every research record of the job (as ``view`` shows it) into ``writer``.

    Used for a gate scratch workspace: S8's machine checks read the job's own
    claims from the workspace diff (``s8_review.job_claims``). Returns the count.
    """
    n = 0
    for rt, rid in plan.own:
        rec = view.get(rt, rid)
        if rec is None:
            continue
        (writer.update if base.get(rt, rid) is not None else writer.add)(rec)
        n += 1
    return n
