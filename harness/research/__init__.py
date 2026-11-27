"""Research stages S1-S3 and S5 (WP-M1-04). S4 lives in harness.extract (WP-M1-05).

Each module exposes `run(ctx) -> dict` for the stage executor (docs/M1_CONTRACTS.md §4).
"""

from . import s1_classify, s2_plan, s3_collect, s5_sufficiency

STAGES = {
    "S1": s1_classify.run,
    "S2": s2_plan.run,
    "S3": s3_collect.run,
    "S5": s5_sufficiency.run,
}

__all__ = ["STAGES", "s1_classify", "s2_plan", "s3_collect", "s5_sufficiency"]
