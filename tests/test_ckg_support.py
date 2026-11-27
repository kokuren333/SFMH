"""Builders for CKG test records (imported by the other test_ckg_* files)."""

import copy
import hashlib
import unittest

from harness import util
from harness.ckg import record_errors

NOW = "2026-11-27T12:00:00+09:00"
JOB = "job_00000000000000aa"


def hid(prefix: str, name: str) -> str:
    return f"{prefix}_{hashlib.sha256(name.encode()).hexdigest()[:16]}"


def source(name="guideline", tier="A", **kw):
    r = {"id": hid("src", name), "record_type": "source", "schema_version": 1,
         "source_type": "guideline", "title": f"Guideline {name}", "publisher": "Society",
         "tier": tier, "jurisdiction": "JP", "language": "ja",
         "identifiers": {"url": f"https://example.org/{name}"}, "reachability": "open"}
    r.update(kw)
    return r


def source_version(src, text, label="2024"):
    return {"id": util.new_id("source_version", src["identifiers"]["url"], util.sha256_text(text)),
            "record_type": "source_version", "schema_version": 1, "source_id": src["id"],
            "version_label": label, "published_date": "2024-04-01", "retrieved_at": NOW,
            "content_hash": util.sha256_text(text), "cache_ref": None,
            "freshness": {"state": "verified_latest", "checked_at": NOW, "successor_id": None}}


def snippet(sv, text, locator="p.1"):
    return {"id": util.new_id("snippet", sv["id"], text), "record_type": "snippet", "schema_version": 1,
            "source_version_id": sv["id"], "locator": locator, "text": text,
            "snippet_type": "body", "hash": util.sha256_text(text)}


def entity(name_ja, name_en=None, etype="disease", aliases=()):
    return {"id": hid("ent", name_ja), "record_type": "entity", "schema_version": 1,
            "entity_type": etype, "name_ja": name_ja, "name_en": name_en, "codes": {},
            "aliases": [{"text": a, "alias_type": "abbr", "origin": {"job_id": JOB, "source_id": None},
                         "added_at": NOW} for a in aliases]}


MISREAD = {k: "not_applicable" for k in ("subgroup", "analysis_set", "superiority", "noninferiority_margin",
                                         "relative_or_absolute", "endpoint_kind", "prespecified", "interim")}


def claim(name, claim_type, evidence, entities, **kw):
    r = {"id": hid("clm", name), "record_type": "claim", "schema_version": 1,
         "text": f"{name} の主張。", "claim_type": claim_type,
         "entities": [{"entity_id": e["id"], "role": "subject"} for e in entities],
         "evidence": [s["id"] for s in evidence],
         "certainty": {"level": "moderate", "origin": "guideline", "note": None},
         "jurisdiction": "JP", "population": "成人",
         "provenance": {"model": "fake", "job_id": JOB, "stage": "S4", "at": NOW, "prompt_version": "v1"},
         "status": "active"}
    if claim_type == "key_number":
        r["numeric"] = {"measure": "HR", "value": 0.78, "ci_low": 0.66, "ci_high": 0.92, "ci_level": 95,
                        "unit": None, "follow_up": "3年", "arms": [], "population": None}
        r["misread"] = dict(MISREAD, analysis_set="ITT")
    r.update(kw)
    return r


def article(name, entities, claims, svs, **kw):
    r = {"id": hid("art", name), "record_type": "article", "schema_version": 1,
         "slug": name, "article_type": "disease", "provisional_type": False, "dedupe_key": f"disease:{name}",
         "title": f"{name} の記事", "entities": [{"entity_id": entities[0]["id"], "role": "subject"}] +
         [{"entity_id": e["id"], "role": "primary"} for e in entities[1:]],
         "pages": ["top"], "claim_usage": [{"claim_id": c["id"], "page": "top", "slot": "conclusion"} for c in claims],
         "citations": [{"n": i + 1, "source_version_id": sv["id"]} for i, sv in enumerate(svs)],
         "pinned_source_versions": [sv["id"] for sv in svs],
         "disclosure": {"a": "disease", "b": [], "c": "searched", "d": {}, "e": "n/a"},
         "status": "published", "latest_revision": None, "updated_at": NOW}
    r.update(kw)
    return r


GUIDE_TEXT = ("パーキンソン病の初期治療ではレボドパを推奨する。\n"
              "主要評価項目のハザード比は 0.78（95% CI 0.66–0.92）であった。\n"
              "本邦ではレボドパは承認されている。")


def world():
    """A small valid CKG: everything a normal article diff contains."""
    src = source("pd-guideline")
    sv = source_version(src, GUIDE_TEXT)
    s1 = snippet(sv, "パーキンソン病の初期治療ではレボドパを推奨する。", "p.3 CQ1")
    s2 = snippet(sv, "ハザード比は 0.78（95% CI 0.66-0.92）", "p.5 表2")
    s3 = snippet(sv, "本邦ではレボドパは承認されている。", "p.9")
    pd = entity("パーキンソン病", "Parkinson disease", aliases=["PD"])
    ld = entity("レボドパ", "levodopa", etype="drug", aliases=["L-DOPA"])
    reg = claim("reg", "regulatory_jp", [s3], [ld])
    rec = claim("rec", "recommendation", [s1], [pd, ld], jurisdiction="INTL",
                recommendation={"target_entity_id": pd["id"], "intervention_entity_id": ld["id"],
                                "direction": "recommend", "strength": "strong", "issuer": "Society"},
                japan_applicability={"value": "as_is", "basis_claim_ids": [reg["id"]]})
    kn = claim("kn", "key_number", [s2], [pd], decisive=True,
               double_extraction={"status": "agree", "second_value": {"value": 0.78}, "model": "fake2", "note": None})
    concl = claim("concl", "conclusion", [s1], [pd, ld])
    bg = claim("bg", "background", [], [pd])
    art = article("parkinson-initial-treatment", [pd, ld], [concl, kn, rec, reg, bg], [sv])
    texts = {sv["id"]: GUIDE_TEXT}
    return {"src": src, "sv": sv, "s1": s1, "s2": s2, "s3": s3, "pd": pd, "ld": ld, "reg": reg,
            "rec": rec, "kn": kn, "concl": concl, "bg": bg, "art": art, "texts": texts}


def records_in_order(w):
    return [w[k] for k in ("src", "sv", "s1", "s2", "s3", "pd", "ld", "reg", "rec", "kn", "concl", "bg", "art")]


def clone(rec, **kw):
    r = copy.deepcopy(rec)
    r.update(kw)
    return r


class SupportTests(unittest.TestCase):
    def test_world_is_schema_valid(self):
        for rec in records_in_order(world()):
            self.assertEqual(record_errors(rec), [], rec["id"])
