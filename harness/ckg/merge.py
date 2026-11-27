"""Merge-time checks and the atomic merge protocol (R-2-4, R-5-1, R-6-3, R-6-21, R-16-3).

Protocol (all files under `data/ckg/`):
  1. checks over (canonical records + diff); any violation -> MergeRejected, nothing written
  2. staging: final records -> `staging/<mrg_id>/<rt>/<id>.json`;
     records being overwritten -> `generations/<mrg_id>/<rt>/<id>.json`
  3. journal `merges/<mrg_id>.json` with state "intent"
  4. rename staging files into `records/` (os.replace, one by one)
  5. index update, journal state "committed", staging removed
A crash after (3) is rolled forward by `recover()`; a crash before (3) leaves
only staging/generations debris, which `recover()` deletes.
"""

from __future__ import annotations

import copy
import os
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from harness import util
from harness.ckg.diff import read_manifest, resolve_now, union_aliases
from harness.ckg.schema import RECORD_TYPES, record_errors
from harness.errors import MergeRejected, PermanentError

if TYPE_CHECKING:  # pragma: no cover
    from harness.ckg.store import CKGStore

TextLookup = Callable[[str], "str | None"]

JAPAN_BASIS_TYPES = ("regulatory_jp", "dosage", "insurance")
# Claim fields that may change in place; any other change needs a new claim (supersede).
CLAIM_MUTABLE = frozenset({"status", "superseded_by", "review_state"})
IMMUTABLE_TYPES = ("snippet",)
UPDATABLE_TYPES = ("source", "source_version", "entity", "claim", "article", "revision",
                   "unreached_source", "draft")


class _SimulatedCrash(BaseException):
    """Test hook: raised mid-rename to mimic a process dying (never caught in production code)."""


@dataclass
class MergeResult:
    merge_id: str
    at: str
    added: list[list[str]] = field(default_factory=list)      # [[record_type, id], ...]
    updated: list[list[str]] = field(default_factory=list)
    unchanged: list[list[str]] = field(default_factory=list)  # identical re-adds / no-op updates
    already_merged: bool = False

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("already_merged")
        return d

    @classmethod
    def from_journal(cls, journal: dict, already_merged: bool = True) -> "MergeResult":
        return cls(merge_id=journal["merge_id"], at=journal["at"],
                   added=[[o["record_type"], o["id"]] for o in journal["ops"] if o["op"] == "add"],
                   updated=[[o["record_type"], o["id"]] for o in journal["ops"] if o["op"] == "update"],
                   unchanged=journal.get("unchanged", []), already_merged=already_merged)


# ---------------------------------------------------------------------------
# Diff loading
# ---------------------------------------------------------------------------

def diff_hash(diff_dir: Path | str) -> str:
    """Content hash of a diff (manifest ops + records), used for the default merge_id."""
    diff_dir = Path(diff_dir)
    parts = []
    for op in read_manifest(diff_dir).get("ops", []):
        path = diff_dir / str(op.get("record_type")) / f"{op.get('id')}.json"
        parts.append([op, util.read_json(path) if path.exists() else None])
    return util.sha256_json(parts)


def load_diff(diff_dir: Path) -> tuple[list[tuple[dict, dict | None]], list[str]]:
    violations: list[str] = []
    entries: list[tuple[dict, dict | None]] = []
    manifest_path = diff_dir / "manifest.json"
    if not manifest_path.exists():
        return [], [f"diff: {manifest_path} not found"]
    listed = set()
    for op in read_manifest(diff_dir).get("ops", []):
        rt, rid = op.get("record_type"), op.get("id")
        if rt not in RECORD_TYPES or not isinstance(rid, str):
            violations.append(f"diff: bad manifest op {op!r}")
            continue
        if (rt, rid) in listed:
            violations.append(f"diff: duplicate op for {rt}/{rid}")
            continue
        listed.add((rt, rid))
        path = diff_dir / rt / f"{rid}.json"
        entries.append((op, util.read_json(path) if path.exists() else None))
    for rt in RECORD_TYPES:
        for path in sorted((diff_dir / rt).glob("*.json")) if (diff_dir / rt).is_dir() else []:
            if (rt, path.stem) not in listed:
                violations.append(f"diff: {rt}/{path.stem} is not listed in manifest.json")
    return entries, violations


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------

