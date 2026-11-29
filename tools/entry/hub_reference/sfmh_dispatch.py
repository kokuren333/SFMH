"""Reference implementation of the hub (VM) side of the SFMH entry transport.

Not run on the PC. The hub bot (kokuren --clone) implements the same steps in
its own code; this file fixes the order and the shapes (docs/ENTRY_TRANSPORT.md):

1. #医学要約 post -> received event JSON (REQ §3.2) -> `submit`
2. send the notices in the response as replies, then `outbox_ack` each result
3. when a job was created, `start_worker`
4. every `poll_seconds`: `outbox_pull` -> send -> `outbox_ack`

The transport (how a request reaches the PC runner and how the response comes
back) is a replaceable object with one method `call(request) -> response`.
`SshFileTransport` mirrors the SFSH path (put req-<id>.json, run runner.ps1
<id> over SSH, poll res-<id>.json). Tests use `LocalDirTransport` with the
runner called directly. Standard library only; no secrets are stored here
(SSH keys and the bot token stay in the hub's own configuration).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import time
from typing import Callable, Protocol

PROTOCOL = "sfmh-entry/1"


def new_call_id() -> str:
    """Unique per call, [A-Za-z0-9_-]{1,64} (epoch seconds + random)."""
    return f"{int(time.time())}-{secrets.token_hex(4)}"


def write_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".part", dir=str(path.parent))
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)


class Transport(Protocol):
    def call(self, request: dict) -> dict: ...


class LocalDirTransport:
    """req/res files in a local directory; `run(call_id)` starts the PC runner (tests: a direct call)."""

    def __init__(self, calls_dir, run: Callable[[str], object], *, timeout=60.0, poll=0.05):
        self.calls_dir = Path(calls_dir)
        self.run = run
        self.timeout = timeout
        self.poll = poll

    def call(self, request: dict) -> dict:
        call_id = new_call_id()
        write_atomic(self.calls_dir / f"req-{call_id}.json", request)
        self.run(call_id)
        res = self.calls_dir / f"res-{call_id}.json"
        deadline = time.monotonic() + self.timeout
        while not res.exists():
            if time.monotonic() > deadline:
                raise TimeoutError(f"no response for call {call_id}")
            time.sleep(self.poll)
        data = json.loads(res.read_text(encoding="utf-8-sig"))
        res.unlink()
        return data


class SshFileTransport:
    """The SFSH-style path from the VM: scp the request, run runner.ps1 over SSH, fetch the response.

    `pc_calls_dir` is the PC folder of req/res files (data\\entry\\calls under sfmh) and
    `pc_runner` the path of tools\\entry\\runner.ps1. ssh/scp use the hub's own key setup.
    """

    def __init__(self, host, pc_calls_dir, pc_runner, *, ssh="ssh", scp="scp", timeout=120.0, poll=1.0):
        self.host, self.pc_calls_dir, self.pc_runner = host, pc_calls_dir, pc_runner
        self.ssh, self.scp, self.timeout, self.poll = ssh, scp, timeout, poll

    def _remote(self, name):
        return f"{self.host}:{self.pc_calls_dir.rstrip(chr(92) + '/')}/{name}"

    def call(self, request: dict) -> dict:
        call_id = new_call_id()
        with tempfile.TemporaryDirectory() as tmp:
            local_req = Path(tmp) / f"req-{call_id}.json"
            write_atomic(local_req, request)
            subprocess.run([self.scp, "-q", str(local_req), self._remote(f"req-{call_id}.json")],
                           check=True, timeout=self.timeout)
            subprocess.run([self.ssh, self.host, "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                            "-File", self.pc_runner, call_id], check=False, timeout=self.timeout)
            local_res = Path(tmp) / "res.json"
            deadline = time.monotonic() + self.timeout
            while True:
                fetched = subprocess.run([self.scp, "-q", self._remote(f"res-{call_id}.json"), str(local_res)],
                                         check=False, timeout=self.timeout)
                if fetched.returncode == 0 and local_res.exists():
                    return json.loads(local_res.read_text(encoding="utf-8-sig"))
                if time.monotonic() > deadline:
                    raise TimeoutError(f"no response for call {call_id}")
                time.sleep(self.poll)


class Discord(Protocol):
    def send_reply(self, channel_id: str, reply_to: str, text: str) -> str:
        """Post `text` as a reply to message `reply_to`; return the new Discord message ID."""


def to_event(message: dict, bot_user_id: str) -> dict:
    """A Discord message (gateway payload, simplified) -> received event (REQ §3.2).

    `mentioned` is true when the bot is in the message's user mentions (a reply that
    pings the bot counts). The text is passed as posted; the harness removes mention tokens.
    """
    mentions = {str(m.get("id") if isinstance(m, dict) else m) for m in message.get("mentions") or []}
    reference = message.get("message_reference") or {}
    return {
        "message_id": str(message["id"]),
        "channel_id": str(message["channel_id"]),
        "author_id": str((message.get("author") or {}).get("id", message.get("author_id", ""))),
        "text": message.get("content") or "",
        "mentioned": str(bot_user_id) in mentions,
        "reply_to": str(reference["message_id"]) if reference.get("message_id") else None,
        "attachments": [{"filename": a.get("filename") or "", "content_type": a.get("content_type"),
                         "size": a.get("size"), "url": a.get("url")}
                        for a in message.get("attachments") or []],
        "received_at": message.get("timestamp") or time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }


class Dispatcher:
    def __init__(self, transport: Transport, discord: Discord, *, channel_id: str, bot_user_id: str,
                 submit_attempts: int = 3, resend_wait_seconds: float = 65.0):
        # resend_wait_seconds > the harness's [recovery].takeover_seconds (60), so a resend
        # after a crashed call takes the unfinished post over instead of seeing it in flight.
        self.submit_attempts = max(1, submit_attempts)
        self.resend_wait_seconds = resend_wait_seconds
        self.transport = transport
        self.discord = discord
        self.channel_id = str(channel_id)
        self.bot_user_id = str(bot_user_id)

    def _call(self, action: str, **fields) -> dict:
        return self.transport.call({"protocol": PROTOCOL, "action": action, **fields})

    def on_message(self, message: dict) -> dict | None:
        """Forward every #医学要約 post except the bot's own; the harness decides what to answer."""
        if str(message.get("channel_id")) != self.channel_id:
            return None
        if str((message.get("author") or {}).get("id", message.get("author_id", ""))) == self.bot_user_id:
            return None
        event = to_event(message, self.bot_user_id)
        response = None
        for attempt in range(self.submit_attempts):
            # Resending the same event is safe: the harness never makes two jobs from one
            # message ID, and finishes a post whose earlier call crashed (docs §4.1).
            try:
                response = self._call("submit", event=event)
            except Exception:  # noqa: BLE001 - transport failure: resend
                response = None
            if response is not None and (response.get("ok") or
                                         (response.get("error") or {}).get("type") == "bad_request"):
                break
            if attempt + 1 < self.submit_attempts:
                time.sleep(self.resend_wait_seconds)
        if response is None:
            return None
        if response.get("ok"):
            self.deliver(response.get("notices") or [])
            if response.get("job_id"):
                self._call("start_worker")
        return response

    def deliver(self, notices: list) -> list:
        results = []
        for notice in notices:
            try:
                sent_id = self.discord.send_reply(notice.get("channel_id") or self.channel_id,
                                                  notice["reply_to"], notice["text"])
                results.append({"id": notice["id"], "ok": True, "discord_message_id": str(sent_id),
                                "attempt": notice.get("attempt")})
            except Exception as exc:  # noqa: BLE001 - reported to the harness, retried later
                results.append({"id": notice["id"], "ok": False, "error": type(exc).__name__,
                                "attempt": notice.get("attempt")})
        if results:
            self._call("outbox_ack", results=results)
        return results

    def poll_outbox(self) -> list:
        response = self._call("outbox_pull")
        if not response.get("ok"):
            return []
        return self.deliver(response.get("notices") or [])

    def run_forever(self, poll_seconds: float = 30.0) -> None:  # pragma: no cover - VM loop
        while True:
            try:
                self.poll_outbox()
            except Exception:  # noqa: BLE001 - keep polling; the outbox keeps undelivered notices
                pass
            time.sleep(poll_seconds)
