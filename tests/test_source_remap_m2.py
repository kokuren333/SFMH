"""D-66 remainder (WP-M2-12): S4's fixed source wordings follow the source remap.

S4 writes the source title into a claim's certainty note ("二次情報（題名）の記載に
基づく（R-6-19）") and, for secondary sources, into an attribution prefix
("『題名』によれば、"). The remapped copy of a diff must show the canonical title
there too, but only in those fixed forms and only for claims that came from the
remapped source; the old title used as ordinary words is left as written.
"""

from pathlib import Path
import tempfile
import unittest

from harness import util
from harness.errors import PermanentError
from harness.publish import source_identity as SI

OLD = "Q and A 4−4 運動療法は運動症状改善に有用か"
NEW = "第4章 非薬物療法"


def write_diff(root: Path, records: list[dict]) -> Path:
    diff = root / "ckg_diff"
    ops = []
    for rec in records:
        util.atomic_write_json(diff / rec["record_type"] / f"{rec['id']}.json", rec)
        ops.append({"op": "add", "record_type": rec["record_type"], "id": rec["id"]})
    util.atomic_write_json(diff / "manifest.json", {"ops": ops})
    return diff


def claim(cid, text, note, evidence):
    return {"id": cid, "record_type": "claim", "text": text, "evidence": evidence,
            "certainty": {"level": "moderate", "origin": "source", "note": note}}


def remap_plan(from_title=OLD, to_title=NEW) -> SI.RemapPlan:
    return SI.RemapPlan(
        mapping={"src_old": "src_canon"},
        drop=[["source", "src_old"], ["source_version", "sv_shared"]],
        records=[{"from_source_id": "src_old", "to_source_id": "src_canon",
                  "from_title": from_title, "to_title": to_title,
                  "source_versions": [{"from": "sv_shared", "to": "sv_shared",
                                       "from_label": f"{from_title} 2018（2018年）",
                                       "to_label": f"{to_title} 2018（2018年）"}]}])


class ClaimTitleRemapTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def build(self, claims, extra=()):
        records = [
            {"id": "src_old", "record_type": "source", "title": OLD},
            {"id": "sv_shared", "record_type": "source_version", "source_id": "src_old"},
            {"id": "snp_a", "record_type": "snippet", "source_version_id": "sv_shared", "text": "x"},
            {"id": "snp_other", "record_type": "snippet", "source_version_id": "sv_other", "text": "y"},
            *extra, *claims,
        ]
        return write_diff(self.root, records)

    def mapped(self, diff, plan=None):
        out = SI.write_mapped_diff(diff, self.root / "S11" / "ckg_diff_mapped", plan or remap_plan())
        return out

    def test_certainty_note_and_attribution_get_the_canonical_title(self):
        note = f"出典の記載どおり 二次情報（{OLD}）の記載に基づく（R-6-19）"
        diff = self.build([claim("clm_1", f"『{OLD}』によれば、運動療法は有用である。", note, ["snp_a"])])
        out = self.mapped(diff)
        rec = util.read_json(out / "claim" / "clm_1.json")
        self.assertEqual(rec["certainty"]["note"], f"出典の記載どおり 二次情報（{NEW}）の記載に基づく（R-6-19）")
        self.assertEqual(rec["text"], f"『{NEW}』によれば、運動療法は有用である。")
        self.assertNotIn(OLD, (out / "claim" / "clm_1.json").read_text(encoding="utf-8"))
        check = util.read_json(out.with_name(out.name + SI.TITLE_CHECK_SUFFIX))
        self.assertEqual(check, {"claims_with_remapped_source": 1, "leftovers": []})
        # The job's own diff is untouched.
        self.assertIn(OLD, util.read_json(diff / "claim" / "clm_1.json")["certainty"]["note"])

    def test_full_source_label_is_replaced_in_the_note(self):
        note = f"{OLD} 2018（2018年）の推奨に基づく"
        diff = self.build([claim("clm_1", "運動療法は有用である。", note, ["snp_a"])])
        rec = util.read_json(self.mapped(diff) / "claim" / "clm_1.json")
        self.assertEqual(rec["certainty"]["note"], f"{NEW} 2018（2018年）の推奨に基づく")

    def test_title_used_as_ordinary_words_is_not_replaced(self):
        # A short title that is also an ordinary phrase in the claim.
        plan = remap_plan(from_title="運動療法", to_title=NEW)
        text = "運動療法は運動症状の改善に有用である。"
        note = "運動療法の効果は中等度。二次情報（運動療法）の記載に基づく（R-6-19）"
        diff = self.build([claim("clm_1", text, note, ["snp_a"])])
        out = self.mapped(diff, plan)
        rec = util.read_json(out / "claim" / "clm_1.json")
        self.assertEqual(rec["text"], text)
        self.assertEqual(rec["certainty"]["note"], f"運動療法の効果は中等度。二次情報（{NEW}）の記載に基づく（R-6-19）")
        self.assertEqual(util.read_json(out.with_name(out.name + SI.TITLE_CHECK_SUFFIX))["leftovers"], [])

    def test_claims_from_other_sources_are_not_touched(self):
        note = f"二次情報（{OLD}）の記載に基づく（R-6-19）"
        diff = self.build([claim("clm_2", f"『{OLD}』によれば、別の記載。", note, ["snp_other"])])
        rec = util.read_json(self.mapped(diff) / "claim" / "clm_2.json")
        self.assertEqual(rec["certainty"]["note"], note)
        self.assertEqual(rec["text"], f"『{OLD}』によれば、別の記載。")

    def test_leftover_title_outside_the_fixed_forms_is_recorded_not_stopped(self):
        note = f"（{OLD}）の表に基づく"  # not one of S4's fixed forms
        diff = self.build([claim("clm_1", "運動療法は有用である。", note, ["snp_a"])])
        out = self.mapped(diff)
        self.assertEqual(util.read_json(out / "claim" / "clm_1.json")["certainty"]["note"], note)
        check = util.read_json(out.with_name(out.name + SI.TITLE_CHECK_SUFFIX))
        self.assertEqual(check["leftovers"], [{"claim_id": "clm_1", "field": "certainty.note",
                                               "old_title": OLD, "found": [f"（{OLD}）"]}])

    def test_stop_conditions_are_unchanged(self):
        # A replaced ID left inside text still stops the remap (PermanentError).
        note = "src_old の記載に基づく"
        diff = self.build([claim("clm_1", "運動療法は有用である。", note, ["snp_a"])])
        with self.assertRaises(PermanentError):
            SI.write_mapped_diff(diff, self.root / "S11" / "ckg_diff_mapped",
                                 SI.RemapPlan(mapping={"src_old": "src_canon", "sv_shared": "sv_canon"},
                                              drop=[], records=[]))

    def test_same_output_twice(self):
        # Resume rewrites the copy: the remapped diff must be deterministic.
        from harness.ckg.merge import diff_hash
        note = f"二次情報（{OLD}）の記載に基づく（R-6-19）"
        diff = self.build([claim("clm_1", f"『{OLD}』によれば、有用。", note, ["snp_a"])])
        first = diff_hash(self.mapped(diff))
        self.assertEqual(first, diff_hash(self.mapped(diff)))


if __name__ == "__main__":
    unittest.main()
