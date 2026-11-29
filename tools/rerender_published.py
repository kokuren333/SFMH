"""Re-render published articles after a template/CSS change and republish the site.

Operator tool (no model calls). Under the publish lock it re-renders every
published article from the canonical CKG (article + draft records), compares
the result with the private rendered snapshot, refreshes the snapshots, runs an
incremental site build (which also regenerates shared assets such as
assets/sfmh.css), commits with the configured harness identity and pushes,
then verifies that the remote main matches the local HEAD.

A pending S11 batch blocks this tool: finish or recover it first.

``--stage DIR`` builds into a staging copy instead (WS-6): the site checkout is
copied to DIR/site (without .git), the private manifest and the snapshots are
copied under DIR, and the build runs there. Nothing in data/site_build or the
site checkout changes and git is not called (no commit, no push), so the next
regular publish (S11, or this tool without ``--stage``) is unaffected; it
re-renders from the CKG again and publishes the same pages.

Usage: python -I tools/rerender_published.py [--dry-run] [--slug SLUG ...] [--stage DIR]
"""
import argparse
import shutil
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness import util
from harness.ckg.store import CKGStore, CKGView
from harness.config import load_config
from harness.publish.gitops import GitOps
from harness.publish.lock import publish_lock
from harness.site import RenderedArticle
from harness.site.builder import build
from harness.types import load_type
from harness.write.render import render_article


def _render_all(store, config, slugs):
    out = []
    with tempfile.TemporaryDirectory(prefix="sfmh-rerender-") as empty, store.reading():
        view = CKGView(store, empty)
        for article in store.iter("article"):
            if article.get("status") not in ("published", "updating"):
                continue
            if slugs and article["slug"] not in slugs:
                continue
            draft = store.get("draft", article["id"])
            if not draft:
                raise SystemExit(f"{article['slug']}: draft record missing")
            type_def = load_type(article["article_type"], config=config)
            out.append(render_article(article, draft, view, config, type_def=type_def))
    return out


def main(argv=None):
    util.utf8_stdio()
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default=str(util.ROOT / "data"))
    parser.add_argument("--config", default=str(util.ROOT / "config" / "sfmh.toml"))
    parser.add_argument("--slug", action="append", default=[])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--message", default="Re-render published articles (template/CSS update)")
    parser.add_argument("--stage", default=None,
                        help="build into this staging directory; no git, private state untouched")
    args = parser.parse_args(argv)
    config = load_config(Path(args.config))
    data = Path(args.data_dir).resolve()
    repo = Path(config["site"]["build"]["repo_dir"])
    repo = (repo if repo.is_absolute() else util.ROOT / repo).resolve()
    private_dir = data / "site_build"
    registry = private_dir / "rendered"
    store = CKGStore(data / "ckg")

    with publish_lock(data, timeout=30):
        if (private_dir / "publish_pending.json").exists():
            print("a pending S11 batch exists; recover it first", file=sys.stderr)
            return 2
        if args.stage:
            return _stage(Path(args.stage).resolve(), repo, private_dir, store, config, set(args.slug))
        git = GitOps(repo, timeout=120)
        if not git.clean():
            print("site checkout is not clean", file=sys.stderr)
            return 2
        rendered = _render_all(store, config, set(args.slug))
        for art in rendered:
            snap = registry / f"{art.slug}.json"
            old = RenderedArticle(**util.read_json(snap)).pages if snap.exists() else {}
            changed = sorted(p for p in set(old) | set(art.pages) if old.get(p) != art.pages.get(p))
            print(f"{art.slug}: pages={len(art.pages)} changed_vs_snapshot={changed}")
        if args.dry_run:
            return 0
        corpus = {p.stem: RenderedArticle(**util.read_json(p)) for p in sorted(registry.glob("*.json"))}
        for art in rendered:
            util.atomic_write_json(registry / f"{art.slug}.json", asdict(art))
            corpus[art.slug] = art
        manifest_path = private_dir / "manifest.json"
        old_files = set((util.read_json(manifest_path) if manifest_path.exists() else {}).get("files", {}))
        report = build(repo, corpus.values(), config, manifest_path, full=False)
        print(f"build ok={report.ok} written={report.written_count} seconds={report.seconds:.2f}")
        if not report.ok:
            print("; ".join(report.errors[:10]), file=sys.stderr)
            return 1
        new_files = set(util.read_json(manifest_path).get("files", {}))
        owned = sorted(old_files | new_files)
        tracked = set(git.call("ls-files", "-z").stdout.rstrip("\0").split("\0"))
        paths = [p for p in owned if p in tracked or (repo / p).exists()]
        parent = git.head()
        tree = git.stage(paths, owned_paths=owned)
        if parent and git.tree() == tree:
            print("no change to publish")
            return 0
        settings = config["site"]["build"]
        git.commit(args.message, settings["author_name"], settings["author_email"])
        head = git.head()
        git.push()
        remote = git.remote_head()
        print(f"commit={head} remote={remote} push_confirmed={remote == head}")
        return 0 if remote == head else 1


def _stage(stage, repo, private_dir, store, config, slugs):
    """Build the re-rendered pages into ``stage`` (copies only; see the module docstring)."""
    if stage.is_relative_to(util.ROOT) or stage.is_relative_to(repo):
        print("the staging directory must be outside the harness and the site checkout", file=sys.stderr)
        return 2
    site, registry = stage / "site", stage / "rendered"
    if site.exists():
        shutil.rmtree(site)
    shutil.copytree(repo, site, ignore=shutil.ignore_patterns(".git"))
    registry.mkdir(parents=True, exist_ok=True)
    corpus = {}
    for snap in sorted((private_dir / "rendered").glob("*.json")):
        corpus[snap.stem] = RenderedArticle(**util.read_json(snap))
    rendered = _render_all(store, config, slugs)
    for art in rendered:
        old = corpus[art.slug].pages if art.slug in corpus else {}
        changed = sorted(p for p in set(old) | set(art.pages) if old.get(p) != art.pages.get(p))
        print(f"{art.slug}: pages={len(art.pages)} changed_vs_snapshot={changed}")
        corpus[art.slug] = art
    for slug, art in corpus.items():
        util.atomic_write_json(registry / f"{slug}.json", asdict(art))
    manifest_path = stage / "manifest.json"
    src_manifest = private_dir / "manifest.json"
    if src_manifest.exists():
        # The manifest names its output directory; point the copy at the staging site.
        manifest = util.read_json(src_manifest)
        manifest["out_dir"] = str(site)
        util.atomic_write_json(manifest_path, manifest)
    report = build(site, corpus.values(), config, manifest_path, full=True)
    print(f"stage={stage} build ok={report.ok} written={report.written_count} seconds={report.seconds:.2f}")
    if not report.ok:
        print("; ".join(report.errors[:10]), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
