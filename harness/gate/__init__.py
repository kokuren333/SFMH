"""Quality gate (WP-M1-06): S6/S8 reviews, machine checks MC-1..16, S9 gate, repairs.

    from harness.gate import run_checks
    results = run_checks(article, draft, rendered, ckg_view, cache, biblio, job_record)

Stage functions: ``harness.gate.s6_review.run``, ``harness.gate.s8_review.run``,
``harness.gate.s9_gate.run``.
"""

from .checks import blocking_failures, run_checks
from .repair import block_reason, build_repairs

__all__ = ["run_checks", "blocking_failures", "build_repairs", "block_reason"]
