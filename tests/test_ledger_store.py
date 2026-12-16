"""Step 5a: every read and append of the sign-off ledger goes through one store that can only read and append."""

from __future__ import annotations

import builtins
import hashlib
import io
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.support import IDENTITY, ROOT, SIGNER, TempProject, needs_dbt_state  # also puts scripts/ on the path

from countersign_core import ledger, settings_edit
from countersign_core.governance import evaluate
from countersign_core.inbox import build_inbox
from countersign_core.ledger_store import (LEDGER_FILE, STORES, JsonlLedgerStore, LedgerStoreError,
                                           append_only_problems, ledger_store)
from countersign_core.project import Project
from countersign_core.review import review_item
from countersign_core.settings import SettingsError
from countersign_core.signing import commit, item_statuses, plan_sign, verify
from countersign_core.status import build_status

REAL_LEDGER = ROOT / LEDGER_FILE
FIRST_55_SHA256 = "c8dcc9b5548ceb55d8693d9fafe03a03011a171095f2fb3b82c67503f082ab7e"   # as at the end of step 4


def first_55_sha256() -> str:
    """The first 55 entries never change, however many are signed after them."""
    return hashlib.sha256(b"".join(REAL_LEDGER.read_bytes().splitlines(keepends=True)[:55])).hexdigest()
METRIC = "metric:total_independent_expenditures"


def entry(item: str, **extra) -> dict:
    return {"item": item, "kind": "metric", "action": "sign", "fingerprint": "sha256:aaa", "signer": "someone",
            "git_name": "Some One", "git_email": "someone@example.com", "signed_on": "2026-11-25",
            "signed_at": "2026-11-25T12:00:00+00:00", "rubric_version": 1, "rubric_hash": "sha256:r",
            "schema": 3, "section": "metadata", "method": "sign", "signer_role": "Business Owner", **extra}


def old_write(path: Path, raws: list[str]) -> None:
    """How ledger.append wrote the file up to step 4 (a full rewrite), kept here only to compare bytes."""
    existing = path.read_bytes().decode("utf-8") if path.exists() else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(existing + "".join(r + "\n" for r in raws))


class _Opens:
    """Records every file open (mode and the code that asked) while active."""

    def __init__(self, watched: Path):
        self.watched = watched.resolve()
        self.calls: list[tuple[str, str]] = []
        self._real = io.open

    def __call__(self, file, mode="r", *args, **kwargs):
        try:
            hit = isinstance(file, (str, os.PathLike)) and Path(file).resolve() == self.watched
        except OSError:
            hit = False
        if hit:
            frame = sys._getframe(1)
            while frame and Path(frame.f_code.co_filename).name in ("pathlib.py", "_pyio.py", "codecs.py"):
                frame = frame.f_back
            self.calls.append((mode, Path(frame.f_code.co_filename).name if frame else "?"))
        return self._real(file, mode, *args, **kwargs)

    def __enter__(self):
        self._patches = [mock.patch.object(builtins, "open", self), mock.patch.object(io, "open", self)]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()


