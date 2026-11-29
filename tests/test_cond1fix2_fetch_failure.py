"""D-91 (COND1_FIX2 N2): failure pages served with HTTP 2xx are failed fetches.

Grounds: in job_77587ca239bd4578 the edoxaban package insert URL returned the PMDA
error page with HTTP 200 and PubMed returned a cookie-requirement page with HTTP
203; S3 adopted both as sources. Minimised copies of the two pages are in
`fixtures_cond1fix2/`.
"""
import copy
import tempfile
import threading
import tomllib
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from harness import util
from harness.config import ConfigError, load_config
from harness.research import common, s1_classify, s2_plan, s3_collect
from harness.services import FetchResult
from harness.sources import failure_page
from harness.sources.cache import SourceCache
from harness.sources.extract_text import extract
from harness.sources.fetcher import Fetcher
from tests.fixtures_research import data
from tests.fixtures_research import helpers as h

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "sfmh.toml"
FIXTURES = Path(__file__).resolve().parent / "fixtures_cond1fix2"
CONFIG = load_config(CONFIG_PATH)
RULES = failure_page.rules_from_config(CONFIG)

PMDA_HTML = (FIXTURES / "pmda_error_page.html").read_bytes()
PUBMED_HTML = (FIXTURES / "pubmed_cookie_page.html").read_bytes()
PMDA_URL = "https://www.pmda.go.jp/PmdaSearch/iyakuDetail/ResultDataSetPDF/430574_3339002F1020_1_18"
PUBMED_URL = "https://pubmed.ncbi.nlm.nih.gov/29105079/"


def text_of(raw, content_type="text/html; charset=utf-8"):
    return extract(raw, content_type)[0]


def long_label_text():
    """A package-insert-shaped document (synthetic) whose footer mentions cookies and JavaScript."""
    sections = ["1. 警告", "2. 禁忌（次の患者には投与しないこと）", "4. 効能又は効果", "6. 用法及び用量",
                "8. 重要な基本的注意", "9. 特定の背景を有する患者に関する注意", "11. 副作用", "11.1 重大な副作用",
                "17. 臨床成績", "17.1 有効性及び安全性に関する試験"]
    body = "\n".join(f"{s}\n" + "本項の記載は試験用に作った文章であり、実在の添付文書の写しではない。" * 12 for s in sections)
    footer = ("このサイトではCookieを使用しています。Cookieを有効にしてください。"
              "JavaScriptを有効にしてご覧ください。エラーが表示される場合はお問い合わせください。")
    return "[[page 1]]\n2025年11月改訂（第5版）\n" + body + "\n" + footer


def long_article_text():
    """A paper page (synthetic) with a cookie banner and a JavaScript notice in its footer."""
    paragraph = ("This synthetic abstract paragraph stands in for a real article body and repeats "
                 "to reach the length of an ordinary paper page. ")
    return ("Direct oral anticoagulants versus warfarin: a systematic review - Journal\n"
            + "Abstract\n" + paragraph * 40 + "\nResults\n" + paragraph * 40
            + "\nWe use cookies. Enable cookies to keep your preferences. Cookies must be enabled for login."
            + "\nPlease enable JavaScript for the full experience. Page not found? Use the search box.")