def _strip(rec: dict, keys) -> dict:
    return {k: v for k, v in rec.items() if k not in keys}


class Composite:
    """Canonical records overlaid with the diff, loaded lazily (cached per merge)."""

    def __init__(self, store_get: Callable[[str, str], "dict | None"]):
        self._get = store_get
        self._cache: dict[tuple[str, str], dict | None] = {}
        self.overlay: dict[tuple[str, str], dict] = {}

    def canonical(self, rt: str, rid: str) -> dict | None:
        key = (rt, rid)
        if key not in self._cache:
            self._cache[key] = self._get(rt, rid)
        return self._cache[key]

    def get(self, rt: str, rid: str) -> dict | None:
        return self.overlay.get((rt, rid)) or self.canonical(rt, rid)

    def has(self, rt: str, rid: str) -> bool:
        return self.get(rt, rid) is not None


def plan_merge(store_get: Callable[[str, str], "dict | None"], entries: list[tuple[dict, dict | None]],
               text_lookup: TextLookup, *,
               load_all: Callable[[], dict[str, dict[str, dict]]] | None = None
               ) -> tuple[list[dict], list[list[str]], list[str]]:
    """Validate a diff against the canonical CKG.

    The diff records are checked against the composite (canonical + diff).
    Canonical records are only re-checked when the diff could invalidate them:
    merges never delete, and snippets / claim contents / source_version
    contents are immutable, so the only such case is an updated `source`
    (e.g. its tier becoming X) - then every record is re-checked (`load_all`).

    Returns (changes, unchanged, violations); `changes` items are
    {op, record_type, id, record (final), old (canonical or None)}.
    """
    violations: list[str] = []
    changes: list[dict] = []
    unchanged: list[list[str]] = []
    comp = Composite(store_get)

    for op, rec in entries:
        kind, rt, rid = op.get("op"), op["record_type"], op["id"]
        where = f"{rt}/{rid}"
        if kind not in ("add", "update"):
            violations.append(f"{where}: unknown op {kind!r}")
            continue
        if rec is None:
            violations.append(f"{where}: record file missing from diff")
            continue
        if rec.get("id") != rid or rec.get("record_type") != rt:
            violations.append(f"{where}: record id/record_type does not match manifest")
            continue
        old = comp.canonical(rt, rid)
        final = rec
        if kind == "add":
            if old is not None:
                if old == rec:
                    unchanged.append([rt, rid])
                else:
                    violations.append(f"{where}: add of an existing record with different content "
                                      f"(use update / supersede)")
                continue
        else:
            if old is None:
                violations.append(f"{where}: update of a record not in the CKG")
                continue
            if rt in IMMUTABLE_TYPES:
                violations.append(f"{where}: {rt} records are immutable (update not allowed)")
                continue
            if rt == "source_version" and _strip(old, {"freshness"}) != _strip(rec, {"freshness"}):
                violations.append(f"{where}: only 'freshness' of a source_version may be updated")
                continue
            if rt == "claim":
                changed = {k for k in set(old) | set(rec) if old.get(k) != rec.get(k)}
                bad = sorted(changed - CLAIM_MUTABLE)
                if bad:
                    violations.append(f"{where}: claim content cannot be changed in place ({', '.join(bad)}); "
                                      f"add a new claim and mark this one superseded")
                    continue
                if old.get("status") != "active" and rec.get("status") == "active":
                    violations.append(f"{where}: a {old.get('status')} claim cannot become active again")
                    continue
            if rt == "entity":
                final = copy.deepcopy(rec)
                final["aliases"] = union_aliases(old.get("aliases", []), rec.get("aliases", []))
                cands = list(old.get("same_as_candidates", []))
                cands += [c for c in rec.get("same_as_candidates", []) if c not in cands]
                if cands or "same_as_candidates" in old or "same_as_candidates" in rec:
                    final["same_as_candidates"] = cands
            if final == old:
                unchanged.append([rt, rid])
                continue
        comp.overlay[(rt, rid)] = final
        changes.append({"op": kind, "record_type": rt, "id": rid, "record": final, "old": old})

    if violations:  # structural problems: do not run the semantic checks on a broken diff
        return changes, unchanged, violations

    targets: dict[str, dict[str, dict]] = {rt: {} for rt in RECORD_TYPES}
    full = load_all is not None and any(c["record_type"] == "source" and c["op"] == "update" for c in changes)
    if full:
        for rt, recs in load_all().items():
            targets[rt].update(recs)
    for (rt, rid), rec in comp.overlay.items():
        targets[rt][rid] = rec
    violations += check_records(targets, comp)
    if not violations:
        new_snippets = [c["record"] for c in changes if c["record_type"] == "snippet"]
        violations += snippet_violations(new_snippets, text_lookup)
    return changes, unchanged, violations


