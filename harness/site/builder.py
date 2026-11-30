"""Incremental static builder. No network, models, or build timestamps."""

from __future__ import annotations

import argparse
import math
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable

from harness import util
from harness.config import load_config
from . import skin
from .checks import (check_colors, check_external_resources, check_sizes,
                     check_warning_colors)
from .layout import Layout, TEMPLATE_DIR, safe_path
from .models import BuildError, BuildReport, RenderedArticle
from .search_index import build_index

DEFAULT_MANIFEST = util.ROOT / "data" / "site_build" / "manifest.json"
TYPE_LABELS = {"cq": "臨床疑問", "disease": "疾患", "drug": "薬剤",
               "criteria": "診断基準", "test": "検査", "paper": "論文",
               "daily": "日常の疑問", "term": "用語"}


@dataclass
class _CachedFile:
    record: dict

    def __len__(self):
        return self.record["size_bytes"]


def _matches_stat(path, record):
    try:
        stat = path.stat()
        return stat.st_size == record.get("size_bytes") and stat.st_mtime_ns == record.get("mtime_ns")
    except FileNotFoundError:
        return False


def _target(root: Path, relative: str, checked_parents: set | None = None) -> Path:
    relative = safe_path(relative)
    target = root.joinpath(*relative.split("/"))
    # A symlink in the site checkout must never redirect writes/deletes outside.
    parent = target.parent
    if checked_parents is None or parent not in checked_parents:
        if not parent.resolve().is_relative_to(root):
            raise BuildError("output route escapes site directory")
        if checked_parents is not None:
            checked_parents.add(parent)
    if target.is_symlink() and not target.resolve().is_relative_to(root):
        raise BuildError("output route escapes site directory")
    return target


def _routes(article: RenderedArticle) -> dict[str, str]:
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", article.slug):
        raise BuildError("invalid article slug")
    if not math.isfinite(article.hub_score):
        raise BuildError("invalid hub score")
    # M2 (D-78): provisional type IDs are `prov_<slug>` (underscore allowed in the type only).
    if not re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", article.article_type):
        raise BuildError("invalid article type")
    routes = {}
    for route, body in sorted(article.pages.items()):
        safe_path(route)
        # Contract paths are relative to the article, not the site root.
        if not re.fullmatch(r"(?:[a-z0-9]+(?:-[a-z0-9]+)*/)?index\.html", route):
            raise BuildError("article pages must be index.html or <module>/index.html")
        routes[f"a/{article.slug}/{route}"] = body
    if f"a/{article.slug}/index.html" not in routes:
        raise BuildError("article top page is required")
    return routes


def _public_guard(text: str, location: str) -> None:
    # These internal identifiers/containers have no public presentation role.
    if re.search(r"(?i)job_[0-9a-f]{16}\b|discord(?:app)?\.com|discord(?:_user)?_id|"
                 r"data[/\\](?:jobs|logs|secrets)[/\\]", text):
        raise BuildError(f"internal information in {location}")


def _load_manifest(path: Path, root: Path, resolve=None) -> dict:
    if not path.exists():
        return {}
    try:
        manifest = util.read_json(path)
        if manifest.get("version") != 1 or manifest.get("out_dir") != str(root):
            raise BuildError("manifest belongs to another output directory or version")
        for relative in manifest["files"]:
            (resolve(relative) if resolve else _target(root, relative))
        return manifest
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise BuildError("invalid build manifest") from exc