class Store(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "signoffs.jsonl"
        self.store = JsonlLedgerStore(self.path)

    def tearDown(self):
        self._tmp.cleanup()

    def append(self, *entries: dict) -> list[dict]:
        return ledger.append(self.store, list(entries), self.store.head())

    # 1
    def test_reads_the_real_ledger_exactly(self):
        data = REAL_LEDGER.read_bytes()
        self.assertEqual(first_55_sha256(), FIRST_55_SHA256)
        lines = JsonlLedgerStore(REAL_LEDGER).read_lines()
        self.assertGreaterEqual(len(lines), 55)
        self.assertEqual([line.raw for line in lines], data.decode("utf-8").splitlines())
        self.assertEqual(JsonlLedgerStore(REAL_LEDGER).head(), ledger.line_hash(lines[-1].raw))
        self.assertEqual(REAL_LEDGER.read_bytes(), data)

    # 2
    def test_append_writes_the_same_bytes_as_the_old_code(self):
        for start in ("empty", "with final line break", "without final line break"):
            with self.subTest(start=start):
                old_path, new_path = Path(self._tmp.name) / "old.jsonl", Path(self._tmp.name) / "new.jsonl"
                for p in (old_path, new_path):
                    p.unlink(missing_ok=True)
                if start != "empty":
                    raws, _ = ledger.chained_lines(ledger.GENESIS, [entry("metric:a"), entry("metric:b")])
                    text = "\n".join(raws) + ("\n" if start == "with final line break" else "")
                    for p in (old_path, new_path):
                        p.write_bytes(text.encode("utf-8"))
                store = JsonlLedgerStore(new_path)
                head = store.head()
                raws, _ = ledger.chained_lines(head, [entry("metric:c"), entry("metric:d", note="é ü")])
                old_write(old_path, raws)
                store.append(raws, head)
                self.assertEqual(new_path.read_bytes(), old_path.read_bytes())

    # 3 (and the condition: raw bytes, LF only)
    def test_append_only_adds_bytes_and_writes_lf_only(self):
        self.append(entry("metric:a"))
        before = self.path.read_bytes()
        with _Opens(self.path) as opens:
            self.append(entry("metric:b"), entry("metric:c"))
        after = self.path.read_bytes()
        self.assertTrue(after.startswith(before))
        self.assertEqual({mode for mode, _ in opens.calls} - {"rb"}, {"ab"})
        self.assertNotIn(b"\r", after)
        self.assertEqual(after.count(b"\n"), 3)
        self.assertTrue(after.endswith(b"\n"))

    # 4
    def test_append_refuses_when_the_head_moved(self):
        self.append(entry("metric:a"))
        planned = self.store.head()
        self.append(entry("metric:b"))                      # someone else wrote in between
        before = self.path.read_bytes()
        for call in (lambda: ledger.append(self.store, [entry("metric:c")], planned),
                     lambda: self.store.append(ledger.chained_lines(planned, [entry("metric:c")])[0], planned)):
            with self.assertRaises(ledger.LedgerConflict):
                call()
        self.assertEqual(self.path.read_bytes(), before)

    # 5
    def test_append_refuses_onto_a_broken_chain(self):
        self.append(entry("metric:a"), entry("metric:b"))
        lines = self.path.read_text(encoding="utf-8").splitlines()
        self.path.write_text("\n".join([lines[1], lines[0]]) + "\n", encoding="utf-8")
        before = self.path.read_bytes()
        head = self.store.head()
        with self.assertRaises(ledger.LedgerError):
            ledger.append(self.store, [entry("metric:c")], head)
        with self.assertRaises(ledger.LedgerError):
            self.store.append(ledger.chained_lines(head, [entry("metric:c")])[0], head)
        self.assertEqual(self.path.read_bytes(), before)

    # 6
    def test_a_direct_append_refuses_lines_that_are_not_chained_single_json_objects(self):
        self.append(entry("metric:a"))
        before, head = self.path.read_bytes(), self.store.head()
        good, _ = ledger.chained_lines(head, [entry("metric:b")])
        unchained, _ = ledger.chained_lines(ledger.GENESIS, [entry("metric:b")])
        for raws in (unchained, ["not json"], ["[1, 2]"], [good[0] + "\n" + good[0]], [good[0] + "\r"]):
            with self.subTest(raws=raws[0][:20]):
                with self.assertRaises(ledger.LedgerError):
                    self.store.append(raws, head)
        self.assertEqual(self.path.read_bytes(), before)

    # 7
    def test_a_direct_append_refuses_an_invalid_entry(self):
        self.append(entry("metric:a"))
        before, head = self.path.read_bytes(), self.store.head()
        raws, _ = ledger.chained_lines(head, [entry("metric:b", signer_role="CEO")])     # not one of ROLES
        with self.assertRaises(ledger.LedgerError):
            self.store.append(raws, head)
        self.assertEqual(self.path.read_bytes(), before)

    # 10
    def test_the_store_has_no_way_to_edit_or_delete(self):
        public = {a for a in dir(JsonlLedgerStore) if not a.startswith("_") and callable(getattr(JsonlLedgerStore, a))}
        self.assertEqual(public, {"location", "read_lines", "head", "append"})

    # 13 (the backfill guard)
    def test_the_digest_changes_when_any_line_changes_even_if_the_head_does_not(self):
        self.append(entry("metric:a"), entry("metric:b"), entry("metric:c"))
        digest, head = ledger.digest(self.store), self.store.head()
        lines = self.path.read_text(encoding="utf-8").splitlines()
        lines[0] = lines[0].replace("metric:a", "metric:z")
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertEqual(self.store.head(), head)
        self.assertNotEqual(ledger.digest(self.store), digest)


class Choosing(unittest.TestCase):
    """adapters.ledger_store in organization.yml picks the store; nothing falls back."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "governance").mkdir()
        shutil.copy2(ROOT / "governance" / "organization.yml", self.root / "governance" / "organization.yml")
        self.settings = self.root / "governance" / "organization.yml"
        settings_edit.set_value(self.settings, "adapters.service_scanner", "fixture")
        self.text = self.settings.read_text(encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    # 8
    def test_an_unknown_or_unbuilt_store_stops(self):
        for value in ("postgres", "nowhere", ["jsonl"]):
            with self.subTest(value=value):
                self.settings.write_text(self.text, encoding="utf-8")
                settings_edit.set_value(self.settings, "adapters.ledger_store", value)
                with self.assertRaises(SettingsError) as caught:
                    ledger_store(Project(self.root))
                self.assertIn("adapters.ledger_store", str(caught.exception))
        with mock.patch.dict(STORES, clear=True):              # built in the settings but not in the core
            self.settings.write_text(self.text, encoding="utf-8")
            with self.assertRaises(LedgerStoreError):
                ledger_store(Project(self.root))

    # 9
    def test_a_missing_store_setting_or_file_stops(self):
        settings_edit.remove_key(self.settings, "adapters.ledger_store")
        with self.assertRaises(SettingsError) as caught:
            ledger_store(Project(self.root))
        self.assertIn("adapters.ledger_store: missing", str(caught.exception))
        self.settings.unlink()
        with self.assertRaises(SettingsError):
            ledger_store(Project(self.root))

    def test_a_broken_unrelated_setting_does_not_hide_the_ledger(self):
        settings_edit.set_value(self.settings, "toggles.emergency_admin_signing", True)
        self.assertNotEqual(self.settings.read_text(encoding="utf-8"), self.text)
        store = ledger_store(Project(self.root))
        self.assertEqual((store.name, store.location()), ("jsonl", LEDGER_FILE))


@needs_dbt_state
class OnlyTheStore(TempProject):
    def setUp(self):
        super().setUp()
        self.sign_everything()

    def read_everything(self) -> None:
        project = self.project
        verify(project)
        item_statuses(project)
        build_inbox(project)
        review_item(project, METRIC)
        build_status(project, identity=IDENTITY)
        evaluate(project)
        plan_sign(project, [METRIC], SIGNER, identity=IDENTITY)

    # 11
    def test_nothing_but_the_store_opens_the_ledger_file(self):
        with _Opens(self.ledger_path) as opens:
            self.read_everything()
        self.assertTrue(opens.calls, "test setup: the ledger was never read")
        self.assertEqual({who for _, who in opens.calls}, {"ledger_store.py"})
        self.assertEqual({mode for mode, _ in opens.calls}, {"rb"})

    # 12
    def test_reading_never_appends(self):
        before = self.ledger_path.read_bytes()
        with mock.patch.object(JsonlLedgerStore, "append", side_effect=AssertionError("appended while reading")):
            self.read_everything()
        self.assertEqual(self.ledger_path.read_bytes(), before)

    # 14
    def test_signing_refuses_when_the_ledger_changed_after_planning(self):
        from countersign_core.signing import revoke
        revoke(self.project, METRIC, SIGNER, "sign it again", identity=IDENTITY)
        plan = plan_sign(self.project, [METRIC], SIGNER, identity=IDENTITY)
        self.assertTrue(plan.ok, plan.problems)
        revoke(self.project, "review:1798067", SIGNER, "changed meanwhile", identity=IDENTITY)   # another entry lands
        before = self.ledger_path.read_bytes()
        snapshots_before = sorted(self.project.signed_dir.glob("*.json"))
        with self.assertRaises(ledger.LedgerConflict):
            commit(plan)
        self.assertEqual(self.ledger_path.read_bytes(), before)
        self.assertEqual(sorted(self.project.signed_dir.glob("*.json")), snapshots_before)


class RealLedgerVerify(unittest.TestCase):
    # 13
    @needs_dbt_state
    def test_verify_on_the_real_ledger_is_unchanged(self):
        result = verify(Project(ROOT))
        self.assertGreaterEqual(result.entry_count, 55)
        self.assertEqual((result.chain_problems, result.entry_problems), ([], []))
        self.assertEqual(len(result.by_status(ledger.SIGNED)), 46)
        self.assertEqual(len(result.by_status(ledger.EDITED)), 0)
        self.assertEqual(first_55_sha256(), FIRST_55_SHA256)


class AppendOnly(unittest.TestCase):
    """sign.py check-append: every committed version of the ledger, and the working file, only add lines.
    Each test uses its own temporary git repository and identities generated under .invalid."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "repo"
        self.root.mkdir()
        token = secrets.token_hex(5)
        config = Path(self._tmp.name) / "gitconfig"
        config.write_text("", encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        self.env.update({"GIT_CONFIG_GLOBAL": str(config), "GIT_CONFIG_NOSYSTEM": "1"})
        self.git("init", "-q")
        self.git("config", "user.name", f"Tester {token}")
        self.git("config", "user.email", "@".join([f"tester-{token}", f"example-{token}.invalid"]))
        self.ledger = self.root / LEDGER_FILE
        self.ledger.parent.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, *args: str, cwd: Path | None = None) -> str:
        run = subprocess.run(["git", *args], cwd=cwd or self.root, env=self.env, capture_output=True, text=True,
                             timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        return run.stdout.strip()

    def commit_ledger(self, text: str, message: str) -> str:
        self.ledger.write_bytes(text.encode("utf-8"))
        self.git("add", LEDGER_FILE)
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    # 16
    def test_passes_when_lines_are_only_added(self):
        self.commit_ledger("one\n", "first")
        (self.root / "other.txt").write_text("x", encoding="utf-8")
        self.git("add", "other.txt")
        self.git("commit", "-q", "-m", "unrelated")
        self.commit_ledger("one\ntwo\n", "append")
        self.ledger.write_bytes(b"one\ntwo\nthree\n")              # not committed yet
        result = append_only_problems(Project(self.root))
        self.assertTrue(result.ok, result.problems)
        self.assertEqual((result.commits, result.changes), (3, 2))
        self.assertIn("1 new line", result.working_file)

    # 17
    def test_fails_when_a_later_commit_edits_the_newest_line(self):
        self.commit_ledger("one\ntwo\n", "first")
        edited = self.commit_ledger("one\nTWO\n", "edit the newest line")
        self.commit_ledger("one\nTWO\nthree\n", "append on top")
        result = append_only_problems(Project(self.root))
        self.assertFalse(result.ok)
        self.assertEqual(len(result.problems), 1)
        self.assertIn(edited[:12], result.problems[0])

    # 18
    def test_fails_when_the_working_file_edits_a_committed_line(self):
        self.commit_ledger("one\ntwo\n", "first")
        self.ledger.write_bytes(b"one\nTWO\nthree\n")
        result = append_only_problems(Project(self.root))
        self.assertFalse(result.ok)
        self.assertIn("working copy", result.problems[0])

    # 19
    def test_fails_on_a_shallow_clone(self):
        self.commit_ledger("one\n", "first")
        self.commit_ledger("one\ntwo\n", "second")
        clone = Path(self._tmp.name) / "shallow"
        self.git("clone", "-q", "--depth", "1", self.root.as_uri(), str(clone), cwd=Path(self._tmp.name))
        result = append_only_problems(Project(clone))
        self.assertFalse(result.ok)
        self.assertIn("shallow clone", result.problems[0])

    # 20
    def test_rev_checks_that_commits_history_and_not_the_working_file(self):
        self.commit_ledger("one\n", "first")
        good = self.commit_ledger("one\ntwo\n", "append")
        self.commit_ledger("ONE\ntwo\n", "edit an old line")
        self.ledger.write_bytes(b"something else entirely\n")
        self.assertTrue(append_only_problems(Project(self.root), [good]).ok)
        self.assertFalse(append_only_problems(Project(self.root), ["HEAD"]).ok)
        self.assertEqual(append_only_problems(Project(self.root), ["no-such-commit"]).problems,
                         ["no-such-commit is not a commit in this repository"])


if __name__ == "__main__":
    unittest.main()
