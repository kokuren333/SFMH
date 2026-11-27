"""Narrow CLI transports. Commands, execution and resolution are injectable."""
from __future__ import annotations
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import threading

from harness import util
from harness.errors import PermanentError, TransientError, UsageLimitError


@dataclass
class RawResult:
    output: object
    input_tokens: int = 0  # Claude: uncached + cache read + cache creation
    cached_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0


def execute(command, **kwargs):
    """Terminate the process tree on timeout, before releasing the model slot."""
    options = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
    timeout = kwargs.pop("timeout")
    input_text = kwargs.pop("input", None)
    kwargs.pop("capture_output", None)
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, **options, **kwargs) as process:
        try:
            stdout, stderr = process.communicate(input_text, timeout=timeout)
        except BaseException:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                               capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            process.kill()
            process.communicate()
            raise
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def _failed(message, code=1):
    # Never propagate raw stderr (it can contain prompt/source text).
    if re.search(r"rate[ _-]?limit|usage[ _-]?limit|quota|too many requests|usage_limit|429", message, re.I):
        raise UsageLimitError("Model usage limit")
    if re.search(r"timeout|timed out|connection|network|temporar|overloaded|502|503|504", message, re.I):
        raise TransientError("Temporary model transport failure")
    if code:
        raise PermanentError("Model CLI failed")


def parse_claude(stdout, *, schema=False, returncode=0, stderr=""):
    try:
        envelope = json.loads(stdout)
    except (ValueError, TypeError):
        _failed(stderr + " " + str(stdout), returncode)
        raise TransientError("Invalid Claude transport envelope") from None
    if not isinstance(envelope, dict):
        raise TransientError("Invalid Claude transport envelope")
    if returncode or envelope.get("is_error") or envelope.get("subtype", "success") != "success":
        _failed(stderr + " " + json.dumps(envelope), returncode or 1)
    usage = envelope.get("usage") or {}
    # modelUsage is a fallback, not an additional usage total.
    if not usage:
        models = list((envelope.get("modelUsage") or {}).values())
        usage = {"input_tokens": sum(m.get("inputTokens", 0) for m in models),
                 "cache_read_input_tokens": sum(m.get("cacheReadInputTokens", 0) for m in models),
                 "cache_creation_input_tokens": sum(m.get("cacheCreationInputTokens", 0) for m in models),
                 "output_tokens": sum(m.get("outputTokens", 0) for m in models)}
    cached = usage.get("cache_read_input_tokens", 0)
    created = usage.get("cache_creation_input_tokens", 0)
    output = envelope.get("structured_output") if schema else None
    if output is None:
        output = envelope.get("result", "")
    return RawResult(output, usage.get("input_tokens", 0) + cached + created,
                     cached, usage.get("output_tokens", 0), created)


def parse_codex(stdout, *, last=None, returncode=0, stderr=""):
    totals = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "cache_write_input_tokens": 0}
    errors, messages = [], []
    completed = False
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        if event.get("type") == "turn.completed":
            completed = True
            for key in totals:
                totals[key] += event.get("usage", {}).get(key, 0)
        if event.get("type") in {"error", "turn.failed"}:
            errors.append(json.dumps(event))
        item = event.get("item", {})
        if event.get("type") == "item.completed" and item.get("type") == "agent_message":
            messages.append(item.get("text", ""))
    if returncode or errors:
        _failed(stderr + " " + " ".join(errors), returncode or 1)
    if not completed:
        raise TransientError("Codex turn did not complete")
    output = last if last is not None else (messages[-1] if messages else "")
    return RawResult(output, totals["input_tokens"], totals["cached_input_tokens"],
                     totals["output_tokens"], totals["cache_write_input_tokens"])


class CLIAdapter:
    def __init__(self, kind, options=None, *, process=execute, which=shutil.which):
        self.kind, self.options = kind, dict(options or {})
        self.process, self.which = process, which
        self._help = None
        self._help_lock = threading.Lock()

    def _run(self, command, cwd, timeout, input_text=None):
        try:
            return self.process(command, cwd=str(cwd), input=input_text,
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        except (subprocess.TimeoutExpired, TimeoutError):
            raise TransientError("Model CLI timed out") from None
        except OSError:
            raise TransientError("Model CLI could not start") from None

    def invoke(self, model_id, prompt, *, schema=None, web_search=False, timeout=900):
        binary = "codex" if self.kind == "codex_cli" else "claude"
        executable = self.options.get("executable") or self.which(binary + ".cmd") or self.which(binary)
        if not executable:
            raise PermanentError(f"{binary} CLI is unavailable")
        # Keep schema/output files outside cwd so no project context is picked up.
        with tempfile.TemporaryDirectory(prefix="sfmh-model-") as work, tempfile.TemporaryDirectory(prefix="sfmh-model-io-") as io:
            if self.kind == "claude_cli":
                if web_search:
                    raise PermanentError("The configured research transport must support Codex Web search")
                command = [executable, "-p", "--model", model_id, "--output-format", "json",
                           "--no-session-persistence", "--tools", "", "--strict-mcp-config"]
                if schema is not None:
                    command += ["--json-schema", json.dumps(schema, ensure_ascii=False, separators=(",", ":"))]
                result = self._run(command, work, timeout, prompt)
                return parse_claude(result.stdout, schema=schema is not None,
                                    returncode=result.returncode, stderr=result.stderr)
            if self.kind != "codex_cli":
                raise PermanentError("Unknown model transport")
            with self._help_lock:
                if self._help is None:
                    result = self._run([executable, "exec", "--help"], work, timeout)
                    if result.returncode:
                        raise PermanentError("Unable to inspect Codex exec capabilities")
                    self._help = result.stdout
            optional = self.options.get("optional_flags", ["--ignore-user-config"])
            flags = []
            for flag in optional:
                if not isinstance(flag, str) or not flag.startswith("--") or "=" in flag:
                    raise ValueError("optional_flags must contain standalone long flags")
                if re.search(re.escape(flag) + r"(?=[\s,=]|$)", self._help):
                    flags.append(flag)
            for flag in ("--skip-git-repo-check", "--ephemeral", "--json", "--output-schema" if schema is not None else "--json"):
                if flag not in self._help:
                    raise PermanentError("Required Codex exec flag is unavailable")
            last = Path(io) / "last.txt"
            command = [executable, "exec", "-m", model_id, *flags, "-s", "read-only",
                       "-c", 'web_search="live"' if web_search else 'web_search="disabled"',
                       "-c", "features.apps=false", "-c", "features.browser_use=false",
                       "-c", "features.computer_use=false", "--skip-git-repo-check", "--ephemeral", "--json"]
            if schema is not None:
                schema_file = Path(io) / "schema.json"
                util.atomic_write_json(schema_file, schema)
                command += ["--output-schema", str(schema_file)]
            command += ["-o", str(last), "-"]
            result = self._run(command, work, timeout, prompt)
            return parse_codex(result.stdout, last=last.read_text(encoding="utf-8") if last.exists() else None,
                               returncode=result.returncode, stderr=result.stderr)
