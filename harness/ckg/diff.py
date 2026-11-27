"""Job-local CKG diff (R-2-4): `data/jobs/<job_id>/ckg_diff/`.

Layout: `<record_type>/<id>.json` plus `manifest.json` = {"ops": [{op, record_type, id}]}.
Records are schema-validated when written. Nothing here touches the canonical CKG.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Iterable, Iterator

from harness import util
from harness.ckg.schema import RECORD_TYPES, validate_record



def resolve_now(now: Any) -> str:
    if now is None:
        return util.now_iso()
    return now() if callable(now) else str(now)


def alias_key(alias: dict) -> tuple[str, str]:
    return (util.normalize_for_search(alias.get("text", "")), alias.get("alias_type", ""))


def union_aliases(base: list[dict], extra: Iterable[dict]) -> list[dict]:
    """Append aliases not already present (same normalized text and type). Never drops any."""
    out = [copy.deepcopy(a) for a in base]
    seen = {alias_key(a) for a in out}
    for alias in extra:
        key = alias_key(alias)
        if key not in seen:
            seen.add(key)
            out.append(copy.deepcopy(alias))
    return out


def read_manifest(diff_dir: Path | str) -> dict:
    path = Path(diff_dir) / "manifest.json"
    if not path.exists():
        return {"ops": []}
    return util.read_json(path)


def iter_diff(diff_dir: Path | str) -> Iterator[tuple[dict, dict | None]]:
    """Yield (op, record-or-None-if-file-missing) in manifest order."""
    diff_dir = Path(diff_dir)
    for op in read_manifest(diff_dir).get("ops", []):
        path = diff_dir / str(op.get("record_type")) / f"{op.get('id')}.json"
        yield op, (util.read_json(path) if path.exists() else None)


class DiffWriter:
    """Writes a job's CKG diff.

    `job_dir` is `data/jobs/<job_id>`; the diff goes to `job_dir/ckg_diff`.
    `base` (a CKGStore or CKGView) is used by `add_aliases` to read the current
    entity when the diff does not already contain it.
    """

    def __init__(self, job_dir: Path | str, *, base: Any = None, now: Any = None):
        self.job_dir = Path(job_dir)
        self.dir = self.job_dir / "ckg_diff"
        self.base = base
        self.now = now
        name = self.job_dir.name
        self.job_id = name if util.is_valid_id(name, "job") else None

    # -- manifest -----------------------------------------------------------
    def ops(self) -> list[dict]:
        return list(read_manifest(self.dir).get("ops", []))

    def _record_op(self, op: str, record_type: str, rid: str) -> None:
        ops = self.ops()
        for existing in ops:
            if existing["record_type"] == record_type and existing["id"] == rid:
                return  # first op wins: add-then-modify stays an add
        ops.append({"op": op, "record_type": record_type, "id": rid})
        util.atomic_write_json(self.dir / "manifest.json", {"ops": ops})

    def _path(self, record_type: str, rid: str) -> Path:
        return self.dir / record_type / f"{rid}.json"

    # -- writes -------------------------------------------------------------
    def _write(self, op: str, record: dict) -> dict:
        rt = record.get("record_type")
        if rt not in RECORD_TYPES:
            raise ValueError(f"unknown record_type {rt!r}")
        validate_record(record, rt)
        util.atomic_write_json(self._path(rt, record["id"]), record)
        self._record_op(op, rt, record["id"])
        return record

    def add(self, record: dict) -> dict:
        """A new record (not yet in the canonical CKG)."""
        return self._write("add", record)

    def update(self, record: dict) -> dict:
        """A full replacement for a canonical record (immutability is checked at merge)."""
        return self._write("update", record)

    def supersede(self, old_claim: dict, new_claim: dict) -> tuple[dict, dict]:
        """Content change of a claim: add the new claim, mark the old one superseded."""
        self.add(new_claim)
        old = copy.deepcopy(old_claim)
        old["status"] = "superseded"
        old["superseded_by"] = new_claim["id"]
        self.update(old)
        return new_claim, old

    def add_aliases(self, entity_id: str, aliases: Iterable[dict | str], *,
                    alias_type: str = "ja", source_id: str | None = None) -> dict:
        """Append aliases to an entity (R-5-4). Strings become aliases of `alias_type`.

        If the entity is new in this diff the add record is extended; otherwise an
        update op is written. At merge time entity aliases are unioned with the
        canonical ones, so a concurrent alias append is never lost.
        """
        now = resolve_now(self.now)
        new = []
        for a in aliases:
            a = {"text": a, "alias_type": alias_type} if isinstance(a, str) else dict(a)
            a.setdefault("origin", {"job_id": self.job_id, "source_id": source_id})
            a.setdefault("added_at", now)
            new.append(a)
        current = self.get("entity", entity_id)
        op = "add" if current is not None and self._op_of("entity", entity_id) == "add" else "update"
        if current is None:
            current = self.base.get("entity", entity_id) if self.base is not None else None
        if current is None:
            raise KeyError(f"entity {entity_id} is neither in the diff nor in the base CKG")
        record = copy.deepcopy(current)
        record["aliases"] = union_aliases(record.get("aliases", []), new)
        return self._write(op, record)

    # -- reads --------------------------------------------------------------
    def _op_of(self, record_type: str, rid: str) -> str | None:
        for op in self.ops():
            if op["record_type"] == record_type and op["id"] == rid:
                return op["op"]
        return None

    def get(self, record_type: str, rid: str) -> dict | None:
        path = self._path(record_type, rid)
        return util.read_json(path) if path.exists() else None

    def iter(self, record_type: str) -> Iterator[dict]:
        for op in sorted(self.ops(), key=lambda o: o["id"]):
            if op["record_type"] == record_type:
                rec = self.get(record_type, op["id"])
                if rec is not None:
                    yield rec
