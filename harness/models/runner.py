"""The sole entry point for real model calls."""
from __future__ import annotations
import json
from pathlib import Path
import tempfile
import time

from harness import util
from harness.config import load_config
from harness.errors import SchemaError, TransientError, UsageLimitError
from harness.services import ModelResult
from .adapters import CLIAdapter
from .jsonschema_lite import validate
from .metrics import Metrics
from .prompts import PromptStore
from .slots import SlotPool


def validate_config(config):
    """Reuse the canonical loader's independence checks for in-memory configs.

    The shared module has no public dict validator yet. This small TOML round
    trip avoids maintaining a second, diverging set of independence rules.
    """
    lines = []

    def value_of(value):
        # Arrays of tables (e.g. [[fetch.failure_page.rules]]) become arrays of inline tables.
        if isinstance(value, dict):
            return "{" + ", ".join(json.dumps(k) + " = " + value_of(v) for k, v in value.items()) + "}"
        if isinstance(value, (list, tuple)):
            return "[" + ", ".join(value_of(v) for v in value) + "]"
        return json.dumps(value, ensure_ascii=False)

    def emit(table, path=()):
        if path:
            lines.append("[" + ".".join(json.dumps(k) for k in path) + "]")
        for key, value in table.items():
            if not isinstance(value, dict):
                lines.append(json.dumps(key) + " = " + value_of(value))
        for key, value in table.items():
            if isinstance(value, dict):
                emit(value, path + (key,))

    emit(config)
    with tempfile.TemporaryDirectory(prefix="sfmh-config-") as directory:
        path = Path(directory) / "config.toml"
        util.atomic_write_text(path, "\n".join(lines) + "\n")
        return load_config(path)


class ModelRunner:
    def __init__(self, config, data_dir=None, *, prompts_dir=None, adapters=None,
                 process=None, which=None, sleep=time.sleep, clock=time.monotonic,
                 now=util.now_iso, on_usage_limit=None):
        validate_config(config)
        self.config = config
        self.data_dir = Path(data_dir or util.ROOT / "data")
        self.prompts = PromptStore(prompts_dir or util.ROOT / "prompts")
        self.metrics = Metrics(self.data_dir, now=now)
        kwargs = {}
        if process is not None:
            kwargs["process"] = process
        if which is not None:
            kwargs["which"] = which
        options = config["models"].get("cli", {})
        self.adapters = adapters if adapters is not None else {
            name: CLIAdapter(name, options.get(name), **kwargs) for name in ("codex_cli", "claude_cli")}
        self.sleep, self.clock, self.on_usage_limit = sleep, clock, on_usage_limit

    def call(self, role, prompt, *, input_text="", schema=None, job_id=None,
             stage=None, web_search=False, variables=None):
        cfg = validate_config(self.config)
        models = cfg["models"]
        model = models["families"][models["roles"][role]]
        text, version = self.prompts.render(prompt, input_text=input_text, variables=variables)
        adapter = self.adapters[model["runner"]]
        pool = SlotPool(self.data_dir, models["max_parallel"], models["max_parallel_per_job"])
        attempts, transient_count, regenerations = 0, 0, 0
        totals = {k: 0 for k in ("input_tokens", "cached_tokens", "output_tokens", "cache_write_tokens")}
        started = self.clock()
        success, error_type, complete = False, "", True
        try:
            while True:
                attempts += 1
                try:
                    with pool.acquire(job_id):
                        raw = adapter.invoke(model["model_id"], text, schema=schema,
                                             web_search=web_search, timeout=models["timeouts"]["call_seconds"])
                    for key in totals:
                        totals[key] += getattr(raw, key, 0)
                    output = raw.output
                    if schema is not None:
                        if isinstance(output, str):
                            try:
                                output = json.loads(output)
                            except ValueError:
                                raise SchemaError("Output is not JSON") from None
                        validate(output, schema)
                    success = True
                    return ModelResult(output=output, role=role, model_id=model["model_id"],
                                       family=model["family"], seconds=self.clock() - started,
                                       attempts=attempts, prompt_version=version,
                                       **{k: totals[k] for k in ("input_tokens", "cached_tokens", "output_tokens")})
                except SchemaError:
                    if regenerations >= min(1, models["schema_regeneration_limit"]):
                        raise
                    regenerations += 1
                    text += "\nRegenerate: return valid JSON matching every requirement of the supplied schema."
                except TransientError as exc:
                    complete = False  # a failed CLI may have billed unreported tokens
                    if isinstance(exc, UsageLimitError) and self.on_usage_limit:
                        self.on_usage_limit(job_id)
                    if transient_count >= cfg["jobs"]["retry_limit"]:
                        raise
                    delay = models.get("retry_backoff_seconds", 1) * 2 ** transient_count
                    transient_count += 1
                    self.sleep(delay)
        except BaseException as exc:
            error_type = type(exc).__name__
            raise
        finally:
            self.metrics.record({"role": role, "model_id": model["model_id"], "family": model["family"],
                                 "job_id": job_id, "stage": stage, "prompt_name": prompt,
                                 "prompt_version": version, **totals, "seconds": self.clock() - started,
                                 "success": success, "error_type": error_type, "attempts": attempts,
                                 "web_search": web_search, "usage_complete": complete})
