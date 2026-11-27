"""Stable token postings: no global article catalog or repartitioning step.

Each normalized term goes to its initial-character posting and each distinct
2-gram posting. Each posting has 16 fixed slug-hash buckets. A query reads only
the 16 buckets of its first 2-gram (one-character queries use the prefix posting)
and verifies the whole substring. Missing bucket files are empty postings.
"""

from collections import defaultdict

from harness import util
from .models import RenderedArticle

BUCKETS = "0123456789abcdef"


def posting_key(text: str) -> str:
    return "-".join(format(ord(char), "x") for char in text)


def term_keys(term: str) -> set[str]:
    if not term:
        return set()
    return {"p-" + posting_key(term[0])} | {
        "g-" + posting_key(term[i:i + 2]) for i in range(len(term) - 1)}


def query_paths(query: str) -> list[str]:
    query = util.normalize_for_search(query)
    if not query:
        return []
    key = ("p-" if len(query) == 1 else "g-") + posting_key(query[:2])
    return [f"search/{key}/{bucket}.json" for bucket in BUCKETS]


def build_index(articles: list[RenderedArticle]) -> dict[str, str]:
    postings = defaultdict(dict)
    for article in sorted(articles, key=lambda item: item.slug):
        by_key = defaultdict(set)
        for term in {util.normalize_for_search(entry["term"])
                     for entry in article.index_entries} | {
                         util.normalize_for_search(article.title)}:
            for key in term_keys(term):
                by_key[key].add(term)
            if term:
                by_key["t-" + article.article_type].add(term)
        bucket = util.sha256_text(article.slug)[0]
        for key, terms in sorted(by_key.items()):
            postings[f"search/{key}/{bucket}.json"][article.slug] = {
                "title": article.title, "url": f"a/{article.slug}/",
                "article_type": article.article_type,
                "hub_score": article.hub_score,
                "terms": sorted(terms),
            }
    return {path: util.canonical_json({"version": 1, "entries": entries})
            for path, entries in sorted(postings.items())}
