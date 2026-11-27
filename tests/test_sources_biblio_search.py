from dataclasses import asdict
import io
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit

from harness.config import load_config
from harness.models.budget import BudgetLedger
from harness.models.fake import FakeModelRunner
from harness.sources.biblio import Biblio, titles_match
from harness.sources.fake import FakeBiblio, FakeFetcher, FakeSearcher
from harness.sources.searcher import Searcher
from harness.sources.tiers import classify_tier

ROOT = Path(__file__).resolve().parents[1]


class Response(io.BytesIO):
    status = 200
    headers = {"Content-Type": "application/json"}


class NoWait:
    def wait(self, url):
        pass


class BiblioTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config = load_config(ROOT / "config/sfmh.toml")
        self.requests = []
        self.payload = {}
        def opener(req, **kwargs):
            self.requests.append(req)
            return Response(json.dumps(self.payload).encode("utf-8"))
        self.biblio = Biblio(self.config, self.temp.name, opener=opener)
        self.biblio.limiter = NoWait()

    def test_ncbi_metadata_retraction_and_durable_cache(self):
        self.payload = {"result": {"42": {"title": "A &amp; B trial.", "pubdate": "2015 Oct",
            "fulljournalname": "Example Journal", "pubtype": ["Retracted Publication"],
            "articleids": [{"idtype": "doi", "value": "10.1234/test"}]}}}
        record = self.biblio.lookup_pmid("42")
        self.assertEqual((record.title, record.year, record.doi, record.retracted), ("A & B trial.", "2015", "10.1234/test", True))
        query = parse_qs(urlsplit(self.requests[0].full_url).query)
        self.assertEqual(query["tool"], [self.config["fetch"]["ncbi_tool"]])
        self.assertNotIn("email", query)
        self.assertNotIn("mailto", query)
        self.assertEqual(self.biblio.lookup_pmid("42"), record)
        self.assertEqual(len(self.requests), 1)
        resumed = Biblio(self.config, self.temp.name, opener=lambda *a, **k: self.fail("cache missed"))
        self.assertEqual(resumed.lookup_pmid("42"), record)

    def test_crossref_notice_directions_and_normalized_doi_cache(self):
        self.payload = {"status": "ok", "message": {"title": ["Trial"], "issued": {"date-parts": [[2020, 3]]},
            "container-title": ["Journal"], "updated-by": [{"type": "retraction"}],
            "relation": {"is-corrected-by": [{"id": "10.1234/correct"}]}}}
        record = self.biblio.lookup_doi("https://doi.org/10.1234/TEST")
        self.assertTrue(record.retracted)
        self.assertTrue(record.raw["correction_detected"])
        self.assertEqual(record.year, "2020")
        self.assertEqual(self.biblio.lookup_doi("doi:10.1234/test"), record)
        self.assertEqual(len(self.requests), 1)
        self.assertIn("10.1234%2Ftest", self.requests[0].full_url)

    def test_update_to_retraction_and_relation(self):
        for idx, notice in enumerate(({"update-to": [{"type": "retraction"}]},
                                      {"relation": {"is-retracted-by": [{"id": "x"}]}})):
            self.payload = {"message": {"title": ["T"], **notice}}
            self.assertTrue(self.biblio.lookup_doi(f"10.1234/test{idx}").retracted)

    def test_m0_biblio_samples_offline(self):
        raw = ROOT / "data/m0/endpoints/raw"
        self.payload = json.loads((raw / "ncbi_esummary.txt").read_text(encoding="utf-8"))
        pmid = self.biblio.lookup_pmid("26474316")
        self.payload = json.loads((raw / "crossref.txt").read_text(encoding="utf-8"))
        doi = self.biblio.lookup_doi("10.1002/mds.26424")
        self.assertTrue(pmid.found and doi.found)
        self.assertTrue(titles_match(pmid.title, doi.title))

    def test_invalid_identifiers_and_not_found(self):
        with self.assertRaises(ValueError):
            self.biblio.lookup_pmid("42&email=bad")
        with self.assertRaises(ValueError):
            self.biblio.lookup_doi("bad")
        self.payload = {"result": {}}
        self.assertFalse(self.biblio.lookup_pmid("42").found)

    def test_titles_normalization_and_no_false_short_match(self):
        self.assertTrue(titles_match("MDS: Clinical Criteria!", "mds clinical criteria"))
        self.assertTrue(titles_match("Ａ trial", "A trial"))
        self.assertFalse(titles_match("", ""))
        self.assertFalse(titles_match("Trial A", "Trial B"))
        self.assertFalse(titles_match("Study 2015", "Study 2016"))
        # Search hits that drop a subtitle or trailing group author (PL-0 A).
        self.assertTrue(titles_match(
            "Pramipexole vs levodopa as initial treatment for Parkinson disease: A randomized controlled trial",
            "Pramipexole vs levodopa as initial treatment for Parkinson disease: A randomized controlled trial. "
            "Parkinson Study Group."))
        self.assertTrue(titles_match(
            "Long-term effectiveness of dopamine agonists and monoamine oxidase B inhibitors compared with "
            "levodopa as initial treatment for Parkinson's disease (PD MED)",
            "Long-term effectiveness of dopamine agonists and monoamine oxidase B inhibitors compared with "
            "levodopa as initial treatment for Parkinson's disease (PD MED): a large, open-label, pragmatic "
            "randomised trial."))
        self.assertFalse(titles_match("Levodopa in early Parkinson disease", "Levodopa in early Parkinson disease: "
                                      "a randomised trial"))  # too short to trust a prefix
        self.assertFalse(titles_match("Effect of levodopa on motor outcomes in early Parkinson disease patients",
                                      "Effect of levodopa on motor outcomes in early Parkinson disease patients "
                                      "is not sustained"))


