"""D-105 (THIN_FIX P1b, Q-17) and D-106 (P1c): verified literature-index papers, official scale publishers
and Japanese public information pages.

Grounds: in the 7 thin jobs before THIN_FIX, the S3 screening sent the original papers and the
official score sheets of the scales to needs_review (GCS: glasgowcomascale.org, NIHSS: the NINDS
forms, MoCA: PubMed 15817019, UPDRS: the MDS page). The needs_review hits of those jobs, with the
bibliographic lookups S3 made, are kept in `fixtures_thinfix/q17_needs_review.json` (made by
harness_contracts/thin_fix/reclassify_q17.py from the before snapshot; no network).
"""
import copy
import json
import tempfile
import types
import unittest
from pathlib import Path

from harness import util
from harness.config import load_config
from harness.research import common, s1_classify, s2_plan, s3_collect
from harness.services import BiblioRecord, FetchResult
from harness.sources.tiers import DOMAIN_RULES, classify_tier, rules_from_config, rules_from_kinds
from tests.fixtures_research import data
from tests.fixtures_research import helpers as h

ROOT = Path(__file__).resolve().parents[1]
CONFIG = load_config(ROOT / "config" / "sfmh.toml")
RULES = rules_from_config(CONFIG) + DOMAIN_RULES
D105_KINDS = ("literature_index_verified", "scale_official")
D106_KINDS = ("jp_public_info",)


def _rules_without(kinds_out):
    return rules_from_kinds({k: v for k, v in CONFIG["sources"]["publisher_kinds"].items()
                             if k not in kinds_out}) + DOMAIN_RULES


# Before D-105 and D-106 (the rules the 7 jobs ran with), and with D-105 only (P1b).
OLD_RULES = _rules_without(D105_KINDS + D106_KINDS)
D105_RULES = _rules_without(D106_KINDS)
FIXTURE = Path(__file__).resolve().parent / "fixtures_thinfix" / "q17_needs_review.json"

MOCA = "https://pubmed.ncbi.nlm.nih.gov/15817019/"
PMC = "https://pmc.ncbi.nlm.nih.gov/articles/PMC5877503/"
PMC_OLD = "https://www.ncbi.nlm.nih.gov/pmc/articles/PMC5877503/"
GCS_AID = "https://www.glasgowcomascale.org/downloads/GCS-Assessment-Aid-English.pdf?v=2"
NIHSS_FORM = "https://www.ninds.nih.gov/sites/default/files/documents/NIH-Stroke-Scale_updatedFeb2024_508.pdf"
MDS_JA = "https://ja.movementdisorders.org/MDS/a"


def tier(source_type, url, rules=RULES, **kw):
    return classify_tier(source_type, url, common.host_of(url), rules=rules, **kw)


