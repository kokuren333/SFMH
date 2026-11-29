"""S4: a claim's numeric payload checked against its own snippets, as MC-2 does (D-100).

    check(claim, texts) -> NumberCheck

The gate's MC-2 drops a claim whose value is not in the original text of its
evidence snippets (D-59) and MC-6 still requires it on the top, so such a claim
can only stop the job. S4 therefore checks the payload when it builds the claim
record, with the gate's own per-value rule (``harness.gate.checks.claim_value_ok``:
the same number matching, the rate as a percentage, a recorded and verbatim
source wording that converts exactly). No other implementation of the rule
exists here; what MC-2 lets through passes here too.

- Main values (``value``, ``ci_low``, ``ci_high``, each arm's ``events`` /
  ``total`` / ``rate``, each labelled quantity): one not in the snippets makes the
  claim unusable; S4 discards it like ``snippet_not_found``
  (reason ``number_not_in_snippet``).
- Side fields the extraction may fill in by itself and whose removal does not
  change what the claim says: ``ci_level``, and an arm's ``rate`` when the arm's
  ``events`` and ``total`` are both in the source (a rate the extraction
  computed from them). One not in the snippets is set to None (F-4: do not fill
  in), and the removal is recorded.

The fields are the ones MC-2 can check: the payload fields of
``claim_number_check`` and the fields a page shows (arms on the top page,
``ci_level`` on the effect figure). A text ``value`` / ``ci`` is skipped as in
MC-2's payload check.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: Removable without changing the claim (the level of the interval, not the interval).
SIDE_FIELDS = ("ci_level",)
REASON = "number_not_in_snippet"


@dataclass
class NumberCheck:
    main: list[str] = field(default_factory=list)          # "numeric.<path>=<value>" not in the snippets
    side: list[tuple[str, Any]] = field(default_factory=list)  # (field, value) to remove

    @property
    def discard(self) -> bool:
        return bool(self.main)


def _values(numeric: dict) -> tuple[list[tuple[str, Any]], list[tuple[str, Any]]]:
    main: list[tuple[str, Any]] = []
    for f in ("value", "ci_low", "ci_high"):
        v = numeric.get(f)
        if v is not None and not isinstance(v, (bool, str)):
            main.append((f"numeric.{f}", v))
    for i, arm in enumerate(numeric.get("arms") or []):
        for f in ("events", "total", "rate"):
            v = (arm or {}).get(f)
            if v is not None and not isinstance(v, (bool, str)):
                main.append((f"numeric.arms.{i}.{f}", v))
    for i, q in enumerate(numeric.get("quantities") or []):
        v = (q or {}).get("value")
        if v is not None and not isinstance(v, bool):
            main.append((f"numeric.quantities.{i}.value", v))
    side = [(f"numeric.{f}", numeric.get(f)) for f in SIDE_FIELDS
            if numeric.get(f) is not None and not isinstance(numeric.get(f), (bool, str))]
    return main, side


def check(claim: dict, texts: list[str]) -> NumberCheck:
    """MC-2's judgement of the claim's numeric payload against ``texts`` (its snippets)."""
    from harness.gate.checks import claim_value_ok  # the gate's rule itself (imported late)
    out = NumberCheck()
    numeric = claim.get("numeric")
    if not isinstance(numeric, dict):
        return out
    main, side = _values(numeric)
    failed = [(path, v) for path, v in main if not claim_value_ok(claim, path, v, texts)]
    for path, v in failed:
        if _derived_rate(numeric, path, failed):
            out.side.append((path.split(".", 1)[1], v))
        else:
            out.main.append(f"{path}={v}")
    for path, v in side:
        if not claim_value_ok(claim, path, v, texts):
            out.side.append((path.split(".", 1)[1], v))
    return out


def _derived_rate(numeric: dict, path: str, failed: list[tuple[str, Any]]) -> bool:
    """An arm's rate not in the source while its events and total are (65/183 -> 0.3552).

    The extraction computed it; the arm keeps the counts the source gives, so the
    rate is a side field to remove, not a reason to discard the claim.
    """
    parts = path.split(".")
    if len(parts) != 4 or parts[1] != "arms" or parts[3] != "rate":
        return False
    arm = (numeric.get("arms") or [])[int(parts[2])] or {}
    bad = {p for p, _v in failed}
    return all(arm.get(f) is not None and f"numeric.arms.{parts[2]}.{f}" not in bad for f in ("events", "total"))


def apply(record: dict, texts: list[str]) -> tuple[NumberCheck, list[dict]]:
    """Check ``record``; remove the side fields not in the snippets (set to None).

    Returns the check and the removed fields as ``[{"field", "value"}]``. The
    caller discards the record when ``check.discard``.
    """
    result = check(record, texts)
    removed = []
    if not result.discard:
        for f, v in result.side:
            parts = f.split(".")
            if len(parts) == 3 and parts[0] == "arms":
                record["numeric"]["arms"][int(parts[1])][parts[2]] = None
            else:
                record["numeric"][f] = None
            removed.append({"field": f, "value": v})
    return result, removed
