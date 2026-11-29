"""WP-M2-06 reception judgement: allowlist, attachments, kinds, case consultations, idempotency."""

import json
import os
from pathlib import Path
import tempfile
import unittest

from harness.config import load_config
from harness.reception import (
    EventError, ReceptionStore, fill_reply, judge, load_policy, parse_event, receive,
)
from harness.reception.classify import store_for
from harness.util import ROOT

USER, CHANNEL = "100000000000000001", "200000000000000002"
SITE = "https://kokuren333.github.io/sfmh-site/"
CONFIG = load_config(ROOT / "config" / "sfmh.toml")
ENV = {"SFMH_DISCORD_USER_IDS": USER, "SFMH_DISCORD_CHANNEL_IDS": CHANNEL}


def event(text="", *, message_id="m-1", author=USER, channel=CHANNEL, mentioned=True,
          attachments=(), reply_to=None):
    return parse_event({
        "message_id": message_id, "channel_id": channel, "author_id": author, "text": text,
        "mentioned": mentioned, "reply_to": reply_to, "attachments": list(attachments),
        "received_at": "2026-11-29T10:00:00+09:00",
    })


class _Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name)
        self.policy = load_policy(CONFIG, self.data, environ=ENV)

    def judge(self, text="", **kwargs):
        model = kwargs.pop("model", None)
        return judge(event(text, **kwargs), self.policy, model_classify=model)


class EventShapeTests(unittest.TestCase):
    def test_parse_keeps_ids_as_strings_and_attachment_meta(self):
        e = parse_event({"message_id": 123456789012345678901, "channel_id": "c", "author_id": "a",
                         "text": "問い", "mentioned": True, "received_at": "2026-11-29T10:00:00+09:00",
                         "attachments": [{"filename": "List.CSV", "content_type": "text/csv; charset=utf-8",
                                          "size": 10, "url": "https://example.invalid/x"}]})
        self.assertEqual(e.message_id, "123456789012345678901")
        self.assertEqual(e.attachments[0].extension, ".csv")
        self.assertEqual(e.attachments[0].mime, "text/csv")

    def test_invalid_shapes_raise(self):
        good = {"message_id": "m", "channel_id": "c", "author_id": "a", "text": "",
                "mentioned": True, "received_at": "t"}
        for key, value in (("mentioned", "yes"), ("message_id", ""), ("attachments", {}),
                           ("received_at", None), ("text", 3)):
            with self.subTest(key=key), self.assertRaises(EventError):
                parse_event({**good, key: value})
        with self.assertRaises(EventError):
            parse_event({**good, "attachments": [{"filename": ""}]})


class AllowlistTests(_Base):
    def test_other_user_no_mention_other_channel_are_ignored_without_reply(self):
        for kwargs in ({"author": "999"}, {"mentioned": False}, {"channel": "333"}):
            with self.subTest(**kwargs):
                result = self.judge("高血圧の第一選択薬は", **kwargs)
                self.assertEqual(result.decision, "ignored")
                self.assertIsNone(result.reply)
                self.assertIsNone(result.to_dict()["text"])

    def test_ignored_message_writes_nothing(self):
        store = store_for(self.policy)
        receive(event("高血圧の第一選択薬は", author="999"), self.policy, store=store)
        self.assertEqual(list(self.data.rglob("*")), [])

    def test_empty_allowlist_ignores_everyone(self):
        policy = load_policy(CONFIG, None, environ={})
        self.assertEqual(judge(event("問い"), policy).decision, "ignored")

    def test_private_allowlist_file_under_data_dir(self):
        path = self.data / "reception" / "allowlist.toml"
        path.parent.mkdir(parents=True)
        path.write_text('user_ids = ["u-file"]\nchannel_ids = ["c-file"]\n', encoding="utf-8")
        policy = load_policy(CONFIG, self.data, environ={})
        self.assertEqual(judge(event("問い", author="u-file", channel="c-file"), policy).decision, "accepted")

    def test_config_section_holds_no_ids(self):
        section = CONFIG["reception"]
        self.assertNotIn("user_ids", section)
        self.assertNotIn("channel_ids", section)


