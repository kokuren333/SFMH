"""SCALE_CONTENT (D-123, D-120): S7 names a scale's scoring claims, checks the breakdown on the
article top and asks for at most one repair; the job's own claims include S4's canonical versions.

Fake model runner, synthetic CKG (GCS-like scale), no network, nothing under data/.
"""

import copy
import json
import re
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from harness import util
from harness.ckg import CKGView
from harness.models.prompts import PromptStore
from harness.research import profiles as P
from harness.services import Services
from harness.write import draft as DR
from harness.write import render as R
from harness.write import render_article, run_structure_checks, s7_write
from harness.write import scoring as SG
from harness.write import structure_checks as SC
from tests import test_write_s7 as T7
from tests.fixtures_write import world as W

TERM = util.ROOT / "templates" / "types" / "term.toml"
SLUG = "gcs"


class Runner(T7.Runner):
    """test_write_s7's fake writer, with definitions for the glossary terms the machine selects."""

    def call(self, role, prompt, *, input_text="", schema=None, job_id=None, stage=None,
             web_search=False, variables=None):
        if prompt == "write_glossary":
            with self.lock:
                self.calls.append({"role": role, "prompt": prompt, "input_text": input_text,
                                   "variables": variables or {}})
            data = json.loads(input_text[input_text.index("{"):input_text.rindex("}") + 1])
            out = {"entries": [{"term": t, "reading": "", "definition": "意識の状態を評価する尺度です。"}
                               for t in data["terms"]]}
            return T7.ModelResult(out, role, "fake-write", "fake", prompt_version="write_glossary.v1")
        return super().call(role, prompt, input_text=input_text, schema=schema, job_id=job_id, stage=stage,
                            web_search=web_search, variables=variables)


def term_def() -> dict:
    with TERM.open("rb") as fh:
        return tomllib.load(fh)


def q(label, value):
    return {"label": label, "value": value, "unit": "点"}


