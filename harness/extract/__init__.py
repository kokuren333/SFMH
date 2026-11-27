"""S4 extraction: claims, verbatim snippets, entities/aliases, double extraction (WP-M1-05).

    from harness.extract import run          # the S4 stage function: run(ctx) -> dict
    from harness.extract.double import compare
    from harness.extract.locate import locate, find_span
    from harness.extract.chunking import split_text
"""

from harness.extract.s4_extract import run

__all__ = ["run"]
