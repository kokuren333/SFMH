"""Synthetic CKG worlds for the writer/renderer tests (cq and criteria). No network."""

from __future__ import annotations

import copy
import hashlib
import tomllib
from pathlib import Path

from harness import util
from harness.ckg import CKGStore, CKGView, DiffWriter

HERE = Path(__file__).resolve().parent
NOW = "2026-11-20T10:00:00+09:00"
JOB = "job_00000000000000aa"
CQ_SLUG = "drugx-stroke"
MISREAD = {k: "not_applicable" for k in ("subgroup", "analysis_set", "superiority", "noninferiority_margin",
                                         "relative_or_absolute", "endpoint_kind", "prespecified", "interim")}


def hid(prefix: str, name: str) -> str:
    return f"{prefix}_{hashlib.sha256(name.encode()).hexdigest()[:16]}"


def type_def(name: str) -> dict:
    with (HERE / f"{name}_type.toml").open("rb") as fh:
        return tomllib.load(fh)


def config() -> dict:
    return {"site": {"base_path": "/x/", "noindex": True, "build": {"site_title": "T", "lang": "ja"}},
            "quality": {"snippet_quote_max_chars": 200}}


class World:
    def __init__(self, tmp: Path):
        self.tmp = Path(tmp)
        self.store = CKGStore(self.tmp / "ckg")
        self.job_dir = self.tmp / "jobs" / JOB
        self.writer = DiffWriter(self.job_dir, base=self.store)
        self.r: dict[str, dict] = {}

    def add(self, key: str, rec: dict) -> dict:
        self.writer.add(rec)
        self.r[key] = rec
        return rec

    def view(self) -> CKGView:
        return CKGView(self.store, self.job_dir / "ckg_diff")

    # -- builders -------------------------------------------------------------
    def source(self, key, title, *, tier="A", jur="JP", stype="guideline", year="2024", label=None,
               fresh="verified_latest", checked=NOW, url=None):
        src = self.add(f"src_{key}", {
            "id": hid("src", key), "record_type": "source", "schema_version": 1, "source_type": stype,
            "title": title, "publisher": "学会", "tier": tier, "jurisdiction": jur, "language": "ja",
            "identifiers": {"url": url or f"https://example.org/{key}"}, "reachability": "open"})
        text = f"{title} 本文"
        sv = self.add(f"sv_{key}", {
            "id": util.new_id("source_version", src["identifiers"]["url"], util.sha256_text(text)),
            "record_type": "source_version", "schema_version": 1, "source_id": src["id"],
            "version_label": label or f"{year}年版", "published_date": f"{year}-04-01", "retrieved_at": NOW,
            "content_hash": util.sha256_text(text), "cache_ref": None,
            "freshness": {"state": fresh, "checked_at": checked,
                          "successor_id": hid("sv", "next-" + key) if fresh == "newer_available" else None}})
        return sv

    def snippet(self, key, sv_key, text):
        sv = self.r[f"sv_{sv_key}"]
        return self.add(f"snp_{key}", {
            "id": util.new_id("snippet", sv["id"], text), "record_type": "snippet", "schema_version": 1,
            "source_version_id": sv["id"], "locator": "p.1", "text": text, "snippet_type": "body",
            "hash": util.sha256_text(text)})

    def entity(self, key, name_ja, name_en=None, etype="disease", aliases=()):
        return self.add(f"ent_{key}", {
            "id": hid("ent", key), "record_type": "entity", "schema_version": 1, "entity_type": etype,
            "name_ja": name_ja, "name_en": name_en, "codes": {},
            "aliases": [{"text": a, "alias_type": t, "origin": {"job_id": JOB, "source_id": None}, "added_at": NOW}
                        for a, t in aliases]})

    def claim(self, key, ctype, snippets, entities, text=None, **kw):
        rec = {"id": hid("clm", key), "record_type": "claim", "schema_version": 1,
               "text": text or f"{key} の主張。", "claim_type": ctype,
               "entities": [{"entity_id": self.r[f"ent_{e}"]["id"], "role": role} for e, role in entities],
               "evidence": [self.r[f"snp_{s}"]["id"] for s in snippets],
               "certainty": {"level": "moderate", "origin": "guideline", "note": None},
               "jurisdiction": "JP", "population": "成人の患者",
               "provenance": {"model": "fake", "job_id": JOB, "stage": "S4", "at": NOW, "prompt_version": "v1"},
               "status": "active"}
        rec.update(kw)
        return self.add(f"clm_{key}", rec)

    def cid(self, key):
        return self.r[f"clm_{key}"]["id"]


