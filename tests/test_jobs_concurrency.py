"""Parallel workers on fake stages (REQ §10.2-10.4, R-10-1/5/6/7/9/10, WP-M2-04).

Repeated thread and process tests: no double claim, no broken state, the
slot count, lane order, batch limits, model slot limits and serial
publication hold. Stage traces use wall-clock intervals measured inside the
stage functions; each is a subset of the time the job held its slot, so an
overlap count from them never exceeds the true one.

Run with ``-m tests.test_jobs_concurrency <mode> <folder> ...`` as a child
process (see ``main``).
"""

from collections import Counter
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from harness.errors import TransientError
from harness.jobs import JobDB, Worker
from harness.jobs.locks import make_owner
from harness.jobs.scheduler import LanePolicy, LaneResolver
from harness.jobs.states import allowed
from harness.models.slots import SlotPool
from harness.publish.lock import publish_lock
from harness.services import Services
from harness.util import atomic_write_json, new_id, read_json

from tests.test_jobs_lanes import CONFIG, LANES_CONFIG, write_types

STAGES = [f"S{i}" for i in range(13)]


def _append(path, record):
    with Path(path).open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(record) + "\n")
        stream.flush()  # enough: os._exit in the crash test keeps what the OS received


def fake_stage(ctx):
    """Charged effect once (memo), optional transient failure, trace interval."""
    start = time.time()
    options = ctx.input
    ctx.memo("effect", lambda: _append(ctx.workspace / "effects.jsonl", {"stage": ctx.stage}) or {})
    flag = ctx.workspace / f"flaky-{ctx.stage}.done"
    if options.get("flaky") == ctx.stage and not flag.exists():
        flag.touch()
        raise TransientError("injected transient failure")
    if ctx.stage == "S4" and options.get("slots"):
        def call():
            with SlotPool(ctx.services.data_dir, 6, 4).acquire(ctx.job_id):
                begin = time.time()
                time.sleep(0.05)
                _append(ctx.services.data_dir / "slots.jsonl",
                        {"job": ctx.job_id, "start": begin, "end": time.time()})
        threads = [threading.Thread(target=call) for _ in range(options["slots"])]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    if ctx.stage == "S11":
        with publish_lock(ctx.services.data_dir, timeout=60):
            begin = time.time()
            time.sleep(options.get("sleep", 0.01))
            _append(ctx.workspace / "publish.jsonl", {"start": begin, "end": time.time()})
    else:
        time.sleep(options.get("sleep", 0.01))
    ctx.checkpoint("mid")
    _append(ctx.workspace / "trace.jsonl", {"stage": ctx.stage, "start": start, "end": time.time(),
                                            "pid": os.getpid()})
    return {"stage": ctx.stage, **({"_built": True} if ctx.stage == "S10" else {})}


def pipeline():
    return [(stage, fake_stage) for stage in STAGES]


def services(folder):
    return Services(CONFIG, Path(folder))


def read_lines(path):
    path = Path(path)
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def peak(intervals):
    points = sorted([(start, 1) for start, _ in intervals] + [(end, -1) for _, end in intervals],
                    key=lambda item: (item[0], item[1]))
    current = best = 0
    for _, step in points:
        current += step
        best = max(best, current)
    return best


def slot_intervals(db, job_ids, *, publishing=True):
    """Per job: the RUNNING span (S0-S10) and (unless ``publishing=False``) the
    PUBLISHING span (S11-S12)."""
    spans = []
    for job_id in job_ids:
        trace = read_lines(db.workspace(job_id) / "trace.jsonl")
        for phase in ((range(0, 11), range(11, 13)) if publishing else (range(0, 11),)):
            part = [t for t in trace if int(t["stage"][1:]) in phase]
            if part:
                spans.append((min(t["start"] for t in part), max(t["end"] for t in part)))
    return spans


def create(db, kind="question", type_id="cq", **options):
    job_id = new_id("job")
    db.create(job_id, {"text": "並列試験", **options}, kind=kind, type=type_id, queue=True)
    return job_id


def claimed_events(db):
    with db.connection() as conn:
        return [dict(row) for row in conn.execute("SELECT * FROM events WHERE kind='claimed' ORDER BY id")]


# Retry and publication-failure edges the executor audits outside REQ 10.2's diagram.
OPERATIONAL_EDGES = {("RUNNING", "RUNNING"), ("PUBLISHING", "PUBLISHING"), ("PUBLISHING", "BUILT"),
                     ("PUBLISHING", "FAILED"), ("PUBLISHING", "GATE_BLOCKED")}


