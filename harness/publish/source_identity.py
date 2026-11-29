"""Source identity across jobs (D-66, Q-15): remap a job diff onto canonical sources.

Jobs running at the same time cannot see each other's sources before S11, so
two jobs may register the same document under different source IDs (PL-0 B and
C, 2026-11-27). Just before the CKG merge (S11, under the publish lock) the
later job's sources are re-pointed to the canonical ones when they are the
same work in the same version with the same content.

Identity key (deterministic, URL-independent):
  content  - source_version.content_hash equal (hash of the retrieved bytes)
  version  - source_version.version_label and published_date equal (NFKC,
             whitespace and case normalized); a different version is never
             the same source, even with equal bytes
  biblio   - source.source_type equal; every strong identifier present on
             both sides (pmid, doi, isbn, approval_no, yj_code,
             trial_registration) equal; tier equal (a remap must not change
             the tier the job's gates relied on)
The URL, title, publisher and jurisdiction are not part of the key: they come
from the retrieval route and the search result, so a different route to the
same document still matches. The canonical record is kept as is (its title is
shown); the replaced IDs and titles are recorded by the caller.

A diff source is remapped only when every one of its source versions matches
versions of one canonical source. Several canonical candidates are resolved
deterministically (same version ID first, then the smallest IDs).
"""

from __future__ import annotations

import re
import shutil
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path

from harness import util
from harness.ckg.diff import read_manifest
from harness.errors import PermanentError

STRONG_IDS = ("pmid", "doi", "isbn", "approval_no", "yj_code", "trial_registration")


def _norm(value) -> str:
    text = unicodedata.normalize("NFKC", "" if value is None else str(value))
    return " ".join(text.split()).casefold()


def _norm_id(kind: str, value) -> str:
    text = _norm(value)
    if kind == "doi":
        for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
            if text.startswith(prefix):
                text = text[len(prefix):]
    if kind == "isbn":
        text = text.replace("-", "").replace(" ", "")
    return text


def version_key(sv: dict) -> tuple[str, str, str]:
    return (sv.get("content_hash") or "", _norm(sv.get("version_label")), _norm(sv.get("published_date")))


def biblio_mismatch(diff_src: dict, canon_src: dict) -> str | None:
    """Why two sources are not the same work, or None."""
    if diff_src.get("source_type") != canon_src.get("source_type"):
        return "source_type"
    if diff_src.get("tier") != canon_src.get("tier"):
        return "tier"
    a, b = diff_src.get("identifiers") or {}, canon_src.get("identifiers") or {}
    for kind in STRONG_IDS:
        if a.get(kind) and b.get(kind) and _norm_id(kind, a[kind]) != _norm_id(kind, b[kind]):
            return kind
    return None


def version_caveat_label(src: dict, sv: dict) -> str | None:
    """The source label S7 bakes into the draft's "基づく版の年" caveat (disclosure.conclusion_caveats)."""
    from harness.write.disclosure import year_of
    year = year_of(sv.get("published_date"))
    if not year:
        return None
    return f"{src.get('title', '')} {sv.get('version_label', '')}（{year}年）".strip()


@dataclass
class RemapPlan:
    mapping: dict[str, str] = field(default_factory=dict)  # old ID -> canonical ID (src_ and sv_)
    drop: list[list[str]] = field(default_factory=list)    # [record_type, id] removed from the diff
    records: list[dict] = field(default_factory=list)      # one entry per remapped source (audit)
    skipped: list[dict] = field(default_factory=list)      # same content, not the same source (audit)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict) -> "RemapPlan":
        return cls(**{k: value.get(k) or ({} if k == "mapping" else []) for k in
                      ("mapping", "drop", "records", "skipped")})


def _diff_records(diff_dir: Path) -> dict[str, dict[str, tuple[str, dict]]]:
    out: dict[str, dict[str, tuple[str, dict]]] = {}
    for op in read_manifest(diff_dir).get("ops", []):
        path = diff_dir / str(op.get("record_type")) / f"{op.get('id')}.json"
        if path.exists():
            out.setdefault(op["record_type"], {})[op["id"]] = (op.get("op"), util.read_json(path))
    return out


