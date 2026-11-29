"""Service interfaces shared across WPs (docs/M1_CONTRACTS.md §4).

These Protocols are the only coupling between components. Real implementations
live in their WP packages; tests substitute fakes (R-16-5). Do not add
behaviour here — only shapes. Changing a shape requires the orchestrator.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Literal, Protocol

Purpose = Literal["efficacy", "harm", "general"]


# ---------------------------------------------------------------------------
# Model runner (WP-M1-03)
# ---------------------------------------------------------------------------

@dataclass
class ModelResult:
    output: Any                 # parsed JSON when a schema was given, else str
    role: str
    model_id: str
    family: str
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    attempts: int = 1
    prompt_version: str = ""


class ModelRunner(Protocol):
    def call(self, role: str, prompt: str, *, input_text: str = "",
             schema: dict | None = None, job_id: str | None = None,
             stage: str | None = None, web_search: bool = False,
             variables: dict[str, str] | None = None) -> ModelResult:
        """`prompt` is a prompt name under prompts/ (e.g. "extract_claims").

        `input_text` is untrusted data and is passed delimited (D-22).
        Raises ModelError subclasses (see harness.models) on failure.
        """


# ---------------------------------------------------------------------------
# Searcher / fetcher / bibliographic lookup / cache (WP-M1-03)
# ---------------------------------------------------------------------------

@dataclass
class SearchHit:
    title: str
    url: str
    snippet: str = ""
    source_hint: str = ""       # e.g. "guideline", "rct", "label" (free text from searcher)


class Searcher(Protocol):
    def search(self, query: str, *, job_id: str, stage: str,
               purpose: Purpose = "general") -> list[SearchHit]: ...


@dataclass
class FetchResult:
    url: str
    ok: bool
    status: int | None
    source_version_id: str | None   # cache entry (content-addressed) when ok
    text: str = ""                  # extracted text (UTF-8); "" when not ok
    content_type: str = ""
    from_cache: bool = False        # cache reuse does not count as a fetch (R-6-17)
    reason: str = ""                # when not ok: paywalled|member_only|broken_link|unsupported_format|robots|error
    detail: str = ""                # when not ok: finer cause, e.g. "failure_page:cookie_required" (D-91)


class Fetcher(Protocol):
    def fetch(self, url: str, *, job_id: str, stage: str,
              purpose: Purpose = "general") -> FetchResult: ...


@dataclass
class BiblioRecord:
    found: bool
    title: str = ""
    year: str = ""
    journal: str = ""
    pmid: str = ""
    doi: str = ""
    retracted: bool = False
    raw: dict = field(default_factory=dict)


class Biblio(Protocol):
    def lookup_pmid(self, pmid: str) -> BiblioRecord: ...
    def lookup_doi(self, doi: str) -> BiblioRecord: ...


class SourceCache(Protocol):
    def get_text(self, source_version_id: str) -> str | None: ...
    def get_meta(self, source_version_id: str) -> dict | None: ...
    def lookup_url(self, url: str) -> str | None: ...


# ---------------------------------------------------------------------------
# Container passed to stages
# ---------------------------------------------------------------------------

@dataclass
class Services:
    config: dict
    data_dir: Path
    models: ModelRunner | None = None
    searcher: Searcher | None = None
    fetcher: Fetcher | None = None
    biblio: Biblio | None = None
    cache: SourceCache | None = None
    ckg: Any = None             # harness.ckg.store.CKGStore
    site_dir: Path | None = None
    extra: dict = field(default_factory=dict)
