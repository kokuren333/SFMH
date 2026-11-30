"""WS-6: writing_skills fragments wired into the SFMH writing, repair and review prompts.

The fragment wording is never copied here: it is read from the canonical
writing_skills folder (``[writing_skills] dir`` of config/sfmh.toml).
"""

import copy
import hashlib
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import util
from harness.ckg import CKGView, DiffWriter
from harness.config import load_config
from harness.gate import s8_review, s9_gate
from harness.models.fake import FakeModelRunner
from harness.models.prompts import BEGIN, PromptStore
from harness.services import Services
from harness.write import draft as DR
from harness.write import render as R
from harness.write import s7_write
from harness.write import writing_fragments as WF
from tests import test_write_s7 as T7
from tests.fixtures_gate import world as GW
from tests.fixtures_gate.fake_ctx import FakeCtx as GateCtx
from tests.fixtures_write import world as W

PROMPTS = util.ROOT / "prompts"
NEW = {"write_article": "write_article.v6", "write_repair": "write_repair.v5", "review_write": "review_write.v6"}
FRAGMENT_OF = {"write_article": WF.WRITE, "write_repair": WF.WRITE, "review_write": WF.REVIEW}


def canonical_dir() -> Path:
    rel = load_config(util.ROOT / "config" / "sfmh.toml")["writing_skills"]["dir"]
    return (util.ROOT / rel).resolve()


def no_env():
    return mock.patch.dict("os.environ", {WF.ENV: ""})


