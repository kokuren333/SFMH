"""Deterministic provenance tiers. Ambiguous sources remain needs_review."""
from urllib.parse import urlsplit

# Known public publisher domains are source-classification rules, not deployment URLs.
DOMAIN_RULES = (
    {"domains": ("pmda.go.jp", "mhlw.go.jp"), "types": ("label", "pmda_safety", "pmda_review", "insurance", "guideline"), "tier": "A"},
    {"domains": ("cochranelibrary.com", "cochrane.org"), "types": ("sr_ma",), "tier": "A"},
    {"domains": ("pubmed.ncbi.nlm.nih.gov",), "types": ("rct", "sr_ma"), "tier": "A"},
    {"domains": ("neurology-jp.org", "minds.jcqhc.or.jp"), "types": ("guideline",), "tier": "A"},
    {"domains": ("x.com", "twitter.com", "facebook.com", "instagram.com", "note.com", "ameblo.jp"), "types": None, "tier": "X"},
)
TYPE_RULES = {
    "blog": "X", "news": "X", "sns": "X", "aggregator": "X", "commercial_summary": "X",
    "textbook": "B", "society_commentary": "B",
}


def classify_tier(source_type, url="", publisher="", *, verified_publisher=False, rules=DOMAIN_RULES):
    """Publisher identity must be verified explicitly for an unlisted primary host.

    `source_type` and publisher provenance are inputs from source records, not
    authority inferred just from a search snippet. Additional verified society
    domains can be supplied as data in `rules`.
    """
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    matched = [rule for rule in rules if any(host == d or host.endswith("." + d) for d in rule["domains"])]
    if TYPE_RULES.get(source_type) == "X" or any(r["tier"] == "X" for r in matched):
        return "X"
    for rule in matched:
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
