import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import asdict, replace
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urljoin, urlsplit

from harness import util
from harness.config import load_config
from harness.site.builder import build, main
from harness.site.layout import Layout, prefix_for
from harness.site.models import BuildError, RenderedArticle
from harness.site.search_index import term_keys


def article(n=0, **changes):
    value = RenderedArticle(
        slug=f"sample-{n:04d}", title=f"合成の記事 {n}", article_type="disease",
        pages={"index.html": '<h1>合成の記事</h1><p>本文</p><a href="sources/">出典</a>',
               "sources/index.html": '<h1>出典</h1><a href="../">記事トップ</a>'},
        index_entries=[{"term": "パーキンソン病", "kind": "canonical"},
                       {"term": "ＰＤ", "kind": "abbr"}],
        updated="2026-01-01", input_hash=f"input-{n}")
    return replace(value, **changes)


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name in {"href", "src", "action"} and value:
                self.urls.append(value)


class SiteBuilderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.out = self.root / "public"
        self.manifest = self.root / "private" / "manifest.json"
        self.config = load_config(util.ROOT / "config" / "sfmh.toml")
        self.config["site"]["base_path"] = "/nested/project/"

    def build(self, articles=None, **kwargs):
        return build(self.out, [article()] if articles is None else articles,
                     self.config, self.manifest, **kwargs)

    def snapshot(self):
        return {p.relative_to(self.out).as_posix(): p.read_bytes()
                for p in self.out.rglob("*") if p.is_file()}

    def test_layout_outputs_and_all_internal_links_resolve_under_base_path(self):
        report = self.build()
        self.assertTrue(report.ok)
        for path in ("index.html", "about/index.html", "404.html", "search/index.html",
                     "a/sample-0000/index.html", "a/sample-0000/sources/index.html",
                     "assets/sfmh.css", "assets/search.js", ".nojekyll", "robots.txt"):
            self.assertTrue((self.out / path).is_file(), path)
        for path in self.out.rglob("*.html"):
            parser = Links()
            text = path.read_text(encoding="utf-8")
            self.assertIn('<main class="text-column"', text)
            self.assertIn('<details class="mobile-menu">', text)
            parser.feed(text)
            relative = path.relative_to(self.out).as_posix()
            # Exercise 404 when served at an arbitrary missing path/depth.
            location = "absent/deep/page/" if relative == "404.html" else relative
            page_url = "https://site.invalid/nested/project/" + location
            for url in parser.urls:
                if url.startswith("#"):
                    continue
                resolved = urlsplit(urljoin(page_url, url))
                self.assertEqual(resolved.netloc, "site.invalid")
                self.assertTrue(resolved.path.startswith("/nested/project/"), (relative, url))
                route = unquote(resolved.path.removeprefix("/nested/project/"))
                target = self.out / route
                if resolved.path.endswith("/"):
                    target /= "index.html"
                self.assertTrue(target.is_file(), (relative, url, target))
                if relative != "404.html":
                    self.assertFalse(url.startswith("/"), (relative, url))

    def test_about_opens_with_public_information_note(self):
        # TAKEDOWN-MIN (Ren 2026-12-01): the wording is fixed by the order.
        self.assertTrue(self.build().ok)
        text = (self.out / "about/index.html").read_text(encoding="utf-8")
        note = ("このサイトは、公開情報から分かることだけを集めて作っています。"
                "診療ガイドライン・論文・公的機関の公開資料など、公開された資料から分かる範囲で、"
                "出典を示して整理しています。")
        self.assertIn(note, text)
        self.assertLess(text.index("<h1>このサイトについて</h1>"), text.index(note))
        self.assertLess(text.index(note), text.index("<h2>"))
        for path in self.out.rglob("*.html"):
            page = path.read_text(encoding="utf-8")
            for word in ("取り下げ", "takedown"):
                self.assertNotIn(word, page, path)

    def test_identical_input_preserves_bytes_mtime_and_manifest(self):
        self.build()
        before = self.snapshot()
        times = {p: (self.out / p).stat().st_mtime_ns for p in before}
        manifest_bytes = self.manifest.read_bytes()
        result = self.build(now="2099-01-01")
        self.assertEqual(result.written, [])
        self.assertEqual(result.deleted, [])
        self.assertEqual(before, self.snapshot())
        self.assertEqual(manifest_bytes, self.manifest.read_bytes())
        self.assertEqual(times, {p: (self.out / p).stat().st_mtime_ns for p in before})

    def test_article_order_does_not_change_bytes(self):
        self.build([article(1), article(2)])
        before = self.snapshot()
        result = self.build([article(2), article(1)], full=True)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(result.written_count, 0)

    def test_input_hash_cache_full_and_template_change(self):
        self.build()
        original = Layout.render
        calls = []
        def tracked(layout, path, *args, **kwargs):
            calls.append(path)
            return original(layout, path, *args, **kwargs)
        with patch.object(Layout, "render", tracked):
            self.build()
            self.assertNotIn("a/sample-0000/index.html", calls)
            calls.clear()
            self.build(full=True)
            self.assertIn("a/sample-0000/index.html", calls)
            calls.clear()
            with patch("harness.site.builder.util.sha256_json", wraps=util.sha256_json) as hashed:
                # Simulate a changed template signature without modifying source.
                def signature(value):
                    result = util.sha256_text(util.canonical_json(value))
                    return result + "changed" if "base.html" in value else result
                hashed.side_effect = signature
                self.build()
            self.assertIn("a/sample-0000/index.html", calls)

    def test_missing_and_tampered_outputs_are_restored(self):
        self.build()
        expected = self.snapshot()
        (self.out / "a/sample-0000/index.html").write_text("bad", encoding="utf-8")
        (self.out / "assets/sfmh.css").unlink()
        result = self.build()
        self.assertEqual(expected, self.snapshot())
        self.assertEqual(result.written_count, 2)

    def test_removed_articles_modules_and_shards_deleted_only_when_owned(self):
        self.build([article(), article(1)])
        extra = self.out / "keep.txt"
        extra.write_text("unmanaged", encoding="utf-8")
        result = self.build([article(pages={"index.html": "<h1>残る</h1>"})])
        self.assertIn("a/sample-0001/index.html", result.deleted)
        self.assertIn("a/sample-0000/sources/index.html", result.deleted)
        self.assertTrue(extra.is_file())
        self.assertFalse((self.out / "a/sample-0001/index.html").exists())

    def test_oversized_article_does_not_block_other_articles_or_enter_index(self):
        self.build([article(1)])
        bad = article(1, pages={"index.html": "<p>" + "x" * 200_000 + "</p>"})
        result = self.build([article(), bad])
        self.assertFalse(result.ok)
        self.assertEqual(len(result.errors), 1)
        self.assertTrue((self.out / "a/sample-0000/index.html").is_file())
        self.assertFalse((self.out / "a/sample-0001/index.html").exists())
        for path in self.out.glob("search/**/*.json"):
            self.assertNotIn("sample-0001", path.read_text(encoding="utf-8"))

    def test_external_resources_abort_before_writes(self):
        self.build()
        before = self.snapshot()
        for body in ('<img src="https://assets.invalid/p.png">',
                     '<script src="//assets.invalid/s.js"></script>',
                     '<p style="background:url(http://assets.invalid/x)">x</p>',
                     '<style>@import "https://assets.invalid/x.css";</style>',
                     '<img srcset="local.png 1x, https://assets.invalid/x.png 2x">'):
            with self.subTest(body=body), self.assertRaises(BuildError):
                self.build([article(pages={"index.html": body}, input_hash="changed")])
            self.assertEqual(before, self.snapshot())

    def test_external_source_hyperlink_is_allowed(self):
        self.assertTrue(self.build([article(pages={"index.html": '<a href="https://sources.invalid/study">出典</a>'})]).ok)

    def test_inline_warning_styles_obey_component_allowlist(self):
        for body in ('<style>.decoration {color:var(--color-warning)}</style>',
                     '<p class="decoration" style="color:var(--color-warning)">x</p>'):
            with self.subTest(body=body), self.assertRaises(BuildError):
                self.build([article(pages={"index.html": body})])
        self.assertTrue(self.build([article(pages={"index.html": '<p class="warning" style="color:var(--color-warning)">注意</p>'})]).ok)

    def test_output_symlink_cannot_write_outside_site(self):
        self.out.mkdir()
        external = self.root / "outside"
        external.mkdir()
        try:
            (self.out / "a").symlink_to(external, target_is_directory=True)
        except OSError:
            self.skipTest("creating symlinks is unavailable in this Windows session")
        with self.assertRaises(BuildError):
            self.build()
        self.assertEqual(list(external.iterdir()), [])

    def test_noindex_switch_controls_every_page_and_robots(self):
        self.build()
        for page in self.out.rglob("*.html"):
            self.assertEqual(page.read_text(encoding="utf-8").count('<meta name="robots" content="noindex">'), 1)
        self.assertIn("Disallow: /nested/project/", (self.out / "robots.txt").read_text())
        self.config["site"]["noindex"] = False
        self.build()
        for page in self.out.rglob("*.html"):
            self.assertNotIn('name="robots"', page.read_text(encoding="utf-8"))
        self.assertIn("Allow: /", (self.out / "robots.txt").read_text())

    def test_color_configuration_failure_does_not_create_site(self):
        self.config["colors"]["text"] = "#FAFCFC"
        with self.assertRaises(BuildError):
            self.build()
        self.assertFalse(self.out.exists())

    def test_titles_and_metadata_are_autoescaped_but_fragments_are_html(self):
        self.build([article(title='<img src="local.png">', pages={"index.html": '<h1>本文</h1>'})])
        text = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertIn("&lt;img", text)
        self.assertNotIn('<img src="local.png">', text)
        self.assertIn("<h1>本文</h1>", (self.out / "a/sample-0000/index.html").read_text(encoding="utf-8"))

    def test_private_internal_identifier_rejected(self):
        private = "job_" + "0" * 16
        with self.assertRaises(BuildError):
            self.build([article(pages={"index.html": f"<p>{private}</p>"})])

    def test_unsafe_paths_duplicates_and_public_manifest_rejected(self):
        for invalid in (article(slug="../escape"), article(article_type="../x"),
                        article(pages={"../index.html": "x"})):
            with self.subTest(invalid=invalid.slug), self.assertRaises(BuildError):
                self.build([invalid])
        with self.assertRaises(BuildError):
            self.build([article(), article()])
        with self.assertRaises(BuildError):
            build(self.out, [], self.config, self.out / "manifest.json")
        for path in ("../x", "a\\b", "/absolute", "C:/absolute", "a//b"):
            with self.subTest(path=path), self.assertRaises(BuildError):
                prefix_for(path)

    def test_poisoned_manifest_cannot_delete_outside_output(self):
        self.build()
        manifest = util.read_json(self.manifest)
        manifest["files"]["../private.txt"] = {"output_hash": "fake"}
        util.atomic_write_json(self.manifest, manifest)
        with self.assertRaises(BuildError):
            self.build([])

    def test_home_is_bounded_and_listing_pages_are_bounded(self):
        self.config["site"]["recent_count"] = 3
        self.config["site"]["list_page_size"] = 4
        self.build([article(n) for n in range(11)])
        home = (self.out / "index.html").read_text(encoding="utf-8")
        self.assertEqual(home.count('class="work-row"'), 3)
        self.assertGreater(len(list(self.out.glob("list/*/index.html"))), 1)
        self.assertEqual(sum(p.read_text(encoding="utf-8").count('class="work-row"')
                             for p in self.out.glob("list/*/index.html")), 11)
        for path in self.out.glob("list/*/index.html"):
            self.assertLessEqual(path.read_text(encoding="utf-8").count('class="work-row"'), 4)

    def test_incremental_changed_file_count_independent_of_article_count(self):
        changes = []
        for count in (10, 200):
            items = [article(n) for n in range(count)]
            self.build(items)
            items[0] = article(title="改訂された記事", input_hash="edited")
            result = self.build(items)
            changes.append(result.written_count + result.deleted_count)
            for path in result.written:
                self.assertTrue(path.startswith(("a/sample-0000/", "search/", "list/")) or path == "index.html", path)
        self.assertLessEqual(changes[1], changes[0])
        self.assertLess(changes[1], 50)

    def test_new_article_shards_only_depend_on_its_terms(self):
        items = [article(n) for n in range(21)]
        self.build(items)
        new = article(9999, title="新規", index_entries=[{"term": "独自語", "kind": "alias"}])
        result = self.build(items + [new])
        allowed = term_keys(util.normalize_for_search(new.title)) | term_keys("独自語") | {"t-disease"}
        for path in result.written:
            if path.startswith("search/"):
                self.assertIn(path.split("/")[1], allowed)
        self.assertLessEqual(sum(p.startswith("search/") for p in result.written), len(allowed))

    def test_cli_reads_json_and_reports_counts(self):
        source = self.root / "json-input"
        source.mkdir()
        util.atomic_write_json(source / "article.json", asdict(article()))
        output = io.StringIO()
        with redirect_stdout(output):
            status = main(["--out", str(self.out), "--manifest", str(self.manifest),
                           "--from-json", str(source), "--full"])
        self.assertEqual(status, 0)
        result = json.loads(output.getvalue())
        self.assertTrue(result["ok"])
        self.assertEqual(result["written_count"], len(result["written"]))
