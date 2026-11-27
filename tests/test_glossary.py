"""Glossary selection rules (owner feedback 2026-11-27, D-64): article-specific
technical terms only, general words excluded, at most 15 entries, and the gate
(MC-13) re-ranks a curated draft exactly as S7 ranked it."""

import copy
import unittest

from harness.write import glossary as G
from harness.write import s7_write


class FakeCKG:
    def __init__(self, records=None):
        self.records = records or {}

    def get(self, record_type, rid):
        return self.records.get((record_type, rid))


def entity(eid, name_ja, etype="disease", name_en=None, aliases=()):
    return {"id": eid, "record_type": "entity", "entity_type": etype, "name_ja": name_ja, "name_en": name_en,
            "aliases": [{"text": t, "alias_type": k} for t, k in aliases]}


def claim(cid, ctype):
    return {"id": cid, "record_type": "claim", "claim_type": ctype}


def body_with(conclusion="", summary=(), key_numbers=(), caveats=(), glossary=(), technical_terms=()):
    def blocks(items):
        out = []
        for item in items:
            text, ids = item if isinstance(item, tuple) else (item, [])
            out.append({"type": "claim" if ids else "prose", "text": text, "claim_ids": list(ids)})
        return out
    return {"format": 1, "article_type": "cq",
            "top": {"conclusion": blocks([conclusion] if conclusion else []),
                    "glossary": [{"term": t, "definition": f"{t}の説明。"} for t in glossary],
                    "summary": blocks(summary), "key_numbers": blocks(key_numbers), "japan_box": [],
                    "caveats": blocks(caveats), "cards": [], "sources": []},
            "modules": {}, "technical_terms": list(technical_terms)}


class GeneralWordTests(unittest.TestCase):
    def test_owner_examples_are_general(self):
        for term in ("重要な基本的注意", "禁忌", "薬価", "標準維持量", "脱落・治療中止", "PMDA",
                     "PMDA（医薬品医療機器総合機構）", "添付文書", "副作用", "有害事象", "付帯事項",
                     "禁忌・警告", "用法・用量"):
            with self.subTest(term=term):
                self.assertTrue(G.is_general(term))

    def test_technical_terms_are_not_general(self):
        for term in ("閉塞隅角緑内障", "口腔内崩壊錠（OD錠）", "麦角系・非麦角系", "ジスキネジア", "STN-DBS",
                     "UPDRS PartⅢ", "相対的除外基準（red flags）", "国内添付文書上の禁忌・警告"):
            with self.subTest(term=term):
                self.assertFalse(G.is_general(term))

    def test_generic_vocabulary_is_ranked_not_excluded(self):
        for term in ("オッズ比（OR）", "95%信頼区間（CI）", "RCT（ランダム化比較試験）", "メタ解析", "感度", "幻覚"):
            with self.subTest(term=term):
                self.assertTrue(G.is_generic(term))
                self.assertFalse(G.is_general(term))
        self.assertFalse(G.is_generic("ジスキネジア"))


