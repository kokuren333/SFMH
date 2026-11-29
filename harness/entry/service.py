"""Entry adapter core: submit, clarification answers, sweep, outbox (REQ §3.1-§3.2, D-33).

Reports are notices in the outbox (store.py). The hub sends them as replies
to the original post and acknowledges each one. Only these notices exist:
receipt (also rejections / unsupported / duplicate), completed, failed,
clarify, estimate. No progress notice is ever created (R-3-2).
"""

from __future__ import annotations

from dataclasses import replace
import inspect
import json
import re
import unicodedata

from harness.reception.classify import ReceptionResult, extract_identifiers, is_site_article_url, judge, receive, store_for
from harness.reception.events import EventError, ReceivedEvent, parse_event
from harness.reception.replies import build_reply
from harness.util import new_id, now_iso

from . import texts as T
from .materials import completion_material, failure_material, read_report
from .ports import FileClarifyPort, SchtasksLauncher, UnmeasuredEstimator, default_job_creator
from .store import EntryStore, before_or_equal, shift

_MENTION_RE = re.compile(r"<@[!&]?[0-9]+>")
TERMINAL = ("DONE", "GATE_BLOCKED", "FAILED", "CANCELLED", "DUPLICATE")


def strip_mentions(text: str) -> str:
    """Remove Discord mention tokens (<@id>, <@!id>, <@&id>) from the posted text."""
    return _MENTION_RE.sub(" ", text).strip()


def event_to_dict(event: ReceivedEvent) -> dict:
    return {"message_id": event.message_id, "channel_id": event.channel_id, "author_id": event.author_id,
            "text": event.text, "mentioned": event.mentioned, "received_at": event.received_at,
            "reply_to": event.reply_to, "attachments": [a.to_dict() for a in event.attachments]}


def _safe(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(value))[:64]


def _accepts_job_id(fn) -> bool:
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == "job_id" or p.kind is inspect.Parameter.VAR_KEYWORD for p in params)


