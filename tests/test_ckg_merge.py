import os
import shutil
import tempfile
import unittest
from pathlib import Path

from harness import util
from harness.ckg import CKGStore, CKGView, DiffWriter, RecordInvalid
from harness.ckg.merge import _SimulatedCrash
from harness.errors import MergeRejected, PermanentError
from tests.test_ckg_support import (JOB, NOW, claim, clone, entity, records_in_order, snippet, source,
                                    source_version, world)

JOB2 = "job_00000000000000bb"
JOB3 = "job_00000000000000cc"


def snapshot(store: CKGStore) -> tuple:
    files = {}
    rec_dir = store.root / "records"
    if rec_dir.exists():
        for p in sorted(rec_dir.rglob("*.json")):
            files[p.relative_to(rec_dir).as_posix()] = p.read_bytes()
    return files, store.index.dump()


class CKGTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data = Path(self._tmp.name)
        self.store = CKGStore(self.data / "ckg", now=NOW)
        self.w = world()

    def tearDown(self):
        self._tmp.cleanup()

    def writer(self, job=JOB, base=None):
        return DiffWriter(self.data / "jobs" / job, base=base or self.store, now=NOW)

    def lookup(self, sv_id):
        return self.w["texts"].get(sv_id)

    def merge_world(self):
        dw = self.writer()
        for rec in records_in_order(self.w):
            dw.add(rec)
        return self.store.merge(dw.dir, self.lookup), dw


