"""Scripted role-specific model results for offline stage tests."""
from collections import deque
from copy import deepcopy

from harness.services import ModelResult
from .jsonschema_lite import validate


class FakeModelRunner:
    def __init__(self, responses=None):
        self.responses = {role: deque(values) for role, values in (responses or {}).items()}
        self.calls = []

    def call(self, role, prompt, *, input_text="", schema=None, job_id=None, stage=None,
             web_search=False, variables=None):
        self.calls.append(dict(role=role, prompt=prompt, input_text=input_text, schema=schema,
                               job_id=job_id, stage=stage, web_search=web_search, variables=variables))
        if role not in self.responses or not self.responses[role]:
            raise AssertionError(f"No scripted model response for {role}")
        value = self.responses[role].popleft()
        if isinstance(value, BaseException):
            raise value
        result = value if isinstance(value, ModelResult) else ModelResult(
            deepcopy(value), role, "fake-" + role, "fake", prompt_version=prompt + ".v1")
        if schema is not None:
            validate(result.output, schema)
        return result
