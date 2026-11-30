"""Worker with atomic claims, orphan recovery and up to N parallel jobs.

``run_once`` processes one job in the calling thread (unchanged M1 behaviour).
``run_until_idle``/``run_forever`` run up to ``parallel`` jobs at once, each in
its own thread with its own ``Executor`` (an executor holds per-job lease
state). The slot count, lanes and fairness are enforced by
``JobDB.claim(policy=...)`` inside one transaction, so several worker
processes together still respect them (REQ §10.3-10.4).
"""

import threading
import traceback

from .executor import Executor, _log_error
from .locks import make_owner
from .scheduler import LanePolicy


class Worker:
    def __init__(self, db, pipeline, services, *, stale_seconds=30, parallel=None, policy=None,
                 **executor_options):
        self.db = db
        self.pipeline = pipeline
        self.services = services
        self.executor_options = executor_options
        self.executor = Executor(db, pipeline, services, **executor_options)
        self.owner = make_owner()
        self.stale_seconds = stale_seconds
        config = services.config
        self.policy = policy if policy is not None else LanePolicy.from_config(config)
        if parallel is None:
            # Configured max_parallel (R-10-5); a config without it keeps 1.
            parallel = config.get("jobs", {}).get("max_parallel", 1)
        if parallel < 1:
            raise ValueError("parallel must be positive")
        self.parallel = parallel
        self.stop_event = threading.Event()
        self._run_lock = threading.Lock()

    def _claim(self, job_id=None, exclude=()):
        return self.db.claim(self.owner, job_id=job_id, policy=self.policy, exclude=exclude)

    def _process(self, executor, job):
        executor.execute(job)
        if job["state"] == "RUNNING":
            # Finish this one job through publication when it built cleanly.
            # Reclaim atomically: another process may already own S11.
            built = self.db.get(job["id"])
            if built["state"] == "BUILT" and built["error"] is None:
                publication = self._claim(job["id"])
                if publication is not None:
                    executor.execute(publication)

    def run_once(self):
        with self._run_lock:
            self.db.recover(self.stale_seconds)
            job = self._claim()
            if job is None:
                return False
            self._process(self.executor, job)
            return True

    def _run_parallel(self, *, until_idle, poll):
        if self.parallel == 1:
            if until_idle:
                count = 0
                while not self.stop_event.is_set() and self.run_once():
                    count += 1
                return count
            while not self.stop_event.is_set():
                if not self.run_once():
                    self.stop_event.wait(poll)
            return None
        finished = threading.Condition()
        running, errors = {}, []
        handled = set()  # distinct jobs; a later publication claim is the same job
        failed = set()   # jobs whose thread raised in this run: not claimed again by this run

        def work(job):
            try:
                self._process(Executor(self.db, self.pipeline, self.services, **self.executor_options), job)
            except BaseException as exc:  # surfaced by the coordinator at the end, as run_once would
                # GATE_BOUNDARY (D-113): one job's exception no longer stops the others from
                # being claimed. It is logged (stderr and the job's events), the job is given
                # back (QUEUED/BUILT) when this worker still owns it -- recover() never takes a
                # job of a live owner -- and this run does not claim it again.
                with finished:
                    errors.append(exc)
                    failed.add(job["id"])
                _log_error(self.db, job["id"], "worker_error", exc,
                           traceback="".join(traceback.format_exception(exc))[-2000:])
                try:
                    self.db.release(job["id"], self.owner, reason=f"{type(exc).__name__}: {exc}"[:300])
                except Exception as release_exc:  # noqa: BLE001 - recover() on the next start
                    _log_error(self.db, job["id"], "release_failed", release_exc)
            finally:
                with finished:
                    running.pop(job["id"], None)
                    finished.notify_all()

        with self._run_lock:
            try:
                while not self.stop_event.is_set():
                    self.db.recover(self.stale_seconds)
                    while len(running) < self.parallel and not self.stop_event.is_set():
                        with finished:
                            mine = tuple(running) + tuple(failed)
                        job = self._claim(exclude=mine)
                        if job is None:
                            break
                        thread = threading.Thread(target=work, args=(job,), daemon=True,
                                                  name=f"sfmh-job-{job['id']}")
                        with finished:
                            running[job["id"]] = thread
                        handled.add(job["id"])
                        thread.start()
                    with finished:
                        if not running:
                            if until_idle:
                                break
                        else:
                            # Wake on any job end, or poll for new/retried work.
                            finished.wait(min(poll, 0.2))
                            continue
                    self.stop_event.wait(poll)
            except KeyboardInterrupt:
                # Do not wait for long jobs: daemon threads end with the process
                # and recover() requeues their jobs on the next start (R-10-3).
                raise
            except BaseException:
                self._join(finished, running)
                raise
            self._join(finished, running)
        if errors:
            raise errors[0]
        return len(handled) if until_idle else None

    @staticmethod
    def _join(finished, running):
        with finished:
            threads = list(running.values())
        for thread in threads:
            thread.join()

    def run_until_idle(self, poll=0.05):
        return self._run_parallel(until_idle=True, poll=poll)

    def run_forever(self, poll=1):
        if poll <= 0:
            raise ValueError("poll must be positive")
        self._run_parallel(until_idle=False, poll=poll)

    def stop(self):
        self.stop_event.set()
