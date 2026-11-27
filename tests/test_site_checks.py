import copy
import unittest

from harness import util
from harness.config import load_config
from harness.site.checks import (check_colors, check_external_resources, check_sizes,
                                 check_warning_colors, contrast_ratio)
from harness.site.models import BuildError


class SiteCheckTests(unittest.TestCase):
    def test_external_resource_tags_attributes_and_encodings(self):
        examples = [
            '<img src="https://assets.invalid/x">', '<script src="http://assets.invalid/x"></script>',
            '<link rel="stylesheet" href="//assets.invalid/x">', '<link rel="icon" href="//assets.invalid/x">',
            '<link rel="preload" href="https://assets.invalid/x">', '<source src="//assets.invalid/x">',
            '<video poster="//assets.invalid/x"></video>', '<audio src="//assets.invalid/x"></audio>',
            '<iframe src="//assets.invalid/x"></iframe>', '<object data="//assets.invalid/x"></object>',
            '<embed src="//assets.invalid/x">', '<img srcset="x.png 1x,//assets.invalid/x 2x">',
            '<source srcset="local.png,https://assets.invalid/x">',
            '<svg><image href="//assets.invalid/x"/></svg>', '<svg><use xlink:href="//assets.invalid/x"/></svg>',
            '<img src="https&#58;//assets.invalid/x">', '<img src="HTTPS://assets.invalid/x">',
            '<img src="  //assets.invalid/x">', '<img src="https:\\assets.invalid/x">',
            '<div style="background:url(//assets.invalid/x)"></div>',
            '<style>@font-face {src:url("https://assets.invalid/x")}</style>',
            '<iframe srcdoc="&lt;img src=&quot;//assets.invalid/x&quot;&gt;"></iframe>',
            '<script>fetch("https://assets.invalid/x")</script>',
        ]
        for text in examples:
            with self.subTest(text=text), self.assertRaises(BuildError):
                check_external_resources(text)

    def test_external_css_imports_fonts_image_sets_and_escapes(self):
        for css in (
            '@import "https://assets.invalid/x";', '@import url(//assets.invalid/x);',
            '.x {background: url("https://assets.invalid/x")}',
            '@font-face {src: url(//assets.invalid/font.woff2)}',
            '.x {background: image-set("https://assets.invalid/x" 1x)}',
            r'.x {background: u\72l(\68ttps://assets.invalid/x)}',
            '.x {background: url(/**/https://assets.invalid/x)}',
        ):
            with self.subTest(css=css), self.assertRaises(BuildError):
                check_external_resources(css, ".css")

    def test_external_javascript_literals_and_imports(self):
        for js in ('fetch("https://assets.invalid/x")', 'import "//assets.invalid/x"',
                   'new Worker(`http://assets.invalid/x`)',
                   r'fetch("\u0068ttps:\/\/assets.invalid/x")'):
            with self.subTest(js=js), self.assertRaises(BuildError):
                check_external_resources(js, ".js")

    def test_local_resources_and_source_hyperlinks(self):
        for html in ('<a href="https://sources.invalid/study">出典</a>',
                     '<img src="../assets/p.png" srcset="../p.png 1x, ../p2.png 2x">',
                     '<svg xmlns="http://www.w3.org/2000/svg"><use href="#x"/></svg>'):
            check_external_resources(html)
        check_external_resources('.x {background:url(../assets/p.png)}', ".css")
        check_external_resources('fetch(new URL(path, root))', ".js")

    def test_wcag_formula_and_configurable_thresholds(self):
        self.assertAlmostEqual(contrast_ratio("#000000", "#FFFFFF"), 21)
        config = load_config(util.ROOT / "config/sfmh.toml")
        ratios = check_colors(config["colors"])
        self.assertGreater(ratios["text/background"], 4.5)
        for key in ("background", "surface", "soft_surface"):
            colors = dict(config["colors"], **{key: config["colors"]["text"]})
            with self.subTest(key=key), self.assertRaises(BuildError):
                check_colors(colors)
        with self.assertRaises(BuildError):
            check_colors(dict(config["colors"], primary="#FAFCFC"))
        with self.assertRaises(BuildError):
            check_colors(dict(config["colors"], warning="red; color: black"))

    def test_warning_color_allowlist_nested_rules_and_aliases(self):
        check_warning_colors('.warning {color:var(--color-warning)} @media (min-width:600px) {.harm {border-color:var(--color-warning)}}')
        for css in ('.decoration {color:var(--color-warning)}',
                    '.warning, .navigation {color:var(--color-warning)}',
                    '@media (min-width:600px) {.decoration {color:var(--color-warning)}}',
                    ':root {--accent:var(--color-warning)}',
                    '.warning .navigation {color:var(--color-warning)}',
                    ':not(.warning) {color:var(--color-warning)}'):
            with self.subTest(css=css), self.assertRaises(BuildError):
                check_warning_colors(css)

    def test_decimal_size_boundaries_and_warning_severity(self):
        config = load_config(util.ROOT / "config/sfmh.toml")
        files = {"a/x/index.html": b"x" * 200_000, "search/x.json": b"x" * 200_000,
                 "index.html": b"x" * 257_000, "assets/sfmh.css": b"x" * 43_000}
        warnings, errors, sizes = check_sizes(files, config, ["a/x/index.html"])
        self.assertEqual(warnings, [])
        self.assertEqual(errors, [])
        self.assertEqual(sizes["home_initial_bytes"], 300_000)
        for path in files:
            files[path] += b"x"
        warnings, errors, sizes = check_sizes(files, config, ["a/x/index.html"])
        self.assertEqual(len(warnings), 2)
        self.assertEqual(len(errors), 1)
        config["sizes"]["site_mb"] = 0
        self.assertEqual(len(check_sizes(files, config)[0]), 3)
