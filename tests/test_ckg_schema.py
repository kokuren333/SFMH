import unittest

from harness.ckg import RECORD_TYPES, RecordInvalid, record_errors, validate, validate_record
from harness.ckg.schema import load_schema
from tests.test_ckg_support import MISREAD, clone, world


class ValidatorKeywordTests(unittest.TestCase):
    def test_types(self):
        self.assertEqual(validate(1, {"type": "integer"}), [])
        self.assertTrue(validate(True, {"type": "integer"}))
        self.assertTrue(validate(1.5, {"type": "integer"}))
        self.assertEqual(validate(1.5, {"type": "number"}), [])
        self.assertEqual(validate(None, {"type": ["string", "null"]}), [])
        self.assertTrue(validate([], {"type": "object"}))

    def test_object_keywords(self):
        s = {"type": "object", "required": ["a"], "properties": {"a": {"const": 1}}, "additionalProperties": False}
        self.assertEqual(validate({"a": 1}, s), [])
        self.assertTrue(validate({}, s))
        self.assertTrue(validate({"a": 1, "b": 2}, s))
        self.assertTrue(validate({"a": True}, s))  # True is not 1 in JSON Schema
        self.assertTrue(validate({"a": 1, "b": "x"}, dict(s, additionalProperties={"type": "integer"})))

    def test_string_number_array(self):
        self.assertTrue(validate("", {"minLength": 1}))
        self.assertTrue(validate("abcd", {"maxLength": 3}))
        self.assertTrue(validate("x1", {"pattern": "^x$"}))
        self.assertTrue(validate(0, {"minimum": 1}))
        self.assertTrue(validate(5, {"maximum": 4}))
        self.assertTrue(validate([], {"minItems": 1}))
        self.assertTrue(validate([1, "a"], {"items": {"type": "integer"}}))
        self.assertTrue(validate("c", {"enum": ["a", "b"]}))

    def test_combinators_and_ref(self):
        s = {"$defs": {"pos": {"type": "integer", "minimum": 1}}, "$ref": "#/$defs/pos"}
        self.assertEqual(validate(2, s), [])
        self.assertTrue(validate(0, s))
        self.assertTrue(validate(3, {"allOf": [{"minimum": 1}, {"maximum": 2}]}))
        self.assertEqual(validate("a", {"anyOf": [{"type": "integer"}, {"type": "string"}]}), [])
        self.assertTrue(validate(None, {"anyOf": [{"type": "integer"}, {"type": "string"}]}))
        self.assertTrue(validate(1, {"oneOf": [{"type": "integer"}, {"type": "number"}]}))
        self.assertEqual(validate(1.5, {"oneOf": [{"type": "integer"}, {"type": "number"}]}), [])
        cond = {"if": {"properties": {"k": {"const": "a"}}}, "then": {"required": ["x"]}, "else": {"required": ["y"]}}
        self.assertTrue(validate({"k": "a"}, cond))
        self.assertEqual(validate({"k": "a", "x": 1}, cond), [])
        self.assertTrue(validate({"k": "b", "x": 1}, cond))
        self.assertTrue(validate(1, {"not": {"type": "integer"}}))

    def test_all_schemas_load(self):
        for rt in RECORD_TYPES:
            self.assertEqual(load_schema(rt)["properties"]["record_type"]["const"], rt)


