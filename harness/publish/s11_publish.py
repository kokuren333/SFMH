"""S11: recoverable merge -> incremental build -> commit -> verified push.

All journals and rendered snapshots are private (data/). A pending batch is
drained before a later batch can touch the shared checkout. The jobs executor
owns DB transitions; this module returns output or raises TransientError.
"""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
import re

from harness import util
from harness.ckg.store import CKGStore
from harness.config import load_config
from harness.errors import PermanentError, TransientError
from harness.jobs.faults import maybe_fail
from harness.services import Services
from harness.site import RenderedArticle
from harness.site.builder import build
from harness.sources.cache import SourceCache

from .gitops import GitOps
from .lock import publish_lock


def _workspace(data_dir, job_id):
    if not util.is_valid_id(job_id, "job"):
        raise PermanentError("Invalid publication job ID")
    return data_dir / "jobs" / job_id


def _progress_path(data_dir, job_id):
    return _workspace(data_dir, job_id) / "stages" / "S11" / "progress.json"


def _load(data_dir, job_id, repo):
    path = _progress_path(data_dir, job_id)
    if path.exists():
        progress = util.read_json(path)
        if (progress.get("version") != 1 or progress.get("job_id") != job_id
                or progress.get("repo_dir") != str(repo)):
            raise PermanentError("Publication progress belongs to another job or checkout")
        return progress
    return {"version": 1, "job_id": job_id, "repo_dir": str(repo),
            "merge_id": util.new_id("merge", job_id), "steps": {}}


def _save(data_dir, progress):
    util.atomic_write_json(_progress_path(data_dir, progress["job_id"]), progress)


def _step(data_dir, progress, name, clock, **values):
    progress["steps"][name] = {"done": True, "at": clock(), **values}
    _save(data_dir, progress)


def _rendered(workspace):
    paths = sorted((workspace / "render").glob("*.json"))
    if not paths:
        raise PermanentError("S11 requires S10 render/*.json inputs")
    try:
        articles = [RenderedArticle(**util.read_json(path)) for path in paths]
    except (TypeError, ValueError) as exc:
        raise PermanentError("Invalid S10 RenderedArticle JSON") from exc
    slugs = [article.slug for article in articles]
    if (len(set(slugs)) != len(slugs) or any(
            not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug) for slug in slugs)):
        raise PermanentError("Invalid or duplicate S10 article slug")
    return articles


def _manifest(path, repo):
    if not path.exists():
        return {"articles": {}, "files": {}}
    value = util.read_json(path)
    if value.get("out_dir") != str(repo) or value.get("version") != 1:
        raise PermanentError("Site manifest belongs to another checkout")
    return value


def _build(progress, articles, services, git, private_dir, clock):
    manifest_path = private_dir / "manifest.json"
    registry = private_dir / "rendered"
    old = _manifest(manifest_path, git.repo)
    # The builder requires the complete corpus; passing only the changed job
    # would delete other articles and their search entries. Snapshots contain
    # renderer output, while the builder's manifest caches unchanged pages.
    current = {a.slug: a for a in articles}
    corpus = {path.stem: RenderedArticle(**util.read_json(path))
              for path in sorted(registry.glob("*.json"))}
    corpus.update(current)
    if set(old["articles"]) - set(corpus):
        raise PermanentError("Existing site articles lack private rendered snapshots")
    for article in articles:
        util.atomic_write_json(registry / f"{article.slug}.json", asdict(article))
    # Preserve old routes before the builder can delete them, including a
    # process crash between output writes and the new manifest installation.
    progress["owned_paths"] = sorted(set(progress.get("owned_paths", [])) | set(old["files"]))
    _save(services.data_dir, progress)
    report = build(git.repo, corpus.values(), services.config, manifest_path, full=False)
    if not report.ok:
        raise PermanentError("Publication site build failed its checks: " + "; ".join(report.errors))
    manifest = _manifest(manifest_path, git.repo)
    progress["owned_paths"] = sorted(set(progress["owned_paths"]) | set(manifest["files"]))
    progress["build_files"] = {path: value["output_hash"] for path, value in manifest["files"].items()}
    _step(services.data_dir, progress, "build", clock, report=report.to_dict())


def _build_intact(progress, repo):
    for route, digest in progress.get("build_files", {}).items():
        path = (repo / route).resolve()
        if not path.is_relative_to(repo):
            raise PermanentError("Invalid publication output route")
        if not path.is_file() or util.sha256_bytes(path.read_bytes()) != digest:
            return False
    return bool(progress.get("build_files"))


