"""The budget table before THIN_FIX (REQ §6.5's initial values), for tests of the mechanisms.

D-101 turned the budgets into safety valves (config/sfmh.toml): a normal plan never reaches
them. Tests of the budget *mechanisms* (harm reservation, truncation on exhaustion, the S2
total cap, parallel consumers) need limits a fixture can reach, so they run on a copy of the
configuration with the old table. The values the harness runs with are checked by
tests/test_thinfix_budget.py.
"""

from __future__ import annotations

import copy

from .helpers import CONFIG

OLD_BUDGETS = {
    "cq": ([10, 15], [15, 20]),
    "disease": ([8, 10], [10, 14]),
    "drug": ([6, 10], [8, 12]),
    "criteria": ([5, 8], [6, 10]),
    "test": ([6, 8], [8, 10]),
    "paper": ([3, 5], [4, 8]),
    "daily": ([4, 6], [5, 8]),
    "term": ([2, 3], [2, 4]),
}


def small_budget_config(config: dict | None = None) -> dict:
    """A copy of the configuration with the old (REQ §6.5) budget table."""
    out = copy.deepcopy(config if config is not None else CONFIG)
    for type_id, (searches, fetches) in OLD_BUDGETS.items():
        out["budgets"][type_id]["searches"] = list(searches)
        out["budgets"][type_id]["fetches"] = list(fetches)
    return out


SMALL_CONFIG = small_budget_config()