def replay_ok(db, job_id):
    """Every state change in the append-only log follows from the previous state."""
    state = None
    for event in db.events(job_id):
        data = json.loads(event["data"])
        if event["kind"] == "received":
            state = "RECEIVED"
        elif event["kind"] in {"transition", "claimed", "recovered", "resumed"}:
            if data["source"] != state:
                return False, f"{event['kind']} from {data['source']} while {state}"
            edge = (state, data["target"])
            if event["kind"] == "transition" and not allowed(*edge) and edge not in OPERATIONAL_EDGES:
                return False, f"illegal {state}->{data['target']}"
            state = data["target"]
    return state == db.get(job_id)["state"], f"replayed {state} != {db.get(job_id)['state']}"


class ParallelWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name) / "data"
        resolver = LaneResolver(LANES_CONFIG, types_dir=write_types(Path(self.temp.name) / "types"))
        self.db = JobDB(self.folder, lane_resolver=resolver)

    def worker(self, **options):
        return Worker(self.db, pipeline(), services(self.folder), retry_delay=lambda _: 0, **options)

    def test_three_submitted_together_run_three_wide_and_publish_serially(self):
        jobs = [create(self.db, sleep=0.03) for _ in range(3)]
        self.assertEqual(self.worker().run_until_idle(), 3)
        self.assertEqual({self.db.get(job_id)["state"] for job_id in jobs}, {"DONE"})
        self.assertEqual(peak(slot_intervals(self.db, jobs)), 3)
        publications = [(p["start"], p["end"]) for job_id in jobs
                        for p in read_lines(self.db.workspace(job_id) / "publish.jsonl")]
        self.assertEqual(len(publications), 3)
        self.assertEqual(peak(publications), 1)

    def test_more_jobs_than_slots_never_exceed_three(self):
        jobs = [create(self.db, sleep=0.02, flaky=random.choice(STAGES[1:11])) for _ in range(8)]
        self.assertEqual(self.worker().run_until_idle(), 8)
        self.assertEqual({self.db.get(job_id)["state"] for job_id in jobs}, {"DONE"})
        self.assertEqual(peak(slot_intervals(self.db, jobs)), 3)

    def test_waiting_user_does_not_occupy_a_slot(self):
        parked = [create(self.db, type_id="term") for _ in range(2)]
        owner = make_owner()
        for job_id in parked:
            self.db.claim(owner, job_id=job_id)
            with self.db.transaction() as conn:
                self.db._transition(conn, job_id, "RUNNING", "WAITING_USER", owner=owner)
                conn.execute("UPDATE jobs SET owner=NULL,heartbeat_at=NULL WHERE id=?", (job_id,))
        jobs = [create(self.db, sleep=0.03) for _ in range(3)]
        self.assertEqual(self.worker().run_until_idle(), 3)
        self.assertEqual(peak(slot_intervals(self.db, jobs)), 3)
        self.assertEqual({self.db.get(job_id)["state"] for job_id in parked}, {"WAITING_USER"})

    def test_light_lane_goes_first(self):
        # M2 統括: 重いジョブを長くして、最初の L2 が軽いジョブより先に終わらないようにする
        # （先に終わると、L2 予約枠の規則どおり次の L2 が入るので、試験の前提が時間に依存していた）。
        heavy = [create(self.db, type_id="cq", sleep=0.4) for _ in range(3)]
        light = [create(self.db, type_id="term", sleep=0.03) for _ in range(3)]
        self.worker().run_until_idle()
        order = [event["job_id"] for event in claimed_events(self.db)
                 if json.loads(event["data"])["source"] == "QUEUED"]
        self.assertEqual(order[:2], light[:2])
        self.assertEqual(order[2], heavy[0])      # the reserved L2 slot
        self.assertLess(order.index(light[2]), order.index(heavy[1]))

    def test_batch_at_most_two_and_yields_to_interactive(self):
        batch = [create(self.db, kind="batch_item", sleep=0.06) for _ in range(5)]
        worker = self.worker()
        thread = threading.Thread(target=worker.run_until_idle)
        thread.start()
        deadline = time.monotonic() + 10
        while sum(self.db.get(job_id)["state"] != "QUEUED" for job_id in batch) < 2:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.005)
        light = create(self.db, kind="correction", sleep=0.01)
        thread.join(30)
        self.assertFalse(thread.is_alive())
        self.assertEqual({self.db.get(job_id)["state"] for job_id in batch + [light]}, {"DONE"})
        # M2 統括（D-76）: バッチの 2 枠は実行区間（S0〜S10）で測る。公開（S11〜S12）は公開ロックで
        # 直列の短い段で、BUILT からの公開の着手はレーンの上限の外（負荷で 2 実行＋1 公開が重なりうる）。
        self.assertLessEqual(peak(slot_intervals(self.db, batch, publishing=False)), 2)
        claims = {event["job_id"]: event["id"] for event in claimed_events(self.db)
                  if json.loads(event["data"])["source"] == "QUEUED"}
        received = self.db.events(light)[0]["id"]
        later_batch = [claims[job_id] for job_id in batch if claims[job_id] > received]
        self.assertTrue(later_batch)
        self.assertLess(claims[light], min(later_batch))

    def test_model_slot_limits_hold_across_parallel_jobs(self):
        jobs = [create(self.db, slots=6) for _ in range(3)]
        self.assertEqual(self.worker().run_until_idle(), 3)
        calls = read_lines(self.folder / "slots.jsonl")
        self.assertEqual(len(calls), 18)
        self.assertLessEqual(peak([(c["start"], c["end"]) for c in calls]), 6)
        for job_id in jobs:
            self.assertLessEqual(peak([(c["start"], c["end"]) for c in calls if c["job"] == job_id]), 4)
        self.assertEqual(list((self.folder / "locks" / "model-slots").glob("*.json")), [])