def _hours(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


class EntryService:
    def __init__(self, cfg, policy, db, *, store=None, creator=None, clarify=None, estimator=None,
                 launcher=None, clock=now_iso, model_classify=None):
        if cfg.channel_id not in policy.channel_ids:
            # The hub channel is a public value (config/entry.toml); user IDs stay private.
            policy = replace(policy, channel_ids=frozenset(policy.channel_ids | {cfg.channel_id}))
        self.cfg = cfg
        self.policy = policy
        self.db = db
        self.clock = clock
        self.store = store or EntryStore(cfg.store_path, clock=clock)
        self.reception_store = store_for(policy, clock=clock)
        self.creator = creator or default_job_creator(db)
        self.clarify = clarify or FileClarifyPort()
        self.estimator = estimator or UnmeasuredEstimator()
        self.launcher = launcher or SchtasksLauncher()
        self.model_classify = model_classify

    def checkpoint(self, name):
        """Crash-injection point for tests (no-op in operation)."""

    # ------------------------------------------------------------ helpers

    def _notice(self, key, kind, reply_to, text, *, channel_id=None, job_id=None, clarification_id=None):
        self.store.add_notice(key, kind=kind, reply_to=reply_to, text=T.fit(text, self.cfg.max_message_chars),
                              channel_id=channel_id or self.cfg.channel_id, job_id=job_id,
                              clarification_id=clarification_id)
        return key

    def _lease(self, keys):
        if not keys:
            return []
        rows = self.store.lease(limit=len(keys), lease_seconds=self.cfg.lease_seconds,
                                max_attempts=self.cfg.max_attempts, ids=keys)
        return [self.notice_payload(r) for r in rows]

    @staticmethod
    def notice_payload(row) -> dict:
        return {"id": row["id"], "kind": row["kind"], "reply_to": row["reply_to"],
                "channel_id": row["channel_id"], "text": row["text"], "job_id": row["job_id"],
                "attempt": row["attempts"], "lease_until": row["lease_until"]}

    def _deadline(self, hours=None):
        return shift(self.clock(), (hours or self.cfg.clarify_timeout_hours) * 3600)

    def _allowed(self, event) -> bool:
        return event.mentioned and self.policy.allows(event.author_id, event.channel_id)

    # ------------------------------------------------------------- submit

    def submit(self, event_obj) -> dict:
        if isinstance(event_obj, dict) and isinstance(event_obj.get("text"), str):
            event_obj = dict(event_obj, text=strip_mentions(event_obj["text"]))
        event = parse_event(event_obj)  # EventError: the caller answers with an error response
        if event.reply_to:
            clar = self.store.clarification_by_discord_message(event.reply_to)
            if clar is not None:
                return self._answer(event, clar)
        result = receive(event, self.policy, store=self.reception_store, model_classify=self.model_classify,
                         clock=self.clock)
        response = {"message_id": event.message_id, "decision": result.decision, "reason": result.reason,
                    "job_id": None, "notices": []}
        if result.decision == "ignored":
            return response
        if result.decision == "already_processed":
            known = self.store.message(event.message_id)
            previous = (result.previous or {}).get("decision")
            unfinished = known is None or known.get("state") == "creating"
            if not (unfinished and previous in ("accepted", "rejected", "unsupported")):
                response["job_id"] = (known or {}).get("job_id")
                return response
            # Recorded by reception, but the entry work did not finish (a crash in between):
            # judge again (pure, no record) and redo the remaining steps idempotently.
            result = judge(event, self.policy, model_classify=self.model_classify)
            response.update(decision=result.decision, reason=result.reason, recovered=True)
            if result.decision == "ignored":
                return response
        self.checkpoint("after_reception")
        if result.decision in ("rejected", "unsupported"):
            # Only the fixed reply text is stored; the posted text is not kept (R-3-12).
            # Notice first, then the closed record: a crash in between is redone on a resend.
            key = self._notice(f"{event.message_id}.receipt", "receipt", event.message_id, result.reply["text"],
                               channel_id=event.channel_id)
            self.store.claim_message(event.message_id, role="submit", channel_id=event.channel_id,
                                     state="closed", outcome=result.decision)
            response["notices"] = self._lease([key])
            return response
        # accepted: the 「受付中」 record first (with the job ID chosen in advance)
        row, mine = self.store.begin_message(event.message_id, channel_id=event.channel_id,
                                             reserved_job_id=new_id("job"), event=event_to_dict(event),
                                             takeover_seconds=self.cfg.takeover_seconds)
        if not mine:
            response.update(decision="already_processed", reason="message_id_seen", job_id=row.get("job_id"))
            response.pop("recovered", None)
            return response
        response["kind"] = result.kind
        self.checkpoint("after_begin")
        keys, response["job_id"] = self._proceed(event, result, row)
        response["notices"] = self._lease(keys)
        return response

    def _proceed(self, event, result, row):
        """The accepted flow after the 「受付中」 record: clarification or job + receipt."""
        if result.needs_clarification == "correction_target":
            return self._ask_correction_target(event, result), None
        if result.kind == "batch":
            return self._ask_estimate(event, result), None
        return self._create(result, event, event.message_id, reserved_job_id=row["reserved_job_id"])

    def recover_creating(self) -> int:
        """Finish accepted posts whose call crashed after the 「受付中」 record (sweep step)."""
        count = 0
        for stale in self.store.stale_creating(self.cfg.takeover_seconds):
            if not stale.get("payload"):
                continue
            try:
                event = parse_event(json.loads(stale["payload"]))
            except (ValueError, EventError):
                continue
            row, mine = self.store.begin_message(event.message_id, channel_id=event.channel_id,
                                                 reserved_job_id=stale["reserved_job_id"],
                                                 event=event_to_dict(event),
                                                 takeover_seconds=self.cfg.takeover_seconds)
            if not mine:
                continue
            result = judge(event, self.policy, model_classify=self.model_classify)
            if result.decision != "accepted":
                self.store.update_message(event.message_id, state="closed", outcome=result.decision)
                continue
            self._proceed(event, result, row)
            count += 1
        return count

    def _call_creator(self, result, event, reserved_job_id):
        """Pass the reserved job ID when the creator supports it (idempotent creation)."""
        if reserved_job_id and _accepts_job_id(self.creator.submit_accepted):
            return self.creator.submit_accepted(result, event, job_id=reserved_job_id)
        return self.creator.submit_accepted(result, event)

    def _create(self, result, event, origin_id, *, reserved_job_id=None):
        """Call the job creation port and write the receipt. Returns (notice keys, job_id)."""
        key = f"{origin_id}.receipt"
        try:
            outcome = self._call_creator(result, event, reserved_job_id)
        except Exception:  # noqa: BLE001 - report to the user, never crash the runner
            self.store.update_message(origin_id, state="closed", outcome="create_failed")
            return [self._notice(key, "receipt", origin_id, self.cfg.text("create_failed"),
                                 channel_id=event.channel_id)], None
        self.checkpoint("after_job_created")
        unknown = self.cfg.text("unknown")
        if outcome.status == "duplicate":
            self.store.update_message(origin_id, state="closed", outcome="duplicate")
            return [self._notice(key, "receipt", origin_id, self.cfg.text("duplicate", url=outcome.url or unknown),
                                 channel_id=event.channel_id)], None
        job = self.db.get(outcome.job_id) or {}
        lane = outcome.lane or job.get("lane")
        type_label = outcome.type or job.get("type") or self.cfg.text("type_pending")
        self.store.update_message(origin_id, job_id=outcome.job_id, state="open", outcome=outcome.status)
        reply = result.reply or {"text": "{job_id}", "notes": []}
        text = T.receipt_text(reply, type_label=type_label, job_id=outcome.job_id, lane=lane, unknown=unknown)
        if outcome.status == "joined":
            text += "\n" + self.cfg.text("joined", job_id=outcome.job_id)
        elif outcome.kind == "refresh":
            text += "\n" + self.cfg.text("refresh", url=outcome.url or unknown)
        for note in outcome.notes or []:
            text += "\n" + str(note)
        return [self._notice(key, "receipt", origin_id, text, channel_id=event.channel_id,
                             job_id=outcome.job_id)], outcome.job_id

    def _ask_correction_target(self, event, result):
        """D-33 scene 2: the correction target could not be identified; ask before any job."""
        clar_id = f"{event.message_id}.clarify"
        self.store.claim_message(event.message_id, role="submit", channel_id=event.channel_id, state="waiting")
        self.store.update_message(event.message_id, state="waiting")
        self.store.add_clarification(clar_id, scene="correction_target", message_id=event.message_id,
                                     channel_id=event.channel_id, deadline=self._deadline(),
                                     payload={"event": event_to_dict(event), "result": result.to_dict()})
        self.store.set_clarification_notice(clar_id, clar_id)
        return [self._notice(clar_id, "clarify", event.message_id, self.cfg.text("clarify_correction"),
                             channel_id=event.channel_id, clarification_id=clar_id)]

    def _ask_estimate(self, event, result):
        """D-33 scene 3: batch estimate, wait for approval (24 h, then withdrawn)."""
        clar_id = f"{event.message_id}.estimate"
        estimate = self.estimator.estimate(result, event) or {}
        unknown = self.cfg.text("unknown")
        count = estimate.get("count")
        text = self.cfg.text("estimate", count=unknown if count is None else count,
                             max_items=self.cfg.batch_max_items,
                             cost=estimate.get("cost") or self.cfg.text("estimate_unmeasured"),
                             hours=_hours(self.cfg.batch_approval_hours))
        self.store.claim_message(event.message_id, role="submit", channel_id=event.channel_id, state="waiting")
        self.store.update_message(event.message_id, state="waiting")
        self.store.add_clarification(clar_id, scene="batch_estimate", message_id=event.message_id,
                                     channel_id=event.channel_id,
                                     deadline=self._deadline(self.cfg.batch_approval_hours),
                                     payload={"event": event_to_dict(event), "result": result.to_dict(),
                                              "estimate": estimate})
        self.store.set_clarification_notice(clar_id, clar_id)
        return [self._notice(clar_id, "estimate", event.message_id, text, channel_id=event.channel_id,
                             clarification_id=clar_id)]

    # ------------------------------------------------------------- answers

    def _matches(self, text, words) -> bool:
        folded = unicodedata.normalize("NFKC", text).casefold().strip()
        for word in words:
            w = unicodedata.normalize("NFKC", word).casefold()
            if w.isascii():
                if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", folded):
                    return True
            elif w in folded:
                return True
        return False

    def _answer(self, event, clar) -> dict:
        response = {"message_id": event.message_id, "decision": "answer", "reason": f"clarification:{clar['scene']}",
                    "job_id": clar.get("job_id"), "notices": []}
        if not self._allowed(event):
            response.update(decision="ignored", reason="not_allowlisted_or_not_mentioned")
            return response
        if not self.store.claim_message(event.message_id, role="answer", channel_id=event.channel_id,
                                        state="closed", outcome=f"answer:{clar['id']}"):
            response.update(decision="already_processed", reason="message_id_seen")
            return response
        key = f"{event.message_id}.answer"
        kind = "estimate" if clar["scene"] == "batch_estimate" else "clarify"

        def reply(text):
            return [self._notice(key, kind, event.message_id, text, channel_id=event.channel_id,
                                 job_id=clar.get("job_id"))]

        if clar["state"] != "open":
            response["notices"] = self._lease(reply(self.cfg.text("answer_closed")))
            return response
        text = event.text
        keys = []
        if clar["scene"] == "entity":
            options = clar["options"]
            normalized = unicodedata.normalize("NFKC", text)
            found = re.fullmatch(r"\s*([0-9]{1,3})\s*番?\s*", normalized)
            choice = int(found.group(1)) if found else None
            if choice is None or not 1 <= choice <= len(options):
                hint = self.cfg.text("answer_hint_number", n=len(options))
                keys = reply(self.cfg.text("answer_invalid", hint=hint))
            elif self.store.close_clarification(clar["id"], "answered", answer=str(choice)):
                self.clarify.answer(self.db, clar["job_id"], clar["request_id"], choice, options[choice - 1])
                keys = reply(self.cfg.text("answered"))
        elif clar["scene"] == "correction_target":
            urls = [u for u in extract_identifiers(text)["urls"] if is_site_article_url(u, self.policy.site_url)]
            payload = clar["payload"] or {}
            if not urls or not payload:
                keys = reply(self.cfg.text("answer_invalid", hint=self.cfg.text("answer_hint_url")))
            elif self.store.close_clarification(clar["id"], "answered", answer=" ".join(urls)):
                original = parse_event(payload["event"])
                combined = replace(original, text=f"{original.text}\n{text}".strip())
                result = judge(combined, self.policy)
                if result.decision == "accepted":
                    result.kind, result.needs_clarification = "correction", None
                    result.target_urls = result.target_urls or urls
                    result.reason = "kind:correction"
                    result.reply = build_reply(result, self.policy.rules)
                    keys, response["job_id"] = self._create(result, combined, clar["message_id"])
                    keys += reply(self.cfg.text("answered"))
                else:
                    self.store.update_message(clar["message_id"], state="closed", outcome="declined")
                    keys = reply(self.cfg.text("declined"))
        elif clar["scene"] == "batch_estimate":
            payload = clar["payload"] or {}
            if self._matches(text, self.cfg.decline_words):
                if self.store.close_clarification(clar["id"], "declined"):
                    self.store.update_message(clar["message_id"], state="closed", outcome="declined")
                    keys = reply(self.cfg.text("declined"))
            elif self._matches(text, self.cfg.approve_words) and payload:
                if self.store.close_clarification(clar["id"], "answered", answer="approved"):
                    original = parse_event(payload["event"])
                    result = ReceptionResult(**payload["result"])
                    keys, response["job_id"] = self._create(result, original, clar["message_id"])
            else:
                keys = reply(self.cfg.text("answer_invalid", hint=self.cfg.text("answer_hint_approve")))
        response["notices"] = self._lease(keys)
        return response

    # -------------------------------------------------------------- sweep

    def sweep(self) -> dict:
        """Create terminal reports (once each), clarification requests, and withdrawals."""
        now = self.clock()
        created = {"completed": 0, "failed": 0, "clarify": 0, "withdrawn": 0}
        if self.recover_creating():
            created["recovered"] = True
        for clar in self.store.clarifications(state="open"):
            if not before_or_equal(clar["deadline"], now):
                continue
            if not self.store.close_clarification(clar["id"], "withdrawn"):
                continue
            kind = "estimate" if clar["scene"] == "batch_estimate" else "clarify"
            hours = _hours(self.cfg.batch_approval_hours if kind == "estimate" else self.cfg.clarify_timeout_hours)
            self._notice(f"{clar['id']}.withdrawn", kind, clar["message_id"], self.cfg.text("withdrawn", hours=hours),
                         channel_id=clar.get("channel_id"), job_id=clar.get("job_id"))
            if clar["scene"] == "entity" and clar.get("job_id"):
                self.clarify.withdraw(self.db, clar["job_id"], clar["request_id"])
            self.store.update_message(clar["message_id"], state="closed", outcome="withdrawn")
            created["withdrawn"] += 1

        # Reports go to the job's report targets (R-10-13): the posts mapped to the job here,
        # the posts that rode it at intake, and those of jobs S1 merged into it. A merged
        # job's posts wait for the job that writes the article (JobDB.report_root), so a
        # leader that ends FAILED / GATE_BLOCKED / CANCELLED reports to them too.
        groups = {}
        for msg in self.store.open_job_messages():
            groups.setdefault(self._report_root(msg["job_id"]), []).append(msg)
        for root, msgs in groups.items():
            job = self.db.get(root)
            if job is None:
                continue
            if job["state"] in TERMINAL:
                self._report(job, msgs, created)
            elif job["state"] == "WAITING_USER":
                own = [m for m in msgs if m["job_id"] == root]
                if own:
                    self._ask_entity(job, own[0], created)
        return created

    def _report_root(self, job_id):
        finder = getattr(self.db, "report_root", None)
        return finder(job_id) if finder is not None else job_id

    def _report_text(self, job):
        """(notice kind, key/outcome label, text) of the terminal report of `job`."""
        job_id, state = job["id"], job["state"]
        workspace = self.db.workspace(job_id)
        unknown = self.cfg.text("unknown")
        if state == "DONE":
            merged = (read_report(workspace) or {}).get("dedupe") or {}
            if merged.get("outcome") in ("existing", "refresh"):
                # S1 found the published article: no new page; answer with its URL.
                key = "refresh_done" if merged["outcome"] == "refresh" else "duplicate_done"
                return "completed", "duplicate", self.cfg.text(key, url=merged.get("url") or unknown)
            material = completion_material(workspace, self.cfg.article_url)
            return "completed", "completed", T.completion_text(self.cfg, material, job_id)
        if state in ("GATE_BLOCKED", "FAILED"):
            return "failed", "failed", T.failure_text(self.cfg, failure_material(workspace, job), job_id)
        if state == "CANCELLED":
            return "failed", "cancelled", self.cfg.text("cancelled", job_id=job_id)
        return "completed", "duplicate", self.cfg.text("duplicate_done", url=unknown)  # DUPLICATE

    def _report(self, job, msgs, created):
        """One terminal report per report target; the notice key `<job>.<label>.<message>`
        makes it at most once, and a post mapped in the entry store is closed with it."""
        kind, outcome, text = self._report_text(job)
        job_id = job["id"]
        label = {"completed": "completed", "duplicate": "completed", "failed": "failed",
                 "cancelled": "cancelled"}[outcome]
        counter = "failed" if kind == "failed" else "completed"
        for msg in msgs:
            mid = msg["message_id"]
            self._notice(f"{job_id}.{label}.{mid}", kind, mid, text, channel_id=msg.get("channel_id"), job_id=job_id)
            created[counter] += self.store.close_message_if_open(mid, outcome)
        known = {m["message_id"] for m in msgs}
        targets = getattr(self.db, "report_targets", None)
        for target in (targets(job_id) if targets is not None else []):
            mid = str(target.get("message_id") or "")
            if not mid or mid in known or self.store.message(mid) is not None:
                continue  # a post the entry store maps (open or closed) never gets a second report
            # A report target recorded in the job DB without an entry record (another intake path).
            if self.store.add_notice(f"{job_id}.{label}.{mid}", kind=kind, reply_to=str(target.get("reply_to") or mid),
                                     text=T.fit(text, self.cfg.max_message_chars),
                                     channel_id=target.get("channel_id") or self.cfg.channel_id, job_id=job_id):
                created[counter] += 1

    def _ask_entity(self, job, msg, created):
        """D-33 scene 1: S1 wrote a request and the job waits; ask on the job's first post."""
        job_id, mid, channel = job["id"], msg["message_id"], msg.get("channel_id")
        for request in self.clarify.requests(self.db, job):
            clar_id = f"{job_id}.clarify.{_safe(request['request_id'])}"
            if self.store.add_clarification(clar_id, scene="entity", message_id=mid, channel_id=channel,
                                            job_id=job_id, request_id=request["request_id"],
                                            options=request["options"], deadline=self._deadline()):
                created["clarify"] += 1
            clar = self.store.clarification(clar_id)
            if clar and clar["state"] == "open":
                self.store.set_clarification_notice(clar_id, clar_id)
                self._notice(clar_id, "clarify", mid, T.clarify_entity_text(self.cfg, clar["options"]),
                             channel_id=channel, job_id=job_id, clarification_id=clar_id)

    # ------------------------------------------------------------- outbox

    def outbox_pull(self, limit=None) -> dict:
        swept = self.sweep()
        limit = min(int(limit or self.cfg.pull_limit), self.cfg.pull_limit)
        rows = self.store.lease(limit=limit, lease_seconds=self.cfg.lease_seconds,
                                max_attempts=self.cfg.max_attempts)
        return {"notices": [self.notice_payload(r) for r in rows], "swept": swept}

    def outbox_ack(self, results) -> dict:
        outcomes = []
        for item in results:
            outcome = self.store.ack(str(item["id"]), ok=bool(item.get("ok")),
                                     discord_message_id=(str(item["discord_message_id"])
                                                         if item.get("discord_message_id") is not None else None),
                                     error=item.get("error"), attempt=item.get("attempt"),
                                     max_attempts=self.cfg.max_attempts,
                                     backoff=self.cfg.retry_backoff_seconds)
            outcomes.append({"id": str(item["id"]), "result": outcome})
        return {"results": outcomes}

    # ------------------------------------------------------- status/worker

    def status(self, *, job_id=None, message_id=None) -> dict:
        msg = self.store.message(message_id) if message_id else None
        if message_id and msg is None:
            return {"found": False}
        job_id = job_id or (msg or {}).get("job_id")
        out = {"found": True, "message": None, "job": None, "messages": [], "clarifications": []}
        if msg:
            out["message"] = {k: msg[k] for k in ("message_id", "role", "job_id", "state", "outcome")}
            out["clarifications"] = [{k: c[k] for k in ("id", "scene", "state", "deadline")}
                                     for c in self.store.clarifications(message_id=message_id)]
        if job_id:
            job = self.db.get(job_id)
            if job is None:
                return {"found": False} if not msg else out
            out["job"] = {k: job[k] for k in ("id", "kind", "state", "type", "lane", "current_stage",
                                              "created_at", "updated_at")}
            out["messages"] = [m["message_id"] for m in self.store.messages_for_job(job_id)]
        return out

    def start_worker(self) -> dict:
        name = self.cfg.worker_task_name
        state = self.launcher.state(name)
        if state == "missing":
            return {"worker": "missing", "task": name}
        if state == "running":
            return {"worker": "already_running", "task": name}
        self.launcher.start(name)
        return {"worker": "started", "task": name}


__all__ = ["EntryService", "EventError", "strip_mentions", "event_to_dict", "TERMINAL"]