class NormalMergeTests(CKGTestBase):
    def test_merge_and_lookups(self):
        res, _ = self.merge_world()
        w = self.w
        self.assertEqual(len(res.added), 13)
        self.assertFalse(res.already_merged)
        self.assertEqual(self.store.get("claim", w["kn"]["id"]), w["kn"])
        self.assertTrue(self.store.exists("snippet", w["s1"]["id"]))
        self.assertEqual([r["id"] for r in self.store.iter("entity")], sorted([w["pd"]["id"], w["ld"]["id"]]))
        # dependency graph sv -> claim -> article (R-5-6)
        self.assertEqual(self.store.claims_for_source_version(w["sv"]["id"]),
                         sorted(w[k]["id"] for k in ("reg", "rec", "kn", "concl")))
        self.assertEqual(self.store.articles_for_claim(w["kn"]["id"]), [w["art"]["id"]])
        self.assertEqual(self.store.articles_for_source_version(w["sv"]["id"]), [w["art"]["id"]])
        self.assertEqual(self.store.articles_for_source(w["src"]["id"]), [w["art"]["id"]])
        self.assertEqual(self.store.articles_for_entity(w["ld"]["id"]), [w["art"]["id"]])
        # alias lookups after normalisation (R-5-3/5-5)
        self.assertEqual(self.store.entities_by_alias("l dopa"), [w["ld"]["id"]])
        self.assertEqual(self.store.entities_by_alias("ﾊﾟｰｷﾝｿﾝ病"), [w["pd"]["id"]])
        self.assertEqual(self.store.find_entity("Levodopa", ["PD"]), sorted([w["pd"]["id"], w["ld"]["id"]]))
        self.assertEqual(self.store.find_entity("unknown"), [])
        journal = self.store._read_journal(res.merge_id)
        self.assertEqual(journal["state"], "committed")
        self.assertEqual(journal["at"], NOW)
        self.assertFalse((self.store.root / "staging").exists() and any((self.store.root / "staging").iterdir()))
        self.assertEqual(self.store.check(self.lookup), [])

    def test_ambiguous_abbreviation_returns_all_candidates(self):
        self.merge_world()
        other = entity("肺塞栓症", "pulmonary embolism", aliases=["PE"])
        pe2 = entity("胸水", "pleural effusion", aliases=["PE"])
        dw = self.writer(JOB2)
        dw.add(other)
        dw.add(pe2)
        self.store.merge(dw.dir, self.lookup)
        self.assertEqual(self.store.find_entity("pe"), sorted([other["id"], pe2["id"]]))
        self.assertTrue(self.store.exists("entity", other["id"]) and self.store.exists("entity", pe2["id"]))

    def test_idempotent_same_merge_id(self):
        res, dw = self.merge_world()
        before = snapshot(self.store)
        again = self.store.merge(dw.dir, self.lookup)
        self.assertTrue(again.already_merged)
        self.assertEqual(again.merge_id, res.merge_id)
        self.assertEqual(again.added, res.added)
        self.assertEqual(snapshot(self.store), before)
        self.assertEqual(len(self.store.journals()), 1)
        # explicit merge_id: replay returns the first result; reuse for another diff is refused
        dw2 = self.writer(JOB2)
        dw2.add(entity("本態性振戦", "essential tremor"))
        mid = util.new_id("merge")
        first = self.store.merge(dw2.dir, self.lookup, merge_id=mid)
        self.assertTrue(self.store.merge(dw2.dir, self.lookup, merge_id=mid).already_merged)
        dw3 = self.writer(JOB3)
        dw3.add(entity("ジストニア", "dystonia"))
        with self.assertRaises(PermanentError):
            self.store.merge(dw3.dir, self.lookup, merge_id=mid)
        self.assertEqual(first.merge_id, mid)

    def test_identical_readd_of_content_addressed_record_is_noop(self):
        self.merge_world()
        dw = self.writer(JOB2)
        dw.add(self.w["s1"])
        dw.add(self.w["sv"])
        s4 = snippet(self.w["sv"], "本邦ではレボドパは承認されている", "p.9 再掲")
        dw.add(s4)
        res = self.store.merge(dw.dir, self.lookup)
        self.assertEqual(res.added, [["snippet", s4["id"]]])
        self.assertEqual(len(res.unchanged), 2)

    def test_allowed_updates(self):
        self.merge_world()
        w = self.w
        dw = self.writer(JOB2)
        # freshness of a source_version
        dw.update(clone(w["sv"], freshness={"state": "unknown", "checked_at": NOW, "successor_id": None}))
        # claim content change = new claim + superseded old claim
        new_concl = clone(w["concl"], id="clm_00000000000000c2", text="改訂後の結論。")
        dw.supersede(w["concl"], new_concl)
        # article update to use the new claim
        art = clone(w["art"], claim_usage=[{"claim_id": new_concl["id"], "page": "top", "slot": "conclusion"}])
        dw.update(art)
        # entity alias append (R-5-4)
        dw.add_aliases(w["ld"]["id"], ["ネオドパストン"], alias_type="brand")
        self.store.merge(dw.dir, self.lookup)
        self.assertEqual(self.store.get("source_version", w["sv"]["id"])["freshness"]["state"], "unknown")
        old = self.store.get("claim", w["concl"]["id"])
        self.assertEqual((old["status"], old["superseded_by"]), ("superseded", new_concl["id"]))
        self.assertEqual(self.store.entities_by_alias("ネオドパストン"), [w["ld"]["id"]])
        self.assertEqual(self.store.articles_for_claim(new_concl["id"]), [w["art"]["id"]])
        self.assertEqual(self.store.articles_for_claim(w["concl"]["id"]), [])
        self.assertIn(w["concl"]["id"], self.store.claims_for_source_version(w["sv"]["id"]))
        self.assertNotIn(w["concl"]["id"], self.store.claims_for_source_version(w["sv"]["id"], active_only=True))
        ld = self.store.get("entity", w["ld"]["id"])
        self.assertEqual([a["text"] for a in ld["aliases"]], ["L-DOPA", "ネオドパストン"])
        self.assertEqual(ld["aliases"][1]["origin"], {"job_id": JOB2, "source_id": None})

    def test_concurrent_alias_appends_are_both_kept(self):
        self.merge_world()
        a = self.writer(JOB2)
        b = self.writer(JOB3)
        a.add_aliases(self.w["pd"]["id"], ["パ病"])
        b.add_aliases(self.w["pd"]["id"], ["Parkinson's disease"], alias_type="en")
        self.store.merge(a.dir, self.lookup)
        self.store.merge(b.dir, self.lookup)
        texts = [x["text"] for x in self.store.get("entity", self.w["pd"]["id"])["aliases"]]
        self.assertEqual(texts, ["PD", "パ病", "Parkinson's disease"])


