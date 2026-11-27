"""Run with -I -m to exercise real process death and concurrent DB access."""

import os
from pathlib import Path
import sys
import time

from harness.jobs import FileLock, JobDB, Worker
from harness.jobs.locks import make_owner
from harness.services import Services
from harness.util import atomic_write_json


CONFIG = {"jobs": {"retry_limit": 3}, "research": {"max_s5_s3_returns": 2},
          "quality": {"gate_repair_limit": 2}}


def fake_stage(ctx):
    def side_effect():
        with (ctx.workspace / "effects.txt").open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(ctx.stage + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        return {"stage": ctx.stage}
    value = ctx.memo("charged-call", side_effect)
    ctx.checkpoint("mid")
    return {**value, **({"_built": True} if ctx.stage == "S10" else {})}


def pipeline():
    return [(f"S{i}", fake_stage) for i in range(13)]


def main():
    mode, folder = sys.argv[1:3]
    data_dir = Path(folder)
    if mode == "worker":
        db = JobDB(data_dir)
        Worker(db, pipeline(), Services(CONFIG, data_dir), stale_seconds=0,
               retry_delay=lambda _: 0).run_until_idle()
    elif mode == "claim":
        label = sys.argv[3]
        db = JobDB(data_dir)
        (data_dir / (label + ".ready")).touch()
        deadline = time.monotonic() + 10
        while not (data_dir / "go").exists():
            if time.monotonic() > deadline:
                raise TimeoutError("Barrier was not released")
            time.sleep(0.01)
        job = db.claim(make_owner())
        atomic_write_json(data_dir / (label + ".result.json"), job)
    elif mode == "lock-crash":
        lock = FileLock(data_dir / "publication.lock")
        if not lock.acquire():
            raise RuntimeError("Lock unavailable")
        os._exit(97)
    else:
        raise ValueError(mode)


if __name__ == "__main__":
    main()
