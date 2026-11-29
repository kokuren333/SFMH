"""Stage registry S0-S12 (orchestrator-owned, M1_CONTRACTS §5).

`build_pipeline(services)` returns the ordered (stage, function) list the
executor runs. Stage functions live in their WP packages.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from harness import util


class _PersistentMemoCtx:
    """S4 memo that survives the executor's generation bump after S5->S3.

    A return to S3 only adds sources; extraction of an already-extracted
    source version (same S1 output, same prompts) is reused instead of paying
    for the model calls again. Keys are scoped by a hash of the S1 output.
    """

    def __init__(self, ctx):
        self._ctx = ctx
        try:
            s1 = ctx.outputs("S1")
        except KeyError:
            s1 = {}
        scope = hashlib.sha256(util.canonical_json(s1).encode("utf-8")).hexdigest()[:12]
        self._dir = Path(ctx.workspace) / "stages" / ctx.stage / "persist" / scope

    def __getattr__(self, name):
        return getattr(self._ctx, name)

    def memo(self, key, fn):
        path = self._dir / f"{key}.json"
        if path.exists():
            value = util.read_json(path)["value"]
            # keep the executor's generation memo in sync (cheap, no model call)
            return self._ctx.memo(key, lambda: value)
        value = self._ctx.memo(key, fn)
        util.atomic_write_json(path, {"value": value})
        return value


def _s4(ctx):
    from harness.extract import run
    return run(_PersistentMemoCtx(ctx))


def _lazy(module: str, attr: str = "run"):
    def stage(ctx):
        import importlib
        return getattr(importlib.import_module(module), attr)(ctx)
    stage.__name__ = f"{module}.{attr}"
    return stage


def build_pipeline(services=None):
    # WP-M2-05: S1 is followed by the duplicate check and lane re-assignment;
    # later stages are skipped when S1 merged the job (harness.jobs.dedupe).
    from harness.jobs.dedupe import wire
    return wire([
        ("S0", _lazy("harness.jobs.intake")),
        ("S1", _lazy("harness.research.s1_classify")),
        ("S2", _lazy("harness.research.s2_plan")),
        ("S3", _lazy("harness.research.s3_collect")),
        ("S4", _s4),
        ("S5", _lazy("harness.research.s5_sufficiency")),
        ("S6", _lazy("harness.gate.s6_review")),
        ("S7", _lazy("harness.write.s7_write")),
        ("S8", _lazy("harness.gate.s8_review")),
        ("S9", _lazy("harness.gate.s9_gate")),
        ("S10", _lazy("harness.site.s10_build")),
        ("S11", _lazy("harness.publish.s11_publish")),
        ("S12", _lazy("harness.jobs.report")),
    ])
