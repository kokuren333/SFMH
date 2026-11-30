"""S4: extract claims, verbatim snippets, entities and aliases into the job's CKG diff.

Input (only these, never S3's output JSON details):
- `ckg_diff/source_version/*.json` (and the `source` records they point to),
- S1's output (`type`, `entities`, `pico`) when present,
- source texts from `services.cache.get_text(sv_id)`.

Flow
1. Phase A (parallel per source version, threads): split text into chunks,
   first extraction (role `extract`), snippet existence check with one
   re-quote request, structural checks (A1, every source); then double
   extraction of decisive key numbers (role `second_extract`, different family,
   never shown the first value) (A2, after every first extraction: the
   subject filter before it uses the term synonyms of the whole job, D-119 (b)).
   Results are pure data and are memoised per source version (`extract.<sv>`,
   `double.<sv>`), with `ctx.checkpoint("mid")` after each.
2. Phase B (serial, main thread): locate snippets mechanically, resolve
   entities / append aliases, apply D-10, build claim records and write them.
   D-100: each record's numeric payload is checked against its snippets with
   MC-2's rule (``number_check``) before it is written. D-119: a claim resting
   on a bare table cell or on a garbled operator is discarded and a garbled
   source wording removed (``cell_checks``). D-120: a claim or snippet that the
   canonical CKG already holds with the same content up to the derived fields
   is used in its canonical version and not written (``canonical``); claims and
   snippets of an earlier generation that this run did not write are moved out
   of the diff.

`ctx.memo` runs its function under a lock, so model work is done outside it
(threads) and only stored through it; `_memo_get` probes for an existing memo.
"""

from __future__ import annotations

import copy
import json
import tomllib
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any

from harness import util
from harness.ckg import CKGView, DiffWriter, RecordInvalid, validate_record
from harness.ckg.diff import resolve_now
from harness.errors import PermanentError, SchemaError
from harness.extract import double as dbl
from harness.extract.aliases import sibling_names
from harness.extract import canonical as CN
from harness.extract import cell_checks as CC
from harness.extract.caps import apply_caps
from harness.extract import chunk_select as CS
from harness.extract.chunking import DEFAULT_MAX_CHARS, split_text
from harness.extract.entities import EntityResolver
from harness.extract.flow import add_flow_counts
from harness.extract.locate import locate
from harness.extract import number_check as NC
from harness.extract import quantity_check as QC
from harness.extract import subject_scope as SS
from harness.write import numbers as NP

STAGE = "S4"
SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"
CHECKLIST_PATH = util.ROOT / "prompts" / "misread_checklist.toml"
MISREAD_KEYS = ("subgroup", "analysis_set", "superiority", "noninferiority_margin",
                "relative_or_absolute", "endpoint_kind", "prespecified", "interim")
EVIDENCE_REQUIRED = {"conclusion", "key_number", "harm", "contraindication", "regulatory_jp", "dosage",
                     "insurance", "recommendation", "criteria_item"}
JAPAN_TAGGED = {"recommendation", "dosage", "key_number"}
JAPAN_BASIS = {"regulatory_jp", "dosage", "insurance"}
SECONDARY_SOURCE_TYPES = {"review", "society_commentary", "textbook"}
_ATTRIBUTION = ("によれば", "によると", "の記載", "と報告", "とされ", "と記載", "で報告", "は報告")


class ExtractConfigError(PermanentError):
    """S4 cannot run with this configuration (e.g. same family for both extractions)."""


def load_schema(name: str) -> dict:
    return util.read_json(SCHEMA_DIR / f"{name}.json")


def load_checklist(path: Path | str = CHECKLIST_PATH) -> list[dict]:
    """The fixed misread checklist (R-9-3). Its fields must cover claim.misread exactly."""
    with Path(path).open("rb") as fh:
        items = tomllib.load(fh)["items"]
    fields = [f for it in items for f in it["fields"]]
    if len(items) < 7 or sorted(fields) != sorted(MISREAD_KEYS):
        raise ExtractConfigError("misread_checklist.toml does not cover claim.misread")
    return items


@lru_cache(maxsize=8)
def _normalized_text(text: str) -> str:
    return util.normalize_for_match(text)


def snippet_exists(snippet_text: str, source_text: str) -> bool:
    """``util.snippet_exists`` with the source text normalised once per text (D-121)."""
    needle = util.normalize_for_match(snippet_text)
    return bool(needle) and needle in _normalized_text(source_text)


def check_families(config: dict) -> None:
    models = config["models"]
    fam = {}
    for role in ("extract", "second_extract"):
        alias = models["roles"][role]
        fam[role] = models["families"][alias]["family"].strip().casefold()
    if fam["extract"] == fam["second_extract"]:
        raise ExtractConfigError("extract and second_extract must use different model families (R-9-5)")


# ---------------------------------------------------------------------------
# memo helpers
# ---------------------------------------------------------------------------

class _Missing(Exception):
    pass


def _raise_missing():
    raise _Missing()


def _memo_get(ctx, key: str) -> tuple[bool, Any]:
    try:
        return True, ctx.memo(key, _raise_missing)
    except _Missing:
        return False, None


