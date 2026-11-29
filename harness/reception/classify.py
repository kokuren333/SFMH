"""Reception judgement (REQ §3.1, §3.3): ignore / reject / unsupported / accept.

Order of checks in `receive`:
1. allowlist (R-3-1): target channel AND allowlisted author AND mention, else
   "ignored" with no reply material and nothing written;
2. idempotency (R-3-6): a message ID already judged is "already_processed";
3. case consultation (R-3-12): "rejected"; the text is not kept anywhere;
4. attachments (R-3-11): anything other than batch .csv/.txt is "unsupported";
5. input kind (R-3-10): batch -> freshness scan -> correction -> question by
   rules; only when the rules cannot decide is the injected model classifier
   asked. Without a usable model, `model_fallback_kind` (question) is used.

The store keeps only message ID, decision and time; the log keeps only message
ID, decision, reason code and time. Neither ever receives the message text.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit

from harness.jobs import intake
from harness.reception.events import ReceivedEvent
from harness.reception.policy import KINDS, ReceptionPolicy
from harness.reception.replies import build_reply
from harness.sources.tiers import DOMAIN_RULES, classify_tier
from harness.util import canonical_json, now_iso, read_json, sha256_text

DECISIONS = ("ignored", "already_processed", "rejected", "unsupported", "accepted")
INPUT_KINDS = ("text", "doi", "pmid", "url")
SCOPE_KINDS = ("single_article", "source", "category", "all")

_URL_RE = re.compile(r"https?://[^\s<>「」『』（）()\"'、。]+", re.I)
_DOI_RE = re.compile(r"(?<![\w/.])(?:doi\s*[:：]\s*)?(10\.\d{4,9}/[^\s<>「」『』、。]+)", re.I)
_PMID_RE = re.compile(r"PMID\s*[:：]?\s*([0-9]{1,9})(?![0-9])", re.I)
_TRAILING = ".,;:)]}>、。，．）」』"


@dataclass
class ReceptionResult:
    message_id: str
    decision: str
    reason: str
    kind: str | None = None
    input_kind: str | None = None
    classified_by: str | None = None
    identifiers: dict = field(default_factory=dict)
    items: list = field(default_factory=list)
    attachments: list = field(default_factory=list)
    scope: dict | None = None
    target_urls: list = field(default_factory=list)
    url_tiers: list = field(default_factory=list)
    needs_clarification: str | None = None
    notes: list = field(default_factory=list)
    reply_to: str | None = None
    text: str | None = None
    reply: dict | None = None
    previous: dict | None = None

    def to_dict(self) -> dict:
        data = {key: value for key, value in self.__dict__.items()}
        # Defensive: only accepted results carry the text to the next stage.
        if self.decision != "accepted":
            data["text"] = None
        return data


class ReceptionStore:
    """Idempotency records and the reception log under the data directory.

    One record file per message ID (exclusive create, so two receivers cannot
    both accept the same message). Contents: message_id, decision, judged_at.
    """

    def __init__(self, record_dir, log_file=None, *, clock=now_iso):
        self.record_dir = Path(record_dir)
        self.log_file = Path(log_file) if log_file is not None else None
        self.clock = clock

    def _path(self, message_id: str) -> Path:
        return self.record_dir / f"{sha256_text(message_id)[:32]}.json"

    def seen(self, message_id: str) -> dict | None:
        path = self._path(message_id)
        if not path.is_file():
            return None
        record = read_json(path)
        return record if record.get("message_id") == message_id else None

    def record(self, message_id: str, decision: str, judged_at: str | None = None) -> bool:
        """Store the decision; False when this message ID was already recorded."""
        self.record_dir.mkdir(parents=True, exist_ok=True)
        path = self._path(message_id)
        payload = {"message_id": message_id, "decision": decision, "judged_at": judged_at or self.clock()}
        # Write a complete temp file, then hard-link it into place: the link
        # fails if the name exists, so creation is exclusive and never partial.
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".part", dir=str(self.record_dir))
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(canonical_json(payload).encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
            os.link(tmp, path)
        except FileExistsError:
            return False
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return True

    def log(self, message_id: str, decision: str, reason: str, at: str | None = None) -> None:
        if self.log_file is None:
            return
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"message_id": message_id, "decision": decision, "reason": reason,
                           "at": at or self.clock()}, ensure_ascii=False, sort_keys=True)
        with self.log_file.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(line + "\n")


def store_for(policy: ReceptionPolicy, *, clock=now_iso) -> ReceptionStore | None:
    if policy.record_dir is None:
        return None
    return ReceptionStore(policy.record_dir, policy.log_file, clock=clock)


# ---------------------------------------------------------------- detection

def _strip_url(url: str) -> str:
    return url.rstrip(_TRAILING)


def input_kind_of(text: str) -> str:
    """Input format of a whole input via S0's validator; free text otherwise."""
    try:
        return intake.validate(text)["input_kind"]
    except ValueError:
        return "text"


