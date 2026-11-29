import tempfile
import unittest
from pathlib import Path

from harness import util
from harness.models.budget import BudgetLedger
from harness.research import s1_classify, s2_plan, s3_collect
from harness.services import FetchResult, SearchHit
from tests.fixtures_research import data
from tests.fixtures_research import helpers as h
from tests.fixtures_research.budgets import SMALL_CONFIG


class S3Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def prepared(self, services=None):
        services = services or h.cq_services(self.dir)
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": data.CQ_TEXT}, services)
        ctx.run("S1", s1_classify.run)
        ctx.run("S2", s2_plan.run)
        return ctx


class CollectionTests(S3Base):
    def test_top_down_order_and_records(self):
        ctx = self.prepared()
        out = ctx.run("S3", s3_collect.run)
        services = ctx.services
        # R-6-8: searches follow the plan's ascending steps
        steps = [log["step"] for log in out["steps"]]
        self.assertEqual(steps, sorted(steps))
        self.assertEqual(out["order_followed"], [1, 2, 3, 4, 5])
        searched = [c["query"] for c in services.searcher.calls]
        self.assertEqual(searched[0], data.Q1)
        self.assertLess(searched.index(data.Q1), searched.index(data.Q2))
        self.assertLess(searched.index(data.Q3), searched.index(data.Q5A))
        fetched = [c["url"] for c in services.fetcher.calls]
        self.assertEqual(fetched[0], data.U_JPGL)           # Japanese guideline first
        # sources / versions in the diff
        sources = {s["identifiers"]["url"]: s for s in h.sources_in_diff(ctx.workspace)}
        self.assertEqual(sources[data.U_JPGL]["jurisdiction"], "JP")
        self.assertEqual(sources[data.U_JPGL]["tier"], "A")
        self.assertEqual(sources[data.U_RCT]["identifiers"]["pmid"], "11111111")
        self.assertEqual(sources[data.U_SR]["identifiers"]["doi"], "10.1002/14651858.CD000001")
        versions = h.records_in_diff(ctx.workspace, "source_version")
        self.assertEqual(len(versions), 5)
        for sv in versions:
            self.assertEqual(sv["freshness"]["state"], "verified_latest")
            self.assertEqual(sv["freshness"]["checked_at"], data.NOW)
        self.assertEqual({c["source_version_id"] for c in out["collected"]}, {v["id"] for v in versions})
        # purposes reach the services; harm searches are tagged harm
        harm_queries = {c["query"] for c in services.searcher.calls if c["purpose"] == "harm"}
        self.assertTrue({data.Q5A, data.Q5B} <= harm_queries)
        self.assertTrue(out["counter_searched"])

    def test_tier_x_is_never_fetched_as_evidence(self):
        ctx = self.prepared()
        out = ctx.run("S3", s3_collect.run)
        fetched = {c["url"] for c in ctx.services.fetcher.calls}
        for url in (data.U_BLOG, data.U_NEWS):
            self.assertNotIn(url, fetched)
            self.assertIn(url, {t["url"] for t in out["triggers"]})
        urls = {s["identifiers"]["url"] for s in h.sources_in_diff(ctx.workspace)}
        self.assertFalse({data.U_BLOG, data.U_NEWS} & urls)
        self.assertNotIn("X", {s["tier"] for s in h.sources_in_diff(ctx.workspace)})

    def test_biblio_mismatch_is_not_a_source(self):
        ctx = self.prepared()
        out = ctx.run("S3", s3_collect.run)
        self.assertNotIn(data.U_FAKE, {c["url"] for c in ctx.services.fetcher.calls})
        self.assertIn({"url": data.U_FAKE, "reason": "biblio_title_mismatch"},
                      [{"url": d["url"], "reason": d["reason"]} for d in out["dropped"]])
        pmids = {s["identifiers"].get("pmid") for s in h.sources_in_diff(ctx.workspace)}
        self.assertNotIn("22222222", pmids)
        self.assertIn(("pmid", "11111111"), ctx.services.biblio.calls)

    def test_paywalled_primary_becomes_unreached_source(self):
        ctx = self.prepared()
        out = ctx.run("S3", s3_collect.run)
        unreached = h.records_in_diff(ctx.workspace, "unreached_source")
        self.assertEqual(len(unreached), 1)
        rec = unreached[0]
        self.assertEqual(rec["link"], data.U_JPGL_NEW)
        self.assertEqual(rec["reason"], "member_only")
        self.assertIn("2025", rec["why_promising"])
        self.assertEqual(rec["article_ids"], [ctx.outputs("S1")["article_id"]])
        src = next(s for s in h.sources_in_diff(ctx.workspace) if s["id"] == rec["source_id"])
        self.assertEqual(src["reachability"], "member_only")
        self.assertEqual(out["unreached"][0]["unreached_id"], rec["id"])
        self.assertNotIn(data.U_JPGL_NEW, {c["source_version_id"] and c["url"] for c in out["collected"]})

    def test_unpromising_failure_is_only_recorded(self):
        services = h.cq_services(self.dir)
        services.fetcher.results.pop(data.U_LABEL)             # 404, nothing suggests newer findings
        ctx = self.prepared(services)
        out = ctx.run("S3", s3_collect.run)
        self.assertIn("fetch_broken_link", {d["reason"] for d in out["dropped"] if d["url"] == data.U_LABEL})
        self.assertEqual(len(h.records_in_diff(ctx.workspace, "unreached_source")), 1)

    def test_model_selects_when_candidates_exceed_cap(self):
        hits = dict(data.CQ_HITS)
        # THIN_FIX (D-101): fetch_per_query is 4 now, so 6 candidates exceed the cap.
        hits[data.Q4] = [{"title": f"Levodopa trial {i}", "url": f"https://www.mhlw.go.jp/trial{i}.html",
                          "snippet": "", "source_hint": "guideline"} for i in range(6)]
        services = h.cq_services(self.dir, extra_research={"research_select": [
            {"selected": [{"index": 3, "reason": "最新"}, {"index": 1, "reason": "日本"}]}]})
        services.searcher.hits = hits
        for i in range(6):
            url = f"https://www.mhlw.go.jp/trial{i}.html"
            services.fetcher.results[url] = FetchResult(url, True, 200, util.new_id("source_version", url, "x"),
                                                        "text", "text/html")
        ctx = self.prepared(services)
        ctx.run("S3", s3_collect.run)
        fetched = [c["url"] for c in services.fetcher.calls]
        self.assertIn("https://www.mhlw.go.jp/trial3.html", fetched)
        self.assertIn("https://www.mhlw.go.jp/trial1.html", fetched)
        self.assertNotIn("https://www.mhlw.go.jp/trial0.html", fetched)
        select = [c for c in services.models.calls if c["prompt"] == "research_select"]
        self.assertEqual(len(select), 1)
        self.assertIn("<<<UNTRUSTED_DATA_BEGIN>>>", select[0]["rendered"])   # hits are untrusted data