def _bump(counter: dict, key: str, n: int = 1) -> None:
    counter[key] = counter.get(key, 0) + n


# ---------------------------------------------------------------------------
# Phase A: model work (pure data)
# ---------------------------------------------------------------------------

class Extractor:
    def __init__(self, models: Any, *, job_id: str | None, max_chars: int, now: Any = None):
        self.models = models
        self.job_id = job_id
        self.max_chars = max_chars
        self.now = now
        self.schema = load_schema("extract_claims")
        self.second_schema = load_schema("extract_second")
        self.requote_schema = load_schema("extract_requote")

    def chunks(self, text: str):
        return split_text(text, max_chars=self.max_chars)

    # -- first extraction ------------------------------------------------------
    def extract_source(self, sv: dict, source: dict, text: str, s1: dict, *, select=None) -> dict:
        """First extraction of one source version. ``select(chunks)`` (D-99) returns the
        chunk plan (chunk_select.plan); a chunk planned out is not sent to the model."""
        out = {"sv_id": sv["id"], "source_id": source["id"], "status": "ok", "claims": [],
               "discarded": {}, "discards": [], "chunk_errors": [], "chunks": 0}
        chunks = self.chunks(text)
        out["chunks"] = len(chunks)
        if select is not None:
            entries = select(chunks)
            skip = {e["index"] for e in entries if not e["extract"]}
            out["chunks_skipped"] = CS.skipped(entries)
            chunks = [c for c in chunks if c.index not in skip]
        meta = json.dumps({
            "題名": source.get("title"), "発行主体": source.get("publisher"),
            "種類": source.get("source_type"), "ティア": source.get("tier"),
            "法域": source.get("jurisdiction"), "言語": source.get("language"),
            "版": sv.get("version_label"), "発行日": sv.get("published_date"),
        }, ensure_ascii=False, indent=2)
        subject = json.dumps(_subject_view(s1), ensure_ascii=False, indent=2)
        seen: dict[str, str] = {}      # dedupe key -> surviving claim id (chunk overlap)
        for chunk in chunks:
            try:
                res = self.models.call("extract", "extract_claims", input_text=chunk.text,
                                       schema=self.schema, job_id=self.job_id, stage=STAGE,
                                       variables={"source_meta": meta, "subject": subject,
                                                  "chunk_label": chunk.label})
            except SchemaError as exc:
                out["chunk_errors"].append({"chunk": chunk.index, "error": str(exc)[:200]})
                continue
            out.setdefault("model", {"model_id": res.model_id, "family": res.family,
                                     "prompt_version": res.prompt_version})
            raw_claims = list(res.output.get("claims") or [])
            verified = self._verify_snippets(raw_claims, chunk, text)
            at = resolve_now(self.now)
            local_ids: dict[int, str] = {}
            kept = []
            for i, claim in enumerate(raw_claims):
                snippets, had_snippets = verified[i]
                reason = None
                if had_snippets and not snippets:
                    reason = "snippet_not_found"
                elif not snippets and claim.get("claim_type") in EVIDENCE_REQUIRED:
                    reason = "no_evidence"
                else:
                    reason = _payload_problem(claim)
                if reason:
                    _bump(out["discarded"], reason)
                    out["discards"].append({"reason": reason, "text": (claim.get("text") or "")[:120],
                                            "chunk": chunk.index})
                    continue
                key = util.sha256_json([util.normalize_for_match(claim.get("text") or ""),
                                        claim.get("claim_type"),
                                        sorted(util.normalize_for_match(s["text"]) for s in snippets)])
                if key in seen:
                    local_ids[i] = seen[key]
                    _bump(out["discarded"], "duplicate")
                    continue
                cid = util.new_id("claim")
                seen[key] = cid
                local_ids[i] = cid
                kept.append((i, cid, claim, snippets))
            for i, cid, claim, snippets in kept:
                ja = claim.get("japan_applicability") or None
                basis = []
                if ja:
                    basis = [local_ids[b] for b in ja.get("basis_claim_indexes") or []
                             if isinstance(b, int) and b in local_ids and local_ids[b] != cid]
                out["claims"].append({
                    "id": cid, "chunk": chunk.index, "claim": claim, "snippets": snippets,
                    "basis_ids": sorted(set(basis)),
                    "provenance": {"model": res.model_id, "job_id": self.job_id, "stage": STAGE,
                                   "at": at, "prompt_version": res.prompt_version or None},
                    "family": res.family,
                })
        return out

    def _verify_snippets(self, claims: list[dict], chunk, text: str) -> dict[int, tuple[list, bool]]:
        """Snippet existence check (R-5-1) with exactly one re-quote request per failed snippet."""
        result: dict[int, tuple[list, bool]] = {}
        failed = []   # (request index, claim index, snippet index)
        for i, claim in enumerate(claims):
            snippets = [dict(s) for s in claim.get("snippets") or [] if (s.get("text") or "").strip()]
            result[i] = (snippets, bool(snippets))
            for j, s in enumerate(snippets):
                if not snippet_exists(s["text"], text):
                    failed.append((len(failed), i, j))
        if failed:
            requests = [{"index": k, "claim": claims[i].get("text"),
                         "failed_quote": result[i][0][j]["text"]} for k, i, j in failed]
            fixed: dict[int, str] = {}
            try:
                res = self.models.call("extract", "extract_requote", input_text=chunk.text,
                                       schema=self.requote_schema, job_id=self.job_id, stage=STAGE,
                                       variables={"requests": json.dumps(requests, ensure_ascii=False,
                                                                         indent=2)})
                for q in res.output.get("quotes") or []:
                    if isinstance(q.get("index"), int) and q.get("text"):
                        fixed[q["index"]] = q["text"]
            except SchemaError:
                pass
            for k, i, j in failed:
                new = fixed.get(k)
                snippet = result[i][0][j]
                if new and snippet_exists(new, text):
                    snippet["text"] = new
                else:
                    snippet["text"] = None     # fabricated or unquotable: never enters the diff
        for i, (snippets, had) in result.items():
            result[i] = ([s for s in snippets if s["text"] and snippet_exists(s["text"], text)], had)
        return result

    # -- second extraction ----------------------------------------------------
    def double_extract(self, extract: dict, text: str) -> dict:
        out: dict[str, dict] = {}
        targets = [c for c in extract.get("claims", [])
                   if c["claim"].get("claim_type") == "key_number" and c["claim"].get("decisive")
                   and c["claim"].get("numeric")]
        if not targets:
            return out
        chunks = self.chunks(text)
        for cand in targets:
            claim = cand["claim"]
            numeric = claim["numeric"]
            target = dbl.target_description(numeric, extra_population=claim.get("population"))
            chunk = chunks[cand["chunk"]] if cand["chunk"] < len(chunks) else chunks[-1]
            try:
                res = self.models.call("second_extract", "extract_second", input_text=chunk.text,
                                       schema=self.second_schema, job_id=self.job_id, stage=STAGE,
                                       variables={"target": target})
            except SchemaError as exc:
                out[cand["id"]] = {"status": "disagree", "adopted": None, "second_value": None,
                                   "fields": [], "model": None,
                                   "note": f"第2抽出が失敗（{str(exc)[:120]}）。機械照合で決着せず"}
                continue
            first_family = (cand.get("family") or "").casefold()
            if first_family and first_family != "fake" and first_family == (res.family or "").casefold():
                raise ExtractConfigError("second extraction ran on the same model family as the first")
            evidence = [s["text"] for s in cand["snippets"]]
            snip = res.output.get("snippet")
            verified = bool(snip) and snippet_exists(snip, text)
            if verified:
                evidence.append(snip)
            outcome = dbl.compare(dbl.first_values(numeric), res.output, evidence)
            outcome["model"] = res.model_id
            outcome["second_snippet_verified"] = verified
            out[cand["id"]] = outcome
        return out


