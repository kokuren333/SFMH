"""PC-side runner of the entry transport: one request file in, one response file out.

    python -I -m harness.entry.runner --call-id <id> [--data-dir D] [--config C] [--entry-config E]
    python -I -m harness.entry.runner --request <req.json> --response <out.json> [...]

With --call-id the files are `<calls_dir>/req-<id>.json` and `res-<id>.json`
(calls_dir from config/entry.toml, under the data directory). The response is
written atomically (temp file in the same folder, then rename). A submit
request carries the posted text, so its request file is deleted once read.
The protocol is described in docs/ENTRY_TRANSPORT.md.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import os
import re
import sys

from harness.util import ROOT, atomic_write_json, now_iso, utf8_stdio

PROTOCOL = "sfmh-entry/1"
ACTIONS = ("submit", "outbox_pull", "outbox_ack", "status", "ping", "start_worker")
CALL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class RequestError(ValueError):
    """The request does not have the documented shape."""


def valid_call_id(call_id) -> bool:
    return isinstance(call_id, str) and bool(CALL_ID_RE.fullmatch(call_id))


def build_service(*, config_path=None, data_dir=None, entry_config_path=None, environ=None, **overrides):
    """Real wiring: sfmh.toml, the reception policy (allowlist from env/private file), job DB, entry store."""
    from harness.config import load_config
    from harness.jobs import JobDB, data_directory
    from harness.reception.policy import load_policy
    from .config import load_entry_config
    from .service import EntryService

    config = load_config(config_path or ROOT / "config" / "sfmh.toml")
    data = data_directory(data_dir)
    cfg = load_entry_config(config, data, entry_config_path)
    policy = load_policy(config, data, environ=environ)
    clock = overrides.pop("clock", now_iso)
    db = overrides.pop("db", None) or JobDB(data, clock=clock)
    if "creator" not in overrides:
        from .ports import default_job_creator
        overrides["creator"] = default_job_creator(db, config=config)
    if "launcher" not in overrides and os.name != "nt":
        from .ports import DetachedWorkerLauncher
        overrides["launcher"] = DetachedWorkerLauncher(ROOT, data)
    return EntryService(cfg, policy, db, clock=clock, **overrides)


def _require(request, key, kind):
    value = request.get(key)
    if not isinstance(value, kind) or isinstance(value, bool) and kind is not bool:
        raise RequestError(f"request.{key}: missing or invalid")
    return value


def handle(request, service) -> dict:
    """Dispatch one request. Never echoes the posted text back."""
    if not isinstance(request, dict):
        raise RequestError("request: expected an object")
    protocol = request.get("protocol", PROTOCOL)
    if protocol != PROTOCOL:
        raise RequestError("request.protocol: unsupported version")
    action = request.get("action")
    if action not in ACTIONS:
        raise RequestError("request.action: unknown action")
    body = {}
    if action == "submit":
        body = service.submit(_require(request, "event", dict))
    elif action == "outbox_pull":
        limit = request.get("limit")
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0):
            raise RequestError("request.limit: expected a positive integer")
        body = service.outbox_pull(limit)
    elif action == "outbox_ack":
        results = _require(request, "results", list)
        for item in results:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not isinstance(item.get("ok"), bool):
                raise RequestError("request.results[]: each needs id (string) and ok (boolean)")
        body = service.outbox_ack(results)
    elif action == "status":
        job_id, message_id = request.get("job_id"), request.get("message_id")
        if not isinstance(job_id, str) and not isinstance(message_id, (str, int)):
            raise RequestError("request: status needs job_id or message_id")
        body = service.status(job_id=job_id if isinstance(job_id, str) else None,
                              message_id=str(message_id) if message_id is not None else None)
    elif action == "ping":
        body = {"pong": service.clock()}
    elif action == "start_worker":
        body = service.start_worker()
    return {"protocol": PROTOCOL, "ok": True, "action": action, **body}


def error_response(action, exc) -> dict:
    from harness.reception.events import EventError
    kind = "bad_request" if isinstance(exc, (RequestError, EventError, json.JSONDecodeError)) else "internal"
    message = str(exc) if kind == "bad_request" else type(exc).__name__
    return {"protocol": PROTOCOL, "ok": False, "action": action if isinstance(action, str) else None,
            "error": {"type": kind, "message": message[:300]}}


def _log(service, call_id, action, response):
    path = getattr(service.cfg, "log_file", None)
    if path is None:
        return
    entry = {"at": service.clock(), "call_id": call_id, "action": action, "ok": response.get("ok"),
             "decision": response.get("decision"), "notices": len(response.get("notices") or [])}
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with Path(path).open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError:
        pass


def process_file(request_path, response_path, service, *, call_id=None) -> dict:
    request_path, action, request = Path(request_path), None, None
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
        action = request.get("action") if isinstance(request, dict) else None
        response = handle(request, service)
    except Exception as exc:  # noqa: BLE001 - every call gets a response file
        response = error_response(action, exc)
    if action == "submit" or (isinstance(request, dict) and "event" in request):
        try:
            request_path.unlink()  # the request carries the posted text: do not keep it
        except OSError:
            pass
    atomic_write_json(response_path, response)
    _log(service, call_id, action, response)
    return response


def run_call(call_id, service, calls_dir=None) -> dict:
    if not valid_call_id(call_id):
        raise RequestError("call_id must match [A-Za-z0-9_-]{1,64}")
    calls_dir = Path(calls_dir or service.cfg.calls_dir)
    return process_file(calls_dir / f"req-{call_id}.json", calls_dir / f"res-{call_id}.json", service,
                        call_id=call_id)


def main(argv=None, *, service=None) -> int:
    utf8_stdio()
    parser = argparse.ArgumentParser(prog="python -I -m harness.entry.runner")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--call-id")
    mode.add_argument("--request")
    parser.add_argument("--response")
    parser.add_argument("--calls-dir")
    parser.add_argument("--data-dir")
    parser.add_argument("--config")
    parser.add_argument("--entry-config")
    args = parser.parse_args(argv)
    if args.call_id is not None and not valid_call_id(args.call_id):
        print("RUNNER_BAD_ID", file=sys.stderr)
        return 2
    if args.request is not None and not args.response:
        parser.error("--request needs --response")
    if service is None:
        service = build_service(config_path=args.config, data_dir=args.data_dir,
                                entry_config_path=args.entry_config)
    if args.call_id is not None:
        response = run_call(args.call_id, service, args.calls_dir)
    else:
        response = process_file(args.request, args.response, service)
    print("RUNNER_DONE" if response.get("ok") else "RUNNER_ERROR")
    return 0 if response.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
