"""S0: validate and retain accepted text/DOI/PMID/URL without model calls.

``submit`` creates a job (M1 behaviour) with a provisional lane from the
rule-only type classification (WP-M2-05). ``submit_checked`` adds the intake
duplicate check, refresh detection and message-ID idempotency (REQ §10.5,
R-3-6); see ``harness.jobs.dedupe``.
"""

import re
from urllib.parse import urlsplit

from harness.util import new_id


def allowed_types(types_dir=None):
    """Type IDs S0 accepts: the type registry (templates/types/*.toml), not a code list."""
    from harness.types import registered_types
    return registered_types(types_dir)


def validate(text, *, type=None, slug=None, types_dir=None):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Input must be nonempty text")
    if type is not None:
        allowed = allowed_types(types_dir)
        if type not in allowed:
            raise ValueError("type must be one of the registered types: " + ", ".join(allowed))
    if slug is not None and not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
        raise ValueError("Slug must contain lowercase ASCII letters, digits and hyphens")
    value = text.strip()
    input_kind = "text"
    if re.fullmatch(r"(?:PMID\s*:\s*)?[0-9]+", value, re.I):
        input_kind = "pmid"
    elif re.match(r"^(?:doi\s*:\s*)?10\.\d{4,9}/\S+$", value, re.I):
        input_kind = "doi"
    elif value.lower().startswith(("http://", "https://")):
        parsed = urlsplit(value)
        if not parsed.hostname or any(char.isspace() for char in value):
            raise ValueError("Invalid input URL")
        input_kind = "url"
    return {"text": text, "input_kind": input_kind, "type": type, "slug": slug}


def provisional_type(text, *, types_dir=None):
    """Rule-only type (``harness.types.classify_by_rules``, no model), or None when the
    rules do not decide or the type registry cannot be read."""
    try:
        from harness import types as type_defs
        decided, _candidates = type_defs.classify_by_rules(text, type_defs.load_all(types_dir))
    except Exception:  # noqa: BLE001 - the lane then falls back as before (REQ §10.4)
        return None
    return decided if isinstance(decided, str) else None


def provisional_lane(db, text, *, kind="question", type=None, types_dir=None):
    """Lane at creation: from the requested type, else the rule-only type (S1 re-lanes later)."""
    return db.lane_resolver(kind, type or provisional_type(text, types_dir=types_dir))


def submit(db, text, *, type=None, slug=None, kind="question"):
    payload = validate(text, type=type, slug=slug)
    job_id = new_id("job")
    db.create(job_id, payload, kind=kind, type=type, queue=True,
              lane=provisional_lane(db, text, kind=kind, type=type))
    return db.get(job_id)


def submit_checked(db, text, *, type=None, slug=None, kind="question", message_id=None, follower=None,
                   ckg=None, config=None, site_url=None, types_dir=None, job_id=None, interactive=False):
    """Intake with the duplicate check (REQ §10.5 (a), R-10-14, R-3-6).

    Returns a dict: ``outcome`` (created / joined / duplicate / seen), ``job``
    (the job created or ridden, else None), ``job_id``, ``kind``, ``type``,
    ``lane``, ``url`` and ``article_id`` (the existing page for duplicate and
    refresh), ``related`` (intake-time hint, R-10-15) and ``message`` (the
    earlier record when seen). ``ckg`` is read only.

    ``job_id`` (WP-M2-07B): the ID to create the job under (the entry adapter reserves it
    before the call); when a job with that ID already exists the call is a retry and returns
    it as ``seen``. ``interactive``: the post came through the entry adapter, so S1 may ask
    the user back (D-33 scene 1); stored in the job input as ``interactive: true``.
    """
    from . import dedupe

    payload = validate(text, type=type, slug=slug, types_dir=types_dir)
    if interactive:
        payload["interactive"] = True
    opts = dedupe.settings(config)
    if site_url is None:
        site_url = str((config or {}).get("site", {}).get("url", ""))
    checked = kind in dedupe.DEDUPE_KINDS
    key = dedupe.query_key(text, type, markers=opts["refresh_markers"]) if checked else None
    refresh = checked and dedupe.is_refresh_request(text, opts["refresh_markers"])
    existing = dedupe.published_for_query(db, key, ckg=ckg, site_url=site_url) if checked else None
    if refresh and existing is not None:
        # R-10-14: a re-submission that asks for an update becomes a refresh job
        # tied to the existing article (the update itself is M3).
        kind = "refresh"
        payload["intake"] = {"query_key": key, "refresh_requested": True,
                             "refresh_of": existing.get("article_id"), "refresh_url": existing.get("url")}
    elif checked:
        payload["intake"] = {"query_key": key, "refresh_requested": refresh}
    lane = provisional_lane(db, text, kind=kind, type=type, types_dir=types_dir)
    duplicate = existing is not None and kind != "refresh"
    if duplicate and message_id is not None:
        # Kept with the message record so a retry of the same message can answer with the URL.
        follower = dict(follower or {}, url=existing.get("url"))
    result = db.intake(job_id or new_id("job"), payload, kind=kind, type=type, lane=lane, query_key=key,
                       message_id=message_id, follower=follower, existing=duplicate, join=checked)
    job = result["job"]
    out = {"outcome": result["outcome"], "job": job, "job_id": job["id"] if job else None,
           "kind": job["kind"] if job else kind, "type": job["type"] if job else type,
           "lane": job["lane"] if job else None, "url": None, "article_id": None, "related": [],
           "message": result["message"]}
    if existing is not None and result["outcome"] in ("duplicate", "created"):
        out.update(url=existing.get("url"), article_id=existing.get("article_id"))
    if result["outcome"] == "created" and kind != "refresh":
        out["related"] = dedupe.related_for_text(ckg, text, site_url=site_url, limit=opts["related_max"])
    return out


def run(ctx):
    extra = getattr(getattr(ctx, "services", None), "extra", None) or {}
    validate(ctx.input["text"], type=ctx.input.get("type"), slug=ctx.input.get("slug"),
             types_dir=extra.get("types_dir"))
    return {"job_id": ctx.job_id, "input": ctx.input}