def _subject_view(s1: dict) -> dict:
    ents = []
    for e in s1.get("entities") or []:
        if isinstance(e, dict):
            ents.append({k: e.get(k) for k in ("name_ja", "name_en", "name", "entity_type", "role") if e.get(k)})
        elif isinstance(e, str):
            ents.append({"name": e})
    return {"型": s1.get("type"), "実体": ents, "PICO": s1.get("pico")}


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _payload_problem(claim: dict) -> str | None:
    if _blank(claim.get("text")):
        return "invalid"
    ct = claim.get("claim_type")
    if ct == "key_number":
        num, mis = claim.get("numeric"), claim.get("misread")
        if not num or _blank(num.get("measure")) or _blank(num.get("value")):
            return "incomplete_payload"
        if not mis or any(_blank(mis.get(k)) for k in MISREAD_KEYS):
            return "misread_incomplete"
    if ct == "recommendation":
        rec = claim.get("recommendation")
        if not rec or _blank(rec.get("target_name")) or _blank(rec.get("intervention_name")):
            return "incomplete_payload"
    if ct == "criteria_item":
        crit = claim.get("criteria_item")
        if not crit or _blank(crit.get("group")) or _blank(crit.get("logic")):
            return "incomplete_payload"
    return None


# ---------------------------------------------------------------------------
# Phase B: records
# ---------------------------------------------------------------------------

def _is_secondary(source: dict, claim: dict) -> bool:
    return (source.get("tier") == "B" or source.get("source_type") in SECONDARY_SOURCE_TYPES
            or bool(claim.get("secondary_report")))


def _certainty(raw: dict, source: dict) -> dict:
    level = raw.get("level") or "not_rated"
    origin = raw.get("origin") or "harness"
    note = raw.get("note")
    stype = source.get("source_type")
    allowed = (origin == "guideline" and stype == "guideline") or \
              (origin == "sr" and stype in ("sr_ma", "guideline")) or origin == "harness"
    if not allowed:
        note = ((note + " ") if note else "") + f"（由来 {origin} は出典の種類 {stype} と合わないため harness 評価として記録）"
        origin = "harness"
    return {"level": level, "origin": origin, "note": note}