class RejectionTests(CKGTestBase):
    """Each diff carries exactly one violation; the whole diff must be refused, nothing written."""

    def assert_rejected(self, mutate, needle, base_merged=False, extra=None):
        if base_merged:
            self.merge_world()
        before = snapshot(self.store)
        journals = len(self.store.journals())
        dw = self.writer(JOB2)
        recs = {} if base_merged else {k: clone(v) for k, v in self.w.items() if isinstance(v, dict) and "id" in v}
        mutate(recs, dw)
        for rec in recs.values():
            dw.add(rec)
        with self.assertRaises(MergeRejected) as cm:
            self.store.merge(dw.dir, self.lookup)
        joined = "\n".join(cm.exception.violations)
        self.assertIn(needle, joined)
        self.assertEqual(snapshot(self.store), before)
        self.assertEqual(len(self.store.journals()), journals)
        self.assertFalse((self.store.root / "staging").exists() and any((self.store.root / "staging").iterdir()))
        return cm.exception.violations

    def test_missing_snippet_text(self):
        def m(recs, dw):
            recs["s2"] = snippet(recs["sv"], "ハザード比は 0.87", "p.5 表2")
            recs["kn"]["evidence"] = [recs["s2"]["id"]]
        self.assert_rejected(m, "text not found")

    def test_snippet_without_cached_text(self):
        def m(recs, dw):
            self.w["texts"].clear()
        self.assert_rejected(m, "no cached text")

    def test_tier_x_evidence(self):
        def m(recs, dw):
            recs["src"]["tier"] = "X"
        self.assert_rejected(m, "tier X")

    def test_japan_tag_without_proper_basis(self):
        def m(recs, dw):
            recs["rec"]["japan_applicability"]["basis_claim_ids"] = [recs["concl"]["id"]]
        self.assert_rejected(m, "japan_applicability basis")

    def test_japan_tag_without_basis_is_refused_by_schema_already(self):
        def m(recs, dw):
            recs["rec"]["japan_applicability"]["basis_claim_ids"] = []
            with self.assertRaises(RecordInvalid):
                dw.add(recs["rec"])
            # bypass the writer to prove the merge re-validates
            util.atomic_write_json(dw.dir / "claim" / f"{recs['rec']['id']}.json", recs.pop("rec"))
            dw._record_op("add", "claim", self.w["rec"]["id"])
        self.assert_rejected(m, "basis_claim_ids")

    def test_key_number_empty_misread(self):
        def m(recs, dw):
            recs["kn"]["misread"]["interim"] = ""
            util.atomic_write_json(dw.dir / "claim" / f"{recs['kn']['id']}.json", recs.pop("kn"))
            dw._record_op("add", "claim", self.w["kn"]["id"])
        self.assert_rejected(m, "/misread/interim")

    def test_conclusion_without_evidence(self):
        def m(recs, dw):
            recs["concl"]["evidence"] = []
            util.atomic_write_json(dw.dir / "claim" / f"{recs['concl']['id']}.json", recs.pop("concl"))
            dw._record_op("add", "claim", self.w["concl"]["id"])
        self.assert_rejected(m, "/evidence")

    def test_dangling_reference(self):
        def m(recs, dw):
            recs.pop("ld")
        self.assert_rejected(m, "not found (entity)")

    def test_snippet_update(self):
        def m(recs, dw):
            dw.update(clone(self.w["s1"], locator="p.4"))
        self.assert_rejected(m, "immutable", base_merged=True)

    def test_source_version_content_update(self):
        def m(recs, dw):
            dw.update(clone(self.w["sv"], version_label="2025"))
        self.assert_rejected(m, "only 'freshness'", base_merged=True)

    def test_claim_in_place_edit(self):
        def m(recs, dw):
            dw.update(clone(self.w["concl"], text="書き換え。"))
        self.assert_rejected(m, "cannot be changed in place", base_merged=True)

    def test_add_over_existing_with_different_content(self):
        def m(recs, dw):
            dw.add(clone(self.w["art"], title="別題"))
        self.assert_rejected(m, "add of an existing record", base_merged=True)

    def test_update_of_unknown_record(self):
        def m(recs, dw):
            dw.update(entity("未知", "unknown"))
        self.assert_rejected(m, "update of a record not in the CKG", base_merged=True)

    def test_existing_claim_broken_by_source_update(self):
        def m(recs, dw):
            dw.update(clone(self.w["src"], tier="X"))
        self.assert_rejected(m, "tier X", base_merged=True)

    def test_unlisted_diff_file(self):
        def m(recs, dw):
            util.atomic_write_json(dw.dir / "entity" / "ent_00000000000000ff.json", {"x": 1})
        self.assert_rejected(m, "not listed in manifest")


