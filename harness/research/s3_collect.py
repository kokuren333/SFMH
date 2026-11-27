"""S3: top-down collection (REQ §5.1, §5.2, §5.7, §6.2, §6.3, §6.5, §6.6).

For each planned step in ascending order: search -> pick candidates (rules,
then `research_select` when there are more than the per-query cap) -> verify
papers bibliographically -> fetch -> write `source` / `source_version` (and
`unreached_source` for promising primary sources that could not be fetched)
to the job's CKG diff.

* Tier X hits are recorded as "question triggers" only and never fetched.
* Tier "needs_review" hits are recorded for the reviewer and not fetched (R-6-5).
* Every search/fetch is metered by the BudgetLedger (purpose-tagged). When the
  service meters itself (real WP-M1-03 services), S3 does not meter twice.
  Budget exhaustion is recorded as a truncation, not a stage failure.
* Each search, selection, bibliographic check and fetch is memoised, so a
  restart after a crash does not repeat them.
* When S5 returned to S3 with named shortfalls, only those shortfall queries
  are searched; earlier results are carried over.
"""

from __future__ import annotations

import json
import re

from harness import util
from harness.errors import BudgetExceeded, PermanentError
from harness.sources.biblio import titles_match
from harness.sources.cache import normalize_url
from harness.sources.tiers import DOMAIN_RULES, classify_tier

from . import common

SELECT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["selected"],
    "properties": {"selected": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["index", "reason"],
        "properties": {"index": {"type": "integer"}, "reason": {"type": "string"}}}}},
}
_UPDATE_RE = re.compile(r"(改訂|改定|追補|最新|新版|update|revised|revision|new edition)", re.I)


def return_request(ctx, previous: dict | None) -> tuple[list[dict], int]:
    """(shortfall queries, round). Round 0 = initial collection."""
    if previous is None:
        manual = ctx.input.get("research_shortfalls") or []
        return list(manual), 0
    s5 = common.last_written_output(ctx, "S5")
    prev_round = int(previous.get("round", 0))
    if s5 and s5.get("_goto") == "S3" and s5.get("s3_round") == prev_round and s5.get("shortfalls"):
        return list(s5["shortfalls"]), prev_round + 1
    # Same round re-run (e.g. explicit redo): treat as a fresh initial collection.
    return [], 0


