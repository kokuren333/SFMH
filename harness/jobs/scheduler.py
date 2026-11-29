"""Lanes and fair job selection (REQ §10.3-10.4, R-10-5/9/10/11, D-13).

Two pure parts, both tested without real time:

* ``LaneResolver`` decides a job's lane once, when the job is created, from
  its kind and type definition (``templates/types/<type>.toml`` field
  ``lane``). Unknown or unreadable types fall back to L2 (REQ §10.4).
* ``LanePolicy.select`` picks the next QUEUED job given the jobs that already
  occupy a slot. ``JobDB.claim`` calls it inside the same IMMEDIATE
  transaction as the guarded update, so the decision and the claim are one
  atomic step across threads and processes (R-10-1).

All numbers come from ``config["jobs"]`` and ``config["lanes"]`` (R-16-6).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import tomllib

from harness.util import ROOT

LANES = ("L1", "L2", "L3", "L4")
FALLBACK_LANE = "L2"  # REQ §10.4: an unreadable type is treated as standard
# Vocabulary of the type files (harness.types.LANES) -> queue lanes.
TYPE_LANES = {"light": "L1", "standard": "L2"}
# REQ §10.1 names the batch child kind ``batch_item``; config/sfmh.toml writes
# ``batch_child``. Both mean the same job kind.
KIND_ALIASES = {"batch_item": "batch_child", "batch": "batch_child"}
# Jobs in these states hold a worker slot. WAITING_USER and BUILT do not (R-10-5).
ACTIVE_STATES = ("RUNNING", "PUBLISHING")


def _rank(lane: str) -> int:
    return LANES.index(lane) + 1 if lane in LANES else LANES.index(FALLBACK_LANE) + 1


def _load_lanes_config(path: Path) -> dict | None:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle).get("lanes")
    except (OSError, ValueError):
        return None


class LaneResolver:
    """Lane of a new job from its kind and type definition (REQ §10.4)."""

    def __init__(self, lanes_config: dict | None = None, *, types_dir=None):
        self.lanes = lanes_config if lanes_config is not None else (
            _load_lanes_config(ROOT / "config" / "sfmh.toml") or {})
        self.types_dir = Path(types_dir) if types_dir is not None else ROOT / "templates" / "types"

    def _kind_lane(self, kind: str) -> str | None:
        kind = KIND_ALIASES.get(kind, kind)
        for lane in LANES:
            if kind in self.lanes.get(lane, {}).get("job_kinds", ()):
                return lane
        return None

    def _type_lane(self, type_id: str | None) -> str:
        if not type_id or not isinstance(type_id, str) or not type_id.replace("_", "").isalnum():
            return FALLBACK_LANE
        try:
            with (self.types_dir / f"{type_id}.toml").open("rb") as handle:
                definition = tomllib.load(handle)
        except (OSError, ValueError):
            return FALLBACK_LANE
        if definition.get("id") != type_id:
            return FALLBACK_LANE
        if definition.get("status") == "provisional" and self.lanes.get("L2", {}).get(
                "includes_provisional_types", True):
            return "L2"
        return TYPE_LANES.get(definition.get("lane"), FALLBACK_LANE)

    def __call__(self, kind: str, type_id: str | None) -> str:
        return self._kind_lane(kind) or self._type_lane(type_id)


@dataclass(frozen=True)
class LanePolicy:
    max_parallel: int
    standard_reserved_slots: int
    interactive_reserved_slots: int
    aging_minutes: int
    aging_promotion_lanes: int
    batch_max_slots: int
    batch_yields_to: tuple[str, ...]
    batch_lane: str = "L4"
    standard_lane: str = "L2"

    def __post_init__(self):
        if self.max_parallel < 1 or self.aging_minutes < 1:
            raise ValueError("max_parallel and aging_minutes must be positive")
        if min(self.standard_reserved_slots, self.interactive_reserved_slots,
               self.aging_promotion_lanes, self.batch_max_slots) < 0:
            raise ValueError("Lane limits must not be negative")

    @classmethod
    def from_config(cls, config: dict) -> "LanePolicy | None":
        """None when the configuration has no [lanes] (legacy FIFO single worker)."""
        lanes = config.get("lanes")
        if not lanes:
            return None
        return cls(
            max_parallel=config["jobs"]["max_parallel"],
            standard_reserved_slots=lanes["standard_reserved_slots"],
            interactive_reserved_slots=lanes["interactive_reserved_slots"],
            aging_minutes=lanes["aging_minutes"],
            aging_promotion_lanes=lanes["aging_promotion_lanes"],
            batch_max_slots=lanes["batch_max_slots"],
            batch_yields_to=tuple(lanes["batch_yields_to"]),
        )

    def effective_rank(self, job: dict, now: str) -> int:
        """Base lane minus one lane per full aging period waited (R-10-9 b)."""
        rank = _rank(job.get("lane"))
        try:
            waited = (datetime.fromisoformat(now) - datetime.fromisoformat(job["created_at"])).total_seconds()
        except (TypeError, ValueError, KeyError):
            waited = 0
        steps = max(0, int(waited // (self.aging_minutes * 60))) * self.aging_promotion_lanes
        return max(1, rank - steps)

    def has_free_slot(self, active: list[dict]) -> bool:
        return len(active) < self.max_parallel

    def select(self, candidates: list[dict], active: list[dict], now: str) -> dict | None:
        """Next job to start, or None.

        ``candidates``: ready QUEUED jobs (dicts with id, lane, created_at and
        optionally seq, the insertion order used to break same-second ties).
        ``active``: jobs holding a slot (state in ACTIVE_STATES, with lane).
        """
        free = self.max_parallel - len(active)
        if free <= 0 or not candidates:
            return None
        waiting_lanes = {job.get("lane") for job in candidates}
        running_standard = sum(job.get("lane") == self.standard_lane for job in active)
        running_batch = sum(job.get("lane") == self.batch_lane for job in active)
        # R-10-9 (a): while L2 waits, keep its reserved slots free of other lanes.
        held_for_standard = (max(0, self.standard_reserved_slots - running_standard)
                             if self.standard_lane in waiting_lanes else 0)
        # R-10-10: batch yields new starts to any waiting L1-L3 job.
        batch_yields = any(lane in self.batch_yields_to for lane in waiting_lanes)
        ordered = sorted(candidates, key=lambda job: (self.effective_rank(job, now), job["created_at"],
                                                       job.get("seq", 0), job["id"]))
        for job in ordered:
            lane = job.get("lane")
            if lane != self.standard_lane and free - held_for_standard <= 0:
                continue
            if lane == self.batch_lane:
                if batch_yields or running_batch >= self.batch_max_slots:
                    continue
                # Always leave the interactive slots free for L1-L2 (R-10-10).
                if free - 1 < self.interactive_reserved_slots:
                    continue
            return job
        return None