class CrashRecoveryTests(CKGTestBase):
    def test_crash_mid_rename_then_recover(self):
        self.store._crash_after_renames = 5
        dw = self.writer()
        for rec in records_in_order(self.w):
            dw.add(rec)
        with self.assertRaises(_SimulatedCrash):
            self.store.merge(dw.dir, self.lookup)
        # half-renamed: some records present, journal still says intent
        present = sum(1 for _ in (self.store.root / "records").rglob("*.json"))
        self.assertEqual(present, 5)
        [journal] = self.store.journals()
        self.assertEqual(journal["state"], "intent")
        reopened = CKGStore(self.data / "ckg", now=NOW)  # opening recovers
        self.assertEqual(reopened._read_journal(journal["merge_id"])["state"], "committed")
        self.assertEqual(sum(1 for _ in (reopened.root / "records").rglob("*.json")), 13)
        self.assertEqual(reopened.check(self.lookup), [])
        self.assertEqual(reopened.articles_for_claim(self.w["kn"]["id"]), [self.w["art"]["id"]])
        incremental = reopened.index.dump()
        reopened.rebuild_indexes()
        self.assertEqual(reopened.index.dump(), incremental)
        # the replay of the same diff is a no-op
        self.assertTrue(reopened.merge(dw.dir, self.lookup).already_merged)

    def test_hand_built_partial_state(self):
        """Journal on disk, one file renamed, the rest still in staging, index stale."""
        self.merge_world()
        dw = self.writer(JOB2)
        dw.update(clone(self.w["sv"], freshness={"state": "unknown", "checked_at": None, "successor_id": None}))
        new = clone(self.w["concl"], id="clm_00000000000000c2", text="改訂後。")
        dw.supersede(self.w["concl"], new)
        self.store._crash_after_renames = 1
        with self.assertRaises(_SimulatedCrash):
            self.store.merge(dw.dir, self.lookup)
        self.store._crash_after_renames = None
        staging = self.store.root / "staging"
        self.assertTrue(any(staging.rglob("*.json")))
        touched = self.store.recover()
        self.assertEqual(len(touched), 1)
        self.assertFalse(any(staging.rglob("*.json")))
        self.assertEqual(self.store.get("claim", self.w["concl"]["id"])["status"], "superseded")
        self.assertIn(new["id"], self.store.claims_for_source_version(self.w["sv"]["id"]))
        self.assertEqual(self.store.check(self.lookup), [])

    def test_open_does_not_recover_while_another_holder_has_the_lock(self):
        self.store._crash_after_renames = 2
        dw = self.writer()
        for rec in records_in_order(self.w):
            dw.add(rec)
        with self.assertRaises(_SimulatedCrash):
            self.store.merge(dw.dir, self.lookup)
        self.store._crash_after_renames = None
        mid = self.store.journals()[0]["merge_id"]
        with self.store.lock():  # e.g. the publisher, alive and mid-merge
            other = CKGStore(self.data / "ckg", now=NOW)
            self.assertEqual(other._read_journal(mid)["state"], "intent")
            self.assertTrue(any((other.root / "staging").rglob("*.json")))
            with other.lock(blocking=False) as got:
                self.assertFalse(got)
        self.assertEqual(other.recover(), [mid])
        self.assertEqual(other._read_journal(mid)["state"], "committed")

    def test_crash_before_journal_leaves_nothing(self):
        self.merge_world()
        before = snapshot(self.store)
        mid = "mrg_00000000000000dd"
        util.atomic_write_json(self.store.root / "staging" / mid / "entity" / "ent_00000000000000ee.json", {})
        util.atomic_write_json(self.store.root / "generations" / mid / "entity" / "ent_00000000000000ee.json", {})
        self.store.recover()
        self.assertEqual(snapshot(self.store), before)
        self.assertFalse((self.store.root / "generations" / mid).exists())
        self.assertFalse((self.store.root / "staging" / mid).exists())


class IndexAndRollbackTests(CKGTestBase):
    def build_history(self):
        self.merge_world()
        dw = self.writer(JOB2)
        new = clone(self.w["concl"], id="clm_00000000000000c2", text="改訂後。")
        dw.supersede(self.w["concl"], new)
        dw.update(clone(self.w["art"], claim_usage=[{"claim_id": new["id"], "page": "top", "slot": "c"}]))
        dw.add_aliases(self.w["pd"]["id"], ["ぱーきんそんびょう"], alias_type="reading")
        src2 = source("review", tier="B", source_type="review")
        text2 = "レボドパは運動症状を改善する。"
        sv2 = source_version(src2, text2)
        s5 = snippet(sv2, text2)
        mech = claim("mech", "mechanism", [s5], [self.w["ld"]])
        for r in (src2, sv2, s5, mech):
            dw.add(r)
        self.w["texts"][sv2["id"]] = text2
        return self.store.merge(dw.dir, self.lookup)

    def test_rebuild_equals_incremental(self):
        self.build_history()
        incremental = self.store.index.dump()
        self.assertTrue(incremental["alias"])
        os.remove(self.store.index.path)
        self.store.rebuild_indexes()
        self.assertEqual(self.store.index.dump(), incremental)
        os.remove(self.store.index.path)
        CKGStore(self.data / "ckg")  # opening without an index rebuilds it
        self.assertEqual(self.store.index.dump(), incremental)

    def test_rollback_restores_previous_state(self):
        self.merge_world()
        after_first = snapshot(self.store)
        res = self.build_history()
        self.assertNotEqual(snapshot(self.store), after_first)
        gen = self.store.root / "generations" / res.merge_id
        self.assertTrue((gen / "claim" / f"{self.w['concl']['id']}.json").exists())
        self.store.rollback(res.merge_id)
        self.assertEqual(snapshot(self.store), after_first)
        self.assertEqual(self.store._read_journal(res.merge_id)["state"], "rolled_back")
        with self.assertRaises(PermanentError):
            self.store.rollback(res.merge_id)

    def test_only_latest_merge_can_be_rolled_back(self):
        first, _ = self.merge_world()
        self.build_history()
        with self.assertRaises(PermanentError):
            self.store.rollback(first.merge_id)

    def test_rollback_to_empty(self):
        res, _ = self.merge_world()
        self.store.rollback(res.merge_id)
        self.assertEqual(snapshot(self.store), ({}, CKGStore(self.data / "empty").index.dump()))