class Collector:
    def __init__(self, ctx, s1: dict, s2: dict, defn: dict, round_no: int, carry: dict | None):
        self.ctx, self.s1, self.s2, self.defn, self.round = ctx, s1, s2, defn, round_no
        services = ctx.services
        self.searcher, self.fetcher = services.searcher, services.fetcher
        if self.searcher is None or self.fetcher is None:
            raise PermanentError("S3 needs a searcher and a fetcher")
        self.biblio, self.cache = services.biblio, services.cache
        self.ledger = common.ledger(services)
        self.rules = tuple(services.extra.get("tier_rules", ())) + DOMAIN_RULES
        self.view = common.ckg_view(ctx)
        self.writer = common.diff_writer(ctx)
        self.per_query = defn["research"]["fetch_per_query"]
        carry = carry or {}
        self.collected = {c["url"]: c for c in carry.get("collected", [])}
        self.unreached = {u["url"]: u for u in carry.get("unreached", [])}
        self.triggers = {t["url"]: t for t in carry.get("triggers", [])}
        self.needs_review = {t["url"]: t for t in carry.get("needs_review", [])}
        self.dropped = list(carry.get("dropped", []))
        self.truncated = list(carry.get("truncated", []))
        self.steps_log = list(carry.get("steps", []))
        self.counter_searched = bool(carry.get("counter_searched"))
        self.seen = set(self.collected) | set(self.unreached) | set(self.triggers) | set(self.needs_review)
        self.seen |= {d["url"] for d in self.dropped if d.get("url")}
        self.latest_guideline_year = max(
            [c.get("published_year") or 0 for c in self.collected.values() if c["source_type"] == "guideline"]
            or [0]) or None
        self._source_index = None

    # -- budget -------------------------------------------------------------
    def _meter(self, kind: str, purpose: str) -> None:
        self.ledger.consume(self.ctx.job_id, kind, purpose)

    # -- search ---------------------------------------------------------------
    def _search(self, query: str, purpose: str) -> dict:
        try:
            if not common.self_metering(self.searcher):
                self._meter("search", purpose)
            hits = self.searcher.search(query, job_id=self.ctx.job_id, stage=self.ctx.stage, purpose=purpose)
        except BudgetExceeded as exc:
            return {"status": "budget_exhausted", "detail": str(exc), "hits": []}
        return {"status": "ok", "hits": [
            {"title": h.title, "url": h.url, "snippet": h.snippet, "source_hint": h.source_hint} for h in hits]}

    def run_query(self, step: int, q: dict) -> dict:
        key = common.short_key(self.round, step, q["query"], q["purpose"])
        res = self.ctx.memo(f"search-{key}", lambda: self._search(q["query"], q["purpose"]))
        log = {"step": step, "round": self.round, "query": q["query"], "purpose": q["purpose"],
               "counter": bool(q.get("counter")), "origin": q.get("origin", "plan"),
               "status": res["status"], "hits": len(res["hits"]), "fetched": [], "triggers": [],
               "not_selected": []}
        if res["status"] == "budget_exhausted":
            self.truncated.append({"kind": "search", "purpose": q["purpose"], "query": q["query"],
                                   "step": step, "round": self.round})
            self.steps_log.append(log)
            return log
        if q.get("counter"):
            self.counter_searched = True
        candidates = []
        for index, hit in enumerate(res["hits"]):
            cand = self._screen(step, q, hit, index, log)
            if cand is not None:
                candidates.append(cand)
        selected = self._select(key, q, candidates)
        chosen = {c["url"] for c in selected}
        log["not_selected"] = [c["url"] for c in candidates if c["url"] not in chosen]
        for cand in selected:
            outcome = self._collect(step, q, cand)
            log["fetched"].append({"url": cand["url"], "outcome": outcome})
        self.steps_log.append(log)
        return log

    # -- screening (rules) ------------------------------------------------------
    def _screen(self, step, q, hit, index, log):
        try:
            url = normalize_url(hit["url"])
        except (ValueError, AttributeError):
            self.dropped.append({"url": hit.get("url"), "reason": "invalid_url", "step": step})
            return None
        if url in self.seen:
            return None
        self.seen.add(url)
        source_type = common.guess_source_type(hit.get("source_hint", ""), url, hit.get("title", ""))
        host = common.host_of(url)
        ids = common.paper_ids(url, hit.get("snippet", ""))
        record = {"url": url, "title": hit.get("title") or url, "snippet": hit.get("snippet", ""),
                  "source_hint": hit.get("source_hint", ""), "step": step, "purpose": q["purpose"],
                  "query": q["query"], "ids": ids, "publisher": host, "index": index,
                  "origin": q.get("origin", "plan")}
        tier = classify_tier(source_type, url, host, rules=self.rules)
        if tier == "X":
            # R-3-15 / R-6-3: a question trigger only, never fetched as evidence.
            self.triggers[url] = {"url": url, "title": record["title"], "step": step,
                                  "query": q["query"], "reason": "tier_x"}
            log["triggers"].append(url)
            return None
        if ids and (source_type in common.PAPER_TYPES or source_type == "other"
                    or "pubmed" in host or "doi.org" in host):
            verdict = self._verify_paper(record)
            if not verdict["ok"]:
                self.dropped.append({"url": url, "reason": verdict["reason"], "step": step,
                                     "title": record["title"], "ids": ids})
                return None
            record["biblio"] = verdict
            if source_type == "other":
                source_type = verdict.get("source_type") or "other"
            tier = classify_tier(source_type, url, verdict.get("journal") or host,
                                 verified_publisher=True, rules=self.rules)
            record["title"] = verdict["title"]
        if tier == "X":
            self.triggers[url] = {"url": url, "title": record["title"], "step": step,
                                  "query": q["query"], "reason": "tier_x"}
            log["triggers"].append(url)
            return None
        if tier not in ("A", "B"):
            self.needs_review[url] = {"url": url, "title": record["title"], "step": step,
                                      "source_type": source_type, "reason": "tier_needs_review"}
            return None
        if source_type not in common.SOURCE_TYPES:
            source_type = "other"
        record.update(source_type=source_type, tier=tier)
        return record

    def _verify_paper(self, record: dict) -> dict:
        """MC-1 brought forward: PMID/DOI must resolve and the title must match."""
        if self.biblio is None:
            return {"ok": False, "reason": "biblio_unavailable"}
        ids = record["ids"]
        kind, ident = ("pmid", ids["pmid"]) if "pmid" in ids else ("doi", ids["doi"])

        def lookup():
            rec = self.biblio.lookup_pmid(ident) if kind == "pmid" else self.biblio.lookup_doi(ident)
            return {"found": rec.found, "title": rec.title, "year": rec.year, "journal": rec.journal,
                    "pmid": rec.pmid, "doi": rec.doi, "retracted": rec.retracted}

        rec = self.ctx.memo(f"biblio-{kind}-{common.short_key(ident)}", lookup)
        if not rec["found"]:
            return {"ok": False, "reason": "biblio_not_found"}
        if rec["retracted"]:
            return {"ok": False, "reason": "retracted"}
        if not titles_match(record["title"], rec["title"]):
            return {"ok": False, "reason": "biblio_title_mismatch", "biblio_title": rec["title"]}
        return {"ok": True, "title": rec["title"], "year": rec["year"], "journal": rec["journal"],
                "pmid": rec["pmid"] or ids.get("pmid"), "doi": rec["doi"] or ids.get("doi")}

    # -- selection ----------------------------------------------------------------
    def _select(self, key: str, q: dict, candidates: list[dict]) -> list[dict]:
        ranked = sorted(candidates, key=lambda c: (c["tier"] != "A", c["source_type"] not in common.PRIMARY_TYPES,
                                                   c["index"]))
        if len(ranked) <= self.per_query:
            return ranked

        def call():
            listing = [{"index": i, "title": c["title"], "url": c["url"], "snippet": c["snippet"][:300],
                        "source_type": c["source_type"], "tier": c["tier"]} for i, c in enumerate(ranked)]
            res = common.model_call(self.ctx, "research", "research_select",
                                    input_text=json.dumps(listing, ensure_ascii=False),
                                    schema=SELECT_SCHEMA, variables={
                                        "query": q["query"], "purpose": q["purpose"],
                                        "max_select": str(self.per_query),
                                        "step_label": _step_label(self.defn, ranked[0]["step"])})
            return [s["index"] for s in res.output["selected"]]

        picked = self.ctx.memo(f"select-{key}", call)
        out = []
        for i in picked:
            if isinstance(i, int) and 0 <= i < len(ranked) and ranked[i] not in out:
                out.append(ranked[i])
            if len(out) >= self.per_query:
                break
        return out or ranked[: self.per_query]

    # -- fetch + records ---------------------------------------------------------
    def _fetch(self, url: str, purpose: str) -> dict:
        cached = None
        if self.cache is not None:
            try:
                cached = self.cache.lookup_url(url)
            except ValueError:
                cached = None
        try:
            if not common.self_metering(self.fetcher):
                if cached:
                    self.ledger.count_cache_hit(self.ctx.job_id)
                else:
                    self._meter("fetch", purpose)
            r = self.fetcher.fetch(url, job_id=self.ctx.job_id, stage=self.ctx.stage, purpose=purpose)
        except BudgetExceeded as exc:
            return {"status": "budget_exhausted", "detail": str(exc)}
        meta = (self.cache.get_meta(r.source_version_id) if (r.ok and self.cache is not None
                                                             and r.source_version_id) else None) or {}
        content_hash = meta.get("content_hash") or (util.sha256_text(r.text) if r.ok else None)
        return {"status": "ok" if r.ok else "failed", "ok": r.ok, "http_status": r.status,
                "source_version_id": r.source_version_id, "reason": r.reason,
                "content_type": r.content_type, "from_cache": bool(r.from_cache or cached),
                "content_hash": content_hash, "published_date": meta.get("published_date") or None,
                "version_label": meta.get("version_label") or "",
                "retrieved_at": meta.get("retrieved_at") or None,
                "text_year": common.latest_year((r.text or "")[:3000]) if r.ok else None}

    def _find_source_id(self, cand: dict) -> str | None:
        if self._source_index is None:
            index = {}
            for src in self.view.iter("source"):
                for k, v in (src.get("identifiers") or {}).items():
                    if v:
                        index[(k, str(v).casefold())] = src["id"]
            self._source_index = index
        ids = cand["ids"]
        for k in ("pmid", "doi"):
            if ids.get(k) and (k, ids[k].casefold()) in self._source_index:
                return self._source_index[(k, ids[k].casefold())]
        return self._source_index.get(("url", cand["url"].casefold()))

    def _source_record(self, cand: dict, source_id: str, reachability: str) -> dict:
        identifiers = {"url": cand["url"]}
        biblio = cand.get("biblio") or {}
        for k in ("pmid", "doi"):
            if biblio.get(k) or cand["ids"].get(k):
                identifiers[k] = biblio.get(k) or cand["ids"][k]
        return {
            "id": source_id, "record_type": "source", "schema_version": 1,
            "source_type": cand["source_type"], "title": cand["title"],
            "publisher": biblio.get("journal") or cand["publisher"], "tier": cand["tier"],
            "jurisdiction": common.jurisdiction_of(cand["url"], cand["title"], cand["source_type"]),
            "language": common.language_of(cand["title"]), "identifiers": identifiers,
            "reachability": reachability,
        }

    def _write_source(self, record: dict) -> None:
        if not self.view.store.exists("source", record["id"]):
            self.writer.add(record)
        if self._source_index is not None:
            for k, v in record["identifiers"].items():
                if v:
                    self._source_index.setdefault((k, str(v).casefold()), record["id"])

    def _collect(self, step: int, q: dict, cand: dict) -> str:
        url = cand["url"]
        fetched = self.ctx.memo(f"fetch-{common.short_key(url)}", lambda: self._fetch(url, q["purpose"]))
        if fetched["status"] == "budget_exhausted":
            self.truncated.append({"kind": "fetch", "purpose": q["purpose"], "url": url, "step": step,
                                   "round": self.round})
            self.seen.discard(url)
            return "budget_exhausted"
        existing = self._find_source_id(cand)
        source_id = self.ctx.memo(f"srcid-{common.short_key(url)}",
                                  lambda: existing or util.new_id("source"))
        year = _year(cand, fetched)
        if not fetched["ok"]:
            reason = fetched["reason"] or "error"
            why = self._promising(step, q, cand, year) if reason in common.UNREACHED_REASONS else None
            if why is None:
                self.dropped.append({"url": url, "reason": f"fetch_{reason}", "step": step,
                                     "title": cand["title"]})
                return f"failed:{reason}"
            self._write_source(self._source_record(cand, source_id, common.REACHABILITY[reason]))
            unr_id = self.ctx.memo(f"unrid-{common.short_key(url)}", lambda: util.new_id("unreached_source"))
            self.writer.add({"id": unr_id, "record_type": "unreached_source", "schema_version": 1,
                             "source_id": source_id, "reason": reason, "why_promising": why,
                             "link": url, "article_ids": [self.s1["article_id"]]})
            self.unreached[url] = {"url": url, "source_id": source_id, "unreached_id": unr_id,
                                   "reason": reason, "why_promising": why, "step": step,
                                   "source_type": cand["source_type"], "title": cand["title"]}
            return f"unreached:{reason}"

        self._write_source(self._source_record(cand, source_id, "open"))
        sv_id = fetched["source_version_id"] or util.new_id("source_version", url, fetched["content_hash"])
        stamp = common.now(self.ctx)
        label = fetched["version_label"] or (f"{year}年" if year else f"取得 {stamp[:10]}")
        if not self.view.store.exists("source_version", sv_id):
            self.writer.add({
                "id": sv_id, "record_type": "source_version", "schema_version": 1,
                "source_id": source_id, "version_label": label,
                "published_date": fetched["published_date"] or (str(year) if year else None),
                "retrieved_at": fetched["retrieved_at"] or stamp,
                "content_hash": fetched["content_hash"],
                "cache_ref": sv_id if (self.cache is not None and self.cache.get_meta(sv_id)) else None,
                # REQ §5.2: right after retrieval the version is verified latest, with the check date.
                "freshness": {"state": "verified_latest", "checked_at": stamp, "successor_id": None},
            })
        if cand["source_type"] == "guideline" and year:
            self.latest_guideline_year = max(self.latest_guideline_year or 0, year)
        self.collected[url] = {
            "url": url, "source_id": source_id, "source_version_id": sv_id, "title": cand["title"],
            "source_type": cand["source_type"], "tier": cand["tier"],
            "jurisdiction": common.jurisdiction_of(url, cand["title"], cand["source_type"]),
            "language": common.language_of(cand["title"]), "step": step, "purpose": q["purpose"],
            "from_cache": fetched["from_cache"], "published_year": year, "round": self.round,
            "counter": bool(q.get("counter")),
        }
        return "collected"

    def _promising(self, step: int, q: dict, cand: dict, year: int | None) -> str | None:
        """Why an unreached primary source likely holds new findings (R-6-18), or None."""
        primary = cand["source_type"] in common.PRIMARY_TYPES or bool(cand.get("biblio"))
        if not primary:
            return None
        if year and self.latest_guideline_year and year > self.latest_guideline_year:
            return f"発行年 {year} が取得済みガイドライン（{self.latest_guideline_year}）より新しい"
        if _UPDATE_RE.search(f"{cand['title']} {cand['snippet']}"):
            return "検索結果の記述が改訂・新版に言及している"
        if step == 4:
            return "ガイドライン発行以降の新規主要試験の段で見つかった一次情報"
        if q.get("origin") == "shortfall":
            return f"十分性判定で名指しされた不足（{q.get('item', '')}）を埋める一次情報"
        return None

    def output(self) -> dict:
        return {
            "round": self.round,
            "steps": self.steps_log,
            "collected": sorted(self.collected.values(), key=lambda c: (c["step"], c["url"])),
            "unreached": sorted(self.unreached.values(), key=lambda c: c["url"]),
            "triggers": sorted(self.triggers.values(), key=lambda c: c["url"]),
            "needs_review": sorted(self.needs_review.values(), key=lambda c: c["url"]),
            "dropped": self.dropped,
            "truncated": self.truncated,
            "counter_searched": self.counter_searched,
            "latest_guideline_year": self.latest_guideline_year,
            "budget": self.ledger.report(self.ctx.job_id),
        }


