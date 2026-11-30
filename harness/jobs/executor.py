"""Restartable stage execution, durable routing and bounded retries."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta
import re
import sys
import threading
import time

from harness.errors import GateBlocked, PermanentError, TransientError
from harness.util import atomic_write_json, canonical_json, read_json
from . import faults


class LeaseLost(RuntimeError):
    """Execution must stop when this worker no longer owns the job."""


def _log_error(db, job_id, kind, exc, **data):
    """An operational exception to stderr (the worker's err) and, best effort, to the job's events.

    GATE_BOUNDARY (D-113): before this, a heartbeat or worker-thread exception left no trace
    until the worker process ended. The DB write may fail for the same reason as the
    exception itself; stderr always gets the line.
    """
    detail = {**data}
    if exc is not None:
        detail.update(type=type(exc).__name__, message=str(exc)[:500])
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        print(f"[{stamp}] {kind} {job_id} {canonical_json(detail)}", file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001 - logging must not raise
        pass
    try:
        db.event(job_id, kind, **detail)
    except Exception as log_exc:  # noqa: BLE001
        try:
            print(f"[{stamp}] {kind}_event_failed {job_id} {type(log_exc).__name__}: {log_exc}",
                  file=sys.stderr, flush=True)
        except Exception:  # noqa: BLE001
            pass


# WP-M2-07B: stages that may stop the job to ask the user (D-33 scene 1, `_wait_user`).
# The stage writes its question to `<workspace>/clarify/request.json`; the job moves to
# WAITING_USER and the stage stays unfinished, so the resume after the answer runs it again.
WAIT_USER_STAGES = frozenset({"S1"})


class StageContext:
    def __init__(self, executor, job_id, stage, generation):
        self._executor = executor
        self.job_id = job_id
        self.stage = stage
        self.workspace = executor.db.workspace(job_id)
        self.input = read_json(self.workspace / "input.json")
        self.services = executor.services
        self.clock = executor.db.clock
        self._generation = generation
        self._memo_lock = threading.RLock()

    def outputs(self, stage: str) -> dict:
        row = self._executor.db.stages(self.job_id).get(stage)
        if row is None or row["status"] != "COMPLETED":
            raise KeyError(f"Stage {stage} has no completed output")
        return read_json(self.workspace / row["output_path"])

    def memo(self, key, fn):
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", key):
            raise ValueError("Memo key must be a safe file name")
        path = self.workspace / "stages" / self.stage / "memo" / f"{key}.json"
        with self._memo_lock:
            self._executor.check_lease(self.job_id)
            if path.exists():
                record = read_json(path)
                if record["generation"] == self._generation:
                    return record["value"]
            result = fn()
            self._executor.check_lease(self.job_id)
            # Envelope prevents stale model results after goto/explicit redo.
            atomic_write_json(path, {"generation": self._generation, "value": result})
            return result

    def checkpoint(self, name):
        self._executor.check_lease(self.job_id)
        faults.maybe_fail(self.stage, name)


class Executor:
    def __init__(self, db, pipeline, services, *, retry_delay=None, sleep=time.sleep,
                 heartbeat_interval=5, heartbeat_retries=6):
        self.db = db
        self.pipeline = list(pipeline.items() if isinstance(pipeline, dict) else pipeline)
        self.names = [name for name, _ in self.pipeline]
        if (not self.names or len(set(self.names)) != len(self.names)
                or any(not re.fullmatch(r"S(?:[0-9]|1[0-2])", name) for name in self.names)
                or self.names != sorted(self.names, key=lambda name: int(name[1:]))
                or any(not callable(fn) for _, fn in self.pipeline)):
            raise ValueError("Pipeline must contain unique ordered S0..S12 functions")
        self.services = services
        self.retry_limit = services.config["jobs"]["retry_limit"]
        self.retry_delay = retry_delay or (lambda retry: min(300, 2 ** (retry - 1)))
        self.sleep = sleep
        self.heartbeat_interval = heartbeat_interval
        # GATE_BOUNDARY (D-113): consecutive heartbeat exceptions tolerated before the lease is given up.
        self.heartbeat_retries = max(1, int(heartbeat_retries))
        self.owner = None
        self._heartbeat_error = None

    def check_lease(self, job_id):
        if self._heartbeat_error:
            raise LeaseLost("Heartbeat failed") from self._heartbeat_error
        job = self.db.get(job_id)
        if not job or job["owner"] != self.owner or job["state"] not in {"RUNNING", "PUBLISHING"}:
            raise LeaseLost("Job ownership changed")

    @contextmanager
    def _heartbeat(self, job_id):
        stop = threading.Event()
        self._heartbeat_error = None

        def tick():
            # GATE_BOUNDARY (D-113): a transient DB exception ("database is locked" past
            # busy_timeout) no longer ends the heartbeat at once. It is logged to stderr and
            # as an event, and the heartbeat is retried; the lease is given up only after
            # ``heartbeat_retries`` consecutive exceptions. Lost ownership (the UPDATE
            # matches no row) still ends it at once.
            failures = 0
            while not stop.wait(self.heartbeat_interval):
                try:
                    owned = self.db.heartbeat(job_id, self.owner)
                except Exception as exc:  # noqa: BLE001 - retried, then surfaced via check_lease
                    failures += 1
                    final = failures >= self.heartbeat_retries
                    _log_error(self.db, job_id, "heartbeat_error", exc, attempt=failures,
                               limit=self.heartbeat_retries, gave_up=final)
                    if final:
                        self._heartbeat_error = exc
                        return
                    continue
                if not owned:
                    self._heartbeat_error = LeaseLost("Job ownership changed")
                    return
                if failures:
                    _log_error(self.db, job_id, "heartbeat_recovered", None, after=failures)
                failures = 0

        thread = threading.Thread(target=tick, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()

    def _owned(self, conn, job_id):
        row = conn.execute("SELECT * FROM jobs WHERE id=? AND owner=?", (job_id, self.owner)).fetchone()
        if row is None or row["state"] not in {"RUNNING", "PUBLISHING"}:
            raise LeaseLost("Job ownership changed")
        return row

    def _start(self, job_id, stage):
        with self.db.transaction() as conn:
            self._owned(conn, job_id)
            conn.execute("INSERT INTO stage_runs(job_id,stage,status,started_at,attempt) "
                         "VALUES(?,?,'RUNNING',?,1) ON CONFLICT(job_id,stage) DO UPDATE SET "
                         "status='RUNNING',started_at=excluded.started_at,finished_at=NULL,attempt=attempt+1",
                         (job_id, stage, self.db.clock()))
            row = conn.execute("SELECT * FROM stage_runs WHERE job_id=? AND stage=?", (job_id, stage)).fetchone()
            conn.execute("UPDATE jobs SET current_stage=?,attempts=?,error=NULL,next_attempt_at=NULL,updated_at=? "
                         "WHERE id=? AND owner=?", (stage, row["attempt"], self.db.clock(), job_id, self.owner))
            self.db._event(conn, job_id, "stage_started", stage, attempt=row["attempt"])
            return dict(row)

    def _route_count(self, conn, job_id, target):
        import json
        rows = conn.execute("SELECT data FROM events WHERE job_id=? AND kind='goto' AND id>"
                            "COALESCE((SELECT MAX(id) FROM events WHERE job_id=? AND kind='redo'),0)",
                            (job_id, job_id))
        return sum(json.loads(row["data"])["target"] == target for row in rows)

    def _finish(self, job_id, stage, result):
        target = result.get("_goto")
        repair = result.get("_repair") is True
        if target and not ((stage == "S5" and target == "S3" and result.get("_reason"))
                           or (stage == "S9" and target == "S7" and repair)):
            raise PermanentError("Unsupported stage return or missing shortage reason")
        if target and target not in self.names:
            raise PermanentError("Return target is missing from the pipeline")
        if result.get("_built") and stage != "S10":
            raise PermanentError("Only S10 may mark a job BUILT")
        if result.get("_block") and stage in {"S11", "S12"}:
            raise PermanentError("Publication/reporting cannot return a quality gate result")
        if sum(bool(result.get(key)) for key in ("_goto", "_block", "_built", "_wait_user")) > 1:
            raise PermanentError("Conflicting stage control results")
        if result.get("_wait_user"):
            if stage not in WAIT_USER_STAGES:
                raise PermanentError("Only S1 may stop to ask the user")
            return self._wait_user(job_id, stage, result)
        workspace = self.db.workspace(job_id)
        relative = f"stages/{stage}/output.json"
        # File is durable before the DB references it. Orphan files after a
        # crash are never trusted unless stage_runs says COMPLETED.
        atomic_write_json(workspace / relative, result)
        with self.db.transaction() as conn:
            job = self._owned(conn, job_id)
            conn.execute("UPDATE stage_runs SET status='COMPLETED',output_path=?,finished_at=? "
                         "WHERE job_id=? AND stage=?", (relative, self.db.clock(), job_id, stage))
            self.db._event(conn, job_id, "stage_completed", stage, output_path=relative)
            block = result.get("_block")
            if target:
                section, key = (("quality", "gate_repair_limit") if repair
                                else ("research", "max_s5_s3_returns"))
                count = self._route_count(conn, job_id, target)
                if count < self.services.config[section][key]:
                    self.db._invalidate(conn, job_id, self.names[self.names.index(target):])
                    self.db._event(conn, job_id, "goto", stage, target=target, count=count + 1,
                                   reason=result.get("_reason"), repair=repair)
                    return target
                if repair:
                    block = result.get("_reason") or "Gate repair limit reached"
                else:
                    self.db._event(conn, job_id, "return_limit", stage, target=target)
            if block:
                conn.execute("UPDATE stage_runs SET status='BLOCKED' WHERE job_id=? AND stage=?", (job_id, stage))
                error = {"stage": stage, "type": "GateBlocked", "message": str(block),
                         "attempts": job["attempts"], "retries": max(0, job["attempts"] - 1)}
                self.db._transition(conn, job_id, "RUNNING", "GATE_BLOCKED", owner=self.owner,
                                    error=canonical_json(error))
                self.db._event(conn, job_id, "gate_blocked", stage, reason=str(block))
                conn.execute("UPDATE jobs SET owner=NULL,heartbeat_at=NULL WHERE id=?", (job_id,))
                return "STOP"
            if result.get("_built") or stage == "S10":
                self.db._transition(conn, job_id, "RUNNING", "BUILT", owner=self.owner)
                conn.execute("UPDATE jobs SET owner=NULL,heartbeat_at=NULL WHERE id=?", (job_id,))
                return "STOP"
        return None

    def _wait_user(self, job_id, stage, result):
        """RUNNING -> WAITING_USER; the stage run stays unfinished (status WAITING) and its
        result is kept apart from output.json, so a resume reruns the stage."""
        atomic_write_json(self.db.workspace(job_id) / "stages" / stage / "waiting.json", result)
        with self.db.transaction() as conn:
            self._owned(conn, job_id)
            conn.execute("UPDATE stage_runs SET status='WAITING',finished_at=? WHERE job_id=? AND stage=?",
                         (self.db.clock(), job_id, stage))
            if not self.db._transition(conn, job_id, "RUNNING", "WAITING_USER", owner=self.owner):
                raise LeaseLost("Job ownership changed")
            self.db._event(conn, job_id, "waiting_user", stage, request_id=result.get("request_id"))
            conn.execute("UPDATE jobs SET owner=NULL,heartbeat_at=NULL WHERE id=?", (job_id,))
        return "STOP"

    def _error(self, job_id, stage, exc, attempt):
        transient = isinstance(exc, TransientError)
        retry = transient and attempt <= self.retry_limit
        publishing = stage in {"S11", "S12"}
        delay = self.retry_delay(attempt) if retry else 0
        next_at = (datetime.fromisoformat(self.db.clock()) + timedelta(seconds=delay)).isoformat(timespec="seconds")
        error = {"stage": stage, "type": type(exc).__name__, "message": str(exc),
                 "attempts": attempt, "retries": max(0, attempt - 1)}
        with self.db.transaction() as conn:
            job = self._owned(conn, job_id)
            conn.execute("UPDATE stage_runs SET status=?,finished_at=? WHERE job_id=? AND stage=?",
                         ("RETRY" if retry else "FAILED", self.db.clock(), job_id, stage))
            self.db._event(conn, job_id, "stage_error", stage, **{k: v for k, v in error.items() if k != "stage"}, retry=retry)
            if retry and not publishing:
                target = job["state"]
            elif transient and publishing:
                # R-14-4: exhausted publication stays BUILT for operator action,
                # but is excluded from automatic claims until resume resets it.
                target = "BUILT"
            else:
                target = "GATE_BLOCKED" if isinstance(exc, GateBlocked) else "FAILED"
            # Retry/recovery/failure of publication are operational edges that
            # REQ 10.2's happy-path diagram omits; audit them explicitly.
            self.db._cas(conn, job_id, job["state"], target, owner=self.owner,
                         error=canonical_json(error), next_attempt_at=next_at if retry else None)
            if not retry or publishing:
                conn.execute("UPDATE jobs SET owner=NULL,heartbeat_at=NULL WHERE id=?", (job_id,))
        if retry and not publishing:
            self.sleep(delay)
            return True
        return False

    def execute(self, job):
        job_id = job["id"]
        self.owner = job["owner"]
        with self._heartbeat(job_id):
            index = 0
            while index < len(self.pipeline):
                stage, fn = self.pipeline[index]
                publishing = self.db.get(job_id)["state"] == "PUBLISHING"
                if (publishing and int(stage[1:]) < 11) or (not publishing and int(stage[1:]) >= 11):
                    index += 1
                    continue
                previous = self.db.stages(job_id).get(stage)
                if previous and previous["status"] == "COMPLETED":
                    # Validate the durable output instead of silently accepting
                    # a broken checkpoint or using an orphan output file.
                    try:
                        read_json(self.db.workspace(job_id) / previous["output_path"])
                    except (OSError, ValueError, TypeError) as exc:
                        self._error(job_id, stage, PermanentError(f"Completed output unavailable: {exc}"), previous["attempt"])
                        return
                    index += 1
                    continue
                if previous and previous["status"] in {"RETRY", "FAILED"} and previous["attempt"] > self.retry_limit:
                    self._error(job_id, stage, PermanentError("Stage retry limit exhausted"), previous["attempt"])
                    return
                row = self._start(job_id, stage)
                try:
                    context = StageContext(self, job_id, stage, row["generation"])
                    atomic_write_json(context.workspace / "stages" / stage / "input.json", {
                        "input": context.input,
                        "outputs": {name: context.outputs(name) for name, record in self.db.stages(job_id).items()
                                    if record["status"] == "COMPLETED"},
                    })
                    result = fn(context)
                    if not isinstance(result, dict):
                        raise PermanentError("A stage must return a dictionary")
                    route = self._finish(job_id, stage, result)
                except LeaseLost:
                    raise
                except Exception as exc:
                    if self._error(job_id, stage, exc, row["attempt"]):
                        continue
                    if self.db.get(job_id)["state"] != "BUILT" or row["attempt"] > self.retry_limit:
                        self._failure_report(job_id)
                    return
                if route == "STOP":
                    if self.db.get(job_id)["state"] == "GATE_BLOCKED":
                        self._failure_report(job_id)
                    return
                index = self.names.index(route) if route else index + 1
            with self.db.transaction() as conn:
                current = self._owned(conn, job_id)
                target = "DONE" if current["state"] == "PUBLISHING" else "BUILT"
                self.db._transition(conn, job_id, current["state"], target, owner=self.owner,
                                    error=None, next_attempt_at=None)
                conn.execute("UPDATE jobs SET owner=NULL,heartbeat_at=NULL WHERE id=?", (job_id,))

    def _failure_report(self, job_id):
        from .report import write_report
        write_report(self.db, job_id)