def check_records(targets: dict[str, dict[str, dict]], comp: Composite) -> list[str]:
    """Schema, reference, tier and Japan-tag checks for `targets`, resolving through `comp`."""
    violations = []
    for rt in RECORD_TYPES:
        for rid, rec in targets[rt].items():
            errs = record_errors(rec, rt)
            if rec.get("id") != rid:
                errs.append("/id: does not match file name")
            violations += [f"{rt}/{rid}: schema {e}" for e in errs]
    if violations:
        return violations
    return (reference_violations(targets, comp) + tier_violations(targets, comp)
            + japan_violations(targets, comp))


def reference_violations(t: dict[str, dict[str, dict]], comp: Composite) -> list[str]:
    out: list[str] = []

    def need(where: str, rt: str, rid, what: str) -> None:
        if rid is not None and not comp.has(rt, rid):
            out.append(f"{where}: {what} {rid} not found ({rt})")

    for rid, sv in t["source_version"].items():
        need(f"source_version/{rid}", "source", sv.get("source_id"), "source_id")
        need(f"source_version/{rid}", "source_version", (sv.get("freshness") or {}).get("successor_id"),
             "freshness.successor_id")
    for rid, snp in t["snippet"].items():
        need(f"snippet/{rid}", "source_version", snp.get("source_version_id"), "source_version_id")
    for rid, ent in t["entity"].items():
        for e in ent.get("same_as_candidates", []):
            need(f"entity/{rid}", "entity", e, "same_as_candidates")
    for rid, clm in t["claim"].items():
        w = f"claim/{rid}"
        for s in clm.get("evidence", []):
            need(w, "snippet", s, "evidence")
        for e in clm.get("entities", []):
            need(w, "entity", e["entity_id"], "entity")
        for b in (clm.get("japan_applicability") or {}).get("basis_claim_ids", []):
            need(w, "claim", b, "japan_applicability.basis_claim_ids")
        rec = clm.get("recommendation") or {}
        need(w, "entity", rec.get("target_entity_id"), "recommendation.target_entity_id")
        need(w, "entity", rec.get("intervention_entity_id"), "recommendation.intervention_entity_id")
        need(w, "claim", clm.get("superseded_by"), "superseded_by")
        for r in clm.get("relations", []):
            need(w, "claim", r["claim_id"], f"relations({r['type']})")
    for rid, art in t["article"].items():
        w = f"article/{rid}"
        for e in art.get("entities", []):
            need(w, "entity", e["entity_id"], "entity")
        for u in art.get("claim_usage", []):
            need(w, "claim", u["claim_id"], "claim_usage")
        for ci in art.get("citations", []):
            need(w, "source_version", ci["source_version_id"], "citation")
        for sv in art.get("pinned_source_versions", []):
            need(w, "source_version", sv, "pinned_source_versions")
        need(w, "revision", art.get("latest_revision"), "latest_revision")
    for rid, rev in t["revision"].items():
        need(f"revision/{rid}", "article", rev.get("article_id"), "article_id")
        for cl in rev.get("changed_claim_ids", []):
            need(f"revision/{rid}", "claim", cl, "changed_claim_ids")
    for rid, unr in t["unreached_source"].items():
        need(f"unreached_source/{rid}", "source", unr.get("source_id"), "source_id")
        for a in unr.get("article_ids", []):
            need(f"unreached_source/{rid}", "article", a, "article_ids")
    for rid, dr in t["draft"].items():
        need(f"draft/{rid}", "article", dr.get("article_id"), "article_id")
    return out


