"""The commit identity guard (step 2b of docs/plans/enterprise.md).

Each test gets its own temporary git repository and its own signers.yml. Identities are made at run time
from random values under the reserved .invalid domain, so no address is ever stored in the repo. Git runs
with GIT_CONFIG_GLOBAL pointing at a temporary file, GIT_CONFIG_NOSYSTEM=1 and the GIT_AUTHOR_* and
GIT_COMMITTER_* variables cleared, so the real global config is never read or written. Every failing case
also checks that the generated address is not in the output.
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from tests.support import ROOT

from countersign_core import commit_identity as guard
from countersign_core.commit_identity import CommitIdentityError, check_history, configure, would_commit_problems
from countersign_core.project import Project

WINDOWS = os.name == "nt"
CLEARED = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
           "GIT_COMMITTER_DATE", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS",
           "GIT_CONFIG_COUNT", "EMAIL", "COUNTERSIGN_ROOT")


def make_identity(label: str) -> tuple[str, str]:
    token = secrets.token_hex(5)
    return f"Test {label} {token}", "@".join([f"{label.lower()}-{token}", f"example-{token}.invalid"])


class GuardRepo(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.global_config = self.tmp / "global.gitconfig"
        self.global_config.write_text("", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k not in CLEARED and not k.startswith("GIT_CONFIG_KEY_")
               and not k.startswith("GIT_CONFIG_VALUE_")}
        env.update(GIT_CONFIG_GLOBAL=str(self.global_config), GIT_CONFIG_NOSYSTEM="1")
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.alice, self.bob, self.carol = make_identity("A"), make_identity("B"), make_identity("C")
        self.root = self.tmp / "repo"
        self.root.mkdir()
        self.git("init", "-q", "-b", "main")
        (self.root / ".git" / "info").mkdir(exist_ok=True)
        (self.root / ".git" / "info" / "exclude").write_text("scripts/\n.githooks/\n.venv\n", encoding="utf-8")
        self.write_signers(self.alice)
        self.project = Project(self.root)

    # ------------------------------------------------------------ helpers

    def git(self, *args: str, cwd: Path | None = None, env: dict | None = None, check: bool = True):
        run = subprocess.run(["git", *args], cwd=cwd or self.root, capture_output=True, text=True,
                             encoding="utf-8", env={**os.environ, **(env or {})}, timeout=120)
        if check and run.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} failed: {run.stderr}")
        return run

    def write_signers(self, *people: tuple[str, str]) -> None:
        signers = {f"signer-{i}": {"name": name, "email": email, "role": "Business Owner"}
                   for i, (name, email) in enumerate(people)}
        path = self.root / "governance" / "signers.yml"
        path.parent.mkdir(exist_ok=True)
        path.write_text(yaml.safe_dump({"allowed_roles": ["Business Owner"], "signers": signers}), encoding="utf-8")

    def commit(self, author: tuple[str, str], committer: tuple[str, str] | None = None, note: str | None = None) -> str:
        committer = committer or author
        (self.root / "notes.txt").write_text(note or secrets.token_hex(8), encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change", env={
            "GIT_AUTHOR_NAME": author[0], "GIT_AUTHOR_EMAIL": author[1],
            "GIT_COMMITTER_NAME": committer[0], "GIT_COMMITTER_EMAIL": committer[1]})
        return self.git("rev-parse", "HEAD").stdout.strip()

    def set_local_identity(self, name: str, email: str) -> None:
        self.git("config", "--local", "user.name", name)
        self.git("config", "--local", "user.email", email)

    def assertHidden(self, text: str, *people: tuple[str, str]) -> None:
        for _, email in people:
            self.assertNotIn(email.lower(), text.lower())

    def failing_history(self, revs: list[str] | None = None, *hidden: tuple[str, str]) -> str:
        result = check_history(self.project, revs)
        self.assertFalse(result.ok, "the history check passed")
        text = "\n".join(result.problems)
        self.assertHidden(text, *hidden)
        return text

    # ------------------------------------------------------------ the pre-push hook

    def install_hook(self, with_venv: bool = True) -> Path:
        """Copy the guard, the hook and a link to the project's Python into the temporary repo; configure it."""
        shutil.copytree(ROOT / "scripts" / "countersign_core", self.root / "scripts" / "countersign_core",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy2(ROOT / "scripts" / "check_commit_identity.py", self.root / "scripts" / "check_commit_identity.py")
        (self.root / ".githooks").mkdir()
        (self.root / ".githooks" / "pre-push").write_bytes((ROOT / ".githooks" / "pre-push").read_bytes())
        os.chmod(self.root / ".githooks" / "pre-push", 0o755)
        if with_venv:
            venv = self.root / ".venv"
            if WINDOWS:
                real = ROOT / ".venv"
                if not (real / "Scripts" / "python.exe").exists():
                    self.skipTest("needs the project's .venv to link to")
                subprocess.run(["cmd", "/c", "mklink", "/J", str(venv), str(real)], check=True, capture_output=True)
                self.addCleanup(os.rmdir, venv)        # removes the junction only, before the folder is deleted
            else:
                (venv / "bin").mkdir(parents=True)
                wrapper = venv / "bin" / "python"
                wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
                os.chmod(wrapper, 0o755)
        configure(self.project)
        remote = self.tmp / "remote.git"
        self.git("init", "-q", "--bare", str(remote))
        self.git("remote", "add", "origin", str(remote))
        return remote

    def push(self, ref: str) -> subprocess.CompletedProcess:
        return self.git("push", "origin", ref, check=False)

    # ------------------------------------------------------------ 1-6: the allow-list and the next commit

    def test_01_allow_list_is_exactly_signers_yml(self):
        self.write_signers(self.alice, self.bob)
        self.assertEqual(guard.allow_list(self.project),
                         {(self.alice[0], self.alice[1].lower()), (self.bob[0], self.bob[1].lower())})

    def test_02_listed_identity_passes(self):
        self.set_local_identity(*self.alice)
        self.assertEqual(would_commit_problems(self.project), [])
        self.set_local_identity(self.alice[0], self.alice[1].upper())      # emails compare ignoring case
        self.assertEqual(would_commit_problems(self.project), [])

    def test_03_unlisted_email_fails(self):
        self.set_local_identity(*self.carol)
        problems = would_commit_problems(self.project)
        self.assertTrue(any("author email" in p for p in problems), problems)
        self.assertTrue(any("committer email" in p for p in problems), problems)
        self.assertHidden("\n".join(problems), self.carol)

    def test_04_listed_email_with_unlisted_name_fails(self):
        self.set_local_identity(self.carol[0], self.alice[1])
        problems = would_commit_problems(self.project)
        self.assertEqual(len(problems), 2, problems)
        self.assertTrue(all("name does not match" in p for p in problems), problems)

    def test_05_environment_override_is_caught(self):
        self.set_local_identity(*self.alice)
        with mock.patch.dict(os.environ, {"GIT_AUTHOR_EMAIL": self.carol[1]}):
            problems = would_commit_problems(self.project)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("author email", problems[0])
        self.assertHidden(problems[0], self.carol)

    def test_06_no_identity_fails_and_points_to_setup(self):
        for use_config_only in (False, True):
            self.git("config", "--local", "user.useConfigOnly", str(use_config_only).lower())
            problems = would_commit_problems(self.project)
            self.assertEqual(len(problems), 2, problems)
            self.assertTrue(all("setup.ps1" in p for p in problems), problems)

    # ------------------------------------------------------------ 7-10: the history

    def test_07_listed_history_passes(self):
        self.assertTrue(check_history(self.project).ok)                    # no commits yet
        for _ in range(3):
            self.commit(self.alice)
        result = check_history(self.project)
        self.assertTrue(result.ok, result.problems)
        self.assertEqual(result.commits, 3)

    def test_08_unlisted_author_fails_naming_the_commit(self):
        self.commit(self.alice)
        bad = self.commit(self.carol, committer=self.alice)
        text = self.failing_history(None, self.carol)
        self.assertIn(f"commit {bad[:12]}: author email", text)
        self.assertNotIn("committer email", text)

    def test_09_unlisted_committer_fails(self):
        bad = self.commit(self.alice, committer=self.carol)
        text = self.failing_history(None, self.carol)
        self.assertIn(f"commit {bad[:12]}: committer email", text)
        self.assertNotIn("author email", text)

    def test_10_shallow_clone_fails(self):
        self.commit(self.alice)
        self.commit(self.alice)
        clone = self.tmp / "shallow"
        self.git("clone", "-q", "--depth", "1", self.root.as_uri(), str(clone))
        result = check_history(Project(clone))
        self.assertFalse(result.ok)
        self.assertIn("shallow clone", result.problems[0])

    # ------------------------------------------------------------ 11: configure

    def test_11_configure_sets_the_repo_identity_only(self):
        before = self.global_config.read_bytes()
        self.git("config", "--local", "user.email", self.carol[1])
        done = configure(self.project)
        get = lambda key: self.git("config", "--local", "--get", key).stdout.strip()  # noqa: E731
        self.assertEqual((get("user.name"), get("user.email")), self.alice)
        self.assertEqual(get("user.useConfigOnly"), "true")
        self.assertEqual(get("core.hooksPath"), ".githooks")
        self.assertIn("replaced a different repo-level user.email", done)
        self.assertHidden("\n".join(done), self.carol)
        self.assertEqual(would_commit_problems(self.project), [])
        self.assertEqual(configure(self.project)[-1], "core.hooksPath = .githooks")   # safe to run again

        self.write_signers(self.alice, self.bob)
        self.git("config", "--local", "--unset", "user.email")
        with self.assertRaises(CommitIdentityError) as raised:
            configure(self.project)
        self.assertIn("signer-0, signer-1", str(raised.exception))
        self.assertEqual(self.git("config", "--local", "--get", "user.email", check=False).stdout.strip(), "")
        configure(self.project, "signer-1")
        self.assertEqual(get("user.email"), self.bob[1])
        self.assertEqual(self.global_config.read_bytes(), before)

    # ------------------------------------------------------------ 12, 17, 18: the pre-push hook

    def test_12_hook_stops_an_unlisted_push_and_lets_a_listed_one_through(self):
        remote = self.install_hook()
        good = self.commit(self.alice)
        run = self.push("main")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        bad = self.commit(self.carol)
        run = self.push("main")
        output = run.stdout + run.stderr
        self.assertNotEqual(run.returncode, 0, output)
        self.assertIn("push stopped", output)
        self.assertIn(bad[:12], output)
        self.assertHidden(output, self.carol)
        self.assertEqual(self.git("rev-parse", "main", cwd=remote).stdout.strip(), good)

    def test_13_removing_a_signer_keeps_old_commits_and_self_approval_fails(self):
        self.write_signers(self.alice, self.bob)
        self.commit(self.alice)
        self.commit(self.bob)
        self.write_signers(self.alice)                                     # bob removed
        self.commit(self.alice)
        result = check_history(self.project)
        self.assertTrue(result.ok, result.problems)
        late = self.commit(self.bob)
        text = self.failing_history(None, self.bob)
        self.assertTrue(all(late[:12] in p for p in text.splitlines()), text)

        self.write_signers(self.alice, self.carol)                         # carol adds herself
        self_approved = self.commit(self.carol)
        after = self.commit(self.alice)
        text = self.failing_history(None, self.bob, self.carol)
        self.assertIn(self_approved[:12], text)
        self.assertNotIn(after[:12], text)

    def test_14_self_approval_fails_at_head(self):
        self.commit(self.alice)
        self.write_signers(self.alice, self.carol)
        head = self.commit(self.carol)
        self.assertIn((self.carol[0], self.carol[1].lower()), guard.allow_list(self.project))  # today's list has her
        text = self.failing_history(None, self.carol)
        self.assertIn(f"commit {head[:12]}", text)
        self.assertIn("as of its parent", text)

    def test_15_rev_checks_the_given_commit(self):
        base = self.commit(self.alice)
        self.git("checkout", "-q", "-b", "feature")
        bad = self.commit(self.carol)
        self.git("checkout", "-q", "main")
        self.assertTrue(check_history(self.project).ok)
        self.assertTrue(check_history(self.project, [base]).ok)
        self.assertIn(bad[:12], self.failing_history([bad], self.carol))

    def test_16_unlisted_tagger_fails(self):
        self.commit(self.alice)
        self.git("tag", "-a", "good", "-m", "listed tagger",
                 env={"GIT_COMMITTER_NAME": self.alice[0], "GIT_COMMITTER_EMAIL": self.alice[1]})
        self.git("tag", "light")                                           # no tagger to check
        result = check_history(self.project)
        self.assertTrue(result.ok, result.problems)
        self.assertEqual(result.tags, 1)
        self.git("tag", "-a", "bad", "-m", "unlisted tagger",
                 env={"GIT_COMMITTER_NAME": self.carol[0], "GIT_COMMITTER_EMAIL": self.carol[1]})
        text = self.failing_history(None, self.carol)
        self.assertIn("tag bad: tagger email", text)
        self.assertNotIn("tag good", text)

    def test_17_hook_checks_a_branch_that_is_not_checked_out(self):
        self.install_hook()
        self.commit(self.alice)
        self.assertEqual(self.push("main").returncode, 0)
        self.git("checkout", "-q", "-b", "other")
        bad = self.commit(self.carol)
        self.git("checkout", "-q", "main")
        run = self.push("other")
        output = run.stdout + run.stderr
        self.assertNotEqual(run.returncode, 0, output)
        self.assertIn(bad[:12], output)
        self.assertHidden(output, self.carol)

    def test_18_hook_stops_the_push_without_a_venv(self):
        self.install_hook(with_venv=False)
        self.commit(self.alice)
        run = self.push("main")
        output = run.stdout + run.stderr
        self.assertNotEqual(run.returncode, 0, output)
        self.assertIn("no .venv found", output)
        self.assertIn("setup.ps1", output)


if __name__ == "__main__":
    unittest.main()