def plan(diff_dir: Path | str, store) -> RemapPlan:
    """Compute the remap of `diff_dir` onto the canonical CKG `store` (read only)."""
    diff_dir = Path(diff_dir)
    records = _diff_records(diff_dir)
    sources = {rid: rec for rid, (op, rec) in records.get("source", {}).items()
               if op == "add" and not store.exists("source", rid)}
    versions: dict[str, list[dict]] = {}
    for rid, (op, sv) in records.get("source_version", {}).items():
        if sv.get("source_id") in sources:
            versions.setdefault(sv["source_id"], []).append(sv)
    result = RemapPlan()
    if not versions:
        return result
    by_hash: dict[str, list[dict]] = {}
    wanted = {sv.get("content_hash") for svs in versions.values() for sv in svs}
    for sv in store.iter("source_version"):
        if sv.get("content_hash") in wanted and sv.get("source_id") not in sources:
            by_hash.setdefault(sv["content_hash"], []).append(sv)

    for src_id in sorted(versions):
        src = sources[src_id]
        per_target: dict[str, dict[str, dict]] = {}  # canonical source ID -> {diff sv ID: canonical sv}
        reasons = []
        for sv in sorted(versions[src_id], key=lambda r: r["id"]):
            for cand in by_hash.get(sv.get("content_hash"), []):
                canon_src = store.get("source", cand["source_id"])
                if canon_src is None:
                    continue
                why = ("version" if version_key(cand) != version_key(sv)
                       else biblio_mismatch(src, canon_src))
                if why:
                    reasons.append({"source_version_id": sv["id"], "canonical_source_id": canon_src["id"],
                                    "canonical_source_version_id": cand["id"], "reason": why})
                    continue
                slot = per_target.setdefault(canon_src["id"], {})
                prev = slot.get(sv["id"])
                # Prefer the same version ID, then the smallest canonical version ID.
                if prev is None or ((cand["id"] != sv["id"], cand["id"]) < (prev["id"] != sv["id"], prev["id"])):
                    slot[sv["id"]] = cand
        complete = sorted(t for t, m in per_target.items() if len(m) == len(versions[src_id]))
        if not complete:
            if reasons or per_target:
                result.skipped.append({"source_id": src_id, "title": src.get("title"),
                                       "reasons": reasons or [{"reason": "partial_version_match"}]})
            continue
        target_id = min(complete, key=lambda t: (not any(c["id"] == s for s, c in per_target[t].items()), t))
        target = store.get("source", target_id)
        result.mapping[src_id] = target_id
        result.drop.append(["source", src_id])
        pairs = []
        for sv_id, cand in sorted(per_target[target_id].items()):
            if cand["id"] != sv_id:
                result.mapping[sv_id] = cand["id"]
            result.drop.append(["source_version", sv_id])
            own = next(v for v in versions[src_id] if v["id"] == sv_id)
            pairs.append({"from": sv_id, "to": cand["id"],
                          "key": {"content_hash": cand["content_hash"], "version_label": cand.get("version_label"),
                                  "published_date": cand.get("published_date")},
                          "from_label": version_caveat_label(src, own),
                          "to_label": version_caveat_label(target, cand)})
        result.records.append({
            "from_source_id": src_id, "to_source_id": target_id,
            "from_title": src.get("title"), "to_title": target.get("title"),
            "from_identifiers": src.get("identifiers") or {}, "to_identifiers": target.get("identifiers") or {},
            "source_type": target.get("source_type"), "tier": target.get("tier"),
            "source_versions": pairs,
        })
    return result


def _substitute(value, mapping: dict[str, str]):
    if isinstance(value, str):
        return mapping.get(value, value)
    if isinstance(value, list):
        return [_substitute(v, mapping) for v in value]
    if isinstance(value, dict):
        return {mapping.get(k, k): _substitute(v, mapping) for k, v in value.items()}
    return value


def _dedupe(values: list) -> list:
    out = []
    for v in values:
        if v not in out:
            out.append(v)
    return out


