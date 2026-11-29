"""Mock hub for trials on the PC (WP-M2-08): the reference dispatch with a local transport
and a fake Discord that writes every send to a JSONL file instead of Discord.

    .venv\\Scripts\\python.exe -I tools\\entry\\mock_hub.py post "パーキンソン病のレッドフラッグは"
    .venv\\Scripts\\python.exe -I tools\\entry\\mock_hub.py post "1" --reply-to <聞き返しの送信 ID>
    .venv\\Scripts\\python.exe -I tools\\entry\\mock_hub.py poll [--every 30 --until-empty-after 0]
    .venv\\Scripts\\python.exe -I tools\\entry\\mock_hub.py sent

Options: --data-dir (default SFMH_DATA_DIR or data), --via-ps1 (run tools\\entry\\runner.ps1
like the VM does; default calls the Python runner in this process), --no-worker (do not send
start_worker), --author (default: the first ID of SFMH_DISCORD_USER_IDS).
The fake Discord log is <data>\\entry\\mock_discord.jsonl. Nothing is sent to Discord.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]


def load_dispatch():
    spec = importlib.util.spec_from_file_location("sfmh_dispatch_ref", ROOT / "tools" / "entry" / "hub_reference" / "sfmh_dispatch.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FileDiscord:
    """Records sends; message IDs are 19-digit numbers derived from the time and a counter."""

    def __init__(self, log_path: Path):
        self.log_path = log_path
        self.counter = 0

    def send_reply(self, channel_id, reply_to, text):
        self.counter += 1
        message_id = f"{int(time.time() * 1000) % 10**13:013d}{os.getpid() % 1000:03d}{self.counter:03d}"
        record = {"id": message_id, "channel_id": channel_id, "reply_to": reply_to, "text": text,
                  "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(f"--- send id={message_id} reply_to={reply_to}\n{text}")
        return message_id


class NoWorker:
    """Wraps a transport and drops start_worker (for trials where the worker is run by hand)."""

    def __init__(self, transport):
        self.transport = transport

    def call(self, request):
        if request.get("action") == "start_worker":
            return {"ok": True, "action": "start_worker", "worker": "skipped"}
        return self.transport.call(request)


def build_hub(data_dir: Path, *, via_ps1=False, start_worker=True, service=None):
    ref = load_dispatch()
    calls = data_dir / "entry" / "calls"
    if via_ps1:
        env = dict(os.environ, SFMH_DATA_DIR=str(data_dir))

        def run(call_id):
            subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            str(ROOT / "tools" / "entry" / "runner.ps1"), call_id],
                           env=env, check=False, stdin=subprocess.DEVNULL, capture_output=True)
    else:
        from harness.entry.runner import build_service, run_call
        service = service or build_service(data_dir=data_dir)

        def run(call_id):
            run_call(call_id, service, calls)
    transport = ref.LocalDirTransport(calls, run, timeout=120)
    if not start_worker:
        transport = NoWorker(transport)
    from harness.config import load_config
    from harness.entry.config import load_entry_config
    cfg = load_entry_config(load_config(ROOT / "config" / "sfmh.toml"), data_dir)
    discord = FileDiscord(data_dir / "entry" / "mock_discord.jsonl")
    return ref, ref.Dispatcher(transport, discord, channel_id=cfg.channel_id, bot_user_id="0"), cfg


def main(argv=None, *, service=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(prog="mock_hub.py")
    parser.add_argument("command", choices=("post", "poll", "sent"))
    parser.add_argument("text", nargs="?")
    parser.add_argument("--message-id")
    parser.add_argument("--reply-to")
    parser.add_argument("--author")
    parser.add_argument("--data-dir")
    parser.add_argument("--via-ps1", action="store_true")
    parser.add_argument("--no-worker", action="store_true")
    parser.add_argument("--every", type=float, default=0, help="poll repeatedly every N seconds")
    parser.add_argument("--until-empty-after", type=int, default=0,
                        help="with --every: stop after this many polls in a row returned nothing (0 = never)")
    args = parser.parse_args(argv)
    data_dir = Path(args.data_dir or os.environ.get("SFMH_DATA_DIR") or ROOT / "data").resolve()
    if args.command == "sent":
        path = data_dir / "entry" / "mock_discord.jsonl"
        print(path.read_text(encoding="utf-8") if path.exists() else "")
        return 0
    ref, hub, cfg = build_hub(data_dir, via_ps1=args.via_ps1, start_worker=not args.no_worker, service=service)
    if args.command == "post":
        if not args.text:
            parser.error("post needs the text")
        author = args.author or next((p.strip() for p in os.environ.get("SFMH_DISCORD_USER_IDS", "").split(",")
                                      if p.strip()), "")
        if not author:
            parser.error("give --author or set SFMH_DISCORD_USER_IDS")
        message = {"id": args.message_id or f"{int(time.time() * 1000)}{os.getpid() % 1000:03d}",
                   "channel_id": cfg.channel_id, "author": {"id": author}, "content": "<@0> " + args.text,
                   "mentions": [{"id": "0"}], "attachments": [],
                   "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S+09:00")}
        if args.reply_to:
            message["message_reference"] = {"message_id": args.reply_to}
        response = hub.on_message(message)
        summary = {k: (response or {}).get(k) for k in ("ok", "decision", "reason", "job_id", "message_id")}
        print(json.dumps(summary, ensure_ascii=False))
        return 0 if response and response.get("ok") else 1
    empty = 0
    while True:
        sent = hub.poll_outbox()
        empty = 0 if sent else empty + 1
        if args.every <= 0 or (args.until_empty_after and empty >= args.until_empty_after):
            break
        time.sleep(args.every)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