class AttachmentTests(_Base):
    def att(self, filename, content_type):
        return {"filename": filename, "content_type": content_type, "size": 100, "url": None}

    def test_image_pdf_other_are_unsupported_with_reason(self):
        cases = [
            (self.att("photo.png", "image/png"), "attachment:image"),
            (self.att("scan.pdf", "application/pdf"), "attachment:pdf"),
            (self.att("notes.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
             "attachment:other"),
            # name and MIME are both checked: a disguised image is refused
            (self.att("list.csv", "image/jpeg"), "attachment:image"),
            (self.att("list.pdf", "text/plain"), "attachment:pdf"),
        ]
        for attachment, reason in cases:
            with self.subTest(filename=attachment["filename"]):
                result = self.judge("一括で", attachments=[attachment])
                self.assertEqual(result.decision, "unsupported")
                self.assertEqual(result.reason, reason)
                self.assertEqual(result.reply["send_kind"], "unsupported")
                self.assertIn(".csv", result.reply["text"])

    def test_one_bad_attachment_refuses_the_message(self):
        result = self.judge("", attachments=[self.att("a.csv", "text/csv"), self.att("b.jpg", "image/jpeg")])
        self.assertEqual(result.decision, "unsupported")

    def test_csv_and_txt_are_batch(self):
        for attachment in (self.att("list.csv", "text/csv; charset=utf-8"), self.att("list.txt", "text/plain"),
                           self.att("LIST.TXT", None)):
            with self.subTest(filename=attachment["filename"]):
                result = self.judge("", attachments=[attachment])
                self.assertEqual((result.decision, result.kind), ("accepted", "batch"))
                self.assertEqual(result.attachments[0]["filename"], attachment["filename"])

    def test_empty_text_without_attachment_is_unsupported(self):
        self.assertEqual(self.judge("   ").reason, "empty_input")


class KindTests(_Base):
    def test_input_formats(self):
        for text, kind in (("高血圧の第一選択薬は何か", "text"), ("10.1056/NEJMoa2034577", "doi"),
                           ("doi:10.1001/jama.2020.1", "doi"), ("PMID: 12345678", "pmid"), ("12345678", "pmid"),
                           ("https://www.mhlw.go.jp/stf/example.html", "url")):
            with self.subTest(text=text):
                result = self.judge(text)
                self.assertEqual((result.decision, result.kind, result.input_kind), ("accepted", "question", kind))
                self.assertEqual(result.classified_by, "rule")
                self.assertEqual(result.text, text)

    def test_identifiers_extracted_from_free_text(self):
        result = self.judge("PMID 3456789 と https://doi.org/10.1000/xyz123 の結果について")
        self.assertEqual(result.identifiers["pmids"], ["3456789"])
        self.assertEqual(result.identifiers["dois"], ["10.1000/xyz123"])

    def test_batch_list(self):
        result = self.judge("- 高血圧の第一選択薬\n- 10.1056/NEJMoa2034577\n- PMID: 123")
        self.assertEqual(result.kind, "batch")
        self.assertEqual([i["input_kind"] for i in result.items], ["text", "doi", "pmid"])
        bare = self.judge("10.1056/NEJMoa2034577\n12345678")
        self.assertEqual(bare.kind, "batch")
        self.assertEqual(len(bare.items), 2)

    def test_freshness_scopes(self):
        cases = [
            (f"{SITE}articles/htn-first-line/ の鮮度を巡回して", "single_article",
             [f"{SITE}articles/htn-first-line/"]),
            ("10.1056/NEJMoa2034577 の鮮度を確認", "source", ["doi:10.1056/NEJMoa2034577"]),
            ("「高血圧治療ガイドライン2019」の鮮度巡回", "source", ["高血圧治療ガイドライン2019"]),
            ("薬剤の記事の鮮度を巡回", "category", ["type:drug"]),
            ("「メトホルミン」の鮮度を巡回", "category", ["entity:メトホルミン"]),
            ("全体の鮮度巡回をお願い", "all", []),
        ]
        for text, scope, values in cases:
            with self.subTest(text=text):
                result = self.judge(text)
                self.assertEqual(result.kind, "freshness_scan")
                self.assertEqual(result.scope, {"kind": scope, "values": values})
                self.assertIsNone(result.needs_clarification)

    def test_freshness_without_scope_is_flagged(self):
        result = self.judge("鮮度巡回して")
        self.assertEqual(result.kind, "freshness_scan")
        self.assertIsNone(result.scope)
        self.assertEqual(result.needs_clarification, "freshness_scope")
        self.assertIn("範囲", fill_reply(result.reply))

    def test_correction_with_site_url(self):
        url = f"{SITE}articles/htn-first-line/"
        result = self.judge(f"{url} の第2章の数字が違うのでは")
        self.assertEqual((result.kind, result.target_urls), ("correction", [url]))
        self.assertEqual(result.url_tiers, [])
        # the site home page is not an article
        self.assertEqual(self.judge(f"{SITE} を見た。高血圧の第一選択は").kind, "question")

    def test_order_batch_before_freshness_before_correction(self):
        url = f"{SITE}articles/a/"
        self.assertEqual(self.judge(f"- {url} 鮮度\n- {SITE}articles/b/").kind, "batch")
        self.assertEqual(self.judge(f"{url} の鮮度を巡回").kind, "freshness_scan")

    def test_model_only_when_rules_undecided(self):
        calls = []
        def model(text):
            calls.append(text)
            return "correction"
        self.assertEqual(self.judge("高血圧の第一選択は", model=model).classified_by, "rule")
        self.assertEqual(calls, [])
        result = self.judge("前に聞いた件の数字が間違っている気がする", model=model)
        self.assertEqual((result.kind, result.classified_by), ("correction", "model"))
        self.assertEqual(result.needs_clarification, "correction_target")
        self.assertEqual(len(calls), 1)

    def test_model_unavailable_or_invalid_falls_back_to_question(self):
        def broken(text):
            raise RuntimeError("model down")
        for model in (None, broken, lambda text: "nonsense"):
            with self.subTest(model=model):
                result = self.judge("最新の知見に更新された点は", model=model)
                self.assertEqual((result.kind, result.classified_by), ("question", "default"))

    def test_tier_x_url_is_trigger_only(self):
        result = self.judge("https://x.com/someone/status/1 で見た話は本当か")
        self.assertEqual(result.url_tiers[0]["tier"], "X")
        self.assertTrue(result.url_tiers[0]["trigger_only"])
        self.assertIn("tier_x_url_trigger_only", result.notes)
        self.assertIn("根拠にはしません", fill_reply(result.reply))
        primary = self.judge("https://www.pmda.go.jp/files/000000.pdf")
        self.assertFalse(primary.url_tiers[0]["trigger_only"])
        self.assertEqual(primary.notes, [])

    def test_reply_slots_for_later_stages(self):
        result = self.judge("高血圧の第一選択薬は")
        self.assertEqual(result.reply["slots"], {"type": None, "job_id": None, "lane": None})
        self.assertIn("{job_id}", result.reply["text"])
        self.assertIn("質問クエリ", result.reply["text"])
        final = fill_reply(result.reply, type="cq", job_id="job_0123456789abcdef", lane="L2")
        self.assertEqual(final, "受け付けました（質問クエリ）。型: cq／ジョブ: job_0123456789abcdef／レーン: L2")
        with self.assertRaises(ValueError):
            fill_reply(result.reply, title="x")


CASE_TEXTS = [
    "72歳男性、発熱と咳が3日続いている。抗菌薬を処方すべきか",
    "うちの患者で血圧が下がらないのですが",
    "当院の症例について相談です。肝機能が悪化しています",
    "45歳の女性で頭痛が続く。どうすればよいですか",
    "3か月の男児が嘔吐している。どうしたらいい？",
    "60代の男性が胸痛を訴えている。どうするべきか",
    "68yo M with chest pain, should I start heparin? 治療方針を教えて",
]
GENERAL_TEXTS = [
    "高血圧の第一選択薬は",
    "65歳以上の女性で骨粗鬆症の第一選択は何か",
    "閉経後女性の骨粗鬆症には何を処方すべきとされているか",
    "18歳未満の男性に使うべきでない薬は",
    "小児の急性中耳炎で抗菌薬はどうすれば適正使用になるか",
    "患者の転倒予防のエビデンスは",
]


class CaseConsultationTests(_Base):
    def test_case_texts_are_rejected_without_keeping_text(self):
        for index, text in enumerate(CASE_TEXTS):
            with self.subTest(text=text):
                result = self.judge(text, message_id=f"case-{index}")
                self.assertEqual(result.decision, "rejected")
                self.assertTrue(result.reason.startswith("case_consultation:"))
                self.assertEqual(result.reply["send_kind"], "reject")
                dumped = json.dumps(result.to_dict(), ensure_ascii=False)
                self.assertNotIn(text, dumped)
                self.assertEqual(result.identifiers, {})

    def test_general_questions_are_not_rejected(self):
        for text in GENERAL_TEXTS:
            with self.subTest(text=text):
                self.assertEqual(self.judge(text).decision, "accepted")

    def test_rejection_precedes_attachment_check(self):
        result = self.judge("うちの患者の画像です", attachments=[{"filename": "x.png", "content_type": "image/png"}])
        self.assertEqual(result.decision, "rejected")

    def test_text_is_not_stored_in_records_or_logs(self):
        store = store_for(self.policy)
        for index, text in enumerate(CASE_TEXTS):
            result = receive(event(text, message_id=f"case-{index}"), self.policy, store=store)
            self.assertEqual(result.decision, "rejected")
        files = [p for p in self.data.rglob("*") if p.is_file()]
        self.assertTrue(files)
        log_lines = self.policy.log_file.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(log_lines), len(CASE_TEXTS))
        for line in log_lines:
            self.assertEqual(set(json.loads(line)), {"message_id", "decision", "reason", "at"})
        for path in files:
            content = path.read_text(encoding="utf-8")
            for text in CASE_TEXTS:
                for fragment in (text, text[:8], "うちの患者", "発熱"):
                    self.assertNotIn(fragment, content, path)
        for path in self.policy.record_dir.glob("*.json"):
            self.assertEqual(set(json.loads(path.read_text(encoding="utf-8"))),
                             {"message_id", "decision", "judged_at"})


