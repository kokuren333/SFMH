"""Builders for S4 tests: a temp data dir with CKG store, source cache, job diff, fake ctx, scripted runner."""

from __future__ import annotations

import copy
import tempfile
import threading
from pathlib import Path

from harness import util
from harness.ckg import CKGStore, DiffWriter
from harness.config import load_config
from harness.models.jsonschema_lite import validate
from harness.services import ModelResult, Services
from harness.sources.cache import SourceCache

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent
NOW = "2026-11-27T12:00:00+09:00"
JOB = "job_00000000000000e5"
PAPER = (FIXTURES / "paper_trial_x.txt").read_text(encoding="utf-8")

ITT_SENTENCE = ("In the intention-to-treat population, the primary outcome occurred in 120 of 1000 patients "
                "(12.0%) in the drug A group and 160 of 1000 patients (16.0%) in the placebo group "
                "(hazard ratio 0.75; 95% CI 0.61 to 0.92).")
ARD_SENTENCE = "The absolute risk difference was -4.0 percentage points (95% CI -6.9 to -1.1)."
PP_SENTENCE = "In the per-protocol population, the hazard ratio was 0.68 (95% CI 0.54 to 0.86)."
SUB_SENTENCE = ("In the prespecified subgroup of patients aged 75 years or older, the hazard ratio was 0.91 "
                "(95% CI 0.65 to 1.27).")


class Crash(Exception):
    """Simulated process death at a checkpoint."""


class FakeCtx:
    """StageContext stand-in with the real memo/checkpoint semantics (file memo, lock around fn)."""

    def __init__(self, workspace: Path, services: Services, *, s1: dict | None = None,
                 crash_at_checkpoint: int | None = None):
        self.job_id = workspace.name
        self.stage = "S4"
        self.workspace = workspace
        self.services = services
        self.input = {}
        self._s1 = s1
        self.crash_at = crash_at_checkpoint
        self.checkpoints = 0
        self._lock = threading.RLock()

    def outputs(self, stage):
        if stage == "S1" and self._s1 is not None:
            return self._s1
        raise KeyError(stage)

    def memo(self, key, fn):
        path = self.workspace / "stages" / self.stage / "memo" / f"{key}.json"
        with self._lock:
            if path.exists():
                return util.read_json(path)["value"]
            value = fn()
            util.atomic_write_json(path, {"generation": 1, "value": value})
            return value

    def checkpoint(self, name):
        assert name == "mid"
        self.checkpoints += 1
        if self.crash_at is not None and self.checkpoints >= self.crash_at:
            raise Crash(name)


class RouterRunner:
    """Scripted model runner: `handler(role, prompt, input_text, variables) -> output` (thread-safe)."""

    FAMILIES = {"extract": ("gpt-6-luna", "luna"), "second_extract": ("claude-haiku-5-5", "haiku")}

    def __init__(self, handler, families=None):
        self.handler = handler
        self.calls = []
        self.families = dict(self.FAMILIES, **(families or {}))
        self._lock = threading.Lock()

    def call(self, role, prompt, *, input_text="", schema=None, job_id=None, stage=None,
             web_search=False, variables=None):
        with self._lock:
            self.calls.append(dict(role=role, prompt=prompt, input_text=input_text,
                                   variables=copy.deepcopy(variables), job_id=job_id, stage=stage))
        output = copy.deepcopy(self.handler(role, prompt, input_text, variables or {}))
        if isinstance(output, BaseException):
            raise output
        if schema is not None:
            validate(output, schema)
        model_id, family = self.families[role]
        return ModelResult(output, role, model_id, family, prompt_version=prompt + ".v1")

    def count(self, role=None, prompt=None, contains=None):
        return sum(1 for c in self.calls if (role is None or c["role"] == role)
                   and (prompt is None or c["prompt"] == prompt)
                   and (contains is None or contains in c["input_text"]))


# ---------------------------------------------------------------------------
# model output builders (must satisfy harness/extract/schemas/extract_claims.json)
# ---------------------------------------------------------------------------

def ent(name_ja, role, etype="drug", name_en=None, aliases=()):
    return {"name_ja": name_ja, "name_en": name_en, "entity_type": etype, "role": role,
            "aliases": [{"text": t, "alias_type": k} for t, k in aliases]}


DRUG_A = ent("ドラッグA", "intervention", "drug", "drug A")
PLACEBO = ent("プラセボ", "comparator", "drug", "placebo")
OUTCOME = ent("主要複合エンドポイント", "outcome", "concept", "primary composite outcome")


def misread(**kw):
    base = {"subgroup": "全体", "analysis_set": "ITT", "superiority": "superiority",
            "noninferiority_margin": "not_applicable", "relative_or_absolute": "relative",
            "endpoint_kind": "clinical", "prespecified": "prespecified", "interim": "final"}
    base.update(kw)
    return base


def numeric(measure, value, lo, hi, *, analysis_set="ITT", unit=None, population="慢性心疾患の成人",
            arms=(), stage=None, source_expression=None, conversion=None, quantities=()):
    return {"measure": measure, "value": value, "ci_low": lo, "ci_high": hi, "ci_level": 95,
            "unit": unit, "follow_up": None, "arms": list(arms), "population": population,
            "outcome": "主要複合エンドポイント", "intervention": "ドラッグA", "comparison": "プラセボ",
            "analysis_set": analysis_set,
            # D-67 (extract_claims.v2): stage, source wording of a conversion, labelled quantities
            "stage": stage, "source_expression": source_expression, "conversion": conversion,
            "quantities": list(quantities)}


