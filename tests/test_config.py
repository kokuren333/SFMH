import copy
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch

from harness.config import ConfigError, load_config


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config" / "sfmh.toml"


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.text = CONFIG.read_text(encoding="utf-8")
        self.config = tomllib.loads(self.text)

    def load_changed(self, before, after):
        self.assertIn(before, self.text)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.toml"
            path.write_text(self.text.replace(before, after), encoding="utf-8")
            return load_config(path)

    def test_bundled_config(self):
        self.assertEqual(load_config(CONFIG), self.config)

    def test_write_cannot_review_itself(self):
        with self.assertRaises(ConfigError):
            self.load_changed('review_write = "luna"', 'review_write = "haiku"')

    def test_second_extraction_is_independent(self):
        with self.assertRaises(ConfigError):
            self.load_changed('second_extract = "haiku"', 'second_extract = "luna"')

    def test_both_research_and_extract_are_independent_of_review(self):
        for role in ("research", "extract"):
            with self.subTest(role=role), self.assertRaises(ConfigError):
                self.load_changed(f'{role} = "luna"', f'{role} = "haiku"')

    def test_different_aliases_with_same_family_are_rejected(self):
        with self.assertRaises(ConfigError):
            self.load_changed('family = "haiku"', 'family = " LUNA "')

    def test_undefined_model_alias_is_rejected(self):
        with self.assertRaises(ConfigError):
            self.load_changed('write = "haiku"', 'write = "missing"')

    def test_every_bundled_key_is_required(self):
        def key_paths(table, prefix=()):
            for key, value in table.items():
                yield prefix + (key,)
                if isinstance(value, dict):
                    yield from key_paths(value, prefix + (key,))

        for keys in key_paths(self.config):
            with self.subTest(key=".".join(keys)):
                changed = copy.deepcopy(self.config)
                parent = changed
                for key in keys[:-1]:
                    parent = parent[key]
                del parent[keys[-1]]
                with patch("harness.config.tomllib.load", return_value=changed):
                    with self.assertRaises(ConfigError):
                        load_config(CONFIG)

    def test_budget_table_matches_all_eight_types(self):
        expected = {
            "cq": ([10, 15], [15, 20], 30, "always"),
            "disease": ([8, 10], [10, 14], 20, "always"),
            "drug": ([6, 10], [8, 12], 40, "always"),
            "criteria": ([5, 8], [6, 10], 0, "not_applicable"),
            "test": ([6, 8], [8, 10], 20, "always"),
            "paper": ([3, 5], [4, 8], 20, "always"),
            "daily": ([4, 6], [5, 8], 20, "intervention_only"),
            "term": ([2, 3], [2, 4], 0, "not_applicable"),
        }
        actual = {key: tuple(value[field] for field in
                            ("searches", "fetches", "harm_percent", "harm_scope"))
                  for key, value in load_config(CONFIG)["budgets"].items()}
        self.assertEqual(actual, expected)

    def test_representative_defaults(self):
        config = load_config(CONFIG)
        self.assertEqual(config["jobs"], {"max_parallel": 3, "retry_limit": 3})
        self.assertEqual(config["models"]["max_parallel"], 6)
        self.assertEqual(config["models"]["max_parallel_per_job"], 4)
        self.assertEqual(config["batch"]["max_items"], 30)
        self.assertEqual(config["batch"]["stop_usage_percent"], 85)
        self.assertEqual(config["batch"]["approval_timeout_hours"], 24)
        self.assertEqual(config["sizes"]["article_top_kb"], 200)
        site = {k: v for k, v in config["site"].items() if k != "build"}
        self.assertEqual(site, {
            "url": "https://kokuren333.github.io/sfmh-site/",
            "base_path": "/sfmh-site/", "noindex": True,
        })
        self.assertEqual(config["lanes"]["aging_minutes"], 30)
        self.assertEqual(config["lanes"]["standard_reserved_slots"], 1)
        self.assertEqual(config["lanes"]["batch_max_slots"], 2)
        self.assertEqual(config["research"]["correction_budget_type"], "daily")
        self.assertEqual(config["related"]["max_per_article"], 8)
        self.assertEqual(config["related"]["max_per_kind"], 3)
        self.assertEqual(config["local_graph"]["max_nodes"], 12)

    def test_malformed_toml_and_types_are_config_errors(self):
        for before, after in (("noindex = true", "noindex = ["),
                              ("max_parallel = 3", "max_parallel = true"),
                              ("searches = [10, 15]", "searches = [15, 10]")):
            with self.subTest(after=after), self.assertRaises(ConfigError):
                self.load_changed(before, after)

    def test_missing_file_is_config_error(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ConfigError):
                load_config(Path(folder) / "missing.toml")
