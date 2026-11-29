"""Load the reception policy: allowlist, attachment rules and detection rules.

The `[reception]` section of `config/sfmh.toml` holds only public settings.
Real user/channel IDs are never written there: they come from environment
variables and/or a private TOML file under the data directory (outside
`data/secrets/`), named by the configuration.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import tomllib

from harness.util import ROOT

KINDS = ("batch", "freshness_scan", "correction", "question")

_REQUIRED = {
    "user_ids_env": str, "channel_ids_env": str, "allowlist_file": str,
    "rules_file": str, "record_dir": str, "log_file": str,
    "model_fallback_kind": str, "attachment_extensions": list,
    "attachment_mime_types": list,
}


class PolicyError(ValueError):
    """The reception configuration or rules file is invalid."""


@dataclass(frozen=True)
class ReceptionPolicy:
    user_ids: frozenset
    channel_ids: frozenset
    site_url: str
    attachment_extensions: tuple
    attachment_mime_types: tuple
    model_fallback_kind: str
    rules: dict
    record_dir: Path | None = None
    log_file: Path | None = None
    compiled: dict = field(default_factory=dict, compare=False, repr=False)

    def allows(self, author_id, channel_id) -> bool:
        return author_id in self.user_ids and channel_id in self.channel_ids


def _ids_from_env(environ, name) -> set:
    raw = environ.get(name, "") if name else ""
    return {part.strip() for part in re.split(r"[,\s]+", raw) if part.strip()}


def _ids_from_file(path: Path) -> tuple[set, set]:
    if not path.is_file():
        return set(), set()
    try:
        with path.open("rb") as stream:
            data = tomllib.load(stream)
    except (OSError, ValueError) as exc:
        # Never echo file contents: it holds private IDs.
        raise PolicyError("reception allowlist file is not valid UTF-8 TOML") from exc

    def ids(key):
        value = data.get(key, [])
        if not isinstance(value, list) or not all(isinstance(v, (str, int)) and not isinstance(v, bool)
                                                  for v in value):
            raise PolicyError(f"reception allowlist: {key} must be an array of IDs")
        return {str(v).strip() for v in value if str(v).strip()}

    return ids("user_ids"), ids("channel_ids")


def load_rules(path) -> dict:
    try:
        with Path(path).open("rb") as stream:
            return tomllib.load(stream)
    except (OSError, ValueError) as exc:
        raise PolicyError("reception rules file is not readable UTF-8 TOML") from exc


def compile_rules(rules: dict) -> dict:
    try:
        case = rules["case_consultation"]
        return {
            "patient_markers": tuple(m.casefold() for m in case["patient_markers"]),
            "age_sex": tuple(re.compile(p, re.I) for p in case["age_sex_patterns"]),
            "decision_phrases": tuple(case["decision_phrases"]),
            "list_item": re.compile(rules["batch"]["list_item_pattern"]),
            "min_list_items": int(rules["batch"]["min_list_items"]),
            "quoted_name": re.compile(rules["freshness"]["quoted_name_pattern"]),
        }
    except (KeyError, TypeError, re.error) as exc:
        raise PolicyError(f"reception rules: invalid or missing entry ({exc})") from exc


def load_policy(config: dict, data_dir=None, *, environ=None, root=None) -> ReceptionPolicy:
    """Build the policy from the loaded sfmh.toml dictionary.

    `data_dir` resolves the private allowlist file and the record/log paths;
    when None, the allowlist comes from the environment only and nothing is
    recorded. `environ` defaults to os.environ (tests pass a dict).
    """
    section = config.get("reception")
    if not isinstance(section, dict):
        raise PolicyError("config.reception: missing section")
    for key, kind in _REQUIRED.items():
        if not isinstance(section.get(key), kind):
            raise PolicyError(f"config.reception.{key}: missing or invalid")
    if section["model_fallback_kind"] not in KINDS:
        raise PolicyError("config.reception.model_fallback_kind: unknown kind")
    environ = os.environ if environ is None else environ
    root = Path(root) if root is not None else ROOT

    users = _ids_from_env(environ, section["user_ids_env"])
    channels = _ids_from_env(environ, section["channel_ids_env"])
    record_dir = log_file = None
    if data_dir is not None:
        data_dir = Path(data_dir)
        file_users, file_channels = _ids_from_file(data_dir / section["allowlist_file"])
        users |= file_users
        channels |= file_channels
        record_dir = data_dir / section["record_dir"]
        log_file = data_dir / section["log_file"]

    rules = load_rules(root / section["rules_file"])
    site_url = str(config.get("site", {}).get("url", "")).strip()
    return ReceptionPolicy(
        user_ids=frozenset(users),
        channel_ids=frozenset(channels),
        site_url=site_url,
        attachment_extensions=tuple(e.lower() for e in section["attachment_extensions"]),
        attachment_mime_types=tuple(m.lower() for m in section["attachment_mime_types"]),
        model_fallback_kind=section["model_fallback_kind"],
        rules=rules,
        record_dir=record_dir,
        log_file=log_file,
        compiled=compile_rules(rules),
    )
