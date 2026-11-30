"""GATE_BOUNDARY (THINFIX_DECISION §5 job 2): two gate misreadings and two operational faults.

* D-111 MC-2, source side only: a number written directly after a word ending in two or more
  capital letters is found when a comparison, a score unit or a range follows it
  ("EDSS4.5 以上、又は" -> 4.5). Identifier numbers (HbA1c, CD4, COVID-19) are not read as
  quantities; the body-side numbers (``numbers_in``, R-7-11, MC-4) are unchanged. S4 (D-100)
  uses the same function.
* D-112 NP-1: a value written as in its recorded source wording is not a conversion.
* D-113 a heartbeat survives a transient DB exception; one job's exception does not stop a
  parallel worker from claiming others; both are logged to stderr and the job's events.
* D-114 S7 writes once more when every schema violation is a claim ID of the wrong shape.
"""
import contextlib
import copy
import io
import json
import re
import sqlite3
import tempfile
import threading
import time
import unicodedata
import unittest
from collections import Counter
from datetime import datetime
from pathlib import Path
from unittest import mock

from harness import util
from harness.errors import SchemaError
from harness.extract import double, number_check
from harness.gate import checks as C
from harness.jobs import JobDB, Worker, submit
from harness.jobs.executor import LeaseLost
from harness.services import Services
from harness.write import draft as DR
from harness.write import numbers as NP
from harness.write import render as R
from harness.write import s7_write
from harness.write import structure_checks as SC
from tests.fixtures_jobs.process_worker import CONFIG

# The real EDSS snippets of job_d965fb76e04a55f2 (THIN_FIX CP-R3, 01:26:16 GATE_BLOCKED).
EDSS_SNIPPETS = [
    "＜総合障害度（EDSS）の評価基準＞EDSS4.5 以上を対象とする。",
    "総合障害度(EDSS)に関する評価基準を用いてEDSS4.5以上、又は視覚の重症度分類においてII度、III度、IV度の者を対象とする。",
]
EDSS_CLAIM = {"id": "clm_14cacfce563d8cb6", "record_type": "claim", "status": "active", "claim_type": "key_number",
              "text": "重症度分類では、EDSSが4.5以上の多発性硬化症患者を対象とする。", "evidence": [],
              "numeric": {"arms": [], "ci_high": None, "ci_level": None, "ci_low": None, "follow_up": None,
                          "measure": "EDSS重症度分類の対象閾値", "population": "多発性硬化症患者",
                          "stage": "not_applicable", "unit": None, "value": "4.5以上"}}

# The tokenizer before GATE_BOUNDARY, kept literally: the body side must still read exactly this.
ORIGINAL_NUM_RE = r"(?<![0-9A-Za-z_.])[-+]?(?:\d{1,3}(?:,\d{3})+(?![0-9])(?:\.\d+)?|\d+(?:\.\d+)?)"


def old_number_in_text(value, text):
    """``util.number_in_text`` as it was before D-111 (``_NUM_RE`` tokens only)."""
    try:
        target = float(str(value).replace(",", ""))
    except ValueError:
        return False
    norm = unicodedata.normalize("NFKC", text).replace("−", "-")
    for m in re.finditer(ORIGINAL_NUM_RE, norm):
        token = m.group(0).replace(",", "")
        number = float(token)
        if number == target:
            return True
        if target < 0 and number == -target and token[0] not in "+-":
            k = m.start() - 1
            while k >= 0 and norm[k] in " 　\t":
                k -= 1
            if k >= 0 and norm[k] in util._DASHES:
                k -= 1
                while k >= 0 and norm[k] in " 　\t":
                    k -= 1
                if k < 0 or not norm[k].isdigit():
                    return True
    return False


IDENTIFIER_TEXTS = [
    "HbA1c 7.0%未満を目標とする。", "HbA1c値は7.0%だった。", "CD4陽性T細胞数は200/μLだった。",
    "CD4+ T cells were counted.", "CD4 200以上を維持した。", "COVID-19 の流行期に登録した。",
    "COVID19 の流行期に登録した。", "CHA2DS2-VASc スコア 2 点以上", "FEV1.0%以上を正常とした。",
    "IL6 levels rose.", "Stage3 の患者", "T2DM の患者 30人", "SpO2 90%以上", "PaO2 60 Torr",
    "LUMEN-1 試験", "5-FU を投与した。", "HER2-positive の 20%",
]


