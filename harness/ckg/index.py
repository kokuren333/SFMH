"""Derived SQLite index over the CKG (REQ 5.8, R-2-6, R-5-5, R-5-6).

Not a source of truth: everything here is recomputed from the records. Each
row has an `owner` (the record whose content produced it), so updating a
record = delete its rows + insert the freshly computed ones. Rows only depend
on the owner plus immutable data (snippet -> source_version -> source,
claim evidence), which is why incremental updates and a full rebuild agree.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Callable, Iterable

from harness import util

Resolver = Callable[[str, str], "dict | None"]

TABLES = {
    # normalized alias/name -> entity (many-to-many, R-5-5)
    "alias": ("norm", "entity_id"),
    # source_version -> claim (claim evidence), with the claim's status
    "sv_claim": ("sv_id", "claim_id"),
    "claim_status": ("claim_id", "status"),
    # article reverse indexes
    "entity_article": ("entity_id", "article_id", "role"),
    "claim_article": ("claim_id", "article_id"),
    "sv_article": ("sv_id", "article_id"),
    "source_article": ("source_id", "article_id"),
}

# Order in which records are applied, so lookups during indexing see their targets.
APPLY_ORDER = ("source", "source_version", "snippet", "entity", "claim",
               "article", "revision", "unreached_source", "draft")


def _sv_of_snippet(snippet_id: str, resolve: Resolver) -> str | None:
    snp = resolve("snippet", snippet_id)
    return snp.get("source_version_id") if snp else None


def _source_of_sv(sv_id: str, resolve: Resolver) -> str | None:
    sv = resolve("source_version", sv_id)
    return sv.get("source_id") if sv else None


def claim_source_versions(claim: dict, resolve: Resolver) -> set[str]:
    out = set()
    for snp_id in claim.get("evidence", []):
        sv = _sv_of_snippet(snp_id, resolve)
        if sv:
            out.add(sv)
    return out


def rows_for(record: dict, resolve: Resolver) -> dict[str, set[tuple]]:
    """Index rows owned by `record` (only entity, claim and article own rows)."""
    rt = record.get("record_type")
    rows: dict[str, set[tuple]] = {}
    rid = record["id"]
    if rt == "entity":
        texts = [record.get("name_ja"), record.get("name_en")]
        texts += [a.get("text") for a in record.get("aliases", [])]
        rows["alias"] = {(n, rid) for n in (util.normalize_for_search(t) for t in texts if t) if n}
    elif rt == "claim":
        rows["sv_claim"] = {(sv, rid) for sv in claim_source_versions(record, resolve)}
        rows["claim_status"] = {(rid, record.get("status", "active"))}
    elif rt == "article":
        rows["entity_article"] = {(e["entity_id"], rid, e["role"]) for e in record.get("entities", [])}
        claim_ids = {u["claim_id"] for u in record.get("claim_usage", [])}
        rows["claim_article"] = {(c, rid) for c in claim_ids}
        svs = {c["source_version_id"] for c in record.get("citations", [])}
        svs |= set(record.get("pinned_source_versions", []))
        for cid in claim_ids:
            claim = resolve("claim", cid)
            if claim:
                svs |= claim_source_versions(claim, resolve)
        rows["sv_article"] = {(sv, rid) for sv in svs}
        rows["source_article"] = {(src, rid) for src in
                                  (_source_of_sv(sv, resolve) for sv in svs) if src}
    return rows


class CKGIndex:
    """`data/ckg/index.sqlite`. Methods are safe to call repeatedly (idempotent)."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._ro = None  # long-lived reader for the record cache

    # -- schema -------------------------------------------------------------
    @staticmethod
    def _schema_sql() -> str:
        stmts = []
        for table, cols in TABLES.items():
            col_sql = ", ".join(f"{c} TEXT NOT NULL" for c in cols)
            stmts.append(f"CREATE TABLE IF NOT EXISTS {table} ({col_sql}, owner TEXT NOT NULL, "
                         f"PRIMARY KEY ({', '.join(cols)}, owner))")
            stmts.append(f"CREATE INDEX IF NOT EXISTS {table}_owner ON {table}(owner)")
            stmts += [f"CREATE INDEX IF NOT EXISTS {table}_{c} ON {table}({c})" for c in cols]
        return "BEGIN;\n" + ";\n".join(stmts) + ";\nCOMMIT;"

    def _connect(self, path: Path | None = None) -> sqlite3.Connection:
        path = path or self.path
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path))
        # Create the schema once per file (one transaction; cheap check afterwards).
        if conn.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0] < len(TABLES) + 1:
            conn.executescript(self._schema_sql())
            # Read replica of the canonical JSON records (D-51). Derived, rebuilt with the index.
            conn.execute("CREATE TABLE IF NOT EXISTS record_cache (id TEXT PRIMARY KEY, "
                         "record_type TEXT NOT NULL, json TEXT NOT NULL)")
            conn.commit()
        return conn

    def exists(self) -> bool:
        return self.path.exists()

    # -- writes -------------------------------------------------------------
    @staticmethod
    def _apply(conn: sqlite3.Connection, record: dict, resolve: Resolver) -> None:
        rid = record["id"]
        conn.execute("INSERT OR REPLACE INTO record_cache VALUES (?, ?, ?)",
                     (rid, record.get("record_type", ""), json.dumps(record, ensure_ascii=False)))
        for table in TABLES:
            conn.execute(f"DELETE FROM {table} WHERE owner = ?", (rid,))
        for table, rows in rows_for(record, resolve).items():
            ncols = len(TABLES[table])
            conn.executemany(
                f"INSERT OR IGNORE INTO {table} VALUES ({', '.join('?' * (ncols + 1))})",
                [row + (rid,) for row in rows])

    def update(self, changes: Iterable[tuple[str, str, "dict | None"]], resolve: Resolver) -> None:
        """Apply (record_type, id, record-or-None-for-removed) in one transaction."""
        order = {rt: i for i, rt in enumerate(APPLY_ORDER)}
        changes = sorted(changes, key=lambda c: (order.get(c[0], 99), c[1]))
        conn = self._connect()
        try:
            with conn:
                for _rt, rid, record in changes:
                    if record is None:
                        conn.execute("DELETE FROM record_cache WHERE id = ?", (rid,))
                        for table in TABLES:
                            conn.execute(f"DELETE FROM {table} WHERE owner = ?", (rid,))
                    else:
                        self._apply(conn, record, resolve)
        finally:
            conn.close()

    def rebuild(self, records: Iterable[dict], resolve: Resolver) -> None:
        """Rebuild from scratch into a temp file, then atomically replace (R-2-6)."""
        tmp = self.path.with_name(self.path.name + ".rebuild")
        if tmp.exists():
            tmp.unlink()
        conn = self._connect(tmp)
        try:
            with conn:
                for record in records:
                    self._apply(conn, record, resolve)
        finally:
            conn.close()
        self.close_reader()
        os.replace(tmp, self.path)

    # -- reads --------------------------------------------------------------
    def cached_record(self, rid: str) -> "dict | None":
        """Record from the read replica, or None when absent (caller falls back to the file)."""
        if self._ro is None:  # only inside CKGStore.reading() (bulk reads, D-51)
            return None
        rows = self._ro.execute("SELECT json FROM record_cache WHERE id = ?", (rid,)).fetchall()
        return json.loads(rows[0][0]) if rows else None  # fetchall: no statement left holding a lock

    def open_reader(self) -> bool:
        if self._ro is None and self.path.exists():
            self._ro = self._connect()
        return self._ro is not None

    def close_reader(self) -> None:
        if self._ro is not None:
            self._ro.close()
            self._ro = None

    def _col(self, sql: str, args: tuple) -> list[str]:
        if not self.path.exists():
            return []
        conn = self._connect()
        try:
            return sorted({r[0] for r in conn.execute(sql, args)})
        finally:
            conn.close()

    def entities_by_norm(self, norm: str) -> list[str]:
        return self._col("SELECT entity_id FROM alias WHERE norm = ?", (norm,))

    def claims_for_sv(self, sv_id: str, active_only: bool = False) -> list[str]:
        if active_only:
            return self._col("SELECT s.claim_id FROM sv_claim s JOIN claim_status c ON c.claim_id = s.claim_id "
                             "WHERE s.sv_id = ? AND c.status = 'active'", (sv_id,))
        return self._col("SELECT claim_id FROM sv_claim WHERE sv_id = ?", (sv_id,))

    def articles_for_claim(self, claim_id: str) -> list[str]:
        return self._col("SELECT article_id FROM claim_article WHERE claim_id = ?", (claim_id,))

    def articles_for_sv(self, sv_id: str) -> list[str]:
        return self._col("SELECT article_id FROM sv_article WHERE sv_id = ?", (sv_id,))

    def articles_for_source(self, source_id: str) -> list[str]:
        return self._col("SELECT article_id FROM source_article WHERE source_id = ?", (source_id,))

    def articles_for_entity(self, entity_id: str) -> list[str]:
        return self._col("SELECT article_id FROM entity_article WHERE entity_id = ?", (entity_id,))

    def dump(self) -> dict[str, list[tuple]]:
        """All rows, sorted per table (used to compare incremental vs rebuild)."""
        conn = self._connect()
        try:
            return {t: sorted(conn.execute(f"SELECT * FROM {t}").fetchall()) for t in TABLES}
        finally:
            conn.close()
