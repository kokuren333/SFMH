"""Shared helpers for the research stages S1-S3 and S5 (WP-M1-04)."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from harness import types as type_defs
from harness import util

SOURCE_TYPES = (
    "guideline", "sr_ma", "rct", "observational", "label", "pmda_safety", "pmda_review",
    "insurance", "society_commentary", "review", "textbook", "other",
)
# Free-text hints from the searcher -> source_type (or a tier-X kind from tiers.TYPE_RULES).
_HINTS = (
    (("blog", "ブログ"), "blog"),
    (("news", "ニュース", "press"), "news"),
    (("sns", "twitter", "social"), "sns"),
    (("まとめ", "aggregator", "commercial", "affiliate"), "aggregator"),
    (("pmda_safety", "safety", "安全性情報", "適正使用", "使用上の注意の改訂"), "pmda_safety"),
    (("pmda_review", "審査報告"), "pmda_review"),
    (("label", "添付文書", "package insert", "prescribing information"), "label"),
    (("insurance", "保険", "留意事項", "診療報酬"), "insurance"),
    (("sr_ma", "systematic", "meta-analysis", "meta analysis", "cochrane", "メタ解析", "系統的"), "sr_ma"),
    (("guideline", "ガイドライン", "診療指針", "recommendation", "診断基準", "criteria"), "guideline"),
    (("rct", "randomized", "randomised", "無作為", "ランダム化", "trial"), "rct"),
    (("observational", "cohort", "case-control", "コホート", "観察研究", "registry"), "observational"),
    (("society", "学会の解説", "commentary", "解説"), "society_commentary"),
    (("textbook", "教科書"), "textbook"),
    (("review", "総説", "レビュー"), "review"),
)
PRIMARY_TYPES = {"guideline", "sr_ma", "rct", "label", "pmda_safety", "pmda_review", "insurance"}
PAPER_TYPES = {"sr_ma", "rct", "observational", "review"}
# no_abstract (D-124): PubMed holds the citation only (no abstract) and the full text at the
# publisher (DOI) was not fetched; nothing is claimed about why it was not (not "paywalled").
UNREACHED_REASONS = {"paywalled", "member_only", "broken_link", "unsupported_format", "no_abstract"}
REACHABILITY = {"paywalled": "paywalled", "member_only": "member_only",
                "broken_link": "unreachable", "unsupported_format": "unreachable",
                "no_abstract": "unreachable"}

_JA_RE = re.compile(r"[぀-ヿ一-鿿]")
_YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_PMID_URL_RE = re.compile(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d{1,9})(?:/|$|\?)")
_PMID_TEXT_RE = re.compile(r"\bPMID\s*:?\s*(\d{1,9})\b", re.I)
_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.I)


def short_key(*parts: Any) -> str:
    """Stable memo-safe key from arbitrary parts."""
    return util.sha256_text("\x1f".join(str(p) for p in parts))[:16]


def now(ctx) -> str:
    clock = ctx.services.extra.get("now")
    if clock is None:
        return util.now_iso()
    return clock() if callable(clock) else str(clock)


def config(ctx) -> dict:
    return ctx.services.config


def load_type(ctx, type_id: str) -> dict:
    """One type definition; provisional types come from the job's data directory (WP-M2-03)."""
    type_defs.remember_data_dir(ctx.services.data_dir)
    if type_defs.is_provisional_id(type_id):
        return type_defs.load_provisional(type_id, ctx.services.data_dir, config=config(ctx))
    return type_defs.load_type(type_id, ctx.services.extra.get("types_dir"), config=config(ctx))


def load_types(ctx) -> dict[str, dict]:
    """Official definitions plus the provisional types stored under the data directory."""
    type_defs.remember_data_dir(ctx.services.data_dir)
    return type_defs.load_all_with_provisional(ctx.services.extra.get("types_dir"),
                                               data_dir=ctx.services.data_dir, config=config(ctx))


def ckg_store(services):
    if services.ckg is None:
        from harness.ckg import CKGStore
        services.ckg = CKGStore(Path(services.data_dir) / "ckg")
    return services.ckg


def ckg_view(ctx):
    from harness.ckg import CKGView
    return CKGView(ckg_store(ctx.services), Path(ctx.workspace) / "ckg_diff")


def diff_writer(ctx):
    from harness.ckg import DiffWriter
    return DiffWriter(ctx.workspace, base=ckg_store(ctx.services), now=lambda: now(ctx))


def ledger(services):
    """The job budget ledger (WP-M1-03). Shared file state under data/logs/budget/."""
    found = services.extra.get("budget_ledger")
    if found is None:
        from harness.models.budget import BudgetLedger
        found = BudgetLedger(services.data_dir, services.config)
        services.extra["budget_ledger"] = found
    return found


def self_metering(service) -> bool:
    """True when the searcher/fetcher consumes the budget itself (real WP-M1-03 services)."""
    return getattr(service, "budget", None) is not None


def completed_output(ctx, stage: str) -> dict | None:
    try:
        return ctx.outputs(stage)
    except KeyError:
        return None


