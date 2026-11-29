"""UTF-8 operation CLI. Extensions register parsers without modifying main()."""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys

from harness.config import load_config
from harness.services import Services
from harness.util import ROOT, canonical_json, utf8_stdio
from harness.jobs import JobDB, Worker, data_directory, submit
from harness.jobs import intake, report

_COMMANDS = {}


def register_command(name, configure_parser, handler):
    """Register build/publish/etc.; handler(args, services, db) returns JSON data.

    configure_parser(parser) adds command-specific arguments. Registered commands
    receive --json and the shared --data-dir/--config options automatically.
    """
    if name in {"submit", "status", "list", "worker", "resume", "redo", "cancel"} or name in _COMMANDS:
        raise ValueError(f"Command already registered: {name}")
    _COMMANDS[name] = (configure_parser, handler)


def _fake_stage(ctx):
    return {"test_pipeline": True, "stage": ctx.stage, **({"_built": True} if ctx.stage == "S10" else {})}


def load_pipeline(services):
    import os
    try:
        if os.environ.get("SFMH_TEST_PIPELINE") == "1":
            raise ModuleNotFoundError("forced test pipeline", name="harness.pipeline")
        module = importlib.import_module("harness.pipeline")
    except ModuleNotFoundError as exc:
        if exc.name != "harness.pipeline":
            raise
        print("harness.pipeline is absent or SFMH_TEST_PIPELINE=1: using local TEST pipeline (no publication)",
              file=sys.stderr)
        return [(f"S{index}", intake.run if index == 0 else report.run if index == 12 else _fake_stage)
                for index in range(13)]
    return module.build_pipeline(services)


def _options(parser, *, suppress=False):
    default = argparse.SUPPRESS if suppress else None
    parser.add_argument("--data-dir", default=default)
    parser.add_argument("--config", default=default)
    parser.add_argument("--json", action="store_true", default=argparse.SUPPRESS if suppress else False)


def build_parser():
    parser = argparse.ArgumentParser(prog="python -I -m harness")
    _options(parser)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("submit", "status", "list", "worker", "resume", "redo", "cancel", *_COMMANDS):
        child = commands.add_parser(name)
        _options(child, suppress=True)
        if name == "submit":
            child.add_argument("text")
            child.add_argument("--type")  # M2: 型の登録簿で確かめる（jobs/intake.validate → types.registered_types）
            child.add_argument("--slug")
        elif name == "status":
            child.add_argument("job_id", nargs="?")
        elif name in {"resume", "redo", "cancel"}:
            child.add_argument("job_id")
            if name == "redo":
                child.add_argument("--from", dest="from_stage", required=True, choices=[f"S{i}" for i in range(13)])
        elif name == "worker":
            mode = child.add_mutually_exclusive_group()
            mode.add_argument("--once", action="store_true")
            mode.add_argument("--until-idle", action="store_true")
            child.add_argument("--poll", type=float, default=1)
        else:
            if name in _COMMANDS:
                _COMMANDS[name][0](child)
    return parser


def _job_json(job):
    return {**job, "input": json.loads(job["input"]),
            "error": json.loads(job["error"]) if job["error"] else None}