def _message(workspace, articles):
    versions = {}
    for path in sorted((workspace / "ckg_diff" / "revision").glob("*.json")):
        record = util.read_json(path)
        # Only the public version field is eligible for the commit message.
        version = str(record.get("version", ""))
        if re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", version):
            versions[record.get("article_id")] = version
    labels = []
    for path in sorted((workspace / "ckg_diff" / "article").glob("*.json")):
        record = util.read_json(path)
        slug = record.get("slug")
        if slug in {a.slug for a in articles}:
            labels.append(slug + (" v" + versions[record["id"]] if record["id"] in versions else ""))
    return "Publish " + ", ".join(sorted(labels or [a.slug for a in articles]))


def _prepare(job_id, batch, services, git, private_dir, clock, checkpoint):
    data_dir = services.data_dir
    workspace = _workspace(data_dir, job_id)
    progress = _load(data_dir, job_id, git.repo)
    progress.setdefault("batch", batch)
    _step(data_dir, progress, "lock", clock, owner=batch["owner"])
    progress["steps"].pop("release", None)
    articles = _rendered(workspace)
    fingerprint = util.sha256_json([asdict(a) for a in articles])
    if progress.get("render_hash", fingerprint) != fingerprint:
        raise PermanentError("S10 output changed after publication began; use a new job")
    progress["render_hash"] = fingerprint
    _save(data_dir, progress)
    # Do not trust the progress flag alone. recover() rolls forward interrupted
    # CKG intent journals; merge verifies the diff hash and its committed ID.
    services.ckg.recover()
    merged = services.ckg.merge(workspace / "ckg_diff", services.cache.get_text,
                                merge_id=progress["merge_id"], now=clock)
    _step(data_dir, progress, "merge", clock, merge_id=merged.merge_id)
    checkpoint(job_id, "after_merge")
    committed = progress["steps"].get("commit")
    if committed:
        if not git.head() or not git.is_ancestor(committed["sha"]):
            raise PermanentError("Recorded publication commit is missing from main")
        return progress
    intent = progress.get("commit_intent")
    # Crash after git commit but before progress.json: the tree and original
    # parent identify the commit without putting internal IDs in its message.
    if intent and git.head() and git.tree() == intent["tree"]:
        parent = git.call("rev-list", "--parents", "-n", "1", "HEAD").stdout.split()[1:]
        if git.head() == intent["parent"] or parent == ([intent["parent"]] if intent["parent"] else []):
            _step(data_dir, progress, "commit", clock, sha=git.head(),
                  created=git.head() != intent["parent"])
            return progress
    if not progress["steps"].get("build") or not _build_intact(progress, git.repo):
        _build(progress, articles, services, git, private_dir, clock)
    # Filter absent, never-tracked paths so git add accepts deletions and a
    # no-op rebuild even if a prior partial build had not created every route.
    tracked = set(git.call("ls-files", "-z").stdout.rstrip("\0").split("\0"))
    paths = [p for p in progress["owned_paths"] if p in tracked or (git.repo / p).exists()]
    tree = git.stage(paths, owned_paths=progress["owned_paths"])
    parent = git.head()
    progress["commit_intent"] = {"tree": tree, "parent": parent}
    _save(data_dir, progress)
    checkpoint(job_id, "before_commit")
    created = parent is None or git.tree() != tree
    if created:
        settings = services.config["site"]["build"]
        git.commit(_message(workspace, articles), settings["author_name"], settings["author_email"])
    checkpoint(job_id, "after_git_commit")
    _step(data_dir, progress, "commit", clock, sha=git.head(), created=created)
    checkpoint(job_id, "after_commit")
    return progress


def _output(progress):
    steps = progress["steps"]
    report = steps["build"]["report"]
    return {"merge_id": progress["merge_id"], "commit_sha": steps["commit"]["sha"],
            "push_confirmed": steps["verify"]["matched"],
            "remote_head": steps["verify"]["remote_head"],
            "local_head": steps["verify"]["local_head"],
            "written_count": report["written_count"], "build_seconds": report["seconds"],
            "batch": progress["batch"]}


