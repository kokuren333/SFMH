"""D-33 scene 1 from the job side: the input's subject splits into several concepts (WP-M2-07B).

S1 calls ``decide`` before its model call. The judgement uses only material S1
already has: the input text and the CKG alias resolution (``find_entity``). No
model is called. A split is: the input, reduced to its subject term (trailing
words such as 「とは」 removed, ``[entity_clarify] strip_suffixes``), is short
(``max_input_chars``), is not the full name of any matching entity, and matches
by name or alias two or more existing entities that are not linked to each other
as ``same_as_candidates`` (different concepts, e.g. 「MS」 = 多発性硬化症 /
僧帽弁狭窄症).

* A job that came through the entry adapter (input ``interactive: true``) writes
  ``clarify/request.json`` (the shape ``harness.entry.ports.FileClarifyPort`` reads)
  and S1 returns ``{"_wait_user": True, ...}``: the executor moves the job to
  WAITING_USER. The entry adapter asks the user; the answer is written to
  ``clarify/answer-<request_id>.json`` and the job is resumed, S1 runs again and
  continues with the chosen candidate as the subject (the term is kept beside it:
  「多発性硬化症（MS）とは」). No answer in 24 hours withdraws the job (entry side).
* Any other job (CLI submission, or ``enabled = false``) cannot be asked: S1 goes on
  with the classifier's own subject and records the candidates in its output
  (``subject_clarification``, ``decided_by: "default"``).
"""

from __future__ import annotations

from harness import util

REQUEST_ID = "s1-entity"
DEFAULTS = {"enabled": True, "max_input_chars": 24, "max_options": 5,
            "strip_suffixes": ("とは何ですか", "とは何か", "とは", "について", "って何", "とは？", "？", "?")}


def settings(config: dict | None) -> dict:
    section = (config or {}).get("entity_clarify") or {}
    out = dict(DEFAULTS)
    for key in ("max_input_chars", "max_options"):
        value = section.get(key, DEFAULTS[key])
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            out[key] = value
    if isinstance(section.get("enabled"), bool):
        out["enabled"] = section["enabled"]
    suffixes = section.get("strip_suffixes", DEFAULTS["strip_suffixes"])
    out["strip_suffixes"] = tuple(sorted((str(s) for s in suffixes if str(s)), key=len, reverse=True))
    return out


def subject_term(text: str, opts: dict) -> str | None:
    """The input reduced to its subject term, or None when it is not a short subject-only post."""
    term = (text or "").strip()
    changed = True
    while changed and term:
        changed = False
        for suffix in opts["strip_suffixes"]:
            if term.endswith(suffix) and len(term) > len(suffix):
                term, changed = term[: -len(suffix)].rstrip(), True
                break
    if not term or len(term) > opts["max_input_chars"] or "\n" in term:
        return None
    return term


def label(candidate: dict) -> str:
    name, en = candidate.get("name_ja") or "", candidate.get("name_en")
    return f"{name}（{en}）" if en and util.normalize_for_search(en) != util.normalize_for_search(name) else name


def candidates(view, term: str, max_options: int) -> list[dict]:
    """Distinct concepts the term names in the CKG (two or more), else []."""
    norm = util.normalize_for_search(term)
    if not norm:
        return []
    records = [r for r in (view.get("entity", eid) for eid in view.find_entity(term, [])) if r]
    if len(records) < 2:
        return []
    for record in records:
        if norm in {util.normalize_for_search(n) for n in (record.get("name_ja"), record.get("name_en")) if n}:
            return []  # the input is an entity's full name: not a split
    # Entities linked as same_as candidates may be one concept: keep one per linked group.
    ids = {r["id"] for r in records}
    parent = {i: i for i in ids}

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for record in records:
        for other in record.get("same_as_candidates") or []:
            if other in ids:
                parent[find(other)] = find(record["id"])
    groups = {}
    for record in sorted(records, key=lambda r: r["id"]):
        groups.setdefault(find(record["id"]), record)
    if len(groups) < 2:
        return []
    chosen = sorted(groups.values(), key=lambda r: (r.get("name_ja") or "", r["id"]))[:max_options]
    out = [{"entity_id": r["id"], "name_ja": r.get("name_ja"), "name_en": r.get("name_en"),
            "entity_type": r.get("entity_type")} for r in chosen]
    for item in out:
        item["label"] = label(item)
    return out