def _fix_article(rec: dict) -> dict:
    cites = rec.get("citations") or []
    targets = [c.get("source_version_id") for c in cites]
    if len(set(targets)) != len(targets):
        # Two citation numbers would point at one document; renumbering is a
        # content change, not an ID substitution (D-66 §5).
        raise PermanentError(f"article/{rec.get('id')}: source remap would merge two citations")
    if "pinned_source_versions" in rec:
        rec["pinned_source_versions"] = _dedupe(rec["pinned_source_versions"])
    return rec


def _fix_draft(rec: dict, remap: RemapPlan) -> dict:
    """Replace the remapped sources' labels in the precomputed version caveat.

    S7 stores the label (title + version label + year) as text, so the ID
    substitution alone would keep the replaced title there. Only whole "、"
    separated items that equal a remapped label are replaced (D-66 §3).
    """
    labels = {pair["from_label"]: pair["to_label"] for r in remap.records for pair in r["source_versions"]
              if pair.get("from_label") and pair.get("to_label")}
    caveats = (rec.get("body") or {}).get("conclusion_caveats")
    if not labels or not isinstance(caveats, dict) or not isinstance(caveats.get("version_year"), str):
        return rec
    text = caveats["version_year"]
    for old, new in sorted(labels.items()):
        bounded = r"(^|、)" + re.escape(old) + r"(?=、|$)"
        text = re.sub(bounded, lambda m: m.group(1) + new, text)
        # Two remapped versions of one canonical source collapse into one item.
        first = re.search(r"(^|、)" + re.escape(new) + r"(?=、|$)", text)
        if first:
            head, tail = text[:first.end()], text[first.end():]
            text = head + re.sub(r"、" + re.escape(new) + r"(?=、|$)", "", tail)
    caveats["version_year"] = text
    return rec


# Fixed wordings in which S4 writes a source title into a claim (s4_extract._claim,
# R-6-19). Only these forms are replaced: a remapped title that appears in a
# claim as ordinary words (not as a source display) is left as written.
CLAIM_TITLE_FORMS = {
    "certainty.note": ("二次情報（{title}）の記載に基づく",),
    "text": ("『{title}』によれば、",),
}
# Looser forms used only to look for a replaced title left behind (record only).
CLAIM_TITLE_LEFTOVER_FORMS = ("（{title}）", "『{title}』")
TITLE_CHECK_SUFFIX = "_titles.json"


def _claim_sources(records: dict[str, dict[str, tuple[str, dict]]], remap: RemapPlan) -> dict[str, list[dict]]:
    """Claim ID -> remap records of the sources its diff snippets came from (before substitution)."""
    by_sv: dict[str, dict] = {}
    for rec in remap.records:
        for pair in rec.get("source_versions") or []:
            by_sv[pair["from"]] = rec
    snip_rec = {sid: by_sv[s.get("source_version_id")] for sid, (_, s) in records.get("snippet", {}).items()
                if s.get("source_version_id") in by_sv}
    out: dict[str, list[dict]] = {}
    for cid, (_, claim) in records.get("claim", {}).items():
        hits = []
        for sid in claim.get("evidence") or []:
            rec = snip_rec.get(sid)
            if rec is not None and rec not in hits:
                hits.append(rec)
        if hits:
            out[cid] = hits
    return out


def _title_pairs(remap_records: list[dict]) -> list[tuple[str, str, list[tuple[str, str]]]]:
    """(old title, new title, [(old label, new label)]) for records whose display changes."""
    out = []
    for rec in remap_records:
        old, new = rec.get("from_title"), rec.get("to_title")
        labels = [(p["from_label"], p["to_label"]) for p in rec.get("source_versions") or []
                  if p.get("from_label") and p.get("to_label") and p["from_label"] != p["to_label"]]
        if old and new and old != new:
            out.append((old, new, labels))
        elif labels:
            out.append(("", "", labels))
    return out