def _evidence_sources(comp: Composite, claim: dict):
    for snp_id in claim.get("evidence", []):
        snp = comp.get("snippet", snp_id)
        sv = comp.get("source_version", snp["source_version_id"]) if snp else None
        src = comp.get("source", sv["source_id"]) if sv else None
        if src:
            yield snp_id, src


def tier_violations(t: dict, comp: Composite) -> list[str]:
    """R-6-3: a claim may not rest on a tier X source."""
    out = []
    for rid, clm in t["claim"].items():
        for snp_id, src in _evidence_sources(comp, clm):
            if src.get("tier") == "X":
                out.append(f"claim/{rid}: evidence {snp_id} comes from tier X source {src['id']}")
    return out


def japan_violations(t: dict, comp: Composite) -> list[str]:
    """R-6-21: a Japan applicability other than 'unverified' needs regulatory_jp/dosage/insurance basis."""
    out = []
    for rid, clm in t["claim"].items():
        ja = clm.get("japan_applicability")
        if not ja or ja.get("value") == "unverified":
            continue
        basis = ja.get("basis_claim_ids") or []
        if not basis:
            out.append(f"claim/{rid}: japan_applicability {ja.get('value')} without basis_claim_ids")
        for b in basis:
            target = comp.get("claim", b)
            if target is not None and target.get("claim_type") not in JAPAN_BASIS_TYPES:
                out.append(f"claim/{rid}: japan_applicability basis {b} is {target.get('claim_type')}, "
                           f"not one of {'/'.join(JAPAN_BASIS_TYPES)}")
    return out


def snippet_violations(snippets: list[dict], text_lookup: TextLookup) -> list[str]:
    """R-5-1 / MC-3: snippet text must occur in the cached source text."""
    out = []
    texts: dict[str, str | None] = {}
    for snp in snippets:
        sv = snp["source_version_id"]
        if sv not in texts:
            texts[sv] = text_lookup(sv)
        text = texts[sv]
        if text is None:
            out.append(f"snippet/{snp['id']}: no cached text for {sv}; snippet cannot be verified")
        elif not util.snippet_exists(snp["text"], text):
            out.append(f"snippet/{snp['id']}: text not found in {sv} ({snp['locator']})")
    return out


# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------

