"""Entry adapter settings (config/entry.toml) resolved against the data directory."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import tomllib

from harness.util import ROOT

DEFAULT_PATH = ROOT / "config" / "entry.toml"


class EntryConfigError(ValueError):
    """config/entry.toml is missing or malformed."""


@dataclass(frozen=True)
class EntryConfig:
    channel_id: str
    max_message_chars: int
    store_path: Path
    calls_dir: Path
    log_file: Path
    lease_seconds: int
    max_attempts: int
    retry_backoff_seconds: tuple
    pull_limit: int
    clarify_timeout_hours: float
    approve_words: tuple
    decline_words: tuple
    site_url: str
    article_url_template: str
    worker_task_name: str
    texts: dict = field(default_factory=dict)
    failure_advice: dict = field(default_factory=dict)
    batch_max_items: int = 30
    batch_approval_hours: float = 24.0
    takeover_seconds: int = 60

    def article_url(self, slug: str | None) -> str | None:
        if not slug or not self.site_url:
            return None
        site = self.site_url if self.site_url.endswith("/") else self.site_url + "/"
        return self.article_url_template.format(site_url=site, slug=slug)

    def text(self, key: str, **values) -> str:
        template = self.texts[key]
        return template.format(**values) if values else template


_TEXT_KEYS = (
    "type_pending", "unknown", "duplicate", "joined", "create_failed", "completed_head",
    "failed_head", "cancelled", "duplicate_done", "clarify_entity", "clarify_correction",
    "estimate", "estimate_unmeasured", "answer_invalid", "answer_hint_number", "answer_hint_url",
    "answer_hint_approve", "answer_closed", "answered", "declined", "withdrawn", "truncated",
    "refresh", "refresh_done",
)


def _get(data, section, key, kind):
    value = (data.get(section) or {}).get(key)
    if kind is int and (isinstance(value, bool) or not isinstance(value, int) or value <= 0):
        raise EntryConfigError(f"entry.{section}.{key}: expected a positive integer")
    if kind is float and (isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0):
        raise EntryConfigError(f"entry.{section}.{key}: expected a positive number")
    if kind is str and (not isinstance(value, str) or not value.strip()):
        raise EntryConfigError(f"entry.{section}.{key}: expected a nonempty string")
    if kind is list and (not isinstance(value, list) or not value):
        raise EntryConfigError(f"entry.{section}.{key}: expected a nonempty array")
    return value


def load_entry_config(sfmh_config: dict, data_dir, path=None) -> EntryConfig:
    """Read config/entry.toml; paths are relative to `data_dir`, site URL from sfmh.toml."""
    path = Path(path) if path is not None else DEFAULT_PATH
    try:
        with path.open("rb") as stream:
            data = tomllib.load(stream)
    except (OSError, ValueError) as exc:
        raise EntryConfigError("entry configuration is not readable UTF-8 TOML") from exc
    data_dir = Path(data_dir)
    texts = data.get("texts") or {}
    missing = [key for key in _TEXT_KEYS if not isinstance(texts.get(key), str)]
    if missing:
        raise EntryConfigError(f"entry.texts: missing {', '.join(missing)}")
    advice = data.get("failure_advice") or {}
    if not all(isinstance(advice.get(k), str) for k in ("gate", "transient", "other")):
        raise EntryConfigError("entry.failure_advice: gate, transient and other are required")
    backoff = _get(data, "outbox", "retry_backoff_seconds", list)
    if not all(isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in backoff):
        raise EntryConfigError("entry.outbox.retry_backoff_seconds: expected nonnegative integers")
    channel = data.get("hub", {}).get("channel_id")
    if isinstance(channel, int) and not isinstance(channel, bool):
        channel = str(channel)
    if not isinstance(channel, str) or not channel.strip():
        raise EntryConfigError("entry.hub.channel_id: expected an ID string")
    batch = (sfmh_config or {}).get("batch") or {}
    return EntryConfig(
        channel_id=channel.strip(),
        max_message_chars=_get(data, "hub", "max_message_chars", int),
        store_path=data_dir / _get(data, "paths", "store", str),
        calls_dir=data_dir / _get(data, "paths", "calls_dir", str),
        log_file=data_dir / _get(data, "paths", "log_file", str),
        lease_seconds=_get(data, "outbox", "lease_seconds", int),
        max_attempts=_get(data, "outbox", "max_attempts", int),
        retry_backoff_seconds=tuple(backoff),
        pull_limit=_get(data, "outbox", "pull_limit", int),
        clarify_timeout_hours=float(_get(data, "clarify", "timeout_hours", float)),
        approve_words=tuple(_get(data, "clarify", "approve_words", list)),
        decline_words=tuple(_get(data, "clarify", "decline_words", list)),
        site_url=str(((sfmh_config or {}).get("site") or {}).get("url", "")).strip(),
        article_url_template=_get(data, "site", "article_url_template", str),
        worker_task_name=_get(data, "worker", "task_name", str),
        texts=dict(texts),
        failure_advice=dict(advice),
        batch_max_items=int(batch.get("max_items", 30)),
        takeover_seconds=_get(data, "recovery", "takeover_seconds", int),
        batch_approval_hours=float(batch.get("approval_timeout_hours")
                                   or _get(data, "clarify", "timeout_hours", float)),
    )
