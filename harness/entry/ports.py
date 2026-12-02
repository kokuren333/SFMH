"""Injection points between the entry adapter and the job side (Protocols + defaults).

* JobCreator.submit_accepted: the ONE place where an accepted reception result
  becomes a job. Since P2 (WP-M2-07B) the default is WP-M2-05's
  `harness.jobs.entry.DedupeJobCreator` (reception -> intake with the duplicate
  merge, refresh and message-ID idempotency, R-10-12/13/14, R-3-6), under the job
  ID the entry adapter reserved. `IntakeJobCreator` (plain S0 submit) is kept for
  callers that want no duplicate check.
* ClarifyPort: how a running job asks the user to pick one of several
  entity candidates (D-33 scene 1) and receives the answer. S1 raises the request
  (`harness.research.entity_clarify`): it writes `<workspace>/clarify/request.json`
  and the executor moves the job to WAITING_USER.
* Estimator: the batch estimate (R-10-17). M5 implements real unit costs;
  the default says 「未計測」.
* WorkerLauncher: starts the scheduled task that runs the worker.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import csv
import io
import locale
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from typing import Protocol

from harness.util import atomic_write_json, new_id, read_json


@dataclass
class JobOutcome:
    """status: created (new job) / duplicate (existing article, no job) / joined (rides an active job).

    kind: the job kind when the creator knows it ("refresh": the post asked to update the
    existing article at `url`; the receipt says so)."""
    status: str
    job_id: str | None = None
    url: str | None = None
    type: str | None = None
    lane: str | None = None
    notes: list = field(default_factory=list)
    kind: str | None = None

    def __post_init__(self):
        if self.status not in ("created", "duplicate", "joined"):
            raise ValueError("JobOutcome.status must be created, duplicate or joined")
        if self.status in ("created", "joined") and not self.job_id:
            raise ValueError("created/joined outcomes need a job_id")


class JobCreator(Protocol):
    def submit_accepted(self, reception_result, event, *, job_id=None) -> JobOutcome:
        """Create (or find) the job. `job_id`, when given, is the ID reserved by the entry
        adapter before the call: create the job under that ID, and when a job with that ID
        already exists (a retry after a crash) return it instead of creating another."""


def job_text(reception_result, event) -> str:
    """Text handed to S0: the accepted text, or the attachment names for an attachment-only batch."""
    text = (reception_result.text or "").strip()
    if text:
        return reception_result.text
    names = [a.get("filename") for a in reception_result.attachments or [] if a.get("filename")]
    return "一括投入: " + "、".join(names) if names else ""


class IntakeJobCreator:
    """Plain S0 submit without the duplicate check (the P1 default; kept for comparison)."""

    def __init__(self, db):
        self.db = db

    def submit_accepted(self, reception_result, event, *, job_id=None) -> JobOutcome:
        """Same steps as `intake.submit` (validate, new ID, create queued), under the reserved ID."""
        from harness.jobs import intake
        job_id = job_id or new_id("job")
        job = self.db.get(job_id)
        if job is None:
            payload = intake.validate(job_text(reception_result, event))
            try:
                self.db.create(job_id, payload, kind=reception_result.kind or "question", queue=True)
            except sqlite3.IntegrityError:
                pass  # created meanwhile by a concurrent retry of the same message
            job = self.db.get(job_id)
        return JobOutcome("created", job_id=job["id"], type=job.get("type"), lane=job.get("lane"))


def default_job_creator(db, *, config=None, ckg=None) -> JobCreator:
    """P2: WP-M2-05's creator (reception -> intake with the duplicate merge).

    `config`: the sfmh.toml dict (site URL, [dedupe]); read from config/sfmh.toml when not
    given. `ckg`: the canonical CKG, only read (published articles with the same key, related
    articles); opened lazily from `<data>/ckg` without recovery when not given."""
    from harness.jobs.entry import DedupeJobCreator
    if config is None:
        from harness.config import load_config
        from harness.util import ROOT
        config = load_config(ROOT / "config" / "sfmh.toml")
    return DedupeJobCreator(db, ckg=ckg, config=config, ckg_dir=None if ckg is not None else db.data_dir / "ckg")


class ClarifyPort(Protocol):
    def requests(self, db, job: dict) -> list: ...
    def answer(self, db, job_id: str, request_id: str, choice: int, label: str) -> bool: ...
    def withdraw(self, db, job_id: str, request_id: str) -> bool: ...


class FileClarifyPort:
    """Job writes `clarify/request.json` = {request_id, scene: "entity", options: [label, ...]}
    and moves to WAITING_USER. The answer is written to `clarify/answer-<request_id>.json`
    and the job is resumed (WAITING_USER -> QUEUED); a withdrawal cancels it."""

    def requests(self, db, job):
        if job.get("state") != "WAITING_USER":
            return []
        path = db.workspace(job["id"]) / "clarify" / "request.json"
        try:
            data = read_json(path)
        except (OSError, ValueError):
            return []
        if not isinstance(data, dict) or data.get("scene", "entity") != "entity":
            return []
        options = [str(o) for o in data.get("options") or [] if str(o).strip()]
        request_id = str(data.get("request_id") or "").strip()
        if not request_id or len(options) < 2:
            return []
        if (path.parent / f"answer-{request_id}.json").exists():
            return []
        return [{"request_id": request_id, "options": options}]

    def answer(self, db, job_id, request_id, choice, label):
        path = db.workspace(job_id) / "clarify" / f"answer-{request_id}.json"
        atomic_write_json(path, {"request_id": request_id, "choice": choice, "label": label})
        return db.resume(job_id)

    def withdraw(self, db, job_id, request_id):
        job = db.get(job_id)
        return bool(job and job["state"] == "WAITING_USER" and db.transition(job_id, "WAITING_USER", "CANCELLED"))


class Estimator(Protocol):
    def estimate(self, reception_result, event) -> dict: ...


class UnmeasuredEstimator:
    """Counts the items; time and tokens are 「未計測」 until M5 measures unit costs (R-10-17)."""

    def estimate(self, reception_result, event):
        count = len(reception_result.items or [])
        if not count:
            count = len([line for line in (reception_result.text or "").splitlines() if line.strip()])
        if reception_result.attachments:
            count = None  # attachment content is not fetched here; M5 reads it
        return {"count": count, "cost": None}


class WorkerLauncher(Protocol):
    def state(self, task_name: str) -> str: ...
    def start(self, task_name: str) -> None: ...


class DetachedWorkerLauncher:
    """Non-Windows launcher: runs the worker as a detached process, tracked by a pidfile.

    Used on Linux (the ai-server host). state() reports "running" while the
    pidfile's process is alive and "ready" otherwise; there is no scheduler
    entry to be "missing". start() spawns `python -I -m harness worker
    --until-idle` detached, appending to data/entry/worker.log.
    """

    def __init__(self, root, data_dir, popen=subprocess.Popen):
        self.root = Path(root)
        self.data_dir = Path(data_dir)
        self.popen = popen

    @property
    def pidfile(self):
        return self.data_dir / "entry" / "worker.pid"

    def _alive_pid(self):
        try:
            pid = int(self.pidfile.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            return None
        try:
            os.kill(pid, 0)
        except OSError:
            return None
        return pid

    def state(self, task_name):
        return "running" if self._alive_pid() else "ready"

    def start(self, task_name):
        if self._alive_pid():
            return
        entry_dir = self.data_dir / "entry"
        entry_dir.mkdir(parents=True, exist_ok=True)
        with open(entry_dir / "worker.log", "ab") as log:
            proc = self.popen(
                [sys.executable, "-I", "-m", "harness", "worker", "--until-idle",
                 "--data-dir", str(self.data_dir)],
                cwd=str(self.root), stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, start_new_session=True)
        self.pidfile.write_text(str(proc.pid), encoding="ascii")


class SchtasksLauncher:
    """Windows Task Scheduler through schtasks.exe (no PowerShell module needed)."""

    def __init__(self, run=subprocess.run):
        self.run = run

    def state(self, task_name):
        # schtasks prints in the console code page (cp932 on Japanese Windows).
        proc = self.run(["schtasks", "/Query", "/TN", task_name, "/FO", "CSV", "/NH"], capture_output=True)
        if proc.returncode != 0:
            return "missing"
        out = proc.stdout
        if isinstance(out, bytes):
            out = out.decode(locale.getpreferredencoding(False), errors="replace")
        rows = list(csv.reader(io.StringIO(out.strip())))
        status = rows[0][-1].strip() if rows and rows[0] else ""
        return "running" if status.lower() in {"running", "実行中"} else "ready"

    def start(self, task_name):
        proc = self.run(["schtasks", "/Run", "/TN", task_name], capture_output=True)
        if proc.returncode != 0:
            raise RuntimeError("schtasks /Run failed")

