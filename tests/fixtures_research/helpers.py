"""Offline harness for the research stage tests: fake ctx, prompt-keyed fake model, fake S4."""

from __future__ import annotations

import copy
import json
import re
from collections import deque
from pathlib import Path

from harness import util
from harness.config import load_config
from harness.models.jsonschema_lite import validate
from harness.models.prompts import PromptStore
from harness.services import ModelResult, Services
from harness.sources.fake import FakeBiblio, FakeFetcher, FakeSearcher

from . import data

CONFIG = load_config(util.ROOT / "config" / "sfmh.toml")


class SimulatedCrash(Exception):
    """Stands in for os._exit at a checkpoint (SFMH_FAULT) inside a unit test."""


class FakeCtx:
    """Mimics harness.jobs.executor.StageContext closely enough for stage functions."""

    def __init__(self, data_dir: Path, job_id: str, input_payload: dict, services: Services):
        self.job_id = job_id
        self.workspace = Path(data_dir) / "jobs" / job_id
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.input = input_payload
        self.services = services
        self.stage = None
        self.generation = {}
        self.completed = {}
        self.crash_at = None          # (stage, checkpoint name)
        self.memo_calls = []

    def at(self, stage):
        self.stage = stage
        self.generation.setdefault(stage, 1)
        return self

    def outputs(self, stage):
        if stage not in self.completed:
            raise KeyError(stage)
        return util.read_json(self.workspace / "stages" / stage / "output.json")

    def memo(self, key, fn):
        assert re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", key), key
        path = self.workspace / "stages" / self.stage / "memo" / f"{key}.json"
        if path.exists():
            record = util.read_json(path)
            if record["generation"] == self.generation[self.stage]:
                return record["value"]
        value = fn()
        self.memo_calls.append((self.stage, key))
        util.atomic_write_json(path, {"generation": self.generation[self.stage], "value": value})
        return value

    def checkpoint(self, name):
        if self.crash_at == (self.stage, name):
            self.crash_at = None
            raise SimulatedCrash(f"{self.stage}:{name}")

    def run(self, stage, fn):
        """Run one stage like the executor: write output, mark complete, honour _goto."""
        self.at(stage)
        result = fn(self)
        util.atomic_write_json(self.workspace / "stages" / stage / "output.json", result)
        self.completed[stage] = True
        if result.get("_goto"):
            names = ["S1", "S2", "S3", "S4", "S5"]
            for name in names[names.index(result["_goto"]):]:
                self.completed.pop(name, None)
                self.generation[name] = self.generation.get(name, 1) + 1
        return result


class PromptRunner:
    """Fake ModelRunner keyed by prompt name; validates schemas and renders the real templates."""

    def __init__(self, responses: dict[str, list]):
        self.responses = {k: deque(v) for k, v in responses.items()}
        self.calls = []
        self.store = PromptStore(util.ROOT / "prompts")

    def call(self, role, prompt, *, input_text="", schema=None, job_id=None, stage=None,
             web_search=False, variables=None):
        rendered, version = self.store.render(prompt, input_text=input_text, variables=variables)
        self.calls.append(dict(role=role, prompt=prompt, input_text=input_text, variables=variables,
                               rendered=rendered, stage=stage))
        queue = self.responses.get(prompt)
        if not queue:
            raise AssertionError(f"no scripted response for prompt {prompt}")
        value = queue.popleft()
        value = value(input_text, variables) if callable(value) else copy.deepcopy(value)
        if schema is not None:
            validate(value, schema)
        return ModelResult(value, role, "fake-" + role, "fake", prompt_version=version)


class MeteringSearcher(FakeSearcher):
    """Fake searcher that meters itself like the real WP-M1-03 Searcher."""

    def __init__(self, hits, budget):
        super().__init__(hits)
        self.budget = budget

    def search(self, query, *, job_id, stage, purpose="general"):
        self.budget.consume(job_id, "search", purpose)
        return super().search(query, job_id=job_id, stage=stage, purpose=purpose)