def claim(text, claim_type="key_number", *, snippets=(), entities=(DRUG_A, PLACEBO, OUTCOME), num=None,
          mis=None, decisive=False, severe=False, jurisdiction="INTL", rec=None, crit=None, ja=None,
          secondary=False, certainty=None, snippet_type="body"):
    return {
        "text": text, "claim_type": claim_type, "entities": list(entities),
        "snippets": [{"text": s, "snippet_type": snippet_type, "locator_hint": None} for s in snippets],
        "certainty": certainty or {"level": "moderate", "origin": "harness", "note": "単一 RCT"},
        "jurisdiction": jurisdiction, "population": "慢性心疾患の成人",
        "numeric": num, "misread": mis, "recommendation": rec, "japan_applicability": ja,
        "decisive": decisive, "severe": severe, "criteria_item": crit, "secondary_report": secondary,
    }


def itt_claim(value=0.75, lo=0.61, hi=0.92, *, snippet=ITT_SENTENCE, analysis_set="ITT", decisive=True):
    return claim(f"TRIAL-X の ITT 解析でドラッグAは主要複合エンドポイントのハザード比を低下させた。",
                 snippets=[snippet], num=numeric("HR", value, lo, hi, analysis_set=analysis_set,
                                                 arms=[{"label": "ドラッグA", "events": 120, "total": 1000,
                                                        "rate": 12.0},
                                                       {"label": "プラセボ", "events": 160, "total": 1000,
                                                        "rate": 16.0}]),
                 mis=misread(analysis_set=analysis_set), decisive=decisive)


def second(value, lo, hi, *, measure="hazard ratio", analysis_set="ITT", snippet=None, unit=None, found=True):
    return {"found": found, "measure": measure, "value": value, "ci_low": lo, "ci_high": hi,
            "ci_level": 95, "unit": unit, "analysis_set": analysis_set, "snippet": snippet}


# ---------------------------------------------------------------------------
# environment
# ---------------------------------------------------------------------------

class Env:
    """Temp data dir with CKG store, cache, config and one job workspace."""

    def __init__(self, testcase, *, config=None):
        self.temp = tempfile.TemporaryDirectory(prefix="sfmh-extract-")
        testcase.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / "data"
        self.config = config or load_config(ROOT / "config" / "sfmh.toml")
        self.store = CKGStore(self.data / "ckg", now=NOW)
        self.cache = SourceCache(self.data, now=lambda: NOW)
        self.job_dir = self.data / "jobs" / JOB
        self.job_dir.mkdir(parents=True)
        self.writer = DiffWriter(self.job_dir, base=self.store, now=NOW)

    def add_source(self, text, *, name="trialx", tier="A", source_type="rct", jurisdiction="INTL",
                   title="TRIAL-X trial report"):
        url = f"https://example.org/{name}"
        raw = text.encode("utf-8")
        sv_id = self.cache.put(url, raw, text, retrieved_at=NOW)
        src = {"id": util.new_id("source", url), "record_type": "source", "schema_version": 1,
               "source_type": source_type, "title": title, "publisher": "Example Journal",
               "tier": tier, "jurisdiction": jurisdiction, "language": "en",
               "identifiers": {"url": url}, "reachability": "open"}
        sv = {"id": sv_id, "record_type": "source_version", "schema_version": 1, "source_id": src["id"],
              "version_label": "2025", "published_date": "2025-01-01", "retrieved_at": NOW,
              "content_hash": util.sha256_bytes(raw), "cache_ref": sv_id,
              "freshness": {"state": "verified_latest", "checked_at": NOW, "successor_id": None}}
        self.writer.add(src)
        self.writer.add(sv)
        return src, sv

    def canonical_entity(self, name_ja, name_en=None, etype="drug", aliases=()):
        """Merge one entity into the canonical CKG through another job's diff."""
        rec = {"id": util.new_id("entity"), "record_type": "entity", "schema_version": 1,
               "entity_type": etype, "name_ja": name_ja, "name_en": name_en, "codes": {},
               "aliases": [{"text": t, "alias_type": k, "origin": {"job_id": None, "source_id": None},
                            "added_at": NOW} for t, k in aliases],
               "same_as_candidates": []}
        other = DiffWriter(self.data / "jobs" / "job_00000000000000f0", base=self.store, now=NOW)
        other.add(rec)
        self.store.merge(other.dir, self.cache.get_text, now=NOW)
        return rec

    def services(self, runner, **extra):
        return Services(config=self.config, data_dir=self.data, models=runner, cache=self.cache,
                        ckg=self.store, extra=dict({"now": NOW}, **extra))

    def ctx(self, runner, *, s1=None, crash_at_checkpoint=None, **extra):
        return FakeCtx(self.job_dir, self.services(runner, **extra), s1=s1,
                       crash_at_checkpoint=crash_at_checkpoint)

    def diff(self, record_type):
        return {r["id"]: r for r in DiffWriter(self.job_dir, base=self.store).iter(record_type)}

    def claims(self):
        return list(self.diff("claim").values())
