"""Synthetic gate world: a defect-free cq article (drug intervention) and defect injectors.

No network: the source texts live in a real ``SourceCache`` in a temporary
directory, bibliographic lookups use ``FakeBiblio``, CKG records go to a job's
diff (read through ``CKGView``).
"""

from __future__ import annotations

import copy
import hashlib
from pathlib import Path

from harness import util
from harness.ckg import CKGStore, CKGView, DiffWriter
from harness.sources.cache import SourceCache
from harness.sources.fake import FakeBiblio

NOW = "2026-11-20T10:00:00+09:00"
SLUG = "drugx-stroke"
TITLE = "薬剤X は高血圧の人の脳卒中を減らすか"
MISREAD = {"subgroup": "全体集団", "analysis_set": "ITT", "superiority": "優越性",
           "noninferiority_margin": "not_applicable", "relative_or_absolute": "相対",
           "endpoint_kind": "臨床", "prespecified": "事前規定", "interim": "最終解析"}
RCT_PMID = "31234567"
RCT_TITLE = "Drug X and stroke in hypertension: the STROKE-X randomized trial"
SR_DOI = "10.1000/sr.2022.001"
SR_TITLE = "Drug X for preventing stroke: a systematic review and meta-analysis"

# source key -> (title, source_type, tier, jurisdiction, identifiers, snippets {key: text})
SOURCES = {
    "jpgl": ("高血圧治療ガイドライン 2024", "guideline", "A", "JP", {},
             {"c1": "高血圧の成人に対し、脳卒中の予防を目的として薬剤X の使用を推奨する。",
              "r1": "推奨: 高血圧の成人には薬剤X を用いることを推奨する（推奨の強さ 1）。",
              "d1": "高血圧とは、診察室血圧が 140/90 mmHg 以上の状態をいう。",
              "u1": "薬剤X の 10 年を超える長期の効果は明らかでない。"}),
    "rct": (RCT_TITLE, "rct", "A", "INTL", {"pmid": RCT_PMID},
            {"k1": "Stroke occurred in 50 of 1000 patients (5.0%) in the drug X group and 62 of 1000 "
                   "(6.2%) in the placebo group (RR 0.80, 95% CI 0.70-0.91)."}),
    "label": ("薬剤X 錠 添付文書", "label", "A", "JP", {},
              {"g1": "効能又は効果: 高血圧症",
               "h1": "重大な副作用: 血管浮腫（頻度不明）",
               "ci1": "禁忌: 妊婦又は妊娠している可能性のある女性"}),
    "sr": (SR_TITLE, "sr_ma", "A", "INTL", {"doi": SR_DOI},
           {"s1": "Drug X reduced stroke compared with placebo across trials."}),
}


def hid(prefix: str, name: str) -> str:
    return f"{prefix}_{hashlib.sha256(name.encode()).hexdigest()[:16]}"


def source_text(key: str) -> str:
    title, _t, _tier, _j, _ids, snippets = SOURCES[key]
    return title + "\n本文。\n" + "\n".join(snippets.values()) + "\n以上。"


def config() -> dict:
    from harness.config import load_config
    return load_config(util.ROOT / "config" / "sfmh.toml")


def type_def() -> dict:
    from harness.types import load_type
    return load_type("cq")


def s5_table(*, unmet: tuple[str, ...] = ()) -> dict:
    labels = {"H1": "添付文書の重大な副作用・禁忌", "H2": "PMDA の安全性情報", "H3": "主要 SR の有害事象"}
    rows = [{"id": e, "axis": "efficacy", "label": e, "status": "pass", "shortfall": "", "note": ""}
            for e in ("E1", "E2", "E3")]
    rows += [{"id": h, "axis": "harm", "label": lab, "status": "fail" if h in unmet else "pass",
              "shortfall": "確認できなかった" if h in unmet else "", "note": "確認できなかった" if h in unmet else ""}
             for h, lab in labels.items()]
    return {"type": "cq", "table": rows, "harm_not_applicable": False,
            "harm_passed": not unmet, "counter_evidence": {"searched": True, "found": False},
            "budget": {"search_used": 12, "fetch_used": 16}}