def publish_batch(job_ids, *, services=None, repo_dir=None, clock=util.now_iso,
                  lock_timeout=30, git_timeout=60, checkpoint=None):
    """Publish an ordered group of BUILT jobs using one verified push.

    The caller selects/owns BUILT jobs and persists stage outputs/DB transitions.
    A prior interrupted batch is completed first, in its recorded order. Return
    a job-ID -> S11-output mapping. repo_dir overrides config relative to ROOT.
    """
    job_ids = list(job_ids)
    if not job_ids or len(set(job_ids)) != len(job_ids):
        raise PermanentError("Publication requires unique ordered job IDs")
    if services is None:
        services = Services(load_config(util.ROOT / "config" / "sfmh.toml"), util.ROOT / "data")
    # Do not mutate the caller's service container while filling defaults.
    services = Services(**{**vars(services), "data_dir": Path(services.data_dir).resolve()})
    for job_id in job_ids:
        _workspace(services.data_dir, job_id)
    repo = Path(repo_dir if repo_dir is not None else services.config["site"]["build"]["repo_dir"])
    if not repo.is_absolute():
        repo = util.ROOT / repo
    repo = repo.resolve()
    private_dir = services.data_dir / "site_build"
    if private_dir.is_relative_to(repo) or services.data_dir.is_relative_to(repo):
        raise PermanentError("Private publication data must be outside the public checkout")
    checkpoint = checkpoint or (lambda job_id, point: maybe_fail("S11", point))
    pending_path = private_dir / "publish_pending.json"
    touched = []
    results = {}
    try:
        with publish_lock(services.data_dir, timeout=lock_timeout, clock=clock) as lock:
            git = GitOps(repo, timeout=git_timeout)
            services.ckg = services.ckg or CKGStore(services.data_dir / "ckg")
            services.cache = services.cache or SourceCache(services.data_dir)
            pending = util.read_json(pending_path) if pending_path.exists() else None
            if pending and pending["repo_dir"] != str(repo):
                raise PermanentError("A pending batch belongs to another checkout")
            groups = [pending["job_ids"]] if pending else []
            if not pending or pending["job_ids"] != job_ids:
                groups.append(job_ids)
            for group in groups:
                if not pending:
                    if not git.clean():
                        raise PermanentError("Site checkout has changes outside a pending publication")
                    pending = {"id": util.new_id("merge", "publish_batch", *group),
                               "job_ids": group, "repo_dir": str(repo), "at": clock()}
                    util.atomic_write_json(pending_path, pending)
                batch = {**pending, "owner": lock.owner}
                prepared = []
                for job_id in group:
                    touched.append(job_id)
                    prepared.append(_prepare(job_id, batch, services, git, private_dir, clock, checkpoint))
                if not git.clean():
                    raise PermanentError("Site checkout contains uncommitted publication changes")
                head = git.head()
                # Persist intent before push. On restart query the remote first:
                # the server may have accepted a push whose reply was lost.
                remote = (git.remote_head() if pending.get("push_intent") == head
                          or all(p["steps"].get("verify") for p in prepared) else None)
                if remote != head:
                    pending["push_intent"] = head
                    util.atomic_write_json(pending_path, pending)
                    git.push()
                    for progress in prepared:
                        _step(services.data_dir, progress, "push", clock, sha=head)
                    checkpoint(group[-1], "after_push")
                    remote = git.remote_head()
                if not head or remote != head or git.head() != head:
                    raise TransientError("Remote main does not match local HEAD")
                for progress in prepared:
                    _step(services.data_dir, progress, "push", clock, sha=head)
                    _step(services.data_dir, progress, "verify", clock,
                          matched=True, local_head=head, remote_head=remote)
                    results[progress["job_id"]] = _output(progress)
                checkpoint(group[-1], "after_verify")
                pending_path.unlink()
                pending = None
    finally:
        # The context manager has released the real lock before this flag is
        # persisted, including failures. A hard crash is reclaimed by FileLock.
        for job_id in dict.fromkeys(touched):
            progress = _load(services.data_dir, job_id, repo)
            _step(services.data_dir, progress, "release", clock)
    return {job_id: results[job_id] for job_id in job_ids}


def run(ctx, *, repo_dir=None, lock_timeout=30, git_timeout=60):
    """Executor stage function; TransientError leaves the job BUILT."""
    expected = Path(ctx.services.data_dir).resolve() / "jobs" / ctx.job_id
    if Path(ctx.workspace).resolve() != expected:
        raise PermanentError("S11 workspace differs from the services data directory")
    return publish_batch([ctx.job_id], services=ctx.services, repo_dir=repo_dir,
                         clock=getattr(ctx, "clock", util.now_iso), lock_timeout=lock_timeout,
                         git_timeout=git_timeout,
                         checkpoint=lambda job_id, point: (
                             ctx.checkpoint(point) if job_id == ctx.job_id
                             else maybe_fail("S11", point)))[ctx.job_id]
