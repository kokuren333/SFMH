"""D-124 (JOB_ORCH_SCALE_CONTENT 範囲 3): PubMed abstracts through NCBI E-utilities efetch.

Grounds: in THIN_FIX every PubMed article page (GCS 4136544, NIHSS 2749846, MoCA 15817019,
EDSS 6685237 and 23 more) was dropped as ``fetch_error`` / ``failure_page:cookie_required``:
pubmed.ncbi.nlm.nih.gov answers an automated client with a JavaScript proof-of-work page
(``fixtures_cond1fix2/pubmed_cookie_page.html``). The fetcher now reads the record of the
PMID from efetch. ``fixtures_scale_content/efetch_4136544.xml`` is the real efetch answer
for Teasdale & Jennett 1974 (citation only, no abstract); ``efetch_structured.xml`` is a
synthetic record (invented values) with a structured abstract. Offline: a stub opener.
"""
import copy
import io
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from urllib import error, parse

from harness import util
from harness.config import load_config
from harness.research import common, s1_classify, s2_plan, s3_collect
from harness.sources import failure_page, pubmed
from harness.sources.cache import SourceCache
from harness.sources.extract_text import extract
from harness.sources.fetcher import Fetcher
from tests.fixtures_research import data
from tests.fixtures_research import helpers as h

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures_scale_content"
CONFIG = load_config(ROOT / "config" / "sfmh.toml")
GCS_XML = (FIXTURES / "efetch_4136544.xml").read_bytes()
STRUCTURED_XML = (FIXTURES / "efetch_structured.xml").read_bytes()
ERROR_XML = (FIXTURES / "efetch_error.xml").read_bytes()
EMPTY_XML = b'<?xml version="1.0" ?>\n<PubmedArticleSet></PubmedArticleSet>\n'
COOKIE_HTML = (Path(__file__).resolve().parent / "fixtures_cond1fix2" / "pubmed_cookie_page.html").read_bytes()
GCS_URL = "https://pubmed.ncbi.nlm.nih.gov/4136544/"
SYN_URL = "https://pubmed.ncbi.nlm.nih.gov/99999901/"


class _Response:
    def __init__(self, status, content_type, body):
        self.status, self._body = status, body
        self.headers = Message()
        self.headers["Content-Type"] = content_type

    def read(self, limit=-1):
        return self._body if limit < 0 else self._body[:limit]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class StubOpener:
    """URL -> (status, content type, body); records every request (URL and headers)."""

    def __init__(self, routes):
        self.routes, self.requests = dict(routes), []

    def __call__(self, req, timeout=None):
        url = req.full_url
        self.requests.append((url, dict(req.header_items())))
        parts = parse.urlsplit(url)
        key = url if url in self.routes else (parts.netloc + parts.path)
        if key not in self.routes:
            raise AssertionError(f"unexpected request {url}")
        status, ctype, body = self.routes[key]
        if status >= 400:
            headers = Message()
            headers["Content-Type"] = ctype
            raise error.HTTPError(url, status, "stub", headers, io.BytesIO(body))
        return _Response(status, ctype, body)

    def urls(self):
        return [u for u, _ in self.requests]


ROBOTS_OK = (200, "text/plain", b"User-agent: *\nDisallow: /?\nAllow: /\n")
EFETCH = "eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"


def routes(efetch=(200, "text/xml; charset=UTF-8", STRUCTURED_XML), robots=ROBOTS_OK):
    return {"pubmed.ncbi.nlm.nih.gov/robots.txt": robots, EFETCH: efetch,
            # The article page itself must never be requested any more.
            "pubmed.ncbi.nlm.nih.gov/99999901/": (203, "text/html; charset=utf-8", COOKIE_HTML),
            "pubmed.ncbi.nlm.nih.gov/4136544/": (203, "text/html; charset=utf-8", COOKIE_HTML)}


def make_fetcher(root, opener, cache=None):
    config = copy.deepcopy(CONFIG)
    config["fetch"].update(per_host_interval_seconds=0, retries=0, timeout_seconds=5)
    cache = cache or SourceCache(root)
    return Fetcher(config, root, cache=cache, opener=opener, sleep=lambda s: None), cache