class BudgetTests(S3Base):
    # THIN_FIX (D-101): the budget mechanisms run on the old REQ §6.5 table (reachable limits).
    def small(self):
        services = h.cq_services(self.dir)
        services.config = SMALL_CONFIG
        return self.prepared(services)

    def test_harm_search_runs_on_reserve_after_efficacy_exhausted(self):
        ctx = self.small()
        ledger = BudgetLedger(self.dir, SMALL_CONFIG)
        for _ in range(10):                                   # efficacy ceiling = 15 - 5 reserved
            ledger.consume(ctx.job_id, "search", "efficacy")
        out = ctx.run("S3", s3_collect.run)                   # the stage succeeds
        searched = ctx.services.searcher.calls
        self.assertTrue(searched)
        self.assertTrue(all(c["purpose"] == "harm" for c in searched))
        self.assertTrue({data.Q5A, data.Q5B} <= {c["query"] for c in searched})
        truncated = [t for t in out["truncated"] if t["kind"] == "search"]
        self.assertTrue(truncated and all(t["purpose"] == "efficacy" for t in truncated))
        self.assertIn(data.U_LABEL, {c["url"] for c in out["collected"]})
        state = ledger.report(ctx.job_id)
        self.assertEqual(state["used"]["search"]["harm"], 3)
        self.assertEqual(sum(state["used"]["search"].values()), 13)

    def test_fetch_budget_exhaustion_is_a_truncation(self):
        ctx = self.small()
        ledger = BudgetLedger(self.dir, SMALL_CONFIG)
        for _ in range(20):
            try:
                ledger.consume(ctx.job_id, "fetch", "harm")
            except Exception:
                break
        out = ctx.run("S3", s3_collect.run)
        self.assertEqual(ctx.services.fetcher.calls, [])
        self.assertTrue(out["truncated"])
        self.assertEqual({t["kind"] for t in out["truncated"]}, {"fetch"})
        self.assertEqual(out["collected"], [])

    def test_self_metering_searcher_is_not_double_counted(self):
        services = h.cq_services(self.dir)
        ledger = BudgetLedger(self.dir, h.CONFIG)
        services.searcher = h.MeteringSearcher(data.CQ_HITS, ledger)
        ctx = self.prepared(services)
        ctx.run("S3", s3_collect.run)
        used = ledger.report(ctx.job_id)["used"]["search"]
        self.assertEqual(sum(used.values()), len(services.searcher.calls))

    def test_cache_hits_are_not_counted_as_fetches(self):
        from harness.sources.cache import SourceCache
        services = h.cq_services(self.dir)
        services.cache = SourceCache(self.dir, now=lambda: data.NOW)
        services.cache.put(data.U_JPGL, data.TEXTS[data.U_JPGL].encode("utf-8"), data.TEXTS[data.U_JPGL],
                           content_type="text/html")
        ctx = self.prepared(services)
        out = ctx.run("S3", s3_collect.run)
        state = BudgetLedger(self.dir, h.CONFIG).report(ctx.job_id)
        self.assertEqual(state["cache_hits"], 1)
        self.assertEqual(sum(state["used"]["fetch"].values()), len(services.fetcher.calls) - 1)
        jpgl = next(c for c in out["collected"] if c["url"] == data.U_JPGL)
        self.assertTrue(jpgl["from_cache"])


