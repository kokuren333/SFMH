"""Cross-process file locks with inspectable, recoverable owner metadata.

The permanent .guard file serializes metadata changes using an OS byte lock.
It must never be unlinked: deleting a guard can create two independent locks.
The JSON lease is held across the protected operation, with no expiry while
its local owner is alive. Remote/unknown owners are conservatively retained.
"""

from __future__ import annotations

from contextlib import contextmanager
import ctypes
import os
from pathlib import Path
import socket
import time
import uuid

from harness.util import atomic_write_json, now_iso, read_json


def make_owner() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex}"


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return ctypes.get_last_error() != 87  # access denied means alive/unknown
        try:
            code = wintypes.DWORD()
            return not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def owner_alive(owner: str | None) -> bool:
    if not owner:
        return False
    try:
        host, pid, _ = owner.rsplit(":", 2)
        return host != socket.gethostname() or pid_alive(int(pid))
    except (ValueError, AttributeError):
        return True


@contextmanager
def _guard(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if handle.seek(0, 2) == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            # LK_LOCK has a fixed retry count; retry contention explicitly.
            while True:
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (13, 36):
                        raise
                    time.sleep(0.01)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


class FileLock:
    def __init__(self, path: str | Path, *, clock=now_iso):
        self.path = Path(path)
        self.guard = self.path.with_name(self.path.name + ".guard")
        self.owner = make_owner()
        self.clock = clock
        self.acquired = False

    def acquire(self, timeout: float = 0, poll: float = 0.05) -> bool:
        deadline = time.monotonic() + timeout
        while True:
            with _guard(self.guard):
                record = read_json(self.path) if self.path.exists() else None
                if record is None or not owner_alive(record.get("owner")):
                    atomic_write_json(self.path, {
                        "owner": self.owner, "pid": os.getpid(),
                        "host": socket.gethostname(), "acquired_at": self.clock(),
                    })
                    self.acquired = True
                    return True
                if record.get("owner") == self.owner:
                    return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(min(poll, max(0, deadline - time.monotonic())))

    def release(self) -> None:
        with _guard(self.guard):
            if self.path.exists() and read_json(self.path).get("owner") == self.owner:
                self.path.unlink()
        self.acquired = False

    def __enter__(self):
        if not self.acquire():
            raise TimeoutError(f"Lock busy: {self.path.name}")
        return self

    def __exit__(self, *_):
        self.release()