def _numeric(raw: dict, changes: list | None = None) -> dict:
    arms = []
    for a in raw.get("arms") or []:
        if _blank(a.get("label")):
            continue
        ev, tot = a.get("events"), a.get("total")
        arms.append({"label": a["label"].strip(),
                     "events": ev if isinstance(ev, int) and ev >= 0 else None,
                     "total": tot if isinstance(tot, int) and tot >= 0 else None,
                     "rate": a.get("rate")})
    out = {"measure": raw["measure"].strip(), "value": raw["value"],
           "ci_low": raw.get("ci_low"), "ci_high": raw.get("ci_high"), "ci_level": raw.get("ci_level"),
           "unit": raw.get("unit"), "follow_up": raw.get("follow_up"), "arms": arms,
           "population": raw.get("population")}
    # D-67: labelled quantities (participant flow, dropouts with reasons), the
    # denominator stage of the value, and the source wording of a converted value.
    quantities = []
    for q in raw.get("quantities") or []:
        if not isinstance(q, dict) or _blank(q.get("label")) or _blank(q.get("value")):
            continue
        quantities.append({"label": str(q["label"]).strip(), "value": q["value"],
                           "unit": (str(q["unit"]).strip() or None) if q.get("unit") is not None else None,
                           "stage": NP.normalize_stage(q.get("stage")),
                           "analysis_set": (str(q["analysis_set"]).strip() or None) if q.get("analysis_set") else None,
                           "reason": (str(q["reason"]).strip() or None) if q.get("reason") else None})
    if quantities:
        out["quantities"] = quantities
        # D-71: a quantity's value is one finite number; a range / bound / words stay
        # word for word in ``worded_quantities`` (never converted into a number).
        found = QC.check_numeric(out)
        if changes is not None:
            changes += found
    if NP.normalize_stage(raw.get("stage")):
        out["stage"] = NP.normalize_stage(raw.get("stage"))
    for key in ("source_expression", "conversion"):
        if not _blank(raw.get(key)):
            out[key] = str(raw[key]).strip()
    return out


def annotate_conversion(numeric: dict, texts: list[str]) -> None:
    """D-67: a value converted from the source wording is never silent.

    When the numeric value does not occur in the evidence snippets but a wording
    there converts to it (「８割」→80, "Twenty-nine"→29), record that wording as
    ``source_expression`` (the renderer shows it, MC-2 checks it). A source
    expression the extractor gave that is not in the snippets is dropped, so
    MC-2 judges the bare value.
    """
    expr = numeric.get("source_expression")
    if expr and not NP.expression_in(expr, texts):
        numeric.pop("source_expression", None)
        numeric.pop("conversion", None)
        expr = None
    v = numeric.get("value")
    if expr or isinstance(v, bool) or not isinstance(v, (int, float)):
        return
    if any(util.number_in_text(v, t) for t in texts):
        return
    found = NP.find_conversion(v, texts)
    if found:
        numeric["source_expression"] = found[0]
        numeric["conversion"] = found[1] + "（抽出時の換算を機械で検出し原文の表記を併記）"


