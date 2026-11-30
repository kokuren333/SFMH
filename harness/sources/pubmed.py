"""PubMed article pages read through NCBI E-utilities efetch (JOB_ORCH_SCALE_CONTENT, D-124).

Since 2026-11-27 at the latest, ``https://pubmed.ncbi.nlm.nih.gov/<pmid>/`` answers an
automated client with a JavaScript proof-of-work page ("Cookies must be enabled";
`[fetch.failure_page]` rule ``cookie_required``), so every PubMed abstract ended as
``fetch_error``. The harness does not solve that challenge (bot protection, F-1).
The same record is published for programs by NCBI's E-utilities, which the
bibliographic check already uses (``biblio.py``: esummary); efetch returns the
citation and the abstract as XML.

Only the record of the PMID in the URL is read: the source stays the PubMed page
(its URL, robots of pubmed.ncbi.nlm.nih.gov), the cached version is the efetch XML
with the text below. A record without an abstract (older papers such as
Teasdale & Jennett 1974, PMID 4136544) is not a document: it is reported as not
fetched (``pubmed_no_abstract``), never as an empty or citation-only source.

The XML is parsed with ElementTree (no external entities or DTDs are loaded).
Deterministic; no model call.
"""
from __future__ import annotations

import re
from urllib.parse import urlencode, urlsplit
import xml.etree.ElementTree as ET

EFETCH_ENDPOINT = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
CONTENT_TYPE = "text/xml"
_ARTICLE_PATH = re.compile(r"^/([1-9]\d{0,8})/?$")


class NoRecord(ValueError):
    """efetch returned no article for the PMID."""


class NoAbstract(ValueError):
    """The record has no abstract (citation only)."""


def article_pmid(url: str) -> str | None:
    """The PMID of a PubMed article page URL (``/<pmid>/``, any query), else None."""
    parts = urlsplit(url or "")
    if (parts.hostname or "").lower() != "pubmed.ncbi.nlm.nih.gov":
        return None
    match = _ARTICLE_PATH.match(parts.path or "")
    return match.group(1) if match else None


def efetch_url(pmid: str, tool: str, endpoint: str = EFETCH_ENDPOINT) -> str:
    if not re.fullmatch(r"[1-9]\d{0,8}", str(pmid)):
        raise ValueError("Invalid PMID")
    # No e-mail is sent (P-05: generic client identity only); `tool` is the configured name.
    return endpoint + "?" + urlencode({"db": "pubmed", "id": pmid, "retmode": "xml",
                                       "rettype": "abstract", "tool": tool})


def _text(node) -> str:
    return " ".join("".join(node.itertext()).split()) if node is not None else ""


def _year(article) -> str:
    for path in ("Journal/JournalIssue/PubDate/Year", "Journal/JournalIssue/PubDate/MedlineDate",
                 "ArticleDate/Year"):
        match = re.search(r"\b(1[89]\d{2}|20\d{2})\b", _text(article.find(path)))
        if match:
            return match.group(1)
    return ""


def _authors(article) -> str:
    names = []
    for author in article.findall("AuthorList/Author"):
        collective = _text(author.find("CollectiveName"))
        last, initials = _text(author.find("LastName")), _text(author.find("Initials"))
        name = collective or " ".join(x for x in (last, initials) if x)
        if name:
            names.append(name)
    return ", ".join(names)


def _record(raw: bytes, pmid: str):
    """(PubmedArticle, Article) of `pmid`; NoRecord / ValueError as in `parse`."""
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError("efetch answer is not well-formed XML") from exc
    if root.tag != "PubmedArticleSet":
        # e.g. <eFetchResult><ERROR>...</ERROR>: an interface error, not a missing record.
        raise ValueError(f"Unexpected efetch answer <{root.tag}>")
    for record in root.findall("PubmedArticle"):
        medline = record.find("MedlineCitation")
        if medline is not None and _text(medline.find("PMID")) == str(pmid) \
                and medline.find("Article") is not None:
            return record, medline.find("Article")
    raise NoRecord(f"No PubMed record {pmid}")


def citation(raw: bytes, pmid: str) -> dict:
    """Bibliographic fields of the record and whether it has an abstract (no exception for that)."""
    record, article = _record(raw, pmid)
    doi = ""
    for node in record.findall("PubmedData/ArticleIdList/ArticleId"):
        if node.get("IdType") == "doi":
            doi = _text(node)
            break
    for node in article.findall("ELocationID"):
        if not doi and node.get("EIdType") == "doi":
            doi = _text(node)
    issue = article.find("Journal/JournalIssue")
    sections = []
    for node in article.findall("Abstract/AbstractText"):
        body = _text(node)
        if body:
            label = (node.get("Label") or "").strip()
            sections.append(f"{label}: {body}" if label else body)
    return {"pmid": str(pmid),
            "title": _text(article.find("ArticleTitle")) or _text(article.find("VernacularTitle")),
            "journal": _text(article.find("Journal/Title")) or _text(article.find("Journal/ISOAbbreviation")),
            "year": _year(article), "doi": doi, "authors": _authors(article),
            "volume": _text(issue.find("Volume")) if issue is not None else "",
            "issue": _text(issue.find("Issue")) if issue is not None else "",
            "pages": _text(article.find("Pagination/MedlinePgn")),
            "abstract_sections": sections,
            "copyright": _text(article.find("Abstract/CopyrightInformation"))}


def parse(raw: bytes, pmid: str) -> tuple[str, dict]:
    """(text, metadata) of the record of `pmid` in an efetch XML answer.

    Raises NoRecord when the answer holds no article with that PMID, NoAbstract when
    the article has no abstract text, ValueError when the XML cannot be read.
    """
    c = citation(raw, pmid)
    if not c["abstract_sections"]:
        raise NoAbstract(f"PubMed record {pmid} has no abstract")
    year = c["year"]
    where = c["journal"] + (f". {year}" if year else "") + (f";{c['volume']}" if c["volume"] else "") + (
        f"({c['issue']})" if c["issue"] else "") + (f":{c['pages']}" if c["pages"] else "")
    ids = f"PMID: {pmid}" + (f"  DOI: {c['doi']}" if c["doi"] else "")
    lines = [c["title"], c["authors"], where, ids, "", "Abstract", *c["abstract_sections"]]
    if c["copyright"]:
        lines.append(c["copyright"])
    text = "\n".join(lines).strip()
    return text, {"page_count": None, "version_label": "", "published_date": year,
                  "pubmed_pmid": str(pmid), "doi": c["doi"], "retrieved_via": "ncbi_efetch"}
