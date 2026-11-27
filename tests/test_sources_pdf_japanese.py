import unittest

from harness.sources.extract_text import _garbled


class GarbleTests(unittest.TestCase):
    def test_wrong_cid_mapping_is_detected(self):
        garbled = "ɹύʔΩϯιϯපΛ࣮֬ʹ਍அͰ͖Δࠪݕ๏͸࣌ݱ఺Ͱཱ͍֬ͯ͠ͳ͍ͨΊɼྟচ਍அ͸ઐΒ" * 20
        self.assertTrue(_garbled(garbled))

    def test_japanese_and_greek_rich_english_pass(self):
        self.assertFalse(_garbled("パーキンソン病を確実に診断できる検査法は現時点で確立していない。" * 30))
        self.assertFalse(_garbled("α-synuclein aggregates (α, β, γ) in Lewy bodies. " * 80))


if __name__ == "__main__":
    unittest.main()