def main(argv=None, *, services=None, pipeline=None):
    utf8_stdio()
    args = build_parser().parse_args(argv)
    try:
        if services is None:
            services = Services(load_config(args.config or ROOT / "config" / "sfmh.toml"), data_directory(args.data_dir))
        db = JobDB(args.data_dir or services.data_dir)
        if db.data_dir != services.data_dir.resolve():
            services.data_dir = db.data_dir
        if args.command == "submit":
            result = _job_json(submit(db, args.text, type=args.type, slug=args.slug))
        elif args.command in {"status", "list"}:
            if getattr(args, "job_id", None):
                job = db.get(args.job_id)
                if job is None:
                    raise ValueError("Unknown job ID")
                result = {**_job_json(job), "stages": db.stages(args.job_id)}
            else:
                result = [_job_json(job) for job in db.list()]
        elif args.command == "worker":
            if pipeline is None and services.models is None and os.environ.get("SFMH_TEST_PIPELINE") != "1":
                # Real pipeline needs real services (models, sources, CKG); orchestrator wiring.
                from harness.wiring import build_services
                services = build_services(services.config, services.data_dir)
            worker = Worker(db, pipeline if pipeline is not None else load_pipeline(services), services)
            if args.once:
                result = {"processed": int(worker.run_once())}
            elif args.until_idle:
                result = {"processed": worker.run_until_idle()}
            else:
                worker.run_forever(args.poll)
                result = {"stopped": True}
        elif args.command in {"resume", "redo", "cancel"}:
            if args.command == "resume":
                changed = db.resume(args.job_id)
            elif args.command == "redo":
                definition = pipeline if pipeline is not None else load_pipeline(services)
                names = [name for name, _ in (definition.items() if isinstance(definition, dict) else definition)]
                if args.from_stage not in names:
                    raise ValueError("Stage absent from pipeline")
                changed = db.redo(args.job_id, names[names.index(args.from_stage):])
            else:
                job = db.get(args.job_id)
                changed = job is not None and db.transition(args.job_id, job["state"], "CANCELLED")
            if not changed:
                raise ValueError("Operation is not allowed for the current job state")
            result = _job_json(db.get(args.job_id))
        else:
            result = _COMMANDS[args.command][1](args, services, db)
        if args.json:
            sys.stdout.write(canonical_json(result))
        elif isinstance(result, dict) and "id" in result:
            print(f"{result['id']} {result['state']}")
        elif isinstance(result, list):
            for item in result:
                print(f"{item['id']} {item['state']}")
        else:
            sys.stdout.write(canonical_json(result))
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        if args.json:
            sys.stdout.write(canonical_json({"error": {"type": type(exc).__name__, "message": str(exc)}}))
        else:
            print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


# ---- WP-M2-06: reception-check (dry-run of the reception judgement; never creates jobs) ----

def _reception_check_parser(parser):
    parser.add_argument("event", help="received event JSON file (REQ §3.2), or - for stdin")
    parser.add_argument("--record", action="store_true",
                        help="store the decision (message ID, decision, time) and log it; default is a dry run")


def _reception_check(args, services, db):
    from harness.reception.classify import receive, store_for
    from harness.reception.events import load_event, parse_event
    from harness.reception.policy import load_policy

    if args.event == "-":
        try:
            event = parse_event(json.loads(sys.stdin.read()))
        except json.JSONDecodeError as exc:
            raise ValueError("event: invalid JSON") from exc
    else:
        event = load_event(args.event)
    policy = load_policy(services.config, services.data_dir)
    # Dry run reads existing records (to report "already_processed") but writes nothing.
    result = receive(event, policy, store=store_for(policy), record=args.record)
    return result.to_dict()


register_command("reception-check", _reception_check_parser, _reception_check)


# ---- WP-M2-05: intake-submit (submit with the duplicate check, refresh and message-ID idempotency) ----

def _intake_submit_parser(parser):
    parser.add_argument("text")
    parser.add_argument("--type")
    parser.add_argument("--slug")
    parser.add_argument("--message-id", dest="message_id",
                        help="entry message ID; the same ID never creates a second job (R-3-6)")


def _intake_submit(args, services, db):
    from pathlib import Path
    from harness.ckg import CKGStore
    from harness.jobs.intake import submit_checked

    # The canonical CKG is only read (published articles with the same key): no recovery here.
    ckg = services.ckg or CKGStore(Path(services.data_dir) / "ckg", recover=False)
    out = submit_checked(db, args.text, type=args.type, slug=args.slug, message_id=args.message_id,
                         ckg=ckg, config=services.config)
    return {**{k: v for k, v in out.items() if k != "job"},
            "job": _job_json(out["job"]) if out["job"] else None}


register_command("intake-submit", _intake_submit_parser, _intake_submit)
