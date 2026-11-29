"""D-90 (COND1_FIX2 N1): publisher kinds decide which source types a host may vouch for.

Grounds: job_77587ca239bd4578 (NVAF, DOAC vs warfarin) found the JCS guideline PDFs
(j-circ.or.jp) and PMC systematic reviews but sent them to needs_review because the
publisher list only knew two neurology hosts. The search hits of that job are kept
in `fixtures_cond1fix2/job77587_s3_hits.json` (url, title, source_hint).
"""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import util
from harness.config import PUBLISHER_KIND_IDS, ConfigError, load_config
from harness.research import common, s1_classify, s2_plan, s3_collect
from harness.services import FetchResult
from harness.sources.tiers import DOMAIN_RULES, classify_tier, rules_from_config, rules_from_kinds
from tests.fixtures_research import data
from tests.fixtures_research import helpers as h

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "sfmh.toml"
FIXTURES = Path(__file__).resolve().parent / "fixtures_cond1fix2"
CONFIG = load_config(CONFIG_PATH)
RULES = rules_from_config(CONFIG) + DOMAIN_RULES

JCS2020 = "https://www.j-circ.or.jp/cms/wp-content/uploads/2020/01/JCS2020_Ono.pdf"
JCS2024 = "https://www.j-circ.or.jp/cms/wp-content/uploads/2024/03/JCS2024_Iwasaki.pdf"
PMC_SRS = ("https://pmc.ncbi.nlm.nih.gov/articles/PMC6485997/", "https://pmc.ncbi.nlm.nih.gov/articles/PMC8375644/",
           "https://pmc.ncbi.nlm.nih.gov/articles/PMC4054633/", "https://pmc.ncbi.nlm.nih.gov/articles/PMC8800560/")
PMC_GUIDELINE = "https://pmc.ncbi.nlm.nih.gov/articles/PMC11104284/"
JSTAGE_GL = "https://www.jstage.jst.go.jp/article/circj/89/7/89_CJ-24-0073/_html/-char/en"


def tier(source_type, url, **kw):
    return classify_tier(source_type, url, common.host_of(url), rules=RULES, **kw)


class PublisherKindRulesTests(unittest.TestCase):
    def test_bundled_config_has_every_required_kind(self):
        kinds = {r["kind"] for r in rules_from_config(CONFIG)}
        self.assertTrue(set(PUBLISHER_KIND_IDS) <= kinds)
        society = CONFIG["sources"]["publisher_kinds"]["jp_medical_society"]["domains"]
        self.assertGreaterEqual(len(society), 50)
        for domain in ("j-circ.or.jp", "naika.or.jp", "jsge.or.jp", "jds.or.jp", "jsn.or.jp", "jrs.or.jp",
                       "jsmo.or.jp", "jpeds.or.jp", "jsog.or.jp", "jspn.or.jp", "joa.or.jp", "dermatol.or.jp",
                       "kansensho.or.jp", "jpn-geriat-soc.or.jp", "anesth.or.jp", "neurology-jp.org"):
            self.assertIn(domain, society)

    def test_japanese_society_guideline_is_A_but_only_for_guidelines(self):
        self.assertEqual(tier("guideline", JCS2020), "A")
        self.assertEqual(tier("guideline", "https://www.jds.or.jp/modules/publication/"), "A")
        self.assertEqual(tier("guideline", "https://jsn.or.jp/medic/guideline/"), "A")
        # The society host vouches for its guidelines, not for anything typed rct/sr_ma.
        self.assertEqual(tier("rct", JCS2020), "needs_review")
        self.assertEqual(tier("sr_ma", "https://www.jsge.or.jp/a"), "needs_review")
        # society_commentary keeps its type rule (B).
        self.assertEqual(tier("society_commentary", "https://www.j-circ.or.jp/a"), "B")

    def test_literature_index_vouches_for_papers_not_guidelines(self):
        for url in PMC_SRS:
            self.assertEqual(tier("sr_ma", url), "A", url)
        self.assertEqual(tier("rct", "https://pmc.ncbi.nlm.nih.gov/articles/PMC1/"), "A")
        self.assertEqual(tier("sr_ma", "https://www.ncbi.nlm.nih.gov/pmc/articles/PMC6485997/"), "A")
        # A guideline mirrored on PMC: the host does not tell who issued it.
        self.assertEqual(tier("guideline", PMC_GUIDELINE), "needs_review")
        # The path prefix keeps the rest of www.ncbi.nlm.nih.gov (Bookshelf) out.
        self.assertEqual(tier("sr_ma", "https://www.ncbi.nlm.nih.gov/books/NBK1/"), "needs_review")
        self.assertEqual(tier("observational", PMC_SRS[0]), "needs_review")

    def test_open_repository_needs_a_bibliographic_match(self):
        url = "https://www.jstage.jst.go.jp/article/xyz/1/1/1_1/_article/-char/ja"
        self.assertEqual(tier("sr_ma", url), "needs_review")
        self.assertEqual(tier("guideline", JSTAGE_GL), "needs_review")
        self.assertEqual(tier("sr_ma", url, verified_publisher=True), "A")
        self.assertEqual(tier("observational", url, verified_publisher=True), "needs_review")

    def test_government_sr_publisher_and_international_bodies(self):
        self.assertEqual(tier("label", "https://www.pmda.go.jp/PmdaSearch/iyakuDetail/x"), "A")
        self.assertEqual(tier("insurance", "https://www.mhlw.go.jp/a"), "A")
        self.assertEqual(tier("guideline", "https://minds.jcqhc.or.jp/summary/c00464/"), "A")
        self.assertEqual(tier("sr_ma", "https://www.cochrane.org/evidence/CD011373"), "A")
        self.assertEqual(tier("guideline", "https://www.nice.org.uk/guidance/ng196"), "A")
        self.assertEqual(tier("guideline", "https://www.who.int/publications/i/item/1"), "A")
        self.assertEqual(tier("rct", "https://www.nice.org.uk/a"), "needs_review")

    def test_unknown_and_spoofed_hosts_stay_needs_review(self):
        self.assertEqual(tier("guideline", "https://www.escardio.org/Guidelines/x"), "needs_review")
        self.assertEqual(tier("guideline", "https://academic.oup.com/eurheartj/article/45/36/3314/7738779"),
                         "needs_review")
        self.assertEqual(tier("guideline", "https://j-circ.or.jp.attacker.invalid/a.pdf"), "needs_review")
        self.assertEqual(tier("guideline", "https://notj-circ.or.jp/a.pdf"), "needs_review")
        self.assertEqual(tier("sr_ma", "https://pmc.ncbi.nlm.nih.gov.evil.example/articles/PMC1/"), "needs_review")

    def test_tier_x_still_wins(self):
        self.assertEqual(tier("guideline", "https://note.com/someone/n/1"), "X")
        self.assertEqual(tier("news", "https://www.j-circ.or.jp/topics/x/"), "X")
        self.assertEqual(tier("blog", PMC_SRS[0]), "X")

    def test_rules_are_deterministic_and_order_free(self):
        kinds = CONFIG["sources"]["publisher_kinds"]
        reordered = dict(reversed(list(kinds.items())))
        self.assertEqual(rules_from_kinds(kinds), rules_from_kinds(reordered))


