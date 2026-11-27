"""Small real renderer/builder integration checks; no network or models."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness import util
from harness.config import load_config
from harness.figures import check_figures
from harness.site.builder import build as real_build
from harness.write.render import render_article as real_render
from tests.synth import generate
from tools import bench


class BenchSmokeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="sfmh-bench-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = load_config(util.ROOT / "config" / "sfmh.toml")

    def test_five_articles_real_pipeline_and_written_file_evidence(self):
        observed = []

        def snapshot(site):
            return {p.relative_to(site).as_posix(): (p.stat().st_mtime_ns, p.read_bytes())
                    for p in site.rglob("*") if p.is_file()}

        def tracked_build(site, *args, **kwargs):
            before = snapshot(site)
            report = real_build(site, *args, **kwargs)
            after = snapshot(site)
            actual = sorted(p for p in after if before.get(p) != after[p])
            self.assertEqual(sorted(report.written), actual)
            self.assertEqual(sorted(report.deleted), sorted(set(before) - set(after)))
            observed.append(report)
            return report

        with patch.object(bench, "build", side_effect=tracked_build) as builder, \
                patch.object(bench, "render_article", wraps=real_render) as renderer, \
                patch("socket.socket.connect", side_effect=AssertionError("network forbidden")):
            result = bench.run_bench([5], self.root / "outputs", config=self.config,
                                     results_dir=self.root / "results")[0]
        self.assertEqual(renderer.call_count, 7)  # N full + one changed + one added
        self.assertEqual(builder.call_args_list[0].kwargs, {"full": True})
        self.assertEqual([c.kwargs["full"] for c in builder.call_args_list], [True, False, False])
        path = self.root / "results" / "bench_5.json"
        self.assertEqual(util.read_json(path), result)
        self.assertIn("未計測: 100, 500, 1000", (path.parent / "bench_summary.md").read_text(encoding="utf-8"))
        self.assertTrue(result["targets"]["passed"])
        self.assertEqual(result["fixture"]["article_types"], {"cq": 3, "criteria": 2})
        phases = result["phases"]
        self.assertEqual([p["sizes"]["article_count"] for p in phases.values()], [5, 5, 6])
        for name, slug in (("change_one", result["changed_article"]), ("add_one", result["added_article"])):
            data = phases[name]["build"]
            self.assertTrue(data["written"])
            self.assertTrue(all(p.startswith(f"a/{slug}/") for p in data["article_written"]))
            self.assertEqual(data["written_count"], data["created_count"] + data["rewritten_count"])
        self.assertEqual(phases["change_one"]["build"]["global_written"], [])
        site = Path(result["site_dir"])
        full_sizes = phases["add_one"]["sizes"]
        files = [p for p in site.rglob("*") if p.is_file()]
        self.assertEqual(full_sizes["site_total_bytes"], sum(p.stat().st_size for p in files))
        self.assertEqual(full_sizes["home_initial_bytes"], sum((site / p).stat().st_size for p in full_sizes["home_resources"]))
        self.assertFalse(site.is_relative_to(util.ROOT))
        self.assertFalse(Path(result["manifest_path"]).is_relative_to(site))

    def test_fixture_determinism_prefix_schema_references_and_figures(self):
        a = generate(2, self.root / "first")
        b = generate(3, self.root / "second")
        self.assertEqual(a.articles, b.articles[:2])
        for article in a.articles:
            aid = article["id"]
            self.assertEqual(a.store.get("draft", aid), b.store.get("draft", aid))
            body = a.store.get("draft", aid)
            self.assertEqual(len(body["body"]["top"]), 8)
            self.assertTrue(4 <= len(article["pages"]) - 1 <= 8)
            self.assertTrue(10 <= len(article["citations"]) <= 20)
            rendered = real_render(article, body, a.store, self.config,
                                   type_def=a.type_defs[article["article_type"]])
            claims = {c["id"]: c for c in a.store.iter("claim")}
            html = "".join(rendered.pages.values())
            self.assertNotIn("figure--fallback", html)
            self.assertEqual(check_figures(html, claims), [])
            self.assertTrue(1 <= html.count('<figure class="fig"') <= 2)
        def text_lookup(sv_id):
            sv = a.store.get("source_version", sv_id)
            return (a.root / "cache" / sv["cache_ref"]).read_text(encoding="utf-8")
        self.assertEqual(a.store.check(text_lookup), [])
        frequency = a.entity_frequency.values()
        self.assertGreater(max(frequency), min(frequency))

    def test_rejects_repository_output_before_creating_files(self):
        for root in (util.ROOT / "bench-output", util.ROOT / "data" / "bench-output"):
            with self.assertRaisesRegex(ValueError, "outside"):
                bench.run_bench([5], root, results_dir=self.root / "results")
            self.assertFalse(root.exists())

    def test_decimal_budget_failure_is_recorded(self):
        # No costly build: apply the target checks to boundary measurements.
        sizes = {"article_top_max_bytes": 200001, "index_shard_max_bytes": 200000,
                 "home_initial_bytes": 300000, "site_total_bytes": 300000000}
        phase = {"sizes": sizes, "timings": {"render_build_seconds": 30.001}}
        targets = bench._targets({"change_one": phase}, self.config, 5)
        self.assertFalse(targets["passed"])
        self.assertEqual([c["metric"] for c in targets["checks"] if not c["passed"]],
                         ["article_top_max_bytes", "render_build_seconds"])


if __name__ == "__main__":
    unittest.main()