def _year(cand: dict, fetched: dict) -> int | None:
    biblio = cand.get("biblio") or {}
    for value in (biblio.get("year"), fetched.get("published_date"), fetched.get("version_label")):
        y = common.latest_year(str(value or ""))
        if y:
            return y
    return common.latest_year(cand["title"]) or fetched.get("text_year")


def _step_label(defn: dict, step: int) -> str:
    return next((s["label"] for s in defn["research"]["steps"] if s["step"] == step), str(step))


def run(ctx) -> dict:
    s1, s2 = ctx.outputs("S1"), ctx.outputs("S2")
    defn = common.load_type(ctx, s1["type"])
    previous = common.last_written_output(ctx, "S3")
    shortfalls, round_no = return_request(ctx, previous)
    returning = round_no > 0
    collector = Collector(ctx, s1, s2, defn, round_no, previous if returning else None)

    if shortfalls:
        # R-6-2 / R-6-15: only the named shortfalls are searched.
        order = defn["research"]["order"]
        by_step: dict[int, list[dict]] = {}
        for item in shortfalls:
            step = item.get("step") if item.get("step") in order else order[-1]
            by_step.setdefault(step, []).append({
                "query": item["query"], "purpose": item.get("purpose", "efficacy"),
                "counter": bool(item.get("counter")), "origin": "shortfall", "item": item.get("item", "")})
        plan = [{"step": s, "queries": by_step[s]} for s in sorted(by_step)]
    else:
        plan = s2["steps"]

    for position, step in enumerate(plan):
        for q in step["queries"]:
            collector.run_query(step["step"], q)
        if position < len(plan) - 1:
            ctx.checkpoint("mid")

    out = collector.output()
    out.update(mode="return" if returning else "initial",
               shortfalls_addressed=shortfalls if shortfalls else [],
               order_followed=[s["step"] for s in plan])
    return out