class UrlTests(unittest.TestCase):
    def test_article_pages_only(self):
        self.assertEqual(pubmed.article_pmid(GCS_URL), "4136544")
        self.assertEqual(pubmed.article_pmid("https://pubmed.ncbi.nlm.nih.gov/40952750/?dopt=Abstract"), "40952750")
        self.assertEqual(pubmed.article_pmid("https://PubMed.ncbi.nlm.nih.gov/2749846"), "2749846")
        for url in ("https://pubmed.ncbi.nlm.nih.gov/?term=gcs", "https://pubmed.ncbi.nlm.nih.gov/4136544/similar/",
                    "https://pmc.ncbi.nlm.nih.gov/articles/PMC4199098/", "https://www.ncbi.nlm.nih.gov/pubmed/4136544",
                    "https://pubmed.ncbi.nlm.nih.gov.example.org/4136544/", "https://pubmed.ncbi.nlm.nih.gov/0123/"):
            self.assertIsNone(pubmed.article_pmid(url), url)

    def test_efetch_url_sends_the_tool_name_and_no_email(self):
        query = parse.parse_qs(parse.urlsplit(pubmed.efetch_url("15817019", "sfmh")).query)
        self.assertEqual(query, {"db": ["pubmed"], "id": ["15817019"], "retmode": ["xml"],
                                 "rettype": ["abstract"], "tool": ["sfmh"]})
        with self.assertRaises(ValueError):
            pubmed.efetch_url("1 OR 2", "sfmh")


class ParseTests(unittest.TestCase):
    def test_structured_abstract_keeps_labels_numbers_and_ids(self):
        text, meta = pubmed.parse(STRUCTURED_XML, "99999901")
        lines = text.splitlines()
        self.assertEqual(lines[0], "A synthetic screening scale: development and validation.")
        self.assertIn("Example A, Synthetic Study Group", text)
        self.assertIn("Journal of Synthetic Test Records. 2005;12(3):695-9", text)
        self.assertIn("PMID: 99999901  DOI: 10.0000/synthetic.12.3.695", text)
        self.assertIn("OBJECTIVES: To build a 30-point synthetic scale for testing.", text)  # inline <i> kept as text
        # Numbers exactly as in the record (F-4): the en dash and the counts are not rewritten.
        self.assertIn("RESULTS: With a cutoff score of 26, sensitivity was 90% (95% CI 85–94) in 94 "
                      "participants; 2 of 96 withdrew.", text)
        self.assertIn("CONCLUSION: The scale is usable", text)
        self.assertEqual((meta["published_date"], meta["doi"], meta["pubmed_pmid"], meta["retrieved_via"]),
                         ("2005", "10.0000/synthetic.12.3.695", "99999901", "ncbi_efetch"))
        self.assertIsNone(failure_page.detect(text, failure_page.rules_from_config(CONFIG)))

    def test_teasdale_jennett_1974_has_no_abstract(self):
        with self.assertRaises(pubmed.NoAbstract):
            pubmed.parse(GCS_XML, "4136544")

    def test_citation_of_a_record_without_abstract(self):
        c = pubmed.citation(GCS_XML, "4136544")
        self.assertEqual((c["title"], c["journal"], c["year"], c["doi"], c["abstract_sections"]),
                         ("Assessment of coma and impaired consciousness. A practical scale.",
                          "Lancet (London, England)", "1974", "10.1016/s0140-6736(74)91639-0", []))
        self.assertEqual(c["authors"], "Teasdale G, Jennett B")

    def test_other_pmid_empty_set_and_interface_error(self):
        with self.assertRaises(pubmed.NoRecord):
            pubmed.parse(STRUCTURED_XML, "4136544")
        with self.assertRaises(pubmed.NoRecord):
            pubmed.parse(EMPTY_XML, "4136544")
        for raw in (ERROR_XML, b"<html>not xml", COOKIE_HTML):
            with self.assertRaises(ValueError) as ctx:
                pubmed.parse(raw, "4136544")
            self.assertNotIsInstance(ctx.exception, (pubmed.NoRecord, pubmed.NoAbstract))

    def test_root_cause_the_page_itself_is_a_cookie_challenge(self):
        text, _ = extract(COOKIE_HTML, "text/html; charset=utf-8")
        found = failure_page.detect(text, failure_page.rules_from_config(CONFIG))
        self.assertEqual(failure_page.detail_of(found), "failure_page:cookie_required")


class FetcherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_abstract_is_fetched_from_efetch_and_cached_under_the_pubmed_url(self):
        opener = StubOpener(routes())
        fetcher, cache = make_fetcher(self.root, opener)
        r = fetcher.fetch(SYN_URL, job_id="job", stage="S3")
        self.assertTrue(r.ok, r.detail)
        self.assertIn("RESULTS: With a cutoff score of 26", r.text)
        self.assertEqual(r.content_type, "text/xml; charset=UTF-8")
        self.assertNotIn(SYN_URL, opener.urls())                      # the challenge page is never asked for
        efetch = [u for u in opener.urls() if EFETCH in u]
        self.assertEqual(len(efetch), 1)
        self.assertNotIn("email", parse.parse_qs(parse.urlsplit(efetch[0]).query))
        agents = {hdrs.get("User-agent") for _, hdrs in opener.requests}
        self.assertEqual(agents, {CONFIG["fetch"]["user_agent"]})
        self.assertEqual(cache.lookup_url(SYN_URL), r.source_version_id)
        meta = cache.get_meta(r.source_version_id)
        self.assertEqual((meta["url"], meta["published_date"], meta["retrieved_via"]), (SYN_URL, "2005", "ncbi_efetch"))
        self.assertEqual(cache.get_text(r.source_version_id), r.text)
        again = fetcher.fetch(SYN_URL, job_id="job", stage="S3")
        self.assertTrue(again.from_cache)
        self.assertEqual(len([u for u in opener.urls() if EFETCH in u]), 1)

    def test_cookie_page_cached_before_is_replaced(self):
        cache = SourceCache(self.root)
        bad = cache.put(SYN_URL, COOKIE_HTML, extract(COOKIE_HTML, "text/html")[0], content_type="text/html", status=203)
        fetcher, _ = make_fetcher(self.root, StubOpener(routes()), cache)
        r = fetcher.fetch(SYN_URL, job_id="job", stage="S3")
        self.assertTrue(r.ok)
        self.assertFalse(r.from_cache)
        self.assertNotEqual(r.source_version_id, bad)
        self.assertEqual(cache.lookup_url(SYN_URL), r.source_version_id)

    def test_record_without_abstract_is_not_a_source(self):
        fetcher, cache = make_fetcher(self.root, StubOpener(routes(efetch=(200, "text/xml", GCS_XML))))
        r = fetcher.fetch(GCS_URL, job_id="job", stage="S3")
        self.assertFalse(r.ok)
        self.assertEqual((r.status, r.reason, r.detail), (200, "no_abstract", "pubmed_no_abstract"))
        self.assertIsNone(cache.lookup_url(GCS_URL))

    def test_failures_of_the_interface(self):
        cases = [((200, "text/xml", ERROR_XML), ("error", "pubmed_efetch_unparsable")),
                 ((200, "text/xml", EMPTY_XML), ("broken_link", "pubmed_no_record")),
                 ((500, "text/plain", b""), ("error", "pubmed_efetch_http_500")),
                 ((429, "application/json", b"{}"), ("error", "pubmed_efetch_http_429"))]
        for efetch, expected in cases:
            with self.subTest(efetch=efetch[0]):
                root = self.root / str(len(list(self.root.iterdir())))
                fetcher, cache = make_fetcher(root, StubOpener(routes(efetch=efetch)))
                r = fetcher.fetch(GCS_URL, job_id="job", stage="S3")
                self.assertFalse(r.ok)
                self.assertEqual((r.reason, r.detail), expected)
                self.assertIsNone(cache.lookup_url(GCS_URL))

    def test_pubmed_robots_still_apply(self):
        opener = StubOpener(routes(robots=(200, "text/plain", b"User-agent: *\nDisallow: /\n")))
        fetcher, _ = make_fetcher(self.root, opener)
        r = fetcher.fetch(SYN_URL, job_id="job", stage="S3")
        self.assertEqual(r.reason, "robots")
        self.assertFalse([u for u in opener.urls() if EFETCH in u])

    def test_budget_counts_one_fetch(self):
        from harness.models.budget import BudgetLedger
        ledger = BudgetLedger(self.root, CONFIG)
        ledger.open("job", "term", False)
        config = copy.deepcopy(CONFIG)
        config["fetch"].update(per_host_interval_seconds=0, retries=0)
        fetcher = Fetcher(config, self.root, budget=ledger, opener=StubOpener(routes()), sleep=lambda s: None)
        fetcher.fetch(SYN_URL, job_id="job", stage="S3", purpose="efficacy")
        fetcher.fetch(SYN_URL, job_id="job", stage="S3", purpose="efficacy")
        report = ledger.report("job")
        self.assertEqual(sum(report["used"]["fetch"].values()), 1)
        self.assertEqual(report["cache_hits"], 1)


