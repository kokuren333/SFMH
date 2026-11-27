"""Noninteractive git operations restricted to the site checkout."""

from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess

from harness import util
from harness.errors import PermanentError, TransientError


class GitOps:
    def __init__(self, repo_dir, *, timeout=60):
        self.repo = Path(repo_dir).resolve()
        self.timeout = timeout
        if (self.repo == util.ROOT or util.ROOT.is_relative_to(self.repo)
                or not (self.repo / ".git").exists()):
            raise PermanentError("Publication requires a separate site checkout")
        top = Path(self.call("rev-parse", "--show-toplevel").stdout.strip()).resolve()
        if top != self.repo:
            raise PermanentError("Site directory must be a git checkout root")
        common = Path(self.call("rev-parse", "--git-common-dir").stdout.strip())
        common = (self.repo / common).resolve() if not common.is_absolute() else common.resolve()
        if common.is_relative_to(util.ROOT / ".git"):
            raise PermanentError("Site checkout must not share the harness git repository")
        if self.call("branch", "--show-current").stdout.strip() != "main":
            raise PermanentError("Site checkout must be on main")
        self.ssh = self.call("config", "--local", "--get", "core.sshCommand",
                             allowed=(0, 1)).stdout.strip()

    def call(self, *args, network=False, allowed=(0,), identity=None):
        # Inherited git routing/config/identity variables must not redirect a
        # command to the harness or override the repository's SSH configuration.
        env = {key: value for key, value in os.environ.items()
               if not key.upper().startswith("GIT_")}
        env.update(GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="", SSH_ASKPASS="",
                   SSH_ASKPASS_REQUIRE="never")
        if network:
            env["GIT_SSH_COMMAND"] = (self.ssh or "ssh") + " -oBatchMode=yes"
        if identity:
            name, email = identity
            env.update(GIT_AUTHOR_NAME=name, GIT_AUTHOR_EMAIL=email,
                       GIT_COMMITTER_NAME=name, GIT_COMMITTER_EMAIL=email)
        command = ["git", "-C", str(self.repo), "-c", "credential.helper=",
                   "-c", "core.hooksPath=", "-c", "commit.gpgsign=false",
                   "-c", "core.autocrlf=false", *args]
        error = TransientError if network else PermanentError
        try:
            result = subprocess.run(command, env=env, capture_output=True,
                                    encoding="utf-8", errors="replace",
                                    timeout=self.timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired as exc:
            raise error(f"git {args[0]} timed out") from exc
        except OSError as exc:
            raise error(f"Unable to execute git {args[0]}") from exc
        if result.returncode not in allowed:
            # stderr may include private paths/remote credentials; do not log it.
            raise error(f"git {args[0]} failed (exit {result.returncode})")
        return result

    def head(self):
        result = self.call("rev-parse", "--verify", "HEAD", allowed=(0, 128))
        return result.stdout.strip() if result.returncode == 0 else None

    def tree(self, ref="HEAD"):
        return self.call("rev-parse", f"{ref}^{{tree}}").stdout.strip()

    def is_ancestor(self, sha):
        return self.call("merge-base", "--is-ancestor", sha, "HEAD",
                         allowed=(0, 1)).returncode == 0

    def clean(self):
        return not self.call("status", "--porcelain", "--untracked-files=all").stdout

    def stage(self, paths, *, owned_paths=None):
        # Explicit builder-owned paths only, including tracked deletions.
        changed = set()
        for args in (("diff", "--name-only", "--no-renames", "-z"),
                     ("diff", "--cached", "--name-only", "--no-renames", "-z"),
                     ("ls-files", "--others", "--exclude-standard", "-z")):
            changed.update(filter(None, self.call(*args).stdout.split("\0")))
        if changed - set(owned_paths if owned_paths is not None else paths):
            raise PermanentError("Site changes outside builder-owned paths cannot be committed")
        for start in range(0, len(paths), 100):
            self.call("--literal-pathspecs", "add", "-A", "--", *paths[start:start + 100])
        return self.call("write-tree").stdout.strip()

    def commit(self, message, name, email):
        if not name.strip() or not email.strip() or any(c in name + email for c in "\r\n"):
            raise PermanentError("A configured publication identity is required")
        self.call("commit", "--no-gpg-sign", "-m", message, identity=(name, email))
        return self.head()

    def remote_head(self):
        output = self.call("ls-remote", "origin", "refs/heads/main", network=True).stdout.strip()
        if not output:
            return None
        fields = output.split()
        if len(fields) != 2 or fields[1] != "refs/heads/main" or not re.fullmatch(r"[0-9a-f]{40,64}", fields[0]):
            raise TransientError("Invalid remote main response")
        return fields[0]

    def push(self):
        self.call("push", "origin", "main", network=True)