class RecordBuilder:
    def __init__(self, *, view: CKGView, writer: DiffWriter, resolver: EntityResolver,
                 s1_subjects: list[dict], canonical: Any = None):
        self.view = view
        self.writer = writer
        self.resolver = resolver
        self.s1_subjects = s1_subjects
        self.quantity_changes: list[dict] = []
        self.number_fields_removed: list[dict] = []   # D-100
        self.garble_expressions_removed: list[dict] = []   # D-119 (d)
        self.garbled_sources: dict[str, dict] = {}     # D-119 (d): sv_id -> garble profile
        # D-120: the canonical CKG itself (``services.ckg``), never the view (the view prefers the diff).
        self.ledger = CN.CanonicalLedger(canonical)
        self.written_ids: set[tuple[str, str]] = set()     # records this run wrote to the diff
        self.canonical_claims: dict[str, dict] = {}        # claim id -> the job version not written
        self.discarded_canonical: list[dict] = []          # discarded claims that the canonical CKG holds

    def _snippet(self, sv: dict, s: dict, text: str) -> dict:
        """The job version of a snippet (the canonical one is chosen when it is written, D-120)."""
        sid = util.new_id("snippet", sv["id"], s["text"])
        return {"id": sid, "record_type": "snippet", "schema_version": 1,
                "source_version_id": sv["id"],
                "locator": locate(s["text"], text, snippet_type=s.get("snippet_type") or "body",
                                  hint=s.get("locator_hint")),
                "text": s["text"], "snippet_type": s.get("snippet_type") or "body",
                "hash": util.sha256_text(s["text"])}

    def _discard(self, counts: dict, discards: list, reason: str, cand: dict, raw: dict, **extra) -> None:
        _bump(counts, reason)
        entry = {"reason": reason, "text": raw["text"][:120], **extra}
        if reason in (CC.TABLE_REASON, CC.GARBLE_REASON):
            entry["claim_id"] = cand["id"]
        discards.append(entry)
        canon = self.ledger.canonical.get("claim", cand["id"]) if self.ledger.canonical is not None else None
        if canon is not None:
            self.discarded_canonical.append({"claim_id": cand["id"], "reason": reason})

    def build(self, sv: dict, source: dict, text: str, extract: dict, doubles: dict,
              counts: dict, discards: list) -> tuple[list[dict], dict]:
        """Write snippets/entities/claims for one source version.

        Returns (the job's claims of this source: written or canonical versions, double tally).
        """
        tally = {"agree": 0, "machine_resolved": 0, "disagree": 0}
        built: list[tuple[dict, list[dict], dict]] = []
        garble = CC.garble_profile(text)
        if garble["garbled"]:
            self.garbled_sources[sv["id"]] = garble
        for cand in extract.get("claims", []):
            raw = cand["claim"]
            snippets = [self._snippet(sv, s, text) for s in cand["snippets"]]
            entities, names = [], {}
            raw_entities = [e for e in raw.get("entities") or [] if isinstance(e, dict)]
            for k, ent in enumerate(raw_entities):
                try:
                    eid = self.resolver.resolve(ent, source_id=source["id"],
                                                siblings=sibling_names(raw_entities, k))
                except ValueError:
                    continue
                pair = {"entity_id": eid, "role": ent.get("role") or "mention"}
                if pair not in entities:
                    entities.append(pair)
                for n in (ent.get("name_ja"), ent.get("name_en"),
                          *[a.get("text") for a in ent.get("aliases") or []]):
                    if n:
                        names.setdefault(util.normalize_for_search(n), eid)
            if not entities:
                entities = [{"entity_id": e, "role": "subject"} for e in self.s1_subjects]
            if not entities:
                self._discard(counts, discards, "no_entity", cand, raw)
                continue
            record = self._claim(cand, raw, source, snippets, entities, names, doubles, tally)
            if record is None:
                self._discard(counts, discards, "incomplete_payload", cand, raw)
                continue
            texts = CC.snippet_texts(snippets)
            # D-119 (d): in a source whose 「=」 was extracted as 「5」, a source wording with that
            # 「5」 is not shown; the value is then checked bare like any other.
            if garble["garbled"]:
                expr = CC.drop_garbled_expression(record)
                if expr:
                    self.garble_expressions_removed.append({"claim_id": record["id"], "sv_id": sv["id"],
                                                            "source_expression": expr})
            # D-100: the payload against its own snippets with MC-2's rule. A main value not
            # in the source discards the claim (MC-2 would drop it, D-59); a side field the
            # extraction filled in (ci_level) is removed (F-4).
            checked, removed = NC.apply(record, texts)
            if checked.discard:
                self._discard(counts, discards, NC.REASON, cand, raw, claim_type=raw.get("claim_type"),
                              decisive=bool(raw.get("decisive")), values=checked.main[:6])
                continue
            # D-119 (d): a main value found only through an operator 「5」 is not a value.
            if garble["garbled"]:
                values = CC.garbled_values(record, texts)
                if values:
                    self._discard(counts, discards, CC.GARBLE_REASON, cand, raw,
                                  claim_type=raw.get("claim_type"), values=values)
                    continue
            # D-119 (a): a number of a bare table cell (no row / column heading in the evidence).
            cell = CC.table_cell_check(raw.get("text") or "", record, texts)
            if cell:
                self._discard(counts, discards, CC.TABLE_REASON, cand, raw, claim_type=raw.get("claim_type"),
                              rule=cell["rule"], values=cell["values"])
                continue
            if removed:
                self.number_fields_removed.append({"claim_id": record["id"], "sv_id": sv["id"], "fields": removed})
            built.append((record, snippets, cand))

        kept = {r["id"]: r for r, _, _ in built}
        claims = []
        for record, snippets, cand in built:
            self._japan(record, cand, kept)
            try:
                validate_record(record, "claim")
                for s in snippets:
                    validate_record(s, "snippet")
            except RecordInvalid as exc:
                _bump(counts, "schema_invalid")
                discards.append({"reason": "schema_invalid", "text": record["text"][:120],
                                 "detail": str(exc)[:200]})
                continue
            # D-120: a record the canonical CKG holds, the same up to the derived fields, is used
            # in its canonical version and not written; any other difference is written and listed.
            for s in snippets:
                if self.ledger.decide(s):
                    self.writer.add(s)
                    self.written_ids.add(("snippet", s["id"]))
            if self.ledger.decide(record):
                self.writer.add(record)
                self.written_ids.add(("claim", record["id"]))
                self.canonical_claims.pop(record["id"], None)
            else:
                self.canonical_claims[record["id"]] = record
            claims.append(record)
        return claims, tally

    def _claim(self, cand, raw, source, snippets, entities, names, doubles, tally) -> dict | None:
        ct = raw["claim_type"]
        text = raw["text"].strip()
        certainty = _certainty(raw.get("certainty") or {}, source)
        if _is_secondary(source, raw):
            if not any(p in text for p in _ATTRIBUTION):
                label = source.get("title") or source.get("publisher") or "二次情報"
                text = f"『{label}』によれば、{text}"
            certainty["note"] = ((certainty["note"] + " ") if certainty.get("note") else "") + \
                "二次情報（" + (source.get("title") or source["id"]) + "）の記載に基づく（R-6-19）"
        record = {
            "id": cand["id"], "record_type": "claim", "schema_version": 1,
            "text": text, "claim_type": ct, "entities": entities,
            "evidence": [s["id"] for s in snippets], "certainty": certainty,
            "jurisdiction": raw.get("jurisdiction") or source.get("jurisdiction") or "OTHER",
            "population": (raw.get("population") or "").strip() or "該当なし",
            "decisive": bool(raw.get("decisive")) and ct == "key_number",
            "severe": bool(raw.get("severe")),
            "provenance": cand["provenance"], "review_state": None, "status": "active",
            "superseded_by": None, "relations": [],
        }
        mis = raw.get("misread")
        if mis and all(not _blank(mis.get(k)) for k in MISREAD_KEYS):
            record["misread"] = {k: mis[k].strip() for k in MISREAD_KEYS}
        if raw.get("numeric") and not _blank(raw["numeric"].get("measure")) \
                and not _blank(raw["numeric"].get("value")):
            found: list[dict] = []
            record["numeric"] = _numeric(raw["numeric"], found)
            self.quantity_changes += [dict(ch, claim_id=cand["id"]) for ch in found]
            annotate_conversion(record["numeric"], [s.get("text") or "" for s in snippets])
        if ct == "key_number":
            if "numeric" not in record or "misread" not in record:
                return None
            # A key number demoted by the caps (caps.py) keeps the double extraction it had:
            # a split value stays recorded as a split and hidden by the renderer.
            if record["decisive"] or doubles.get(cand["id"]):
                d = doubles.get(cand["id"]) or {
                    "status": "disagree", "adopted": None, "second_value": None, "model": None,
                    "note": "第2抽出の結果がない。機械照合で決着せず"}
                if d.get("adopted") == "second" and d.get("second_value"):
                    for f in dbl.NUMERIC_FIELDS:
                        record["numeric"][f] = d["second_value"].get(f)
                # WP-M2-10: a unit/operator settled from the snippets (e.g. the unit 「点」
                # written after the number that the first extraction left blank).
                for f, v in (d.get("adopt_fields") or {}).items():
                    if f in ("value", "unit"):
                        record["numeric"][f] = v
                record["double_extraction"] = {"status": d["status"], "second_value": d.get("second_value"),
                                               "model": d.get("model"), "note": d.get("note")}
                tally[d["status"]] = tally.get(d["status"], 0) + 1
            else:
                record["double_extraction"] = {"status": "not_applicable", "second_value": None,
                                               "model": None, "note": None}
        if ct == "recommendation":
            rec = raw["recommendation"]
            target = names.get(util.normalize_for_search(rec["target_name"]))
            interv = names.get(util.normalize_for_search(rec["intervention_name"]))
            if not target or not interv:
                return None
            record["recommendation"] = {"target_entity_id": target, "intervention_entity_id": interv,
                                        "direction": rec.get("direction") or "not_stated",
                                        "strength": rec.get("strength"), "issuer": rec.get("issuer")}
        if raw.get("criteria_item"):
            c = raw["criteria_item"]
            if not _blank(c.get("group")) and not _blank(c.get("logic")):
                order = c.get("order") if isinstance(c.get("order"), int) and c["order"] >= 0 else 0
                record["criteria_item"] = {"group": c["group"].strip(), "order": order,
                                           "logic": c["logic"].strip()}
        if ct == "criteria_item" and "criteria_item" not in record:
            return None
        return record

    def _japan(self, record: dict, cand: dict, kept: dict) -> None:
        """R-6-20〜22: tag foreign-origin usage claims; never guess (default unverified)."""
        if record["jurisdiction"] == "JP":
            return
        raw = (cand["claim"].get("japan_applicability") or {})
        if record["claim_type"] not in JAPAN_TAGGED and not raw:
            return
        value = raw.get("value") or "unverified"
        basis = [b for b in cand.get("basis_ids", [])
                 if b in kept and kept[b]["claim_type"] in JAPAN_BASIS]
        if value == "unverified" or not basis:
            record["japan_applicability"] = {"value": "unverified", "basis_claim_ids": []}
        else:
            record["japan_applicability"] = {"value": value, "basis_claim_ids": basis}