class VerifiedLiteratureIndexTests(unittest.TestCase):
    def test_kind_is_configured_as_tier_b_requiring_a_bibliographic_match(self):
        spec = CONFIG["sources"]["publisher_kinds"]["literature_index_verified"]
        self.assertEqual((spec["tier"], spec["requires_verified"]), ("B", True))
        self.assertEqual(set(spec["types"]), {"observational", "other", "review"})
        # The existing literature index (tier A for rct/sr_ma, no match needed) is unchanged.
        spec = CONFIG["sources"]["publisher_kinds"]["literature_index"]
        self.assertEqual((spec["tier"], spec["types"], spec["requires_verified"]), ("A", ["rct", "sr_ma"], False))

    def test_verified_pubmed_and_pmc_papers_of_other_types_are_b(self):
        for url in (MOCA, PMC, PMC_OLD):
            for source_type in ("observational", "other", "review"):
                with self.subTest(url=url, source_type=source_type):
                    self.assertEqual(tier(source_type, url, verified_publisher=True), "B")

    def test_without_the_bibliographic_match_they_stay_needs_review(self):
        for url in (MOCA, PMC, PMC_OLD):
            for source_type in ("observational", "other", "review"):
                with self.subTest(url=url, source_type=source_type):
                    self.assertEqual(tier(source_type, url), "needs_review")

    def test_rct_and_sr_ma_stay_a_with_or_without_the_match(self):
        for url in (MOCA, PMC, PMC_OLD):
            for source_type in ("rct", "sr_ma"):
                for verified in (False, True):
                    with self.subTest(url=url, source_type=source_type, verified=verified):
                        self.assertEqual(tier(source_type, url, verified_publisher=verified), "A")

    def test_guidelines_on_pmc_and_other_ncbi_parts_are_not_vouched_for(self):
        self.assertEqual(tier("guideline", PMC), "needs_review")
        # Bookshelf (same host as old PMC URLs) is outside the kind's path prefix.
        self.assertEqual(tier("other", "https://www.ncbi.nlm.nih.gov/books/NBK600643/", verified_publisher=True),
                         "needs_review")
        # J-STAGE (anything goes) is not a literature index: observational stays needs_review.
        self.assertEqual(tier("observational", "https://www.jstage.jst.go.jp/article/x/1/1/1_1/_article",
                              verified_publisher=True), "needs_review")

    def test_tier_x_always_wins(self):
        for kw in ({}, {"verified_publisher": True}):
            self.assertEqual(tier("blog", MOCA, **kw), "X")
            self.assertEqual(tier("news", PMC, **kw), "X")
            self.assertEqual(tier("other", "https://x.com/someone/status/1", **kw), "X")
            self.assertEqual(tier("blog", GCS_AID, **kw), "X")


class ScaleOfficialPublisherTests(unittest.TestCase):
    def test_kind_is_configured_as_tier_b_without_guidelines(self):
        spec = CONFIG["sources"]["publisher_kinds"]["scale_official"]
        self.assertEqual((spec["tier"], spec["requires_verified"]), ("B", False))
        self.assertEqual(set(spec["types"]), {"other", "textbook", "society_commentary"})
        self.assertEqual(set(spec["domains"]), {"glasgowcomascale.org", "ninds.nih.gov", "mocacognition.com",
                                                "movementdisorders.org"})

    def test_new_domains_match(self):
        for url in (GCS_AID, "https://www.glasgowcomascale.org/faq/", NIHSS_FORM,
                    "https://www.ninds.nih.gov/health-information/stroke/assess-and-treat",
                    "https://mocacognition.com/paper/", MDS_JA,
                    "https://www.movementdisorders.org/MDS/Education/Rating-Scales.htm"):
            with self.subTest(url=url):
                self.assertEqual(tier("other", url), "B")
                self.assertEqual(tier("other", url, rules=OLD_RULES), "needs_review")

    def test_only_the_named_types(self):
        self.assertEqual(tier("guideline", NIHSS_FORM), "needs_review")
        self.assertEqual(tier("rct", GCS_AID), "needs_review")
        self.assertEqual(tier("observational", MDS_JA), "needs_review")

    def test_similar_hosts_do_not_match(self):
        for url in ("https://www.glasgowcomascale.org.evil.example/aid.pdf", "https://glasgowcomascale.com/",
                    "https://notglasgowcomascale.org/", "https://www.gla.ac.uk/schools/x/glasgowcomascale/",
                    "https://www.nih.gov/ninds", "https://cde.nlm.nih.gov/formView?tinyId=XJ_O0J4ri7",
                    "https://ninds.nih.gov.attacker.invalid/x.pdf", "https://www.myninds.nih.gov.example/",
                    "https://mocacognition.com.example/", "https://mocatest.org/",
                    "https://www.parkinsons.va.gov/resources/UPDRS.asp",
                    "https://www.parkinsons.org.uk/professionals/resources/mds-updrs",
                    "https://movementdisorders.org.example/", "https://notmovementdisorders.org/",
                    "https://onlinelibrary.wiley.com/doi/10.1002/mds.26424",
                    "https://escholarship.org/uc/item/1zd719dv"):
            with self.subTest(url=url):
                self.assertEqual(tier("other", url), "needs_review")

    def test_rules_stay_order_free(self):
        kinds = CONFIG["sources"]["publisher_kinds"]
        self.assertEqual(rules_from_kinds(kinds), rules_from_kinds(dict(reversed(list(kinds.items())))))


