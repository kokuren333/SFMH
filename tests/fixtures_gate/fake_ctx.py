"""Minimal stage context for calling S6/S8/S9 directly (no job DB)."""

from __future__ import annotations

from pathlib import Path

from harness import util


class FakeCtx:
    def __init__(self, workspace: Path, services, outputs: dict, *, stage: str, job_id: str = "job_00000000000000aa"):
        self.workspace = Path(workspace)
        self.services = services
        self._outputs = outputs
        self.stage = stage
        self.job_id = job_id
        self.input = {"text": "質問"}
        self.memo_keys: list[str] = []

    def outputs(self, stage: str) -> dict:
        if stage not in self._outputs:
            raise KeyError(stage)
        return self._outputs[stage]

    def memo(self, key, fn):
        self.memo_keys.append(key)
        return fn()

    def checkpoint(self, name):
        return None

    def finish(self, result: dict) -> dict:
        """Persist like the executor does, so later stages can read the file."""
        util.atomic_write_json(self.workspace / "stages" / self.stage / "output.json", result)
        self._outputs[self.stage] = result
        return result