def scale_world(tmp: Path) -> W.World:
    w = W.World(tmp)
    w.source("aid", "GCS 評価補助", jur="INTL", stype="other", year="2018")
    w.source("nice", "Head injury quality standard", jur="OTHER", stype="guideline", year="2014")
    for k, sv, t in [("def", "aid", "The GCS assesses eye opening, verbal and motor responses."),
                     ("e", "aid", "開眼 スコア｜自発開眼｜音声で開眼｜圧迫で開眼｜開眼しない｜4｜3｜2｜1 範囲 1〜4"),
                     ("v", "aid", "言語 スコア｜見当識あり｜混乱｜単語｜音声｜なし｜5｜4｜3｜2｜1 範囲 1〜5"),
                     ("m", "aid", "運動 スコア｜命令に従う｜局在｜正常屈曲｜異常屈曲｜伸展｜なし｜6｜5｜4｜3｜2｜1 範囲 1〜6"),
                     ("t", "aid", "Total score ranges from 3 to 15. 合計 3〜15"),
                     ("b1", "nice", "mild 13〜15"), ("b2", "nice", "moderate 9〜12"), ("b3", "nice", "severe 8以下"),
                     ("hist", "aid", "Forty years after its publication")]:
        w.snippet(k, sv, t)
    w.entity("gcs", "グラスゴー昏睡尺度", "Glasgow Coma Scale", etype="concept", aliases=[("GCS", "abbr")])
    subj = [("gcs", "subject")]
    w.claim("concl", "conclusion", ["def"], subj, jurisdiction="INTL",
            text="グラスゴー昏睡尺度は開眼・言語・運動の反応で意識の状態を評価する尺度である。")
    w.claim("items", "definition", ["def"], subj, jurisdiction="INTL",
            text="グラスゴー昏睡尺度は開眼、言語、運動の 3 つの要素からなる。")

    def domain(key, name, lo, hi, levels):
        w.claim(key, "definition", [key], subj, jurisdiction="INTL",
                text=f"{name}反応は {lo}〜{hi} 点で評価する。",
                numeric={"measure": f"{name}反応の点数", "value": f"{lo}〜{hi}", "unit": "点",
                         "worded_quantities": [{"label": f"{name}反応の点数の範囲", "expression": f"{lo}〜{hi}",
                                                "kind": "range", "unit": "点"}],
                         "quantities": [q(lab, v) for lab, v in levels]})
    domain("e", "開眼", 1, 4, [("自発的に開眼", 4), ("音声で開眼", 3), ("圧迫で開眼", 2), ("開眼しない", 1)])
    domain("v", "言語", 1, 5, [("見当識あり", 5), ("混乱した会話", 4), ("不適切な単語", 3), ("音声のみ", 2), ("発語なし", 1)])
    domain("m", "運動", 1, 6, [("命令に従う", 6), ("局在", 5), ("正常屈曲", 4), ("異常屈曲", 3), ("伸展", 2), ("なし", 1)])
    w.claim("total", "definition", ["t"], subj, jurisdiction="INTL", text="合計点は 3〜15 点の範囲をとる。",
            numeric={"measure": "合計点の範囲", "value": "3〜15", "unit": "点"})
    for key, snp, band, cls in (("b_mild", "b1", "13〜15", "軽症"), ("b_mod", "b2", "9〜12", "中等症")):
        w.claim(key, "criteria_item", [snp], subj, jurisdiction="OTHER", text=f"合計点 {band} 点は{cls}に分類する。",
                criteria_item={"group": "重症度の区分", "order": 1, "logic": "合計点で分類"},
                numeric={"measure": f"{cls}の合計点", "value": band, "unit": "点"})
    w.claim("b_sev", "criteria_item", ["b3"], subj, jurisdiction="OTHER", text="合計点 8 点以下は重症に分類する。",
            criteria_item={"group": "重症度の区分", "order": 3, "logic": "合計点で分類"},
            numeric={"measure": "重症の合計点", "value": 8, "unit": "点",
                     "worded_quantities": [{"label": "重症の合計点", "expression": "8以下", "kind": "inequality",
                                            "unit": "点"}]})
    w.claim("hist", "background", ["hist"], subj, jurisdiction="INTL", text="グラスゴー昏睡尺度は改訂されてきた。")
    return w


def s1_of(w) -> dict:
    gid = w.r["ent_gcs"]["id"]
    return {"type": "term", "title": "GCS（グラスゴー昏睡尺度）とは", "slug": SLUG, "article_id": W.hid("art", SLUG),
            "dedupe_key": "term:gcs", "subject_entity_id": gid,
            "entities": [{"entity_id": gid, "role": "subject", "name_ja": "グラスゴー昏睡尺度", "entity_type": "concept"}]}


def s5_of(w) -> dict:
    ids = sorted(w.cid(k) for k in ("items", "e", "v", "m", "total", "b_mild", "b_mod", "b_sev"))
    return {"profiles": ["scale"], "harm": "not_applicable", "counter": {"searched": False},
            "table": [{"id": "SC2", "status": "pass", "evidence_claim_ids": ids}]}


def block(text, *keys, w):
    return {"type": "claim", "text": text, "claim_ids": [w.cid(k) for k in keys]}


def ref(w, key, path):
    return "{{num:%s:%s}}" % (w.cid(key), path)


def breakdown(w) -> list[dict]:
    """What the writer is asked to write: one block per item, total, bands (numbers only as references)."""
    out = [{"type": "prose", "text": "採点の内訳を、項目ごとに見ていきます。"},
           block("グラスゴー昏睡尺度は開眼、言語、運動の要素からなります。", "items", w=w)]
    for key, name in (("e", "開眼"), ("v", "言語"), ("m", "運動")):
        out.append(block(f"{name}（反応）は {ref(w, key, 'numeric.worded_quantities.0.expression')}点の範囲で評価します。"
                         f"最も良い段階は {ref(w, key, 'numeric.quantities.0.value')}点です。", key, w=w))
    out.append(block(f"合計点は {ref(w, 'total', 'numeric.value')}点の範囲をとります。", "total", w=w))
    out.append(block(f"軽症は合計点 {ref(w, 'b_mild', 'numeric.value')}点、中等症は合計点 {ref(w, 'b_mod', 'numeric.value')}点、"
                     f"重症は合計点 {ref(w, 'b_sev', 'numeric.worded_quantities.0.expression')}です。",
                     "b_mild", "b_mod", "b_sev", w=w))
    return out