class RankTests(unittest.TestCase):
    def setUp(self):
        self.ckg = FakeCKG({
            ("entity", "ent_pd"): entity("ent_pd", "パーキンソン病", aliases=[("PD", "abbr")]),
            ("entity", "ent_ld"): entity("ent_ld", "レボドパ", etype="drug", aliases=[("L-ドパ", "ja")]),
            ("entity", "ent_org"): entity("ent_org", "日本神経学会", etype="organization"),
            ("claim", "clm_harm"): claim("clm_harm", "harm"),
            ("claim", "clm_bg"): claim("clm_bg", "background"),
        })
        self.ents = [{"entity_id": "ent_pd", "role": "subject"}, {"entity_id": "ent_ld", "role": "primary"},
                     {"entity_id": "ent_org", "role": "primary"}]

    def terms(self, body, **kw):
        return [c.term for c in G.select(self.ents, body, self.ckg, **kw)]

    def test_priority_order(self):
        body = body_with(
            conclusion="パーキンソン病ではレボドパでジスキネジアが増えます。",
            summary=[("突発的睡眠に注意します。", ["clm_harm"]),
                     ("運動合併症の解説が日本神経学会のガイドラインにあります。メタ解析もあります。", ["clm_bg"])],
            glossary=["メタ解析", "運動合併症", "ジスキネジア", "レボドパ", "突発的睡眠", "線条体", "パーキンソン病",
                      "日本神経学会", "禁忌"],
            technical_terms=["ジスキネジア", "運動合併症", "突発的睡眠"])
        self.assertEqual(self.terms(body), [
            "パーキンソン病", "レボドパ",         # tier 0: main entities (organization is not)
            "ジスキネジア", "突発的睡眠",          # tier 1: conclusion / harm block
            "運動合併症", "日本神経学会",          # tier 2: elsewhere on the top page (marked first)
            "メタ解析",                           # tier 3: generic vocabulary
            "線条体"])                            # tier 4: not on the top page; 禁忌 is excluded

    def test_cap_keeps_best_fifteen(self):
        names = [f"専門語{chr(0x30A2 + i * 2)}症" for i in range(25)]
        body = body_with(conclusion="パーキンソン病。" + "、".join(names[:5]),
                         summary=["、".join(names[5:])], glossary=names + ["パーキンソン病"],
                         technical_terms=names)
        got = self.terms(body)
        self.assertEqual(len(got), G.MAX_TERMS)
        self.assertEqual(got[:6], ["パーキンソン病"] + names[:5])

    def test_duplicates_merge_on_shared_form(self):
        body = body_with(conclusion="パーキンソン病で信頼区間（CI）を示す。",
                         glossary=["信頼区間（CI）", "95%信頼区間（CI）", "相対的除外基準（red flags）", "相対的除外基準",
                                   "パーキンソン病"])
        body["top"]["summary"] = [{"type": "prose", "text": "相対的除外基準を使う。", "claim_ids": []}]
        got = self.terms(body)
        self.assertEqual(sorted(got), sorted(["パーキンソン病", "相対的除外基準（red flags）", "信頼区間（CI）"]))

    def test_term_inside_longer_marked_term_is_not_counted(self):
        self.ckg.records[("entity", "ent_da")] = entity("ent_da", "ドパミンアゴニスト", etype="drug")
        ents = self.ents + [{"entity_id": "ent_da", "role": "primary"}]
        body = body_with(conclusion="ドパミンアゴニストで始めるか。", glossary=["ドパミン", "ドパミンアゴニスト"])
        ranked = {c.term: c for c in G.rank(ents, body, self.ckg)}
        self.assertEqual(ranked["ドパミン"].count, 0)
        self.assertEqual(ranked["ドパミン"].tier, 4)
        self.assertEqual(ranked["ドパミンアゴニスト"].tier, 0)

    def test_main_entity_uses_existing_entry_label(self):
        body = body_with(conclusion="L-ドパで始める。", glossary=["L-ドパ"])
        ranked = G.rank(self.ents, body, self.ckg)
        self.assertEqual(ranked[0].term, "L-ドパ")
        self.assertIsNotNone(ranked[0].entry)

    def test_mechanical_mode_keeps_only_existing_entries(self):
        body = body_with(conclusion="パーキンソン病でジスキネジアと線条体。", glossary=["線条体"],
                         technical_terms=["ジスキネジア"])
        self.assertEqual(self.terms(body, allow_new=False), ["線条体"])
        self.assertEqual(self.terms(body), ["パーキンソン病", "ジスキネジア", "線条体"])


