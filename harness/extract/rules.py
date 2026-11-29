"""Values of the S4 machine rules (WP-M2-10), kept as data in ``rules.toml``."""

from __future__ import annotations

import copy
import tomllib
from functools import lru_cache
from pathlib import Path

RULES_PATH = Path(__file__).resolve().parent / "rules.toml"


@lru_cache(maxsize=4)
def _load(path: str) -> dict:
    with Path(path).open("rb") as fh:
        return tomllib.load(fh)


def load(path: Path | str | None = None) -> dict:
    """A deep copy of the rules (callers may override values in tests)."""
    return copy.deepcopy(_load(str(path or RULES_PATH)))


def section(name: str, path: Path | str | None = None) -> dict:
    return load(path).get(name, {})
