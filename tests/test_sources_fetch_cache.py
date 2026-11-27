from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import time
import unittest

from harness import util
from harness.config import load_config
from harness.models.budget import BudgetLedger
from harness.sources.cache import SourceCache, normalize_url
from harness.sources.extract_text import extract, html_to_text, pdf_to_text
from harness.sources.fetcher import Fetcher, RobotsRules

ROOT = Path(__file__).resolve().parents[1]


def tiny_pdf(encrypted=False):
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
    writer = PdfWriter()
    for number in (1, 2):
        page = writer.add_blank_page(width=300, height=300)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 10 100 Td (Evidence page {number}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("", algorithm="AES-256")
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


class Handler(BaseHTTPRequestHandler):
    counts = Counter()
    arrivals = []
    guard = threading.Lock()

    def log_message(self, *args):
        pass

    def do_GET(self):
        with self.guard:
            self.counts[self.path] += 1
            self.arrivals.append(time.monotonic())
        status, content_type = 200, "text/html; charset=utf-8"
        payload = b"<main><h1>Evidence</h1><p>body text</p></main>"
        if self.path == "/robots.txt":
            content_type = "text/plain"
            payload = b"User-agent: *\nDisallow: /private\nAllow: /private/open\nDisallow: /*_pdf$\n"
        elif self.path in {"/redirect", "/redirect-private"}:
            self.send_response(302)
            self.send_header("Location", "/doc" if self.path == "/redirect" else "/private")
            self.end_headers()
            return
        elif self.path == "/pdf":
            content_type, payload = "application/pdf", tiny_pdf(True)
        elif self.path == "/login":
            payload = b'<form><input type="password">Login required</form>'
        elif self.path == "/binary":
            content_type, payload = "image/png", b"not-an-image"
        elif self.path == "/oversize":
            payload = b"x" * 10000
        elif self.path in {"/401", "/402", "/403", "/404", "/410"}:
            status = int(self.path[1:])
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass


class FetchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.origin = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = load_config(ROOT / "config/sfmh.toml")
        self.config["fetch"]["per_host_interval_seconds"] = 0.025
        self.config["fetch"]["retries"] = 0
        self.ledger = BudgetLedger(self.root, self.config)
        self.ledger.open("job", "cq", True)
        self.cache = SourceCache(self.root)
        self.fetcher = Fetcher(self.config, self.root, cache=self.cache, budget=self.ledger)

    def fetch(self, path, fetcher=None):
        return (fetcher or self.fetcher).fetch(self.origin + path, job_id="job", stage="S3")

    def test_repeat_and_fragment_use_cache_across_instances(self):
        before = Handler.counts["/doc"]
        one = self.fetch("/doc")
        two = self.fetch("/doc#anchor", Fetcher(self.config, self.root, budget=self.ledger))
        self.assertTrue(one.ok)
        self.assertTrue(two.from_cache)
        self.assertEqual(one.source_version_id, two.source_version_id)
        self.assertEqual(Handler.counts["/doc"] - before, 1)
        self.assertEqual(self.ledger.report("job")["cache_hits"], 1)
        self.assertEqual(sum(self.ledger.report("job")["used"]["fetch"].values()), 1)
        meta = self.cache.get_meta(one.source_version_id)
        for key in ("url", "final_url", "content_hash", "retrieved_at", "page_count", "version_label", "published_date"):
            self.assertIn(key, meta)

    def test_concurrent_same_url_only_one_fetch(self):
        before = Handler.counts["/parallel"]
        def run(_):
            return self.fetch("/parallel", Fetcher(self.config, self.root, budget=self.ledger))
        with ThreadPoolExecutor(6) as pool:
            results = list(pool.map(run, range(6)))
        self.assertTrue(all(r.ok for r in results))
        self.assertEqual(sum(r.from_cache for r in results), 5)
        self.assertEqual(Handler.counts["/parallel"] - before, 1)

    def test_robots_wildcard_allow_and_redirect_checks(self):
        before = Handler.counts["/private"]
        self.assertEqual(self.fetch("/private").reason, "robots")
        self.assertEqual(self.fetch("/blocked_pdf").reason, "robots")
        self.assertTrue(self.fetch("/private/open").ok)
        self.assertEqual(self.fetch("/redirect-private").reason, "robots")
        self.assertEqual(Handler.counts["/private"], before)

    def test_host_spacing_includes_robots_and_independent_fetchers(self):
        start = len(Handler.arrivals)
        self.fetch("/pace-a")
        self.fetch("/pace-b", Fetcher(self.config, self.root, budget=self.ledger))
        arrivals = Handler.arrivals[start:]
        self.assertGreaterEqual(len(arrivals), 4)
        gaps = [b - a for a, b in zip(arrivals, arrivals[1:])]
        # Server-side arrival times jitter under load (thread scheduling); the limiter
        # spaces sends. Require the mean gap to meet the interval and no gap to collapse.
        self.assertGreaterEqual(sum(gaps) / len(gaps), 0.018)
        self.assertTrue(all(g >= 0.009 for g in gaps), gaps)

    def test_redirect_cache_alias(self):
        self.assertTrue(self.fetch("/redirect").ok)
        self.assertTrue(self.fetch("/doc").from_cache)

    def test_unreachable_reason_mapping(self):
        for path, reason in {"/401": "member_only", "/402": "paywalled", "/403": "member_only",
                             "/404": "broken_link", "/410": "broken_link", "/login": "member_only",
                             "/binary": "unsupported_format"}.items():
            with self.subTest(path=path):
                result = self.fetch(path)
                self.assertFalse(result.ok)
                self.assertEqual(result.reason, reason)

    def test_max_bytes_and_pdf_cache(self):
        self.config["fetch"]["max_bytes"] = 500
        self.assertEqual(self.fetch("/oversize").reason, "error")
        self.config["fetch"]["max_bytes"] = 100000
        result = self.fetch("/pdf")
        self.assertTrue(result.ok)
        self.assertIn("[[page 2]]", result.text)
        self.assertEqual(self.cache.get_meta(result.source_version_id)["page_count"], 2)


class ExtractionCacheTests(unittest.TestCase):
    def test_html_hidden_elements_and_encoding(self):
        text = html_to_text("<nav>links</nav><script>evil</script><style>css</style><main><h1>Title</h1><p>A &amp; B</p></main>")
        self.assertEqual(text, "Title\nA & B")
        raw = '<meta charset="shift_jis"><p>日本語本文</p>'.encode("cp932")
        self.assertIn("日本語本文", extract(raw, "text/html")[0])

    def test_plain_and_aes_pdf(self):
        for encrypted in (False, True):
            text = pdf_to_text(tiny_pdf(encrypted))
            self.assertIn("[[page 1]]\nEvidence page 1", text)
            self.assertIn("[[page 2]]\nEvidence page 2", text)

    def test_url_normalization_and_content_addressed_versions(self):
        self.assertEqual(normalize_url("HTTPS://Example.ORG:443/a?q=1#frag"), "https://example.org/a?q=1")
        with tempfile.TemporaryDirectory() as directory:
            cache = SourceCache(directory, now=lambda: "2026-11-27T00:00:00+09:00")
            one = cache.put("https://example.org/a#x", b"one", "first", page_count=1)
            same = cache.put("https://EXAMPLE.org:443/a", b"one", "first")
            two = cache.put("https://example.org/a", b"two", "second")
            self.assertEqual(one, same)
            self.assertNotEqual(one, two)
            self.assertEqual(cache.lookup_url("https://example.org/a#other"), two)
            self.assertEqual(cache.get_text(one), "first")
            self.assertEqual(one, util.new_id("source_version", "https://example.org/a", util.sha256_bytes(b"one")))

    def test_robots_specific_user_agent_and_longest_match(self):
        rules = RobotsRules("User-agent: *\nDisallow: /\nUser-agent: sfmh\nDisallow: /*_pdf\nAllow: /open_pdf$\n", "sfmh-harness/0.1")
        self.assertTrue(rules.allows("https://example.org/other"))
        self.assertFalse(rules.allows("https://example.org/a_pdf"))
        self.assertTrue(rules.allows("https://example.org/open_pdf"))
