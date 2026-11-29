from concurrent.futures import ThreadPoolExecutor
import multiprocessing
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest

from harness import util
from harness.config import load_config
from harness.errors import BudgetExceeded
from harness.models.budget import BudgetLedger
from harness.models.slots import SlotPool

ROOT = Path(__file__).resolve().parents[1]


def _process_slot_worker(root, job, start, cohort, counters, guard):
    start.wait(15)
    with SlotPool(root, 6, 4).acquire(job):
        with guard:
            counters[0] += 1
            counters[1 + job] += 1
            counters[3] = max(counters[3], counters[0])
            counters[4 + job] = max(counters[4 + job], counters[1 + job])
        cohort.wait(20)
        time.sleep(0.10)
        with guard:
            counters[0] -= 1
            counters[1 + job] -= 1


def _abandon_slot(root):
    with SlotPool(root, 1, 1).acquire("job"):
        os._exit(0)


from tests.fixtures_research.budgets import small_budget_config  # noqa: E402


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        # THIN_FIX (D-101): the ledger's mechanisms on the old REQ §6.5 table (reachable limits);
        # the configured safety-valve values are checked in tests/test_thinfix_budget.py.
        self.config = small_budget_config(load_config(ROOT / "config/sfmh.toml"))
        self.ledger = BudgetLedger(self.root, self.config)

    def test_cq_reservation_and_resume(self):
        state = self.ledger.open("job", "cq", True)
        self.assertEqual(state["reserved"], {"search": 5, "fetch": 6})
        for _ in range(10):
            self.ledger.consume("job", "search", "efficacy")
        with self.assertRaises(BudgetExceeded):
            self.ledger.consume("job", "search", "general")
        resumed = BudgetLedger(self.root, self.config)
        resumed.open("job", "cq", True)
        for _ in range(5):
            resumed.consume("job", "search", "harm")
        with self.assertRaises(BudgetExceeded):
            resumed.consume("job", "search", "harm")
        self.assertEqual(sum(resumed.report("job")["used"]["search"].values()), 15)

    def test_harm_spends_reservation_first(self):
        self.ledger.open("job", "cq", True)
        for _ in range(5):
            self.ledger.consume("job", "search", "harm")
        for _ in range(10):
            self.ledger.consume("job", "search", "general")
        with self.assertRaises(BudgetExceeded):
            self.ledger.consume("job", "search", "general")

    def test_conditional_reservation_and_cache(self):
        self.assertEqual(self.ledger.open("no", "daily", False)["reserved"]["search"], 0)
        self.assertEqual(self.ledger.open("yes", "daily", True)["reserved"]["search"], 2)
        self.assertEqual(self.ledger.open("term", "term", False)["reserved"]["fetch"], 0)
        self.ledger.count_cache_hit("no")
        self.assertEqual(self.ledger.report("no")["cache_hits"], 1)
        self.assertEqual(sum(self.ledger.report("no")["used"]["fetch"].values()), 0)
        with self.assertRaises(ValueError):
            self.ledger.open("no", "drug", True)

    def test_parallel_budget_consumers_do_not_lose_updates(self):
        self.ledger.open("job", "cq", True)
        def consume(_):
            try:
                BudgetLedger(self.root, self.config).consume("job", "search", "efficacy")
                return True
            except BudgetExceeded:
                return False
        with ThreadPoolExecutor(16) as pool:
            results = list(pool.map(consume, range(25)))
        self.assertEqual(sum(results), 10)


class SlotTests(unittest.TestCase):
    def test_single_job_hits_its_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            guard = threading.Lock()
            cohort = threading.Barrier(4)
            active, peak = 0, 0
            def work(_):
                nonlocal active, peak
                with SlotPool(directory, 6, 4).acquire("one-job"):
                    with guard:
                        active += 1
                        peak = max(active, peak)
                    cohort.wait(10)
                    time.sleep(0.05)
                    with guard:
                        active -= 1
            with ThreadPoolExecutor(12) as pool:
                list(pool.map(work, range(12)))
            self.assertEqual(peak, 4)

    def test_thread_limits_across_independent_pools(self):
        with tempfile.TemporaryDirectory() as directory:
            guard = threading.Lock()
            cohort = threading.Barrier(6)
            active, peak = {}, {"all": 0}
            def work(index):
                job = index % 3
                with SlotPool(directory, 6, 4).acquire(job):
                    with guard:
                        active[job] = active.get(job, 0) + 1
                        peak[job] = max(peak.get(job, 0), active[job])
                        peak["all"] = max(peak["all"], sum(active.values()))
                    cohort.wait(20)
                    time.sleep(0.04)
                    with guard:
                        active[job] -= 1
            with ThreadPoolExecutor(24) as pool:
                list(pool.map(work, range(36)))
            self.assertLessEqual(peak["all"], 6)
            self.assertEqual(peak["all"], 6)
            self.assertTrue(all(peak[j] <= 4 for j in range(3)))
            self.assertEqual(list((Path(directory) / "locks/model-slots").glob("*.json")), [])

    def test_process_limits(self):
        with tempfile.TemporaryDirectory() as directory:
            ctx = multiprocessing.get_context("spawn")
            start, guard = ctx.Barrier(13), ctx.Lock()
            cohort = ctx.Barrier(6)
            counts = ctx.Array("i", 6)
            processes = [ctx.Process(target=_process_slot_worker, args=(directory, i % 2, start, cohort, counts, guard)) for i in range(12)]
            for process in processes:
                process.start()
            start.wait(15)
            for process in processes:
                process.join(20)
                if process.is_alive():
                    process.terminate()
                    process.join()
                self.assertEqual(process.exitcode, 0)
            self.assertLessEqual(counts[3], 6)
            self.assertLessEqual(counts[4], 4)
            self.assertLessEqual(counts[5], 4)
            self.assertEqual(counts[3], 6)

    def test_actual_dead_process_lease_is_reclaimed(self):
        with tempfile.TemporaryDirectory() as directory:
            process = multiprocessing.get_context("spawn").Process(target=_abandon_slot, args=(directory,))
            process.start()
            process.join(15)
            if process.is_alive():
                process.terminate()
                process.join()
            self.assertEqual(process.exitcode, 0)
            pool = SlotPool(directory, 1, 1)
            self.assertEqual(len(list(pool.root.glob("*.json"))), 1)
            with pool.acquire("job"):
                self.assertEqual(len(list(pool.root.glob("*.json"))), 1)
            self.assertEqual(len(list(pool.root.glob("*.json"))), 0)

    def test_dead_owner_reaped_and_exception_released(self):
        with tempfile.TemporaryDirectory() as directory:
            pool = SlotPool(directory, 1, 1, alive=lambda pid: pid == os.getpid())
            dead = pool.root / "dead.json"
            util.atomic_write_json(dead, {"pid": 2000000000, "host": socket.gethostname(), "job_id": "a"})
            with self.assertRaises(RuntimeError):
                with pool.acquire("a"):
                    self.assertFalse(dead.exists())
                    raise RuntimeError("test")
            with pool.acquire("a"):
                self.assertEqual(len(list(pool.root.glob("*.json"))), 1)