# ---------------------------------------------------------------------------
# cq world
# ---------------------------------------------------------------------------

def cq_world(tmp: Path) -> World:
    w = World(tmp)
    w.source("jpgl", "高血圧治療ガイドライン", year="2019")
    w.source("rct", "STROKE-X 試験", jur="INTL", stype="rct", year="2021", checked="2026-11-25T09:00:00+09:00")
    w.source("label", "薬剤X 添付文書", stype="label", year="2023", fresh="unknown")
    w.source("sr", "Cochrane SR", jur="INTL", stype="sr_ma", year="2022", fresh="newer_available")
    w.source("review", "総説", tier="B", stype="review", year="2020")
    w.source("intl", "海外ガイドライン", jur="US", year="2023")
    for k, sv, t in [("c1", "jpgl", "薬剤X は脳卒中を減らすため推奨される。"),
                     ("k1", "rct", "RR 0.80 (95% CI 0.70-0.91); 5.0% vs 6.25%"),
                     ("k2", "rct", "HR 0.75 (95% CI 0.60-0.94)"),
                     ("k3", "sr", "RR 0.85 (0.75-0.96)"),
                     ("a1", "rct", "absolute difference 1.25%"),
                     ("r1", "jpgl", "推奨: 薬剤X を用いる"),
                     ("r2", "intl", "Drug X is recommended"),
                     ("g1", "label", "本邦で承認されている"),
                     ("h1", "label", "重大な副作用: 血管浮腫"),
                     ("ci1", "label", "禁忌: 妊婦"),
                     ("u1", "review", "長期の効果は不明"),
                     ("x1", "sr", "効果がなかったとする試験もある"),
                     ("d1", "jpgl", "高血圧の定義")]:
        w.snippet(k, sv, t)
    w.entity("htn", "高血圧", "hypertension", aliases=[("HTN", "abbr")])
    w.entity("drugx", "薬剤X", "drug X", etype="drug")
    w.entity("placebo", "プラセボ", "placebo", etype="concept")
    w.entity("stroke", "脳卒中", "stroke")
    w.entity("trial", "STROKE-X 試験", "STROKE-X", etype="trial")
    pico = [("htn", "population"), ("drugx", "intervention"), ("placebo", "comparator"), ("stroke", "outcome")]
    w.claim("concl", "conclusion", ["c1"], pico, text="高血圧の成人で薬剤X は脳卒中を減らす。")
    w.claim("kn1", "key_number", ["k1"], pico + [("trial", "mention")], text="薬剤X で脳卒中の相対リスクが下がった。",
            jurisdiction="INTL", decisive=True,
            numeric={"measure": "RR", "value": 0.8, "ci_low": 0.7, "ci_high": 0.91, "ci_level": 95,
                     "unit": None, "follow_up": "3年", "population": None,
                     "arms": [{"label": "薬剤X", "events": 50, "total": 1000, "rate": 0.05},
                              {"label": "プラセボ", "events": 62, "total": 1000, "rate": 0.0625}]},
            misread=dict(MISREAD, analysis_set="ITT"),
            double_extraction={"status": "agree", "second_value": {"value": 0.8}, "model": "fake2", "note": None},
            japan_applicability={"value": "unverified", "basis_claim_ids": []})
    w.claim("kn2", "key_number", ["k2"], pico, text="サブグループで脳卒中のハザードが下がった。",
            jurisdiction="INTL",
            numeric={"measure": "HR", "value": 0.75, "ci_low": 0.6, "ci_high": 0.94, "ci_level": 95,
                     "unit": None, "follow_up": None, "population": None, "arms": []},
            misread=dict(MISREAD, subgroup="65歳以上", prespecified="post-hoc"),
            japan_applicability={"value": "unverified", "basis_claim_ids": []})
    w.claim("kn3", "key_number", ["k3"], pico, text="SR でも相対リスクが下がった。", jurisdiction="INTL",
            decisive=False,
            numeric={"measure": "RR", "value": 0.85, "ci_low": 0.75, "ci_high": 0.96, "ci_level": 95,
                     "unit": None, "follow_up": None, "population": None, "arms": []},
            misread=dict(MISREAD),
            double_extraction={"status": "disagree", "second_value": {"measure": "RR", "value": 0.88},
                               "model": "fake2", "note": "値が一致しない"},
            japan_applicability={"value": "unverified", "basis_claim_ids": []})
    w.claim("abs1", "key_number", ["a1"], pico, text="絶対リスク差は 1.25 ポイント。", jurisdiction="INTL",
            numeric={"measure": "ARD", "value": 1.25, "ci_low": None, "ci_high": None, "ci_level": None,
                     "unit": "%", "follow_up": None, "population": None, "arms": []},
            misread=dict(MISREAD), relations=[{"type": "derived_from", "claim_id": w.cid("kn1")}],
            japan_applicability={"value": "unverified", "basis_claim_ids": []})
    w.claim("reg", "regulatory_jp", ["g1"], [("drugx", "subject")], text="薬剤X は日本で高血圧に承認されている。")
    w.claim("rec_jp", "recommendation", ["r1"], [("htn", "subject"), ("drugx", "intervention")],
            text="日本のガイドラインは薬剤X を推奨する。",
            recommendation={"target_entity_id": w.r["ent_htn"]["id"], "intervention_entity_id": w.r["ent_drugx"]["id"],
                            "direction": "recommend", "strength": "強い", "issuer": "日本の学会"})
    w.claim("rec_us", "recommendation", ["r2"], [("htn", "subject"), ("drugx", "intervention")],
            text="米国のガイドラインも薬剤X を推奨する。", jurisdiction="US",
            recommendation={"target_entity_id": w.r["ent_htn"]["id"], "intervention_entity_id": w.r["ent_drugx"]["id"],
                            "direction": "conditional", "strength": None, "issuer": "US society"},
            japan_applicability={"value": "as_is", "basis_claim_ids": [w.cid("reg")]})
    w.claim("harm", "harm", ["h1"], [("drugx", "subject")], text="重大な副作用として血管浮腫がある。", severe=True)
    w.claim("contra", "contraindication", ["ci1"], [("drugx", "subject")], text="妊婦には禁忌である。")
    w.claim("unc", "uncertainty", ["u1"], [("htn", "subject")], text="長期の効果は分かっていない。")
    w.claim("counter", "background", ["x1"], [("drugx", "subject")], text="効果がなかったとする試験もある。",
            relations=[{"type": "contradicts", "claim_id": w.cid("concl")}])
    w.claim("defn", "definition", ["d1"], [("htn", "subject")], text="高血圧は血圧が高い状態をいう。")
    w.add("unr", {"id": hid("unr", "u"), "record_type": "unreached_source", "schema_version": 1,
                  "source_id": w.r["src_sr"]["id"], "reason": "paywalled",
                  "why_promising": "既取得のガイドラインより新しい", "link": "https://example.org/paywalled",
                  "article_ids": [hid("art", CQ_SLUG)]})
    return w