class IdempotencyTests(_Base):
    def test_second_receipt_of_same_message_id_is_already_processed(self):
        store = store_for(self.policy)
        first = receive(event("高血圧の第一選択薬は", message_id="dup"), self.policy, store=store)
        second = receive(event("別の本文でも同じ ID", message_id="dup"), self.policy, store=store)
        self.assertEqual(first.decision, "accepted")
        self.assertEqual(second.decision, "already_processed")
        self.assertEqual(second.previous["decision"], "accepted")
        self.assertIsNone(second.reply)
        self.assertEqual(receive(event("問い", message_id="other"), self.policy, store=store).decision, "accepted")

    def test_dry_run_does_not_record(self):
        store = store_for(self.policy)
        receive(event("問い", message_id="dry"), self.policy, store=store, record=False)
        self.assertEqual(receive(event("問い", message_id="dry"), self.policy, store=store).decision, "accepted")
        self.assertEqual(receive(event("問い", message_id="dry"), self.policy, store=store).decision,
                         "already_processed")

    def test_exclusive_record(self):
        store = ReceptionStore(self.data / "seen")
        self.assertTrue(store.record("m", "accepted", "t"))
        self.assertFalse(store.record("m", "rejected", "t2"))
        self.assertEqual(store.seen("m"), {"message_id": "m", "decision": "accepted", "judged_at": "t"})
        self.assertEqual([p.name for p in (self.data / "seen").iterdir() if p.name.startswith(".tmp-")], [])


if __name__ == "__main__":
    unittest.main()