class ConfigWiringTests(unittest.TestCase):
    def load_changed(self, mutate):
        with CONFIG_PATH.open("rb") as stream:
            import tomllib
            raw = tomllib.load(stream)
        changed = copy.deepcopy(raw)
        mutate(changed)
        with patch("harness.config.tomllib.load", return_value=changed):
            return load_config(CONFIG_PATH)

    def test_a_kind_and_a_domain_can_be_added_in_the_file(self):
        def mutate(cfg):
            kinds = cfg["sources"]["publisher_kinds"]
            kinds["jp_medical_society"]["domains"].append("example-society.jp")
            kinds["intl_medical_society"] = {"label": "海外の医学会", "tier": "A", "types": ["guideline"],
                                             "requires_verified": False, "domains": ["escardio.org"]}
        cfg = self.load_changed(mutate)
        rules = rules_from_config(cfg) + DOMAIN_RULES
        self.assertEqual(classify_tier("guideline", "https://www.example-society.jp/gl.pdf", rules=rules), "A")
        self.assertEqual(classify_tier("guideline", "https://www.escardio.org/Guidelines/x", rules=rules), "A")

    def test_invalid_kinds_are_config_errors(self):
        cases = {
            "bad tier": lambda c: c["sources"]["publisher_kinds"]["jp_government"].update(tier="S"),
            "unknown type": lambda c: c["sources"]["publisher_kinds"]["jp_government"].update(types=["label", "magic"]),
            "star on tier A": lambda c: c["sources"]["publisher_kinds"]["sr_publisher"].update(types=["*"]),
            "empty domains": lambda c: c["sources"]["publisher_kinds"]["sr_publisher"].update(domains=[]),
            "wildcard domain": lambda c: c["sources"]["publisher_kinds"]["sr_publisher"].update(domains=["*.org"]),
            "verified not bool": lambda c: c["sources"]["publisher_kinds"]["sr_publisher"].update(requires_verified="no"),
            "missing kind": lambda c: c["sources"]["publisher_kinds"].pop("jp_medical_society"),
            "missing key": lambda c: c["sources"]["publisher_kinds"]["open_repository"].pop("requires_verified"),
        }
        for name, mutate in cases.items():
            with self.subTest(name):
                with self.assertRaises(ConfigError):
                    self.load_changed(mutate)