def extract_identifiers(text: str) -> dict:
    urls = list(dict.fromkeys(_strip_url(u) for u in _URL_RE.findall(text)))
    without_urls = _URL_RE.sub(" ", text)
    dois = [d.rstrip(_TRAILING) for d in _DOI_RE.findall(without_urls)]
    for url in urls:  # doi.org links name a DOI as well
        parts = urlsplit(url)
        if (parts.hostname or "").lower() in {"doi.org", "dx.doi.org"} and parts.path.startswith("/10."):
            dois.append(parts.path[1:])
    pmids = _PMID_RE.findall(text)
    if not pmids and input_kind_of(text.strip()) == "pmid":
        pmids = re.findall(r"[0-9]+", text)
    for url in urls:
        parts = urlsplit(url)
        if (parts.hostname or "").lower() == "pubmed.ncbi.nlm.nih.gov":
            found = re.fullmatch(r"/([0-9]{1,9})/?", parts.path)
            if found:
                pmids.append(found.group(1))
    return {"urls": urls, "dois": list(dict.fromkeys(dois)), "pmids": list(dict.fromkeys(pmids))}


def is_site_article_url(url: str, site_url: str) -> bool:
    """A page of our own site below its base path (the home page itself is not an article)."""
    if not site_url:
        return False
    site, target = urlsplit(site_url), urlsplit(url)
    if (target.hostname or "").lower() != (site.hostname or "").lower():
        return False
    base = site.path if site.path.endswith("/") else site.path + "/"
    path = target.path
    return path.startswith(base) and len(path.strip("/")) > len(base.strip("/"))


def detect_case_consultation(text: str, policy: ReceptionPolicy) -> str | None:
    """Reason code when the text asks for a specific patient's care decision."""
    compiled = policy.compiled
    folded = text.casefold()
    if any(marker in folded for marker in compiled["patient_markers"]):
        return "case_consultation:patient_marker"
    if any(p.search(text) for p in compiled["age_sex"]) and any(
            phrase in text for phrase in compiled["decision_phrases"]):
        return "case_consultation:age_sex_decision"
    return None


def classify_attachment(attachment, policy: ReceptionPolicy) -> str:
    """'accepted' for batch .csv/.txt (name AND MIME), else image/pdf/other."""
    ext, mime = attachment.extension, attachment.mime
    rules = policy.rules.get("attachments", {})
    if ext in policy.attachment_extensions and (not mime or mime in policy.attachment_mime_types):
        return "accepted"
    if mime.startswith("image/") or ext in rules.get("image_extensions", ()):
        return "image"
    if mime == "application/pdf" or ext in rules.get("pdf_extensions", ()):
        return "pdf"
    return "other"


def _list_items(text: str, policy: ReceptionPolicy) -> list:
    items = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        match = policy.compiled["list_item"].match(line)
        if match:
            value = match.group(1).strip()
        elif input_kind_of(stripped) != "text":
            value = stripped
        else:
            continue
        items.append({"text": value, "input_kind": input_kind_of(value)})
    return items


def _contains_any(text: str, words) -> list:
    return [word for word in words if word and word in text]


def freshness_scope(text: str, identifiers: dict, policy: ReceptionPolicy) -> dict | None:
    """R-3-14 scope: single article / source / category / all (None when unreadable)."""
    rules = policy.rules["freshness"]
    article_urls = [u for u in identifiers["urls"] if is_site_article_url(u, policy.site_url)]
    if article_urls:
        return {"kind": "single_article", "values": article_urls}
    sources = ([u for u in identifiers["urls"] if u not in article_urls]
               + [f"doi:{d}" for d in identifiers["dois"]] + [f"pmid:{p}" for p in identifiers["pmids"]])
    if sources:
        return {"kind": "source", "values": sources}
    names = [n.strip() for n in policy.compiled["quoted_name"].findall(text) if n.strip()]
    has_source_marker = bool(_contains_any(text, rules.get("source_markers", ())))
    if names and has_source_marker:
        return {"kind": "source", "values": names}
    category_types = [type_id for type_id, words in rules.get("category_types", {}).items()
                      if _contains_any(text, words)]
    if _contains_any(text, rules.get("category_markers", ())) or category_types or names:
        values = [f"type:{t}" for t in category_types] + [f"entity:{n}" for n in names]
        return {"kind": "category", "values": values}
    if _contains_any(text, rules.get("all_scope_words", ())):
        return {"kind": "all", "values": []}
    if has_source_marker:
        return {"kind": "source", "values": []}
    return None


def url_tiers(urls, policy: ReceptionPolicy) -> list:
    extra = tuple(policy.rules.get("url_tiers", {}).get("extra_tier_x_domains", ()))
    rules = DOMAIN_RULES + (({"domains": extra, "types": None, "tier": "X"},) if extra else ())
    out = []
    for url in urls:
        if is_site_article_url(url, policy.site_url):
            continue
        tier = classify_tier("", url, rules=rules)
        out.append({"url": url, "tier": tier, "trigger_only": tier == "X"})
    return out