class S3VerificationPathTests(unittest.TestCase):
    """The bibliographic match runs in S3's screening, before the selection and the fetch."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        services = h.cq_services(Path(self.tmp.name))
        self.ctx = h.FakeCtx(Path(self.tmp.name), util.new_id("job"), {"text": data.CQ_TEXT}, services)
        self.ctx.run("S1", s1_classify.run)
        self.ctx.run("S2", s2_plan.run)
        self.ctx.at("S3")
        s1, s2 = self.ctx.outputs("S1"), self.ctx.outputs("S2")
        self.col = s3_collect.Collector(self.ctx, s1, s2, common.load_type(self.ctx, s1["type"]), 0, None)
        self.services = services

    def hit(self, url, title, snippet="", hint="Journal article"):
        return {"url": url, "title": title, "snippet": snippet, "source_hint": hint}

    def screen(self, hit):
        return self.col._screen(1, {"query": "q", "purpose": "efficacy"}, hit, 0, {"triggers": []})

    def test_matched_pubmed_paper_of_type_other_is_a_b_candidate(self):
        title = "The Montreal Cognitive Assessment, MoCA: a brief screening tool for mild cognitive impairment"
        self.services.biblio.pmids["15817019"] = BiblioRecord(True, title + ".", "2005", "J Am Geriatr Soc",
                                                              "15817019", "10.1111/j.1532-5415.2005.53221.x")
        record = self.screen(self.hit(MOCA, title))
        self.assertEqual((record["tier"], record["source_type"]), ("B", "other"))
        self.assertEqual(record["biblio"]["pmid"], "15817019")
        self.assertIn(("pmid", "15817019"), self.services.biblio.calls)

    def test_unmatched_or_missing_records_are_not_candidates(self):
        self.services.biblio.pmids["15817019"] = BiblioRecord(True, "A different paper entirely about something",
                                                              "2005", "J", "15817019")
        self.assertIsNone(self.screen(self.hit(MOCA, "The Montreal Cognitive Assessment, MoCA")))
        self.assertEqual(self.col.dropped[-1]["reason"], "biblio_title_mismatch")
        self.assertIsNone(self.screen(self.hit("https://pubmed.ncbi.nlm.nih.gov/99999999/", "Unknown paper")))
        self.assertEqual(self.col.dropped[-1]["reason"], "biblio_not_found")

    def test_pmc_without_pmid_or_doi_is_not_checked_and_stays_needs_review(self):
        self.assertIsNone(self.screen(self.hit(PMC, "Diagnostic Criteria for Parkinson's Disease: a review",
                                               hint="review")))
        self.assertEqual(self.col.needs_review[PMC]["reason"], "tier_needs_review")
        self.assertEqual(self.services.biblio.calls, [])

    def test_pmc_with_a_doi_in_the_snippet_is_checked_and_b(self):
        title = "Diagnostic Criteria for Parkinson's Disease: From James Parkinson to the Concept of Prodromal"
        doi = "10.3389/fneur.2018.00156"
        self.services.biblio.dois[doi] = BiblioRecord(True, title, "2018", "Front Neurol", doi=doi)
        record = self.screen(self.hit(PMC, title, snippet=f"doi: {doi}", hint="review"))
        self.assertEqual((record["tier"], record["source_type"]), ("B", "review"))
        self.assertIn(("doi", doi), self.services.biblio.calls)

    def test_check_runs_before_the_fetch(self):
        query = "MoCA original paper"
        title = "The Montreal Cognitive Assessment, MoCA: a brief screening tool for mild cognitive impairment"
        bad = "https://pubmed.ncbi.nlm.nih.gov/11111111/"
        self.services.biblio.pmids["15817019"] = BiblioRecord(True, title, "2005", "J Am Geriatr Soc", "15817019")
        self.services.searcher.hits[query] = [self.hit(MOCA, title), self.hit(bad, "Not in the index")]
        self.services.fetcher.results[MOCA] = FetchResult(MOCA, True, 200, None, "MoCA abstract. " * 200,
                                                          "text/html")
        log = self.col.run_query(1, {"query": query, "purpose": "efficacy"})
        self.assertEqual([f["url"] for f in log["fetched"]], [MOCA])
        self.assertNotIn(bad, [c["url"] for c in self.services.fetcher.calls])
        self.assertEqual(self.services.biblio.calls, [("pmid", "15817019"), ("pmid", "11111111")])


class _Memo:
    def __init__(self, values):
        self.values = values

    def memo(self, key, fn):
        return copy.deepcopy(self.values[key]) if key in self.values else fn()


class _Offline:
    def lookup_pmid(self, pmid):
        return BiblioRecord(False, pmid=pmid)

    def lookup_doi(self, doi):
        return BiblioRecord(False, doi=doi)


def replay_screen(row, rules):
    stub = types.SimpleNamespace(seen=set(), rules=rules, triggers={}, dropped=[], needs_review={},
                                 biblio=_Offline(), ctx=_Memo(row["biblio_memo"]))
    stub._verify_paper = types.MethodType(s3_collect.Collector._verify_paper, stub)
    stub._off_topic = lambda record, source_type: None
    record = s3_collect.Collector._screen(stub, row["step"], {"query": "r", "purpose": "r"}, row["hit"], 0,
                                          {"triggers": []})
    if record is not None:
        return ("fetch_candidate", record["tier"])
    if stub.triggers:
        return ("trigger_x", "X")
    if stub.dropped:
        return ("dropped", stub.dropped[0]["reason"])
    return ("needs_review", "needs_review")


class Q17ReplayTests(unittest.TestCase):
    """The needs_review hits of the 7 jobs, screened again (real `_screen`, offline)."""

    EXPECTED_B = {
        "https://www.ninds.nih.gov/health-information/stroke/assess-and-treat",
        "https://www.ninds.nih.gov/sites/default/files/2024-05/KnowStroke_NIHStrokeScale_May2024_508c.pdf",
        NIHSS_FORM, MOCA, "https://pubmed.ncbi.nlm.nih.gov/20141536/",
        ("https://ja.movementdisorders.org/MDS/%E5%AD%A6%E4%BD%8D/%E8%A9%95%E4%BE%A1%E3%82%B9%E3%82%B1%E3%83%BC%E3%83%AB"
         "/MDS-%E6%8E%A8%E5%A5%A8%E8%A9%95%E4%BE%A1%E5%B0%BA%E5%BA%A6.htm"),
        "https://pubmed.ncbi.nlm.nih.gov/36602274/",
        "https://www.movementdisorders.org/MDS/News/Newsroom/Position-Papers/MDS-Position-Diagnosis-of-PD.htm",
        GCS_AID, "https://www.glasgowcomascale.org/faq/", "https://www.glasgowcomascale.org/what-is-gcs/",
    }

    @classmethod
    def setUpClass(cls):
        cls.rows = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def test_fixture_covers_the_7_jobs(self):
        self.assertEqual(len(self.rows), 38)
        self.assertEqual(len({r["job"] for r in self.rows}), 7)

    def test_before_d105_every_hit_is_needs_review_again(self):
        for row in self.rows:
            with self.subTest(url=row["url"]):
                self.assertEqual(replay_screen(row, OLD_RULES), ("needs_review", "needs_review"))

    def test_after_d105_only_the_expected_hits_become_b_candidates(self):
        got = {}
        for row in self.rows:
            got[row["url"]] = replay_screen(row, D105_RULES)
        self.assertEqual({u for u, v in got.items() if v[0] == "fetch_candidate"}, self.EXPECTED_B)
        self.assertTrue(all(v == ("fetch_candidate", "B") for u, v in got.items() if u in self.EXPECTED_B))
        self.assertTrue(all(v == ("needs_review", "needs_review") for u, v in got.items()
                            if u not in self.EXPECTED_B))

    def test_the_three_pubmed_papers_needed_their_bibliographic_match(self):
        for row in self.rows:
            if "pubmed.ncbi.nlm.nih.gov" in row["url"]:
                with self.subTest(url=row["url"]):
                    self.assertTrue(row["biblio_memo"])
                    unverified = dict(row, biblio_memo={})
                    self.assertEqual(replay_screen(unverified, RULES)[0], "dropped")


MHLW_NANBYO = "https://www.mhlw.go.jp/stf/newpage_53881.html"
NANBYOU = "https://www.nanbyou.or.jp/entry/3806"
NCGG = "https://www.ncgg.go.jp/hospital/iryokankei/documents/nintishomanual2025.pdf"
JACR = "https://www.jacr.jp/cms/wp-content/uploads/2026/03/Guide20260403_comp.pdf"


class JapanesePublicInfoTests(unittest.TestCase):
    """D-106 (THIN_FIX P1c): explanations by Japanese public bodies and public information centres are B."""

    NEW_URLS = (MHLW_NANBYO, "https://www.mhlw.go.jp/content/12404000/000573373.pdf",
                "https://www.e-healthnet.mhlw.go.jp/information/heart/k-01-001.html", NANBYOU, NCGG,
                "https://www.ncnp.go.jp/hospital/patient/disease01.html",
                "https://www.ncvc.go.jp/hospital/pub/knowledge/disease/stroke/")

    def test_kind_is_configured_as_tier_b_without_guidelines(self):
        spec = CONFIG["sources"]["publisher_kinds"]["jp_public_info"]
        self.assertEqual((spec["tier"], spec["requires_verified"]), ("B", False))
        self.assertEqual(set(spec["types"]), {"other", "society_commentary", "textbook"})
        self.assertEqual(set(spec["domains"]), {"mhlw.go.jp", "nanbyou.or.jp", "ncnp.go.jp", "ncgg.go.jp",
                                                "ncvc.go.jp"})

    def test_new_domains_are_b_for_the_named_types(self):
        for url in self.NEW_URLS:
            for source_type in ("other", "society_commentary", "textbook"):
                with self.subTest(url=url, source_type=source_type):
                    self.assertEqual(tier(source_type, url), "B")
            with self.subTest(url=url, rules="D-105"):
                self.assertEqual(tier("other", url, rules=D105_RULES), "needs_review")

    def test_other_types_are_not_vouched_for(self):
        for url in (NANBYOU, NCGG, "https://www.ncnp.go.jp/a.pdf", "https://www.ncvc.go.jp/a"):
            for source_type in ("guideline", "rct", "sr_ma", "observational", "review", "label"):
                with self.subTest(url=url, source_type=source_type):
                    self.assertEqual(tier(source_type, url), "needs_review")

    def test_existing_tier_a_of_the_national_agencies_is_unchanged(self):
        for source_type in ("label", "pmda_safety", "pmda_review", "insurance", "guideline"):
            with self.subTest(source_type=source_type):
                self.assertEqual(tier(source_type, MHLW_NANBYO), "A")
                self.assertEqual(tier(source_type, MHLW_NANBYO, rules=D105_RULES), "A")
        # PMDA is not a public information centre: its "other" pages stay needs_review.
        self.assertEqual(tier("other", "https://www.pmda.go.jp/files/000000.pdf"), "needs_review")
        # Observational/rct on mhlw.go.jp were needs_review and stay so.
        self.assertEqual(tier("observational", MHLW_NANBYO), "needs_review")

    def test_jacr_is_a_medical_society_for_guidelines_only(self):
        self.assertIn("jacr.jp", CONFIG["sources"]["publisher_kinds"]["jp_medical_society"]["domains"])
        self.assertEqual(tier("guideline", JACR), "A")
        self.assertEqual(tier("guideline", JACR, rules=OLD_RULES), "A")  # the society list is not D-105/106
        self.assertEqual(tier("other", JACR), "needs_review")
        self.assertEqual(tier("society_commentary", JACR), "B")  # the type rule, as before
        self.assertNotIn("jacr.jp", CONFIG["sources"]["publisher_kinds"]["jp_public_info"]["domains"])

    def test_similar_hosts_do_not_match(self):
        for url in ("https://www.mhlw.go.jp.evil.example/a.pdf", "https://notmhlw.go.jp/a", "https://mhlw.jp/a",
                    "https://www.nanbyou.or.jp.example/entry/1", "https://nanbyou.jp/", "https://xnanbyou.or.jp/",
                    "https://ncnp.go.jp.attacker.invalid/x.pdf", "https://www.ncgg.jp/", "https://ncvc.org/",
                    "https://www.myncgg.go.jp/", "https://www.ncc.go.jp/jp/index.html",
                    "https://www.scj.go.jp/ja/member/iinkai/ninchi/pdf/ninchi-siryo2401-5.pdf",
                    "https://www.ms-supportnavi.com/about/glossary/a-z.html", "https://go.jp/a",
                    "https://www.jacr.jp.example/a.pdf"):
            with self.subTest(url=url):
                self.assertEqual(tier("other", url), "needs_review")
        self.assertEqual(tier("guideline", "https://www.jacr.jp.example/a.pdf"), "needs_review")

    def test_tier_x_always_wins(self):
        for url in (MHLW_NANBYO, NANBYOU, NCGG):
            for source_type in ("blog", "news", "sns", "aggregator", "commercial_summary"):
                with self.subTest(url=url, source_type=source_type):
                    self.assertEqual(tier(source_type, url), "X")
        self.assertEqual(tier("other", "https://x.com/mhlw/status/1"), "X")


class Q17ReplayD106Tests(unittest.TestCase):
    """The same 38 needs_review hits of the 7 jobs with D-106 added."""

    EXPECTED_D106 = {
        NCGG, MHLW_NANBYO, NANBYOU,  # MoCA; MS略称 (mhlw also in EDSS)
        "https://www.mhlw.go.jp/content/11201000/000650621.pdf",
        "https://www.mhlw.go.jp/content/12404000/000573373.pdf",  # GCS
    }

    @classmethod
    def setUpClass(cls):
        cls.rows = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def test_after_d106_the_japanese_public_pages_are_added(self):
        got = {}
        for row in self.rows:
            got[(row["job"], row["url"])] = replay_screen(row, RULES)
        b = {u for (_, u), v in got.items() if v[0] == "fetch_candidate"}
        self.assertEqual(b, Q17ReplayTests.EXPECTED_B | self.EXPECTED_D106)
        self.assertTrue(all(v == ("fetch_candidate", "B") for (_, u), v in got.items() if u in b))
        self.assertTrue(all(v == ("needs_review", "needs_review") for (_, u), v in got.items() if u not in b))
        # Six rows (mhlw newpage_53881 is in both MS略称 and EDSS).
        self.assertEqual(sum(1 for (_, u), v in got.items() if u in self.EXPECTED_D106), 6)

    def test_society_and_company_pages_stay_needs_review(self):
        rows = {r["url"]: r for r in self.rows}
        for url in (JACR, "https://www.ms-supportnavi.com/about/glossary/a-z.html"):
            with self.subTest(url=url):
                self.assertEqual(replay_screen(rows[url], RULES), ("needs_review", "needs_review"))


if __name__ == "__main__":
    unittest.main()
