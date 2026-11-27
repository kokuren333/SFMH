"""Canonical CKG store: `data/ckg/` (docs/M1_CONTRACTS.md §2, §4).

Records are one JSON file each under `records/<record_type>/<id>.json` and are
only ever written by `merge()` / `rollback()` / `recover()`. Callers must hold
the publish lock (WP-M1-10) around `merge()` and `rollback()`; in addition the
store takes its own OS file lock (`ckg.lock`) for merge/rollback/recover, so a
reader opening the store mid-merge never "recovers" an operation in flight.
The OS drops that lock when the holder dies, so it can never go stale.
"""

from __future__ import annotations

import contextlib

import os
import shutil
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from harness import util
from harness.ckg import merge as _merge
from harness.ckg.diff import iter_diff, union_aliases
from harness.ckg.index import APPLY_ORDER, CKGIndex, rows_for
from harness.ckg.schema import RECORD_TYPES
from harness.errors import TransientError

try:  # Windows
    import msvcrt

    def _try_lock(fd: int) -> bool:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
except ImportError:  # POSIX
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


class CKGStore:
    def __init__(self, root: Path | str, *, now: Any = None, recover: bool = True):
        self.root = Path(root)
        self.now = now
        self.index = CKGIndex(self.root / "index.sqlite")
        self._crash_after_renames: int | None = None  # test hook (see merge._SimulatedCrash)
        self._lock_fd: int | None = None
        self._lock_depth = 0
        if recover:
            self.recover(blocking=False)

    # -- lock ---------------------------------------------------------------
    @contextmanager
    def lock(self, *, blocking: bool = True, timeout: float = 600.0):
        """Exclusive CKG write lock (re-entrant within this instance). Yields False if not acquired."""
        if self._lock_fd is not None:
            self._lock_depth += 1
            try:
                yield True
            finally:
                self._lock_depth -= 1
            return
        self.root.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.root / "ckg.lock"), os.O_RDWR | os.O_CREAT, 0o644)
        deadline = time.monotonic() + timeout
        acquired = _try_lock(fd)
        while not acquired and blocking:
            if time.monotonic() > deadline:
                os.close(fd)
                raise TransientError(f"CKG lock {self.root / 'ckg.lock'} busy for {timeout}s")
            time.sleep(0.05)
            acquired = _try_lock(fd)
        if not acquired:
            os.close(fd)
            yield False
            return
        self._lock_fd = fd
        try:
            yield True
        finally:
            self._lock_fd = None
            try:
                _unlock(fd)
            finally:
                os.close(fd)

    # -- paths / journals ---------------------------------------------------
    def _record_path(self, record_type: str, rid: str) -> Path:
        if record_type not in RECORD_TYPES:
            raise ValueError(f"unknown record_type {record_type!r}")
        return self.root / "records" / record_type / f"{rid}.json"

    def _journal_path(self, merge_id: str) -> Path:
        return self.root / "merges" / f"{merge_id}.json"

    def _read_journal(self, merge_id: str) -> dict | None:
        path = self._journal_path(merge_id)
        return util.read_json(path) if path.exists() else None

    def _write_journal(self, journal: dict) -> None:
        util.atomic_write_json(self._journal_path(journal["merge_id"]), journal)

    def journals(self) -> list[dict]:
        """All merge records, oldest first."""
        d = self.root / "merges"
        items = [util.read_json(p) for p in d.glob("mrg_*.json")] if d.is_dir() else []
        return sorted(items, key=lambda j: j["seq"])

    def _next_seq(self) -> int:
        return max((j["seq"] for j in self.journals()), default=0) + 1

    # -- reads --------------------------------------------------------------
    def get(self, record_type: str, rid: str) -> dict | None:
        """Read through the SQLite read replica (D-51); fall back to the canonical file."""
        try:
            cached = self.index.cached_record(rid)
        except Exception:
            cached = None
        if cached is not None and cached.get("record_type") == record_type:
            return cached
        return self.get_file(record_type, rid)

    @contextlib.contextmanager
    def reading(self):
        """Bulk-read scope: serve `get` from the SQLite read replica (D-51).

        Used by full rebuilds and benchmarks; outside this scope `get` reads the
        canonical JSON files, so no SQLite handle stays open (Windows file locks).
        """
        opened = self.index._ro is None and self.index.open_reader()
        try:
            yield self
        finally:
            if opened:
                self.index.close_reader()

    def get_file(self, record_type: str, rid: str) -> dict | None:
        """Canonical read from the JSON record file (used by index maintenance)."""
        path = self._record_path(record_type, rid)
        return util.read_json(path) if path.exists() else None

    def exists(self, record_type: str, rid: str) -> bool:
        return self._record_path(record_type, rid).exists()

    def iter(self, record_type: str) -> Iterator[dict]:
        """Records of one type, ordered by id."""
        d = self.root / "records" / record_type
        if record_type not in RECORD_TYPES:
            raise ValueError(f"unknown record_type {record_type!r}")
        if d.is_dir():
            for path in sorted(d.glob("*.json")):
                yield util.read_json(path)

    def _load_all(self) -> dict[str, dict[str, dict]]:
        return {rt: {r["id"]: r for r in self.iter(rt)} for rt in RECORD_TYPES}

    def claims_for_source_version(self, sv_id: str, *, active_only: bool = False) -> list[str]:
        return self.index.claims_for_sv(sv_id, active_only)

    def articles_for_claim(self, claim_id: str) -> list[str]:
        return self.index.articles_for_claim(claim_id)

    def articles_for_source_version(self, sv_id: str) -> list[str]:
        """Articles citing/pinning the source version or using a claim based on it (R-5-6)."""
        return self.index.articles_for_sv(sv_id)

    def articles_for_source(self, source_id: str) -> list[str]:
        return self.index.articles_for_source(source_id)

    def articles_for_entity(self, entity_id: str) -> list[str]:
        return self.index.articles_for_entity(entity_id)

    def entities_by_alias(self, text: str) -> list[str]:
        """Entity ids whose name or alias matches `text` after normalize_for_search (R-5-5)."""
        norm = util.normalize_for_search(text)
        return self.index.entities_by_norm(norm) if norm else []

    def find_entity(self, name: str, aliases: Iterable[str] = ()) -> list[str]:
        """All existing entities matching the name or any alias (R-5-3). Never merges entities."""
        out: set[str] = set()
        for t in [name, *aliases]:
            if t:
                out.update(self.entities_by_alias(t))
        return sorted(out)

    # -- writes -------------------------------------------------------------
    def merge(self, diff_dir: Path | str, text_lookup: _merge.TextLookup, *,
              merge_id: str | None = None, now: Any = None) -> _merge.MergeResult:
        """All-or-nothing merge of a job diff. Raises MergeRejected (with `.violations`)."""
        with self.lock():
            return _merge.merge(self, diff_dir, text_lookup, merge_id=merge_id, now=now)

    def rollback(self, merge_id: str, *, now: Any = None) -> None:
        """Undo the latest committed merge (restores `generations/<merge_id>/`)."""
        with self.lock():
            _merge.rollback(self, merge_id, now=now)

    def recover(self, *, blocking: bool = True) -> list[str]:
        """Finish interrupted merges/rollbacks and drop debris. Returns the merge ids touched.

        With blocking=False (used when opening the store) recovery is skipped while
        another process holds the CKG lock: that process is mid-operation, not dead.
        """
        with self.lock(blocking=blocking) as acquired:
            if not acquired:
                return []
            return self._recover_locked()

    def _recover_locked(self) -> list[str]:
        touched = []
        journals = self.journals()
        for j in journals:
            if j["state"] == "intent":
                _merge.apply_journal(self, j)
                touched.append(j["merge_id"])
            elif j["state"] == "rolling_back":
                _merge.apply_rollback(self, j)
                touched.append(j["merge_id"])
        known = {j["merge_id"] for j in journals}
        staging = self.root / "staging"
        if staging.is_dir():
            for d in staging.iterdir():
                shutil.rmtree(d, ignore_errors=True)  # committed leftovers or pre-journal debris
        gens = self.root / "generations"
        if gens.is_dir():
            for d in gens.iterdir():
                if d.name not in known:
                    shutil.rmtree(d, ignore_errors=True)  # crash before the journal was written
        if not self.index.exists():
            self._rebuild_locked()
        return touched

    def rebuild_indexes(self) -> None:
        """Recreate `index.sqlite` from the records (R-2-6)."""
        with self.lock():
            self._rebuild_locked()

    def _rebuild_locked(self) -> None:
        def records():
            for rt in APPLY_ORDER:
                yield from self.iter(rt)
        self.index.rebuild(records(), self.get_file)

    def check(self, text_lookup: _merge.TextLookup) -> list[str]:
        """Run every merge-time check over the whole canonical CKG (including all snippets)."""
        canonical = self._load_all()
        violations = _merge.check_records(canonical, _merge.Composite(self.get))
        return violations + _merge.snippet_violations(list(canonical["snippet"].values()), text_lookup)