class DetectorTests(unittest.TestCase):
    def test_pmda_error_page_from_job77587_is_a_broken_link(self):
        found = failure_page.detect(text_of(PMDA_HTML, "text/html;charset=UTF-8"), RULES)
        self.assertEqual((found["id"], found["reason"]), ("error_page", "broken_link"))
        self.assertIn("title", found["hits"])

    def test_pubmed_cookie_page_from_job77587_is_an_error(self):
        found = failure_page.detect(text_of(PUBMED_HTML), RULES)
        self.assertEqual((found["id"], found["reason"]), ("cookie_required", "error"))
        self.assertEqual(failure_page.detail_of(found), "failure_page:cookie_required")

    def test_long_real_documents_with_footer_words_pass(self):
        for text in (long_label_text(), long_article_text()):
            self.assertGreater(failure_page.visible_chars(text), 2000)
            self.assertIsNone(failure_page.detect(text, RULES))

    def test_short_genuine_index_page_passes(self):
        # Shape of the PMDA drug page (612 visible chars in job_77587ca239bd4578): short, no failure words.
        text = ("PMDA 医療用医薬品情報 医療関係者向け\nエリキュース錠2.5mg／エリキュース錠5mg\n一般名／成分名 :\nアピキサバン\n"
                "添付文書\nPDF(2026年03月06日)\nHTML\n患者向医薬品ガイド\nインタビューフォーム\nリスク管理計画（RMP)")
        self.assertIsNone(failure_page.detect(text, RULES))

    def test_one_weak_signal_is_not_enough_for_an_error_page(self):
        # Title "Error" alone (e.g. a short note titled "Medication errors") needs a second signal.
        self.assertIsNone(failure_page.detect("Medication errors in older adults\nShort note.", RULES))
        self.assertIsNotNone(failure_page.detect("Error\nPage not found\nReturn to the home page.", RULES))

    def test_full_width_and_case_are_normalised(self):
        self.assertIsNotNone(failure_page.detect("ＣＯＯＫＩＥＳ ＭＵＳＴ ＢＥ ＥＮＡＢＬＥＤ", RULES))

    def test_bot_challenge_and_script_requirement(self):
        self.assertEqual(failure_page.detect("Just a moment...\nChecking your browser before accessing.", RULES)["id"],
                         "bot_challenge")
        self.assertEqual(failure_page.detect("App\nYou need to enable JavaScript to run this app.", RULES)["id"],
                         "script_required")

    @unittest.skipUnless((ROOT / "data" / "cache" / "sv_1cdf255aa5886cea" / "text.txt").exists(),
                         "live cache of job_77587ca239bd4578 not present")
    def test_live_cache_of_job77587(self):
        cache = ROOT / "data" / "cache"
        read = lambda sv: (cache / sv / "text.txt").read_text(encoding="utf-8")
        self.assertEqual(failure_page.detect(read("sv_0f011e3456583721"), RULES)["id"], "error_page")
        self.assertEqual(failure_page.detect(read("sv_f7d799332b4a568b"), RULES)["id"], "cookie_required")
        for sv in ("sv_1cdf255aa5886cea",   # dabigatran package insert (PDF)
                   "sv_916ff736fe8ae76e",   # Cochrane summary page (mentions cookies)
                   "sv_3aefbecbf480c1a3",   # PMDA drug index page (short)
                   "sv_2d48091adfd9c697", "sv_d577a4acbeaff505"):  # PMDA safety notices (PDF)
            if (cache / sv / "text.txt").exists():
                self.assertIsNone(failure_page.detect(read(sv), RULES), sv)


class ConfigTests(unittest.TestCase):
    def load_changed(self, mutate):
        with CONFIG_PATH.open("rb") as stream:
            raw = tomllib.load(stream)
        changed = copy.deepcopy(raw)
        mutate(changed)
        with patch("harness.config.tomllib.load", return_value=changed):
            return load_config(CONFIG_PATH)

    def test_rules_and_thresholds_live_in_the_config(self):
        rules = CONFIG["fetch"]["failure_page"]["rules"]
        self.assertEqual({r["id"] for r in rules}, {"cookie_required", "script_required", "bot_challenge", "error_page"})

        def lower(cfg):
            for r in cfg["fetch"]["failure_page"]["rules"]:
                r["max_chars"] = 100
        cfg = self.load_changed(lower)
        self.assertIsNone(failure_page.detect(text_of(PUBMED_HTML), failure_page.rules_from_config(cfg)))

    def test_bundled_config_round_trips_through_model_runner_validation(self):
        # ModelRunner re-emits the config as TOML; arrays of tables must survive (D-91 rules).
        from harness.models.runner import ModelRunner, validate_config
        again = validate_config(copy.deepcopy(CONFIG))
        self.assertEqual(again["fetch"]["failure_page"]["rules"], CONFIG["fetch"]["failure_page"]["rules"])
        self.assertEqual(again["sources"], CONFIG["sources"])
        with tempfile.TemporaryDirectory() as folder:
            ModelRunner(copy.deepcopy(CONFIG), folder)

    def test_invalid_rules_are_config_errors(self):
        def rule(cfg):
            return cfg["fetch"]["failure_page"]["rules"][0]
        cases = {
            "unknown reason": lambda c: rule(c).update(reason="member_only"),
            "zero max_chars": lambda c: rule(c).update(max_chars=0),
            "no phrases": lambda c: rule(c).update(phrases=[]),
            "min_hits too large": lambda c: rule(c).update(min_hits=99),
            "duplicate id": lambda c: c["fetch"]["failure_page"]["rules"][1].update(id=rule(c)["id"]),
            "no rules": lambda c: c["fetch"]["failure_page"].update(rules=[]),
        }
        for name, mutate in cases.items():
            with self.subTest(name):
                with self.assertRaises(ConfigError):
                    self.load_changed(mutate)


