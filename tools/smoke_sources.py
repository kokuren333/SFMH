"""Manual live smoke, NOT part of unittest discovery.

Run from ROOT: .venv/Scripts/python.exe -I tools/smoke_sources.py
URLs default to the M0 endpoint log; override with --guideline-url / --pmda-url.
This command makes three model calls (one live search and two schema calls).
"""
from dataclasses import asdict
import argparse
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import util
from harness.config import load_config
from harness.models import BudgetLedger, ModelRunner
from harness.sources import Biblio, Fetcher, Searcher
from harness.sources.biblio import titles_match
from harness.sources.searcher import SEARCH_SCHEMA


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "config/sfmh.toml")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--guideline-url")
    parser.add_argument("--pmda-url")
    args = parser.parse_args(argv)
    config = load_config(args.config)
    data = args.data_dir
    endpoint_log = ROOT / "data/m0/endpoints/raw/_log.jsonl"
    import json
    endpoints = {r["name"]: r["url"] for r in (
        json.loads(line) for line in endpoint_log.read_text(encoding="utf-8").splitlines())} if endpoint_log.exists() else {}
    guideline = args.guideline_url or endpoints.get("neuro_pdf01")
    pmda = args.pmda_url or endpoints.get("pmda_menesit_html")
    if not guideline or not pmda:
        parser.error("Supply --guideline-url and --pmda-url, or preserve the M0 endpoint log")
    job_id = util.new_id("job")
    ledger = BudgetLedger(data, config)
    ledger.open(job_id, "cq", True)
    models = ModelRunner(config, data)
    biblio = Biblio(config, data)
    fetcher = Fetcher(config, data, budget=ledger)
    searcher = Searcher(models, ledger)
    report = {"job_id": job_id, "at": util.now_iso(), "checks": {}}
    output = data / "logs/m1/smoke_sources.json"

    def check(name, fn):
        started = time.monotonic()
        try:
            details = fn()
            report["checks"][name] = {"ok": True, "seconds": time.monotonic() - started, **details}
        except Exception as exc:
            report["checks"][name] = {"ok": False, "seconds": time.monotonic() - started,
                                      "error_type": type(exc).__name__}
        util.atomic_write_json(output, report)

    records = {}

    def lookup(kind, identifier):
        record = getattr(biblio, "lookup_" + kind)(identifier)
        assert record.found and record.title and record.year
        records[kind] = record
        if len(records) == 2:
            assert titles_match(records["pmid"].title, records["doi"].title)
        return asdict(record)

    def fetch(url, is_pdf):
        result = fetcher.fetch(url, job_id=job_id, stage="smoke", purpose="general")
        assert result.ok and result.text.strip()
        if is_pdf:
            assert "[[page 1]]" in result.text
        return {"source_version_id": result.source_version_id, "text_chars": len(result.text),
                "from_cache": result.from_cache}

    def search():
        hits = searcher.search("MDS clinical diagnostic criteria Parkinson disease 2015 Postuma PubMed",
                               job_id=job_id, stage="smoke")
        assert hits
        return {"hits": [asdict(h) for h in hits]}

    def structured(role):
        with tempfile.TemporaryDirectory(prefix="sfmh-smoke-prompts-") as directory:
            util.atomic_write_text(Path(directory) / "smoke.v1.md",
                                   'Return JSON with one hit: title MODEL_OK, url https://example.org/, '
                                   'snippet empty, source_hint smoke. Do not use tools.\n{{input_text}}\n')
            schema_models = ModelRunner(config, data, prompts_dir=directory)
            result = schema_models.call(role, "smoke", schema=SEARCH_SCHEMA,
                                        job_id=job_id, stage="smoke", web_search=False)
        assert result.output["hits"]
        return {k: v for k, v in asdict(result).items() if k != "output"}

    check("pmid", lambda: lookup("pmid", "26474316"))
    check("doi", lambda: lookup("doi", "10.1002/mds.26424"))
    check("guideline_pdf", lambda: fetch(guideline, True))
    check("pmda_html", lambda: fetch(pmda, False))
    check("codex_web", search)
    # Defaults resolve classify -> Luna; write -> Haiku through configuration.
    check("luna_schema", lambda: structured("classify"))
    check("haiku_schema", lambda: structured("write"))
    report["budget"] = ledger.report(job_id)
    report["ok"] = all(c["ok"] for c in report["checks"].values())
    util.atomic_write_json(output, report)
    print(str(output))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    util.utf8_stdio()
    raise SystemExit(main())