def make_services(data_dir: Path, *, models=None, hits=None, fetch=None, biblio=None,
                  now=data.NOW, config=None) -> Services:
    biblio = biblio or {}
    return Services(
        config=config or CONFIG, data_dir=Path(data_dir), models=models,
        searcher=FakeSearcher(copy.deepcopy(hits or {})), fetcher=FakeFetcher(dict(fetch or {})),
        biblio=FakeBiblio(pmids=copy.deepcopy(biblio.get("pmids")), dois=copy.deepcopy(biblio.get("dois"))),
        extra={"now": now})


def cq_services(data_dir, *, plan=None, sufficiency=None, extra_research=None, now=data.NOW):
    research = {"research_plan": [plan or data.CQ_PLAN],
                "research_sufficiency": sufficiency or [],
                "research_select": []}
    research.update(extra_research or {})
    runner = PromptRunner({"research_classify": [data.CQ_CLASSIFY], **research})
    return make_services(data_dir, models=runner, hits=data.CQ_HITS, fetch=data.fetch_results(),
                         biblio={"pmids": data.BIBLIO_PMIDS, "dois": data.BIBLIO_DOIS}, now=now)


def cr_services(data_dir, *, now=data.NOW, sufficiency=None):
    runner = PromptRunner({"research_classify": [data.CR_CLASSIFY], "research_plan": [data.CR_PLAN],
                           "research_sufficiency": sufficiency or [], "research_select": []})
    return make_services(data_dir, models=runner, hits=data.CR_HITS, fetch=data.cr_fetch_results(),
                         biblio={"pmids": data.CR_BIBLIO}, now=now)


# ---------------------------------------------------------------------------
# Fake S4: writes snippets + claims for collected source versions (stand-in for WP-M1-05)
# ---------------------------------------------------------------------------

MISREAD = {k: "not_applicable" for k in ("subgroup", "analysis_set", "superiority", "noninferiority_margin",
                                         "relative_or_absolute", "endpoint_kind", "prespecified", "interim")}


def _snippet(writer, sv_id, text, snippet_type="body", locator="本文"):
    rec = {"id": util.new_id("snippet", sv_id, text), "record_type": "snippet", "schema_version": 1,
           "source_version_id": sv_id, "locator": locator, "text": text, "snippet_type": snippet_type,
           "hash": util.sha256_text(text)}
    writer.add(rec)
    return rec["id"]


def claim(ctx, claim_type, text, entities, evidence, jurisdiction="INTL", **extra):
    rec = {"id": util.new_id("claim", ctx.job_id, text), "record_type": "claim", "schema_version": 1,
           "text": text, "claim_type": claim_type, "entities": entities, "evidence": evidence,
           "certainty": {"level": "moderate", "origin": "harness", "note": None},
           "jurisdiction": jurisdiction, "population": "早期パーキンソン病",
           "provenance": {"model": "fake", "job_id": ctx.job_id, "stage": "S4", "at": data.NOW,
                          "prompt_version": None},
           "status": "active"}
    rec.update(extra)
    return rec


