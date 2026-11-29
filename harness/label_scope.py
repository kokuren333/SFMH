"""Drugs whose package inserts an article must cover, and the label claims about them.

Shared by S5 (H1, D-92) and S9 (MC-16) so that both judge the same set of drugs
the same way. S9's MC-16 was the only user before COND1_FIX2; its behaviour is
unchanged (the functions moved here verbatim and ``harness.gate.checks`` still
exposes them under their old names).

The set of drugs (``drug_entity_ids``) is taken from the article's entity
references — which S7 builds from S1 only (``article_entity_refs``) — with role
``subject`` / ``primary`` and entity type ``drug``, plus S1's PICO intervention
when it is a drug. S5 has no article yet, so it builds the same references from
S1 with the same function S7 uses.

No dependency on ``harness.write`` / ``harness.gate`` (both import this module).
"""

from __future__ import annotations

from typing import Any, Iterable

from harness import util

LABEL_NOT_STATED = "記載なし"
LABEL_KINDS = (("contraindication", "禁忌"), ("severe_harm", "重大な害"))


def article_entity_refs(s1: dict | None) -> list[dict]:
    """The article's ``entities`` as S7 writes them (from S1 only). Empty when S1 has none."""
    s1 = s1 or {}
    refs: list[dict] = []
    for e in s1.get("entities") or []:
        if isinstance(e, dict) and e.get("entity_id"):
            refs.append({"entity_id": e["entity_id"],
                         "role": e.get("role") if e.get("role") in ("subject", "primary", "mention") else "primary"})
        elif isinstance(e, str):
            refs.append({"entity_id": e, "role": "primary"})
    if s1.get("subject_entity_id") and not any(r["entity_id"] == s1["subject_entity_id"] for r in refs):
        refs.insert(0, {"entity_id": s1["subject_entity_id"], "role": "subject"})
    if refs and not any(r["role"] == "subject" for r in refs):
        refs[0]["role"] = "subject"
    return refs


def drug_entity_ids(entity_refs: Iterable[dict] | None, s1: dict | None, ckg: Any) -> list[str]:
    """Drugs that are the subject or the intervention of the article (by entity role)."""
    def is_drug(eid):
        ent = ckg.get("entity", eid)
        return bool(ent) and ent.get("entity_type") == "drug"

    out: dict[str, None] = {}
    for ref in entity_refs or []:
        if ref.get("role") in ("subject", "primary") and is_drug(ref["entity_id"]):
            out.setdefault(ref["entity_id"], None)
    pico = (s1 or {}).get("pico") or {}
    inter = pico.get("intervention") if isinstance(pico, dict) else None
    if isinstance(inter, dict) and inter.get("entity_id") and is_drug(inter["entity_id"]):
        out.setdefault(inter["entity_id"], None)
    # REQ MC-16 scopes this to the article's subject / intervention drugs. Drugs
    # merely tagged on a conclusion claim (e.g. a comparator group of a
    # meta-analysis) are not added (PL-0 A, D-58).
    return list(out)


def evidence_chain(claim: dict, ckg: Any) -> list[tuple[str, dict | None, dict | None, dict | None]]:
    """(snippet_id, snippet, source_version, source) for every evidence item of a claim."""
    out = []
    for snp_id in claim.get("evidence", []) or []:
        snp = ckg.get("snippet", snp_id)
        sv = ckg.get("source_version", snp.get("source_version_id")) if snp else None
        src = ckg.get("source", sv.get("source_id")) if sv else None
        out.append((snp_id, snp, sv, src))
    return out


def drug_names(ent: dict) -> set[str]:
    names = [ent.get("name_ja"), ent.get("name_en")]
    names += [a.get("text") if isinstance(a, dict) else a for a in ent.get("aliases") or []]
    return {n for n in (util.normalize_for_match(x or "") for x in names) if len(n) >= 3}


def drug_related(ckg: Any, drug_id: str, entity_id: str) -> bool:
    """The claim entity is the drug itself, or a drug whose name contains / is contained in
    one of the drug's names (class or ingredient -> product: レボドパ -> レボドパ・カルビドパ水和物,
    ドパミンアゴニスト [alias プラミペキソール] -> プラミペキソール塩酸塩水和物)."""
    if entity_id == drug_id:
        return True
    drug, ent = ckg.get("entity", drug_id), ckg.get("entity", entity_id)
    if not drug or not ent or ent.get("entity_type") != "drug":
        return False
    mine, theirs = drug_names(drug), drug_names(ent)
    return any(a in b or b in a for a in mine for b in theirs)


def from_label(claim: dict, ckg: Any) -> bool:
    return any(src and src.get("source_type") == "label" for _i, _s, _v, src in evidence_chain(claim, ckg))


def label_claims(ckg: Any, drug_id: str) -> dict[str, list[dict]]:
    """Active label-derived claims about a drug: contraindication / severe harm / 「記載なし」."""
    out: dict[str, list[dict]] = {"contraindication": [], "severe_harm": [], "not_stated": []}
    for c in ckg.iter("claim"):
        if c.get("status", "active") != "active":
            continue
        if not from_label(c, ckg):
            continue
        if not any(drug_related(ckg, drug_id, e.get("entity_id")) for e in c.get("entities", []) or []):
            continue
        t = c.get("claim_type")
        if LABEL_NOT_STATED in (c.get("text") or "") and t in ("contraindication", "harm", "uncertainty"):
            out["not_stated"].append(c)
        elif t == "contraindication":
            out["contraindication"].append(c)
        elif t == "harm" and c.get("severe"):
            out["severe_harm"].append(c)
    return out


LABEL_OWNER_ROLES = ("subject", "intervention")


def label_seen(ckg: Any, drug_id: str) -> bool:
    """The drug's own package insert was read: some active label claim (any type) has the drug
    as its subject / intervention. A drug named only as a trial comparator in another drug's
    insert (warfarin in dabigatran's RE-LY results) does not count. Used by S5 only."""
    for c in ckg.iter("claim"):
        if c.get("status", "active") != "active" or not from_label(c, ckg):
            continue
        if any(e.get("role") in LABEL_OWNER_ROLES and drug_related(ckg, drug_id, e.get("entity_id"))
               for e in c.get("entities", []) or []):
            return True
    return False


def missing_label_kinds(found: dict[str, list[dict]]) -> list[str]:
    """MC-16's per-drug requirement without the article: each kind has a claim, or a 「記載なし」 claim exists.

    (MC-16 also wants those claims on the top page and accepts the H1 harm caveat;
    neither exists before writing.)
    """
    if found["not_stated"]:
        return []
    return [label for kind, label in LABEL_KINDS if not found[kind]]
