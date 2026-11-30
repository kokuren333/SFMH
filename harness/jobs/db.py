"""SQLite source of truth; all claims and control changes use guarded writes."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import sqlite3

from harness.util import ROOT, atomic_write_json, canonical_json, is_valid_id, now_iso
from .locks import owner_alive
from .scheduler import ACTIVE_STATES, LaneResolver
from .states import TRANSITIONS, allowed


def data_directory(value=None) -> Path:
    return Path(value or os.environ.get("SFMH_DATA_DIR") or ROOT / "data").resolve()


class JobDB:
    def __init__(self, data_dir=None, *, clock=now_iso, busy_timeout=10000, lane_resolver=None):
        self.data_dir = data_directory(data_dir)
        self._lane_resolver = lane_resolver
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
            self._migrate(conn)

    # WP-M2-05: additive-only migration. Old databases gain two nullable columns
    # and two tables; nothing existing is altered or dropped, so older code that
    # names its columns keeps working on a migrated file.
    _ADDED_COLUMNS = (("query_key", "TEXT"), ("dedupe_key", "TEXT"))

    def _migrate(self, conn):
        have = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)")}
        for name, decl in self._ADDED_COLUMNS:
            if name in have:
                continue
            try:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {name} {decl}")
            except sqlite3.OperationalError as exc:  # another process added it first
                if "duplicate column" not in str(exc).lower():
                    raise
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS intake_messages (
                message_id TEXT PRIMARY KEY, job_id TEXT, outcome TEXT NOT NULL,
                data TEXT NOT NULL, at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS job_followers (
                job_id TEXT NOT NULL REFERENCES jobs(id), follower_kind TEXT NOT NULL,
                follower_ref TEXT NOT NULL, data TEXT NOT NULL, at TEXT NOT NULL,
                PRIMARY KEY(job_id, follower_kind, follower_ref)
            );
            CREATE INDEX IF NOT EXISTS jobs_query_key ON jobs(query_key);
            CREATE INDEX IF NOT EXISTS jobs_dedupe_key ON jobs(dedupe_key);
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

    @property
    def lane_resolver(self):
        if self._lane_resolver is None:
            self._lane_resolver = LaneResolver()
        return self._lane_resolver

    def create(self, job_id, payload, *, kind="question", type=None, queue=False, lane=None):
        if kind not in {"question", "correction", "freshness_scan", "refresh", "batch", "batch_item"}:
            raise ValueError("Unknown job kind")
        # The lane is decided once, at creation, from kind and type (REQ §10.4).
        lane = lane or self.lane_resolver(kind, type)
        atomic_write_json(self.workspace(job_id) / "input.json", payload)
        with self.transaction() as conn:
            at = self.clock()
            conn.execute("INSERT INTO jobs(id,kind,state,type,lane,input,created_at,updated_at) "
                         "VALUES(?,?,'RECEIVED',?,?,?,?,?)",
                         (job_id, kind, type, lane, canonical_json(payload), at, at))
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

    def _lane_of(self, row):
        return row["lane"] or self.lane_resolver(row["kind"], row["type"])

    def _claim_with_policy(self, conn, job_id, policy, exclude):
        """Pick under the lane policy inside the caller's IMMEDIATE transaction."""
        now = self.clock()
        marks = ",".join("?" for _ in ACTIVE_STATES)
        active = [{"id": row["id"], "lane": self._lane_of(row)} for row in conn.execute(
            f"SELECT id,kind,type,lane FROM jobs WHERE state IN ({marks})", ACTIVE_STATES)]
        if not policy.has_free_slot(active):
            return None
        ready = ("owner IS NULL AND (next_attempt_at IS NULL OR next_attempt_at<=?) ")
        # Publication is serialized by the publish lock (R-10-6); do not spend a
        # slot waiting on it while another job is publishing.
        publishing = conn.execute("SELECT 1 FROM jobs WHERE state='PUBLISHING' LIMIT 1").fetchone() is not None
        if job_id is not None:
            if publishing and conn.execute("SELECT 1 FROM jobs WHERE id=? AND state='BUILT'",
                                           (job_id,)).fetchone():
                return None
            # Publication of a specific job (the worker that built it).
            return conn.execute("SELECT * FROM jobs WHERE id=? AND state IN ('QUEUED','BUILT') AND " + ready +
                                "AND NOT (state='BUILT' AND EXISTS (SELECT 1 FROM stage_runs "
                                "WHERE job_id=jobs.id AND status='FAILED'))", (job_id, now)).fetchone()
        # Finish built jobs first: publication is short, serialized by its own
        # lock, and frees nothing for the lanes when postponed.
        built = [] if publishing else conn.execute(
            "SELECT * FROM jobs WHERE state='BUILT' AND " + ready +
            "AND NOT EXISTS (SELECT 1 FROM stage_runs WHERE job_id=jobs.id "
            "AND status='FAILED') ORDER BY created_at,id", (now,)).fetchall()
        for row in built:
            if row["id"] not in exclude:
                return row
        rows = {row["id"]: row for row in conn.execute(
            "SELECT rowid AS seq,* FROM jobs WHERE state='QUEUED' AND " + ready, (now,))
            if row["id"] not in exclude}
        # seq (insertion order) breaks ties between jobs created in the same second.
        chosen = policy.select([{"id": row["id"], "lane": self._lane_of(row), "created_at": row["created_at"],
                                 "seq": row["seq"]} for row in rows.values()], active, now)
        return rows[chosen["id"]] if chosen else None

    def claim(self, owner, *, job_id=None, policy=None, exclude=()):
        """Atomically take the next job (or ``job_id``) for ``owner``.

        Without ``policy`` the legacy FIFO order is kept. With a
        ``scheduler.LanePolicy`` the slot count, lanes, reservation, aging and
        batch rules decide (REQ §10.3-10.4) within the same transaction.
        ``exclude``: job IDs this caller is still handling (a parallel worker's
        own threads publish the jobs they built; do not take those).
        """
        exclude = frozenset(exclude)
        with self.transaction() as conn:
            if policy is not None:
                row = self._claim_with_policy(conn, job_id, policy, exclude)
                if row is None:
                    return None
                return self._take(conn, row, owner)
            query = ("SELECT * FROM jobs WHERE state IN ('QUEUED','BUILT') "
                     "AND owner IS NULL AND (next_attempt_at IS NULL OR next_attempt_at<=?) "
                     "AND NOT (state='BUILT' AND EXISTS (SELECT 1 FROM stage_runs "
                     "WHERE job_id=jobs.id AND status='FAILED')) ")
            args = [self.clock()]
            if job_id is not None:
                query += "AND id=? "
                args.append(job_id)
            if exclude:
                marks = ",".join("?" for _ in exclude)
                query += f"AND id NOT IN ({marks}) "
                args.extend(sorted(exclude))
            row = conn.execute(query + "ORDER BY created_at,id LIMIT 1", args).fetchone()
            if row is None:
                return None
            return self._take(conn, row, owner)

    def _take(self, conn, row, owner):
        target = "RUNNING" if row["state"] == "QUEUED" else "PUBLISHING"
        # owner is a SET field here; the transaction already serializes claimers.
        changed = conn.execute("UPDATE jobs SET state=?,owner=?,heartbeat_at=?,updated_at=? "
                               "WHERE id=? AND state=? AND owner IS NULL",
                               (target, owner, self.clock(), self.clock(), row["id"], row["state"])).rowcount
        if not changed:
            return None
        self._event(conn, row["id"], "claimed", source=row["state"], target=target, owner=owner,
                    lane=row["lane"])
        return dict(conn.execute("SELECT * FROM jobs WHERE id=?", (row["id"],)).fetchone())

    def heartbeat(self, job_id, owner):
        with self.transaction() as conn:
            return conn.execute("UPDATE jobs SET heartbeat_at=? WHERE id=? AND owner=? "
                                "AND state IN ('RUNNING','PUBLISHING')",
                                (self.clock(), job_id, owner)).rowcount == 1

    def release(self, job_id, owner, **data):
        """Give back a job this owner still holds after its thread failed (GATE_BOUNDARY, D-113).

        The same move as ``recover`` (RUNNING -> QUEUED, PUBLISHING -> BUILT), for a job whose
        owner process is alive: ``recover`` never takes those, so before this the job stayed
        RUNNING until the worker process ended. Only a job still owned by ``owner`` moves.
        """
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=? AND owner=? AND state IN ('RUNNING','PUBLISHING')",
                               (job_id, owner)).fetchone()
            if row is None:
                return None
            target = "QUEUED" if row["state"] == "RUNNING" else "BUILT"
            conn.execute("UPDATE jobs SET state=?,owner=NULL,heartbeat_at=NULL,updated_at=? "
                         "WHERE id=? AND state=? AND owner=?",
                         (target, self.clock(), job_id, row["state"], owner))
            self._event(conn, job_id, "released", source=row["state"], target=target, **data)
            return target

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

    # ------------------------------------------------------------------
    # WP-M2-05: intake idempotency, riding (相乗り) and lane re-assignment.
    # ------------------------------------------------------------------

    # Jobs that will still produce (or are producing) their article.
    PENDING_STATES = ("RECEIVED", "QUEUED", "RUNNING", "WAITING_USER", "BUILT", "PUBLISHING")
    # A lane may still matter for these (claim order, slot accounting).
    RELANE_STATES = ("RECEIVED", "QUEUED", "RUNNING", "WAITING_USER")
    _KINDS = frozenset({"question", "correction", "freshness_scan", "refresh", "batch", "batch_item"})

    def event(self, job_id, kind, stage=None, **data):
        """Append one audit event (stage hooks outside the executor)."""
        with self.transaction() as conn:
            self._event(conn, job_id, kind, stage, **data)

    @staticmethod
    def _message_row(row):
        return {**dict(row), "data": json.loads(row["data"])}

    def message(self, message_id):
        """The intake record of a message ID (R-3-6), or None."""
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM intake_messages WHERE message_id=?", (message_id,)).fetchone()
            return self._message_row(row) if row else None

    def _add_follower(self, conn, job_id, kind, ref, data):
        return conn.execute("INSERT OR IGNORE INTO job_followers(job_id,follower_kind,follower_ref,data,at) "
                            "VALUES(?,?,?,?,?)", (job_id, kind, ref, canonical_json(data or {}),
                                                  self.clock())).rowcount == 1

    def followers(self, job_id):
        with self.connection() as conn:
            return [self._message_row(row) for row in conn.execute(
                "SELECT * FROM job_followers WHERE job_id=? ORDER BY at,follower_kind,follower_ref", (job_id,))]

    def report_targets(self, job_id):
        """Messages the completion report of ``job_id`` goes to (R-10-13): the job's own
        intake message, messages that rode it at intake, and those of jobs merged into
        it after S1 (followed transitively)."""
        out, seen, todo = {}, set(), [job_id]
        with self.connection() as conn:
            while todo:
                current = todo.pop(0)
                if current in seen:
                    continue
                seen.add(current)
                for row in conn.execute("SELECT * FROM intake_messages WHERE job_id=? AND outcome IN "
                                        "('created','joined') ORDER BY at,message_id", (current,)):
                    out.setdefault(row["message_id"], {"message_id": row["message_id"], "via": current,
                                                       **json.loads(row["data"])})
                for row in conn.execute("SELECT * FROM job_followers WHERE job_id=? AND follower_kind='job' "
                                        "ORDER BY at,follower_ref", (current,)):
                    todo.append(row["follower_ref"])
        return list(out.values())

    def report_root(self, job_id):
        """The job whose result answers ``job_id``'s posts (WP-M2-07B): the job itself, or,
        when S1 merged it into a leader (``claim_dedupe_key``), that leader, followed
        transitively. The inverse of the follower walk in ``report_targets``."""
        current, seen = job_id, set()
        with self.connection() as conn:
            while current not in seen:
                seen.add(current)
                row = conn.execute("SELECT job_id FROM job_followers WHERE follower_kind='job' AND follower_ref=? "
                                   "ORDER BY at,job_id LIMIT 1", (current,)).fetchone()
                if row is None:
                    break
                current = row["job_id"]
        return current

    def intake(self, job_id, payload, *, kind="question", type=None, lane=None, query_key=None,
               message_id=None, follower=None, existing=False, join=True):
        """Create a QUEUED job unless the message or the query is already handled.

        One IMMEDIATE transaction decides, in this order:
        1. ``message_id`` already recorded -> ``seen`` (R-3-6; no job);
        2. ``existing`` (the caller found a live page) -> ``duplicate`` (no job);
        3. ``join`` and a pending job of the same kind with the same ``query_key``
           -> ``joined`` (the message becomes a report target of that job; no job);
        4. otherwise the job is created and queued -> ``created``.
        ``follower``: reply-routing data stored with the message (IDs only, never text).
        Returns {"outcome", "job", "message"} (``message``: the earlier record when seen).
        """
        if kind not in self._KINDS:
            raise ValueError("Unknown job kind")
        data = dict(follower or {})
        with self.transaction() as conn:
            at = self.clock()
            if message_id is not None:
                row = conn.execute("SELECT * FROM intake_messages WHERE message_id=?", (message_id,)).fetchone()
                if row is not None:
                    job = (conn.execute("SELECT * FROM jobs WHERE id=?", (row["job_id"],)).fetchone()
                           if row["job_id"] else None)
                    return {"outcome": "seen", "job": dict(job) if job else None, "message": self._message_row(row)}

            # WP-M2-07B: the caller's reserved job ID already used = a retry (entry recovery).
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is not None:
                known = (conn.execute("SELECT * FROM intake_messages WHERE message_id=?", (message_id,)).fetchone()
                         if message_id is not None else None)
                return {"outcome": "seen", "job": dict(row), "message": self._message_row(known) if known else None}

            def record(outcome, target):
                if message_id is not None:
                    conn.execute("INSERT INTO intake_messages(message_id,job_id,outcome,data,at) VALUES(?,?,?,?,?)",
                                 (message_id, target, outcome, canonical_json(data), at))

            if existing:
                record("duplicate", None)
                return {"outcome": "duplicate", "job": None, "message": None}
            if join and query_key is not None:
                marks = ",".join("?" for _ in self.PENDING_STATES)
                row = conn.execute(f"SELECT * FROM jobs WHERE query_key=? AND kind=? AND state IN ({marks}) "
                                   "ORDER BY created_at,id LIMIT 1",
                                   (query_key, kind, *self.PENDING_STATES)).fetchone()
                if row is not None:
                    record("joined", row["id"])
                    self._event(conn, row["id"], "joined", via="intake", with_message=message_id is not None)
                    return {"outcome": "joined", "job": dict(row), "message": None}
            lane = lane or self.lane_resolver(kind, type)
            atomic_write_json(self.workspace(job_id) / "input.json", payload)
            conn.execute("INSERT INTO jobs(id,kind,state,type,lane,input,created_at,updated_at,query_key) "
                         "VALUES(?,?,'RECEIVED',?,?,?,?,?,?)",
                         (job_id, kind, type, lane, canonical_json(payload), at, at, query_key))
            self._event(conn, job_id, "received")
            self._transition(conn, job_id, "RECEIVED", "QUEUED")
            record("created", job_id)
            job = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            return {"outcome": "created", "job": dict(job), "message": None}

    def claim_dedupe_key(self, job_id, key):
        """After S1 (R-10-13): ride an earlier pending job holding ``key``, or hold it.

        In one transaction: when another pending job holds ``key`` this job is
        added to its followers and that job is returned; otherwise this job
        records ``key`` and None is returned."""
        if not key:
            return None
        with self.transaction() as conn:
            marks = ",".join("?" for _ in self.PENDING_STATES)
            row = conn.execute(f"SELECT * FROM jobs WHERE dedupe_key=? AND id!=? AND state IN ({marks}) "
                               "ORDER BY created_at,id LIMIT 1", (key, job_id, *self.PENDING_STATES)).fetchone()
            if row is not None:
                self._add_follower(conn, row["id"], "job", job_id, {})
                self._event(conn, row["id"], "joined", via="dedupe_key", job=job_id)
                return dict(row)
            conn.execute("UPDATE jobs SET dedupe_key=?,updated_at=? WHERE id=?", (key, self.clock(), job_id))
            return None

    def relane(self, job_id, type_id, *, kind=None):
        """Re-decide the lane once S1 fixed the type (REQ §10.4), optionally with a new
        kind (refresh). Guarded on a state whose lane still matters, in one
        transaction; returns the lane, or None when the job is past those states."""
        if kind is not None and kind not in self._KINDS:
            raise ValueError("Unknown job kind")
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None or row["state"] not in self.RELANE_STATES:
                return None
            new_kind = kind or row["kind"]
            lane = self.lane_resolver(new_kind, type_id)
            changed = conn.execute("UPDATE jobs SET type=?,lane=?,kind=?,updated_at=? WHERE id=? AND state=?",
                                   (type_id, lane, new_kind, self.clock(), job_id, row["state"])).rowcount == 1
            if changed and (row["lane"], row["type"], row["kind"]) != (lane, type_id, new_kind):
                self._event(conn, job_id, "relaned", source=row["lane"], target=lane, type=type_id, job_kind=new_kind)
            return lane if changed else None
