"""M1 renderer + site builder scale bench, without network or model calls.

From ROOT: .venv/Scripts/python.exe -I tools/bench.py --counts 100 --out-root <temp>
Each count commits its JSON immediately; later invocations refresh the combined
Markdown table. Generated inputs, manifest and public site stay outside ROOT.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import platform
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness import util
from harness.config import load_config
from harness.site.builder import build
from harness.site.models import BuildError
from harness.write.render import render_article
from tests.synth import DEFAULT_SEED, external_root, generate

RESULTS_DIR = ROOT / "data" / "logs" / "m1"
RESULT_VERSION = 1


def _timed(fn):
    start = time.perf_counter()
    result = fn()
    return result, time.perf_counter() - start


def _sizes(site, manifest, articles):
    """Stat actual output files, excluding private inputs and the manifest."""
    files = util.read_json(manifest)["files"]
    sizes = {path: (site / path).stat().st_size for path in files}
    tops = {f"a/{a.slug}/index.html": sizes[f"a/{a.slug}/index.html"] for a in articles}
    shards = {p: size for p, size in sizes.items() if p.startswith("search/") and p.endswith(".json")}
    top = max(tops, key=tops.get)
    shard = max(shards, key=shards.get, default=None)
    # base.html requests only its HTML and CSS on the home page. Search JS and
    # postings are loaded on the search page; inline SVG is included in HTML.
    home_resources = {p: sizes[p] for p in ("index.html", "assets/sfmh.css")}
    return {"article_count": len(articles), "file_count": len(sizes),
            "site_total_bytes": sum(sizes.values()),
            "article_top_max_bytes": tops[top], "article_top_max_path": top,
            "index_shard_count": len(shards), "index_shard_max_bytes": shards.get(shard, 0),
            "index_shard_max_path": shard, "index_shard_total_bytes": sum(shards.values()),
            "home_initial_bytes": sum(home_resources.values()), "home_resources": home_resources}


def _phase(site, manifest, rendered, config, *, render_seconds, synthesis_seconds=0, full=False):
    before = set(util.read_json(manifest)["files"]) if manifest.exists() else set()
    report, seconds = _timed(lambda: build(site, rendered, config, manifest, full=full))
    data = report.to_dict()
    data.update(created=[p for p in report.written if p not in before],
                rewritten=[p for p in report.written if p in before],
                global_written=[p for p in report.written if not p.startswith("a/")],
                article_written=[p for p in report.written if p.startswith("a/")])
    data["global_written_count"] = len(data["global_written"])
    data["rewritten_count"] = len(data["rewritten"])
    data["created_count"] = len(data["created"])
    # Keep the builder's own duration as well as the whole external call.
    phase = {"timings": {"synthesis_seconds": synthesis_seconds, "render_seconds": render_seconds,
                          "build_seconds": seconds, "render_build_seconds": render_seconds + seconds},
             "build": data}
    if not report.ok:
        raise BuildError("benchmark build failed: " + "; ".join(report.errors))
    phase["sizes"] = _sizes(site, manifest, rendered)
    return phase


def _targets(phases, config, count):
    limits = config["sizes"]
    checks = []

    def check(phase, metric, actual, limit, unit, *, reference_count=None):
        checks.append({"phase": phase, "metric": metric, "actual": actual,
                       "limit": limit, "unit": unit, "passed": actual <= limit,
                       "reference_article_count": reference_count})

    for name, phase in phases.items():
        size = phase["sizes"]
        for metric, key, multiplier in (
            ("article_top_max_bytes", "article_top_kb", 1000),
            ("index_shard_max_bytes", "index_shard_kb", 1000),
            ("home_initial_bytes", "home_initial_kb", 1000),
            ("site_total_bytes", "site_mb", 1_000_000)):
            check(name, metric, size[metric], limits[key] * multiplier, "bytes",
                  reference_count=limits["site_article_count"] if key == "site_mb" else None)
        key = "full_build_seconds" if name == "full" else "incremental_build_seconds"
        check(name, "render_build_seconds", phase["timings"]["render_build_seconds"], limits[key], "seconds",
              reference_count=limits["site_article_count"] if name == "full" else None)
    return {"limits": dict(limits), "checks": checks, "passed": all(c["passed"] for c in checks),
            "note": f"KB=1000 bytes; MB=1000000 bytes. Site/full-build limits reference {limits['site_article_count']} articles; measured full count={count}."}


def run_count(count, out_root, config, *, seed=DEFAULT_SEED):
    """Measure one independent cold output tree, then edit/add one article.

    Returns a JSON-serializable result. Failed builds raise rather than silently
    measuring a partial site. Repeated counts always get a fresh workspace.
    """
    if count < 1:
        raise ValueError("counts must be positive")
    out_root = external_root(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f"bench-{count}-", dir=out_root))
    site, manifest = work / "public", work / "private" / "manifest.json"
    total_started = time.perf_counter()
    def synthesize():
        corpus = generate(count, work / "input", seed=seed)
        # synth writes record files directly; production keeps index.sqlite (and its
        # record read replica, D-51) current at every merge, so build it here as setup.
        corpus.store.rebuild_indexes()
        return corpus

    corpus, synthesis_seconds = _timed(synthesize)
    fixture = corpus.describe()

    def render(a):
        # Read the persisted draft, exactly as a no-model regeneration does.
        return render_article(a, corpus.store.get("draft", a["id"]), corpus.store, config,
                              type_def=corpus.type_defs[a["article_type"]])

    def render_all():
        # Full no-model regeneration reads through the SQLite read replica (D-51).
        with corpus.store.reading():
            return [render(a) for a in corpus.articles]

    rendered, render_seconds = _timed(render_all)
    phases = {"full": _phase(site, manifest, rendered, config, full=True,
                              render_seconds=render_seconds, synthesis_seconds=synthesis_seconds)}
    changed, change_seconds = _timed(corpus.change_one)
    rendered[0], render_seconds = _timed(lambda: render(changed))
    phases["change_one"] = _phase(site, manifest, rendered, config,
                                   render_seconds=render_seconds, synthesis_seconds=change_seconds)
    added, add_seconds = _timed(corpus.append)
    added_render, render_seconds = _timed(lambda: render(added))
    rendered.append(added_render)
    phases["add_one"] = _phase(site, manifest, rendered, config,
                                render_seconds=render_seconds, synthesis_seconds=add_seconds)
    return {"version": RESULT_VERSION, "count": count, "measured_at": util.now_iso(),
            "environment": {"python": sys.version, "platform": platform.platform(),
                            "timer": "time.perf_counter"},
            "workspace": str(work), "site_dir": str(site), "manifest_path": str(manifest),
            "fixture": fixture, "changed_article": changed["slug"], "added_article": added["slug"],
            "phases": phases, "targets": _targets(phases, config, count),
            "total_seconds": time.perf_counter() - total_started,
            "method": "Schema-valid disk CKG; render every article then build(full=True); edit/add only one draft/article and render only that article before build(). No network or models. Build.written excludes the private manifest; created and rewritten are separated. Sizes are uncompressed bytes from manifest-owned public files."}


def write_summary(results_dir):
    """Refresh the table from completed per-count JSONs, including older runs."""
    results_dir = Path(results_dir)
    results = [util.read_json(p) for p in results_dir.glob("bench_*.json")]
    results.sort(key=lambda r: r["count"])
    lines = ["# M1 規模ベンチ", "", "KB=1000 バイト、MB=1000000 バイト。非圧縮。時間は秒。",
             "フル時間と差分時間は描画＋ビルド（合成時間は除外）。サイズは追加前の N 件フル出力。",
             "書込は新規＋既存書換、全体は記事ディレクトリ以外。非公開 manifest は数えない。", "",
             "| N | 合成 | フル描画 | フルビルド | フル計 | 変更描画 | 変更ビルド | 変更計 | 追加描画 | 追加ビルド | 追加計 |",
             "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for r in results:
        f, c, a = (r["phases"][p]["timings"] for p in ("full", "change_one", "add_one"))
        values = [f["synthesis_seconds"]] + [t[k] for t in (f, c, a) for k in ("render_seconds", "build_seconds", "render_build_seconds")]
        lines.append(f"| {r['count']} | " + " | ".join(f"{v:.3f}" for v in values) + " |")
    lines += ["", "| N | サイト MB | 最大トップ KB | 最大シャード KB | シャード合計 MB | ホーム初期 KB | 変更書込（全体） | 追加書込（全体） | 目標 |",
              "|---:|---:|---:|---:|---:|---:|---:|---:|:---:|"]
    for r in results:
        f, c, a = (r["phases"][p] for p in ("full", "change_one", "add_one"))
        s = f["sizes"]
        status = "PASS" if r["targets"]["passed"] else "FAIL"
        lines.append(f"| {r['count']} | {s['site_total_bytes']/1e6:.3f} | {s['article_top_max_bytes']/1000:.3f} | "
                     f"{s['index_shard_max_bytes']/1000:.3f} | {s['index_shard_total_bytes']/1e6:.3f} | {s['home_initial_bytes']/1000:.3f} | "
                     f"{c['build']['written_count']}（{c['build']['global_written_count']}） | "
                     f"{a['build']['written_count']}（{a['build']['global_written_count']}） | {status} |")
    lines += ["", "## 目標との比較", "",
              "各 JSON に config[\"sizes\"] の値と、フル・変更・追加の各段階の実測値・合否を保存。",
              "サイト全体とフル時間の予算は設定の記事数での目標。小規模の PASS はその規模の観測であり、1000 件の合格を意味しない。", "",
              "| N | 段階 | 指標 | 実測 | 上限 | 単位 | 合否 |", "|---:|:---|:---|---:|---:|:---|:---:|"]
    for r in results:
        for c in r["targets"]["checks"]:
            lines.append(f"| {r['count']} | {c['phase']} | {c['metric']} | {c['actual']:.3f} | {c['limit']} | {c['unit']} | {'PASS' if c['passed'] else 'FAIL'} |")
    lines += ["", "## R-12-5 の観測", "",
              "| N | 変更の全体書込 | 追加の全体書込 | 追加の全体書込 / N |",
              "|---:|---:|---:|---:|"]
    for r in results:
        c, a = (r["phases"][p]["build"]["global_written_count"] for p in ("change_one", "add_one"))
        lines.append(f"| {r['count']} | {c} | {a} | {a/r['count']:.4f} |")
    requested = sorted(set(n for r in results for n in r["targets"]["limits"]["benchmark_article_counts"]))
    missing = sorted(set(requested) - {r["count"] for r in results})
    lines += ["", f"未計測: {', '.join(map(str, missing)) if missing else 'なし'}。"
              + ("3 点の比例性評価は未完了。" if missing else "3 点の全体書込数と比率を上表で比較できる。"),
              "変更・追加の書込一覧、新規作成と既存書換の内訳、削除一覧は各 JSON の phases に保存。", ""]
    util.atomic_write_text(results_dir / "bench_summary.md", "\n".join(lines))


def run_bench(counts, out_root, *, config=None, results_dir=RESULTS_DIR, seed=DEFAULT_SEED):
    """Persist each finished count before starting the next; return its results."""
    external_root(out_root)
    config = load_config(ROOT / "config" / "sfmh.toml") if config is None else config
    results_dir = Path(results_dir)
    results = []
    for count in counts:
        result = run_count(count, out_root, config, seed=seed)
        util.atomic_write_json(results_dir / f"bench_{count}.json", result)
        write_summary(results_dir)
        results.append(result)
    return results


def main(argv=None):
    util.utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--counts", nargs="+", type=int, default=[100, 500, 1000])
    parser.add_argument("--out-root", type=Path)
    parser.add_argument("--config", type=Path, default=ROOT / "config" / "sfmh.toml")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args(argv)
    if any(n < 1 for n in args.counts):
        parser.error("--counts must contain positive integers")
    try:
        config = load_config(args.config)
        root = external_root(args.out_root) if args.out_root else Path(tempfile.mkdtemp(prefix="sfmh-bench-"))
        passed = True
        # One count at a time: progress is visible and completed JSON survives
        # failure/interruption during a later count.
        for count in args.counts:
            print(f"N={count}: start; out-root={root}", flush=True)
            r = run_bench([count], root, config=config, seed=args.seed)[0]
            passed &= r["targets"]["passed"]
            print(f"N={count}: {r['total_seconds']:.3f}s; {RESULTS_DIR / f'bench_{count}.json'}; "
                  f"targets={'PASS' if r['targets']['passed'] else 'FAIL'}", flush=True)
        return 0 if passed else 1
    except (OSError, ValueError, BuildError) as exc:
        print(f"benchmark failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