class _Handler(BaseHTTPRequestHandler):
    pages = {}

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path == "/robots.txt":
            status, ctype, body = 200, "text/plain", b"User-agent: *\nAllow: /\n"
        else:
            status, ctype, body = self.pages.get(self.path, (404, "text/plain", b""))
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.end_headers()
        self.wfile.write(body)


class FetcherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _Handler.pages = {
            "/pmda-error": (200, "text/html;charset=UTF-8", PMDA_HTML),
            "/pubmed-cookie": (203, "text/html; charset=utf-8", PUBMED_HTML),
            "/article": (200, "text/html; charset=utf-8",
                         ("<html><head><title>Article</title></head><body><main>"
                          + "<p>" + long_article_text().replace("\n", "</p><p>") + "</p></main></body></html>").encode()),
        }
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        config = copy.deepcopy(CONFIG)
        config["fetch"].update(per_host_interval_seconds=0, retries=0, timeout_seconds=5)
        self.cache = SourceCache(self.tmp.name)
        self.fetcher = Fetcher(config, self.tmp.name, cache=self.cache, sleep=lambda s: None)

    def fetch(self, path):
        return self.fetcher.fetch(self.base + path, job_id="job", stage="S3")

    def test_http_200_error_page_fails_and_is_not_cached(self):
        r = self.fetch("/pmda-error")
        self.assertFalse(r.ok)
        self.assertEqual((r.status, r.reason, r.detail), (200, "broken_link", "failure_page:error_page"))
        self.assertIsNone(self.cache.lookup_url(self.base + "/pmda-error"))

    def test_http_203_cookie_page_fails(self):
        r = self.fetch("/pubmed-cookie")
        self.assertFalse(r.ok)
        self.assertEqual((r.status, r.reason, r.detail), (203, "error", "failure_page:cookie_required"))
        self.assertIsNone(self.cache.lookup_url(self.base + "/pubmed-cookie"))

    def test_long_article_with_footer_words_is_fetched_and_cached(self):
        r = self.fetch("/article")
        self.assertTrue(r.ok, r.reason)
        self.assertIsNotNone(self.cache.lookup_url(self.base + "/article"))

    def test_failure_page_already_in_the_cache_is_not_reused(self):
        url = self.base + "/article"
        bad = self.cache.put(url, PUBMED_HTML, text_of(PUBMED_HTML), content_type="text/html", status=203)
        self.assertEqual(self.cache.lookup_url(url), bad)
        r = self.fetch("/article")
        self.assertTrue(r.ok)
        self.assertFalse(r.from_cache)
        self.assertNotEqual(r.source_version_id, bad)
        self.assertEqual(self.cache.lookup_url(url), r.source_version_id)