class S3WiringTests(unittest.TestCase):
    """The configured kinds reach S3's tier rules (`Collector.rules`), with extra tier_rules first."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def collector(self, services=None):
        services = services or h.cq_services(self.dir)
        ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": data.CQ_TEXT}, services)
        ctx.run("S1", s1_classify.run)
        ctx.run("S2", s2_plan.run)
        ctx.at("S3")
        s1, s2 = ctx.outputs("S1"), ctx.outputs("S2")
        return ctx, s3_collect.Collector(ctx, s1, s2, common.load_type(ctx, s1["type"]), 0, None)

    def test_collector_rules_come_from_config(self):
        _, col = self.collector()
        self.assertEqual(col.rules[:len(rules_from_config(h.CONFIG))], rules_from_config(h.CONFIG))
        self.assertIn("jp_medical_society", {r.get("kind") for r in col.rules})

    def test_extra_tier_rules_are_still_honoured_first(self):
        services = h.cq_services(self.dir)
        services.extra["tier_rules"] = ({"domains": ("verified-society.example",), "types": ("guideline",),
                                          "tier": "A"},)
        _, col = self.collector(services)
        self.assertEqual(col.rules[0]["domains"], ("verified-society.example",))
        self.assertEqual(classify_tier("guideline", "https://verified-society.example/gl", rules=col.rules), "A")

    def test_jcs_guideline_hit_is_fetched_and_collected_as_japanese(self):
        ctx, col = self.collector()
        query = "日本循環器学会 不整脈薬物治療ガイドライン"
        ctx.services.searcher.hits[query] = [
            {"title": "2020年改訂版 不整脈薬物治療ガイドライン", "url": JCS2020, "snippet": "",
             "source_hint": "学会公式ガイドライン（PDF）"},
            {"title": "2023 ACC/AHA/ACCP/HRS Guideline for the Diagnosis and Management of Atrial Fibrillation",
             "url": PMC_GUIDELINE, "snippet": "", "source_hint": "Professional society guideline"}]
        ctx.services.fetcher.results[JCS2020] = FetchResult(
            JCS2020, True, 200, None, "[[page 1]]\n" + "不整脈薬物治療ガイドライン 本文。" * 200, "application/pdf")
        log = col.run_query(1, {"query": query, "purpose": "efficacy"})
        self.assertEqual(log["fetched"], [{"url": JCS2020, "outcome": "collected"}])
        got = col.collected[JCS2020]
        self.assertEqual((got["source_type"], got["tier"], got["jurisdiction"]), ("guideline", "A", "JP"))
        self.assertEqual(col.jp_guideline()["url"], JCS2020)
        self.assertIn(PMC_GUIDELINE, col.needs_review)
        self.assertNotIn(PMC_GUIDELINE, [c["url"] for c in ctx.services.fetcher.calls])


class Job77587ReplayTests(unittest.TestCase):
    """Read-only replay of the screening step on the hits of job_77587ca239bd4578."""

    @classmethod
    def setUpClass(cls):
        cls.fixture = json.loads((FIXTURES / "job77587_s3_hits.json").read_text(encoding="utf-8"))
        cls.result = {}
        for q in cls.fixture["queries"]:
            for hit in q["hits"]:
                kind = common.guess_source_type(hit["source_hint"], hit["url"], hit["title"])
                cls.result[hit["url"]] = (kind, tier(kind, hit["url"]))

    def test_before_the_fix_the_jcs_guidelines_and_pmc_srs_were_needs_review(self):
        before = set(self.fixture["before"]["needs_review"])
        self.assertTrue({JCS2020, JCS2024, *PMC_SRS} <= before)

    def test_jcs_guidelines_are_now_tier_A_guidelines(self):
        for url in (JCS2020, JCS2024):
            self.assertEqual(self.result[url], ("guideline", "A"), url)
            self.assertEqual(common.jurisdiction_of(url, "", "guideline"), "JP")

    def test_pmc_systematic_reviews_are_now_tier_A(self):
        for url in PMC_SRS:
            self.assertEqual(self.result[url], ("sr_ma", "A"), url)

    def test_hosts_without_a_known_publisher_stay_needs_review(self):
        for url in (PMC_GUIDELINE, JSTAGE_GL,
                    "https://academic.oup.com/eurheartj/article/45/36/3314/7738779",
                    "https://www.escardio.org/Guidelines/Clinical-Practice-Guidelines/Atrial-Fibrillation",
                    "https://www.jacc.org/doi/10.1016/j.jacc.2023.08.017"):
            self.assertEqual(self.result[url][1], "needs_review", url)


if __name__ == "__main__":
    unittest.main()
