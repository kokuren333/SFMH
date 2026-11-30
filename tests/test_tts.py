"""Read-aloud on the article top (JOB_ORCH_TTS, harness_contracts/TTS_STATE.md).

The module (templates/site/static/tts.js, tts.css) is SFSH's file, byte for byte. SFMH adapts it
only through the host's data attributes (render.TTS_*) and the --tts-* CSS properties.
"""

import hashlib
import re
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

from harness import util
from harness.config import load_config
from harness.site.builder import build
from harness.site.checks import check_external_resources, check_warning_colors
from harness.write import render as R
from harness.write import render_article
from tests.fixtures_write import world as W

STATIC = util.ROOT / "templates" / "site" / "static"
# SFSH's published module (sfsh/publish/assets/client/tts.js, built from site/src/client/tts.ts)
# and stylesheet (sfsh/site/src/client/tts.css). Change both harnesses together.
TTS_JS_SHA256 = "57145582d0591f780a154d3132c1475650d57fc696e9feabefb70608f5bbaa89"
TTS_CSS_SHA256 = "20701c8a85d8c03c719f3e4d5ae007deec52d4f4d7b12c0f82b0a2f1761388af"
SFSH = util.ROOT.parent / "sfsh"
SFSH_FILES = {"tts.js": SFSH / "publish" / "assets" / "client" / "tts.js",
              "tts.css": SFSH / "site" / "src" / "client" / "tts.css"}
NO_FIGURES = mock.patch.object(R, "FIGURES_MODULE", "harness._no_such_figures_module")
TTS_MARKERS = ("tts.js", "tts.css", "tts-host", "data-tts-")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Hosts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hosts, self.scripts, self.styles = [], [], []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "tts-host" in (attrs.get("class") or "").split():
            self.hosts.append(attrs)
        if tag == "script" and (attrs.get("src") or "").endswith("tts.js"):
            self.scripts.append(attrs)
        if tag == "link" and (attrs.get("href") or "").endswith("tts.css"):
            self.styles.append(attrs)


def hosts(page: str) -> Hosts:
    parser = Hosts()
    parser.feed(page)
    return parser


def strip_tts(page: str) -> str:
    """The page without the read-aloud additions (the host, its stylesheet and script)."""
    return re.sub(r'<link rel="stylesheet" href="[^"]*tts\.css">\n|<div class="tts-host"[^>]*></div>\n|'
                  r'<script type="module" src="[^"]*tts\.js"></script>\n', "", page)


class BundledModuleTests(unittest.TestCase):
    def test_bundled_files_are_the_pinned_sfsh_files(self):
        self.assertEqual(sha256(STATIC / "tts.js"), TTS_JS_SHA256)
        self.assertEqual(sha256(STATIC / "tts.css"), TTS_CSS_SHA256)

    def test_bundled_files_match_sfsh_when_present(self):
        for name, source in SFSH_FILES.items():
            with self.subTest(name=name):
                if not source.is_file():
                    self.skipTest(f"SFSH checkout not found: {source}")
                self.assertEqual((STATIC / name).read_bytes(), source.read_bytes(),
                                 "SFSH changed the module: copy it and update the pinned sha256")

    def test_bundled_files_pass_the_site_resource_checks(self):
        check_external_resources((STATIC / "tts.js").read_text(encoding="utf-8"), ".js", "tts.js")
        css = (STATIC / "tts.css").read_text(encoding="utf-8")
        check_external_resources(css, ".css", "tts.css")
        check_warning_colors(css)  # the highlight must not borrow the warning red


class ArticleTopHostTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    @NO_FIGURES
    def rendered(self):
        w = W.cq_world(self.tmp / "w")
        art, body = W.build_article(w, W.cq_body(w), type_id="cq", slug=W.CQ_SLUG,
                                    title="薬剤X は脳卒中を減らすか", subject="htn", s5=W.cq_s5())
        return render_article(art, body, w.view(), W.config(), type_def=W.type_def("cq"))

    def test_only_the_article_top_gets_the_host_and_module(self):
        rendered = self.rendered()
        self.assertGreater(len(rendered.pages), 1)
        top = hosts(rendered.pages["index.html"])
        self.assertEqual(len(top.hosts), 1)
        self.assertEqual(len(top.scripts), 1)
        self.assertEqual(len(top.styles), 1)
        self.assertEqual(top.scripts[0], {"type": "module", "src": "../../assets/tts.js"})
        self.assertEqual(top.styles[0]["href"], "../../assets/tts.css")
        host = top.hosts[0]
        self.assertEqual((host["data-tts-root"], host["data-tts-blocks"], host["data-tts-exclude"]),
                         (R.TTS_ROOT, R.TTS_BLOCKS, R.TTS_EXCLUDE))
        for name, page in rendered.pages.items():
            if name != "index.html":
                with self.subTest(page=name):
                    for marker in TTS_MARKERS:
                        self.assertNotIn(marker, page)

    def test_host_is_empty_and_sits_between_the_header_and_the_conclusion(self):
        page = self.rendered().pages["index.html"]
        self.assertRegex(page, r'<div class="tts-host"[^>]*></div>')
        meta, host, conclusion = (page.index(s) for s in ('data-meta="header"', 'class="tts-host"',
                                                          'id="conclusion"'))
        self.assertLess(meta, host)
        self.assertLess(host, conclusion)
        # Nothing visible is added: only the host, its stylesheet and script differ.
        self.assertNotIn("tts", strip_tts(page))

    def test_read_and_excluded_selectors(self):
        roots = [s.strip() for s in R.TTS_ROOT.split(",")]
        self.assertEqual(roots, ["#main > h1", "#conclusion", ".synopsis-chapter"])
        exclude = {s.strip() for s in R.TTS_EXCLUDE.split(",")}
        # Citation marks, chapter citations, jurisdiction tags, tables and figures.
        self.assertTrue({".cite", ".section-cites", ".claim-tags", ".table-frame", ".fig"} <= exclude)
        blocks = R.TTS_BLOCKS
        # Key-number boxes: only their caveat lines, never the repeated value or label.
        self.assertIn(".misread-flag", blocks)
        self.assertIn(".key-number__absolute", blocks)
        self.assertNotRegex(blocks, r"(?:^|,)\s*d[td]\s*(?:,|$)")
        page = self.rendered().pages["index.html"]
        # Back matter and records stay outside every root (not inside #conclusion or a chapter).
        for anchor in ('id="glossary"', 'id="sources"', 'id="disclosure"', 'data-toc="chapters"'):
            if anchor in page:
                with self.subTest(anchor=anchor):
                    before = page[:page.rindex("<", 0, page.index(anchor))]
                    self.assertEqual(before.count("<section"), before.count("</section>"))
        # Harm caveats are chapter prose (M-8): read, not excluded.
        for marker in ("harm-insufficient", "data-caveat"):
            self.assertNotIn(marker, R.TTS_EXCLUDE)


class BuildTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    @NO_FIGURES
    def test_build_ships_the_module_and_only_article_tops_load_it(self):
        w = W.cq_world(self.tmp / "w")
        art, body = W.build_article(w, W.cq_body(w), type_id="cq", slug=W.CQ_SLUG,
                                    title="薬剤X は脳卒中を減らすか", subject="htn", s5=W.cq_s5())
        rendered = render_article(art, body, w.view(), W.config(), type_def=W.type_def("cq"))
        config = load_config(util.ROOT / "config" / "sfmh.toml")
        out = self.tmp / "public"
        report = build(out, [rendered], config, self.tmp / "private" / "manifest.json")
        self.assertTrue(report.ok, report.errors)  # includes the external-resource checks
        for name in ("tts.js", "tts.css"):
            self.assertEqual((out / "assets" / name).read_bytes(), (STATIC / name).read_bytes())
        top = f"a/{W.CQ_SLUG}/index.html"
        pages = {p.relative_to(out).as_posix(): p.read_text(encoding="utf-8") for p in out.rglob("*.html")}
        self.assertIn("about/index.html", pages)
        self.assertIn("search/index.html", pages)
        self.assertGreater(len([p for p in pages if p.startswith(f"a/{W.CQ_SLUG}/") and p != top]), 0)
        for path, text in pages.items():
            with self.subTest(path=path):
                found = hosts(text)
                if path == top:
                    self.assertEqual((len(found.hosts), len(found.scripts), len(found.styles)), (1, 1, 1))
                    self.assertTrue((out / "a" / W.CQ_SLUG / found.scripts[0]["src"]).resolve().is_file())
                    self.assertTrue((out / "a" / W.CQ_SLUG / found.styles[0]["href"]).resolve().is_file())
                else:
                    for marker in TTS_MARKERS:
                        self.assertNotIn(marker, text)
        # The home page's initial load (index.html + sfmh.css) does not grow with the module.
        self.assertNotIn(".tts-host:empty", (out / "assets" / "sfmh.css").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