class SourceSideCapitalWordTests(unittest.TestCase):
    """D-111: MC-2's reading of the source text."""

    def test_edss_real_example_is_found(self):
        self.assertTrue(util.number_in_text("4.5", "EDSS4.5 以上、又は"))
        self.assertTrue(util.number_in_text("4.5", "EDSS4.5以上、又は"))
        self.assertFalse(old_number_in_text("4.5", "EDSS4.5 以上、又は"))   # the misreading
        self.assertTrue(C.value_in_snippets("4.5以上", "numeric.value", EDSS_SNIPPETS))
        self.assertTrue(C.claim_value_ok(EDSS_CLAIM, "numeric.value", "4.5以上", EDSS_SNIPPETS[:1]))
        self.assertEqual(C.conversion_note("4.5以上", EDSS_SNIPPETS), "")

    def test_other_score_shapes(self):
        for value, text in [("8", "GCS8以下"), ("5", "NIHSS5点"), ("3", "mRS3以上"), ("2.0", "EDSS2.0〜6.5"),
                            ("26", "MoCA26 or more"), ("10", "UPDRS10 points")]:
            self.assertTrue(util.number_in_text(value, text), text)
        # bare, with nothing that reads as a quantity after it: left as before (not found)
        for value, text in [("5", "NIHSS5、"), ("8", "GCS8 の患者")]:
            self.assertFalse(util.number_in_text(value, text), text)

    def test_identifier_numbers_are_not_read_as_quantities(self):
        for text in IDENTIFIER_TEXTS:
            norm = unicodedata.normalize("NFKC", text).replace("−", "-")
            added = [t for t in util.source_number_tokens(norm)
                     if t not in {(m.start(), m.end(), m.group(0)) for m in re.finditer(ORIGINAL_NUM_RE, norm)}]
            self.assertEqual(added, [], text)
            for value in ("1", "2", "4", "6", "3", "19", "1.0", "0", "200", "20", "30", "60", "90", "7.0", "5"):
                self.assertEqual(util.number_in_text(value, text), old_number_in_text(value, text), (value, text))
        for value, text in [("4", "CD4陽性T細胞"), ("4", "CD4+ T cells"), ("1", "HbA1c 7.0%"),
                            ("19", "COVID19 の流行"), ("2", "CHA2DS2-VASc"), ("1.0", "FEV1.0%以上"),
                            ("4", "CD4 200以上")]:
            self.assertFalse(util.number_in_text(value, text), text)

    def test_body_side_extraction_is_unchanged(self):
        self.assertEqual(util._NUM_RE.pattern, ORIGINAL_NUM_RE)
        corpus = IDENTIFIER_TEXTS + EDSS_SNIPPETS + ["EDSS4.5以上が対象。", "GCS8以下では挿管を考える。",
                                                     "RR 0.80（95% CI 0.70–0.91）", "1日1500mg", "合計で18人"]
        for text in corpus:
            norm = unicodedata.normalize("NFKC", text).replace("−", "-")
            self.assertEqual(util.numbers_in(text),
                             [m.group(0).replace(",", "") for m in re.finditer(ORIGINAL_NUM_RE, norm)], text)
        # MC-4 / R-7-11 read prose through numbers_in: the capital-word numbers stay outside it.
        body = DR.empty_body("term")
        body["top"]["summary"] = [{"type": "prose", "text": "EDSS4.5以上、HbA1c、CD4、COVID-19 の流行期の基準。"}]
        self.assertEqual(SC.check_unsourced_claims(body, _CKG())["details"], [])
        self.assertEqual(SC.check_direct_numbers(body, _CKG())["details"], [])
        body["top"]["summary"] = [{"type": "prose", "text": "対象は 4.5 以上。"}]
        self.assertTrue(SC.check_unsourced_claims(body, _CKG())["details"])

    def test_s4_number_check_and_double_extraction_use_the_same_reading(self):
        claim = dict(EDSS_CLAIM, numeric=dict(EDSS_CLAIM["numeric"], value=4.5))
        self.assertEqual(number_check.check(claim, EDSS_SNIPPETS[:1]).main, [])
        with mock.patch.object(util, "source_number_tokens",
                               lambda norm: ((m.start(), m.end(), m.group(0)) for m in util._NUM_RE.finditer(norm))):
            self.assertEqual(number_check.check(claim, EDSS_SNIPPETS[:1]).main, ["numeric.value=4.5"])
        self.assertEqual(double.number_spans(4.5, "EDSS4.5 以上"), [(4, 7)])
        self.assertTrue(double._in_texts(4.5, EDSS_SNIPPETS))
        self.assertEqual(double.number_spans(4, "CD4陽性"), [])

    def test_absent_value_still_fails(self):
        self.assertFalse(C.value_in_snippets("5.0以上", "numeric.value", EDSS_SNIPPETS))
        self.assertFalse(C.claim_value_ok(EDSS_CLAIM, "numeric.value", "4以上", EDSS_SNIPPETS))


