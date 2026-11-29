"""Entry adapter state: outbox, message-to-job map and clarifications (one SQLite file).

Kept apart from the job DB (`harness/jobs/db.py` is owned by another WP).
What is stored: Discord message/channel IDs, job IDs, notice texts (only text
the harness itself wrote), clarification options and, for clarifications that
wait before a job exists (correction target / batch estimate), the accepted
event so the job can be created after the answer. Rejected and unsupported
posts never reach this store with their text.

Notice states: pending -> leased -> sent; leased -> pending (failed ack or an
expired lease) or undeliverable (attempt limit). Notice IDs are the send
idempotency keys: INSERT OR IGNORE makes a key produce at most one notice.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
import sqlite3

from harness.util import now_iso

NOTICE_KINDS = ("receipt", "completed", "failed", "clarify", "estimate", "patrol")
NOTICE_STATES = ("pending", "leased", "sent", "undeliverable")
_KEY_RE = re.compile(r"^[A-Za-z0-9._:-]{1,200}$")


def shift(iso: str, seconds: float) -> str:
    return (datetime.fromisoformat(iso) + timedelta(seconds=seconds)).isoformat(timespec="seconds")


def before_or_equal(a: str | None, b: str) -> bool:
    return a is not None and datetime.fromisoformat(a) <= datetime.fromisoformat(b)


class EntryStore:
    def __init__(self, path, *, clock=now_iso, busy_timeout=10000):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        self.busy_timeout = busy_timeout
        with self.connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS messages (
                    message_id TEXT PRIMARY KEY, channel_id TEXT, role TEXT NOT NULL,
                    job_id TEXT, state TEXT NOT NULL, outcome TEXT,
                    created_at TEXT NOT NULL, closed_at TEXT
                );
                CREATE INDEX IF NOT EXISTS messages_job ON messages(job_id);
                CREATE INDEX IF NOT EXISTS messages_open ON messages(state);
                CREATE TABLE IF NOT EXISTS notices (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, reply_to TEXT NOT NULL,
                    channel_id TEXT, text TEXT NOT NULL, job_id TEXT, clarification_id TEXT,
                    state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
                    lease_until TEXT, next_attempt_at TEXT, discord_message_id TEXT,
                    last_error TEXT, created_at TEXT NOT NULL, sent_at TEXT, updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS notices_state ON notices(state, created_at);
                CREATE TABLE IF NOT EXISTS clarifications (
                    id TEXT PRIMARY KEY, scene TEXT NOT NULL, message_id TEXT NOT NULL,
                    channel_id TEXT, job_id TEXT, request_id TEXT, notice_id TEXT,
                    discord_message_id TEXT, options TEXT NOT NULL DEFAULT '[]',
                    payload TEXT, state TEXT NOT NULL, deadline TEXT NOT NULL, answer TEXT,
                    created_at TEXT NOT NULL, closed_at TEXT,
                    UNIQUE(job_id, request_id)
                );
                CREATE INDEX IF NOT EXISTS clar_discord ON clarifications(discord_message_id);
                CREATE INDEX IF NOT EXISTS clar_open ON clarifications(state, deadline);
            """)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(messages)")}
            for column in ("reserved_job_id", "claimed_at", "payload"):
                if column not in columns:
                    conn.execute(f"ALTER TABLE messages ADD COLUMN {column} TEXT")

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.path, timeout=self.busy_timeout / 1000)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={int(self.busy_timeout)}")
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

    # ------------------------------------------------------------ messages

    def claim_message(self, message_id, *, role, channel_id=None, state="open", job_id=None,
                      outcome=None) -> bool:
        """Insert the message row; False when the message ID is already known."""
        with self.transaction() as conn:
            changed = conn.execute(
                "INSERT OR IGNORE INTO messages(message_id,channel_id,role,job_id,state,outcome,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (message_id, channel_id, role, job_id, state, outcome, self.clock())).rowcount
            return changed == 1

    def begin_message(self, message_id, *, channel_id, reserved_job_id, event, takeover_seconds):
        """Write the 「受付中」 (creating) record of an accepted post before any job work.

        The row keeps a job ID chosen in advance and the accepted event, so the work can
        be redone after a crash under the same job ID (never a second job). Returns
        (row, mine): `mine` is True when this caller inserted the row, or took over a
        creating row whose claim is older than `takeover_seconds` (its owner crashed).
        A creating row claimed more recently belongs to a call still in flight.
        """
        now = self.clock()
        with self.transaction() as conn:
            inserted = conn.execute(
                "INSERT OR IGNORE INTO messages(message_id,channel_id,role,state,reserved_job_id,claimed_at,"
                "payload,created_at) VALUES(?,?,'submit','creating',?,?,?,?)",
                (message_id, channel_id, reserved_job_id, now, json.dumps(event, ensure_ascii=False), now)).rowcount
            row = dict(conn.execute("SELECT * FROM messages WHERE message_id=?", (message_id,)).fetchone())
            if inserted:
                return row, True
            if row["state"] != "creating" or not before_or_equal(row["claimed_at"] or row["created_at"],
                                                                  shift(now, -takeover_seconds)):
                return row, False
            taken = conn.execute("UPDATE messages SET claimed_at=? WHERE message_id=? AND state='creating' "
                                 "AND claimed_at IS ?", (now, message_id, row["claimed_at"])).rowcount == 1
            row["claimed_at"] = now
            return row, taken

    def stale_creating(self, takeover_seconds):
        """Creating rows whose claim is older than the takeover window (for the sweep)."""
        cutoff = shift(self.clock(), -takeover_seconds)
        with self.connection() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM messages WHERE state='creating'")]
        return [r for r in rows if before_or_equal(r["claimed_at"] or r["created_at"], cutoff)]

    def update_message(self, message_id, **fields):
        allowed = {"job_id", "state", "outcome", "closed_at"}
        if not fields or not fields.keys() <= allowed:
            raise ValueError("Invalid message update")
        if fields.get("state") == "closed" and "closed_at" not in fields:
            fields["closed_at"] = self.clock()
        sql = "UPDATE messages SET " + ",".join(f"{k}=?" for k in fields)
        if fields.get("state") not in (None, "creating"):
            sql += ",payload=NULL"  # the accepted event is only kept while 「受付中」
        sql += " WHERE message_id=?"
        with self.transaction() as conn:
            return conn.execute(sql, (*fields.values(), message_id)).rowcount == 1

    def close_message_if_open(self, message_id, outcome) -> bool:
        """Atomically close an open message; False when someone else closed it first."""
        with self.transaction() as conn:
            return conn.execute(
                "UPDATE messages SET state='closed',outcome=?,closed_at=? WHERE message_id=? AND state='open'",
                (outcome, self.clock(), message_id)).rowcount == 1

    def message(self, message_id):
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM messages WHERE message_id=?", (message_id,)).fetchone()
            return dict(row) if row else None

    def messages_for_job(self, job_id):
        with self.connection() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM messages WHERE job_id=? ORDER BY created_at,rowid", (job_id,))]

    def open_job_messages(self):
        with self.connection() as conn:
            return [dict(r) for r in conn.execute(
                "SELECT * FROM messages WHERE state='open' AND job_id IS NOT NULL ORDER BY created_at,rowid")]

    # ------------------------------------------------------------- notices

    def add_notice(self, key, *, kind, reply_to, text, channel_id=None, job_id=None,
                   clarification_id=None) -> bool:
        """Create the notice once per key. False when the key already exists."""
        if not _KEY_RE.match(key or ""):
            raise ValueError("notice key must match [A-Za-z0-9._:-]{1,200}")
        if kind not in NOTICE_KINDS:
            raise ValueError("unknown notice kind")
        if not reply_to:
            raise ValueError("notice needs a reply_to message ID")
        at = self.clock()
        with self.transaction() as conn:
            return conn.execute(
                "INSERT OR IGNORE INTO notices(id,kind,reply_to,channel_id,text,job_id,clarification_id,"
                "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (key, kind, str(reply_to), channel_id, text, job_id, clarification_id, at, at)).rowcount == 1

    def notice(self, key):
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM notices WHERE id=?", (key,)).fetchone()
            return dict(row) if row else None

    def notices(self, state=None):
        with self.connection() as conn:
            if state is None:
                rows = conn.execute("SELECT * FROM notices ORDER BY created_at,rowid")
            else:
                rows = conn.execute("SELECT * FROM notices WHERE state=? ORDER BY created_at,rowid", (state,))
            return [dict(r) for r in rows]

    def lease(self, *, limit, lease_seconds, max_attempts, ids=None):
        """Lease deliverable notices (pending and due, or leased with an expired lease).

        Each lease counts as one attempt. A notice whose attempts reached the
        limit when its lease expires becomes undeliverable instead.
        """
        now = self.clock()
        until = shift(now, lease_seconds)
        leased = []
        with self.transaction() as conn:
            if ids is not None:
                marks = ",".join("?" for _ in ids) or "''"
                rows = conn.execute(f"SELECT * FROM notices WHERE id IN ({marks}) ORDER BY created_at,rowid",
                                    list(ids)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM notices WHERE state IN ('pending','leased') "
                                    "ORDER BY created_at,rowid").fetchall()
            for row in rows:
                if len(leased) >= limit:
                    break
                state = row["state"]
                if state == "leased" and not before_or_equal(row["lease_until"], now):
                    continue
                if state == "pending" and row["next_attempt_at"] and not before_or_equal(row["next_attempt_at"], now):
                    continue
                if state not in ("pending", "leased"):
                    continue
                if row["attempts"] >= max_attempts:
                    conn.execute("UPDATE notices SET state='undeliverable',lease_until=NULL,updated_at=?,"
                                 "last_error=COALESCE(last_error,'lease expired') WHERE id=? AND state=?",
                                 (now, row["id"], state))
                    continue
                conn.execute("UPDATE notices SET state='leased',attempts=attempts+1,lease_until=?,"
                             "next_attempt_at=NULL,updated_at=? WHERE id=? AND state=?",
                             (until, now, row["id"], state))
                leased.append(dict(conn.execute("SELECT * FROM notices WHERE id=?", (row["id"],)).fetchone()))
        return leased

    def ack(self, key, *, ok, discord_message_id=None, error=None, attempt=None,
            max_attempts, backoff=(0,)) -> str:
        """Record a send result. Returns the outcome label (never raises for unknown IDs)."""
        now = self.clock()
        with self.transaction() as conn:
            row = conn.execute("SELECT * FROM notices WHERE id=?", (key,)).fetchone()
            if row is None:
                return "unknown"
            if row["state"] == "sent":
                return "already_sent"
            if ok:
                # A late success is still the truth: the message is in Discord.
                conn.execute("UPDATE notices SET state='sent',discord_message_id=?,sent_at=?,lease_until=NULL,"
                             "next_attempt_at=NULL,last_error=NULL,updated_at=? WHERE id=?",
                             (discord_message_id, now, now, key))
                if row["clarification_id"] and discord_message_id:
                    conn.execute("UPDATE clarifications SET discord_message_id=? WHERE id=?",
                                 (discord_message_id, row["clarification_id"]))
                return "sent"
            if row["state"] != "leased" or (attempt is not None and attempt != row["attempts"]):
                return "stale"  # the notice was leased again since; ignore the old failure
            message = (str(error) if error else "send failed")[:300]
            if row["attempts"] >= max_attempts:
                conn.execute("UPDATE notices SET state='undeliverable',lease_until=NULL,last_error=?,updated_at=? "
                             "WHERE id=?", (message, now, key))
                return "undeliverable"
            delay = backoff[min(row["attempts"] - 1, len(backoff) - 1)] if backoff else 0
            conn.execute("UPDATE notices SET state='pending',lease_until=NULL,next_attempt_at=?,last_error=?,"
                         "updated_at=? WHERE id=?", (shift(now, delay), message, now, key))
            return "retry"

    # ------------------------------------------------------- clarifications

    def add_clarification(self, clar_id, *, scene, message_id, deadline, channel_id=None, job_id=None,
                          request_id=None, options=(), payload=None) -> bool:
        with self.transaction() as conn:
            return conn.execute(
                "INSERT OR IGNORE INTO clarifications(id,scene,message_id,channel_id,job_id,request_id,options,"
                "payload,state,deadline,created_at) VALUES(?,?,?,?,?,?,?,?,'open',?,?)",
                (clar_id, scene, message_id, channel_id, job_id, request_id,
                 json.dumps(list(options), ensure_ascii=False),
                 None if payload is None else json.dumps(payload, ensure_ascii=False, sort_keys=True),
                 deadline, self.clock())).rowcount == 1

    def set_clarification_notice(self, clar_id, notice_id):
        with self.transaction() as conn:
            conn.execute("UPDATE clarifications SET notice_id=? WHERE id=?", (notice_id, clar_id))

    @staticmethod
    def _clar(row):
        if row is None:
            return None
        data = dict(row)
        data["options"] = json.loads(data["options"] or "[]")
        data["payload"] = json.loads(data["payload"]) if data["payload"] else None
        return data

    def clarification(self, clar_id):
        with self.connection() as conn:
            return self._clar(conn.execute("SELECT * FROM clarifications WHERE id=?", (clar_id,)).fetchone())

    def clarification_by_discord_message(self, discord_message_id):
        with self.connection() as conn:
            return self._clar(conn.execute(
                "SELECT * FROM clarifications WHERE discord_message_id=? ORDER BY created_at DESC LIMIT 1",
                (str(discord_message_id),)).fetchone())

    def clarifications(self, *, state=None, job_id=None, message_id=None):
        sql, args = "SELECT * FROM clarifications WHERE 1=1", []
        for column, value in (("state", state), ("job_id", job_id), ("message_id", message_id)):
            if value is not None:
                sql += f" AND {column}=?"
                args.append(value)
        with self.connection() as conn:
            return [self._clar(r) for r in conn.execute(sql + " ORDER BY created_at,rowid", args)]

    def close_clarification(self, clar_id, state, answer=None) -> bool:
        """open -> answered/declined/withdrawn, once. Drops the stored event payload."""
        with self.transaction() as conn:
            return conn.execute(
                "UPDATE clarifications SET state=?,answer=?,payload=NULL,closed_at=? WHERE id=? AND state='open'",
                (state, answer, self.clock(), clar_id)).rowcount == 1