def cq_body(w: World) -> dict:
    c = w.cid
    return {
        "format": 1, "article_type": "cq",
        "top": {
            "conclusion": [{"type": "claim", "text": "高血圧の成人では、薬剤X で脳卒中が減ります（相対リスク {{num:%s:numeric.value}}）。" % c("kn1"),
                            "claim_ids": [c("concl"), c("kn1")]}],
            "glossary": [{"term": "高血圧", "reading": "こうけつあつ", "definition": "血圧が高い状態。", "claim_ids": [c("defn")]},
                         {"term": "薬剤X", "definition": "降圧薬の一つ。"},
                         {"term": "プラセボ", "definition": "有効成分を含まない比較用の薬。"},
                         {"term": "脳卒中", "definition": "脳の血管の病気。"},
                         {"term": "STROKE-X 試験", "definition": "薬剤X の主要試験。"}],
            "summary": [{"type": "prose", "text": "この記事は薬剤X の効果をまとめます。"},
                        {"type": "claim", "text": "日本のガイドラインは薬剤X を勧めています。", "claim_ids": [c("rec_jp")]},
                        {"type": "claim", "text": "重大な副作用として血管浮腫があり、妊婦には使えません。",
                         "claim_ids": [c("harm"), c("contra")]}],
            "key_numbers": [{"type": "claim", "text": "主要試験（{{num:%s:numeric.ci}}）。" % c("kn1"), "claim_ids": [c("kn1")]},
                            {"type": "claim", "text": "SR の結果。", "claim_ids": [c("kn3")], "absolute_unavailable": True},
                            {"type": "claim", "text": "高齢者のサブグループ。", "claim_ids": [c("kn2")],
                             "absolute_claim_ids": [c("abs1")]}],
            "japan_box": [{"type": "claim", "text": "日本で承認されています。", "claim_ids": [c("reg")]},
                          {"type": "claim", "text": "米国の推奨。", "claim_ids": [c("rec_us")]}],
            "caveats": [{"type": "claim", "text": "長期の効果は分かっていません。", "claim_ids": [c("unc")]}],
            "cards": [], "sources": [],
        },
        "modules": {
            "effect": {"title": "効果量", "blocks": [{"type": "prose", "text": "アウトカム別の効果を示します。"},
                                                    {"type": "figure", "figure": "effect_chart", "claim_ids": [c("kn1"), c("kn2")],
                                                     "title": "効果量"}]},
            "counter": {"title": "対立見解・反証", "blocks": [{"type": "claim", "text": "効果がなかったとする試験もあります。",
                                                             "claim_ids": [c("counter")]}]},
        },
        "technical_terms": ["脳卒中"],
    }