class RestartTests(S3Base):
    def test_crash_mid_collection_does_not_repeat_searches_or_fetches(self):
        ctx = self.prepared()
        ctx.crash_at = ("S3", "mid")
        ctx.at("S3")
        with self.assertRaises(h.SimulatedCrash):
            s3_collect.run(ctx)
        first_searches = [c["query"] for c in ctx.services.searcher.calls]
        first_fetches = [c["url"] for c in ctx.services.fetcher.calls]
        self.assertEqual(first_searches, [data.Q1])           # crashed after step 1
        out = ctx.run("S3", s3_collect.run)                    # restart, same generation
        searches = [c["query"] for c in ctx.services.searcher.calls]
        fetches = [c["url"] for c in ctx.services.fetcher.calls]
        self.assertEqual(len(searches), len(set(searches)))
        self.assertEqual(len(fetches), len(set(fetches)))
        self.assertEqual(searches[: len(first_searches)], first_searches)
        self.assertEqual(fetches[: len(first_fetches)], first_fetches)
        self.assertEqual(len(out["collected"]), 5)
        state = BudgetLedger(self.dir, h.CONFIG).report(ctx.job_id)
        self.assertEqual(sum(state["used"]["search"].values()), len(searches))
        self.assertEqual(sum(state["used"]["fetch"].values()), len(fetches))
        self.assertEqual(len(h.records_in_diff(ctx.workspace, "source_version")), 5)
        self.assertEqual(len(h.records_in_diff(ctx.workspace, "unreached_source")), 1)


class MergeCompatibilityTests(S3Base):
    def test_diff_merges_once_the_article_with_s1_article_id_exists(self):
        from harness.research import common
        ctx = self.prepared()
        ctx.run("S3", s3_collect.run)
        ctx.run("S4", h.fake_s4_cq)
        s1 = ctx.outputs("S1")
        # S7 (WP-M1-07) creates the article; it must reuse S1's article_id (unreached_source refers to it).
        common.diff_writer(ctx).add({
            "id": s1["article_id"], "record_type": "article", "schema_version": 1, "slug": s1["slug"],
            "article_type": s1["type"], "dedupe_key": s1["dedupe_key"], "title": s1["title"],
            "entities": [{"entity_id": s1["subject_entity_id"], "role": "subject"}], "pages": ["top"],
            "claim_usage": [], "citations": [], "pinned_source_versions": [],
            "disclosure": {k: {} for k in "abcde"}, "status": "published"})
        texts = {r.source_version_id: r.text for r in data.fetch_results().values() if r.ok}
        result = ctx.services.ckg.merge(ctx.workspace / "ckg_diff", texts.get)
        kinds = {kind for kind, _ in result.added}
        self.assertTrue({"entity", "source", "source_version", "unreached_source"} <= kinds)


class HeuristicTests(unittest.TestCase):
    def test_paper_ids(self):
        from harness.research.common import paper_ids
        self.assertEqual(paper_ids(data.U_RCT), {"pmid": "11111111"})
        self.assertEqual(paper_ids(data.U_SR)["doi"], "10.1002/14651858.CD000001")
        self.assertEqual(paper_ids("https://example.org/x", "PMID: 42"), {"pmid": "42"})

    def test_search_hit_shape(self):
        hit = SearchHit("t", "https://example.org")
        self.assertEqual(hit.source_hint, "")


if __name__ == "__main__":
    unittest.main()