class World:
    """CKG records in a job diff + cached source texts + fake bibliography."""

    def __init__(self, data_dir: Path, job_dir: Path, *, contraindication: bool = True):
        self.data_dir = Path(data_dir)
        self.job_dir = Path(job_dir)
        self.store = CKGStore(self.data_dir / "ckg")
        self.cache = SourceCache(self.data_dir, now=lambda: NOW)
        self.writer = DiffWriter(self.job_dir, base=self.store)
        self.r: dict[str, dict] = {}
        self.biblio = FakeBiblio(pmids={RCT_PMID: {"found": True, "title": RCT_TITLE, "pmid": RCT_PMID}},
                                 dois={SR_DOI: {"found": True, "title": SR_TITLE, "doi": SR_DOI}})
        self._build(contraindication)

    def add(self, key: str, rec: dict) -> dict:
        self.writer.add(rec)
        self.r[key] = rec
        return rec

    def replace(self, key: str, rec: dict) -> dict:
        """Rewrite a record already in the diff (defect injection)."""
        util.atomic_write_json(self.writer._path(rec["record_type"], rec["id"]), rec)
        self.r[key] = rec
        return rec

    def view(self) -> CKGView:
        return CKGView(self.store, self.job_dir / "ckg_diff")

    def cid(self, key: str) -> str:
        return self.r[f"clm_{key}"]["id"]

    # -- records ----------------------------------------------------------------
    def _build(self, contraindication: bool) -> None:
        for key, (title, stype, tier, jur, ids, snippets) in SOURCES.items():
            url = f"https://example.org/{key}"
            text = source_text(key)
            sv_id = self.cache.put(url, text.encode("utf-8"), text, content_type="text/plain")
            self.add(f"src_{key}", {
                "id": hid("src", key), "record_type": "source", "schema_version": 1, "source_type": stype,
                "title": title, "publisher": "発行者", "tier": tier, "jurisdiction": jur,
                "language": "ja" if jur == "JP" else "en", "identifiers": dict(ids, url=url),
                "reachability": "open"})
            self.add(f"sv_{key}", {
                "id": sv_id, "record_type": "source_version", "schema_version": 1, "source_id": hid("src", key),
                "version_label": "2024年版", "published_date": "2024-04-01", "retrieved_at": NOW,
                "content_hash": util.sha256_text(text), "cache_ref": sv_id,
                "freshness": {"state": "verified_latest", "checked_at": NOW, "successor_id": None}})
            for skey, stext in snippets.items():
                self.snippet(skey, key, stext)
        self.entity("htn", "高血圧", "hypertension")
        self.entity("drugx", "薬剤X", "drug X", etype="drug")
        self.entity("placebo", "プラセボ", "placebo", etype="concept")
        self.entity("stroke", "脳卒中", "stroke")
        pico = [("htn", "population"), ("drugx", "intervention"), ("placebo", "comparator"), ("stroke", "outcome")]
        self.claim("concl", "conclusion", ["c1"], pico, text="高血圧の成人で薬剤X は脳卒中を減らす。")
        self.claim("kn1", "key_number", ["k1"], pico, text="薬剤X で脳卒中の相対リスクが下がった。",
                   jurisdiction="INTL", decisive=True,
                   numeric={"measure": "RR", "value": 0.8, "ci_low": 0.7, "ci_high": 0.91, "ci_level": 95,
                            "unit": None, "follow_up": None, "population": None,
                            "arms": [{"label": "薬剤X", "events": 50, "total": 1000, "rate": 0.05},
                                     {"label": "プラセボ", "events": 62, "total": 1000, "rate": 0.062}]},
                   misread=dict(MISREAD),
                   double_extraction={"status": "agree", "second_value": {"value": 0.8}, "model": "fake2", "note": None},
                   japan_applicability={"value": "unverified", "basis_claim_ids": []})
        self.claim("sr", "background", ["s1"], pico, text="SR でも薬剤X は脳卒中を減らした。", jurisdiction="INTL")
        self.claim("reg", "regulatory_jp", ["g1"], [("drugx", "subject")], text="薬剤X は日本で高血圧症に承認されている。")
        self.claim("rec_jp", "recommendation", ["r1"], [("htn", "subject"), ("drugx", "intervention")],
                   text="日本のガイドラインは高血圧の成人に薬剤X を推奨する。",
                   recommendation={"target_entity_id": self.r["ent_htn"]["id"],
                                   "intervention_entity_id": self.r["ent_drugx"]["id"],
                                   "direction": "recommend", "strength": "1", "issuer": "日本の学会"})
        self.claim("harm", "harm", ["h1"], [("drugx", "subject")], text="重大な副作用として血管浮腫がある。", severe=True)
        if contraindication:
            self.claim("contra", "contraindication", ["ci1"], [("drugx", "subject")], text="妊婦には禁忌である。")
        self.claim("unc", "uncertainty", ["u1"], [("drugx", "subject")], text="長期の効果は分かっていない。")
        self.claim("defn", "definition", ["d1"], [("htn", "subject")], text="高血圧は血圧が高い状態をいう。")

    def snippet(self, key: str, sv_key: str, text: str) -> dict:
        sv = self.r[f"sv_{sv_key}"]
        return self.add(f"snp_{key}", {
            "id": util.new_id("snippet", sv["id"], text), "record_type": "snippet", "schema_version": 1,
            "source_version_id": sv["id"], "locator": "本文", "text": text, "snippet_type": "body",
            "hash": util.sha256_text(text)})

    def entity(self, key, name_ja, name_en, etype="disease"):
        return self.add(f"ent_{key}", {
            "id": hid("ent", key), "record_type": "entity", "schema_version": 1, "entity_type": etype,
            "name_ja": name_ja, "name_en": name_en, "codes": {}, "aliases": []})

    def claim(self, key, ctype, snippets, entities, text, **kw):
        rec = {"id": hid("clm", key), "record_type": "claim", "schema_version": 1, "text": text,
               "claim_type": ctype,
               "entities": [{"entity_id": self.r[f"ent_{e}"]["id"], "role": role} for e, role in entities],
               "evidence": [self.r[f"snp_{s}"]["id"] for s in snippets],
               "certainty": {"level": "moderate", "origin": "guideline", "note": None},
               "jurisdiction": "JP", "population": "高血圧の成人",
               "provenance": {"model": "fake", "job_id": None, "stage": "S4", "at": NOW, "prompt_version": "v1"},
               "status": "active"}
        rec.update(kw)
        return self.add(f"clm_{key}", rec)

    # -- article ----------------------------------------------------------------
    def s1(self) -> dict:
        return {"type": "cq", "title": TITLE, "slug": SLUG, "article_id": hid("art", SLUG),
                "subject_entity_id": self.r["ent_htn"]["id"],
                "entities": [{"entity_id": self.r["ent_htn"]["id"], "role": "subject"}],
                "pico": {"population": {"entity_id": self.r["ent_htn"]["id"], "entity_type": "disease"},
                         "intervention": {"entity_id": self.r["ent_drugx"]["id"], "entity_type": "drug"},
                         "comparator": {"entity_id": self.r["ent_placebo"]["id"], "entity_type": "concept"},
                         "outcome": {"entity_id": self.r["ent_stroke"]["id"], "entity_type": "disease"}},
                "drug_involved": True}

    def body(self) -> dict:
        c = self.cid
        safety_ids = [c("harm")] + ([c("contra")] if "clm_contra" in self.r else [])
        return {
            "format": 1, "article_type": "cq",
            "top": {
                "conclusion": [{"type": "claim", "claim_ids": [c("concl"), c("kn1")],
                                "text": "高血圧の成人では、薬剤X で脳卒中が減ります（相対リスク {{num:%s:numeric.value}}）。" % c("kn1")}],
                "glossary": [{"term": "高血圧", "definition": "血圧が高い状態。", "claim_ids": [c("defn")]},
                             {"term": "薬剤X", "definition": "降圧薬の一つ。"},
                             {"term": "プラセボ", "definition": "有効成分を含まない比較用の薬。"},
                             {"term": "脳卒中", "definition": "脳の血管が詰まったり破れたりする病気。"}],
                "summary": [{"type": "prose", "text": "この記事は薬剤X の効果と害をまとめます。"},
                            {"type": "claim", "text": "日本のガイドラインは高血圧の成人に薬剤X を勧めています。",
                             "claim_ids": [c("rec_jp")]},
                            {"type": "claim", "text": "重大な副作用として血管浮腫があり、妊婦には使えません。",
                             "claim_ids": safety_ids},
                            {"type": "claim", "text": "複数の試験をまとめた解析でも同じ方向の結果でした。",
                             "claim_ids": [c("sr")]}],
                "key_numbers": [{"type": "claim", "claim_ids": [c("kn1")],
                                 "text": "主要試験では相対リスク {{num:%s:numeric.value}}（信頼区間 {{num:%s:numeric.ci}}）でした。"
                                         % (c("kn1"), c("kn1"))}],
                "japan_box": [{"type": "claim", "text": "日本では高血圧症に承認されています。", "claim_ids": [c("reg")]}],
                "caveats": [{"type": "claim", "text": "長期の効果は分かっていません。", "claim_ids": [c("unc")]}],
                "cards": [], "sources": [],
            },
            "modules": {},
            "technical_terms": [],
        }

    def assemble(self, body: dict | None = None, *, s5: dict | None = None) -> tuple[dict, dict]:
        """Article record + draft body through S7's own assembly code."""
        from harness.write import modules as M
        from harness.write.s7_write import assemble
        ckg = self.view()
        td = type_def()
        claims = [rec for k, rec in sorted(self.r.items()) if k.startswith("clm_")]
        mods, rejected = M.plan_modules(td, claims, ckg, 0)
        pages = ["top"] + mods
        module_claims = {m: [x["id"] for x in M.select_claims(m, claims, ckg)] for m in mods}
        aid = hid("art", SLUG)
        base = {"id": aid, "record_type": "article", "schema_version": 1, "slug": SLUG, "article_type": "cq",
                "provisional_type": False, "dedupe_key": f"cq:{SLUG}", "title": TITLE,
                "entities": [{"entity_id": self.r["ent_htn"]["id"], "role": "subject"}],
                "status": "updating", "latest_revision": hid("rev", SLUG), "updated_at": NOW}
        body = copy.deepcopy(body if body is not None else self.body())
        article = assemble(body=body, article_base=base, pages=pages, rejected=rejected,
                           module_claims=module_claims, ckg=ckg, type_def=td, type_id="cq",
                           s5=s5 if s5 is not None else s5_table(), s2=None, counts=(12, 16), unreached_n=0)
        return article, body

    def save_article(self, article: dict, body: dict) -> None:
        """What S7 leaves behind: draft.json and article / revision / draft records in the diff.

        draft.json is written without schema validation so that a broken draft
        (e.g. a claim block without claim IDs) can reach the gate in tests.
        """
        from harness.write import draft as DR
        util.atomic_write_json(DR.draft_path(self.job_dir), body)
        for rec in (article, DR.to_record(article["id"], body),
                    {"id": article["latest_revision"], "record_type": "revision", "schema_version": 1,
                     "article_id": article["id"], "version": 1, "date": NOW, "trigger": "new",
                     "summary": "新規作成", "changed_claim_ids": [], "correction_outcome": None}):
            if self.writer.get(rec["record_type"], rec["id"]) is None:
                self.writer.add(rec)
            else:
                self.writer.update(rec)

    def job_record(self, *, s5: dict | None = None) -> dict:
        return {"s5": s5 if s5 is not None else s5_table(), "s1": self.s1(), "type_def": type_def(),
                "job_claims": list(DiffWriter(self.job_dir).iter("claim"))}
