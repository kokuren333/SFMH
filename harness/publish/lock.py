"""Publication lock shared by every job and batch."""

from contextlib import contextmanager
from pathlib import Path

from harness.errors import TransientError
from harness.jobs.locks import FileLock
from harness.util import now_iso


@contextmanager
def publish_lock(data_dir, *, timeout=30, clock=now_iso):
    """Wait for a live owner; FileLock reclaims dead owners atomically."""
    lock = FileLock(Path(data_dir) / "locks" / "publish.lock", clock=clock)
    if not lock.acquire(timeout=timeout):
        raise TransientError("Publication lock is busy")
    try:
        yield lock
    finally:
        lock.release()
