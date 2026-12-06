"""The ledger is append-only and chained: any edit, removal or reordering of a past line is reported."""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.support import FACT_YML, SIGNER, TempProject, needs_dbt_state  # also puts scripts/ on the import path

from countersign_core import ledger
from countersign_core.ledger_store import JsonlLedgerStore
from countersign_core.project import ROOT_VARIABLE


def entry(item: str, fp: str = "sha256:aaa", rubric_version: int = 1, action: str = "sign") -> dict:
    e = {"item": item, "kind": "metric", "action": action, "fingerprint": fp, "signer": SIGNER,
         "git_name": "Test Signer", "git_email": "signer@contoso.example", "signed_on": "2026-11-25",
         "signed_at": "2026-11-25T12:00:00+00:00", "rubric_version": rubric_version, "rubric_hash": "sha256:r",
         "schema": 3, "section": "metadata", "method": action, "signer_role": "Business Owner"}
    return e | ({"reason": "test"} if action == "revoke" else {})


class LedgerChain(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "signoffs.jsonl"
        self.store = JsonlLedgerStore(self.path)
        ledger.append(self.store, [entry("metric:a"), entry("metric:b")], self.store.head())
        ledger.append(self.store, [entry("metric:c")], self.store.head())

    def tearDown(self):
        self._tmp.cleanup()

    def raw_lines(self) -> list[str]:
        return self.path.read_text(encoding="utf-8").splitlines()

    def write_lines(self, lines: list[str]) -> None:
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_entries_are_chained_from_genesis(self):
        lines = self.store.read_lines()
        self.assertEqual(lines[0].entry["prev"], ledger.GENESIS)
        self.assertEqual(lines[1].entry["prev"], ledger.line_hash(lines[0].raw))
        self.assertEqual(lines[2].entry["prev"], ledger.line_hash(lines[1].raw))
        self.assertEqual(ledger.verify_chain(self.store), [])

    def test_editing_a_past_line_breaks_the_chain(self):
        lines = self.raw_lines()
        lines[0] = lines[0].replace("2026-11-25", "2026-11-20", 1)
        self.write_lines(lines)
        problems = ledger.verify_chain(self.store)
        self.assertTrue(any(p.startswith("line 2:") and "chain broken" in p for p in problems), problems)

    def test_removing_a_line_breaks_the_chain(self):
        lines = self.raw_lines()
        self.write_lines([lines[0], lines[2]])
        self.assertTrue(ledger.verify_chain(self.store))

    def test_reordering_lines_breaks_the_chain(self):
        lines = self.raw_lines()
        self.write_lines([lines[1], lines[0], lines[2]])
        self.assertTrue(ledger.verify_chain(self.store))

    def test_garbage_line_is_reported(self):
        self.path.write_text(self.path.read_text(encoding="utf-8") + "not json\n", encoding="utf-8")
        self.assertTrue(any("not valid JSON" in p for p in ledger.verify_chain(self.store)))

    def test_append_refuses_on_a_broken_chain(self):
        lines = self.raw_lines()
        self.write_lines([lines[1], lines[0], lines[2]])
        before = self.path.read_text(encoding="utf-8")
        with self.assertRaises(ledger.LedgerError):
            ledger.append(self.store, [entry("metric:d")], self.store.head())
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_windows_line_endings_still_verify(self):
        self.path.write_bytes(self.path.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(ledger.verify_chain(self.store), [])
        ledger.append(self.store, [entry("metric:d")], self.store.head())
        self.assertEqual(ledger.verify_chain(self.store), [])

    def test_latest_entry_wins(self):
        ledger.append(self.store, [entry("metric:a", fp="sha256:bbb")], self.store.head())
        self.assertEqual(ledger.latest_by_item(ledger.entries(self.store))["metric:a"]["fingerprint"], "sha256:bbb")


class Statuses(unittest.TestCase):
    def test_each_status(self):
        self.assertEqual(ledger.status_of("sha256:x", None, 1), ledger.UNSIGNED)
        self.assertEqual(ledger.status_of("sha256:x", entry("m", "sha256:x"), 1), ledger.SIGNED)
        self.assertEqual(ledger.status_of("sha256:y", entry("m", "sha256:x"), 1), ledger.EDITED)
        self.assertEqual(ledger.status_of("sha256:x", entry("m", "sha256:x", rubric_version=1), 2),
                         ledger.OLDER_RUBRIC)
        self.assertEqual(ledger.status_of("sha256:x", entry("m", "sha256:x", action="revoke"), 1), ledger.REVOKED)

    def test_edited_beats_older_rubric(self):
        self.assertEqual(ledger.status_of("sha256:y", entry("m", "sha256:x", rubric_version=1), 2), ledger.EDITED)


@needs_dbt_state
class StrictLedger(TempProject):
    """sign.py verify --strict-ledger (CI and run_pipeline): a damaged ledger fails, an edited item only warns."""

    def run_verify(self) -> tuple[int, str]:
        import sign
        out = io.StringIO()
        with mock.patch.dict(os.environ, {ROOT_VARIABLE: str(self.project.root), "GITHUB_ACTIONS": "true"}), \
                contextlib.redirect_stdout(out):
            code = sign.cmd_verify(argparse.Namespace(strict=False, strict_ledger=True))
        return code, out.getvalue()

    def test_a_broken_chain_or_altered_snapshot_fails(self):
        self.sign_everything()
        self.assertEqual(self.run_verify()[0], 0)
        snap = next(self.project.signed_dir.glob("*.json"))
        original = snap.read_bytes()
        snap.write_bytes(original.replace(b"{", b"{ ", 1))
        code, text = self.run_verify()
        self.assertEqual(code, 1)
        self.assertIn("ALTERED", text)
        snap.write_bytes(original)
        lines = self.ledger_path.read_text(encoding="utf-8").splitlines()
        lines[0] = lines[0].replace(f'"{SIGNER}"', '"someone-else"', 1)
        self.ledger_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        code, text = self.run_verify()
        self.assertEqual(code, 1)
        self.assertIn("Chain: BROKEN", text)

    def test_an_edited_item_only_warns(self):
        self.sign_everything()
        self.edit(FACT_YML, "Two-year FEC election cycle, for example 2024.",
                  "Two-year FEC election cycle, for example 2026.")
        code, text = self.run_verify()
        self.assertEqual(code, 0)
        self.assertIn("::warning title=Edited since signing::dimension:fct_independent_expenditures.election_cycle",
                      text)
        self.assertIn("a warning, not a failure", text)


if __name__ == "__main__":
    unittest.main()