class S3Tests(unittest.TestCase):
    """S3 does not adopt failure pages and records why (D-91)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        services = h.cq_services(self.dir)
        self.ctx = h.FakeCtx(self.dir, util.new_id("job"), {"text": data.CQ_TEXT}, services)
        self.ctx.run("S1", s1_classify.run)
        self.ctx.run("S2", s2_plan.run)
        self.ctx.at("S3")
        s1, s2 = self.ctx.outputs("S1"), self.ctx.outputs("S2")
        self.col = s3_collect.Collector(self.ctx, s1, s2, common.load_type(self.ctx, s1["type"]), 0, None)

    def run_hits(self, step, query, hits, results):
        self.ctx.services.searcher.hits[query] = hits
        self.ctx.services.fetcher.results.update(results)
        return self.col.run_query(step, {"query": query, "purpose": "harm"})

    def test_pmda_error_page_label_is_not_adopted(self):
        log = self.run_hits(5, "エドキサバン 添付文書", [
            {"title": "エドキサバン錠 添付文書", "url": PMDA_URL, "snippet": "", "source_hint": "PMDA・医薬品電子添文"}],
            {PMDA_URL: FetchResult(PMDA_URL, True, 200, "sv_0f011e3456583721",
                                   text_of(PMDA_HTML, "text/html;charset=UTF-8"), "text/html;charset=UTF-8")})
        self.assertEqual(log["fetched"], [{"url": PMDA_URL, "outcome": "failed:broken_link"}])
        self.assertNotIn(PMDA_URL, self.col.collected)
        dropped = [d for d in self.col.dropped if d["url"] == PMDA_URL]
        self.assertEqual(dropped[0]["reason"], "fetch_broken_link")
        self.assertEqual(dropped[0]["detail"], "failure_page:error_page")
        self.assertNotIn(PMDA_URL, {s["identifiers"]["url"] for s in h.sources_in_diff(self.ctx.workspace)})

    def test_pubmed_cookie_page_is_not_adopted(self):
        hit = {"title": "Direct oral anticoagulants versus warfarin for preventing stroke: a systematic review",
               "url": PUBMED_URL, "snippet": "", "source_hint": "Cochrane review abstract"}
        self.ctx.services.biblio.pmids["29105079"] = {"found": True, "title": hit["title"], "year": "2017",
                                                      "journal": "Cochrane Database Syst Rev", "pmid": "29105079"}
        # A fetcher that passes the cookie page as ok (as the cache did in job_77587ca239bd4578).
        log = self.run_hits(3, "doac warfarin cochrane", [hit], {
            PUBMED_URL: FetchResult(PUBMED_URL, True, 203, "sv_f7d799332b4a568b", text_of(PUBMED_HTML),
                                    "text/html; charset=utf-8", True)})
        self.assertEqual(log["fetched"], [{"url": PUBMED_URL, "outcome": "failed:error"}])
        self.assertNotIn(PUBMED_URL, self.col.collected)
        dropped = [d for d in self.col.dropped if d["url"] == PUBMED_URL]
        self.assertEqual((dropped[0]["reason"], dropped[0]["detail"]), ("fetch_error", "failure_page:cookie_required"))

    def test_failure_detail_from_the_fetcher_is_recorded(self):
        log = self.run_hits(5, "label q", [
            {"title": "エドキサバン錠 添付文書", "url": PMDA_URL, "snippet": "", "source_hint": "PMDA・医薬品電子添文"}],
            {PMDA_URL: FetchResult(PMDA_URL, False, 200, None, reason="broken_link", detail="failure_page:error_page")})
        self.assertEqual(log["fetched"][0]["outcome"], "failed:broken_link")
        self.assertEqual([d.get("detail") for d in self.col.dropped if d["url"] == PMDA_URL],
                         ["failure_page:error_page"])

    def test_broken_link_on_a_promising_primary_source_is_listed_as_unreached(self):
        url = "https://www.j-circ.or.jp/cms/wp-content/uploads/2024/03/JCS2024_Iwasaki.pdf"
        self.run_hits(4, "jcs 2024 update", [
            {"title": "2024年JCS/JHRS ガイドライン フォーカスアップデート版 不整脈治療", "url": url, "snippet": "",
             "source_hint": "学会公式ガイドライン"}],
            {url: FetchResult(url, True, 200, None, "エラー\nページが見つかりません\nお探しのページは見つかりませんでした。",
                              "text/html")})
        self.assertNotIn(url, self.col.collected)
        self.assertEqual(self.col.unreached[url]["reason"], "broken_link")
        self.assertEqual(self.col.unreached[url]["detail"], "failure_page:error_page")


if __name__ == "__main__":
    unittest.main()