def build(out_dir: str | Path, articles: Iterable[RenderedArticle], config: dict,
          manifest_path: str | Path = DEFAULT_MANIFEST, *, full: bool = False,
          now=None) -> BuildReport:
    """Build valid articles, reporting per-article size failures without aborting.

    Site-wide safety/configuration failures raise BuildError before any writes.
    full=True bypasses the input-hash rendering cache; identical bytes still do
    not get rewritten. now is accepted for stage/test injection, never published.
    """
    started = time.perf_counter()
    root = Path(out_dir).resolve()
    # Keep generated artifacts out of the harness source tree (D-44).
    if root.is_relative_to(util.ROOT) and not any(
            root.is_relative_to(util.ROOT / allowed) for allowed in ("data", "site_repo")):
        raise BuildError("site output must be outside harness sources or under data/site_repo")
    manifest_path = Path(manifest_path).resolve()
    if manifest_path.is_relative_to(root):
        raise BuildError("private build manifest must be outside the public site")
    check_colors(config["colors"])
    layout = Layout(config)
    # Windows resolves existing paths through the filesystem. Validate each
    # route once per build rather than repeating that syscall at every phase.
    targets = {}
    checked_parents = set()
    def target_path(relative):
        if relative not in targets:
            targets[relative] = _target(root, relative, checked_parents)
        return targets[relative]
    previous = _load_manifest(manifest_path, root, target_path)
    old_files = previous.get("files", {})
    old_articles = previous.get("articles", {})
    items = sorted(articles, key=lambda a: a.slug)
    if len({a.slug for a in items}) != len(items):
        raise BuildError("duplicate article slug")
    report = BuildReport()
    files: dict[str, bytes] = {}
    file_inputs = {}
    article_states = {}
    accepted = []
    templates_hash = util.sha256_json({
        path.name: util.sha256_bytes(path.read_bytes())
        for path in sorted(TEMPLATE_DIR.glob("*.html"))})
    layout_hash = util.sha256_json({"templates": templates_hash, "site": config["site"]})
    css_template = (TEMPLATE_DIR / "static" / "sfmh.css").read_text(encoding="utf-8")
    # Hex tokens are validated before this substitution; no arbitrary CSS text.
    css = css_template
    for key in ("background", "surface", "text", "primary", "soft_surface", "warning"):
        css = css.replace("{{ colors." + key + " }}", config["colors"][key])
    # Circuit White skin: tokens :root + skin.css + pixel.css (harness/site/skin.py).
    css = skin.assemble_css(css, config["colors"])
    check_warning_colors(css)
    files["assets/sfmh.css"] = css.encode("utf-8")
    files["assets/search.js"] = (TEMPLATE_DIR / "static" / "search.js").read_bytes()
    # Read-aloud module, byte-identical to SFSH's (tests/test_tts.py). Only article tops load it.
    files["assets/tts.js"] = (TEMPLATE_DIR / "static" / "tts.js").read_bytes()
    files["assets/tts.css"] = (TEMPLATE_DIR / "static" / "tts.css").read_bytes()
    # The only binary outputs: ledger assets with the ledger's sha256 (checked again below).
    assets = skin.asset_files()
    skin_assets = {path: util.sha256_bytes(data) for path, data in assets.items()}
    files.update(assets)

    for article in items:
        routes = _routes(article)
        fingerprint = util.sha256_json({"article": asdict(article), "layout": layout_hash})
        candidate = {}
        cached = not full and old_articles.get(article.slug, {}).get("fingerprint") == fingerprint
        for path, fragment in sorted(routes.items()):
            target = target_path(path)
            if cached and path in old_files and target.is_file():
                if _matches_stat(target, old_files[path]):
                    candidate[path] = _CachedFile(old_files[path])
                    continue
                data = target.read_bytes()
                if util.sha256_bytes(data) == old_files[path]["output_hash"]:
                    candidate[path] = data
                    continue
            candidate[path] = layout.render(path, article.title, body=fragment).encode("utf-8")
        top = f"a/{article.slug}/index.html"
        # Validate rejected articles too: safety failures must never be masked
        # by a size error in the same input.
        for path, data in candidate.items():
            if isinstance(data, _CachedFile):
                continue
            check_external_resources(data.decode("utf-8"), ".html", path)
            _public_guard(data.decode("utf-8"), path)
        if len(candidate[top]) > config["sizes"]["article_top_kb"] * 1000:
            report.errors.append(f"{top}: article top exceeds {config['sizes']['article_top_kb']}KB")
            continue
        accepted.append(article)
        files.update(candidate)
        file_inputs.update({path: article.input_hash for path in candidate})
        article_states[article.slug] = {"input_hash": article.input_hash, "fingerprint": fingerprint}

    count = max(1, int(config["site"].get("recent_count", 20)))
    page_size = max(1, int(config["site"].get("list_page_size", 20)))
    recent = sorted(accepted, key=lambda a: (a.updated, a.slug), reverse=True)[:count]
    hubs = sorted((a for a in accepted if a.hub_score > 0),
                  key=lambda a: (-a.hub_score, a.slug))[:count]

    def page(path, title, template, **context):
        files[path] = layout.render(path, title, template=template, **context).encode("utf-8")

    page("index.html", config["site"]["build"]["site_title"], "home.html",
         articles=recent, hubs=hubs, listing=False, type_labels=TYPE_LABELS)
    page("about/index.html", "このサイトについて", "about.html")
    page("404.html", "ページが見つかりません", "404.html")
    page("search/index.html", "記事を検索", "search.html", search=True, type_labels=TYPE_LABELS)
    # A stable radix directory avoids shifting every numbered page when a slug
    # is inserted in the middle. Integer page IDs encode their hash prefix;
    # directory nodes have <=16 links, leaves have <=page_size articles.
    # Adding an article changes one branch, never every subsequent page.
    def listing(group, node=1, depth=0, parent=None):
        children = []
        leaf = len(group) <= page_size
        if not leaf:
            partitions = {}
            for item in group:
                digest = util.sha256_text(item.slug)
                if depth >= len(digest):
                    raise BuildError("article list hash collision exceeds page capacity")
                digit = int(digest[depth], 16)
                partitions.setdefault(digit, []).append(item)
            for digit, partition in sorted(partitions.items()):
                child = node * 16 + digit
                children.append({"number": child, "count": len(partition)})
                listing(partition, child, depth + 1, node)
        page(f"list/{node}/index.html", "記事一覧", "home.html", listing=True,
             articles=group if leaf else [], branches=children, parent=parent,
             type_labels=TYPE_LABELS, previous=None, next_page=None)
    listing(accepted)
    files.update({path: text.encode("utf-8") for path, text in build_index(accepted).items()})
    files[".nojekyll"] = b""
    files["robots.txt"] = ("User-agent: *\n" + (
        "Disallow: " + layout.root404 + "\n" if config["site"]["noindex"] else "Allow: /\n")).encode("utf-8")

    for path, data in sorted(files.items()):
        target_path(path)
        if isinstance(data, _CachedFile):
            continue
        if path in skin_assets and util.sha256_bytes(data) == skin_assets[path]:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise BuildError(f"non-text output outside the design asset ledger: {path}") from exc
        _public_guard(text, path)
        if Path(path).suffix in {".html", ".css", ".js"}:
            check_external_resources(text, Path(path).suffix, path)
    warnings, errors, report.sizes = check_sizes(files, config)
    report.warnings.extend(warnings)
    report.errors.extend(errors)
    new_files = {}
    for path, data in sorted(files.items()):
        target = target_path(path)
        if isinstance(data, _CachedFile):
            report.unchanged.append(path)
            new_files[path] = dict(data.record, input_hash=file_inputs[path])
            continue
        output_hash = util.sha256_bytes(data)
        old = old_files.get(path, {})
        if (old.get("output_hash") == output_hash and _matches_stat(target, old)) or (
                target.is_file() and util.sha256_bytes(target.read_bytes()) == output_hash):
            report.unchanged.append(path)
        else:
            util.atomic_write_bytes(target, data)
            report.written.append(path)
        stat = target.stat()
        new_files[path] = {"output_hash": output_hash, "size_bytes": stat.st_size,
                           "mtime_ns": stat.st_mtime_ns}
        if path in file_inputs:
            new_files[path]["input_hash"] = file_inputs[path]
    # Delete only files owned by this manifest, leaving .git and other files.
    for path in sorted(set(old_files) - set(files)):
        target = target_path(path)
        if target.is_file():
            target.unlink()
            report.deleted.append(path)
    manifest = {"version": 1, "out_dir": str(root), "files": new_files, "articles": article_states}
    manifest_text = util.canonical_json(manifest)
    if not manifest_path.exists() or manifest_path.read_text(encoding="utf-8") != manifest_text:
        util.atomic_write_text(manifest_path, manifest_text)
    report.seconds = time.perf_counter() - started
    limit = config["sizes"]["full_build_seconds" if full else "incremental_build_seconds"]
    if report.seconds > limit:
        report.warnings.append(f"build exceeds {limit} seconds")
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build a self-contained static site")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--full", action="store_true")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--from-json", required=True, type=Path)
    parser.add_argument("--config", type=Path, default=util.ROOT / "config" / "sfmh.toml")
    args = parser.parse_args(argv)
    util.utf8_stdio()
    try:
        articles = [RenderedArticle(**util.read_json(path)) for path in sorted(args.from_json.glob("*.json"))]
        if not args.from_json.is_dir():
            raise BuildError("--from-json must name a directory")
        report = build(args.out, articles, load_config(args.config), args.manifest, full=args.full)
    except (BuildError, OSError, TypeError, ValueError) as exc:
        print(util.canonical_json({"ok": False, "error": str(exc)}), end="")
        return 1
    print(util.canonical_json(report.to_dict()), end="")
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
