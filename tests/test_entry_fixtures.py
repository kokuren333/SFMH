"""Shared fixtures for the WP-M2-07 entry tests (no tests here).

Temporary data directory, fake clock, fake job progression and fake published
outputs. Nothing touches the real data directory, models or network.
"""

from datetime import datetime, timedelta
import importlib.util
from pathlib import Path
import tempfile
import unittest

from harness.config import load_config
from harness.entry.config import load_entry_config
from harness.entry.service import EntryService
from harness.jobs import JobDB
from harness.reception.policy import load_policy
from harness.util import ROOT, atomic_write_json, canonical_json

USER = "100000000000000001"
OTHER_USER = "100000000000000009"
CHANNEL = "1569863514401673361"  # #医学要約 (public value in config/entry.toml)
OTHER_CHANNEL = "200000000000000002"
ENV = {"SFMH_DISCORD_USER_IDS": USER, "SFMH_DISCORD_CHANNEL_IDS": ""}
SITE = "https://kokuren333.github.io/sfmh-site/"


class Clock:
    def __init__(self, start="2026-11-29T10:00:00+09:00"):
        self.now = datetime.fromisoformat(start)

    def __call__(self):
        return self.now.isoformat(timespec="seconds")

    def advance(self, seconds=0, hours=0):
        self.now += timedelta(seconds=seconds, hours=hours)


class FakeLauncher:
    def __init__(self, state="ready"):
        self.current = state
        self.started = []

    def state(self, task_name):
        return self.current

    def start(self, task_name):
        self.started.append(task_name)
        self.current = "running"


def load_dispatch():
    path = ROOT / "tools" / "entry" / "hub_reference" / "sfmh_dispatch.py"
    spec = importlib.util.spec_from_file_location("sfmh_dispatch_ref", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class EntryTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / "data"
        self.data.mkdir()
        self.clock = Clock()
        self.config = load_config(ROOT / "config" / "sfmh.toml")
        self.cfg = load_entry_config(self.config, self.data)
        self.policy = load_policy(self.config, self.data, environ=ENV)
        self.db = JobDB(self.data, clock=self.clock)
        self.launcher = FakeLauncher()
        self.service = self.make_service()

    def make_service(self, **overrides):
        overrides.setdefault("launcher", self.launcher)
        return EntryService(self.cfg, self.policy, self.db, clock=self.clock, **overrides)

    # ---- events

    def event(self, text, message_id="900000000000000001", *, author=USER, channel=CHANNEL, mentioned=True,
              reply_to=None, attachments=None):
        data = {"message_id": message_id, "channel_id": channel, "author_id": author,
                "text": f"<@555000000000000000> {text}" if mentioned else text, "mentioned": mentioned,
                "received_at": self.clock(), "attachments": attachments or []}
        if reply_to is not None:
            data["reply_to"] = reply_to
        return data

    # ---- fake job progression

    def set_state(self, job_id, state, *, error=None, stage=None):
        with self.db.transaction() as conn:
            conn.execute("UPDATE jobs SET state=?,error=?,current_stage=COALESCE(?,current_stage),owner=NULL "
                         "WHERE id=?", (state, canonical_json(error) if error else None, stage, job_id))

    def publish_fake(self, job_id, *, slug="parkinson-red-flags", title="パーキンソン病のレッドフラッグ",
                     conclusion="早期の転倒は別の疾患を考える手がかりになります。ほかの所見も確かめます。",
                     certainty="中（ガイドライン記載）", provisional=False, unreached=2, harm_unmet=1,
                     disagree=1):
        """Write the S10/S11 outputs a published job leaves, then mark the job DONE."""
        ws = self.db.workspace(job_id)
        html = ('<article><section class="card conclusion-box" id="conclusion" data-slot="conclusion">'
                '<h2>結論</h2><p class="claim" data-block="claim">' + conclusion +
                '<sup class="cite">[<a href="#s1">1</a>]</sup></p><dl class="facts">'
                '<div class="fact" data-certainty-claim="clm_1" data-certainty="moderate"><dt>確実性</dt>'
                '<dd>' + certainty + '</dd></div></dl></section></article>')
        atomic_write_json(ws / "render" / f"{slug}.json", {
            "slug": slug, "title": title, "article_type": "disease", "pages": {"index.html": html},
            "index_entries": [], "updated": "2026-11-29", "input_hash": "x"})
        items = [{"id": "H1", "passed": False, "note": ""}] * harm_unmet + [{"id": "H2", "passed": True}]
        atomic_write_json(ws / "ckg_diff" / "article" / "art_0000000000000001.json", {
            "id": "art_0000000000000001", "record_type": "article", "slug": slug, "title": title,
            "article_type": "disease", "provisional_type": provisional,
            "claim_usage": [{"claim_id": "clm_a", "page": "top", "slot": "summary"},
                            {"claim_id": "clm_b", "page": "top", "slot": "summary"}],
            "disclosure": {"a": {"type_id": "disease", "type_name": "疾患", "provisional": provisional},
                           "d": {"searches": 3, "fetches": 4, "unreached": unreached, "secondary_conclusion": False},
                           "e": {"applicable": True, "items": items}}})
        for index, cid in enumerate(("clm_a", "clm_b", "clm_c")):
            status = "disagree" if index < disagree or cid == "clm_c" else "agree"
            atomic_write_json(ws / "ckg_diff" / "claim" / f"{cid}.json",
                              {"id": cid, "double_extraction": {"status": status}})
        atomic_write_json(ws / "stages" / "S11" / "output.json", {"commit_sha": "abc", "push_confirmed": True})
        self.set_state(job_id, "DONE", stage="S12")

    def block_fake(self, job_id, *, gates=("G2",), reason="結論の数値が根拠のスニペットに見つからない"):
        ws = self.db.workspace(job_id)
        atomic_write_json(ws / "stages" / "S9" / "output.json",
                          {"passed": False, "failed_gates": list(gates), "block_reason": reason})
        self.set_state(job_id, "GATE_BLOCKED", stage="S9",
                       error={"stage": "S9", "type": "GateBlocked", "message": reason, "attempts": 1, "retries": 0})

    def scan_for(self, needle: str) -> list:
        """Files under the data directory whose bytes contain `needle` (UTF-8)."""
        raw = needle.encode("utf-8")
        hits = []
        for path in self.data.rglob("*"):
            if path.is_file() and raw in path.read_bytes():
                hits.append(str(path.relative_to(self.data)))
        return hits
