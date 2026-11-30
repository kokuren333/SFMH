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

    @property
    def ok(self) -> bool:
        return not self.rejected

    def counts(self) -> dict:
        return {"add": len(self.add), "update": len(self.update), "skip": len(self.skip),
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
                "excluded": sorted(self.excluded), "excluded_in_base": list(self.excluded_in_base),
                "rejected": list(self.rejected),
                "source_remap": [{k: r.get(k) for k in ("from_source_id", "to_source_id", "from_title", "to_title")}
                                 for r in self.remap.get("records") or []],
                "diff_dir": self.diff_dir}


def _differing(old: dict, new: dict) -> list[str]:
    return sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))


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
    the job's own diff is never modified).
    """
    diff_dir, work_dir = Path(diff_dir), Path(work_dir)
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
        plan.rejected.append(f"{where}: 不変のレコードが正本と食い違う（{', '.join(_differing(old, rec))}）")
    plan.excluded_in_base = sorted(c for c in plan.excluded if base.get("claim", c) is not None)
    for cid, claim in sorted(kept_claims.items()):
        hit = sorted(_claim_refs(claim) & excluded)
        if hit:
            plan.rejected.append(f"claim/{cid}: 統合しない claim {hit} を参照している")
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
