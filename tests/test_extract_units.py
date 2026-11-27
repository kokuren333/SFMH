"""S4 building blocks: output schemas, misread checklist, chunking, locator."""

import re
import tomllib
import unittest
from pathlib import Path

from harness import util
from harness.extract import s4_extract
from harness.extract.chunking import page_at, split_text
from harness.extract.locate import find_span, locate
from tests.fixtures_extract.helpers import ITT_SENTENCE, PAPER, PP_SENTENCE

ROOT = Path(__file__).resolve().parents[1]


def walk(schema, path="$"):
    yield path, schema
    for key, child in (schema.get("properties") or {}).items():
        yield from walk(child, f"{path}.{key}")
    if isinstance(schema.get("items"), dict):
        yield from walk(schema["items"], f"{path}[]")


class SchemaTests(unittest.TestCase):
    def test_strict_structured_output_shape(self):
        """OpenAI strict mode: every object lists all properties as required, no additional properties."""
        for name in ("extract_claims", "extract_second", "extract_requote"):
            schema = s4_extract.load_schema(name)
            for path, node in walk(schema):
                types = node.get("type")
                types = [types] if isinstance(types, str) else (types or [])
                self.assertNotIn("anyOf", node, path)
                self.assertNotIn("oneOf", node, path)
                if "object" in types:
                    self.assertIs(node.get("additionalProperties"), False, f"{name} {path}")
                    self.assertEqual(sorted(node["required"]), sorted(node["properties"]), f"{name} {path}")

    def test_misread_fields_match_ckg_schema(self):
        ckg = util.read_json(ROOT / "schemas" / "ckg" / "claim.schema.json")
        self.assertEqual(sorted(ckg["$defs"]["misread"]["required"]), sorted(s4_extract.MISREAD_KEYS))
        ex = s4_extract.load_schema("extract_claims")
        mis = ex["properties"]["claims"]["items"]["properties"]["misread"]
        self.assertEqual(sorted(mis["required"]), sorted(s4_extract.MISREAD_KEYS))


class ChecklistTests(unittest.TestCase):
    def test_seven_fixed_items_in_data_and_prompt(self):
        items = s4_extract.load_checklist()
        self.assertEqual([it["no"] for it in items], [1, 2, 3, 4, 5, 6, 7])
        prompt = (ROOT / "prompts" / "extract_claims.v1.md").read_text(encoding="utf-8")
        for it in items:
            self.assertIn(f"{it['no']}. {it['prompt_text']}", prompt)
            for field in it["fields"]:
                self.assertIn(f"`{field}`", prompt)

    def test_checklist_must_cover_misread(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            text = (ROOT / "prompts" / "misread_checklist.toml").read_text(encoding="utf-8")
            p.write_text(text.replace('fields = ["interim"]', 'fields = []'), encoding="utf-8")
            with self.assertRaises(s4_extract.ExtractConfigError):
                s4_extract.load_checklist(p)


def long_text(pages=30, per_page=1500):
    parts = []
    for n in range(1, pages + 1):
        body = "\n\n".join(f"Paragraph {n}.{k}: " + ("lorem ipsum " * 20).strip() for k in range(1, 8))
        parts.append(f"[[page {n}]]\n{body[:per_page]}\nMarker sentence for page {n} only.")
    return "\n\n".join(parts)


class ChunkingTests(unittest.TestCase):
    def test_short_text_is_one_chunk(self):
        chunks = split_text(PAPER)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].text, PAPER)

    def test_long_text_chunks_keep_page_markers(self):
        text = long_text()
        chunks = split_text(text, max_chars=4000, overlap=500)
        self.assertGreater(len(chunks), 5)
        covered = 0
        for ch in chunks:
            self.assertLessEqual(ch.end - ch.start, 4000)
            self.assertLessEqual(ch.start, covered)            # no gap
            covered = max(covered, ch.end)
            first = re.match(r"\[\[page (\d+)\]\]", ch.text)
            self.assertIsNotNone(first, ch.text[:40])
            self.assertEqual(int(first.group(1)), page_at(text, ch.start))
            self.assertEqual(ch.page, page_at(text, ch.start))
        self.assertEqual(covered, len(text))
        # every page's marker sentence is wholly inside some chunk
        for n in range(1, 31):
            s = f"Marker sentence for page {n} only."
            self.assertTrue(any(s in ch.text for ch in chunks), n)

    def test_hard_cut_without_paragraphs(self):
        text = "[[page 1]]\n" + "x" * 9000
        chunks = split_text(text, max_chars=2000, overlap=0)
        self.assertEqual("".join(text[c.start:c.end] for c in chunks), text)
        self.assertTrue(all(c.text.startswith("[[page 1]]") for c in chunks))


class LocateTests(unittest.TestCase):
    def test_page_and_section(self):
        self.assertEqual(locate(ITT_SENTENCE, PAPER), "p.2 節「Results」")
        self.assertEqual(locate("drug A reduced the primary composite outcome", PAPER), "p.1 節「Abstract」")

    def test_table_cell(self):
        self.assertEqual(locate("PP 0.68 (0.54-0.86)", PAPER, snippet_type="table_cell"), "p.3 表2")

    def test_normalised_match_maps_back(self):
        squeezed = PP_SENTENCE.replace(" ", "  ").replace("0.68", "０.６８")
        span = find_span(squeezed, PAPER)
        self.assertIsNotNone(span)
        self.assertEqual(PAPER[span[0]:span[1]], PP_SENTENCE)

    def test_spanning_pages_and_long_text(self):
        text = long_text()
        self.assertEqual(locate("Marker sentence for page 17 only.", text), "p.17")
        tail = "Marker sentence for page 4 only."
        head = text[text.index(tail):text.index("[[page 5]]") + len("[[page 5]]\nParagraph 5.1")]
        self.assertEqual(locate(head, text), "p.4-5")

    def test_model_hint_only_without_structure(self):
        text = "ガイドラインの本文。推奨は条件付きである。"
        self.assertEqual(locate("推奨は条件付きである。", text, hint="CQ3 推奨文"), "CQ3 推奨文")
        self.assertEqual(locate("存在しない文", text, hint=None), "本文（所在の機械推定不可）")


if __name__ == "__main__":
    unittest.main()