class _CKG:
    def __init__(self, *claims):
        self.r = {c["id"]: c for c in claims}

    def get(self, rt, rid):
        return self.r.get(rid) if rt == "claim" else None


def _claim(cid, **numeric):
    return {"id": cid, "record_type": "claim", "status": "active", "claim_type": "key_number", "text": "x",
            "evidence": [], "numeric": {"arms": [], **numeric}}


def ref(cid, path="numeric.value"):
    return "{{num:%s:%s}}" % (cid, path)


class ConversionJudgementTests(unittest.TestCase):
    """D-112: NP-1 asks for the wording only next to a converted value."""

    PL2_98 = _claim("clm_4f36837d24bf7fff", value="98%", source_expression="specificity of 98%", measure="特異度")
    PL2_MD = _claim("clm_fe7bc8d50ba71e04", value="−3.21", source_expression="MD=−3.21", ci_low=-4.49, ci_high=-1.93)
    MOCA = _claim("clm_1f0794ab4c8332d6", value="0.94 or more", source_expression="0.94 or more", measure="感度")
    NUM = _claim("clm_00000000000000a1", value=44, source_expression="44%", unit="%")
    WARI = _claim("clm_00000000000000a2", value=80, source_expression="８割", unit="%")
    WORD = _claim("clm_00000000000000a3", value=29, source_expression="Twenty-nine", conversion="英語の数詞を数字に換算")
    PROP = _claim("clm_00000000000000a4", value=0.05, source_expression="5%")
    MARKED = _claim("clm_00000000000000a5", value=12, source_expression="12 patients", conversion="桁を補った")
    TEXT = _claim("clm_00000000000000a6", value="半数以上", source_expression="半数以上")
    TEXT_OTHER = _claim("clm_00000000000000a7", value="過半数", source_expression="more than half")

    def ckg(self):
        return _CKG(self.PL2_98, self.PL2_MD, self.MOCA, self.NUM, self.WARI, self.WORD, self.PROP, self.MARKED,
                    self.TEXT, self.TEXT_OTHER)

    def test_value_written_as_in_the_wording_passes(self):
        for c in (self.PL2_98, self.PL2_MD, self.MOCA, self.NUM, self.TEXT):
            self.assertFalse(NP.value_converted(c), c["numeric"])
            self.assertEqual(SC._converted_refs(f"値は {ref(c['id'])} だった。", self.ckg()), [], c["id"])

    def test_converted_value_without_the_wording_still_fails(self):
        for c in (self.WARI, self.WORD, self.PROP, self.MARKED, self.TEXT_OTHER):
            self.assertTrue(NP.value_converted(c), c["numeric"])
            self.assertTrue(SC._converted_refs(f"値は {ref(c['id'])} だった。", self.ckg()), c["id"])
            # the wording beside it, as NP-1 asks: passes as before
            self.assertEqual(SC._converted_refs(
                f"値は {ref(c['id'], 'numeric.source_expression')}（換算 {ref(c['id'])}）。", self.ckg()), [], c["id"])

    def test_no_wording_is_not_a_conversion(self):
        self.assertFalse(NP.value_converted(_claim("clm_00000000000000a8", value=3)))
        self.assertFalse(NP.value_converted(_claim("clm_00000000000000a9", value=3, source_expression="  ")))

    def test_np1_on_the_real_pl2_and_moca_blocks(self):
        body = DR.empty_body("term")
        body["top"]["key_numbers"] = [{"type": "claim", "claim_ids": [self.PL2_98["id"]],
                                       "text": f"特異度は {ref(self.PL2_98['id'])} でした。"},
                                      {"type": "claim", "claim_ids": [self.MOCA["id"]],
                                       "text": f"感度は {ref(self.MOCA['id'])} でした。"},
                                      {"type": "claim", "claim_ids": [self.WARI["id"]],
                                       "text": f"施設の {ref(self.WARI['id'])}% が該当した。"}]
        details = SC.check_number_presentation(body, self.ckg())["details"]
        self.assertEqual(len(details), 1, details)
        self.assertIn(self.WARI["id"], details[0])
        self.assertIn("からの換算", details[0])

    def test_writer_hint_and_repair_keep_follow_the_same_rule(self):
        self.assertFalse(any("source_expression" in h for h in s7_write._ref_hints(self.PL2_98)))
        self.assertTrue(any("source_expression" in h for h in s7_write._ref_hints(self.WARI)))