class CKGView:
    """Read-only composite of the canonical CKG and a job diff (diff wins).

    Writers and gates read through this before the diff is merged. Entity
    aliases are shown unioned with the canonical ones, as the merge will do.
    """

    def __init__(self, store: CKGStore, diff_dir: Path | str):
        self.store = store
        self.diff: dict[str, dict[str, dict]] = {rt: {} for rt in RECORD_TYPES}
        for op, rec in iter_diff(diff_dir):
            if rec is None or op.get("record_type") not in RECORD_TYPES:
                continue
            if rec.get("record_type") == "entity" and op.get("op") == "update":
                base = store.get("entity", rec["id"])
                if base:
                    rec = dict(rec, aliases=union_aliases(base.get("aliases", []), rec.get("aliases", [])))
            self.diff[op["record_type"]][rec["id"]] = rec

    def get(self, record_type: str, rid: str) -> dict | None:
        rec = self.diff.get(record_type, {}).get(rid)
        return rec if rec is not None else self.store.get(record_type, rid)

    def exists(self, record_type: str, rid: str) -> bool:
        return rid in self.diff.get(record_type, {}) or self.store.exists(record_type, rid)

    def iter(self, record_type: str) -> Iterator[dict]:
        merged = {r["id"]: r for r in self.store.iter(record_type)}
        merged.update(self.diff[record_type])
        for rid in sorted(merged):
            yield merged[rid]

    def _query(self, owner_type: str, base: list[str], table: str, col: int, value: str) -> list[str]:
        out = set(base) - set(self.diff[owner_type])
        for rec in self.diff[owner_type].values():
            for row in rows_for(rec, self.get).get(table, ()):
                if row[col] == value:
                    out.add(rec["id"])
        return sorted(out)

    def claims_for_source_version(self, sv_id: str, *, active_only: bool = False) -> list[str]:
        ids = self._query("claim", self.store.claims_for_source_version(sv_id), "sv_claim", 0, sv_id)
        if active_only:
            ids = [i for i in ids if (self.get("claim", i) or {}).get("status") == "active"]
        return ids

    def articles_for_claim(self, claim_id: str) -> list[str]:
        return self._query("article", self.store.articles_for_claim(claim_id), "claim_article", 0, claim_id)

    def articles_for_source_version(self, sv_id: str) -> list[str]:
        return self._query("article", self.store.articles_for_source_version(sv_id), "sv_article", 0, sv_id)

    def articles_for_source(self, source_id: str) -> list[str]:
        return self._query("article", self.store.articles_for_source(source_id), "source_article", 0, source_id)

    def articles_for_entity(self, entity_id: str) -> list[str]:
        return self._query("article", self.store.articles_for_entity(entity_id), "entity_article", 0, entity_id)

    def entities_by_alias(self, text: str) -> list[str]:
        norm = util.normalize_for_search(text)
        if not norm:
            return []
        return self._query("entity", self.store.entities_by_alias(text), "alias", 0, norm)

    def find_entity(self, name: str, aliases: Iterable[str] = ()) -> list[str]:
        out: set[str] = set()
        for t in [name, *aliases]:
            if t:
                out.update(self.entities_by_alias(t))
        return sorted(out)