def last_written_output(ctx, stage: str) -> dict | None:
    """The newest output file of a stage, even if the executor invalidated it (S5->S3 return)."""
    path = Path(ctx.workspace) / "stages" / stage / "output.json"
    try:
        return util.read_json(path)
    except (OSError, ValueError):
        return None


def model_call(ctx, role: str, prompt: str, *, input_text: str = "", schema: dict | None = None,
               variables: dict | None = None):
    models = ctx.services.models
    if models is None:
        from harness.errors import PermanentError
        raise PermanentError("no model runner configured")
    return models.call(role, prompt, input_text=input_text, schema=schema, job_id=ctx.job_id,
                       stage=ctx.stage, variables=variables or {})


# ---------------------------------------------------------------------------
# Source heuristics (deterministic; tiers come from harness.sources.tiers)
# ---------------------------------------------------------------------------

def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().rstrip(".")


def guess_source_type(hint: str = "", url: str = "", title: str = "") -> str:
    """source_type enum value, or a tier-X kind (blog/news/sns/aggregator)."""
    host = host_of(url)
    hint_l = (hint or "").casefold().strip()
    if hint_l in SOURCE_TYPES:
        return hint_l
    if host.endswith("pmda.go.jp"):
        text = f"{hint} {title} {url}".casefold()
        if "審査" in text or "review" in text:
            return "pmda_review"
        if "添付文書" in text or "iyakudetail" in text or "label" in text:
            return "label"
        return "pmda_safety"
    for haystack in (hint_l, f"{title}".casefold()):
        for needles, kind in _HINTS:
            if any(n.casefold() in haystack for n in needles):
                return kind
    if "pubmed.ncbi.nlm.nih.gov" in host:
        return "other"
    return "other"


def language_of(text: str) -> str:
    return "ja" if _JA_RE.search(text or "") else "en"


def jurisdiction_of(url: str, title: str = "", source_type: str = "") -> str:
    host = host_of(url)
    if host.endswith(".jp") or host == "jp":
        return "JP"
    if language_of(title) == "ja":
        # Japanese-language publications (e.g. a Japanese society on a .org host) are domestic.
        return "JP"
    if host.endswith(".gov") and "ncbi" not in host:
        return "US"
    if host.endswith(".eu") or "ema.europa" in host:
        return "EU"
    return "INTL"


def years_in(*texts: str) -> list[int]:
    out = []
    for text in texts:
        for m in _YEAR_RE.finditer(unicodedata.normalize("NFKC", text or "")):
            out.append(int(m.group(1)))
    return out


def latest_year(*texts: str) -> int | None:
    found = years_in(*texts)
    return max(found) if found else None


def paper_ids(url: str, snippet: str = "") -> dict:
    """PMID/DOI found in a hit's URL or snippet."""
    ids = {}
    m = _PMID_URL_RE.search(url or "") or _PMID_TEXT_RE.search(snippet or "")
    if m:
        ids["pmid"] = m.group(1)
    for text in (unquote(url or ""), snippet or ""):
        d = _DOI_RE.search(text)
        if d:
            doi = d.group(1).rstrip(".,;)")
            doi = re.sub(r"/(full|abstract|pdf|epdf|html|fulltext)$", "", doi, flags=re.I)
            ids["doi"] = doi
            break
    return ids


def fill(template: str, values: dict[str, str]) -> str:
    """Substitute {name} placeholders; unknown placeholders become empty."""
    out = re.sub(r"\{([a-z_]+)\}", lambda m: values.get(m.group(1), "") or "", template)
    return re.sub(r"\s+", " ", out).strip()


# ---------------------------------------------------------------------------
# Type-driven rules shared by S2/S3/S5 (WP-M2-01)
# ---------------------------------------------------------------------------

def job_includes_intervention(s1: dict, defn: dict) -> bool:
    """Whether this job handles an intervention (budget harm scope, REQ §6.5).

    Fixed by the type (`includes_intervention`) or, for types such as daily whose
    budget reserves harm only with an intervention, decided from S1's entities
    by the type's `intervention_detect.entity_types`.
    """
    if defn.get("includes_intervention"):
        return True
    detect = defn.get("intervention_detect") or {}
    kinds = set(detect.get("entity_types") or [])
    if not kinds:
        return bool(s1.get("includes_intervention"))
    if "drug" in kinds and s1.get("drug_involved"):
        return True
    return any(e.get("entity_type") in kinds for e in s1.get("entities", []))


def scope_asked(text: str, defn: dict) -> bool:
    """True when the question itself asks about the scope's guarded topics (insurance etc.)."""
    scope = type_defs.research_scope(defn)
    lowered = unicodedata.normalize("NFKC", text or "").casefold()
    return any(unicodedata.normalize("NFKC", k).casefold() in lowered for k in scope["asked_keywords"])


def off_topic_keyword(text: str, defn: dict) -> str | None:
    """The first off-topic keyword found in `text`, or None (LEDGER §5 PL-0 C)."""
    scope = type_defs.research_scope(defn)
    lowered = unicodedata.normalize("NFKC", text or "").casefold()
    for keyword in scope["off_topic_keywords"]:
        if unicodedata.normalize("NFKC", keyword).casefold() in lowered:
            return keyword
    return None
