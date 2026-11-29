"""Deterministic provenance tiers. Ambiguous sources remain needs_review.

D-90: publisher rules are grouped by publisher *kind* (national agencies,
Japanese medical societies, literature indexes, SR publishers, ...). Each kind
says which source types its hosts may vouch for and at which tier. The broad
publisher lists live in `config/sfmh.toml` (`[sources.publisher_kinds.*]`) and
are turned into rules by `rules_from_config`; `DOMAIN_RULES` below is the small
built-in core that also serves callers without a configuration (reception).

Rule shape: ``{"kind", "domains", "types", "tier", "requires_verified"}``.
* ``domains``: host suffixes (``example.org`` matches ``www.example.org``). An
  entry with a path (``www.ncbi.nlm.nih.gov/pmc/``) also requires the URL path
  to start with that prefix.
* ``types``: source types the host vouches for; ``None`` = any type (tier X).
* ``requires_verified``: the rule applies only after a bibliographic check
  (PMID/DOI resolved and the title matched). Used for hosts that carry anything
  (e.g. J-STAGE), so that the host alone never yields tier A.
"""
from urllib.parse import urlsplit

TIERS = ("A", "B", "X")
# Source types a publisher rule may name (harness.research.common.SOURCE_TYPES).
RULE_SOURCE_TYPES = (
    "guideline", "sr_ma", "rct", "observational", "label", "pmda_safety", "pmda_review",
    "insurance", "society_commentary", "review", "textbook", "other",
)
ANY_TYPE = "*"

# Known public publisher domains are source-classification rules, not deployment URLs.
DOMAIN_RULES = (
    {"kind": "jp_government", "domains": ("pmda.go.jp", "mhlw.go.jp"),
     "types": ("label", "pmda_safety", "pmda_review", "insurance", "guideline"), "tier": "A"},
    {"kind": "sr_publisher", "domains": ("cochranelibrary.com", "cochrane.org"), "types": ("sr_ma",), "tier": "A"},
    {"kind": "literature_index", "domains": ("pubmed.ncbi.nlm.nih.gov",), "types": ("rct", "sr_ma"), "tier": "A"},
    {"kind": "jp_medical_society", "domains": ("neurology-jp.org", "minds.jcqhc.or.jp"),
     "types": ("guideline",), "tier": "A"},
    {"kind": "sns_blog", "domains": ("x.com", "twitter.com", "facebook.com", "instagram.com", "note.com", "ameblo.jp"),
     "types": None, "tier": "X"},
)
TYPE_RULES = {
    "blog": "X", "news": "X", "sns": "X", "aggregator": "X", "commercial_summary": "X",
    "textbook": "B", "society_commentary": "B",
}


def _split_entry(entry):
    entry = str(entry).strip().lower()
    host, _, path = entry.partition("/")
    return host.rstrip("."), ("/" + path) if path else ""


def _entry_matches(entry, host, path):
    want_host, want_path = _split_entry(entry)
    if not want_host or not (host == want_host or host.endswith("." + want_host)):
        return False
    return not want_path or path.lower().startswith(want_path)


def rule_matches(rule, url):
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        return False
    return any(_entry_matches(d, host, parts.path or "/") for d in rule["domains"])


def rules_from_kinds(kinds):
    """Rules from `{kind_id: {label, tier, types, requires_verified, domains}}`.

    Raises ValueError on an invalid entry (the configuration loader turns it
    into a ConfigError). Kinds are emitted in sorted order: the outcome does
    not depend on table order because X always wins and A/B kinds only ever
    vouch for their own source types.
    """
    rules = []
    for kind_id in sorted(kinds):
        spec = kinds[kind_id]
        if not isinstance(spec, dict):
            raise ValueError(f"publisher kind {kind_id}: expected a table")
        tier = spec.get("tier")
        if tier not in TIERS:
            raise ValueError(f"publisher kind {kind_id}: tier must be one of {TIERS}")
        types = list(spec.get("types") or [])
        if not types:
            raise ValueError(f"publisher kind {kind_id}: types must not be empty")
        if ANY_TYPE in types:
            if types != [ANY_TYPE] or tier != "X":
                raise ValueError(f"publisher kind {kind_id}: '*' is only for a tier X kind on its own")
            types_value = None
        else:
            unknown = [t for t in types if t not in RULE_SOURCE_TYPES]
            if unknown:
                raise ValueError(f"publisher kind {kind_id}: unknown source types {unknown}")
            types_value = tuple(types)
        domains = []
        for entry in spec.get("domains") or []:
            host, _ = _split_entry(entry)
            if not host or "." not in host or any(c in host for c in " :@*?#"):
                raise ValueError(f"publisher kind {kind_id}: invalid domain {entry!r}")
            domains.append(str(entry).strip().lower())
        if not domains:
            raise ValueError(f"publisher kind {kind_id}: domains must not be empty")
        verified = spec.get("requires_verified", False)
        if not isinstance(verified, bool):
            raise ValueError(f"publisher kind {kind_id}: requires_verified must be a boolean")
        rules.append({"kind": kind_id, "domains": tuple(domains), "types": types_value,
                      "tier": tier, "requires_verified": verified})
    return tuple(rules)


def rules_from_config(config):
    """Publisher rules configured in `[sources.publisher_kinds]` (empty when absent)."""
    kinds = ((config or {}).get("sources") or {}).get("publisher_kinds") or {}
    return rules_from_kinds(kinds)


def classify_tier(source_type, url="", publisher="", *, verified_publisher=False, rules=DOMAIN_RULES):
    """Publisher identity must be verified explicitly for an unlisted primary host.

    `source_type` and publisher provenance are inputs from source records, not
    authority inferred just from a search snippet. Additional publisher kinds
    and domains are supplied as data in `rules` (see `rules_from_config`).
    """
    matched = [rule for rule in rules if rule_matches(rule, url)]
    if TYPE_RULES.get(source_type) == "X" or any(r["tier"] == "X" for r in matched):
        return "X"
    for rule in matched:
        if rule.get("requires_verified") and not verified_publisher:
            continue
        if rule["types"] is None or source_type in rule["types"]:
            return rule["tier"]
    if source_type in TYPE_RULES:
        return TYPE_RULES[source_type]
    if verified_publisher and publisher and source_type in {
            "guideline", "sr_ma", "rct", "label", "pmda_safety", "pmda_review", "insurance"}:
        return "A"
    if verified_publisher and publisher and source_type == "review":
        return "B"
    return "needs_review"


tier_for = classify_tier