class SearchTierTests(unittest.TestCase):
    def test_search_uses_research_web_schema_and_one_budget_unit(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = BudgetLedger(directory)
            ledger.open("job", "cq", True)
            hit = {"title": "Study", "url": "https://example.org/", "snippet": "Abstract", "source_hint": "rct"}
            models = FakeModelRunner({"research": [{"hits": [hit]}]})
            hits = Searcher(models, ledger).search("query", job_id="job", stage="S3", purpose="harm")
            self.assertEqual(asdict(hits[0]), hit)
            call = models.calls[0]
            self.assertEqual((call["role"], call["prompt"], call["web_search"]), ("research", "search_web", True))
            self.assertEqual(ledger.report("job")["used"]["search"]["harm"], 1)

    def test_rule_tiers_and_ambiguous_sources(self):
        cases = [("label", "https://www.pmda.go.jp/a", "A"),
                 ("insurance", "https://mhlw.go.jp/a", "A"),
                 ("rct", "https://pubmed.ncbi.nlm.nih.gov/42/", "A"),
                 ("guideline", "https://neurology-jp.org/a", "A"),
                 ("sr_ma", "https://cochranelibrary.com/a", "A"),
                 ("society_commentary", "https://neurology-jp.org/a", "B"),
                 ("textbook", "", "B"), ("other", "https://note.com/a", "X"),
                 ("news", "https://pmda.go.jp/a", "X"),
                 ("guideline", "https://pmda.go.jp.attacker.invalid/a", "needs_review"),
                 ("review", "https://example.org/a", "needs_review"),
                 ("other", "https://pubmed.ncbi.nlm.nih.gov/42/", "needs_review")]
        for kind, url, expected in cases:
            with self.subTest(kind=kind, url=url):
                self.assertEqual(classify_tier(kind, url), expected)
        self.assertEqual(classify_tier("guideline", publisher="Verified society", verified_publisher=True), "A")

    def test_fake_source_protocol_shapes(self):
        self.assertFalse(FakeBiblio().lookup_pmid("1").found)
        self.assertFalse(FakeFetcher().fetch("https://example.org/", job_id="job", stage="S3").ok)
        self.assertEqual(FakeSearcher().search("q", job_id="job", stage="S3"), [])
