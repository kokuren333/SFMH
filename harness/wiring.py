"""Construct real services for the worker and CLI (orchestrator-owned).

Tests build `Services` with fakes directly; production code calls
`build_services()` once per process.
"""

from __future__ import annotations

from pathlib import Path

from harness import util
from harness.config import load_config
from harness.services import Services

DEFAULT_CONFIG = util.ROOT / "config" / "sfmh.toml"


def usage_limit_flag(data_dir: Path) -> Path:
    """File whose presence tells the worker to stop taking new jobs (R-15-4)."""
    return Path(data_dir) / "locks" / "usage_limit.flag"


def build_services(config: dict | None = None, data_dir: Path | str | None = None) -> Services:
    from harness.ckg.store import CKGStore
    from harness.models import BudgetLedger, ModelRunner
    from harness.sources import Biblio, Fetcher, Searcher, SourceCache

    config = config or load_config(DEFAULT_CONFIG)
    data_dir = Path(data_dir or (util.ROOT / "data")).resolve()

    def on_usage_limit(job_id):
        flag = usage_limit_flag(data_dir)
        util.atomic_write_json(flag, {"job_id": job_id, "at": util.now_iso()})

    models = ModelRunner(config, data_dir, on_usage_limit=on_usage_limit)
    ledger = BudgetLedger(data_dir, config)
    cache = SourceCache(data_dir)
    fetcher = Fetcher(config, data_dir, cache=cache, budget=ledger)
    searcher = Searcher(models, ledger)
    biblio = Biblio(config, data_dir)
    ckg = CKGStore(data_dir / "ckg")
    site_dir = (util.ROOT / config["site"]["build"]["repo_dir"]).resolve()
    return Services(config=config, data_dir=data_dir, models=models, searcher=searcher,
                    fetcher=fetcher, biblio=biblio, cache=cache, ckg=ckg,
                    site_dir=site_dir, extra={"budget": ledger})