def _read(path):
    try:
        data = util.read_json(path)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _asked_before(ctx) -> bool:
    """True when this job already stopped to ask (an executor `waiting_user` event)."""
    db = getattr(getattr(ctx, "_executor", None), "db", None)
    if db is None:
        return False
    try:
        return any(e["kind"] == "waiting_user" for e in db.events(ctx.job_id))
    except Exception:  # noqa: BLE001 - no history: treat as not asked
        return False


def chosen_from_answer(workspace) -> tuple[dict | None, dict | None]:
    """(request, chosen candidate) from clarify/request.json + answer-<id>.json, else (request, None)."""
    folder = workspace / "clarify"
    request = _read(folder / "request.json")
    if not request or request.get("request_id") != REQUEST_ID:
        return None, None
    answer = _read(folder / f"answer-{REQUEST_ID}.json")
    if not answer:
        return request, None
    options = request.get("candidates") or []
    choice = answer.get("choice")
    if isinstance(choice, int) and not isinstance(choice, bool) and 1 <= choice <= len(options):
        picked = options[choice - 1]
        if not answer.get("label") or answer["label"] == picked.get("label"):
            return request, picked
    for option in options:  # fall back on the label the user saw
        if option.get("label") == answer.get("label"):
            return request, option
    return request, None


def decide(ctx, text: str, payload: dict, view, config: dict | None) -> dict:
    """Before S1's model call. Returns one of
    {"action": "ask", "result": <S1 return value with _wait_user>},
    {"action": "go", "text": <text for the classifier>, "record": <subject_clarification or None>,
     "pending_default": bool}."""
    opts = settings(config)
    request, picked = chosen_from_answer(ctx.workspace)
    if picked is not None:
        term = request.get("term") or ""
        model_text = text.replace(term, f"{picked['name_ja']}（{term}）", 1) if term and term in text else (
            f"{picked['name_ja']}（{text.strip()}）")
        record = {"request_id": REQUEST_ID, "term": term, "candidates": request.get("candidates") or [],
                  "decided_by": "user", "chosen_entity_id": picked.get("entity_id"),
                  "chosen_label": picked.get("label"), "model_input": model_text}
        return {"action": "go", "text": model_text, "record": record, "pending_default": False}
    if payload.get("input_kind", "text") != "text":
        return {"action": "go", "text": text, "record": None, "pending_default": False}
    term = subject_term(text, opts)
    found = candidates(view, term, opts["max_options"]) if term else []
    if len(found) < 2:
        return {"action": "go", "text": text, "record": None, "pending_default": False}
    record = {"request_id": REQUEST_ID, "term": term, "candidates": found, "decided_by": "default",
              "chosen_entity_id": None, "chosen_label": None, "model_input": text}
    can_ask = opts["enabled"] and bool(payload.get("interactive"))
    if can_ask and request is not None and _asked_before(ctx):
        # Resumed without an answer (operator resume): do not ask twice; go on by default.
        record["reason"] = "resumed_without_answer"
        can_ask = False
    if not can_ask:
        record.setdefault("reason", "disabled" if not opts["enabled"] else "not_interactive")
        return {"action": "go", "text": text, "record": record, "pending_default": True}
    util.atomic_write_json(ctx.workspace / "clarify" / "request.json", {
        "request_id": REQUEST_ID, "scene": "entity", "options": [c["label"] for c in found],
        "candidates": found, "term": term})
    return {"action": "ask", "result": {"_wait_user": True, "request_id": REQUEST_ID, "scene": "entity",
                                        "term": term, "options": [c["label"] for c in found]}}


def finish_default(record: dict | None, subject_entity_id: str | None) -> dict | None:
    """CLI default: note which candidate the classifier's subject resolved to (None: another)."""
    if not record or record.get("decided_by") != "default":
        return record
    ids = {c["entity_id"]: c for c in record.get("candidates") or []}
    if subject_entity_id in ids:
        record = dict(record, chosen_entity_id=subject_entity_id, chosen_label=ids[subject_entity_id]["label"])
    return record
