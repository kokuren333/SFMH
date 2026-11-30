"""D-116: a record with the ID of a canonical record that differs only in derived fields
uses the canonical version (harness/ckg/derived.py, harness/publish/republish.plan_research,
tools/publish_rewritten.py --with-research). COLLISION_DECISION §2.

Same synthetic world as tests/test_republish_research.py. The job carries every
canonical claim again; the tests rewrite some of them (and some canonical snippets)
in the job's diff the way a redo from S4 re-derives them: other entity IDs,
another claim_type, other entity IDs in a recommendation, another locator.
"""

import contextlib
import copy
import io
import json
import unittest
from pathlib import Path

from harness import util
from harness.ckg import derived
from harness.ckg.diff import DiffWriter, iter_diff
from tests.fixtures_gate import world as W
from tests.test_republish_research import Base
from tools import publish_rewritten as PR


class DerivedFieldsDefinitionTests(unittest.TestCase):
    def claim(self, **kw):
        rec = {"id": "clm_1", "record_type": "claim", "text": "t", "claim_type": "conclusion",
               "entities": [{"entity_id": "ent_a", "role": "population"}],
               "recommendation": {"target_entity_id": "ent_a", "intervention_entity_id": "ent_b",
                                  "direction": "recommend", "strength": "1", "issuer": "X"}}
        rec.update(kw)
        return rec

    def test_the_one_definition(self):
        self.assertEqual(derived.DERIVED_FIELDS, {
            "claim": ("entities", "claim_type",
                      "recommendation.target_entity_id", "recommendation.intervention_entity_id"),
            "snippet": ("locator",)})

    def test_recommendation_is_compared_key_by_key(self):
        a = self.claim()
        b = copy.deepcopy(a)
        b["recommendation"]["intervention_entity_id"] = "ent_c"
        b["recommendation"]["target_entity_id"] = "ent_d"
        self.assertEqual(derived.derived_only("claim", a, b),
                         ["recommendation.intervention_entity_id", "recommendation.target_entity_id"])
        for key, value in (("direction", "against"), ("strength", "2"), ("issuer", "Y")):
            c = copy.deepcopy(b)
            c["recommendation"][key] = value
            self.assertIsNone(derived.derived_only("claim", a, c), key)
            self.assertIn(f"recommendation.{key}", derived.differing_fields("claim", a, c))
        self.assertEqual(derived.differing_fields("claim", a, self.claim(recommendation=None)), ["recommendation"])
        self.assertIsNone(derived.derived_only("claim", a, self.claim(recommendation=None)))

    def test_identical_other_types_and_other_fields(self):
        a = self.claim()
        self.assertIsNone(derived.derived_only("claim", a, copy.deepcopy(a)))
        self.assertEqual(derived.derived_only("claim", a, self.claim(claim_type="background",
                                                                     entities=[])), ["claim_type", "entities"])
        self.assertIsNone(derived.derived_only("claim", a, self.claim(claim_type="background", text="u")))
        self.assertIsNone(derived.derived_only("claim", a, self.claim(id="clm_2", claim_type="background")))
        sv = {"id": "sv_1", "record_type": "source_version", "locator": "a"}
        self.assertIsNone(derived.derived_only("source_version", sv, dict(sv, locator="b")))
        ent = {"id": "ent_1", "record_type": "entity", "entity_type": "drug"}
        self.assertIsNone(derived.derived_only("entity", ent, dict(ent, entity_type="concept")))
        snp = {"id": "snp_1", "record_type": "snippet", "locator": "a", "text": "x"}
        self.assertEqual(derived.derived_only("snippet", snp, dict(snp, locator="b")), ["locator"])
        self.assertIsNone(derived.derived_only("snippet", snp, dict(snp, locator="b", text="y")))


class RenderCompareTests(unittest.TestCase):
    def test_visible_text_and_page_comparison(self):
        self.assertEqual(PR.visible_text("<p>a&amp;b <b>c</b></p><script>x</script><style>y</style>d"),
                         ["a&b", "c", "d"])
        out = PR.compare_pages({"p": "<p>a</p><p>b</p>", "same": "<i>s</i>", "old": "x"},
                               {"p": "<p>a</p><p>c</p>", "same": "<i>s</i>", "new": "y"})
        self.assertEqual(out["same"], {"same": True})
        self.assertEqual(out["p"]["text_changes"], [{"s10": ["b"], "composite": ["c"]}])
        self.assertEqual((out["old"]["only_in"], out["new"]["only_in"]), ("s10", "composite"))
        href = PR.compare_pages({"p": '<a href="u1">t</a>'}, {"p": '<a href="u2">t</a>'})["p"]
        self.assertTrue(href["text_same"])
        self.assertEqual(href["markup_changes"], [{"s10": ['<a href="u1">t'], "composite": ['<a href="u2">t']}])