def cq_s5() -> dict:
    return {"efficacy": {"E1": {"passed": True}}, "harm": [
        {"id": "H1", "passed": True}, {"id": "H2", "passed": False, "note": "PMDA の安全性情報を確認できなかった"},
        {"id": "H3", "passed": True}], "counter": {"searched": True, "found": True, "note": ""}}


# ---------------------------------------------------------------------------
# criteria world
# ---------------------------------------------------------------------------

def criteria_world(tmp: Path) -> World:
    w = World(tmp)
    w.source("mds", "MDS 診断基準", jur="INTL", stype="guideline", year="2015")
    w.source("jp", "指定難病 診断基準", jur="JP", stype="guideline", year="2018")
    for k, sv, t in [("c1", "mds", "The criteria define clinically established PD."),
                     ("i1", "mds", "Bradykinesia plus rest tremor or rigidity"),
                     ("i2", "mds", "Absolute exclusion criteria"),
                     ("i3", "mds", "Red flags"),
                     ("s1", "mds", "sensitivity 92.6%"),
                     ("j1", "jp", "指定難病の基準"),
                     ("d1", "mds", "PD definition")]:
        w.snippet(k, sv, t)
    w.entity("pd", "パーキンソン病", "Parkinson disease", aliases=[("PD", "abbr"), ("振戦麻痺", "former")])
    w.entity("mds", "MDS 診断基準", "MDS criteria", etype="criteria")
    subj = [("mds", "subject"), ("pd", "mention")]
    w.claim("concl", "conclusion", ["c1"], subj, text="MDS 基準は臨床的に確実な PD を定める。", jurisdiction="INTL",
            population="パーキンソン症候群が疑われる人")
    w.claim("item1", "criteria_item", ["i1"], subj, text="運動緩慢に加え静止時振戦または筋強剛がある。",
            jurisdiction="INTL", criteria_item={"group": "中核症状", "order": 1, "logic": "必須"})
    w.claim("item2", "criteria_item", ["i2"], subj, text="絶対的除外基準に該当しない。", jurisdiction="INTL",
            criteria_item={"group": "除外", "order": 2, "logic": "すべて否定"})
    w.claim("item3", "criteria_item", ["i3"], subj, text="レッドフラッグが 2 つ以下。", jurisdiction="INTL",
            criteria_item={"group": "除外", "order": 3, "logic": "2 つ以下"})
    w.claim("sens", "key_number", ["s1"], subj, text="感度は高い。", jurisdiction="INTL",
            numeric={"measure": "sensitivity", "value": 92.6, "ci_low": None, "ci_high": None, "ci_level": None,
                     "unit": "%", "follow_up": None, "population": None, "arms": []},
            misread=dict(MISREAD), japan_applicability={"value": "unverified", "basis_claim_ids": []})
    w.claim("jp", "definition", ["j1"], [("pd", "subject")], text="日本では指定難病の診断基準がある。")
    w.claim("defn", "definition", ["d1"], [("pd", "subject")], text="PD は神経変性疾患である。", jurisdiction="INTL")
    return w


