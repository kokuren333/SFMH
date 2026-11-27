"""SQLite source of truth; all claims and control changes use guarded writes."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta
import os
from pathlib import Path
import sqlite3

from harness.util import ROOT, atomic_write_json, canonical_json, is_valid_id, now_iso
from .locks import owner_alive
from .states import TRANSITIONS, allowed


def data_directory(value=None) -> Path:
    return Path(value or os.environ.get("SFMH_DATA_DIR") or ROOT / "data").resolve()


class JobDB:
    def __init__(self, data_dir=None, *, clock=now_iso, busy_timeout=10000):
        self.data_dir = data_directory(data_dir)
        self.path = self.data_dir / "jobs" / "jobs.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        self.busy_timeout = busy_timeout
        with self.connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL,
                    type TEXT, lane TEXT, input TEXT NOT NULL, current_stage TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0, error TEXT, heartbeat_at TEXT,
                    owner TEXT, next_attempt_at TEXT, created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS stage_runs (
                    job_id TEXT NOT NULL REFERENCES jobs(id), stage TEXT NOT NULL,
                    status TEXT NOT NULL, output_path TEXT, started_at TEXT,
                    finished_at TEXT, attempt INTEGER NOT NULL DEFAULT 0,
                    generation INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(job_id, stage)
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL REFERENCES jobs(id), at TEXT NOT NULL,
                    kind TEXT NOT NULL, stage TEXT, data TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS jobs_ready ON jobs(state, next_attempt_at, created_at);
                CREATE INDEX IF NOT EXISTS events_job ON events(job_id, id);
                CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
                    BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
                CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
                    BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
            """)

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.path, timeout=self.busy_timeout / 1000)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={int(self.busy_timeout)}")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self):
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def _event(self, conn, job_id, kind, stage=None, **data):
        conn.execute("INSERT INTO events(job_id,at,kind,stage,data) VALUES(?,?,?,?,?)",
                     (job_id, self.clock(), kind, stage, canonical_json(data)))

    def workspace(self, job_id):
        if not is_valid_id(job_id, "job"):
            raise ValueError("Invalid job ID")
        return self.path.parent / job_id

    def get(self, job_id):
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            return dict(row) if row else None

    def list(self):
        with self.connection() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM jobs ORDER BY created_at,id")]

    def stages(self, job_id):
        with self.connection() as conn:
            return {row["stage"]: dict(row) for row in conn.execute(
                "SELECT * FROM stage_runs WHERE job_id=?", (job_id,))}

    def events(self, job_id):
        with self.connection() as conn:
            return [dict(row) for row in conn.execute(
                "SELECT * FROM events WHERE job_id=? ORDER BY id", (job_id,))]

    def create(self, job_id, payload, *, kind="question", type=None, queue=False):
        if kind not in {"question", "correction", "freshness_scan", "refresh", "batch", "batch_item"}:
            raise ValueError("Unknown job kind")
        atomic_write_json(self.workspace(job_id) / "input.json", payload)
        with self.transaction() as conn:
            at = self.clock()
            conn.execute("INSERT INTO jobs(id,kind,state,type,input,created_at,updated_at) "
                         "VALUES(?,?,'RECEIVED',?,?,?,?)",
                         (job_id, kind, type, canonical_json(payload), at, at))
            self._event(conn, job_id, "received")
            if queue:
                self._transition(conn, job_id, "RECEIVED", "QUEUED")

    def _transition(self, conn, job_id, source, target, *, owner=None, **fields):
        if not allowed(source, target):
            return False
        return self._cas(conn, job_id, source, target, owner=owner, **fields)

    def _cas(self, conn, job_id, source, target, *, owner=None, **fields):
        if target not in TRANSITIONS or not fields.keys() <= {
            "owner", "heartbeat_at", "next_attempt_at", "error", "current_stage", "attempts"
        }:
            raise ValueError("Invalid job update")
        updates = {"state": target, "updated_at": self.clock(), **fields}
        sql = "UPDATE jobs SET " + ",".join(f"{key}=?" for key in updates) + " WHERE id=? AND state=?"
        args = [*updates.values(), job_id, source]
        if owner is not None:
            sql += " AND owner=?"
            args.append(owner)
        changed = conn.execute(sql, args).rowcount == 1
        if changed:
            self._event(conn, job_id, "transition", source=source, target=target)
        return changed

    def transition(self, job_id, source, target):
        with self.transaction() as conn:
            return self._transition(conn, job_id, source, target)

    def claim(self, owner, *, job_id=None):
        with self.transaction() as conn:
            query = ("SELECT * FROM jobs WHERE state IN ('QUEUED','BUILT') "
                     "AND owner IS NULL AND (next_attempt_at IS NULL OR next_attempt_at<=?) "
                     "AND NOT (state='BUILT' AND EXISTS (SELECT 1 FROM stage_runs "
                     "WHERE job_id=jobs.id AND status='FAILED')) ")
            args = [self.clock()]
            if job_id is not None:
                query += "AND id=? "
                args.append(job_id)
            row = conn.execute(query + "ORDER BY created_at,id LIMIT 1", args).fetchone()
            if row is None:
                return None
            target = "RUNNING" if row["state"] == "QUEUED" else "PUBLISHING"
            # owner is a SET field here; the transaction already serializes claimers.
            changed = conn.execute("UPDATE jobs SET state=?,owner=?,heartbeat_at=?,updated_at=? "
                                   "WHERE id=? AND state=? AND owner IS NULL",
                                   (target, owner, self.clock(), self.clock(), row["id"], row["state"])).rowcount
            if not changed:
                return None
            self._event(conn, row["id"], "claimed", source=row["state"], target=target, owner=owner)
            return dict(conn.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone())

    def heartbeat(self, job_id, owner):
        with self.transaction() as conn:
            return conn.execute("UPDATE jobs SET heartbeat_at=? WHERE id=? AND owner=? "
                                "AND state IN ('RUNNING','PUBLISHING')",
                                (self.clock(), job_id, owner)).rowcount == 1

    def recover(self, stale_seconds=30, *, alive=owner_alive):
        cutoff = (datetime.fromisoformat(self.clock()) - timedelta(seconds=stale_seconds)).isoformat()
        count = 0
        with self.transaction() as conn:
            rows = conn.execute("SELECT * FROM jobs WHERE state IN ('RUNNING','PUBLISHING') "
                                "AND (heartbeat_at IS NULL OR heartbeat_at<=?)", (cutoff,)).fetchall()
            for row in rows:
                if alive(row["owner"]):
                    continue
                target = "QUEUED" if row["state"] == "RUNNING" else "BUILT"
                conn.execute("UPDATE jobs SET state=?,owner=NULL,heartbeat_at=NULL,updated_at=? "
                             "WHERE id=? AND state=? AND owner IS ?",
                             (target, self.clock(), row["id"], row["state"], row["owner"]))
                self._event(conn, row["id"], "recovered", source=row["state"], target=target)
                count += 1
        return count

    def resume(self, job_id):
        """Explicit operator restart, outside the normal REQ state graph."""
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None or row["state"] not in {"FAILED", "GATE_BLOCKED", "BUILT", "WAITING_USER"} or row["owner"]:
                return False
            target = "BUILT" if row["state"] == "BUILT" or row["current_stage"] in {"S11", "S12"} else "QUEUED"
            conn.execute("UPDATE jobs SET state=?,error=NULL,next_attempt_at=NULL,updated_at=? "
                         "WHERE id=? AND state=? AND owner IS NULL", (target, self.clock(), job_id, row["state"]))
            conn.execute("UPDATE stage_runs SET attempt=0,status='PENDING' WHERE job_id=? AND status!='COMPLETED'", (job_id,))
            self._event(conn, job_id, "resumed", source=row["state"], target=target)
            return True

    def _invalidate(self, conn, job_id, stages):
        for stage in stages:
            conn.execute("INSERT INTO stage_runs(job_id,stage,status,generation) VALUES(?,?,'PENDING',1) "
                         "ON CONFLICT(job_id,stage) DO UPDATE SET status='PENDING',output_path=NULL,"
                         "started_at=NULL,finished_at=NULL,attempt=0,generation=generation+1", (job_id, stage))

    def redo(self, job_id, stages):
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not stages or row is None or row["owner"] or row["state"] in {"RUNNING", "PUBLISHING", "RECEIVED", "DUPLICATE"}:
                return False
            # A redo starts the stages afresh: S7/S8/S9 read their predecessors'
            # output files after a repair goto, so files left from before the redo
            # must not be taken as repairs or return counts (PL-0 B, D-61). Done
            # inside the transaction so no worker can claim the job in between.
            workspace = self.workspace(job_id)
            for stage in stages:
                path = workspace / "stages" / stage / "output.json"
                if path.exists():
                    path.replace(path.with_name("output.before_redo.json"))
            self._invalidate(conn, job_id, stages)
            target = "BUILT" if stages[0] in {"S11", "S12"} else "QUEUED"
            conn.execute("UPDATE jobs SET state=?,current_stage=?,attempts=0,error=NULL,next_attempt_at=NULL,"
                         "updated_at=? WHERE id=? AND state=? AND owner IS NULL",
                         (target, stages[0], self.clock(), job_id, row["state"]))
            self._event(conn, job_id, "redo", stage=stages[0])
            return True