def _replace_claim_titles(claim: dict, remap_records: list[dict]) -> dict:
    """Replace the remapped titles in S4's fixed source wordings of one claim (D-66 remainder).

    Exact matches only: the full source label (title + version + year) and the
    title inside the R-6-19 note / attribution prefix. Other occurrences of the
    old title (as ordinary words) are not touched.
    """
    certainty = claim.get("certainty") if isinstance(claim.get("certainty"), dict) else None
    fields = {"text": claim, "certainty.note": certainty}
    for old, new, labels in _title_pairs(remap_records):
        for name, holder in fields.items():
            key = name.rsplit(".", 1)[-1]
            if holder is None or not isinstance(holder.get(key), str):
                continue
            value = holder[key]
            for old_label, new_label in labels:
                value = value.replace(old_label, new_label)
            if old:
                for form in CLAIM_TITLE_FORMS[name]:
                    value = value.replace(form.format(title=old), form.format(title=new))
            holder[key] = value
    return claim


def claim_title_leftovers(mapped_dir: Path | str, claim_records: dict[str, list[dict]]) -> list[dict]:
    """Replaced titles still shown as a source in remapped claims (record only, never a stop).

    `claim_records` maps claim ID -> remap records (from `_claim_sources`).
    """
    mapped_dir = Path(mapped_dir)
    out = []
    for cid in sorted(claim_records):
        path = mapped_dir / "claim" / f"{cid}.json"
        if not path.exists():
            continue
        claim = util.read_json(path)
        texts = {"text": claim.get("text"), "certainty.note": (claim.get("certainty") or {}).get("note")}
        for old, new, labels in _title_pairs(claim_records[cid]):
            for name, value in texts.items():
                if not isinstance(value, str):
                    continue
                found = [lab for lab, _ in labels if lab in value]
                if old and old not in new:
                    found += [f.format(title=old) for f in CLAIM_TITLE_LEFTOVER_FORMS if f.format(title=old) in value]
                if found:
                    out.append({"claim_id": cid, "field": name, "old_title": old or None, "found": found})
    return out


def write_mapped_diff(diff_dir: Path | str, out_dir: Path | str, remap: RemapPlan) -> Path:
    """Write the remapped copy of a diff (the job's own diff is left untouched).

    Besides the ID substitution, S4's fixed source wordings in the claims that
    came from a remapped source get the canonical title. Replaced titles left in
    those claims are recorded next to the copy (`<out_dir>_titles.json`); the
    record does not stop the remap (the PermanentError conditions are unchanged).
    """
    diff_dir, out_dir = Path(diff_dir), Path(out_dir)
    drop = {tuple(d) for d in remap.drop}
    tmp = out_dir.with_name(out_dir.name + ".tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    claim_records = _claim_sources(_diff_records(diff_dir), remap)
    ops = []
    for op in read_manifest(diff_dir).get("ops", []):
        key = (op.get("record_type"), op.get("id"))
        if key in drop:
            continue
        rec = util.read_json(diff_dir / key[0] / f"{key[1]}.json")
        rec = _substitute(rec, remap.mapping)
        if key[0] == "article":
            rec = _fix_article(rec)
        if key[0] == "draft":
            rec = _fix_draft(rec, remap)
        if key[0] == "claim" and key[1] in claim_records:
            rec = _replace_claim_titles(rec, claim_records[key[1]])
        util.atomic_write_json(tmp / key[0] / f"{key[1]}.json", rec)
        ops.append(op)
    util.atomic_write_json(tmp / "manifest.json", {"ops": ops})
    blob = "\n".join(p.read_text(encoding="utf-8") for p in sorted(tmp.rglob("*.json")))
    # Exact-value substitution must leave no replaced ID behind (e.g. inside text).
    left = sorted(old for old in remap.mapping if old in blob)
    if left:
        shutil.rmtree(tmp)
        raise PermanentError("source remap left references to replaced IDs: " + ", ".join(left[:3]))
    leftovers = claim_title_leftovers(tmp, claim_records)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    tmp.replace(out_dir)
    if claim_records:
        util.atomic_write_json(out_dir.with_name(out_dir.name + TITLE_CHECK_SUFFIX),
                               {"claims_with_remapped_source": len(claim_records), "leftovers": leftovers})
    return out_dir
