from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools.check_public_files import (check_paths, is_generated_artifact, is_private_path,
                                      list_candidates)


ROOT = Path(__file__).resolve().parents[1]


class PublicFileTests(unittest.TestCase):
    def test_all_exclusion_classes(self):
        excluded = (
            "data/record.json", "site_repo/index.html", "logs/run.txt",
            "BRIEF.md", "LEDGER.md", "ANSWERS.md", "REQUIREMENTS.md", "PLAN.md",
            "JOB_example.md", "launch_example.ps1", "run_example.ps1",
            "harness/__pycache__/config.pyc", "module.pyc", "file.bak", "file.tmp",
            ".env", ".env.local", "secret.pem", "secret.key",
            "nested/data/record.json", "NESTED\\LOGS\\run.txt", "SECRET.KEY",
        )
        for path in excluded:
            with self.subTest(path=path):
                self.assertTrue(is_private_path(path))

    def test_generated_site_artifacts_are_rejected(self):
        for path in ("index.html", "a/pd-mds/index.html", "harness/x/page.htm",
                     "site_out/style.css", "dist/app.js"):
            with self.subTest(path=path):
                self.assertTrue(is_generated_artifact(path))
        for path in ("templates/site/base.html", "tests/fixtures/page.html",
                     "harness/site/builder.py", "README.md"):
            with self.subTest(path=path):
                self.assertFalse(is_generated_artifact(path))
        for path in ("SUPPLEMENT_20261127.md", ".venv/Lib/x.py", "x/state.sqlite", "jobs.db"):
            with self.subTest(path=path):
                self.assertTrue(is_private_path(path))

    def test_public_paths(self):
        for path in ("README.md", "LICENSE", "config/sfmh.toml", "harness/config.py",
                     "tests/test_public_files.py", "templates/.gitkeep", "prompts/task.md"):
            with self.subTest(path=path):
                self.assertFalse(is_private_path(path))

    def test_file_content_and_binary_content_are_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "safe.txt").write_text("公開できる合成データ", encoding="utf-8")
            (root / "bad.txt").write_text("prefix 合成非公開語 suffix", encoding="utf-8")
            (root / "bad.bin").write_bytes(b"\x00" + "合成非公開語".encode("utf-8"))
            problems = check_paths(root, ["safe.txt", "bad.txt", "bad.bin"],
                                   ["合成非公開語", ""])
            self.assertEqual({path for path, _ in problems}, {"bad.txt", "bad.bin"})
            self.assertNotIn("合成非公開語", str(problems))

    def test_private_paths_and_missing_candidates_fail(self):
        with tempfile.TemporaryDirectory() as folder:
            problems = check_paths(Path(folder), ["data/secret.txt", "missing.txt"])
            self.assertEqual(len(problems), 2)

    def test_traversal_and_absolute_paths_are_rejected(self):
        for path in ("../outside.txt", "/outside.txt", "C:\\outside.txt"):
            with self.subTest(path=path):
                self.assertTrue(is_private_path(path))

    def test_git_listing_includes_cached_files_even_if_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            answers = [subprocess.CompletedProcess([], 0, str(root).encode("utf-8")),
                       subprocess.CompletedProcess([], 0, b"README.md\0data/secret.txt\0README.md\0")]
            with patch("tools.check_public_files.subprocess.run", side_effect=answers) as run:
                paths, git_ok = list_candidates(root)
            self.assertTrue(git_ok)
            self.assertEqual(paths, ["README.md", "data/secret.txt"])
            self.assertEqual(run.call_args_list[1].args[0][-5:],
                             ["ls-files", "--cached", "--others", "--exclude-standard", "-z"])
            self.assertTrue(check_paths(root, paths))

    def test_no_git_fallback_does_not_apply_gitignore(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / ".gitignore").write_text("data/\n", encoding="utf-8")
            (root / "data").mkdir()
            (root / "data" / "record.txt").write_text("synthetic", encoding="utf-8")
            with patch("tools.check_public_files.subprocess.run", side_effect=FileNotFoundError):
                paths, git_ok = list_candidates(root)
            self.assertFalse(git_ok)
            self.assertIn("data/record.txt", paths)

    def test_cli_without_repo_fails_and_prints_utf8_listing(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "合成.txt").write_text("synthetic", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, "-I", str(ROOT / "tools" / "check_public_files.py"),
                 "--root", str(root)], capture_output=True,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("合成.txt", result.stdout.decode("utf-8"))
            self.assertIn("git candidate listing unavailable", result.stderr.decode("utf-8"))