class S3Tests(unittest.TestCase):
    """S3 with the real fetcher: an abstract is collected; a citation-only record is dropped with its cause."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        services = h.cq_services(self.dir)
        self.opener = StubOpener(routes())
        services.fetcher, services.cache = make_fetcher(self.dir, self.opener)
        self.ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": data.CQ_TEXT}, services)
        self.ctx.run("S1", s1_classify.run)
        self.ctx.run("S2", s2_plan.run)
        self.ctx.at("S3")
        s1, s2 = self.ctx.outputs("S1"), self.ctx.outputs("S2")
        self.col = s3_collect.Collector(self.ctx, s1, s2, common.load_type(self.ctx, s1["type"]), 0, None)

    def run_hit(self, query, url, title, pmid, year):
        self.ctx.services.biblio.pmids[pmid] = {"found": True, "title": title, "year": year,
                                                "journal": "J", "pmid": pmid}
        self.ctx.services.searcher.hits[query] = [{"title": title, "url": url, "snippet": "",
                                                   "source_hint": "randomized controlled trial"}]
        return self.col.run_query(2, {"query": query, "purpose": "efficacy"})

    def test_abstract_is_collected_as_a_source_version(self):
        log = self.run_hit("synthetic scale", SYN_URL, "A synthetic screening scale: development and validation.",
                           "99999901", "2005")
        self.assertEqual(log["fetched"], [{"url": SYN_URL, "outcome": "collected"}])
        sv_id = self.col.collected[SYN_URL]["source_version_id"]
        self.assertIn("RESULTS:", self.ctx.services.cache.get_text(sv_id))

    def test_citation_only_record_outside_an_origin_step_is_dropped(self):
        # A CQ has no origin_source step: other behaviour is unchanged (dropped with its cause).
        self.opener.routes[EFETCH] = (200, "text/xml", GCS_XML)
        log = self.run_hit("gcs original", GCS_URL, "Assessment of coma and impaired consciousness. A practical scale.",
                           "4136544", "1974")
        self.assertEqual(log["fetched"], [{"url": GCS_URL, "outcome": "failed:no_abstract"}])
        dropped = [d for d in self.col.dropped if d["url"] == GCS_URL]
        self.assertEqual((dropped[0]["reason"], dropped[0]["detail"]), ("fetch_no_abstract", "pubmed_no_abstract"))
        self.assertNotIn(GCS_URL, self.col.unreached)


class ScaleOriginTests(unittest.TestCase):
    """D-124: in the scale-original step of a term (SC1, origin_source) an unreadable original is recorded."""

    TITLE = "Assessment of coma and impaired consciousness. A practical scale."

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        services = h.cq_services(self.dir)
        self.opener = StubOpener(routes(efetch=(200, "text/xml", GCS_XML)))
        services.fetcher, services.cache = make_fetcher(self.dir, self.opener)
        self.ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": data.CQ_TEXT}, services)
        self.ctx.run("S1", s1_classify.run)
        self.ctx.run("S2", s2_plan.run)
        self.ctx.at("S3")
        self.s1, s2 = self.ctx.outputs("S1"), self.ctx.outputs("S2")
        self.term = common.load_type(self.ctx, "term")
        self.s2 = dict(s2, profiles=["scale"])
        services.biblio.pmids["4136544"] = {"found": True, "title": self.TITLE, "year": "1974",
                                            "journal": "Lancet", "pmid": "4136544",
                                            "doi": "10.1016/s0140-6736(74)91639-0"}

    def collector(self, s2):
        return s3_collect.Collector(self.ctx, self.s1, s2, self.term, 0, None)

    def search(self, col, step, query, *, url=GCS_URL):
        self.ctx.services.searcher.hits[query] = [{"title": self.TITLE, "url": url, "snippet": "",
                                                   "source_hint": "original article"}]
        return col.run_query(step, {"query": query, "purpose": "efficacy"})

    def diff_records(self):
        return [util.read_json(p) for p in (self.ctx.workspace / "ckg_diff").glob("*/*.json")]

    def test_origin_steps(self):
        self.assertEqual(s3_collect.origin_steps(self.term, self.s2), {2})
        self.assertEqual(s3_collect.origin_steps(self.term, dict(self.s2, profiles=[])), set())
        self.assertEqual(s3_collect.origin_steps(common.load_type(self.ctx, "criteria"), {"profiles": []}), {2})
        self.assertEqual(s3_collect.origin_steps(common.load_type(self.ctx, "cq"), {"profiles": []}), set())

    def test_teasdale_jennett_is_recorded_as_unreached_with_its_location(self):
        col = self.collector(self.s2)
        log = self.search(col, 2, "Teasdale Jennett 1974")
        self.assertEqual(log["fetched"], [{"url": GCS_URL, "outcome": "unreached:no_abstract"}])
        u = col.unreached[GCS_URL]
        self.assertEqual(u["reason"], "no_abstract")
        self.assertEqual(u["why_promising"], "尺度の原典を探す段で見つかった一次情報（原典の候補）")
        self.assertEqual(u["detail"], "pubmed_no_abstract")
        recs = {r["record_type"]: r for r in self.diff_records()}
        unr, src = recs["unreached_source"], recs["source"]
        self.assertEqual((unr["link"], unr["reason"], unr["source_id"]), (GCS_URL, "no_abstract", src["id"]))
        self.assertEqual(unr["article_ids"], [self.s1["article_id"]])
        self.assertEqual(src["identifiers"], {"url": GCS_URL, "pmid": "4136544",
                                              "doi": "10.1016/s0140-6736(74)91639-0"})
        self.assertEqual(src["reachability"], "unreachable")
        self.assertNotIn(GCS_URL, [d["url"] for d in col.dropped])

    def test_other_steps_and_profiles_are_unchanged(self):
        col = self.collector(self.s2)
        self.search(col, 3, "gcs international")              # not the origin step: dropped as before
        self.assertNotIn(GCS_URL, col.unreached)
        self.assertEqual([d["reason"] for d in col.dropped if d["url"] == GCS_URL], ["fetch_no_abstract"])
        other = "https://pubmed.ncbi.nlm.nih.gov/4136545/"
        self.ctx.services.biblio.pmids["4136545"] = dict(self.ctx.services.biblio.pmids["4136544"], pmid="4136545")
        self.opener.routes[EFETCH] = (200, "text/xml", GCS_XML.replace(b">4136544<", b">4136545<"))
        col = self.collector(dict(self.s2, profiles=[]))    # not a scale: no origin step
        self.search(col, 2, "gcs original 2", url=other)
        self.assertNotIn(other, col.unreached)
        self.assertFalse([r for r in self.diff_records() if r["record_type"] == "unreached_source"])

    def test_error_reason_in_the_origin_step_is_still_dropped(self):
        self.opener.routes[EFETCH] = (500, "text/plain", b"")
        col = self.collector(self.s2)
        self.search(col, 2, "Teasdale Jennett 1974")
        self.assertNotIn(GCS_URL, col.unreached)
        self.assertEqual([d["reason"] for d in col.dropped if d["url"] == GCS_URL], ["fetch_error"])

    def test_memoised_fetch_with_the_old_reason_is_mapped(self):
        col = self.collector(self.s2)
        key = "fetch-" + common.short_key(GCS_URL)
        util.atomic_write_json(self.ctx.workspace / "stages" / "S3" / "memo" / f"{key}.json", {
            "generation": 1, "value": {"status": "failed", "ok": False, "http_status": 200,
                                       "source_version_id": None, "reason": "error", "detail": "pubmed_no_abstract",
                                       "content_type": "text/xml", "from_cache": False, "content_hash": None,
                                       "published_date": None, "version_label": "", "retrieved_at": None,
                                       "text_year": None}})
        self.search(col, 2, "Teasdale Jennett 1974")
        self.assertEqual(col.unreached[GCS_URL]["reason"], "no_abstract")
        self.assertFalse([u for u in self.opener.urls() if EFETCH in u])


class LabelTests(unittest.TestCase):
    def test_reason_is_in_the_schema_the_research_tables_and_the_page_labels(self):
        from harness.write import modules
        schema = util.read_json(ROOT / "schemas" / "ckg" / "unreached_source.schema.json")
        self.assertIn("no_abstract", schema["properties"]["reason"]["enum"])
        self.assertIn("no_abstract", common.UNREACHED_REASONS)
        self.assertEqual(common.REACHABILITY["no_abstract"], "unreachable")
        label = modules.REASON_LABELS["no_abstract"]
        self.assertIn("抄録なし", label)
        self.assertNotIn("有料", label)
        self.assertEqual(set(modules.REASON_LABELS), set(common.UNREACHED_REASONS))


if __name__ == "__main__":
    unittest.main()
