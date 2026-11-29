"""Durable job budgets; efficacy can never spend reserved harm capacity."""
from __future__ import annotations
import math
from pathlib import Path

from harness import util
from harness.config import load_config
from harness.errors import BudgetExceeded
from .slots import FileMutex


class BudgetLedger:
    def __init__(self, data_dir, config=None):
        self.root = Path(data_dir) / "logs" / "budget"
        self.config = config if config is not None else load_config(util.ROOT / "config/sfmh.toml")

    def _path(self, job_id):
        if not job_id or Path(job_id).name != job_id or any(c in job_id for c in "/\\:"):
            raise ValueError("Invalid job ID")
        return self.root / (job_id + ".json")

    def open(self, job_id, type_id, includes_intervention=False):
        path = self._path(job_id)
        with FileMutex(path.with_suffix(".lock")):
            cfg = self.config["budgets"][type_id]
            active = cfg["harm_scope"] == "always" or (
                cfg["harm_scope"] == "intervention_only" and includes_intervention)
            limits = {"search": cfg["searches"][-1], "fetch": cfg["fetches"][-1]}
            reserved = {k: math.ceil(v * cfg["harm_percent"] / 100) if active else 0 for k, v in limits.items()}
            if path.exists():
                state = util.read_json(path)
                if (state["type_id"], state["includes_intervention"]) != (type_id, includes_intervention):
                    raise ValueError("Cannot change an existing job's budget")
                # THIN_FIX (D-101): a job opened under smaller limits (a redo after the limits became
                # safety valves) gets the configured ones. Limits only ever grow; usage is kept.
                if any(limits[k] > state["limits"].get(k, 0) for k in limits):
                    state.setdefault("limits_history", []).append(
                        {"limits": state["limits"], "reserved": state["reserved"]})
                    state["limits"] = {k: max(limits[k], state["limits"].get(k, 0)) for k in limits}
                    state["reserved"] = {k: max(reserved[k], state["reserved"].get(k, 0)) for k in limits}
                    util.atomic_write_json(path, state)
            else:
                state = {"job_id": job_id, "type_id": type_id,
                         "includes_intervention": includes_intervention, "limits": limits,
                         "harm_percent": cfg["harm_percent"], "harm_scope": cfg["harm_scope"],
                         "reserved": reserved,
                         "used": {k: {"harm": 0, "efficacy": 0, "general": 0} for k in limits},
                         "cache_hits": 0}
                util.atomic_write_json(path, state)
        return state

    def consume(self, job_id, kind, purpose="general"):
        if kind not in {"search", "fetch"} or purpose not in {"harm", "efficacy", "general"}:
            raise ValueError("Invalid budget category or purpose")
        path = self._path(job_id)
        with FileMutex(path.with_suffix(".lock")):
            state = util.read_json(path)
            used = state["used"][kind]
            total = sum(used.values())
            remaining_reserved = max(0, state["reserved"][kind] - used["harm"])
            ceiling = state["limits"][kind] - (remaining_reserved if purpose != "harm" else 0)
            if total >= ceiling:
                raise BudgetExceeded(f"{kind} budget exhausted ({purpose})")
            used[purpose] += 1
            util.atomic_write_json(path, state)

    def count_cache_hit(self, job_id):
        path = self._path(job_id)
        with FileMutex(path.with_suffix(".lock")):
            state = util.read_json(path)
            state["cache_hits"] += 1
            util.atomic_write_json(path, state)

    def report(self, job_id):
        path = self._path(job_id)
        with FileMutex(path.with_suffix(".lock")):
            return util.read_json(path)


class Budget:
    """Bound-job convenience facade for the abbreviated M1 contract."""
    def __init__(self, ledger, job_id):
        self.ledger, self.job_id = ledger, job_id

    def consume(self, kind, purpose="general"):
        return self.ledger.consume(self.job_id, kind, purpose)

    def count_cache_hit(self):
        return self.ledger.count_cache_hit(self.job_id)

    def report(self):
        return self.ledger.report(self.job_id)