def top_without_breakdown(w) -> dict:
    return {"conclusion": [block("グラスゴー昏睡尺度は、開眼・言語・運動の反応で意識の状態を評価する尺度です。", "concl", w=w)],
            "glossary": [], "summary": [block("グラスゴー昏睡尺度は開眼、言語、運動の要素からなります。", "items", w=w)],
            "key_numbers": [], "japan_box": [], "caveats": [], "cards": [], "sources": []}


@mock.patch.object(R, "FIGURES_MODULE", "harness._no_such_figures_module")
class ScoringInS7Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.w = scale_world(self.tmp)
        self.outputs = {"S1": s1_of(self.w), "S5": s5_of(self.w), "S6": {"missing": [], "undefined_terms": []}}

    def tearDown(self):
        self._tmp.cleanup()

    def ctx(self, runner, generation=1):
        services = Services(config=W.config(), data_dir=self.tmp, models=runner, ckg=self.w.store,
                            extra={"type_defs": {"term": term_def()}})
        return T7.FakeCtx(self.w.job_dir, services, self.outputs, generation, job_input={"text": "GCS"})

    def run_s7(self, top, repair=None):
        runner = Runner({"top": top, "technical_terms": []}, {}, repair)
        out = s7_write.run(self.ctx(runner))
        return runner, out, DR.load(self.w.job_dir)

    def payload(self, runner, prompt="write_article"):
        text = [c for c in runner.calls if c["prompt"] == prompt][0]["input_text"]
        return json.loads(text[text.index("{"):text.rindex("}") + 1])

    # -- the reading ---------------------------------------------------------
    def test_fixture_claims_are_read_like_sc2(self):
        c = self.w.cid
        groups = {k: P.scoring_groups(self.w.r[f"clm_{k}"]) for k in ("items", "e", "v", "m", "total", "b_mild", "b_sev", "hist")}
        self.assertEqual(groups["items"], {"items"})
        for k in ("e", "v", "m"):
            self.assertIn("item_scores", groups[k])
        self.assertIn("total", groups["total"])
        self.assertIn("interpretation", groups["b_mild"])
        self.assertIn("interpretation", groups["b_sev"])
        self.assertEqual(groups["hist"], set())
        self.assertTrue(c("e"))

    def test_payload_names_the_scoring_claims_and_their_number_references(self):
        runner, _out, _body = self.run_s7(dict(top_without_breakdown(self.w), summary=breakdown(self.w)))
        sc = self.payload(runner)["scoring"]
        self.assertEqual([g["group"] for g in sc["groups"]], ["items", "item_scores", "total", "interpretation"])
        self.assertEqual(sc["sc2"], "pass")
        self.assertEqual(sc["absent_groups"], [])
        ids = SG.group_ids(sc)
        c = self.w.cid
        self.assertEqual(ids["items"], [c("items")])
        self.assertEqual(sorted(ids["item_scores"]), sorted([c("e"), c("v"), c("m")]))
        self.assertIn(c("total"), ids["total"])
        self.assertEqual(sorted(ids["interpretation"]), sorted([c("b_mild"), c("b_mod"), c("b_sev")]))
        self.assertNotIn(c("hist"), [i for v in ids.values() for i in v])
        claims = {e["id"]: e for g in sc["groups"] for e in g["claims"]}
        self.assertEqual(claims[c("items")]["number_refs"], [])
        self.assertIn("数値ペイロードがない", claims[c("items")]["no_number"])
        e_refs = " ".join(claims[c("e")]["number_refs"])
        self.assertIn(ref(self.w, "e", "numeric.worded_quantities.0.expression"), e_refs)
        self.assertIn("原文の表記「1〜4」", e_refs)
        self.assertIn(ref(self.w, "e", "numeric.quantities.0.value"), e_refs)
        self.assertIn(ref(self.w, "b_sev", "numeric.worded_quantities.0.expression"),
                      " ".join(claims[c("b_sev")]["number_refs"]))
        # Only the top writer gets it, not the detail pages.
        for call in runner.calls:
            if call["prompt"] == "write_module":
                self.assertNotIn('"scoring"', call["input_text"])

    def test_no_repair_call_when_the_breakdown_is_on_the_top(self):
        runner, _out, body = self.run_s7(dict(top_without_breakdown(self.w), summary=breakdown(self.w)))
        self.assertNotIn("write_repair", runner.prompts())
        self.assertEqual(body["meta"]["scoring"]["missing_before"], [])
        self.assertEqual(body["meta"]["scoring"]["repair"], {"called": False})

    def test_missing_groups_trigger_exactly_one_repair_call(self):
        repair = {"replacements": [{"page": "top", "slot": "summary", "block_index": None,
                                    "blocks": breakdown(self.w)}]}
        runner, out, body = self.run_s7(top_without_breakdown(self.w), repair)
        self.assertEqual(out["mode"], "write")
        self.assertEqual(runner.prompts().count("write_repair"), 1)
        sent = self.payload(runner, "write_repair")
        self.assertEqual(sent["repairs"][0]["check_id"], "SCORING")
        self.assertEqual(sent["repairs"][0]["target"], {"page": "top", "slot": "summary", "block_index": None})
        self.assertIn("項目ごとの点数", sent["repairs"][0]["instruction"])
        self.assertEqual(list(sent["current_blocks"]), ["top/summary"])
        self.assertIn("scoring", sent)
        rec = body["meta"]["scoring"]
        self.assertEqual(rec["missing_before"], ["item_scores", "total", "interpretation"])
        self.assertTrue(rec["repair"]["called"])
        self.assertEqual(rec["repair"]["applied"], ["top/summary"])
        self.assertEqual(rec["repair"]["missing_after"], [])
        self.assertEqual(SG.missing_groups({"groups": [{"group": g, "claims": [{"id": i} for i in ids]}
                                                       for g, ids in rec["groups"].items()]}, body), [])
        # Resume: the memoised repair is reused, no second call.
        runner2 = Runner({"top": top_without_breakdown(self.w), "technical_terms": []}, {}, None)
        s7_write.run(self.ctx(runner2))
        self.assertEqual(runner2.prompts().count("write_repair"), 0)

    def test_still_missing_after_the_repair_never_stops(self):
        # The writer returns the slot unchanged: recorded, no second call, no error.
        repair = {"replacements": [{"page": "top", "slot": "summary", "block_index": None,
                                    "blocks": top_without_breakdown(self.w)["summary"]}]}
        runner, out, body = self.run_s7(top_without_breakdown(self.w), repair)
        self.assertEqual(runner.prompts().count("write_repair"), 1)
        rec = body["meta"]["scoring"]["repair"]
        self.assertTrue(rec["called"])
        self.assertEqual(rec["missing_after"], ["item_scores", "total", "interpretation"])
        self.assertEqual(out["mode"], "write")
        # An empty repair output too.
        self._tmp.cleanup()
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.w = scale_world(self.tmp)
        self.outputs = {"S1": s1_of(self.w), "S5": s5_of(self.w), "S6": {"missing": [], "undefined_terms": []}}
        runner, out, body = self.run_s7(top_without_breakdown(self.w), {"replacements": []})
        self.assertEqual(runner.prompts().count("write_repair"), 1)
        self.assertEqual(body["meta"]["scoring"]["repair"]["applied"], [])

    def test_repair_keeps_the_required_conclusion_claim(self):
        # The rewrite is limited to the summary; the conclusion stays, required claims are kept.
        repair = {"replacements": [
            {"page": "top", "slot": "summary", "block_index": None, "blocks": breakdown(self.w)},
            {"page": "top", "slot": "conclusion", "block_index": None, "blocks": []}]}  # not allowed
        _runner, _out, body = self.run_s7(top_without_breakdown(self.w), repair)
        self.assertEqual(body["top"]["conclusion"][0]["claim_ids"], [self.w.cid("concl")])

    def test_breakdown_blocks_pass_the_structure_checks_and_show_the_ranges(self):
        _runner, _out, _body = self.run_s7(dict(top_without_breakdown(self.w), summary=breakdown(self.w)))
        writer = s7_write.DiffWriter(self.w.job_dir)
        article = next(writer.iter("article"))
        draft = next(writer.iter("draft"))
        view = CKGView(self.w.store, self.w.job_dir / "ckg_diff")
        rendered = render_article(article, draft, view, W.config(), type_def=term_def())
        results = run_structure_checks(article, draft, rendered, view, type_def=term_def())
        failed = {r["id"]: r["details"] for r in SC.failed(results)}
        for check in ("R-7-11", "num_refs", "NP-1", "NP-1T", "MC-4"):
            self.assertNotIn(check, failed, failed.get(check))
        text = re.sub(r"<[^>]+>", "", rendered.pages["index.html"])
        text = re.sub(r"\[\d+\]", "", text)
        # thin_fix/measure.py reads one sentence with the domain word and the range.
        for name, rng in (("開眼", "1〜4"), ("言語", "1〜5"), ("運動", "1〜6")):
            self.assertRegex(text, rf"{name}[^。]*{rng}")
        self.assertRegex(text, r"3〜15")
        self.assertRegex(text, r"13〜15[^。]*9〜12[^。]*8以下")

    def test_not_a_scale_gets_no_scoring(self):
        self.outputs["S5"] = dict(s5_of(self.w), profiles=[])
        self.outputs["S1"] = dict(s1_of(self.w), title="グラスゴー")  # no scale name or pattern
        with mock.patch.object(SG.P, "active_profiles", return_value=[]):
            runner, _out, body = self.run_s7(top_without_breakdown(self.w))
        self.assertNotIn('"scoring"', [c for c in runner.calls if c["prompt"] == "write_article"][0]["input_text"])
        self.assertNotIn("write_repair", runner.prompts())
        self.assertNotIn("scoring", body["meta"])


