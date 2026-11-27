"""Process-wide leases and small OS-backed file mutexes (SFMH only)."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import socket
import time
import uuid

from harness import util


class FileMutex:
    """The OS releases the byte lock on process death; never unlink this file."""

    def __init__(self, path, *, sleep=time.sleep):
        self.path = Path(path)
        self.sleep = sleep

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+b")
        if self.path.stat().st_size == 0:
            self.handle.write(b"\0")
            self.handle.flush()
        while True:
            try:
                self.handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError as exc:
                import errno
                if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    self.handle.close()
                    raise
                self.sleep(0.01)

    def __exit__(self, *exc):
        try:
            self.handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle, fcntl.LOCK_UN)
        finally:
            self.handle.close()


def pid_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return ctypes.get_last_error() == 5  # access denied: conservatively alive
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


class SlotPool:
    def __init__(self, data_dir, max_parallel=6, max_parallel_per_job=4, *,
                 sleep=time.sleep, alive=pid_alive, now=util.now_iso):
        if min(max_parallel, max_parallel_per_job) < 1:
            raise ValueError("Model parallel limits must be positive")
        self.root = Path(data_dir) / "locks" / "model-slots"
        self.maximum = max_parallel
        self.per_job = max_parallel_per_job
        self.sleep, self.alive, self.now = sleep, alive, now

    @contextmanager
    def acquire(self, job_id=None):
        token = uuid.uuid4().hex
        path = self.root / (token + ".json")
        while True:
            with FileMutex(self.root / "gate.lock"):
                owners = []
                for lease in self.root.glob("*.json"):
                    owner = util.read_json(lease)
                    if owner["host"] == socket.gethostname() and not self.alive(owner["pid"]):
                        lease.unlink()
                    else:
                        owners.append(owner)
                if len(owners) < self.maximum and sum(o["job_id"] == job_id for o in owners) < self.per_job:
                    util.atomic_write_json(path, {"pid": os.getpid(), "host": socket.gethostname(),
                                                 "job_id": job_id, "at": self.now(), "token": token})
                    break
            self.sleep(0.02)
        try:
            yield
        finally:
            with FileMutex(self.root / "gate.lock"):
                path.unlink(missing_ok=True)
