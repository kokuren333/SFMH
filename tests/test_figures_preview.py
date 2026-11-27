from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from harness import util
from harness.ckg import record_errors
from harness.config import load_config
from tools.figure_preview import build_preview, main, synthetic_claims


class PreviewTests(unittest.TestCase):
    def test_synthetic_claims_follow_ckg_schema(self):
        for c in synthetic_claims()[0]:
            with self.subTest(claim=c["text"]):
                self.assertEqual(record_errors(c), [])

    def test_self_contained_deterministic_page_has_three_figures(self):
        config = load_config(util.ROOT / "config/sfmh.toml")
        page = build_preview(config)
        self.assertEqual(page, build_preview(config))
        self.assertEqual(page.count('<figure class="fig '), 3)
        self.assertEqual(page.count('<details class="fig-alt">'), 3)
        self.assertIn('name="viewport"', page)
        self.assertNotIn("{{", page)
        self.assertNotRegex(page, r'<(?:script|link|img|image)\b')
        self.assertNotIn('src="http', page)

    def test_cli_under_isolated_python_writes_only_temp_html(self):
        with tempfile.TemporaryDirectory() as temp:
            result = subprocess.run([sys.executable, "-I", str(util.ROOT / "tools/figure_preview.py"), "--out-dir", temp], cwd=util.ROOT,
                                    capture_output=True, encoding="utf-8", timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            output = Path(result.stdout.strip())
            self.assertEqual(output, Path(temp) / "preview.html")
            self.assertTrue(output.is_file())
            self.assertEqual([p.name for p in Path(temp).iterdir()], ["preview.html"])
            data = output.read_bytes()
            self.assertFalse(data.startswith(b"\xef\xbb\xbf"))
            self.assertNotIn(b"\r\n", data)

    def test_output_outside_allowed_directories_rejected(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                main(["--out-dir", str(util.ROOT / "tools")])
        self.assertEqual(raised.exception.code, 2)
