"""Deliberately ungraceful process death, only at opt-in checkpoints."""

import os


def maybe_fail(stage: str, name: str) -> None:
    if os.environ.get("SFMH_FAULT") == f"{stage}:{name}":
        os._exit(97)