def criteria_body(w: World) -> dict:
    c = w.cid
    return {
        "format": 1, "article_type": "criteria",
        "top": {
            "conclusion": [{"type": "claim", "text": "MDS 基準は臨床的に確実なパーキンソン病を定めます。",
                            "claim_ids": [c("concl")]}],
            "glossary": [{"term": "パーキンソン病", "definition": "神経の病気。", "claim_ids": [c("defn")]},
                         {"term": "MDS 診断基準", "definition": "国際学会の基準。"}],
            "summary": [{"type": "claim", "text": "中核症状と除外基準で判定します。", "claim_ids": [c("item1"), c("item2"), c("item3")]},
                        {"type": "claim", "text": "日本には指定難病の基準もあります。", "claim_ids": [c("jp")]}],
            "key_numbers": [],
            "japan_box": [{"type": "claim", "text": "日本では指定難病の診断基準が使われます。", "claim_ids": [c("jp")]}],
            "caveats": [], "cards": [], "sources": [],
        },
        "modules": {
            "dx": {"title": "診断基準", "blocks": [{"type": "prose", "text": "判定の流れを示します。"}]},
        },
        "technical_terms": [],
    }


def criteria_s5() -> dict:
    return {"criteria": {"C1": {"passed": True}}, "harm": "not_applicable",
            "counter": {"searched": False}}


# ---------------------------------------------------------------------------
# Article assembly (same code path as S7)
# ---------------------------------------------------------------------------

def build_article(w: World, body: dict, *, type_id: str, slug: str, title: str, subject: str,
                  s5: dict, counts=(12, 16), unreached=None) -> tuple[dict, dict]:
    from harness.write import modules as M
    from harness.write.s7_write import assemble
    ckg = w.view()
    td = type_def(type_id)
    claims = [rec for k, rec in sorted(w.r.items()) if k.startswith("clm_")]
    unr = [r for k, r in w.r.items() if k.startswith("unr")] if unreached is None else unreached
    mods, rejected = M.plan_modules(td, claims, ckg, len(unr))
    pages = ["top"] + mods
    module_claims = {m: [c["id"] for c in M.select_claims(m, claims, ckg)] for m in mods}
    aid = hid("art", slug)
    base = {"id": aid, "record_type": "article", "schema_version": 1, "slug": slug, "article_type": type_id,
            "provisional_type": False, "dedupe_key": f"{type_id}:{slug}", "title": title,
            "entities": [{"entity_id": w.r[f"ent_{subject}"]["id"], "role": "subject"}],
            "status": "updating", "latest_revision": hid("rev", slug), "updated_at": NOW}
    body = copy.deepcopy(body)
    article = assemble(body=body, article_base=base, pages=pages, rejected=rejected, module_claims=module_claims,
                       ckg=ckg, type_def=td, type_id=type_id, s5=s5, s2=None, counts=counts,
                       unreached_n=len(unr))
    # Link unreached records and add a revision so the fixed modules have content.
    for r in unr:
        if aid not in r["article_ids"]:
            w.writer.update(dict(r, article_ids=sorted(set(r["article_ids"]) | {aid})))
    w.writer.add({"id": hid("rev", slug), "record_type": "revision", "schema_version": 1, "article_id": aid,
                  "version": 1, "date": NOW, "trigger": "new", "summary": "新規作成",
                  "changed_claim_ids": [], "correction_outcome": None})
    return article, body
