"""Reception decision -> job intake, independent of the entry transport (WP-M2-05).

``submit_reception`` takes an accepted ``harness.reception.ReceptionResult``
and submits it through ``intake.submit_checked`` (duplicate check, refresh,
message-ID idempotency, provisional lane). ``submit_event`` runs the reception
judgement first. ``DedupeJobCreator`` adapts both to the entry adapter's
``JobCreator`` port (``harness.entry.ports``) so the orchestrator can swap
``default_job_creator`` without other changes.

The reply material carries the slots the reception reply leaves open (type,
job ID, lane) plus the existing page URL and related articles. The wording of
the replies stays in the reception/entry configuration.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import dedupe, intake

# Reception kinds (REQ §3.3) -> job kinds (REQ §10.1).
JOB_KINDS = {"question": "question", "correction": "correction",
             "freshness_scan": "freshness_scan", "batch": "batch"}
STATUSES = ("created", "joined", "duplicate", "refresh", "already_processed", "not_accepted")


@dataclass
class IntakeOutcome:
    status: str
    message_id: str | None = None
    job_id: str | None = None
    kind: str | None = None
    type: str | None = None
    lane: str | None = None
    url: str | None = None
    article_id: str | None = None
    related: list = field(default_factory=list)
    reply: dict | None = None
    previous: str | None = None  # already_processed: the outcome recorded the first time

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError(f"IntakeOutcome.status must be one of {STATUSES}")

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def job_text(result) -> str:
    """The accepted text, or the attachment names for an attachment-only batch."""
    text = (result.text or "").strip()
    if text:
        return result.text
    names = [a.get("filename") for a in result.attachments or [] if a.get("filename")]
    return "一括投入: " + "、".join(names) if names else ""


def _follower(result, event) -> dict:
    """Reply routing only: IDs, never the text or the author (R-3-12 spirit)."""
    data = {"reply_to": result.message_id}
    channel = getattr(event, "channel_id", None) if event is not None else None
    if channel:
        data["channel_id"] = str(channel)
    return data


def _reply(result, outcome: IntakeOutcome, config) -> dict | None:
    material = getattr(result, "reply", None)
    if not material:
        return None
    from harness.reception.replies import fill_reply
    slots = {"type": outcome.type, "job_id": outcome.job_id, "lane": outcome.lane}
    return {"send_kind": material.get("send_kind"), "template": material.get("template"),
            "text": fill_reply(material, **slots) if outcome.job_id else None,
            "slots": slots, "url": outcome.url, "related": outcome.related,
            "related_label": dedupe.settings(config)["related_label"]}


def submit_reception(db, result, *, event=None, ckg=None, config=None, types_dir=None, job_id=None,
                     interactive=False) -> IntakeOutcome:
    """Submit one reception result. Only ``accepted`` results reach the job DB.

    ``job_id``: the ID reserved by the entry adapter (a retry after a crash finds the same
    job). ``interactive``: the post came through the entry adapter, so a job stage may ask
    the user back (D-33 scene 1); recorded in the job input."""
    message_id = getattr(result, "message_id", None)
    if result.decision == "already_processed":
        known = db.message(message_id) if message_id else None
        return IntakeOutcome("already_processed", message_id=message_id,
                             job_id=(known or {}).get("job_id"), previous=(known or {}).get("outcome"),
                             url=((known or {}).get("data") or {}).get("url"))
    if result.decision != "accepted":
        return IntakeOutcome("not_accepted", message_id=message_id)
    kind = JOB_KINDS.get(result.kind or "question", "question")
    out = intake.submit_checked(db, job_text(result), kind=kind, message_id=message_id,
                                follower=_follower(result, event), ckg=ckg, config=config, types_dir=types_dir,
                                job_id=job_id, interactive=interactive)
    status = {"created": "created", "joined": "joined", "duplicate": "duplicate",
              "seen": "already_processed"}[out["outcome"]]
    if status == "created" and out["kind"] == "refresh":
        status = "refresh"
    outcome = IntakeOutcome(status, message_id=message_id, job_id=out["job_id"], kind=out["kind"],
                            type=out["type"], lane=out["lane"], url=out["url"], article_id=out["article_id"],
                            related=out["related"])
    if status == "already_processed":
        # A retry of the same message (entry recovery): answer as the first call did.
        earlier = out.get("message") or {}
        outcome.url = outcome.url or (earlier.get("data") or {}).get("url")
        outcome.previous = earlier.get("outcome") or ("created" if out["job_id"] else None)
    outcome.reply = _reply(result, outcome, config)
    return outcome


def submit_event(db, event, policy, *, store=None, model_classify=None, ckg=None, config=None,
                 types_dir=None) -> IntakeOutcome:
    """Reception judgement (``harness.reception.receive``, records when ``store``) then intake."""
    from harness.reception import receive
    result = receive(event, policy, store=store, model_classify=model_classify)
    return submit_reception(db, result, event=event, ckg=ckg, config=config, types_dir=types_dir)


class DedupeJobCreator:
    """``harness.entry.ports.JobCreator`` with the duplicate merge (the entry default since P2).

    ``submit_accepted(result, event, *, job_id=None)`` keeps the P1 promise: the job is
    created under ``job_id`` and a retry with the same ID (or the same message ID) returns
    the job of the first call instead of creating another. The job DB's
    ``intake_messages`` row (written in the same transaction as the job) is the record of
    what the message became; a retry reads it back."""

    def __init__(self, db, *, ckg=None, config=None, types_dir=None, ckg_dir=None):
        self.db, self._ckg, self.config, self.types_dir = db, ckg, config, types_dir
        self.ckg_dir = ckg_dir

    @property
    def ckg(self):
        if self._ckg is None and self.ckg_dir is not None:
            from harness.ckg import CKGStore
            # Only read (published articles, related articles): no recovery from here.
            self._ckg = CKGStore(self.ckg_dir, recover=False)
        return self._ckg

    def submit_accepted(self, reception_result, event, *, job_id=None):
        from harness.entry.ports import JobOutcome
        outcome = submit_reception(self.db, reception_result, event=event, ckg=self.ckg, config=self.config,
                                   types_dir=self.types_dir, job_id=job_id, interactive=True)
        label = dedupe.settings(self.config)["related_label"]
        notes = [f"{label}: {r['title']} {r['url']}" for r in outcome.related]
        status = outcome.status
        if status == "already_processed":
            status = {"duplicate": "duplicate", "joined": "joined"}.get(outcome.previous or "", "created")
            if status != "duplicate" and not outcome.job_id:
                status = "duplicate"
            if status == "created" and outcome.kind == "refresh":
                status = "refresh"
        if status == "duplicate":
            return JobOutcome("duplicate", url=outcome.url)
        if status == "joined":
            return JobOutcome("joined", job_id=outcome.job_id, type=outcome.type, lane=outcome.lane, notes=notes,
                              kind=outcome.kind)
        if status in ("created", "refresh"):
            return JobOutcome("created", job_id=outcome.job_id, url=outcome.url, type=outcome.type,
                              lane=outcome.lane, notes=notes, kind=outcome.kind)
        raise ValueError("reception result was not accepted")