def fake_s4_cq(ctx, *, with_label_harm=True, with_jp=True, with_label_contra=False):
    """S4 stand-in for the CQ fixture. ``with_label_contra`` adds the insert's
    contraindication claim: since D-92, H1 wants both kinds per drug, as MC-16 does."""
    from harness.research import common
    s1, s3 = ctx.outputs("S1"), ctx.outputs("S3")
    w = common.diff_writer(ctx)
    pico = {r: s1["pico"][r]["entity_id"] for r in ("population", "intervention", "comparator", "outcome")}
    ents = lambda *roles: [{"entity_id": pico[r], "role": r} for r in roles]  # noqa: E731
    by_url = {c["url"]: c["source_version_id"] for c in s3["collected"]}
    written = 0
    if data.U_RCT in by_url:
        sv = by_url[data.U_RCT]
        snp = _snippet(w, sv, "mean difference 2.1, 95% CI 1.0 to 3.2", "abstract", "抄録 第1文")
        w.add(claim(ctx, "key_number", "3年時の運動スコア改善はレボドパでドパミンアゴニストより大きかった。",
                    ents("population", "intervention", "comparator", "outcome"), [snp],
                    numeric={"measure": "平均差", "value": 2.1, "ci_low": 1.0, "ci_high": 3.2},
                    misread=MISREAD, decisive=True,
                    double_extraction={"status": "agree", "second_value": None, "model": "fake2", "note": None},
                    japan_applicability={"value": "unverified", "basis_claim_ids": []}))
        written += 1
    if with_jp and data.U_JPGL in by_url:
        sv = by_url[data.U_JPGL]
        snp = _snippet(w, sv, "早期パーキンソン病の治療はレボドパで開始することを提案する。", locator="p.12")
        w.add(claim(ctx, "recommendation", "日本のガイドラインは早期パーキンソン病でレボドパでの開始を提案している。",
                    ents("population", "intervention"), [snp], jurisdiction="JP",
                    recommendation={"target_entity_id": pico["population"],
                                    "intervention_entity_id": pico["intervention"], "direction": "conditional"}))
        written += 1
    if with_label_harm and data.U_LABEL in by_url:
        sv = by_url[data.U_LABEL]
        snp = _snippet(w, sv, "【重大な副作用】悪性症候群、幻覚、突発的睡眠")
        w.add(claim(ctx, "harm", "レボドパの重大な副作用に悪性症候群がある。", ents("intervention"), [snp],
                    jurisdiction="JP", severe=True))
        written += 1
        if with_label_contra:
            snp = _snippet(w, sv, "【禁忌】閉塞隅角緑内障")
            w.add(claim(ctx, "contraindication", "レボドパは閉塞隅角緑内障の患者に禁忌である。",
                        ents("intervention"), [snp], jurisdiction="JP"))
            written += 1
    if data.U_SR in by_url:
        sv = by_url[data.U_SR]
        snp = _snippet(w, sv, "Levodopa was associated with greater improvement in motor scores than dopamine agonists.")
        w.add(claim(ctx, "conclusion", "SR ではレボドパのほうが運動スコアの改善が大きかった。",
                    ents("intervention", "comparator", "outcome"), [snp]))
        written += 1
    return {"claims": written}


def fake_s4_criteria(ctx, *, table=True, with_jp=True):
    from harness.research import common
    s1, s3 = ctx.outputs("S1"), ctx.outputs("S3")
    w = common.diff_writer(ctx)
    subject = s1["subject_entity_id"]
    by_url = {c["url"]: c["source_version_id"] for c in s3["collected"]}
    if data.U_MDS in by_url:
        sv = by_url[data.U_MDS]
        for order, text in enumerate(["Absolute exclusion criteria: Unequivocal cerebellar abnormalities",
                                      "Absolute exclusion criteria: Downward vertical supranuclear gaze palsy"]):
            snp = _snippet(w, sv, text, "table_cell" if table else "body", "p.3 表1" if table else "p.3 本文")
            w.add(claim(ctx, "criteria_item", f"絶対的除外基準の項目 {order + 1}。", [{"entity_id": subject,
                                                                                   "role": "subject"}],
                        [snp], criteria_item={"group": "absolute_exclusion", "order": order, "logic": "any"}))
    if with_jp and data.U_MHLW in by_url:
        sv = by_url[data.U_MHLW]
        snp = _snippet(w, sv, "1. パーキンソニズムがある。")
        w.add(claim(ctx, "uncertainty", "指定難病の診断基準は MDS 基準との関係を記載していない。",
                    [{"entity_id": subject, "role": "subject"}], [snp], jurisdiction="JP"))
    return {}


def sources_in_diff(workspace: Path) -> list[dict]:
    d = Path(workspace) / "ckg_diff" / "source"
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("*.json"))] if d.exists() else []


def records_in_diff(workspace: Path, record_type: str) -> list[dict]:
    d = Path(workspace) / "ckg_diff" / record_type
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("*.json"))] if d.exists() else []
