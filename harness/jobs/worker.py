"""One-job-at-a-time worker with atomic claims and orphan recovery."""

import threading

from .executor import Executor
from .locks import make_owner


class Worker:
    def __init__(self, db, pipeline, services, *, stale_seconds=30, **executor_options):
        self.db = db
        self.executor = Executor(db, pipeline, services, **executor_options)
        self.owner = make_owner()
        self.stale_seconds = stale_seconds
        self.stop_event = threading.Event()
        self._run_lock = threading.Lock()

    def run_once(self):
        with self._run_lock:
            self.db.recover(self.stale_seconds)
            job = self.db.claim(self.owner)
            if job is None:
                return False
            self.executor.execute(job)
            if job["state"] == "RUNNING":
                # Finish this one job through publication when it built cleanly.
                # Reclaim atomically: another process may already own S11.
                built = self.db.get(job["id"])
                if built["state"] == "BUILT" and built["error"] is None:
                    publication = self.db.claim(self.owner, job_id=job["id"])
                    if publication is not None:
                        self.executor.execute(publication)
            return True

    def run_until_idle(self):
        count = 0
        while not self.stop_event.is_set() and self.run_once():
            count += 1
        return count

    def run_forever(self, poll=1):
        if poll <= 0:
            raise ValueError("poll must be positive")
        while not self.stop_event.is_set():
            if not self.run_once():
                self.stop_event.wait(poll)

    def stop(self):
        self.stop_event.set()