class CheckTests(unittest.TestCase):
    """MC-13: cap, general words, and stability of S7's curation under the gate."""

    def setUp(self):
        self.ckg = FakeCKG({("entity", "ent_pd"): entity("ent_pd", "パーキンソン病"),
                            ("claim", "clm_harm"): claim("clm_harm", "harm")})
        self.article = {"entities": [{"entity_id": "ent_pd", "role": "subject"}]}
        names = [f"専門語{chr(0x30A2 + i * 2)}症" for i in range(30)]
        self.names = names
        self.body = body_with(conclusion="パーキンソン病。" + "、".join(names[:10]),
                              summary=[("、".join(names[10:20]), ["clm_harm"]), "、".join(names[20:])],
                              glossary=names + ["パーキンソン病", "禁忌", "薬価"],
                              technical_terms=names[:12])

    def test_over_cap_and_general_words_fail(self):
        details = G.check(self.article, self.body, self.ckg)
        self.assertTrue(any("上限 15 語" in d for d in details))
        self.assertTrue(any("一般語「禁忌」" in d for d in details))
        self.assertTrue(any("一般語「薬価」" in d for d in details))

    def test_missing_top_ranked_term_fails(self):
        body = copy.deepcopy(self.body)
        body["top"]["glossary"] = [g for g in body["top"]["glossary"] if g["term"] != "パーキンソン病"]
        G.apply(body, G.select(self.article["entities"], body, self.ckg, allow_new=False))
        self.assertIn("専門語「パーキンソン病」が用語集にない", G.check(self.article, body, self.ckg))

    def test_curated_draft_passes_and_is_stable(self):
        body = copy.deepcopy(self.body)
        selected = G.select(self.article["entities"], body, self.ckg)
        G.apply(body, selected)
        terms = [g["term"] for g in body["top"]["glossary"]]
        self.assertEqual(len(terms), 15)
        self.assertNotIn("禁忌", terms)
        self.assertEqual(terms[0], "パーキンソン病")
        self.assertEqual(G.check(self.article, body, self.ckg), [])
        again = copy.deepcopy(body)
        G.apply(again, G.select(self.article["entities"], again, self.ckg))
        self.assertEqual([g["term"] for g in again["top"]["glossary"]], terms)

    def test_few_minor_terms_do_not_stop_the_gate(self):
        """Relaxation (M2 hand-over): entities of top claims outside the 15 are not required."""
        body = body_with(conclusion="パーキンソン病。", glossary=["パーキンソン病"])
        self.assertEqual(G.check(self.article, body, self.ckg), [])


class FakeCtx:
    job_id = "job_0000000000000000"

    def __init__(self):
        self.memos = {}

    def memo(self, key, fn):
        if key not in self.memos:
            self.memos[key] = fn()
        return self.memos[key]


class FakeModels:
    def __init__(self):
        self.calls = []

    def call(self, role, prompt, *, input_text="", schema=None, job_id=None, stage=None, variables=None):
        import json

        class R:
            pass
        terms = json.loads(input_text)["terms"]
        self.calls.append(terms)
        r = R()
        r.output = {"entries": [{"term": t, "reading": "", "definition": f"{t}の定義。"} for t in terms]}
        return r


class S7CurationTests(unittest.TestCase):
    def test_s7_curates_to_cap_and_asks_only_for_missing(self):
        ckg = FakeCKG({("entity", "ent_pd"): entity("ent_pd", "パーキンソン病")})
        ents = [{"entity_id": "ent_pd", "role": "subject"}]
        names = [f"専門語{chr(0x30A2 + i * 2)}症" for i in range(20)]
        body = body_with(conclusion="パーキンソン病と" + "、".join(names), glossary=names[2:] + ["薬価", "禁忌"],
                         technical_terms=names)
        models = FakeModels()
        out = s7_write._complete_glossary(FakeCtx(), models, "題", body, ents, ckg)
        terms = [g["term"] for g in out["top"]["glossary"]]
        self.assertEqual(len(terms), 15)
        self.assertEqual(models.calls, [["パーキンソン病", names[0], names[1]]])
        self.assertEqual(terms[:3], ["パーキンソン病", names[0], names[1]])
        self.assertFalse(any(G.is_general(t) for t in terms))
        self.assertEqual(G.check({"entities": ents}, out, ckg), [])


if __name__ == "__main__":
    unittest.main()
