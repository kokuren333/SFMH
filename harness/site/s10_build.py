"""S10 differential build (orchestrator-owned glue, M1_CONTRACTS §5).

Renders the job's article from CKG + job diff + draft, runs the site
checks against a throw-away build (only this article), and stores the
RenderedArticle JSON in `<workspace>/render/` for S11. Nothing is written to
the public site here; publication is S11 under the publish lock.
"""

from __future__ import annotations

import tempfile
import time
from dataclasses import asdict
from pathlib import Path

from harness import util
from harness.errors import PermanentError


def _diff_record(diff_dir: Path, record_type: str, record_id: str) -> dict | None:
    path = diff_dir / record_type / f"{record_id}.json"
    return util.read_json(path) if path.exists() else None


def render_job_article(services, diff_dir: Path, article_id: str):
    """Render one article from CKG + `diff_dir` (no model calls; S10 and S11's source remap)."""
    from harness.ckg.store import CKGView
    from harness.types import load_type
    from harness.write.render import render_article

    diff_dir = Path(diff_dir)
    view = CKGView(services.ckg, diff_dir)
    article = _diff_record(diff_dir, "article", article_id) or view.get("article", article_id)
    draft = _diff_record(diff_dir, "draft", article_id) or view.get("draft", article_id)
    if not article or not draft:
        raise PermanentError("S10: article or draft record missing in job diff")
    type_def = load_type(article["article_type"], config=services.config)
    return render_article(article, draft, view, services.config, type_def=type_def)


def keep_residuals(ctx, workspace: Path, article_id: str) -> bool:
    """D-130: S9's residual checks (NP-1T, NP-2) go into the job's article record.

    Written to ``article.disclosure.residuals`` of the CKG diff (``D.with_residuals``), so
    S11 merges them with the article and every later render (this one, S11's, and
    ``tools/rerender_published.py``) shows them in the disclosure panel. The draft is not
    touched (S8/S9's ``draft_hash`` stays valid). The record is rewritten only when the
    residuals differ from what it holds; True when it was.
    """
    from harness.ckg import DiffWriter
    from harness.write import disclosure as D

    try:
        s9 = ctx.outputs("S9") or {}
    except KeyError:
        s9 = {}
    writer = DiffWriter(workspace)
    article = writer.get("article", article_id)
    if article is None:
        return False
    updated = D.with_residuals(article, s9.get("residual_checks"))
    if updated == article:
        return False
    writer.update(updated)
    return True


def run(ctx) -> dict:
    from harness.site.builder import build

    services = ctx.services
    workspace = Path(ctx.workspace)
    s7 = ctx.outputs("S7")
    article_id = s7["article_id"]

    keep_residuals(ctx, workspace, article_id)
    started = time.perf_counter()
    rendered = render_job_article(services, workspace / "ckg_diff", article_id)
    render_seconds = time.perf_counter() - started
    ctx.checkpoint("mid")

    # Throw-away build: external resources, size budget, public guard.
    with tempfile.TemporaryDirectory(prefix="sfmh-s10-") as tmp:
        tmp = Path(tmp)
        report = build(tmp / "site", [rendered], services.config, tmp / "manifest.json")
        top = tmp / "site" / "a" / rendered.slug / "index.html"
        top_bytes = top.stat().st_size if top.exists() else None
    if not report.ok:
        raise PermanentError("S10 build check failed: " + "; ".join(report.errors[:5]))

    out_path = workspace / "render" / f"{rendered.slug}.json"
    util.atomic_write_json(out_path, asdict(rendered))
    return {"_built": True, "slug": rendered.slug, "render": str(out_path.relative_to(workspace)),
            "pages": sorted(rendered.pages), "render_seconds": round(render_seconds, 3),
            "check_build_seconds": round(report.seconds, 3), "article_top_bytes": top_bytes,
            "warnings": report.warnings}