def merge(store: "CKGStore", diff_dir: Path | str, text_lookup: TextLookup, *,
          merge_id: str | None = None, now=None) -> MergeResult:
    diff_dir = Path(diff_dir)
    store.recover()
    dh = diff_hash(diff_dir)
    merge_id = merge_id or util.new_id("merge", dh)
    if not util.is_valid_id(merge_id, "merge"):
        raise ValueError(f"invalid merge_id {merge_id!r}")

    journal = store._read_journal(merge_id)
    if journal is not None:
        if journal["state"] == "committed":
            if journal.get("diff_hash") != dh:
                raise PermanentError(f"merge {merge_id} was already used for a different diff")
            return MergeResult.from_journal(journal)
        raise PermanentError(f"merge {merge_id} is in state {journal['state']}; use a new merge_id")

    entries, violations = load_diff(diff_dir)
    changes, unchanged, more = ([], [], []) if violations else \
        plan_merge(store.get, entries, text_lookup, load_all=store._load_all)
    violations += more
    if violations:
        exc = MergeRejected(f"merge rejected with {len(violations)} violation(s): " + "; ".join(violations[:3]))
        exc.violations = violations
        raise exc

    at = resolve_now(now if now is not None else store.now)
    staging = store.root / "staging" / merge_id
    gen = store.root / "generations" / merge_id
    if staging.exists():
        shutil.rmtree(staging)
    for ch in changes:
        util.atomic_write_json(staging / ch["record_type"] / f"{ch['id']}.json", ch["record"])
        if ch["old"] is not None:
            src = store._record_path(ch["record_type"], ch["id"])
            util.atomic_write_bytes(gen / ch["record_type"] / f"{ch['id']}.json", src.read_bytes())

    journal = {
        "merge_id": merge_id, "seq": store._next_seq(), "state": "intent", "at": at,
        "diff_hash": dh, "diff_dir": str(diff_dir),
        "ops": [{"op": ch["op"], "record_type": ch["record_type"], "id": ch["id"],
                 "generation": ch["old"] is not None} for ch in changes],
        "unchanged": unchanged,
    }
    store._write_journal(journal)
    apply_journal(store, journal)
    return MergeResult.from_journal(journal, already_merged=False)


def apply_journal(store: "CKGStore", journal: dict) -> None:
    """Roll an "intent" journal forward. Idempotent (safe to re-run after a crash)."""
    mid = journal["merge_id"]
    staging = store.root / "staging" / mid
    for n, op in enumerate(journal["ops"]):
        if store._crash_after_renames is not None and n >= store._crash_after_renames:
            raise _SimulatedCrash(f"simulated crash after {n} renames")
        src = staging / op["record_type"] / f"{op['id']}.json"
        if src.exists():
            dst = store._record_path(op["record_type"], op["id"])
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, dst)
    store.index.update([(op["record_type"], op["id"], store.get_file(op["record_type"], op["id"]))
                        for op in journal["ops"]], store.get_file)
    journal["state"] = "committed"
    store._write_journal(journal)
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)


def rollback(store: "CKGStore", merge_id: str, *, now=None) -> None:
    store.recover()
    journal = store._read_journal(merge_id)
    if journal is None or journal["state"] != "committed":
        raise PermanentError(f"merge {merge_id} is not a committed merge")
    later = [j for j in store.journals() if j["state"] == "committed" and j["seq"] > journal["seq"]]
    if later:
        raise PermanentError(f"merge {merge_id} is not the latest; roll back "
                             f"{', '.join(j['merge_id'] for j in sorted(later, key=lambda j: -j['seq']))} first")
    journal["state"] = "rolling_back"
    journal["rollback_at"] = resolve_now(now if now is not None else store.now)
    store._write_journal(journal)
    apply_rollback(store, journal)


def apply_rollback(store: "CKGStore", journal: dict) -> None:
    """Undo a merge from its journal and generations. Idempotent."""
    gen = store.root / "generations" / journal["merge_id"]
    for op in journal["ops"]:
        dst = store._record_path(op["record_type"], op["id"])
        if op["op"] == "add":
            if dst.exists():
                dst.unlink()
        else:
            util.atomic_write_bytes(dst, (gen / op["record_type"] / f"{op['id']}.json").read_bytes())
    store.index.update([(op["record_type"], op["id"], store.get_file(op["record_type"], op["id"]))
                        for op in journal["ops"]], store.get_file)
    journal["state"] = "rolled_back"
    store._write_journal(journal)