class HeartbeatAndWorkerTests(unittest.TestCase):
    """D-113."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = JobDB(self.temp.name)
        self.services = Services(CONFIG, Path(self.temp.name))
        self.overrides = {}
        self.calls = Counter()

    def stage(self, ctx):
        self.calls[(ctx.job_id, ctx.stage)] += 1
        fn = self.overrides.get(ctx.stage)
        if fn:
            return fn(ctx)
        return {"stage": ctx.stage}

    def pipeline(self):
        return [(f"S{i}", self.stage) for i in range(13)]

    def worker(self, **options):
        return Worker(self.db, self.pipeline(), self.services, sleep=lambda s: None,
                      retry_delay=lambda r: 0, **options)

    def kinds(self, job_id):
        return [e["kind"] for e in self.db.events(job_id)]

    def test_heartbeat_continues_after_a_transient_exception(self):
        job_id = submit(self.db, "調査テスト")["id"]
        real = self.db.heartbeat
        state = {"n": 0}

        def flaky(jid, owner):
            state["n"] += 1
            if state["n"] == 1:
                raise sqlite3.OperationalError("database is locked")
            return real(jid, owner)

        def slow(ctx):
            deadline = time.monotonic() + 5
            while "heartbeat_recovered" not in self.kinds(ctx.job_id):
                if time.monotonic() > deadline:
                    self.fail("heartbeat did not recover")
                ctx.checkpoint("wait")   # check_lease: no LeaseLost after the one exception
                time.sleep(0.01)
            ctx.checkpoint("after")
            return {}

        self.overrides["S4"] = slow
        err = io.StringIO()
        with mock.patch.object(self.db, "heartbeat", flaky), contextlib.redirect_stderr(err):
            self.worker(heartbeat_interval=0.02).run_until_idle()
        self.assertEqual(self.db.get(job_id)["state"], "DONE")
        events = {e["kind"]: json.loads(e["data"]) for e in self.db.events(job_id)}
        self.assertEqual(events["heartbeat_error"]["type"], "OperationalError")
        self.assertFalse(events["heartbeat_error"]["gave_up"])
        self.assertIn("heartbeat_error " + job_id, err.getvalue())
        self.assertIn("database is locked", err.getvalue())

    def test_heartbeat_gives_up_after_the_retry_limit(self):
        job_id = submit(self.db, "調査テスト")["id"]

        def broken(jid, owner):
            raise sqlite3.OperationalError("database is locked")

        def wait_for_loss(ctx):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                ctx.checkpoint("wait")
                time.sleep(0.01)
            self.fail("lease was never given up")

        self.overrides["S4"] = wait_for_loss
        with mock.patch.object(self.db, "heartbeat", broken), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(LeaseLost):
            self.worker(heartbeat_interval=0.01, heartbeat_retries=3).run_until_idle()
        errors = [json.loads(e["data"]) for e in self.db.events(job_id) if e["kind"] == "heartbeat_error"]
        self.assertEqual([e["attempt"] for e in errors], [1, 2, 3])
        self.assertEqual([e["gave_up"] for e in errors], [False, False, True])

    def test_one_job_exception_does_not_stop_claiming(self):
        jobs = [submit(self.db, f"調査テスト{i}")["id"] for i in range(3)]
        first = jobs[0]

        def s4(ctx):
            if ctx.job_id == first:
                raise LeaseLost("Heartbeat failed")   # escapes the executor, as in THIN_FIX CP-R3
            time.sleep(0.3)
            return {}

        self.overrides["S4"] = s4
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(LeaseLost):
            self.worker(parallel=2).run_until_idle()
        # the other two (including the one claimed after the exception) ran to the end
        self.assertEqual([self.db.get(j)["state"] for j in jobs[1:]], ["DONE", "DONE"])
        # the failed job is given back, not left RUNNING under a live owner, and logged
        row = self.db.get(first)
        self.assertEqual((row["state"], row["owner"]), ("QUEUED", None))
        kinds = self.kinds(first)
        self.assertIn("worker_error", kinds)
        self.assertIn("released", kinds)
        data = next(json.loads(e["data"]) for e in self.db.events(first) if e["kind"] == "worker_error")
        self.assertEqual(data["type"], "LeaseLost")
        self.assertIn("Heartbeat failed", data["traceback"])
        self.assertIn("worker_error " + first, err.getvalue())
        self.assertEqual(self.calls[(first, "S4")], 1)        # not claimed again by the same run
        # the next worker picks it up from S4
        self.overrides["S4"] = lambda ctx: {}
        self.worker(parallel=2).run_until_idle()
        self.assertEqual(self.db.get(first)["state"], "DONE")

    def test_release_only_moves_a_job_the_owner_holds(self):
        job_id = submit(self.db, "調査テスト")["id"]
        self.assertIsNone(self.db.release(job_id, "host:1:x"))
        job = self.db.claim("host:1:x")
        self.assertIsNone(self.db.release(job["id"], "host:2:y"))
        self.assertEqual(self.db.release(job["id"], "host:1:x", reason="test"), "QUEUED")
        self.assertEqual(self.db.get(job_id)["state"], "QUEUED")


from tests import test_write_s7 as T7  # noqa: E402
from tests.fixtures_write import world as W  # noqa: E402


class _SeqRunner(T7.Runner):
    """The top call answers ``tops`` in order (the last one repeats)."""

    def __init__(self, tops, modules):
        super().__init__(tops[0], modules)
        self.tops = list(tops)

    def call(self, role, prompt, **kw):
        if prompt == "write_article":
            n = sum(1 for c in self.calls if c["prompt"] == "write_article")
            self.top = self.tops[min(n, len(self.tops) - 1)]
        return super().call(role, prompt, **kw)


@mock.patch.object(R, "FIGURES_MODULE", "harness._no_such_figures_module")
class S7ClaimIdRewriteTests(unittest.TestCase):
    """D-114."""

    setUp = T7.S7Tests.setUp
    tearDown = T7.S7Tests.tearDown
    services = T7.S7Tests.services
    ctx = T7.S7Tests.ctx

    def short_id_top(self):
        bad = copy.deepcopy(self.top_out)
        block = next(b for b in bad["top"]["conclusion"] if b.get("claim_ids"))
        block["claim_ids"] = [block["claim_ids"][0][:-1]]     # 15 hex digits, as clm_9475c16e9939102
        return bad

    def test_short_claim_id_is_written_once_more(self):
        runner = _SeqRunner([self.short_id_top(), self.top_out], self.modules)
        out = s7_write.run(self.ctx(runner))
        self.assertEqual(runner.prompts().count("write_article"), 2)
        self.assertEqual(out["schema_rewrite"]["reason"], "claim_id_shape")
        self.assertRegex(out["schema_rewrite"]["errors"][0], r"claim_ids/0: 'clm_[0-9a-f]{15}' does not match")
        body = DR.load(self.w.job_dir)
        self.assertEqual(DR.errors(body), [])
        # the ID is not completed by the harness: the draft is the second answer
        self.assertEqual(body["top"]["conclusion"], self.top_out["top"]["conclusion"])
        # a resume reuses both memos (no third call)
        s7_write.run(self.ctx(runner))
        self.assertEqual(runner.prompts().count("write_article"), 2)

    def test_only_one_rewrite(self):
        runner = _SeqRunner([self.short_id_top()], self.modules)
        with self.assertRaises(SchemaError) as cm:
            s7_write.run(self.ctx(runner))
        self.assertEqual(runner.prompts().count("write_article"), 2)
        self.assertIn("wrote once more", str(cm.exception))
        self.assertIsNone(DR.load(self.w.job_dir))

    def test_other_schema_violations_are_not_rewritten(self):
        bad = copy.deepcopy(self.top_out)
        bad["top"]["summary"].append({"type": "claim", "text": "出典なしの主張。"})  # no claim_ids
        runner = _SeqRunner([bad, self.top_out], self.modules)
        with self.assertRaises(SchemaError):
            s7_write.run(self.ctx(runner))
        self.assertEqual(runner.prompts().count("write_article"), 1)
        mixed = self.short_id_top()
        mixed["top"]["summary"].append({"type": "claim", "text": "出典なしの主張。"})
        runner = _SeqRunner([mixed, self.top_out], self.modules)
        with self.assertRaises(SchemaError):
            s7_write.run(self.ctx(runner, generation=2))   # a fresh generation: no memo of the first case
        self.assertEqual(runner.prompts().count("write_article"), 1)

    def test_shape_rule(self):
        self.assertTrue(s7_write.claim_id_shape_only(
            ["/top/conclusion/0/claim_ids/0: 'clm_9475c16e9939102' does not match ^clm_[0-9a-f]{16}$",
             "/top/key_numbers/3/claim_ids/0: 'clm_53822c85f59b756' does not match ^clm_[0-9a-f]{16}$"]))
        self.assertFalse(s7_write.claim_id_shape_only([]))
        self.assertFalse(s7_write.claim_id_shape_only(["/top/conclusion/1: missing required 'text'"]))


if __name__ == "__main__":
    unittest.main()