class ViewAndWriterTests(CKGTestBase):
    def test_view_composes_store_and_diff(self):
        self.merge_world()
        w = self.w
        dw = self.writer(JOB2)
        harm = claim("harm", "harm", [w["s1"]], [w["ld"]])
        art2 = clone(w["art"], id="art_0000000000000a02", slug="levodopa", dedupe_key="drug:levodopa",
                     claim_usage=[{"claim_id": harm["id"], "page": "top", "slot": "harm"}])
        dw.add(harm)
        dw.add(art2)
        dw.add_aliases(w["ld"]["id"], ["LD"])
        view = CKGView(self.store, dw.dir)
        self.assertEqual(view.get("claim", harm["id"]), harm)
        self.assertEqual(view.get("claim", w["kn"]["id"]), w["kn"])
        self.assertIn(harm["id"], view.claims_for_source_version(w["sv"]["id"]))
        self.assertEqual(view.articles_for_claim(harm["id"]), [art2["id"]])
        self.assertEqual(view.articles_for_source_version(w["sv"]["id"]), sorted([w["art"]["id"], art2["id"]]))
        self.assertEqual(view.entities_by_alias("ld"), [w["ld"]["id"]])
        self.assertEqual(view.entities_by_alias("L-DOPA"), [w["ld"]["id"]])  # canonical alias kept
        self.assertEqual(len(list(view.iter("article"))), 2)
        self.assertEqual(self.store.articles_for_claim(harm["id"]), [])  # canonical untouched

    def test_writer_validates_and_tracks_ops(self):
        dw = self.writer()
        with self.assertRaises(RecordInvalid):
            dw.add(clone(self.w["concl"], evidence=[]))
        self.assertEqual(dw.ops(), [])
        self.assertFalse((dw.dir / "claim").exists() and any((dw.dir / "claim").iterdir()))
        dw.add(self.w["pd"])
        dw.add_aliases(self.w["pd"]["id"], ["パ病"])
        self.assertEqual(dw.ops(), [{"op": "add", "record_type": "entity", "id": self.w["pd"]["id"]}])
        self.assertEqual(len(dw.get("entity", self.w["pd"]["id"])["aliases"]), 2)
        with self.assertRaises(KeyError):
            DiffWriter(self.data / "jobs" / JOB3).add_aliases("ent_0000000000000123", ["x"])
        manifest = util.read_json(dw.dir / "manifest.json")
        self.assertEqual(manifest["ops"][0]["op"], "add")


if __name__ == "__main__":
    unittest.main()



class ReadReplicaTests(NormalMergeTests):
    """D-51: CKGStore.reading() serves get() from index.sqlite and matches the JSON files."""

    def test_replica_matches_files_and_follows_rebuild(self):
        self.test_merge_and_lookups()
        store = self.store
        ids = [(rt, r["id"]) for rt in ("claim", "snippet", "entity", "article") for r in store.iter(rt)]
        self.assertTrue(ids)
        with store.reading():
            self.assertIsNotNone(store.index._ro)
            for rt, rid in ids:
                self.assertEqual(store.get(rt, rid), store.get_file(rt, rid))
        self.assertIsNone(store.index._ro)
        (store.root / "index.sqlite").unlink()
        store.rebuild_indexes()
        with store.reading():
            for rt, rid in ids:
                self.assertEqual(store.index.cached_record(rid), store.get_file(rt, rid))
