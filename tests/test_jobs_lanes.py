"""Lanes, slot reservation, aging and batch rules (REQ §10.3-10.4, WP-M2-04).

Time is injected through JobDB(clock=...); no test waits for real time.
"""

from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from harness.config import load_config
from harness.jobs import JobDB
from harness.jobs.locks import make_owner
from harness.jobs.scheduler import LanePolicy, LaneResolver
from harness.util import ROOT, atomic_write_text, new_id

LANES_CONFIG = {
    "standard_reserved_slots": 1, "interactive_reserved_slots": 1, "aging_minutes": 30,
    "aging_promotion_lanes": 1, "batch_max_slots": 2, "batch_yields_to": ["L1", "L2", "L3"],
    "L1": {"types": ["term", "daily"], "job_kinds": ["correction", "freshness_scan"], "priority": 1},
    "L2": {"types": ["cq"], "includes_provisional_types": True, "priority": 2},
    "L3": {"job_kinds": ["refresh"], "priority": 3},
    "L4": {"job_kinds": ["batch_child"], "priority": 4},
}
CONFIG = {"jobs": {"max_parallel": 3, "retry_limit": 3}, "lanes": LANES_CONFIG,
          "research": {"max_s5_s3_returns": 2}, "quality": {"gate_repair_limit": 2}}
POLICY = LanePolicy.from_config(CONFIG)


def write_types(folder):
    """Minimal type files: only the fields the lane resolver reads."""
    folder = Path(folder)
    for type_id, lane, status in (("term", "light", "official"), ("daily", "light", "official"),
                                  ("cq", "standard", "official"), ("newtype", "light", "provisional")):
        atomic_write_text(folder / f"{type_id}.toml",
                          f'id = "{type_id}"\nstatus = "{status}"\nlane = "{lane}"\n')
    atomic_write_text(folder / "broken.toml", "id = \n")
    atomic_write_text(folder / "other.toml", 'id = "different"\nlane = "light"\n')
    return folder


def job(lane, minute=0, name=None):
    at = datetime.fromisoformat("2026-01-01T00:00:00+09:00") + timedelta(minutes=minute)
    return {"id": name or new_id("job"), "lane": lane, "created_at": at.isoformat(timespec="seconds")}


def at(minute):
    return (datetime.fromisoformat("2026-01-01T00:00:00+09:00")
            + timedelta(minutes=minute)).isoformat(timespec="seconds")


class ResolverTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.resolve = LaneResolver(LANES_CONFIG, types_dir=write_types(self.temp.name))

    def test_type_definition_lane(self):
        self.assertEqual(self.resolve("question", "term"), "L1")
        self.assertEqual(self.resolve("question", "daily"), "L1")
        self.assertEqual(self.resolve("question", "cq"), "L2")

    def test_job_kind_lane_wins_over_type(self):
        self.assertEqual(self.resolve("correction", "cq"), "L1")
        self.assertEqual(self.resolve("freshness_scan", None), "L1")  # R-10-11
        self.assertEqual(self.resolve("refresh", "term"), "L3")
        self.assertEqual(self.resolve("batch_item", "term"), "L4")

    def test_unreadable_or_provisional_type_is_standard(self):
        for type_id in (None, "", "missing", "broken", "other", "../cq", "Term"):
            with self.subTest(type_id=type_id):
                self.assertEqual(self.resolve("question", type_id), "L2")
        self.assertEqual(self.resolve("question", "newtype"), "L2")

    def test_repository_types_and_config(self):
        resolve = LaneResolver()  # config/sfmh.toml [lanes] and templates/types
        self.assertEqual(resolve("question", "cq"), "L2")
        self.assertEqual(resolve("question", "criteria"), "L2")
        self.assertEqual(resolve("question", "no_such_type_for_test"), "L2")
        self.assertEqual(resolve("correction", None), "L1")
        self.assertEqual(resolve("refresh", None), "L3")
        self.assertEqual(resolve("batch_item", None), "L4")

    def test_configured_initial_values_match_requirements(self):
        config = load_config(ROOT / "config" / "sfmh.toml")
        policy = LanePolicy.from_config(config)
        self.assertEqual((policy.max_parallel, policy.standard_reserved_slots, policy.aging_minutes,
                          policy.aging_promotion_lanes, policy.batch_max_slots,
                          policy.interactive_reserved_slots), (6, 1, 30, 1, 2, 1))
        self.assertEqual((config["models"]["max_parallel"], config["models"]["max_parallel_per_job"]), (12, 6))
        self.assertIsNone(LanePolicy.from_config({"jobs": {"retry_limit": 3}}))


