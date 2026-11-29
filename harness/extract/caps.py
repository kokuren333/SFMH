"""Upper limits on `conclusion` claims and the 「決定的」 mark per source and per job (WP-M2-10).

PL-0 found S4 marking too many claims as `conclusion` and too many key numbers as
decisive (B: 14 conclusions and 19 decisive; C: 22 conclusions). Every
`conclusion` and decisive `key_number` of the job must appear on the article top
(R-7-2 / MC-6), so the top grew long. Lowering their order for S7 would not help:
MC-6 still requires all of them. The caps therefore act on the extraction
itself, before records are built: the claims over the limit go back to an
ordinary kind (a conclusion becomes ``demote_conclusion_to``, a decisive key
number becomes non-decisive). The gate rules are untouched; they see fewer
claims of those kinds.

Which claims stay (rank, best first):
- conclusions: tier A source; certainty stated by a guideline/SR; certainty level;
  Japanese jurisdiction (M-1); evidence from an abstract; then extraction order.
  Ranking tier A first keeps at least one tier-A conclusion whenever the job had
  one, so S5's "secondary_only_conclusion" and MC-15's tier check see the same
  situation as before.
- decisive key numbers: whole population (not a subgroup); prespecified; final
  (not interim); a stated main analysis set (ITT/mITT/FAS before PP); tier A;
  certainty; then extraction order.
A demoted decisive key number keeps its double-extraction record (a split value
stays hidden). Values are in ``rules.toml`` [caps].
"""

from __future__ import annotations

import copy
from typing import Any

from harness.extract import rules as R

_LEVEL = {"high": 0, "moderate": 1, "low": 2, "very_low": 3, "not_rated": 4}
_MAIN_SETS = {"itt", "mitt", "fas", "fullanalysisset", "intentiontotreat"}


def _tier_rank(source: dict) -> int:
    return {"A": 0, "B": 1}.get((source or {}).get("tier"), 2)


def _certainty_rank(claim: dict) -> tuple[int, int]:
    c = claim.get("certainty") or {}
    origin = 0 if c.get("origin") in ("guideline", "sr") else 1
    return origin, _LEVEL.get(c.get("level"), 4)


def _conclusion_key(item: dict) -> tuple:
    claim, source = item["cand"]["claim"], item["source"]
    abstract = any((s.get("snippet_type") == "abstract") for s in item["cand"].get("snippets") or [])
    return (_tier_rank(source), *_certainty_rank(claim), 0 if claim.get("jurisdiction") == "JP" else 1,
            0 if abstract else 1, item["order"])


def _is_subgroup(text: Any) -> bool:
    s = str(text or "").casefold()
    return "サブグループ" in s or "subgroup" in s or "部分集団" in s


def _decisive_key(item: dict) -> tuple:
    claim, source = item["cand"]["claim"], item["source"]
    mis = claim.get("misread") or {}
    num = claim.get("numeric") or {}
    aset = "".join(ch for ch in str(num.get("analysis_set") or mis.get("analysis_set") or "").casefold()
                   if ch.isalnum())
    return (1 if _is_subgroup(mis.get("subgroup")) else 0,
            1 if str(mis.get("prespecified") or "").casefold() in ("post_hoc", "posthoc", "post-hoc") else 0,
            1 if str(mis.get("interim") or "").casefold() == "interim" else 0,
            0 if aset in _MAIN_SETS else 1,
            _tier_rank(source), *_certainty_rank(claim), item["order"])


def _select(items: list[dict], key, limit: int | None) -> tuple[list[dict], list[dict]]:
    if limit is None or limit < 0 or len(items) <= limit:
        return items, []
    ranked = sorted(items, key=key)
    return ranked[:limit], ranked[limit:]


def apply_caps(batches: list[dict], settings: dict | None = None) -> tuple[dict[str, dict], dict]:
    """Demote claims over the caps.

    `batches`: ``[{"sv_id", "source", "extract"}]`` in job order (extract = S4 phase-A data).
    Returns ``({sv_id: extract (a copy when changed)}, report)``; the report lists every demotion.
    """
    cfg = settings if settings is not None else R.section("caps")
    demote_to = cfg.get("demote_conclusion_to") or "background"
    out = {b["sv_id"]: b["extract"] for b in batches}
    copied: set[str] = set()
    demotions: list[dict] = []

    def editable(sv_id: str) -> dict:
        if sv_id not in copied:
            out[sv_id] = copy.deepcopy(out[sv_id])
            copied.add(sv_id)
        return out[sv_id]

    def collect(kind: str) -> list[dict]:
        items, order = [], 0
        for b in batches:
            for i, cand in enumerate(out[b["sv_id"]].get("claims") or []):
                c = cand.get("claim") or {}
                hit = c.get("claim_type") == "conclusion" if kind == "conclusion" else \
                    (c.get("claim_type") == "key_number" and bool(c.get("decisive")))
                if hit:
                    items.append({"sv_id": b["sv_id"], "index": i, "cand": cand, "source": b["source"],
                                  "order": order})
                order += 1
        return items

    def demote(item: dict, kind: str, scope: str) -> None:
        ex = editable(item["sv_id"])
        claim = ex["claims"][item["index"]]["claim"]
        if kind == "conclusion":
            claim["claim_type"] = demote_to
        else:
            claim["decisive"] = False
        demotions.append({"sv_id": item["sv_id"], "claim_id": ex["claims"][item["index"]].get("id"),
                          "kind": kind, "scope": scope, "text": (claim.get("text") or "")[:120]})

    for kind, key in (("conclusion", _conclusion_key), ("decisive", _decisive_key)):
        per_source = cfg.get(f"{kind}_per_source")
        per_job = cfg.get(f"{kind}_per_job")
        by_sv: dict[str, list[dict]] = {}
        for item in collect(kind):
            by_sv.setdefault(item["sv_id"], []).append(item)
        for items in by_sv.values():
            _, drop = _select(items, key, per_source)
            for item in drop:
                demote(item, kind, "source")
        _, drop = _select(collect(kind), key, per_job)
        for item in drop:
            demote(item, kind, "job")

    report = {"conclusion_demoted": sum(1 for d in demotions if d["kind"] == "conclusion"),
              "decisive_demoted": sum(1 for d in demotions if d["kind"] == "decisive"),
              "demoted_to": demote_to, "demotions": demotions,
              "limits": {k: cfg.get(k) for k in ("conclusion_per_source", "conclusion_per_job",
                                                 "decisive_per_source", "decisive_per_job")}}
    return out, report
