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


def _diff_record(workspace: Path, record_type: str, record_id: str) -> dict | None:
    path = workspace / "ckg_diff" / record_type / f"{record_id}.json"
    return util.read_json(path) if path.exists() else None


def run(ctx) -> dict:
    from harness.ckg.store import CKGView
    from harness.site.builder import build
    from harness.types import load_type
    from harness.write.render import render_article

    services = ctx.services
    workspace = Path(ctx.workspace)
    s7 = ctx.outputs("S7")
    article_id = s7["article_id"]
    view = CKGView(services.ckg, workspace / "ckg_diff")
    article = _diff_record(workspace, "article", article_id) or view.get("article", article_id)
    draft = _diff_record(workspace, "draft", article_id) or view.get("draft", article_id)
    if not article or not draft:
        raise PermanentError("S10: article or draft record missing in job diff")
    type_def = load_type(article["article_type"], config=services.config)

    started = time.perf_counter()
    rendered = render_article(article, draft, view, services.config, type_def=type_def)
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