class PolicyTests(unittest.TestCase):
    def pick(self, candidates, active, now=0):
        chosen = POLICY.select(candidates, [{"lane": lane} for lane in active], at(now))
        return chosen and chosen["id"]

    def test_light_before_standard_and_fifo_within_lane(self):
        self.assertEqual(self.pick([job("L2", 0, "a"), job("L1", 5, "b"), job("L1", 6, "c")], []), "b")
        self.assertEqual(self.pick([job("L3", 0, "a"), job("L2", 5, "b")], []), "b")
        self.assertEqual(self.pick([job("L4", 0, "a"), job("L3", 5, "b")], []), "b")

    def test_no_free_slot(self):
        self.assertIsNone(self.pick([job("L1")], ["L1", "L2", "L3"]))

    def test_standard_reserved_slot(self):
        # Two light jobs run; the last slot is held for the waiting L2 job.
        self.assertEqual(self.pick([job("L1", 0, "a"), job("L2", 9, "b")], ["L1", "L1"]), "b")
        # One light job runs: two free slots, one held, so light may still start.
        self.assertEqual(self.pick([job("L1", 0, "a"), job("L2", 9, "b")], ["L1"]), "a")
        # A non-L2 job never takes the held slot, even an aged one.
        self.assertEqual(self.pick([job("L3", 0, "c"), job("L2", 29, "b")], ["L1", "L1"], now=30), "b")
        # An L2 job already running uses the reservation; the slot is open again.
        self.assertEqual(self.pick([job("L1", 0, "a"), job("L2", 9, "b")], ["L2", "L1"]), "a")
        # No L2 waiting: no reservation.
        self.assertEqual(self.pick([job("L1", 0, "a")], ["L1", "L1"]), "a")

    def test_aging_promotes_one_lane_per_period(self):
        policy = POLICY
        old = job("L3", 0, "old")
        self.assertEqual(policy.effective_rank(old, at(29)), 3)
        self.assertEqual(policy.effective_rank(old, at(30)), 2)
        self.assertEqual(policy.effective_rank(old, at(60)), 1)
        self.assertEqual(policy.effective_rank(old, at(600)), 1)
        # After 30 minutes the L3 job ties with L2 and wins by age.
        self.assertEqual(self.pick([old, job("L2", 25, "new")], [], now=30), "old")
        self.assertEqual(self.pick([old, job("L2", 25, "new")], [], now=29), "new")
        # After 60 minutes it ties with L1 and wins by age.
        self.assertEqual(self.pick([old, job("L1", 59, "light")], [], now=60), "old")

    def test_batch_limits_and_yield(self):
        batch = [job("L4", i, f"b{i}") for i in range(4)]
        self.assertEqual(self.pick(batch, []), "b0")
        self.assertEqual(self.pick(batch, ["L4"]), "b0")
        self.assertIsNone(self.pick(batch, ["L4", "L4"]))        # at most 2 batch slots
        self.assertIsNone(self.pick(batch, ["L1", "L4"]))        # keep 1 slot for interactive
        self.assertIsNone(self.pick(batch, ["L1", "L2"]))
        for lane in ("L1", "L2", "L3"):                          # yields to L1-L3 waiting
            with self.subTest(lane=lane):
                waiting = job(lane, 100, "w")
                self.assertEqual(self.pick(batch + [waiting], [], now=100), "w")
                self.assertEqual(self.pick(batch + [waiting], ["L4"], now=100), "w")
        # Aged batch still yields to waiting interactive work.
        self.assertEqual(self.pick([job("L4", 0, "b"), job("L1", 300, "l")], [], now=300), "l")


class ClaimPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.minute, self.second = 0, 0
        resolver = LaneResolver(LANES_CONFIG, types_dir=write_types(Path(self.temp.name) / "types"))
        self.db = JobDB(Path(self.temp.name) / "data", clock=self.clock, lane_resolver=resolver)
        self.owner = make_owner()

    def clock(self):
        # Creation order is the FIFO order within a lane; keep it unambiguous.
        return (datetime.fromisoformat(at(self.minute)) + timedelta(seconds=self.second)).isoformat()

    def make(self, type_id="cq", kind="question"):
        self.second += 1
        job_id = new_id("job")
        self.db.create(job_id, {"text": "試験"}, kind=kind, type=type_id, queue=True)
        return job_id

    def claim(self):
        job_ = self.db.claim(self.owner, policy=POLICY)
        return job_ and job_["id"]

    def finish(self, job_id):
        with self.db.transaction() as conn:
            self.assertTrue(self.db._transition(conn, job_id, "RUNNING", "FAILED", owner=self.owner))
            conn.execute("UPDATE jobs SET owner=NULL WHERE id=?", (job_id,))

    def test_lane_recorded_at_creation_and_in_claim_event(self):
        light, standard, correction = self.make("term"), self.make("cq"), self.make("cq", "correction")
        lanes = {row["id"]: row["lane"] for row in self.db.list()}
        self.assertEqual((lanes[light], lanes[standard], lanes[correction]), ("L1", "L2", "L1"))
        self.claim()
        claimed = [event for event in self.db.events(light) if event["kind"] == "claimed"]
        self.assertEqual(json.loads(claimed[0]["data"])["lane"], "L1")

    def test_light_first_then_reserved_standard(self):
        heavy = [self.make("cq") for _ in range(2)]
        light = [self.make("term") for _ in range(3)]
        order = [self.claim(), self.claim(), self.claim()]
        self.assertEqual(order[:2], light[:2])
        self.assertEqual(order[2], heavy[0])     # reserved L2 slot
        self.assertIsNone(self.claim())          # parallel 3
        self.finish(order[0])
        self.assertEqual(self.claim(), light[2])  # light again once L2 runs

    def test_waiting_user_and_built_do_not_hold_slots(self):
        parked = [self.make("term") for _ in range(3)]
        for job_id in parked:
            self.assertEqual(self.db.claim(self.owner, job_id=job_id, policy=POLICY)["id"], job_id)
        with self.db.transaction() as conn:
            for job_id in parked[:2]:
                self.db._transition(conn, job_id, "RUNNING", "WAITING_USER", owner=self.owner)
            self.db._transition(conn, parked[2], "RUNNING", "BUILT", owner=self.owner)
            conn.execute("INSERT INTO stage_runs(job_id,stage,status) VALUES(?, 'S11', 'FAILED')", (parked[2],))
            conn.execute("UPDATE jobs SET owner=NULL WHERE id IN (?,?,?)", parked)
        fresh = [self.make("term") for _ in range(3)]
        self.assertCountEqual([self.claim() for _ in range(3)], fresh)
        self.assertIsNone(self.claim())

    def test_built_job_published_before_new_work_and_publication_is_single(self):
        first, second = self.make("term"), self.make("term")
        for job_id in (first, second):
            self.db.claim(self.owner, job_id=job_id, policy=POLICY)
            with self.db.transaction() as conn:
                self.db._transition(conn, job_id, "RUNNING", "BUILT", owner=self.owner)
                conn.execute("UPDATE jobs SET owner=NULL WHERE id=?", (job_id,))
        queued = self.make("term")
        self.assertEqual(self.claim(), first)                   # BUILT -> PUBLISHING
        self.assertEqual(self.db.get(first)["state"], "PUBLISHING")
        self.assertEqual(self.claim(), queued)                  # second waits: one publication at a time
        self.assertIsNone(self.db.claim(self.owner, job_id=second, policy=POLICY))

    def test_standard_job_starts_under_light_flood(self):
        """Heavy jobs do not wait forever: reservation bounds the wait (R-10-9 a)."""
        heavy = self.make("cq")
        for tick in range(6):
            self.minute = tick * 10
            for running in [row["id"] for row in self.db.list() if row["state"] == "RUNNING"]:
                self.finish(running)
            for _ in range(4):
                self.make("term")
            while self.claim():
                pass
            if self.db.get(heavy)["state"] != "QUEUED":
                break
        self.assertEqual(self.db.get(heavy)["state"], "RUNNING")
        self.assertEqual(self.minute, 0)

    def test_update_lane_starts_within_aging_bound(self):
        """L3 under a flood of L1 and L2 starts within 2 aging periods (R-10-9 b)."""
        update = self.make("cq", "refresh")
        started_at = None
        for tick in range(20):
            self.minute = tick * 10
            for running in [row["id"] for row in self.db.list() if row["state"] == "RUNNING"]:
                self.finish(running)
            for _ in range(3):
                self.make("term")
                self.make("cq")
            while self.claim():
                pass
            if self.db.get(update)["state"] == "RUNNING":
                started_at = self.minute
                break
        self.assertIsNotNone(started_at)
        self.assertGreaterEqual(started_at, 30)
        self.assertLessEqual(started_at, 2 * 30)

    def test_batch_two_slots_and_yields(self):
        batch = [self.make("cq", "batch_item") for _ in range(4)]
        self.assertEqual([self.claim(), self.claim(), self.claim()], batch[:2] + [None])
        light = self.make("term")
        self.finish(batch[0])
        self.assertEqual(self.claim(), light)    # the slot kept for interactive work
        self.assertIsNone(self.claim())          # batch never takes the last free slot
        self.finish(light)
        self.assertEqual(self.claim(), batch[2])

    def test_legacy_claim_without_policy_is_fifo(self):
        heavy, light = self.make("cq"), self.make("term")
        self.assertEqual(self.db.claim(self.owner)["id"], heavy)
        self.assertEqual(self.db.claim(self.owner)["id"], light)


if __name__ == "__main__":
    unittest.main()
