"""A temporary data directory that runs jobs through the real stage registry (WP-M2-11).

Real S0-S10 (``harness.pipeline.build_pipeline``) with the real job DB, executor,
worker, CKG store and source cache; only the outside world is fake: the model
(``runner.E2ERunner``), the searcher, the fetcher (it stores the recorded body in the
real cache, as the real fetcher does) and the bibliographic lookup. Publication
(S11) is out of scope: a job stops at BUILT, and a worker's S11 is a stand-in.
"""

from __future__ import annotations

import copy
import json
import tempfile
from pathlib import Path

from harness import util
from harness.ckg import CKGStore
from harness.config import load_config
from harness.jobs import JobDB, Worker
from harness.jobs.executor import Executor
from harness.jobs.intake import submit_checked
from harness.pipeline import build_pipeline
from harness.services import FetchResult, Services
from harness.sources.cache import SourceCache
from harness.sources.fake import FakeBiblio, FakeSearcher

from .runner import E2ERunner

NOW = "2026-11-27T12:00:00+09:00"
CONFIG = load_config(util.ROOT / "config" / "sfmh.toml")


class CachingFetcher:
    """Fake fetcher: a recorded body is put into the real source cache (like the real fetcher)."""

    def __init__(self, cache: SourceCache):
        self.cache = cache
        self.texts: dict[str, str] = {}
        self.calls: list[dict] = []

    def fetch(self, url, *, job_id, stage, purpose="general"):
        self.calls.append({"url": url, "job_id": job_id, "stage": stage, "purpose": purpose})
        text = self.texts.get(url)
        if text is None:
            return FetchResult(url, False, 404, None, reason="broken_link")
        sv_id = self.cache.put(url, text.encode("utf-8"), text, content_type="text/html", retrieved_at=NOW)
        return FetchResult(url, True, 200, sv_id, text, "text/html")


def _stub_s11(ctx):
    return {"skipped": "wp_m2_11: publication is out of scope"}


def pipeline_until_s10(services) -> list:
    """The real registry; S11 is replaced (a job built by S10 is not published here)."""
    return [(name, _stub_s11 if name == "S11" else fn) for name, fn in build_pipeline(services)]


class E2EWorld:
    def __init__(self, test, *, now=NOW):
        tmp = tempfile.TemporaryDirectory(prefix="sfmh-m2e2e-")
        test.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "data"
        self.dir.mkdir()
        self.db = JobDB(self.dir, clock=lambda: now)
        self.store = CKGStore(self.dir / "ckg", now=now)
        self.cache = SourceCache(self.dir, now=lambda: now)
        self.models = E2ERunner()
        self.searcher = FakeSearcher({})
        self.fetcher = CachingFetcher(self.cache)
        self.biblio = FakeBiblio({}, {})
        self.services = Services(config=CONFIG, data_dir=self.dir, models=self.models, searcher=self.searcher,
                                 fetcher=self.fetcher, biblio=self.biblio, cache=self.cache, ckg=self.store,
                                 extra={"now": now, "job_db": self.db})
        self.pipeline = pipeline_until_s10(self.services)

    # -- material ---------------------------------------------------------------
    def add_material(self, case: dict) -> None:
        for query, hits in case["hits"].items():
            self.searcher.hits.setdefault(query, [])
            self.searcher.hits[query] += [h for h in copy.deepcopy(hits) if h not in self.searcher.hits[query]]
        self.fetcher.texts.update(case["texts"])
        self.biblio.pmids.update(copy.deepcopy(case.get("biblio", {}).get("pmids") or {}))
        self.biblio.dois.update(copy.deepcopy(case.get("biblio", {}).get("dois") or {}))

    def submit(self, case: dict, *, text=None, message_id=None) -> dict:
        """Untyped intake (no ``type``) with the duplicate check, as the entrance does."""
        self.add_material(case)
        out = submit_checked(self.db, text or case["text"], config=CONFIG, ckg=self.store, message_id=message_id)
        if out["job_id"]:
            self.models.assign(out["job_id"], case)
        return out

    # -- running ----------------------------------------------------------------
    def executor(self) -> Executor:
        return Executor(self.db, self.pipeline, self.services, sleep=lambda s: None, retry_delay=lambda r: 0)

    def run_job(self, job_id: str) -> dict:
        """S0 .. S10 for one job (the executor stops at BUILT)."""
        job = self.db.claim("wp-m2-11", job_id=job_id)
        assert job is not None, job_id
        self.executor().execute(job)
        return self.db.get(job_id)

    def worker(self, parallel: int) -> Worker:
        return Worker(self.db, self.pipeline, self.services, sleep=lambda s: None, retry_delay=lambda r: 0,
                      parallel=parallel)

    # -- reading ----------------------------------------------------------------
    def workspace(self, job_id: str) -> Path:
        return self.db.workspace(job_id)

    def output(self, job_id: str, stage: str) -> dict:
        return util.read_json(self.workspace(job_id) / "stages" / stage / "output.json")

    def diff(self, job_id: str, record_type: str) -> list[dict]:
        folder = self.workspace(job_id) / "ckg_diff" / record_type
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))] \
            if folder.exists() else []

    def article(self, job_id: str) -> dict:
        return self.diff(job_id, "article")[0]

    def rendered(self, job_id: str) -> dict:
        return util.read_json(self.workspace(job_id) / self.output(job_id, "S10")["render"])

    def events(self, job_id: str, kind: str) -> list[dict]:
        return [json.loads(e["data"]) for e in self.db.events(job_id) if e["kind"] == kind]

    # -- publication stand-in (S11 is out of scope) ---------------------------------
    def publish_stand_in(self, job_id: str) -> dict:
        """Merge the built job's CKG diff, mark its article published and the job DONE.

        Stands in for S11 so a later job can meet the article (duplicate merge, R-10-12).
        """
        self.store.merge(self.workspace(job_id) / "ckg_diff", self.cache.get_text, now=NOW)
        article = self.store.get("article", self.article(job_id)["id"])
        article = dict(article, status="published")
        util.atomic_write_json(self.store._record_path("article", article["id"]), article)
        self.store.rebuild_indexes()
        with self.db.transaction() as conn:
            conn.execute("UPDATE jobs SET state='DONE' WHERE id=?", (job_id,))
        return article