class ClaimSchemaTests(unittest.TestCase):
    def setUp(self):
        self.w = world()

    def errs(self, rec):
        return record_errors(rec)

    def test_evidence_required_except_background(self):
        for ct in ("conclusion", "harm", "contraindication", "regulatory_jp", "dosage", "insurance",
                   "definition", "mechanism", "epidemiology", "uncertainty"):
            self.assertTrue(self.errs(clone(self.w["concl"], claim_type=ct, evidence=[])), ct)
        self.assertEqual(self.errs(self.w["bg"]), [])

    def test_key_number_requires_numeric_and_full_misread(self):
        kn = self.w["kn"]
        self.assertTrue(self.errs({k: v for k, v in kn.items() if k != "misread"}))
        self.assertTrue(self.errs({k: v for k, v in kn.items() if k != "numeric"}))
        for key in MISREAD:
            self.assertTrue(self.errs(clone(kn, misread=dict(kn["misread"], **{key: ""}))), key)
            self.assertTrue(self.errs(clone(kn, misread=dict(kn["misread"], **{key: "  "}))), key)
            missing = {k: v for k, v in kn["misread"].items() if k != key}
            self.assertTrue(self.errs(clone(kn, misread=missing)), key)

    def test_decisive_key_number_requires_double_extraction(self):
        kn = {k: v for k, v in self.w["kn"].items() if k != "double_extraction"}
        self.assertTrue(self.errs(kn))
        self.assertEqual(self.errs(clone(kn, decisive=False)), [])

    def test_recommendation_and_criteria_payloads(self):
        rec = {k: v for k, v in self.w["rec"].items() if k != "recommendation"}
        self.assertTrue(self.errs(rec))
        ci = clone(self.w["concl"], claim_type="criteria_item")
        self.assertTrue(self.errs(ci))
        self.assertEqual(self.errs(clone(ci, criteria_item={"group": "A", "order": 1, "logic": "2 of 3"})), [])

    def test_japan_applicability_basis(self):
        rec = self.w["rec"]
        self.assertTrue(self.errs(clone(rec, japan_applicability={"value": "as_is", "basis_claim_ids": []})))
        self.assertEqual(self.errs(clone(rec, japan_applicability={"value": "unverified", "basis_claim_ids": []})), [])
        # R-6-20: an overseas recommendation must carry the tag.
        self.assertTrue(self.errs({k: v for k, v in rec.items() if k != "japan_applicability"}))

    def test_superseded_needs_target_and_ids_are_prefixed(self):
        self.assertTrue(self.errs(clone(self.w["concl"], status="superseded")))
        self.assertTrue(self.errs(clone(self.w["concl"], id="ent_0000000000000000")))
        self.assertTrue(self.errs(clone(self.w["concl"], evidence=["snp_XYZ"])))

    def test_validate_record_raises(self):
        with self.assertRaises(RecordInvalid) as cm:
            validate_record(clone(self.w["concl"], evidence=[]))
        self.assertTrue(cm.exception.errors)


class OtherSchemaTests(unittest.TestCase):
    def setUp(self):
        self.w = world()

    def test_source_needs_an_identifier_and_known_tier(self):
        self.assertTrue(record_errors(clone(self.w["src"], identifiers={"url": None})))
        self.assertTrue(record_errors(clone(self.w["src"], identifiers={})))
        self.assertTrue(record_errors(clone(self.w["src"], tier="C")))
        self.assertEqual(record_errors(clone(self.w["src"], tier="X")), [])  # recordable, not citable

    def test_snippet_hash_and_required(self):
        self.assertTrue(record_errors(clone(self.w["s1"], hash="0" * 64)))
        self.assertTrue(record_errors({k: v for k, v in self.w["s1"].items() if k != "locator"}))

    def test_source_version_freshness(self):
        sv = self.w["sv"]
        self.assertTrue(record_errors(clone(sv, freshness={"state": "verified_latest"})))
        self.assertTrue(record_errors(clone(sv, freshness={"state": "newer_available", "checked_at": None})))
        self.assertEqual(record_errors(clone(sv, freshness={"state": "unknown"})), [])

    def test_article_and_draft(self):
        art = self.w["art"]
        self.assertTrue(record_errors(clone(art, slug="Bad Slug")))
        self.assertTrue(record_errors(clone(art, pages=["module-x"])))
        self.assertTrue(record_errors(clone(art, disclosure={"a": 1})))
        draft = {"id": art["id"], "record_type": "draft", "schema_version": 1, "article_id": art["id"], "body": {}}
        self.assertEqual(record_errors(draft), [])
        self.assertTrue(record_errors(clone(draft, id="art_0000000000000001")))

    def test_revision_and_unreached(self):
        rev = {"id": "rev_0000000000000001", "record_type": "revision", "schema_version": 1,
               "article_id": self.w["art"]["id"], "version": 1, "date": "2026-11-27", "trigger": "correction",
               "summary": "訂正"}
        self.assertTrue(record_errors(rev))
        self.assertEqual(record_errors(dict(rev, correction_outcome="upheld")), [])
        unr = {"id": "unr_0000000000000001", "record_type": "unreached_source", "schema_version": 1,
               "source_id": self.w["src"]["id"], "reason": "paywalled", "why_promising": "新しい版",
               "link": "https://example.org/x", "article_ids": [self.w["art"]["id"]]}
        self.assertEqual(record_errors(unr), [])
        self.assertTrue(record_errors(dict(unr, reason="other")))


if __name__ == "__main__":
    unittest.main()
