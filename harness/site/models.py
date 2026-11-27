"""Public renderer/builder hand-off records (M1_CONTRACTS section 4)."""

from dataclasses import dataclass, field

from harness.errors import PermanentError


@dataclass
class RenderedArticle:
    slug: str
    title: str
    article_type: str
    pages: dict[str, str]
    index_entries: list[dict[str, str]]
    updated: str
    input_hash: str
    hub_score: float = 0


@dataclass
class BuildReport:
    written: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    seconds: float = 0
    sizes: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def written_count(self) -> int:
        return len(self.written)

    @property
    def deleted_count(self) -> int:
        return len(self.deleted)

    @property
    def unchanged_count(self) -> int:
        return len(self.unchanged)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict:
        from dataclasses import asdict
        return dict(asdict(self), written_count=self.written_count,
                    deleted_count=self.deleted_count,
                    unchanged_count=self.unchanged_count, ok=self.ok)


class BuildError(PermanentError):
    """A site-wide safety failure; no output has been installed."""

