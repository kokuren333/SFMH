"""S7 writing, structured drafts and the article renderer (WP-M1-07).

    from harness.write import render_article, run_structure_checks
    rendered = render_article(article, draft_body, ckg_view, config, type_def=type_def)
    results = run_structure_checks(article, draft_body, rendered, ckg_view, type_def=type_def)

S7 stage function: ``harness.write.s7_write.run(ctx)``.
"""

from harness.write.render import render_article
from harness.write.structure_checks import run_structure_checks

__all__ = ["render_article", "run_structure_checks"]
