"""The ledger is append-only and chained: any edit, removal or reordering of a past line is reported."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import tests.support  # noqa: F401  (puts scripts/ on the import path)

from countersign_core import ledger


def entry(item: str, fp: str = "sha256:aaa", rubric_version: int = 1, action: str = "sign") -> dict:
    return {"item": item, "kind": "metric", "action": action, "fingerprint": fp, "signer": "ryan-ouellette",
            "git_name": "the owner", "git_email": "x@example.com", "signed_on": "2026-11-25",
            "signed_at": "2026-11-25T12:00:00+00:00", "rubric_version": rubric_version, "rubric_hash": "sha256:r"}


class LedgerChain(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "signoffs.jsonl"
        ledger.append(self.path, [entry("metric:a"), entry("metric:b")])
        ledger.append(self.path, [entry("metric:c")])

    def tearDown(self):
        self._tmp.cleanup()

    def raw_lines(self) -> list[str]:
        return self.path.read_text(encoding="utf-8").splitlines()

    def write_lines(self, lines: list[str]) -> None:
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_entries_are_chained_from_genesis(self):
        lines = ledger.read_lines(self.path)
        self.assertEqual(lines[0].entry["prev"], ledger.GENESIS)
        self.assertEqual(lines[1].entry["prev"], ledger.line_hash(lines[0].raw))
        self.assertEqual(lines[2].entry["prev"], ledger.line_hash(lines[1].raw))
        self.assertEqual(ledger.verify_chain(self.path), [])

    def test_editing_a_past_line_breaks_the_chain(self):
        lines = self.raw_lines()
        lines[0] = lines[0].replace("2026-11-25", "2026-11-20", 1)
        self.write_lines(lines)
        problems = ledger.verify_chain(self.path)
        self.assertTrue(any(p.startswith("line 2:") and "chain broken" in p for p in problems), problems)

    def test_removing_a_line_breaks_the_chain(self):
        lines = self.raw_lines()
        self.write_lines([lines[0], lines[2]])
        self.assertTrue(ledger.verify_chain(self.path))

    def test_reordering_lines_breaks_the_chain(self):
        lines = self.raw_lines()
        self.write_lines([lines[1], lines[0], lines[2]])
        self.assertTrue(ledger.verify_chain(self.path))

    def test_garbage_line_is_reported(self):
        self.path.write_text(self.path.read_text(encoding="utf-8") + "not json\n", encoding="utf-8")
        self.assertTrue(any("not valid JSON" in p for p in ledger.verify_chain(self.path)))

    def test_append_refuses_on_a_broken_chain(self):
        lines = self.raw_lines()
        self.write_lines([lines[1], lines[0], lines[2]])
        before = self.path.read_text(encoding="utf-8")
        with self.assertRaises(ledger.LedgerError):
            ledger.append(self.path, [entry("metric:d")])
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_windows_line_endings_still_verify(self):
        self.path.write_bytes(self.path.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(ledger.verify_chain(self.path), [])
        ledger.append(self.path, [entry("metric:d")])
        self.assertEqual(ledger.verify_chain(self.path), [])

    def test_latest_entry_wins(self):
        ledger.append(self.path, [entry("metric:a", fp="sha256:bbb")])
        self.assertEqual(ledger.latest_by_item(ledger.entries(self.path))["metric:a"]["fingerprint"], "sha256:bbb")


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


if __name__ == "__main__":
    unittest.main()
