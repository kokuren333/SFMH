"""S0: validate and retain accepted text/DOI/PMID/URL without model calls."""

import re
from urllib.parse import urlsplit

from harness.util import new_id


def validate(text, *, type=None, slug=None):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Input must be nonempty text")
    if type not in {None, "cq", "criteria"}:
        raise ValueError("M1 type must be cq or criteria")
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


def submit(db, text, *, type=None, slug=None, kind="question"):
    payload = validate(text, type=type, slug=slug)
    job_id = new_id("job")
    db.create(job_id, payload, kind=kind, type=type, queue=True)
    return db.get(job_id)


def run(ctx):
    validate(ctx.input["text"], type=ctx.input.get("type"), slug=ctx.input.get("slug"))
    return {"job_id": ctx.job_id, "input": ctx.input}
