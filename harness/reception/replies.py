"""Reply material for reception (R-3-3). Wording lives in config/reception_rules.toml.

`build_reply` fills what reception knows (the input kind) and leaves the
slots `{type}`, `{job_id}` and `{lane}` for later stages; `fill_reply` fills
them. Ignored and already-processed messages get no reply material.
"""

from __future__ import annotations


class _KeepMissing(dict):
    def __missing__(self, key):
        return "{" + key + "}"


SLOTS = ("type", "job_id", "lane")


def _fmt(template: str, values: dict) -> str:
    return template.format_map(_KeepMissing(values))


def build_reply(result, rules: dict) -> dict | None:
    replies = rules["replies"]
    if result.decision == "accepted":
        kind_label = replies["kind_labels"].get(result.kind, result.kind)
        notes = []
        if result.scope is not None and result.scope.get("kind"):
            kind_label = f"{kind_label}・範囲: {replies['scope_labels'].get(result.scope['kind'], result.scope['kind'])}"
        if result.needs_clarification == "freshness_scope":
            notes.append(replies["scope_missing_note"])
        if result.needs_clarification == "correction_target":
            notes.append(replies["correction_target_missing_note"])
        if any(t.get("trigger_only") for t in result.url_tiers):
            notes.append(replies["tier_x_note"])
        template = replies["accepted"]
        return {"send_kind": "accept", "template": template,
                "text": _fmt(template, {"kind_label": kind_label}),
                "slots": {slot: None for slot in SLOTS}, "notes": notes}
    if result.decision == "rejected":
        return {"send_kind": "reject", "template": replies["rejected_case"],
                "text": replies["rejected_case"], "slots": {}, "notes": []}
    if result.decision == "unsupported":
        if result.reason == "empty_input":
            text = replies["unsupported_empty"]
        else:
            label_key = result.reason.split(":", 1)[1] if ":" in result.reason else "other"
            label = replies["attachment_labels"].get(label_key, replies["attachment_labels"]["other"])
            text = _fmt(replies["unsupported_attachment"], {"attachment_label": label})
        return {"send_kind": "unsupported", "template": text, "text": text, "slots": {}, "notes": []}
    return None


def fill_reply(reply: dict, **slots) -> str:
    """Final reply text: fill type/job_id/lane (later stages), append notes."""
    unknown = set(slots) - set(SLOTS)
    if unknown:
        raise ValueError(f"Unknown reply slots: {sorted(unknown)}")
    text = _fmt(reply["text"], {k: v for k, v in slots.items() if v is not None})
    return "\n".join([text, *reply.get("notes", [])])
