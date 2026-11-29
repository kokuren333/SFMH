"""Received event (REQ §3.2) data type and validation.

Fields: message ID, channel ID, author ID, text, whether the bot was mentioned,
reply-to message ID, attachment metadata (file name, type, size, location) and
time. IDs are kept as strings (Discord snowflakes exceed float precision).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from pathlib import Path


class EventError(ValueError):
    """The received event does not have the REQ §3.2 shape."""


@dataclass(frozen=True)
class Attachment:
    filename: str
    content_type: str | None = None
    size: int | None = None
    url: str | None = None

    @property
    def extension(self) -> str:
        name = self.filename.rsplit("/", 1)[-1]
        return ("." + name.rsplit(".", 1)[1].lower()) if "." in name.strip(".") else ""

    @property
    def mime(self) -> str:
        """Media type without parameters, lower case ('' when absent)."""
        return (self.content_type or "").split(";", 1)[0].strip().lower()

    def to_dict(self) -> dict:
        return {"filename": self.filename, "content_type": self.content_type,
                "size": self.size, "url": self.url}


@dataclass(frozen=True)
class ReceivedEvent:
    message_id: str
    channel_id: str
    author_id: str
    text: str
    mentioned: bool
    received_at: str
    reply_to: str | None = None
    attachments: tuple[Attachment, ...] = field(default_factory=tuple)


def _id(obj, key, *, optional=False):
    value = obj.get(key)
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise EventError(f"event.{key}: expected a string or integer ID")
    value = str(value).strip()
    if not value:
        raise EventError(f"event.{key}: must not be empty")
    return value


def _attachment(obj, index) -> Attachment:
    path = f"event.attachments[{index}]"
    if not isinstance(obj, dict):
        raise EventError(f"{path}: expected an object")
    filename = obj.get("filename")
    if not isinstance(filename, str) or not filename.strip():
        raise EventError(f"{path}.filename: must be a nonempty string")
    content_type = obj.get("content_type")
    if content_type is not None and not isinstance(content_type, str):
        raise EventError(f"{path}.content_type: expected a string")
    size = obj.get("size")
    if size is not None and (isinstance(size, bool) or not isinstance(size, int) or size < 0):
        raise EventError(f"{path}.size: expected a nonnegative integer")
    url = obj.get("url")
    if url is not None and not isinstance(url, str):
        raise EventError(f"{path}.url: expected a string")
    return Attachment(filename.strip(), content_type or None, size, url or None)


def parse_event(obj) -> ReceivedEvent:
    """Validate a JSON-like mapping and return a ReceivedEvent."""
    if not isinstance(obj, dict):
        raise EventError("event: expected an object")
    text = obj.get("text", "")
    if not isinstance(text, str):
        raise EventError("event.text: expected a string")
    mentioned = obj.get("mentioned")
    if not isinstance(mentioned, bool):
        raise EventError("event.mentioned: expected a boolean")
    received_at = obj.get("received_at")
    if not isinstance(received_at, str) or not received_at.strip():
        raise EventError("event.received_at: expected an ISO 8601 string")
    attachments = obj.get("attachments", [])
    if not isinstance(attachments, list):
        raise EventError("event.attachments: expected an array")
    return ReceivedEvent(
        message_id=_id(obj, "message_id"),
        channel_id=_id(obj, "channel_id"),
        author_id=_id(obj, "author_id"),
        text=text,
        mentioned=mentioned,
        received_at=received_at.strip(),
        reply_to=_id(obj, "reply_to", optional=True),
        attachments=tuple(_attachment(item, i) for i, item in enumerate(attachments)),
    )


def load_event(path) -> ReceivedEvent:
    """Read one UTF-8 JSON event file."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise EventError("event: invalid JSON") from exc
    return parse_event(data)
