"""Circuit White skin in the regular build (DESIGN_SPEC §1, §2, §6; REQUIREMENTS §13).

The build reads templates/site/static/skin/ (harness/site/skin.py), synced from design/ by
tools/sync_design_skin.py. These tests pin: the copy equals the design workshop, the published
stylesheet carries every token and both layers, the asset ledger (sha256, routes, budget), the
warning-color allowlist, no external resources, no color in the pixel layer, the favicon link,
and the boundary of the binary-output exception (only ledger assets with the ledger's bytes).
"""
import importlib.util
import json
import re
import shutil
import struct
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from harness import util
from harness.config import load_config
from harness.site import skin
from harness.site.builder import build
from harness.site.checks import (check_css_resources, check_warning_colors, contrast_ratio,
                                 WARNING_CLASSES)
from harness.site.models import BuildError, RenderedArticle

DESIGN = util.ROOT / "design"
SKIN = skin.SKIN_DIR
TEMPLATE_CSS = util.ROOT / "templates" / "site" / "static" / "sfmh.css"


def _load_sync_tool():
    spec = importlib.util.spec_from_file_location("sync_design_skin", util.ROOT / "tools" / "sync_design_skin.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _strip_comments(css):
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def _article():
    return RenderedArticle(
        slug="sample-0000", title="合成の記事", article_type="disease",
        pages={"index.html": '<h1>合成の記事</h1><p>本文</p><a href="sources/">出典</a>',
               "sources/index.html": '<h1>出典</h1><a href="../">記事トップ</a>'},
        index_entries=[{"term": "パーキンソン病", "kind": "canonical"}],
        updated="2026-01-01", input_hash="input-0")


class _SiteCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.config = load_config(util.ROOT / "config" / "sfmh.toml")
        cls.config["site"]["base_path"] = "/sfmh-site/"
        cls.out = cls.root / "public"
        cls.report = build(cls.out, [_article()], cls.config, cls.root / "private" / "manifest.json")
        cls.css = (cls.out / "assets" / "sfmh.css").read_text(encoding="utf-8")
        cls.tokens = json.loads((SKIN / "tokens.json").read_text(encoding="utf-8"))
        cls.ledger = json.loads((SKIN / "pixel" / "manifest.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()


class SkinSourceTests(unittest.TestCase):
    def test_build_copy_equals_the_design_workshop(self):
        # A redrawn PNG or a token edit in design/ must be synced (tools/sync_design_skin.py).
        planned = _load_sync_tool().plan()
        actual = {p.relative_to(SKIN).as_posix(): p.read_bytes() for p in SKIN.rglob("*") if p.is_file()}
        self.assertEqual(sorted(planned), sorted(actual))
        for path, data in planned.items():
            self.assertEqual(data, actual[path], path)

    def test_generated_root_equals_design_tokens_css(self):
        tokens_css = (DESIGN / "tokens" / "tokens.css").read_text(encoding="utf-8")
        expected = re.search(r":root\s*\{[^{}]*\}", tokens_css).group(0)
        self.assertEqual(skin.root_block(skin.load_tokens()), expected)

    def test_config_colors_are_the_circuit_white_tokens_and_pass_check_colors(self):
        config = load_config(util.ROOT / "config" / "sfmh.toml")
        tokens = skin.load_tokens()["tokens"]
        for key, name in skin.CONFIG_TOKENS.items():
            self.assertEqual(config["colors"][key].upper(), tokens[name]["value"].upper(), key)

    def test_contrast_pairs_meet_text_and_ui_thresholds(self):
        data = skin.load_tokens()
        self.assertEqual(data["thresholds"]["text"], 4.5)
        self.assertEqual(data["thresholds"]["ui"], 3.0)
        kinds = set()
        for pair in data["pairs"]:
            need = data["thresholds"][pair["kind"]]
            if need is None:
                continue
            kinds.add(pair["kind"])
            ratio = contrast_ratio(data["tokens"][pair["fg"]]["value"], data["tokens"][pair["bg"]]["value"])
            self.assertGreaterEqual(ratio, need, pair)
        self.assertEqual(kinds, {"text", "ui"})

    def test_read_aloud_highlight_override_is_measured(self):
        skin_css = (SKIN / "skin.css").read_text(encoding="utf-8")
        self.assertRegex(_strip_comments(skin_css), r":root\s*\{\s*--tts-highlight-bg:\s*var\(--color-accent-soft\);\s*\}")
        measured = {p["fg"] for p in skin.load_tokens()["pairs"] if p["bg"] == "--color-accent-soft" and p["kind"] == "text"}
        self.assertLessEqual({"--color-text", "--color-sub", "--color-accent", "--color-accent-hover",
                              "--color-link-visited", "--color-warning"}, measured)

    def test_warning_tokens_are_fixed_and_the_whitelist_matches_the_gate(self):
        data = skin.load_tokens()
        self.assertEqual(data["warning"]["fixed"], {"--color-warning": "#C62828",
                                                    "--color-warning-surface": "#FDECEC",
                                                    "--color-warning-text": "#C62828"})
        self.assertEqual(set(data["warning"]["whitelist_classes"]), set(WARNING_CLASSES))

    def test_pixel_layer_has_no_color_and_only_local_ledger_urls(self):
        pixel = _strip_comments((SKIN / "pixel.css").read_text(encoding="utf-8"))
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?|color-mix)\(", pixel))
        self.assertIsNone(re.search(r"var\(\s*--(?:color|badge)-", pixel))
        self.assertIsNone(re.search(r"(?<![\w-])(?:color|border-color|outline-color|fill|stroke)\s*:", pixel))
        urls = re.findall(r"url\(\s*([^)]*?)\s*\)", pixel)
        self.assertTrue(urls)
        ledger = json.loads((SKIN / "pixel" / "manifest.json").read_text(encoding="utf-8"))["assets"]
        for url in urls:
            match = re.fullmatch(r"""(["']?)pixel/([a-z0-9-]+\.png)\1""", url)
            self.assertIsNotNone(match, url)
            self.assertIn(match.group(2), ledger)

    def test_skin_layer_uses_tokens_only(self):
        skin_css = _strip_comments((SKIN / "skin.css").read_text(encoding="utf-8"))
        self.assertIsNone(re.search(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|hsla?)\(|url\(", skin_css))

    def test_scaled_pixel_rules_are_pixelated_and_integer_multiples(self):
        # Static half of check (c); the rendered half runs over the stage (computed background-size).
        pixel = _strip_comments((SKIN / "pixel.css").read_text(encoding="utf-8"))
        ledger = json.loads((SKIN / "pixel" / "manifest.json").read_text(encoding="utf-8"))["assets"]
        layers = pixel + _strip_comments((SKIN / "skin.css").read_text(encoding="utf-8"))
        pixelated = {s.strip() for sel, block in re.findall(r"([^{}]+)\{([^{}]*)\}", layers)
                     if "image-rendering: pixelated" in block for s in sel.split(",")}
        checked = 0
        for selector, block in re.findall(r"([^{}]+)\{([^{}]*)\}", pixel):
            if selector.strip() == ":root":
                continue
            if "background-size" in block or "background:" in block and "url(" in block:
                for item in selector.split(","):
                    self.assertIn(item.strip(), pixelated)
            names = re.findall(r"pixel/([a-z0-9-]+\.png)", block)
            size = re.search(r"(?:background-size:\s*|/\s*)(\d+)px (\d+)px", block)
            if len(set(names)) == 1 and size:
                entry = ledger[names[0]]
                w, h = int(size.group(1)), int(size.group(2))
                k = w // entry["width"]
                self.assertTrue(k >= 1 and w == k * entry["width"] and h == k * entry["height"]
                                and k in entry["display_scales"], (selector.strip(), w, h))
                checked += 1
        self.assertGreater(checked, 3)

    def test_pixel_art_never_targets_body_figure_or_read_aloud_regions(self):
        forbidden = re.compile(
            r"\.(?:synopsis-chapter|chapter|module-page|prose|claim|claim-tags|item-list|harm|harm-insufficient|"
            r"caveat-disagree|number-record|fig|fig-svg|table-frame|data-table|key-numbers|key-number|fig-alt|"
            r"fig-note|dx-items|tts-host|tts-current|tts-[\w-]+)(?![\w-])|"
            r"(?<![\w.-])(?:figure|svg|table|canvas|q|blockquote)(?![\w-])|\[data-block|glossary-item")
        pixel = _strip_comments((SKIN / "pixel.css").read_text(encoding="utf-8"))
        for selector, _ in re.findall(r"([^{}]+)\{([^{}]*)\}", pixel):
            for item in selector.split(","):
                item = re.sub(r'\[[^\]]*"[^"]*"\]', "[attr]", item)  # attribute values are not elements
                self.assertIsNone(forbidden.search(item), item.strip())

    def test_ledger_files_hashes_sizes_and_budget(self):
        ledger = json.loads((SKIN / "pixel" / "manifest.json").read_text(encoding="utf-8"))
        total = 0
        for name, entry in ledger["assets"].items():
            data = (SKIN / "pixel" / name).read_bytes()
            self.assertEqual(util.sha256_bytes(data), entry["sha256"], name)
            self.assertEqual(len(data), entry["bytes"], name)
            self.assertEqual(entry["out"], skin.expected_route(name))
            if name.endswith(".png"):
                self.assertEqual(struct.unpack(">II", data[16:24]), (entry["width"], entry["height"]), name)
            total += len(data)
        self.assertEqual(total, ledger["total_bytes"])
        self.assertLessEqual(total, 300_000)
        files = {p.name for p in (SKIN / "pixel").iterdir()} - {"manifest.json"}
        self.assertEqual(files, set(ledger["assets"]))
        # The red PNGs stay out: the warning boxes sit inside chapters (body), R-13-4.
        self.assertFalse([n for n in ledger["assets"] if n.startswith("badge-warning-")])


class PublishedSkinTests(_SiteCase):
    def test_build_ok_and_css_is_template_plus_tokens_root_plus_layers(self):
        self.assertTrue(self.report.ok)
        template = TEMPLATE_CSS.read_text(encoding="utf-8")
        for key in ("background", "surface", "text", "primary", "soft_surface", "warning"):
            template = template.replace("{{ colors." + key + " }}", self.config["colors"][key])
        root = re.search(r"(?m)^:root\s*\{[^{}]*\}", template)
        expected = (template[:root.start()] + skin.root_block(self.tokens) + template[root.end():]).rstrip()
        for layer in ("skin.css", "pixel.css"):
            expected += f"\n\n/* ===== {layer} ===== */\n" + (SKIN / layer).read_text(encoding="utf-8").strip()
        self.assertEqual(self.css, expected + "\n")

    def test_every_token_value_is_published(self):
        first_root = re.search(r":root\s*\{([^{}]*)\}", self.css).group(1)
        for name, token in self.tokens["tokens"].items():
            self.assertIn(f"  {name}: {token['value']};", first_root, name)
        for group in ("aliases", "passthrough"):
            for name, value in self.tokens[group].items():
                self.assertIn(f"  {name}: {value};", first_root, name)

    def test_warning_color_allowlist_and_no_raw_red_outside_root(self):
        check_warning_colors(self.css)
        body = _strip_comments(self.css)
        first_root = re.search(r":root\s*\{[^{}]*\}", body)
        rest = body[:first_root.start()] + body[first_root.end():]
        self.assertIsNone(re.search(r"#(?:C62828|FDECEC)\b", rest, re.I))
        with self.assertRaises(BuildError):
            check_warning_colors(self.css + "\n.chip { color: var(--color-warning); }\n")

    def test_no_external_resources_and_urls_only_name_ledger_assets(self):
        check_css_resources(self.css, "published sfmh.css")
        urls = re.findall(r"url\(\s*([^)]*?)\s*\)", _strip_comments(self.css))
        for url in urls:
            name = re.fullmatch(r"""(["']?)pixel/([a-z0-9-]+\.png)\1""", url)
            self.assertIsNotNone(name, url)
            self.assertTrue((self.out / "assets" / "pixel" / name.group(2)).is_file(), url)

    def test_assets_are_published_with_ledger_bytes(self):
        for name, entry in self.ledger["assets"].items():
            data = (self.out / entry["out"]).read_bytes()
            self.assertEqual(util.sha256_bytes(data), entry["sha256"], name)
        published = {p.name for p in (self.out / "assets" / "pixel").iterdir()}
        self.assertEqual(published, {n for n in self.ledger["assets"] if n.endswith(".png")})
        self.assertEqual([p for p in self.out.rglob("*.png") if p.parent != self.out / "assets" / "pixel"], [])
        self.assertEqual([p.name for p in self.out.rglob("*.ico")], ["favicon.ico"])

    def test_every_page_links_the_favicon_once(self):
        pages = list(self.out.rglob("*.html"))
        self.assertGreater(len(pages), 5)
        for page in pages:
            text = page.read_text(encoding="utf-8")
            relative = page.relative_to(self.out).as_posix()
            prefix = "/sfmh-site/" if relative == "404.html" else ("../" * relative.count("/") or "./")
            links = re.findall(r"<link rel=\"icon\"[^>]*>", text)
            self.assertEqual(links, [f'<link rel="icon" href="{prefix}favicon.ico" sizes="16x16 32x32 48x48">'],
                             relative)


class BoundaryTests(unittest.TestCase):
    """Only ledger assets with the ledger's bytes may leave the builder as binary output."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.skin = self.root / "skin"
        shutil.copytree(SKIN, self.skin)
        self.ledger_path = self.skin / "pixel" / "manifest.json"
        self.ledger = json.loads(self.ledger_path.read_text(encoding="utf-8"))
        self.config = load_config(util.ROOT / "config" / "sfmh.toml")

    def write_ledger(self):
        self.ledger_path.write_text(json.dumps(self.ledger), encoding="utf-8")

    def test_unmodified_copy_passes(self):
        files = skin.asset_files(self.skin)
        self.assertIn("favicon.ico", files)
        self.assertTrue(all(p == "favicon.ico" or p.startswith("assets/pixel/") for p in files))

    def test_tampered_bytes_with_the_same_name_are_rejected(self):
        target = self.skin / "pixel" / "icon-home.png"
        target.write_bytes(target.read_bytes() + b"\x00")
        with self.assertRaises(BuildError):
            skin.asset_files(self.skin)

    def test_routes_other_than_the_fixed_ones_are_rejected(self):
        for name, route in (("icon-home.png", "a/icon-home.png"), ("icon-home.png", "assets/icon-home.png"),
                            ("favicon.ico", "assets/pixel/favicon.ico"), ("icon-home.png", "favicon.ico")):
            with self.subTest(route=route):
                ledger = json.loads(json.dumps(self.ledger))
                ledger["assets"][name]["out"] = route
                self.ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
                with self.assertRaises(BuildError):
                    skin.asset_files(self.skin)

    def test_names_types_and_signatures_are_checked(self):
        for bad in ("../x.png", "x.svg", "X.png", "x.js"):
            with self.subTest(name=bad), self.assertRaises(BuildError):
                skin.expected_route(bad)
        fake = b"GIF89a" + b"\x00" * 10
        (self.skin / "pixel" / "fake.png").write_bytes(fake)
        self.ledger["assets"]["fake.png"] = {"out": "assets/pixel/fake.png", "bytes": len(fake),
                                             "sha256": util.sha256_bytes(fake)}
        self.write_ledger()
        with self.assertRaises(BuildError):
            skin.asset_files(self.skin)

    def test_budget_over_300000_bytes_is_rejected(self):
        big = b"\x89PNG\r\n\x1a\n" + b"\x00" * 300_000
        (self.skin / "pixel" / "big.png").write_bytes(big)
        self.ledger["assets"]["big.png"] = {"out": "assets/pixel/big.png", "bytes": len(big),
                                            "sha256": util.sha256_bytes(big)}
        self.write_ledger()
        with self.assertRaises(BuildError):
            skin.asset_files(self.skin)

    def test_missing_ledger_fails_closed(self):
        self.ledger_path.unlink()
        with self.assertRaises(BuildError):
            skin.asset_files(self.skin)

    def test_config_colors_must_match_tokens(self):
        colors = dict(self.config["colors"], text="#1F2D33")  # passes check_colors, but not the tokens
        with self.assertRaises(BuildError):
            skin.assemble_css(TEMPLATE_CSS.read_text(encoding="utf-8"), colors, self.skin)

    def test_failing_contrast_pair_and_moved_warning_color_are_rejected(self):
        tokens_path = self.skin / "tokens.json"
        original = json.loads(tokens_path.read_text(encoding="utf-8"))
        for token, value in (("--color-sub", "#9FB4BE"), ("--color-warning-surface", "#FFF0F0")):
            with self.subTest(token=token):
                data = json.loads(json.dumps(original))
                data["tokens"][token]["value"] = value
                tokens_path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(BuildError):
                    skin.assemble_css(TEMPLATE_CSS.read_text(encoding="utf-8"), self.config["colors"], self.skin)

    def test_non_ledger_binary_output_stops_the_build(self):
        # A binary file reaching the output by any other route than the ledger is not exempted.
        templates = self.root / "templates"
        shutil.copytree(util.ROOT / "templates" / "site", templates)
        (templates / "static" / "search.js").write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe\x00")
        with patch("harness.site.builder.TEMPLATE_DIR", templates):
            with self.assertRaises(BuildError):
                build(self.root / "out", [_article()], self.config, self.root / "private" / "manifest.json")


if __name__ == "__main__":
    unittest.main()