# ---------------------------------------------------------------------------
# stage entry point
# ---------------------------------------------------------------------------

def _s1_output(ctx) -> dict:
    try:
        return ctx.outputs("S1") or {}
    except (KeyError, FileNotFoundError):
        return {}


def list_source_versions(workspace: Path) -> list[dict]:
    d = Path(workspace) / "ckg_diff" / "source_version"
    out = []
    if d.is_dir():
        for path in sorted(d.glob("sv_*.json")):
            rec = util.read_json(path)
            if rec.get("record_type") == "source_version":
                out.append(rec)
    return out


def run(ctx, *, now: Any = None, max_chars: int | None = None) -> dict:
    services = ctx.services
    config = services.config
    check_families(config)
    load_checklist()
    if services.models is None or services.cache is None or services.ckg is None:
        raise PermanentError("S4 needs services.models, services.cache and services.ckg")
    now = now if now is not None else services.extra.get("now")
    max_chars = max_chars or services.extra.get("extract_max_chars") or DEFAULT_MAX_CHARS
    job_id = ctx.job_id if util.is_valid_id(str(ctx.job_id), "job") else None
    workspace = Path(ctx.workspace)
    s1 = _s1_output(ctx)

    view = CKGView(services.ckg, workspace / "ckg_diff")
    svs = list_source_versions(workspace)
    sources = {sv["id"]: view.get("source", sv["source_id"]) for sv in svs}
    texts: dict[str, str | None] = {}
    report: dict[str, dict] = {}
    pending = []
    extracts: dict[str, dict] = {}
    doubles: dict[str, dict] = {}
    for sv in svs:
        src = sources[sv["id"]]
        status = None
        if src is None:
            status = "no_source"
        elif src.get("tier") == "X":
            status = "tier_x"     # R-6-3: never evidence
        else:
            texts[sv["id"]] = services.cache.get_text(sv["id"])
            if not texts[sv["id"]]:
                status = "no_text"
        if status:
            report[sv["id"]] = {"status": status, "chunks": 0, "claims": 0, "discarded": {}, "chunk_errors": 0}
            continue
        have_e, ex = _memo_get(ctx, f"extract.{sv['id']}")
        have_d, db = _memo_get(ctx, f"double.{sv['id']}")
        if have_e:
            extracts[sv["id"]] = ex
        if have_d:
            doubles[sv["id"]] = db
        if not (have_e and have_d):
            pending.append(sv)

    extractor = Extractor(services.models, job_id=job_id, max_chars=max_chars, now=now)
    # D-73: the job's subject terms (S1's P/I/C names and aliases), fixed before phase A.
    # D-98: the same terms split into the subject's agents and its context (guidelines).
    scope = SS.build_scope(s1, view)
    terms = scope.all
    workers = max(1, int(config["models"].get("max_parallel_per_job", 1)))

    ok_svs = [sv for sv in svs if sv["id"] not in report]

    def run_pool(items: list[dict], fn, keys: tuple[str, ...]) -> None:
        errors = []
        if not items:
            return
        stores = {"extract": extracts, "double": doubles}
        with ThreadPoolExecutor(max_workers=min(workers, len(items))) as pool:
            futures = [(sv, pool.submit(fn, sv)) for sv in items]
            for sv, fut in futures:
                try:
                    values = fut.result()
                except BaseException as exc:   # keep finished work memoised, then re-raise
                    errors.append(exc)
                    continue
                for key, value in zip(keys, values):
                    stores[key][sv["id"]] = ctx.memo(f"{key}.{sv['id']}", lambda value=value: value)
                    ctx.checkpoint("mid")
        if errors:
            raise errors[0]

    def first(sv: dict) -> dict:
        ex = extracts.get(sv["id"])
        if ex is None:
            src, text = sources[sv["id"]], texts[sv["id"]]
            # D-99: chunks of a long guideline planned out before any model call.
            ex = extractor.extract_source(sv, src, text, s1,
                                          select=lambda chunks: CS.plan(chunks, src, text, scope))
        return ex

    def second(sv: dict, ex: dict) -> dict:
        # The raw extraction is memoised as is; no second extraction for an off-subject claim.
        in_scope = SS.filter_extract(ex, sources[sv["id"]], terms, scope=scope, text=texts[sv["id"]])[0]
        return extractor.double_extract(in_scope, texts[sv["id"]])

    if SS.term_job(scope):
        # D-119 (b): the term synonyms come from every source's first extraction, so a term job
        # runs all first extractions (A1) before the subject filter and the double extractions (A2);
        # phase B then judges with the same terms.
        run_pool([sv for sv in pending if sv["id"] not in extracts], lambda sv: (first(sv),), ("extract",))
        SS.with_term_terms(scope, [extracts[sv["id"]] for sv in ok_svs])
        run_pool([sv for sv in pending if sv["id"] not in doubles],
                 lambda sv: (second(sv, extracts[sv["id"]]),), ("double",))
    else:
        def work(sv: dict):
            ex = first(sv)
            return ex, second(sv, ex)
        run_pool(pending, work, ("extract", "double"))

    writer = DiffWriter(workspace, base=services.ckg, now=now)
    s1_subjects = [e.get("entity_id") for e in s1.get("entities") or []
                   if isinstance(e, dict) and e.get("entity_id") and e.get("role", "subject") == "subject"
                   and view.get("entity", e["entity_id"]) is not None]
    resolver = EntityResolver(view, writer, job_id=job_id, now=now,
                              preferred=[e for e in s1.get("entities") or [] if isinstance(e, dict)])
    builder = RecordBuilder(view=view, writer=writer, resolver=resolver, s1_subjects=s1_subjects,
                            canonical=services.ckg)
    totals = {"agree": 0, "machine_resolved": 0, "disagree": 0}
    discarded_total: dict[str, int] = {}
    discards = []
    claim_ids = []
    # WP-M2-10: participant-flow counts next to the evidence (D-67), then the caps on
    # conclusion / decisive marks per source and per job. Both are deterministic over
    # the memoised phase-A data, so a resumed run gives the same records.
    # D-73: a multi-topic source (a PMDA safety-information issue) keeps only the claims
    # that mention the job's subject (S1's P/I/C); the others are recorded as discarded.
    scope_report: dict[str, dict] = {}
    for sv in ok_svs:
        extracts[sv["id"]], _dropped, tally = SS.filter_extract(extracts[sv["id"]], sources[sv["id"]], terms,
                                                                scope=scope, text=texts[sv["id"]])
        if tally.get("applied"):
            scope_report[sv["id"]] = tally
    flow_items: list[dict] = []
    for sv in ok_svs:
        extracts[sv["id"]], added = add_flow_counts(extracts[sv["id"]], texts[sv["id"]])
        flow_items += [dict(a, sv_id=sv["id"]) for a in added]
    capped, cap_report = apply_caps([{"sv_id": sv["id"], "source": sources[sv["id"]],
                                      "extract": extracts[sv["id"]]} for sv in ok_svs])
    extracts.update(capped)
    for sv in svs:
        if sv["id"] in report:
            continue
        ex = extracts[sv["id"]]
        counts = dict(ex.get("discarded") or {})
        sv_discards = [dict(d, sv_id=sv["id"]) for d in ex.get("discards") or []]
        claims, tally = builder.build(sv, sources[sv["id"]], texts[sv["id"]], ex,
                                      doubles.get(sv["id"]) or {}, counts, sv_discards)
        for k, v in tally.items():
            totals[k] = totals.get(k, 0) + v
        for k, v in counts.items():
            _bump(discarded_total, k, v)
        discards += [dict(d, sv_id=sv["id"]) for d in sv_discards]
        claim_ids += [c["id"] for c in claims]
        report[sv["id"]] = {"status": "ok", "chunks": ex.get("chunks", 0), "claims": len(claims),
                            "discarded": counts, "chunk_errors": len(ex.get("chunk_errors") or [])}
        if ex.get("chunks_skipped"):
            report[sv["id"]]["chunks_skipped"] = list(ex["chunks_skipped"])

    # D-120: claims and snippets an earlier generation wrote that this run did not (a canonical
    # version now, or discarded by the current post-processing) leave the diff.
    retired = CN.retire_stale(workspace, builder.written_ids, stamp=resolve_now(now))
    created = set(resolver.local)
    in_diff = {e["entity_id"] for c in claims_written(builder) for e in c.get("entities") or []}
    in_canonical = {e["entity_id"] for cid in builder.canonical_claims
                    for e in (services.ckg.get("claim", cid) or {}).get("entities") or []}
    by_job_version = {e["entity_id"] for c in builder.canonical_claims.values() for e in c.get("entities") or []}
    unreferenced = sorted((created & by_job_version) - in_diff - in_canonical)

    return {
        "source_versions": report,
        "claims_total": len(claim_ids),
        "claim_ids": sorted(claim_ids),
        "discarded_total": discarded_total,
        "discards": discards,
        "double_extraction": {**totals, "total": sum(totals.values())},
        "entities": {"new": resolver.new_count, "aliases_added": resolver.aliases_added},
        "alias_rejections": list(resolver.alias_rejections),
        "claim_caps": cap_report,
        "flow_counts": {"added": len(flow_items), "items": flow_items},
        "subject_scope": {"terms": terms.sorted_terms(), **scope.record(), "source_versions": scope_report,
                          "dropped": sum(t["dropped"] for t in scope_report.values())},
        "quantity_checks": {"changed": len(builder.quantity_changes), "items": builder.quantity_changes},
        # D-100: MC-2's number rule at extraction (discards are in ``discards`` as number_not_in_snippet).
        "number_check": {"discarded": discarded_total.get(NC.REASON, 0),
                         "fields_removed": len(builder.number_fields_removed),
                         "items": builder.number_fields_removed},
        # D-119 (a), (d): discards are in ``discards`` as table_cell_only / garbled_operator.
        "table_cells": {"discarded": discarded_total.get(CC.TABLE_REASON, 0)},
        "garble": {"discarded": discarded_total.get(CC.GARBLE_REASON, 0),
                   "sources": builder.garbled_sources,
                   "source_expressions_removed": builder.garble_expressions_removed},
        # D-120: records used in their canonical version (not written; ``fields`` empty when
        # identical) and records written although the canonical one differs outside the derived fields.
        "canonical_versions": builder.ledger.versions_list(),
        "canonical_conflicts": builder.ledger.conflicts_list(),
        "canonical": {"claims": len(builder.canonical_claims),
                      "snippets": sum(1 for v in builder.ledger.versions if v[0] == "snippet"),
                      "conflicts": len(builder.ledger.conflicts),
                      "discarded_claims_in_canonical": builder.discarded_canonical,
                      "entities_unreferenced": unreferenced,
                      "retired_from_diff": retired},
    }


def claims_written(builder: RecordBuilder) -> list[dict]:
    """The claim records this run wrote to the diff (read back from the writer)."""
    return [builder.writer.get("claim", rid) or {} for rt, rid in sorted(builder.written_ids) if rt == "claim"]