class FragmentLoadingTests(unittest.TestCase):
    def setUp(self):
        WF.clear_cache()
        self.addCleanup(WF.clear_cache)

    def test_reads_the_canonical_fragments_with_tags_removed(self):
        base = canonical_dir()
        version = json.loads((base / "VERSION.json").read_text(encoding="utf-8"))["version"]
        with no_env():
            for name in WF.FRAGMENT_NAMES:
                with self.subTest(name=name):
                    raw = (base / "fragments" / name).read_bytes()
                    self.assertIn(b"<!--", raw)  # the stored file carries the line tags
                    frag = WF.load(name)
                    self.assertEqual(frag.path, base / "fragments" / name)
                    self.assertNotIn("<!--", frag.text)
                    self.assertNotIn("-->", frag.text)
                    self.assertEqual(frag.text, re.sub(r" ?<!--.*?-->", "", raw.decode("utf-8")).strip())
                    self.assertEqual(frag.sha12, hashlib.sha256(raw).hexdigest()[:12])
                    self.assertEqual(frag.version, version)
                    self.assertEqual(WF.stamp(frag), {"version": version, "fragments": [f"{name}@{frag.sha12}"]})

    def test_strip_tags(self):
        self.assertEqual(WF.strip_tags("一文。 <!-- 条: core-plan -->\n二文。<!-- 条なし: 理由 -->"), "一文。\n二文。")

    def test_never_reads_the_claude_skills_copy(self):
        with no_env():
            self.assertNotIn(".claude", WF.load(WF.WRITE).path.parts)

    def test_environment_variable_overrides_the_config(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / "ws"
            (base / "fragments").mkdir(parents=True)
            (base / "VERSION.json").write_text('{"version": "9.9.9"}', encoding="utf-8")
            (base / "fragments" / WF.WRITE).write_text("## 合成の断片\n- 合成の項目。 <!-- 条: core-plan -->\n",
                                                       encoding="utf-8")
            with mock.patch.dict("os.environ", {WF.ENV: str(base)}):
                frag = WF.load(WF.WRITE)
            self.assertEqual(frag.path, (base / "fragments" / WF.WRITE).resolve())
            self.assertEqual(frag.text, "## 合成の断片\n- 合成の項目。")
            self.assertEqual(frag.version, "9.9.9")

    def test_missing_folder_fragment_or_version_fails_with_the_searched_path(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder) / "ws"
            with mock.patch.dict("os.environ", {WF.ENV: str(base)}):
                with self.assertRaises(WF.WritingSkillsError) as err:
                    WF.load(WF.WRITE)
                self.assertIn(str(base.resolve()), str(err.exception))
                self.assertIn(WF.ENV, str(err.exception))
                (base / "fragments").mkdir(parents=True)
                with self.assertRaises(WF.WritingSkillsError) as err:
                    WF.load(WF.WRITE)
                self.assertIn(str((base / "VERSION.json").resolve()), str(err.exception))
                (base / "VERSION.json").write_text('{"version": "1.0.0"}', encoding="utf-8")
                with self.assertRaises(WF.WritingSkillsError) as err:
                    WF.load(WF.REVIEW)
                self.assertIn(str((base / "fragments" / WF.REVIEW).resolve()), str(err.exception))
                (base / "fragments" / WF.REVIEW).write_text("<!-- 条なし: 空 -->\n", encoding="utf-8")
                with self.assertRaises(WF.WritingSkillsError):
                    WF.load(WF.REVIEW)
                with self.assertRaises(WF.WritingSkillsError):
                    WF.load("write.story.ja.md")  # SFMH has no story pages

    def test_config_location_and_missing_key(self):
        with tempfile.TemporaryDirectory() as folder, no_env():
            rel = Path(folder) / "nowhere"
            with self.assertRaises(WF.WritingSkillsError) as err:
                WF.load(WF.WRITE, {"writing_skills": {"dir": str(rel)}})
            self.assertIn(str(rel.resolve()), str(err.exception))
            with self.assertRaises(WF.WritingSkillsError) as err:
                WF.load(WF.WRITE, {"writing_skills": {}})
            self.assertIn("[writing_skills] dir", str(err.exception))
            # A partial config (tests) falls back to config/sfmh.toml, the one place of the setting.
            self.assertEqual(WF.load(WF.WRITE, {"site": {}}).path, canonical_dir() / "fragments" / WF.WRITE)

    def test_config_requires_the_writing_skills_table(self):
        self.assertEqual(load_config(util.ROOT / "config" / "sfmh.toml")["writing_skills"]["dir"],
                         "../writing_skills")


class PromptOrderTests(unittest.TestCase):
    """① rules → ② fragment → ③ values → task → data, in the three new prompt versions."""

    def setUp(self):
        WF.clear_cache()
        self.addCleanup(WF.clear_cache)
        self.store = PromptStore(PROMPTS)

    def render(self, name):
        with no_env():
            writing, stamp = WF.prompt_variables(FRAGMENT_OF[name])
            frag = WF.load(FRAGMENT_OF[name])
        variables = {"title": "架空薬は架空病を減らすか", "article_type": "cq", **writing}
        if name == "write_article":
            variables["slot_rules"] = "- conclusion（結論）: 必須"
        text, version = self.store.render(name, input_text='{"claims": []}', variables=variables)
        return text, version, frag, stamp

    def test_latest_versions_are_the_ws6_versions(self):
        for name, version in NEW.items():
            with self.subTest(name=name):
                self.assertEqual(self.render(name)[1], version)

    def test_order_rules_fragment_values_task_data(self):
        for name in NEW:
            with self.subTest(name=name):
                text, _v, frag, stamp = self.render(name)
                first_rule = text.index("# ① ")
                fragment_at = text.index(frag.text)
                values_at = text.index("# ③ ")
                task_at = text.index("# ④ ")
                data_at = text.index(BEGIN)
                self.assertLess(first_rule, text.index("# ② "))
                self.assertLess(text.index("# ② "), fragment_at)
                self.assertLess(fragment_at + len(frag.text), values_at)
                self.assertLess(values_at, task_at)
                self.assertLess(task_at, data_at)
                # "the fact rules come first" is written once, at the end of ①.
                self.assertEqual(text.count("## 書き方の指示との関係（事実の規則が先）"), 1)
                relation = text.index("## 書き方の指示との関係（事実の規則が先）")
                self.assertLess(first_rule, relation)
                self.assertLess(relation, text.index("# ② "))
                for item in ("(a)", "(b)", "(c)", "(d)"):
                    self.assertIn(item, text[relation:text.index("# ② ")])
                self.assertNotIn("<!--", text)
                self.assertEqual(stamp["fragments"], [frag.mark])
                # The task part (after ④) has the input; the values part has only the SFMH values.
                self.assertIn("## 入力", text[task_at:data_at])
                self.assertIn("## 出力", text[task_at:data_at])

    def test_source_rules_in_rules_part(self):
        for name in NEW:
            with self.subTest(name=name):
                text = self.render(name)[0]
                rules = text[:text.index("# ② ")]
                self.assertIn("章の名前（例: 日本での扱いの章）とデータの対応づけ", rules)
                self.assertIn("内容を主語にした文の修飾として書いてよい", rules)
                self.assertIn("確実性の段階の言葉で示す", rules)
                self.assertIn("出どころを保って並べて書く", rules)
                # WS-6 CP-3: passive attribution and source years were decided after the comparison.
                self.assertIn("「〜とされています」", rules)
                self.assertIn("発行の年・版・日付は本文に書かない", rules)
                self.assertIn("漢数字への言い換え", rules)
                self.assertNotIn("〇〇年版", text)

    def test_unset_value_slots_are_not_passed(self):
        values = WF.values_text()
        slots = [line.split(":", 1)[0].removeprefix("- ") for line in values.splitlines()]
        self.assertEqual(slots, [s for s, _v, _r in WF.VALUES])
        for unset in WF.UNSET:
            self.assertNotIn(unset, slots)
        for name in NEW:
            with self.subTest(name=name):
                text = self.render(name)[0]
                part = text[text.index("# ③ "):text.index("# ④ ")]
                for unset in WF.UNSET:
                    self.assertNotIn(f"- {unset}:", part)
                self.assertIn("- 文末: です・ます を基調とする", part)
                self.assertIn("- 種別: 物語以外（教科書仕立て）", part)

    def test_d67_d68_rules_kept_in_v5(self):
        old = (PROMPTS / "write_article.v4.md").read_text(encoding="utf-8").replace("\r\n", "\n")
        new = (PROMPTS / "write_article.v5.md").read_text(encoding="utf-8")

        def section(text, heading):
            start = text.index(heading)
            nxt = text.find("\n## ", start + 1)
            return text[start:nxt if nxt != -1 else len(text)]

        changed = "SFSH の物語系の記事のように"
        checked = 0
        for heading in ("## 数字の提示の規則", "## ページの形", "## 数値の書き方"):
            for line in section(old, heading).splitlines()[1:]:
                if not line.strip() or changed in line:
                    continue
                line = line.replace("章の名前は下のスロット一覧", "章の名前は ④ のスロット一覧")
                with self.subTest(line=line[:40]):
                    self.assertIn(line, new)
                    checked += 1
        self.assertGreater(checked, 15)
        rules = new[:new.index("# ② ")]
        self.assertIn("## 数字の提示の規則（D-67", rules)
        self.assertIn("## ページの形（D-68", rules)
        self.assertNotIn("SFSH", new)
        self.assertIn("教科書のように **章ごとに話が進む** 読み物", new)
        self.assertIn("問い→何が分かっているか（どの国・どの種類の資料の結果・推奨かを含めて）→その意味", new)
        self.assertNotIn("どの資料が何を言っているか", new)
        self.assertIn("値の割れた数値の記録はページの後ろに機械が置くので、どちらも書かない", new)

    def test_number_references_are_not_template_variables(self):
        text = self.render("write_article")[0]
        for ref in ("{{num:clm_xxxxxxxxxxxxxxxx:numeric.value}}", "{{num:<id>:numeric.value_part.<i>}}",
                    "{{num:<id>:numeric.source_expression}}", "{{num:...}}"):
            self.assertIn(ref, text)
        repair = self.render("write_repair")[0]
        self.assertIn("{{num:<claim_id>:<path>}}", repair)
        self.assertIn("{{num:<id>:numeric.value_part.0}}", repair)
        self.assertNotRegex(text, r"{{\s*(writing_fragment|writing_values|title|slot_rules)\s*}}")

    def test_repair_keeps_only_the_targeted_places(self):
        text = self.render("write_repair")[0]
        self.assertIn("指摘された箇所 **だけ**", text)
        task = text[text.index("# ④ "):]
        self.assertIn("② の書き方は、書き直すブロックの中だけで使い", task)

    def test_review_style_findings_go_to_advice(self):
        text = self.render("review_write")[0]
        rules = text[:text.index("# ② ")]
        self.assertIn("② の書き方の観点による指摘は、すべて `advice` に入れ、`defects` にしないでください", rules)
        self.assertIn("出どころを書き足させる直し", rules)
        self.assertIn("観点 1 または 4 の `defects`", rules)
        self.assertIn("`advice` にだけ入れます", text[text.index("# ④ "):])

    def test_review_v5_states_g2_3_and_keeps_v4_otherwise(self):
        # D-70: what the reviewer itself judged "not an error" is never a defect (G-2 の 3).
        text = self.render("review_write")[0]
        rules = text[:text.index("# ② ")]
        self.assertIn("自分で誤りでないと判断したものは `defects` に入れない", rules)
        self.assertIn("「誤りに該当しない」「問題はない」「一致している」と書くことになる項目は `defects` ではありません", rules)
        self.assertIn("原文にも無い数字は省略ではありません", rules)
        old = (PROMPTS / "review_write.v4.md").read_text(encoding="utf-8").replace("\r\n", "\n")
        new = (PROMPTS / "review_write.v5.md").read_text(encoding="utf-8").replace("\r\n", "\n")
        old_lines, new_lines = old.splitlines(), new.splitlines()
        self.assertEqual(len(new_lines), len(old_lines) + 1)  # one added bullet, nothing removed
        changed = [line for line in old_lines if line not in new_lines]
        self.assertEqual(len(changed), 1)
        self.assertTrue(changed[0].startswith("- **省略は誤りではない**"))

    def test_old_versions_still_render_with_the_extra_variables(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("write_article.v4.md", "write_repair.v3.md", "review_write.v3.md"):
                shutil.copy(PROMPTS / name, Path(folder) / name)
            store = PromptStore(folder)
            with no_env():
                writing, _stamp = WF.prompt_variables(WF.WRITE)
            text, version = store.render("write_article", input_text="{}", variables={
                "title": "t", "article_type": "cq", "slot_rules": "-", **writing})
            self.assertEqual(version, "write_article.v4")
            self.assertNotIn(writing["writing_fragment"], text)


@mock.patch.object(R, "FIGURES_MODULE", "harness._no_such_figures_module")
class WiringTests(unittest.TestCase):
    """S7 / S8 pass the fragment and values as variables and record only the stamp."""

    def setUp(self):
        WF.clear_cache()
        self.addCleanup(WF.clear_cache)
        env = no_env()
        env.start()
        self.addCleanup(env.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.w = W.cq_world(self.tmp)
        body = W.cq_body(self.w)
        self.top_out = {"top": body["top"], "technical_terms": body["technical_terms"]}
        self.modules = body["modules"]
        self.s1 = {"type": "cq", "title": "薬剤X は脳卒中を減らすか", "slug": W.CQ_SLUG,
                   "article_id": W.hid("art", W.CQ_SLUG), "dedupe_key": "cq:htn|drugx|placebo|stroke",
                   "entities": [{"entity_id": self.w.r["ent_htn"]["id"], "role": "subject"},
                                {"entity_id": self.w.r["ent_drugx"]["id"], "role": "primary"}]}
        self.outputs = {"S1": self.s1, "S5": W.cq_s5(), "S6": {"missing": [], "undefined_terms": [], "advice": []}}

    def ctx(self, runner, generation=1, outputs=None):
        services = Services(config=W.config(), data_dir=self.tmp, models=runner, ckg=self.w.store,
                            extra={"type_defs": {"cq": W.type_def("cq")}})
        return T7.FakeCtx(self.w.job_dir, services, outputs or self.outputs, generation)

    def claims_snapshot(self):
        view = CKGView(self.w.store, self.w.job_dir / "ckg_diff")
        return sorted((json.dumps(c, ensure_ascii=False, sort_keys=True) for c in view.iter("claim")))

    def test_s7_write_and_repair_pass_the_fragment_and_record_the_stamp(self):
        runner = T7.Runner(self.top_out, self.modules)
        s7_write.run(self.ctx(runner))
        frag = WF.load(WF.WRITE)
        top_call = [c for c in runner.calls if c["prompt"] == "write_article"][0]
        self.assertEqual(top_call["variables"]["writing_fragment"], frag.text)
        self.assertEqual(top_call["variables"]["writing_values"], WF.values_text())
        for c in runner.calls:
            if c["prompt"] in ("write_module", "write_glossary"):  # not wired in WS-6
                self.assertNotIn("writing_fragment", c["variables"])
        body = DR.load(self.w.job_dir)
        self.assertEqual(body["meta"]["writing"], {"version": frag.version, "fragments": [frag.mark]})
        self.assertEqual(DR.errors(body), [])
        self.assertNotIn(frag.text, json.dumps(body, ensure_ascii=False))  # no prompt body recorded

        runner.repair = {"replacements": [{"page": "top", "slot": "caveats", "block_index": None, "blocks": [
            {"type": "claim", "text": "長期の効果はまだ分かっていません。", "claim_ids": [self.w.cid("unc")]}]}]}
        outputs = dict(self.outputs, S8={"advice": [{"target": {"page": "top", "slot": "caveats"},
                                                     "text": "見出しを読み手の問いにする"}]})
        runner.calls.clear()
        self.assertEqual(s7_write.run(self.ctx(runner, 2, outputs))["mode"], "repair")
        repair_call = [c for c in runner.calls if c["prompt"] == "write_repair"][0]
        self.assertEqual(repair_call["variables"]["writing_fragment"], frag.text)
        body = DR.load(self.w.job_dir)
        self.assertEqual(body["meta"]["repair_writing"]["fragments"], [frag.mark])
        self.assertEqual(body["meta"]["writing"]["fragments"], [frag.mark])
        self.assertEqual(DR.errors(body), [])

    def test_s7_advice_repair_does_not_drop_claims_or_change_their_records(self):
        runner = T7.Runner(self.top_out, self.modules)
        s7_write.run(self.ctx(runner))
        before_claims = self.claims_snapshot()
        before = DR.load(self.w.job_dir)
        runner.repair = {"replacements": [{"page": "top", "slot": "caveats", "block_index": None,
                                           "blocks": before["top"]["caveats"]}]}
        outputs = dict(self.outputs, S8={"advice": [{"target": {"page": "top", "slot": "caveats"},
                                                     "text": "同じ核の語り直しを縮める"}]})
        self.assertEqual(s7_write.run(self.ctx(runner, 2, outputs))["mode"], "repair")
        after = DR.load(self.w.job_dir)
        self.assertEqual(self.claims_snapshot(), before_claims)  # status / certainty untouched
        self.assertEqual(after["meta"]["excluded_claim_ids"], before["meta"]["excluded_claim_ids"])
        for slot in DR.TOP_SLOTS:
            if slot not in ("caveats", "glossary"):
                self.assertEqual(after["top"][slot], before["top"][slot], slot)


class DisagreeHintTests(unittest.TestCase):
    def test_disagree_hint_points_to_the_back_of_the_page(self):
        claim = {"id": "clm_" + "d" * 16, "claim_type": "key_number", "text": "t", "evidence": [],
                 "numeric": {"value": 0.8}, "double_extraction": {"status": "disagree"}}
        with mock.patch.object(s7_write.D, "is_disagree", return_value=True):
            hint = s7_write.claim_digest(claim, CKGView.__new__(CKGView))["double_extraction"]
        self.assertTrue(hint.startswith("disagree: do not write this number"))
        self.assertIn("back of the page", hint)
        self.assertNotIn("shown in caveats", hint)


class ReviewAdviceTests(unittest.TestCase):
    """Style findings come back as advice: they never stop publication or touch the claims (G-1, M-11 の 2)."""

    JOB = "job_00000000000000aa"

    def setUp(self):
        WF.clear_cache()
        self.addCleanup(WF.clear_cache)
        env = no_env()
        env.start()
        self.addCleanup(env.stop)
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data = Path(self._tmp.name) / "data"
        self.job_dir = self.data / "jobs" / self.JOB
        self.w = GW.World(self.data, self.job_dir)
        self.config = GW.config()
        self.article, self.body = self.w.assemble()
        self.w.save_article(self.article, self.body)
        self.outputs = {"S1": self.w.s1(), "S5": GW.s5_table(), "S7": {"article_id": self.article["id"]}}

    def ctx(self, stage, responses):
        self.models = FakeModelRunner(responses)
        services = Services(self.config, self.data, models=self.models, biblio=self.w.biblio,
                            cache=self.w.cache, ckg=self.w.store)
        return GateCtx(self.job_dir, services, self.outputs, stage=stage)

    def claims(self):
        view = CKGView(self.w.store, self.job_dir / "ckg_diff")
        return sorted(json.dumps(c, ensure_ascii=False, sort_keys=True) for c in view.iter("claim"))

    def test_style_advice_passes_and_leaves_claims_alone(self):
        before = self.claims()
        style = {"defects": [], "advice": [
            {"block_ref": "B0", "text": "同じ核が複数の章で同じ詳しさで語り直されている"},
            {"block_ref": "", "text": "1 文に数値が詰め込まれているので文を分ける"}]}
        ctx = self.ctx("S8", {"review_write": [style]})
        s8 = ctx.finish(s8_review.run(ctx))
        call = self.models.calls[0]
        frag = WF.load(WF.REVIEW)
        self.assertEqual(call["variables"]["writing_fragment"], frag.text)
        self.assertEqual(s8["review"]["writing"], {"version": frag.version, "fragments": [frag.mark]})
        self.assertEqual(s8["defects"], [])
        self.assertEqual(len(s8["advice"]), 2)
        ctx9 = self.ctx("S9", {})
        first = ctx9.finish(s9_gate.run(ctx9))
        self.assertTrue(first["passed"])
        self.assertEqual(first["repairs"], [])
        self.assertEqual(first["failed_gates"], [])
        # Advice goes back once at most; with no return left it is kept and the article passes.
        util.atomic_write_json(self.job_dir / "stages" / "S9" / "output.json",
                               {"article_id": self.article["id"], "returns": self.config["quality"]["gate_repair_limit"]})
        ctx = self.ctx("S8", {"review_write": [copy.deepcopy(style)]})
        ctx.finish(s8_review.run(ctx))
        ctx9 = self.ctx("S9", {})
        last = s9_gate.run(ctx9)
        self.assertTrue(last["passed"])
        self.assertNotIn("_goto", last)
        self.assertEqual(len(last["advice_kept"]), 2)
        self.assertEqual(self.claims(), before)


if __name__ == "__main__":
    unittest.main()