# ---------------------------------------------------------------- judgement

def _kind_by_rules(text, identifiers, attachments_ok, policy):
    """(kind, details) by R-3-10 rules, or (None, {}) when undecided."""
    if attachments_ok:
        return "batch", {"items": []}
    items = _list_items(text, policy)
    if len(items) >= policy.compiled["min_list_items"]:
        return "batch", {"items": items}
    if _contains_any(text, policy.rules["freshness"]["keywords"]):
        return "freshness_scan", {"scope": freshness_scope(text, identifiers, policy)}
    targets = [u for u in identifiers["urls"] if is_site_article_url(u, policy.site_url)]
    if targets:
        return "correction", {"target_urls": targets}
    if not _contains_any(text, policy.rules.get("ambiguity", {}).get("hint_words", ())):
        return "question", {}
    return None, {}


def _details_for_model_kind(kind, text, identifiers, policy):
    if kind == "batch":
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        return {"items": [{"text": line, "input_kind": input_kind_of(line)} for line in lines]}
    if kind == "freshness_scan":
        return {"scope": freshness_scope(text, identifiers, policy)}
    if kind == "correction":
        return {"target_urls": [u for u in identifiers["urls"] if is_site_article_url(u, policy.site_url)]}
    return {}


def judge(event: ReceivedEvent, policy: ReceptionPolicy, *, model_classify=None) -> ReceptionResult:
    """Pure judgement of one event (no records, no logs)."""
    base = {"message_id": event.message_id, "reply_to": event.reply_to}
    if not (event.mentioned and policy.allows(event.author_id, event.channel_id)):
        return ReceptionResult(decision="ignored", reason="not_allowlisted_or_not_mentioned", **base)

    text = event.text
    case_reason = detect_case_consultation(text, policy)
    if case_reason:
        result = ReceptionResult(decision="rejected", reason=case_reason, **base)
        result.reply = build_reply(result, policy.rules)
        return result

    verdicts = [classify_attachment(a, policy) for a in event.attachments]
    refused = [v for v in verdicts if v != "accepted"]
    if refused:
        label = "image" if "image" in refused else "pdf" if "pdf" in refused else "other"
        result = ReceptionResult(decision="unsupported", reason=f"attachment:{label}", **base)
        result.reply = build_reply(result, policy.rules)
        return result
    if not text.strip() and not event.attachments:
        result = ReceptionResult(decision="unsupported", reason="empty_input", **base)
        result.reply = build_reply(result, policy.rules)
        return result

    identifiers = extract_identifiers(text)
    kind, details = _kind_by_rules(text, identifiers, bool(event.attachments), policy)
    classified_by = "rule"
    if kind is None:
        classified_by = "model"
        try:
            kind = model_classify(text) if model_classify is not None else None
        except Exception:  # model unavailable: fall back, never fail reception
            kind = None
        if kind not in KINDS:
            kind, classified_by = policy.model_fallback_kind, "default"
        details = _details_for_model_kind(kind, text, identifiers, policy)

    result = ReceptionResult(
        decision="accepted", reason=f"kind:{kind}", kind=kind, classified_by=classified_by,
        input_kind=input_kind_of(text.strip()) if text.strip() else "text",
        identifiers=identifiers, text=text,
        attachments=[a.to_dict() for a in event.attachments], **base,
    )
    result.items = details.get("items", [])
    result.scope = details.get("scope")
    result.target_urls = details.get("target_urls", [])
    result.url_tiers = url_tiers(identifiers["urls"], policy)
    if kind == "freshness_scan" and result.scope is None:
        result.needs_clarification = "freshness_scope"
    if kind == "correction" and not result.target_urls:
        result.needs_clarification = "correction_target"  # D-33 scene 2
    if any(t["trigger_only"] for t in result.url_tiers):
        result.notes.append("tier_x_url_trigger_only")
    result.reply = build_reply(result, policy.rules)
    return result


def receive(event: ReceivedEvent, policy: ReceptionPolicy, *, store: ReceptionStore | None = None,
            model_classify=None, record: bool = True, clock=now_iso) -> ReceptionResult:
    """Judge with idempotency; record and log (ID, decision, time only) when `record`."""
    if not (event.mentioned and policy.allows(event.author_id, event.channel_id)):
        return judge(event, policy)
    if store is not None:
        previous = store.seen(event.message_id)
        if previous is not None:
            return ReceptionResult(message_id=event.message_id, decision="already_processed",
                                   reason="message_id_seen", previous=previous, reply_to=event.reply_to)
    result = judge(event, policy, model_classify=model_classify)
    if store is not None and record:
        at = clock()
        if not store.record(event.message_id, result.decision, at):
            return ReceptionResult(message_id=event.message_id, decision="already_processed",
                                   reason="message_id_seen", previous=store.seen(event.message_id),
                                   reply_to=event.reply_to)
        store.log(event.message_id, result.decision, result.reason, at)
    return result
