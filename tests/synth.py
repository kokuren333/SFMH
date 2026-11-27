"""Deterministic, fictional CKG + structured drafts for the M1 scale bench.

Records are schema validated and stored in the real CKGStore layout. A fixed
seed gives the same prefix at every scale; adding one article never changes
earlier records. This is fixture seeding, not a research/model/merge benchmark.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import random

from harness import util
from harness.ckg import CKGStore
from harness.ckg.schema import validate_record
from harness.write import draft as DR, modules as M
from harness.write.s7_write import assemble, load_type_def

DEFAULT_SEED = 1217
FIXED_TIME = "2026-01-01T00:00:00+09:00"
MISREAD = {k: "not_applicable" for k in (
    "subgroup", "analysis_set", "superiority", "noninferiority_margin",
    "relative_or_absolute", "endpoint_kind", "prespecified", "interim")}
PARAGRAPHS = (
    "対象となる患者の背景と評価の目的を確認し、症状の経過、併存疾患、日常生活への影響を併せて整理する。"
    "研究参加者と実際の診療で出会う患者の違いによって、結果の当てはめ方は変わる。",
    "複数の資料で結果の方向が一致していても、観察期間や評価方法が異なる場合には単純にまとめられない。"
    "効果の大きさだけでなく、不確実性の幅と比較対象の条件を確認する。",
    "判断に必要な情報は、診察所見、検査所見、本人の希望を含む。資料の記載をそのまま機械的に適用せず、"
    "測定条件や対象集団を確認しながら、適用できる範囲と限界を整理する。",
    "有効性の評価と安全性の評価は別々に確認する。短い観察では把握できない事象があり、頻度の低い事象では"
    "資料が十分でない可能性が残る。情報がないことと影響がないことを区別する。",
    "診断や治療の位置づけは、基準の版、対象地域、利用できる検査によって異なる。新しい資料と既存の資料の"
    "違いを確認し、変更された条件と変わっていない条件を分けて理解する。",
)


def external_root(path: Path | str) -> Path:
    """D-44: bench inputs and site outputs must be outside the harness repo."""
    root = Path(path).resolve()
    if root.is_relative_to(util.ROOT.resolve()):
        raise ValueError("benchmark output must be outside the harness repository")
    return root


class SyntheticCorpus:
    """Disk-backed fixture with article/draft pairs and shared skewed entities."""

    def __init__(self, root: Path | str, *, seed=DEFAULT_SEED, now=FIXED_TIME):
        self.root = external_root(root)
        self.seed, self.now = seed, now
        self.store = CKGStore(self.root / "ckg", now=now)
        self.articles: list[dict] = []
        self.record_counts: Counter = Counter()
        self.entity_frequency: Counter = Counter()
        self.profiles: list[dict] = []
        self.type_defs = {t: load_type_def(t) for t in ("cq", "criteria")}

    def _id(self, kind, *parts):
        return util.new_id(kind, "m1-synth", str(self.seed), *(str(p) for p in parts))

    def _put(self, record):
        validate_record(record)
        new = not self.store.exists(record["record_type"], record["id"])
        util.atomic_write_json(self.store.root / "records" / record["record_type"] /
                               (record["id"] + ".json"), record)
        self.record_counts[record["record_type"]] += int(new)
        return record

    def _entity(self, key, etype):
        eid = self._id("entity", key)
        if self.store.exists("entity", eid):
            return self.store.get("entity", eid)
        return self._put({
            "id": eid, "record_type": "entity", "schema_version": 1,
            "entity_type": etype, "name_ja": f"合成{key}",
            "name_en": f"Synthetic {key}", "codes": {}, "same_as_candidates": [],
            "aliases": [{"text": text, "alias_type": kind,
                         "origin": {"job_id": None, "source_id": None}, "added_at": self.now}
                        for text, kind in ((f"SYN-{key}", "abbr"),
                                           (f"旧合成{key}", "former"),
                                           (f"ごうせい{key}", "reading"))]})

    def append(self) -> dict:
        """Create exactly one next article; shared entities are reused."""
        i = len(self.articles)
        rng = random.Random(int(util.sha256_text(f"{self.seed}:{i}"), 16))
        typ = "cq" if i % 2 == 0 else "criteria"
        slug = f"synth-{i:05d}-{typ}"
        aid, rid = self._id("article", i), self._id("revision", i)
        # Population/drug hubs, moderately frequent concepts, and rare topics
        # (one per four articles) exercise IDF-like frequency distributions.
        keys = [(f"集団{rng.randrange(3)}", "disease"),
                (f"介入{rng.randrange(5)}", "drug"),
                (f"主題{i // 4:04d}", "disease")]
        extra = rng.sample(range(128), rng.randint(2, 7))
        keys += [(f"概念{k:03d}", "concept") for k in extra]
        entities = [self._entity(key, etype) for key, etype in keys]
        for e in entities:
            self.entity_frequency[e["id"]] += 1
        n_sources = rng.randint(10, 20)
        versions = []
        for s in range(n_sources):
            src = self._put({
                "id": self._id("source", i, s), "record_type": "source", "schema_version": 1,
                "source_type": ("guideline", "rct", "sr_ma", "label", "review")[s % 5],
                "title": f"合成資料 {i:05d}-{s:02d}：対象集団・評価方法・適用上の留意点",
                "publisher": "合成資料発行体", "tier": "B" if s % 5 == 4 else "A",
                "jurisdiction": "JP", "language": "ja",
                "identifiers": {"url": f"https://example.invalid/synthetic/{i}/{s}"},
                "reachability": "open"})
            # Every generated snippet occurs literally in its source text.
            content = "\n".join(a + b for a in PARAGRAPHS for b in PARAGRAPHS) + f" 合成資料 {i}-{s}。"
            digest = util.sha256_text(content)
            version = self._put({
                "id": util.new_id("source_version", src["identifiers"]["url"], digest),
                "record_type": "source_version", "schema_version": 1, "source_id": src["id"],
                "version_label": f"{2020 + s % 6}年版", "published_date": f"{2020 + s % 6}-04-01",
                "retrieved_at": self.now, "content_hash": digest,
                "cache_ref": None,
                "freshness": {"state": "verified_latest", "checked_at": self.now, "successor_id": None}})
            version["cache_ref"] = version["id"] + "/text.txt"
            util.atomic_write_json(self.store.root / "records" / "source_version" / (version["id"] + ".json"), version)
            util.atomic_write_text(self.root / "cache" / version["cache_ref"], content)
            versions.append(version)
        claims = []
        kinds = ["conclusion", "key_number", "regulatory_jp", "uncertainty",
                 "harm", "contraindication", "recommendation", "definition"]
        kinds += ["criteria_item"] * 6 if typ == "criteria" else ["key_number"] * 4
        kinds += ["background", "definition", "uncertainty", "mechanism"] * rng.randint(8, 12)
        for j, kind in enumerate(kinds):
            text = rng.choice(PARAGRAPHS) + rng.choice(PARAGRAPHS)
            sv = versions[j % n_sources]
            snp = self._put({
                "id": util.new_id("snippet", sv["id"], text), "record_type": "snippet", "schema_version": 1,
                "source_version_id": sv["id"], "locator": f"p.{j + 1} 本文",
                "text": text, "snippet_type": "body", "hash": util.sha256_text(text)})
            claim = {
                "id": self._id("claim", i, j), "record_type": "claim", "schema_version": 1,
                "text": text, "claim_type": kind,
                "entities": [{"entity_id": e["id"], "role": role} for e, role in
                             zip(entities[:3], ("population", "intervention", "subject"))],
                "evidence": [snp["id"]], "certainty": {"level": "moderate", "origin": "harness", "note": "合成評価"},
                "jurisdiction": "JP", "population": "合成対象集団の成人",
                "status": "active", "decisive": kind == "key_number" and j == 1,
                "severe": kind == "harm",
                "provenance": {"model": "synthetic-no-model", "job_id": None, "stage": "S4",
                               "at": self.now, "prompt_version": None}}
            if kind == "key_number":
                value = round(rng.uniform(.65, .95), 2)
                claim.update(numeric={"measure": "RR", "value": value, "ci_low": round(value - .12, 2),
                                      "ci_high": round(value + .12, 2), "ci_level": 95,
                                      "unit": None, "follow_up": "合成観察期間", "population": "合成対象集団",
                                      "arms": [{"label": "合成介入", "events": 80, "total": 1000, "rate": .08},
                                               {"label": "合成比較", "events": 100, "total": 1000, "rate": .10}]},
                             misread=dict(MISREAD, analysis_set="ITT", relative_or_absolute="relative"),
                             double_extraction={"status": "agree", "second_value": {"value": value},
                                                "model": "synthetic-independent", "note": None})
            if kind == "criteria_item":
                claim["criteria_item"] = {"group": ("必須条件", "除外条件", "支持条件")[j % 3],
                                          "order": j, "logic": "所見を確認し条件を満たす場合に次へ進む"}
            if kind == "recommendation":
                claim["recommendation"] = {"target_entity_id": entities[0]["id"],
                    "intervention_entity_id": entities[1]["id"], "direction": "conditional",
                    "strength": "条件付き", "issuer": "合成資料発行体"}
            claims.append(self._put(claim))

        def block(c):
            return {"type": "claim", "text": c["text"], "claim_ids": [c["id"]]}

        body = DR.empty_body(typ)
        top = body["top"]
        top["conclusion"] = [block(claims[0])]
        top["glossary"] = [{"term": e["name_ja"], "reading": e["aliases"][-1]["text"],
                             "definition": rng.choice(PARAGRAPHS), "claim_ids": [claims[7]["id"]]}
                            for e in entities]
        # Every source is used on the top page, plus the critical safety claims.
        top["summary"] = [block(c) for c in claims[:n_sources]]
        number = claims[1]
        top["key_numbers"] = [{"type": "claim", "claim_ids": [number["id"]],
            "text": "相対リスク {{num:%s:numeric.value}}、信頼区間 {{num:%s:numeric.ci}}。" % (number["id"], number["id"])}]
        top["japan_box"], top["caveats"] = [block(claims[2])], [block(claims[3])]
        base_modules = ["effect", "harm", "japan", "sources"] if typ == "cq" else ["dx", "japan", "test_char", "sources"]
        optional = ["pico", "certainty", "trials", "gl_compare"] if typ == "cq" else ["ddx", "history", "counter", "gl_compare"]
        modules = base_modules + rng.sample(optional, rng.randint(0, 4))
        for mid in modules:
            body["modules"][mid] = {"title": M.MODULE_NAMES[mid],
                "blocks": [block(rng.choice(claims)) for _ in range(rng.randint(6, 12))]}
        by_module = {m: [c["id"] for c in M.select_claims(m, claims, self.store)] for m in modules}
        base = {"id": aid, "record_type": "article", "schema_version": 1,
                "slug": slug, "article_type": typ, "provisional_type": False,
                "dedupe_key": f"{typ}:{slug}", "title": f"合成主題 {i:05d} の" + ("介入効果と安全性" if typ == "cq" else "診断基準と適用条件"),
                "entities": [{"entity_id": e["id"], "role": "subject" if k == 2 else "primary"}
                             for k, e in enumerate(entities)],
                "status": "published", "latest_revision": rid, "updated_at": self.now}
        article = assemble(body=body, article_base=base, pages=["top"] + modules,
            rejected=[], module_claims=by_module, ckg=self.store, type_def=self.type_defs[typ],
            type_id=typ, s5={"counter": {"searched": True, "found": False},
                            "harm": "not_applicable" if typ == "criteria" else {"H1": True, "H2": True, "H3": True}},
            s2=None, counts=(12, n_sources), unreached_n=0)
        DR.validate(body)
        self._put(article)
        self._put(DR.to_record(aid, body))
        self._put({"id": rid, "record_type": "revision", "schema_version": 1,
                   "article_id": aid, "version": 1, "date": self.now, "trigger": "new",
                   "summary": "合成記事の作成", "changed_claim_ids": [], "correction_outcome": None})
        self.articles.append(article)
        self.profiles.append({"modules": len(modules), "sources": n_sources,
                              "glossary_terms": len(entities), "claims": len(claims),
                              "figures": 1 + int("gl_compare" in modules)})
        return article

    def change_one(self, index=0) -> dict:
        """Change only one persisted draft (the CKG claim contents stay immutable)."""
        article = self.articles[index]
        record = self.store.get("draft", article["id"])
        record["body"]["top"]["summary"][0]["text"] += " 合成ベンチの差分更新として適用上の留保を追記した。"
        DR.validate(record["body"])
        validate_record(record)
        util.atomic_write_json(self.store.root / "records" / "draft" / (article["id"] + ".json"), record)
        return article

    def describe(self):
        return {"seed": self.seed, "fixture_time": self.now,
                "record_counts": dict(self.record_counts),
                "article_types": dict(Counter(a["article_type"] for a in self.articles)),
                "profiles": self.profiles.copy(),
                "entity_article_frequency": dict(sorted(self.entity_frequency.items()))}


def generate(count: int, out_root: Path | str, *, seed=DEFAULT_SEED, now=FIXED_TIME) -> SyntheticCorpus:
    """Seed N schema-valid articles in an external temporary workspace."""
    if count < 1:
        raise ValueError("count must be positive")
    corpus = SyntheticCorpus(out_root, seed=seed, now=now)
    for _ in range(count):
        corpus.append()
    return corpus