class CanonicalVersionsAreJobClaimsTests(unittest.TestCase):
    """D-120: a claim S4 took from the canonical CKG (not in the diff) is still the job's own claim."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.w = W.cq_world(self.tmp)
        body = W.cq_body(self.w)
        self.top = {"top": body["top"], "technical_terms": body["technical_terms"]}
        self.modules = body["modules"]
        # A canonical conclusion on the broad subject only (not a reuse entity of a CQ), not in the diff.
        self.canon = W.hid("clm", "canonical-version")
        rec = copy.deepcopy(self.w.r["clm_concl"])
        rec.update(id=self.canon, text="高血圧の成人で薬剤X は脳卒中を減らす（正本の版）。",
                   entities=[{"entity_id": self.w.r["ent_htn"]["id"], "role": "subject"}])
        util.atomic_write_json(self.w.store.root / "records" / "claim" / f"{self.canon}.json", rec)
        self.s1 = {"type": "cq", "title": "薬剤X は脳卒中を減らすか", "slug": W.CQ_SLUG, "article_id": W.hid("art", W.CQ_SLUG),
                   "dedupe_key": "cq:htn|drugx|placebo|stroke",
                   "entities": [{"entity_id": self.w.r["ent_htn"]["id"], "role": "subject"},
                                {"entity_id": self.w.r["ent_drugx"]["id"], "role": "primary"}]}

    def tearDown(self):
        self._tmp.cleanup()

    def required(self, outputs):
        runner = T7.Runner(self.top, self.modules)
        services = Services(config=W.config(), data_dir=self.tmp, models=runner, ckg=self.w.store,
                            extra={"type_defs": {"cq": W.type_def("cq")}})
        s7_write.run(T7.FakeCtx(self.w.job_dir, services, outputs))
        text = [c for c in runner.calls if c["prompt"] == "write_article"][0]["input_text"]
        data = json.loads(text[text.index("{"):text.rindex("}") + 1])
        return data["required_top_claim_ids"], {c["id"] for c in data["claims"]}

    def test_s4_canonical_versions_are_required_on_the_top(self):
        base = {"S1": self.s1, "S5": W.cq_s5(), "S6": {"missing": [], "undefined_terms": [], "advice": []}}
        req, cands = self.required(base)  # no S4 output: the diff only (as before)
        self.assertNotIn(self.canon, req)
        self.assertNotIn(self.canon, cands)
        self.assertIn(self.w.cid("concl"), req)
        diff_ids = [c["id"] for c in s7_write.DiffWriter(self.w.job_dir).iter("claim")]
        s4 = {"claim_ids": sorted(diff_ids + [self.canon]),
              "canonical_versions": [{"record_type": "claim", "id": self.canon, "fields": ["claim_type"]}]}
        # A fresh job directory state for the second run (new generation of the memo).
        for p in (self.w.job_dir / "stages" / "S7").glob("memo/*.json"):
            p.unlink()
        req, cands = self.required(dict(base, S4=s4))
        self.assertIn(self.canon, cands)
        self.assertIn(self.canon, req)
        self.assertIn(self.w.cid("concl"), req)

    def test_job_claim_ids_tolerates_a_missing_s4(self):
        ctx = T7.FakeCtx(self.w.job_dir, None, {})
        self.assertEqual(s7_write.job_claim_ids(ctx), {c["id"] for c in s7_write.DiffWriter(self.w.job_dir).iter("claim")})


class PromptRulesTests(unittest.TestCase):
    VARS = {"title": "t", "article_type": "term", "writing_fragment": "-", "writing_values": "-", "slot_rules": "-"}

    def render(self, name):
        return PromptStore(util.ROOT / "prompts").render(name, input_text="{}", variables=self.VARS)

    def test_new_versions_are_selected(self):
        self.assertEqual(self.render("write_article")[1], "write_article.v7")
        self.assertEqual(self.render("write_repair")[1], "write_repair.v6")

    def test_digit_rule_and_breakdown_rules(self):
        for name in ("write_article", "write_repair"):
            text = self.render(name)[0]
            rules = text[:text.index("# ② ")]
            with self.subTest(name=name):
                self.assertIn("**書いてよい数字は 2 種類だけ**", rules)
                self.assertIn("「発表から40年後」", rules)
                self.assertIn("「2つの版」", rules)
                self.assertIn("数字を入れずに文を書く", rules)
                self.assertIn("「項目→説明」型の表", rules)
                self.assertIn("「示していません」", rules)
        art = self.render("write_article")[0]
        self.assertIn("## 採点の内訳（入力に `scoring` があるとき", art)
        self.assertIn("「開眼（E）は {{num:<id>:numeric.value}}点の範囲で評価します。", art)
        self.assertIn("numeric.worded_quantities.0.expression", art)
        rep = self.render("write_repair")[0]
        self.assertIn("**採点の内訳の直し（検査 ID `SCORING`）**", rep)

    def test_v5_and_v4_rules_are_kept(self):
        for old, new in (("write_article.v5.md", "write_article.v6.md"), ("write_repair.v4.md", "write_repair.v5.md")):
            o = (util.ROOT / "prompts" / old).read_text(encoding="utf-8").replace("\r\n", "\n")
            n = (util.ROOT / "prompts" / new).read_text(encoding="utf-8")
            with self.subTest(new=new):
                for line in o.splitlines():
                    self.assertIn(line, n)


if __name__ == "__main__":
    unittest.main()
