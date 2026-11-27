"""Cached public metadata lookups; bibliographic identity is never model-derived."""
from dataclasses import asdict
from difflib import SequenceMatcher
import html
from pathlib import Path
import re
import unicodedata
from urllib import error, parse, request

from harness import util
from harness.errors import TransientError
from harness.models.slots import FileMutex
from harness.services import BiblioRecord
from .fetcher import HostLimiter

DEFAULT_ENDPOINTS = {
    "pmid": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
    "doi": "https://api.crossref.org/works/",
}


def _title(text):
    text = html.unescape(unicodedata.normalize("NFKC", text)).casefold()
    return " ".join(re.findall(r"[^\W_]+", text, re.UNICODE))


def titles_match(a, b):
    left, right = _title(a), _title(b)
    if not left or not right:
        return False
    if left == right or left.replace(" ", "") == right.replace(" ", ""):
        return True
    if re.findall(r"\d+", left) != re.findall(r"\d+", right):
        return False
    la, rb = set(left.split()), set(right.split())
    # A high overlap is allowed for long titles, but not contradictory polarity.
    if (la ^ rb) & {"not", "no", "without", "versus", "vs"}:
        return False
    if min(len(la), len(rb)) >= 5 and len(la & rb) / len(la | rb) >= 0.9:
        return True
    # A search hit often shows the verified title without its subtitle or a
    # trailing group author ("...: a randomised trial", ". Parkinson Study
    # Group."). Accept a whole-word prefix of a long title when the missing
    # tail carries no numbers (checked above) and no polarity words (PL-0).
    short, long_ = sorted((left.split(), right.split()), key=len)
    if len(short) >= 8 and long_[:len(short)] == short:
        if not set(long_[len(short):]) & {"not", "no", "without", "versus", "vs"}:
            return True
    return min(len(left), len(right)) >= 30 and SequenceMatcher(None, left, right).ratio() >= 0.97


def _notices(message):
    retracted, corrected = False, False
    for name in ("update-to", "updated-by"):
        values = message.get(name, [])
        if isinstance(values, dict):
            values = [values]
        for value in values:
            kind = str(value.get("type", "")).casefold()
            retracted |= "retract" in kind or "withdraw" in kind
            corrected |= "correct" in kind or "errat" in kind
    for key, value in (message.get("relation") or {}).items():
        if value:
            retracted |= "retract" in key.casefold() or "withdraw" in key.casefold()
            corrected |= "correct" in key.casefold() or "errat" in key.casefold()
    return retracted, corrected


class Biblio:
    def __init__(self, config, data_dir, *, opener=request.urlopen, endpoints=None):
        self.config = config["fetch"]
        self.root = Path(data_dir) / "cache" / "biblio"
        self.opener = opener
        self.endpoints = {**DEFAULT_ENDPOINTS, **(endpoints or {})}
        self.limiter = HostLimiter(data_dir, max(1 / 3, self.config["per_host_interval_seconds"]))

    def _lookup(self, kind, identifier, url, decode):
        path = self.root / (kind + "-" + util.sha256_text(identifier) + ".json")
        with FileMutex(path.with_suffix(".lock")):
            if path.exists():
                return BiblioRecord(**util.read_json(path))
            self.limiter.wait(url)
            req = request.Request(url, headers={"User-Agent": self.config["user_agent"], "Accept": "application/json"})
            try:
                with self.opener(req, timeout=self.config["timeout_seconds"]) as response:
                    raw = response.read(self.config["max_bytes"] + 1)
                    if len(raw) > self.config["max_bytes"]:
                        raise TransientError("Bibliography response too large")
                    import json
                    record = decode(json.loads(raw))
            except error.HTTPError as exc:
                if exc.code != 404:
                    exc.close()
                    raise TransientError("Bibliography HTTP failure") from None
                exc.close()
                record = BiblioRecord(False)
            except (OSError, ValueError, KeyError, TypeError, IndexError):
                raise TransientError("Bibliography lookup failed") from None
            util.atomic_write_json(path, asdict(record))
            return record

    def lookup_pmid(self, pmid):
        pmid = str(pmid).strip()
        if not re.fullmatch(r"[1-9]\d*", pmid):
            raise ValueError("Invalid PMID")
        url = self.endpoints["pmid"] + "?" + parse.urlencode({
            "db": "pubmed", "id": pmid, "retmode": "json", "tool": self.config["ncbi_tool"]})

        def decode(payload):
            if "error" in payload:
                raise ValueError("NCBI endpoint error")
            item = payload.get("result", {}).get(pmid)
            if not item or "error" in item:
                return BiblioRecord(False, pmid=pmid)
            doi = next((x["value"] for x in item.get("articleids", []) if x.get("idtype") == "doi"), "")
            year = re.search(r"\b\d{4}\b", item.get("pubdate", ""))
            retracted = "retracted publication" in {x.casefold() for x in item.get("pubtype", [])}
            return BiblioRecord(True, html.unescape(item.get("title", "")), year[0] if year else "",
                                item.get("fulljournalname") or item.get("source", ""), pmid, doi,
                                retracted, item)

        return self._lookup("pmid", pmid, url, decode)

    def lookup_doi(self, doi):
        doi = parse.unquote(str(doi).strip())
        doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", doi, flags=re.I).lower()
        if not re.fullmatch(r"10\.\d{4,9}/\S+", doi):
            raise ValueError("Invalid DOI")
        url = self.endpoints["doi"].rstrip("/") + "/" + parse.quote(doi, safe="")

        def decode(payload):
            if payload.get("status") not in (None, "ok"):
                raise ValueError("Crossref endpoint error")
            item = payload.get("message", {})
            if not item:
                return BiblioRecord(False, doi=doi)
            dates = item.get("issued", {}).get("date-parts", [[]])
            year = str(dates[0][0]) if dates and dates[0] else ""
            retracted, corrected = _notices(item)
            metadata = {**item, "correction_detected": corrected}
            return BiblioRecord(True, html.unescape((item.get("title") or [""])[0]), year,
                                (item.get("container-title") or [""])[0], doi=doi,
                                retracted=retracted, raw=metadata)

        return self._lookup("doi", doi, url, decode)