class CanonicalVersionTests(Base):
    STROKE2 = W.hid("ent", "stroke2")

    def setUp(self):
        super().setUp()
        self.ent = {k: self.w.r[f"ent_{k}"]["id"] for k in ("htn", "drugx", "placebo", "stroke")}

    # -- fixtures ------------------------------------------------------------------
    def records_with_stroke2(self):
        recs = self.research_records()
        recs["stroke2"] = {"id": self.STROKE2, "record_type": "entity", "schema_version": 1,
                           "entity_type": "disease", "name_ja": "脳卒中（別の実体）", "name_en": "stroke 2",
                           "codes": {}, "aliases": []}
        return recs

    def job_with(self, claims=None, snippets=None, *, n=1, records=None, body=None):
        """A research job whose diff holds re-derived versions of canonical claims / snippets."""
        def extra(jw):
            for key, fn in (claims or {}).items():
                rec = copy.deepcopy(self.store.get("claim", self.c(key)))
                fn(rec)
                util.atomic_write_json(jw._path("claim", rec["id"]), rec)
            for key, fn in (snippets or {}).items():
                rec = copy.deepcopy(self.w.r[f"snp_{key}"])
                jw.add(rec)
                fn(rec)  # written as the file of the op (a hash that no longer fits passes no schema)
                util.atomic_write_json(jw._path("snippet", rec["id"]), rec)
        return self.make_research_job(extra=extra, n=n, records=records, body=body)

    def rederived(self):
        """The four kinds of re-derivation of COLLISION_STATE / GATE_BOUNDARY CP-3."""
        def kn1_entities(c):  # entity resolution: the outcome went to another entity
            c["entities"] = [dict(e, entity_id=self.STROKE2) if e["role"] == "outcome" else e for e in c["entities"]]

        def concl_type(c):  # caps.py: an overflowing conclusion demoted to background
            c["claim_type"] = "background"

        def rec_ids(c):  # the recommendation's entity IDs (direction / strength / issuer unchanged)
            c["entities"] = [{"entity_id": self.ent["stroke"], "role": "subject"},
                             {"entity_id": self.ent["placebo"], "role": "intervention"}]
            c["recommendation"] = dict(c["recommendation"], target_entity_id=self.ent["stroke"],
                                       intervention_entity_id=self.ent["placebo"])

        def k1_locator(s):
            s["locator"] = "表 2"
        return {"kn1": kn1_entities, "concl": concl_type, "rec_jp": rec_ids}, {"k1": k1_locator}

    def expected_canonical(self):
        return [{"record_type": "claim", "id": self.c("concl"), "fields": ["claim_type"]},
                {"record_type": "claim", "id": self.c("kn1"), "fields": ["entities"]},
                {"record_type": "claim", "id": self.c("rec_jp"),
                 "fields": ["entities", "recommendation.intervention_entity_id", "recommendation.target_entity_id"]},
                {"record_type": "snippet", "id": self.w.r["snp_k1"]["id"], "fields": ["locator"]}]

    def record_bytes(self, keys):
        return {(rt, rid): self.store._record_path(rt, rid).read_bytes() for rt, rid in keys}

    # -- plan ----------------------------------------------------------------------
    def test_derived_only_differences_use_the_canonical_version(self):
        claims, snippets = self.rederived()
        job = self.job_with(claims, snippets, records=self.records_with_stroke2())
        plan = self.plan(job)
        self.assertTrue(plan.ok, plan.rejected)
        got = sorted(plan.to_dict()["canonical"], key=lambda c: c["id"])
        self.assertEqual(got, sorted(self.expected_canonical(), key=lambda c: c["id"]))
        self.assertEqual(plan.counts()["canonical"], 4)
        keys = [[c["record_type"], c["id"]] for c in self.expected_canonical()]
        for k in keys:
            self.assertNotIn(k, plan.add)
            self.assertNotIn(k, plan.update)
            self.assertNotIn(k, plan.skip)
            self.assertNotIn(tuple(k), plan.records)
        for k in keys[:3]:  # still the job's own claims (the scratch workspace shows their canonical version)
            self.assertIn(k, plan.own)
        # The entity only the job's own version of kn1 used: still added, now referred to by no claim.
        self.assertIn(["entity", self.STROKE2], plan.add)
        self.assertEqual(plan.unreferenced_entities, [self.STROKE2])
        self.assertEqual(plan.unreferenced_by_canonical, [self.STROKE2])

    def test_each_field_outside_the_list_refuses_the_whole_plan(self):
        kn1 = lambda c: c["numeric"].update(value=0.81)  # noqa: E731
        cases = {
            "claim text": ("claim", "sr", lambda c: c.update(text=c["text"] + "（言い換え）")),
            "claim evidence": ("claim", "sr", lambda c: c.update(evidence=c["evidence"] + [self.w.r["snp_k1"]["id"]])),
            "claim numeric": ("claim", "kn1", kn1),
            "claim certainty": ("claim", "sr", lambda c: c["certainty"].update(level="low")),
            "claim jurisdiction": ("claim", "sr", lambda c: c.update(jurisdiction="JP")),
            "claim population": ("claim", "sr", lambda c: c.update(population="別の集団")),
            "claim provenance": ("claim", "sr", lambda c: c["provenance"].update(at="2026-01-01T00:00:00+09:00")),
            "claim status": ("claim", "sr", lambda c: c.update(status="superseded")),
            "recommendation direction": ("claim", "rec_jp", lambda c: c["recommendation"].update(direction="against")),
            "recommendation strength": ("claim", "rec_jp", lambda c: c["recommendation"].update(strength="2")),
            "recommendation issuer": ("claim", "rec_jp", lambda c: c["recommendation"].update(issuer="別の学会")),
            "recommendation removed": ("claim", "rec_jp", lambda c: c.update(recommendation=None)),
            "snippet text": ("snippet", "k1", lambda s: s.update(text=s["text"] + "。")),
            "snippet source version": ("snippet", "k1", lambda s: s.update(source_version_id=self.w.r["sv_sr"]["id"])),
            "snippet hash": ("snippet", "k1", lambda s: s.update(hash="0" * 64)),
        }
        n = 10
        for name, (rt, key, fn) in cases.items():
            for with_derived in (False, True):
                n += 1
                with self.subTest(name, with_derived=with_derived):
                    if rt == "claim":
                        def both(c, fn=fn, with_derived=with_derived):
                            fn(c)
                            if with_derived:
                                c["claim_type"] = "uncertainty" if c["claim_type"] != "uncertainty" else "background"
                        job = self.job_with({key: both}, n=n)
                        where = f"claim/{self.c(key)}"
                    else:
                        def both(s, fn=fn, with_derived=with_derived):
                            fn(s)
                            if with_derived:
                                s["locator"] = "表 9"
                        job = self.job_with(snippets={key: both}, n=n)
                        where = f"snippet/{self.w.r['snp_' + key]['id']}"
                    plan = self.plan(job)
                    self.assertFalse(plan.ok)
                    self.assertIn(f"{where}: 不変のレコードが正本と食い違う", " ".join(plan.rejected))
                    self.assertEqual(plan.canonical, [])

    def test_derived_only_against_a_record_only_another_job_adds_is_refused(self):
        # The rule is about the canonical CKG; between two jobs of one run nothing changes.
        first = self.make_research_job(n=1)
        recs = self.research_records()
        recs["fresh"]["claim_type"] = "uncertainty"
        second = self.make_research_job(n=2, records=recs)
        rc, rep = self.run_research([first, second], dry_run=True)
        self.assertEqual(rc, 1)
        text = " / ".join(rep["jobs"][1]["errors"])
        self.assertIn(f"claim/{W.hid('clm', 'fresh')}: 導出の欄（claim_type）だけが違うが", text)
        self.assertIn("他のジョブの差分", text)

    # -- tool ----------------------------------------------------------------------
    def test_dry_run_reports_the_canonical_versions_and_merges_nothing(self):
        claims, snippets = self.rederived()
        job = self.job_with(claims, snippets, records=self.records_with_stroke2())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc, rep = self.run_research([job], dry_run=True)
        self.assertEqual(rc, 0, self.errors(rep))
        j = rep["jobs"][0]
        self.assertEqual(j["research"]["counts"]["canonical"], 4)
        self.assertEqual(sorted(j["research"]["canonical"], key=lambda c: c["id"]),
                         sorted(self.expected_canonical(), key=lambda c: c["id"]))
        self.assertEqual(j["research"]["unreferenced_by_canonical"], [self.STROKE2])
        self.assertTrue(j["gate"]["passed"])
        self.assertTrue(j["gate"]["build"]["ok"])
        self.assertIn("pages", j["gate"]["render_vs_s10"])
        line = json.loads(out.getvalue().splitlines()[0])
        self.assertIn(f"claim/{self.c('concl')}: claim_type", line["canonical_version"])
        self.assertIn(f"snippet/{self.w.r['snp_k1']['id']}: locator", line["canonical_version"])
        self.assertIsNone(rep["merged"])
        self.assert_nothing_merged()

    def test_merge_keeps_the_canonical_records_byte_for_byte(self):
        claims, snippets = self.rederived()
        job = self.job_with(claims, snippets, records=self.records_with_stroke2())
        keys = [(c["record_type"], c["id"]) for c in self.expected_canonical()]
        before = self.record_bytes(keys)
        rc, rep = self.run_research([job])
        self.assertEqual(rc, 0, self.errors(rep))
        self.assertTrue(rep["merged"])
        self.assertEqual(self.record_bytes(keys), before)
        for rt, rid in keys:
            self.assertEqual(self.store.get(rt, rid), self.w.r[next(k for k, v in self.w.r.items() if v["id"] == rid)])
        # The merged diff holds none of them; the new research and the job-only entity are in it.
        [diff_dir] = sorted((self.data / "logs" / "publish_rewritten").glob("diff_*"))
        merged = {(op["record_type"], op["id"]) for op, _rec in iter_diff(diff_dir / "ckg_diff")}
        self.assertFalse(merged & set(keys))
        self.assertIn(("claim", W.hid("clm", "fresh")), merged)
        self.assertIn(("entity", self.STROKE2), merged)
        self.assertIsNotNone(self.store.get("entity", self.STROKE2))
        art = self.store.get("article", self.article_id)
        self.assertEqual(self.store.get("revision", art["latest_revision"])["version"], 2)
        self.assertEqual(self.db.get(job)["state"], "DONE")
        ev = [json.loads(e["data"]) for e in self.db.events(job) if e["kind"] == PR.EVENT]
        self.assertEqual(ev[0]["research"]["canonical"], 4)
        self.assertEqual(self.store.check(self.w.cache.get_text), [])

    def test_checks_see_the_canonical_version(self):
        # The job demoted the conclusion; the composite shows it as the canonical conclusion,
        # so S8 / S9 and the build see what the canonical CKG holds.
        claims, _ = self.rederived()
        job = self.job_with({"concl": claims["concl"]})
        rc, rep = self.run_research([job], dry_run=True)
        self.assertEqual(rc, 0, self.errors(rep))
        captured = {}
        real = PR.machine_s8

        def spy(ctx, services):
            from harness.gate import s8_review
            captured.update({c["id"]: c for c in s8_review.job_claims(ctx)})
            return real(ctx, services)
        PR.machine_s8 = spy
        try:
            self.run_research([job], dry_run=True)
        finally:
            PR.machine_s8 = real
        self.assertEqual(captured[self.c("concl")]["claim_type"], "conclusion")

    def test_acceptable_and_refused_records_in_one_job_refuse_everything(self):
        claims, snippets = self.rederived()
        claims["sr"] = lambda c: c.update(text="SR では効果が無かった。")
        job = self.job_with(claims, snippets, records=self.records_with_stroke2())
        rc, rep = self.run_research([job])
        self.assertEqual(rc, 1)
        self.assertIn(f"claim/{self.c('sr')}: 不変のレコードが正本と食い違う（text）", self.errors(rep))
        self.assertIsNone(rep["merged"])
        self.assert_nothing_merged()
        self.assertIsNone(self.store.get("entity", self.STROKE2))
        self.assertNotEqual(self.db.get(job)["state"], "DONE")

    def supersede_canonical(self, key):
        seed = Path(self._tmp.name) / f"supersede_{key}"
        old = copy.deepcopy(self.store.get("claim", self.c(key)))
        DiffWriter(seed, base=self.store).update(dict(old, status="superseded", superseded_by=self.c("spare")))
        self.store.merge(seed / "ckg_diff", self.w.cache.get_text)
        self.assertEqual(self.store.get("claim", self.c(key))["status"], "superseded")

    def test_canonical_version_not_active_is_refused_by_the_existing_rule(self):
        # The draft uses unc (caveats). The canonical unc is superseded; the job's version differs
        # only in its entities, so the canonical version is used, and the draft refers to a claim
        # that is not active: refused as before (load_job).
        self.supersede_canonical("unc")

        def unc_entities(c):
            c["entities"] = [{"entity_id": self.ent["htn"], "role": "subject"}]
        job = self.job_with({"unc": unc_entities})
        plan = self.plan(job)
        self.assertTrue(plan.ok, plan.rejected)
        self.assertEqual([c["id"] for c in plan.canonical], [self.c("unc")])
        rc, rep = self.run_research([job])
        self.assertEqual(rc, 1)
        self.assertIn(f"active で無い: ['{self.c('unc')}']", self.errors(rep))
        self.assert_nothing_merged()

    def test_stale_active_version_of_a_superseded_claim_is_refused(self):
        self.supersede_canonical("unc")

        def stale(c):  # the job still holds the active version, with other entities
            c.update(status="active", entities=[{"entity_id": self.ent["htn"], "role": "subject"}])
            c.pop("superseded_by", None)
        plan = self.plan(self.job_with({"unc": stale}))
        self.assertFalse(plan.ok)
        self.assertIn(f"claim/{self.c('unc')}: 不変のレコードが正本と食い違う（entities, status, superseded_by）",
                      " ".join(plan.rejected))


if __name__ == "__main__":
    unittest.main()