class RepeatedClaimTests(unittest.TestCase):
    """Many claimers at once: every job is taken exactly once (R-10-1)."""

    def run_threads(self, db, policy, count):
        taken, lock = [], threading.Lock()
        barrier = threading.Barrier(count)

        def claimer():
            owner = make_owner()
            barrier.wait(10)
            while True:
                job = db.claim(owner, policy=policy)
                if job is None:
                    return
                with lock:
                    taken.append(job["id"])

        threads = [threading.Thread(target=claimer) for _ in range(count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        return taken

    def test_threads_repeatedly(self):
        wide = LanePolicy.from_config({**CONFIG, "jobs": {"max_parallel": 10_000, "retry_limit": 3}})
        kinds = [("question", "cq"), ("correction", None), ("refresh", None), ("batch_item", None)]
        for round_ in range(12):
            with self.subTest(round=round_), tempfile.TemporaryDirectory() as folder:
                db = JobDB(folder, lane_resolver=LaneResolver(LANES_CONFIG))
                jobs = [create(db, *random.choice(kinds)) for _ in range(25)]
                policy = None if round_ % 3 == 0 else wide
                taken = self.run_threads(db, policy, 8)
                self.assertEqual(len(taken), len(set(taken)))
                counts = Counter(event["job_id"] for event in claimed_events(db))
                self.assertTrue(all(value == 1 for value in counts.values()))
                self.assertEqual(set(counts), set(taken))
                # Under the policy at most 2 batch jobs run (R-10-10); the rest wait.
                batch = [j for j in jobs if db.get(j)["lane"] == "L4"]
                expected = len(jobs) if policy is None else len(jobs) - max(0, len(batch) - 2)
                self.assertEqual(len(taken), expected)

    def test_slot_limit_holds_under_thread_contention(self):
        policy = LanePolicy.from_config(CONFIG)
        for round_ in range(10):
            with self.subTest(round=round_), tempfile.TemporaryDirectory() as folder:
                db = JobDB(folder, lane_resolver=LaneResolver(LANES_CONFIG))
                for _ in range(12):
                    create(db, "correction", None)
                taken = self.run_threads(db, policy, 8)
                self.assertEqual(len(taken), 3)
                self.assertEqual(sum(row["state"] == "RUNNING" for row in db.list()), 3)

    def test_processes_repeatedly(self):
        for round_ in range(3):
            with self.subTest(round=round_), tempfile.TemporaryDirectory() as folder:
                db = JobDB(folder, lane_resolver=LaneResolver(LANES_CONFIG))
                jobs = [create(db, "correction", None) for _ in range(40)]
                labels = [f"p{i}" for i in range(4)]
                children = [subprocess.Popen(child_command("claim", folder, label),
                                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                            for label in labels]
                try:
                    deadline = time.monotonic() + 20
                    while not all((Path(folder) / f"{label}.ready").exists() for label in labels):
                        self.assertLess(time.monotonic(), deadline, "children did not start")
                        time.sleep(0.01)
                    (Path(folder) / "go").touch()
                    for child in children:
                        _, error = child.communicate(timeout=30)
                        self.assertEqual(child.returncode, 0, error.decode("utf-8", "replace"))
                finally:
                    for child in children:
                        if child.poll() is None:
                            child.kill()
                            child.communicate()
                taken = [job_id for label in labels for job_id in read_json(Path(folder) / f"{label}.json")]
                self.assertEqual(Counter(taken), Counter({job_id: 1 for job_id in jobs}))
                counts = Counter(event["job_id"] for event in claimed_events(db))
                self.assertEqual(counts, Counter({job_id: 1 for job_id in jobs}))


class ProcessWorkerTests(unittest.TestCase):
    """Several worker processes, a crash and concurrent cancels on one DB."""

    def test_processes_with_crash_and_cancels_keep_state_consistent(self):
        for round_ in range(2):
            with self.subTest(round=round_), tempfile.TemporaryDirectory() as folder:
                self.check_round(Path(folder))

    def check_round(self, folder):
        db = JobDB(folder, lane_resolver=LaneResolver(LANES_CONFIG))
        kinds = [("question", "cq"), ("correction", None), ("refresh", None), ("batch_item", None)]
        jobs = [create(db, *random.choice(kinds), sleep=0,
                       flaky=random.choice([None, None, *STAGES[1:11]])) for _ in range(12)]
        env = {**os.environ}
        env.pop("SFMH_FAULT", None)
        crash_env = {**env, "SFMH_FAULT": "S5:mid"}
        children = [subprocess.Popen(child_command("worker", str(folder)), env=crash_env if index == 0 else env,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                    for index in range(3)]
        cancelled = set()
        try:
            # Concurrent operator actions: cancel some queued jobs, read status.
            deadline = time.monotonic() + 40
            while any(child.poll() is None for child in children):
                self.assertLess(time.monotonic(), deadline, "workers did not finish")
                queued = [row["id"] for row in db.list() if row["state"] == "QUEUED"]
                if queued and len(cancelled) < 3 and random.random() < 0.3:
                    job_id = random.choice(queued)
                    if db.transition(job_id, "QUEUED", "CANCELLED"):
                        cancelled.add(job_id)
                time.sleep(0.01)
            codes = [child.wait() for child in children]
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
                child.communicate()
        self.assertIn(codes[0], {0, 97})
        self.assertEqual(codes[1:], [0, 0])
        # A crash may leave work for the survivors; a final worker pass drains it.
        if any(db.get(job_id)["state"] not in {"DONE", "CANCELLED"} for job_id in jobs):
            final = subprocess.run(child_command("worker", str(folder)), env=env, capture_output=True, timeout=30)
            self.assertEqual(final.returncode, 0, final.stderr.decode("utf-8", "replace"))
        for job_id in jobs:
            job = db.get(job_id)
            ok, why = replay_ok(db, job_id)
            self.assertTrue(ok, f"{job_id}: {why}")
            self.assertIsNone(job["owner"])
            if job_id in cancelled:
                self.assertEqual(job["state"], "CANCELLED")
                self.assertEqual(db.stages(job_id), {})
                self.assertFalse([e for e in db.events(job_id) if e["kind"] == "claimed"])
                continue
            self.assertEqual(job["state"], "DONE", job)
            runs = db.stages(job_id)
            self.assertEqual({runs[stage]["status"] for stage in STAGES}, {"COMPLETED"})
            effects = Counter(line["stage"] for line in read_lines(db.workspace(job_id) / "effects.jsonl"))
            recovered = any(e["kind"] == "recovered" for e in db.events(job_id))
            self.assertEqual(set(effects), set(STAGES))
            # The memo makes each charged effect happen once; only a job killed
            # between the effect and its memo file may repeat one stage.
            self.assertLessEqual(sum(effects.values()), len(STAGES) + (1 if recovered else 0))
        done = [job_id for job_id in jobs if job_id not in cancelled]
        self.assertLessEqual(peak(slot_intervals(db, done)), 3)
        publications = [(p["start"], p["end"]) for job_id in done
                        for p in read_lines(db.workspace(job_id) / "publish.jsonl")]
        self.assertGreaterEqual(len(publications), len(done))
        self.assertLessEqual(peak(publications), 1)


def child_command(mode, folder, *args):
    return [sys.executable, "-I", "-m", "tests.test_jobs_concurrency", mode, str(folder), *args]


def main():
    mode, folder = sys.argv[1:3]
    folder = Path(folder)
    db = JobDB(folder, lane_resolver=LaneResolver(LANES_CONFIG))
    if mode == "worker":
        Worker(db, pipeline(), services(folder), stale_seconds=0, retry_delay=lambda _: 0,
               heartbeat_interval=0.2).run_until_idle()
    elif mode == "claim":
        label = sys.argv[3]
        policy = LanePolicy.from_config({**CONFIG, "jobs": {"max_parallel": 10_000, "retry_limit": 3}})
        (folder / f"{label}.ready").touch()
        deadline = time.monotonic() + 20
        while not (folder / "go").exists():
            if time.monotonic() > deadline:
                raise TimeoutError("Barrier was not released")
            time.sleep(0.005)
        taken, lock = [], threading.Lock()

        def claimer():
            owner = make_owner()
            while (job := db.claim(owner, policy=policy)) is not None:
                with lock:
                    taken.append(job["id"])

        threads = [threading.Thread(target=claimer) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        atomic_write_json(folder / f"{label}.json", taken)
    else:
        raise ValueError(mode)


if __name__ == "__main__":
    main()
