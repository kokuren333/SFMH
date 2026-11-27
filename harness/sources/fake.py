"""Offline source services returning the shared dataclasses."""
from copy import deepcopy

from harness.services import BiblioRecord, FetchResult, SearchHit


class FakeSearcher:
    def __init__(self, hits=None):
        self.hits, self.calls = hits or {}, []

    def search(self, query, *, job_id, stage, purpose="general"):
        self.calls.append(dict(query=query, job_id=job_id, stage=stage, purpose=purpose))
        return [deepcopy(h) if isinstance(h, SearchHit) else SearchHit(**h) for h in self.hits.get(query, [])]


class FakeFetcher:
    def __init__(self, results=None):
        self.results, self.calls = results or {}, []

    def fetch(self, url, *, job_id, stage, purpose="general"):
        self.calls.append(dict(url=url, job_id=job_id, stage=stage, purpose=purpose))
        value = self.results.get(url, FetchResult(url, False, 404, None, reason="broken_link"))
        return deepcopy(value) if isinstance(value, FetchResult) else FetchResult(**value)


class FakeBiblio:
    def __init__(self, pmids=None, dois=None):
        self.pmids, self.dois, self.calls = pmids or {}, dois or {}, []

    def _lookup(self, kind, identifier, values):
        self.calls.append((kind, identifier))
        value = values.get(identifier, BiblioRecord(False))
        return deepcopy(value) if isinstance(value, BiblioRecord) else BiblioRecord(**value)

    def lookup_pmid(self, pmid):
        return self._lookup("pmid", pmid, self.pmids)

    def lookup_doi(self, doi):
        return self._lookup("doi", doi, self.dois)
