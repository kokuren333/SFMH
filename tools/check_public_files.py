"""List public candidates and reject private paths or local denylist matches."""

import argparse
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
import subprocess
import sys


PRIVATE_DIRS = {"data", "site_repo", "logs", "__pycache__", ".venv", "build_out"}
PRIVATE_FILES = {"brief.md", "ledger.md", "answers.md", "requirements.md", "plan.md", "pl0_candidates.md", "future_notes.md", "bench1000_stopped.md", "scale_measurement_policy.md"}
PRIVATE_PATTERNS = (
    "JOB_*.md", "launch_*.ps1", "run_*.ps1", "*.pyc", "*.bak",
    "*.tmp", ".env*", "*.pem", "*.key", "supplement_*.md", "feedback_*.md", "chain_*.ps1",
    "*.sqlite", "*.sqlite-wal", "*.sqlite-shm", "*.db",
)
# Generated site output must live only in sfmh-site (SUPPLEMENT 2026-11-27, D-44).
GENERATED_DIR_NAMES = {"a", "site_out", "_site", "dist"}
GENERATED_ALLOWED_ROOTS = {"templates", "tests"}


def is_generated_artifact(path: str) -> bool:
    """Built HTML/site files outside templates/tests are generated output."""
    parts = tuple(part.casefold() for part in PurePosixPath(path.replace("\\", "/")).parts)
    if not parts or parts[0] in GENERATED_ALLOWED_ROOTS:
        return False
    return (parts[-1].endswith((".html", ".htm"))
            or any(part in GENERATED_DIR_NAMES for part in parts[:-1]))



def is_private_path(path: str) -> bool:
    """Match excluded paths independently of git (case-insensitive on Windows)."""
    relative = PurePosixPath(path.replace("\\", "/"))
    parts = tuple(part.casefold() for part in relative.parts)
    return (
        relative.is_absolute() or ".." in parts or ":" in path
        or any(part in PRIVATE_DIRS for part in parts)
        or any(part in PRIVATE_FILES for part in parts)
        or any(fnmatchcase(part, pattern.casefold())
               for part in parts for pattern in PRIVATE_PATTERNS)
    )


def check_paths(root: Path, paths: list[str], deny_words=()) -> list[tuple[str, str]]:
    """Return path/reason pairs; never return the matched private word."""
    problems = []
    root = Path(root).resolve()
    needles = tuple(word.encode("utf-8") for word in deny_words if word)
    for relative in paths:
        if is_private_path(relative):
            problems.append((relative, "excluded path"))
            continue
        if is_generated_artifact(relative):
            problems.append((relative, "generated site artifact (belongs in sfmh-site)"))
            continue
        target = root / relative
        if target.is_symlink() or not target.resolve().is_relative_to(root):
            problems.append((relative, "symlink or path outside root"))
            continue
        try:
            content = target.read_bytes()
        except OSError:
            problems.append((relative, "unable to read candidate"))
            continue
        if any(needle in content for needle in needles):
            problems.append((relative, "private denylist content"))
    return problems


def list_candidates(root: Path) -> tuple[list[str], bool]:
    """Use git's index plus untracked files, or fail closed with a full listing."""
    try:
        top = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--show-toplevel"],
            check=True, capture_output=True,
        ).stdout.decode("utf-8").strip()
        if Path(top).resolve() != root.resolve():
            raise ValueError("The project root is not the repository root")
        result = subprocess.run(
            ["git", "-C", str(root), "ls-files", "--cached", "--others",
             "--exclude-standard", "-z"], check=True, capture_output=True,
        )
        paths = result.stdout.decode("utf-8").split("\0")
        return sorted(set(path for path in paths if path)), True
    except (OSError, ValueError, subprocess.CalledProcessError):
        return sorted(path.relative_to(root).as_posix()
                      for path in root.rglob("*") if path.is_file()), False


def main(argv=None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.is_dir():
        print("ERROR: root is not a directory", file=sys.stderr)
        return 1
    paths, git_ok = list_candidates(root)
    for path in paths:
        print(path)
    denylist = root / "data" / "secrets" / "public_denylist.txt"
    words = []
    try:
        if denylist.exists():
            words = [line.strip() for line in denylist.read_text(encoding="utf-8-sig").splitlines()
                     if line.strip()]
    except (OSError, UnicodeError):
        print("ERROR: unable to read private denylist", file=sys.stderr)
        return 1
    problems = check_paths(root, paths, words)
    for path, reason in problems:
        print(f"ERROR: {path}: {reason}", file=sys.stderr)
    if not git_ok:
        print("ERROR: git candidate listing unavailable; full listing is not publication approval",
              file=sys.stderr)
    return 1 if problems or not git_ok else 0


if __name__ == "__main__":
    raise SystemExit(main())
