"""Reception: entry-independent judgement of received events (REQ §3.1-§3.3).

The transport (Discord hub, spool, CLI) is out of scope here (WP-M2-07, Q-14).
This package only turns a received event (REQ §3.2) into a decision, the
accepted input kind/format, and reply material. It never creates jobs, never
checks duplicates (WP-M2-05) and never classifies article types (S1).
"""

from harness.reception.events import Attachment, EventError, ReceivedEvent, parse_event
from harness.reception.policy import ReceptionPolicy, load_policy
from harness.reception.classify import (
    DECISIONS, INPUT_KINDS, ReceptionResult, ReceptionStore, receive, judge,
)
from harness.reception.replies import build_reply, fill_reply

__all__ = [
    "Attachment", "EventError", "ReceivedEvent", "parse_event",
    "ReceptionPolicy", "load_policy",
    "DECISIONS", "INPUT_KINDS", "ReceptionResult", "ReceptionStore", "receive", "judge",
    "build_reply", "fill_reply",
]
