"""Generated reports change only when their content does (Connectors step C1b): governance/report.json,
governance/ai_safety_report.json and governance/ai_exposure_report.md are left alone when only their time (or a run
ID) would change, and a real change is still written."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from tests.support import HAS_DBT_STATE, ScanProject, TempProject

from countersign_core import scan_store
from countersign_core import service_scan as scan
from countersign_core.quiet_write import write_json_if_changed, write_text_if_changed

ALL_ON = {o: True for o in scan.OPTIONS}
FILTERS_ON = {f: True for f in scan.WORKSPACE_FILTERS}


class QuietWriteTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_json_time_only_change_leaves_the_file_byte_identical(self):
        path = self.folder / "r.json"
        self.assertTrue(write_json_if_changed(path, {"checked_at": "1", "n": 1}, ["checked_at"]))
        before = path.read_bytes()
        self.assertFalse(write_json_if_changed(path, {"checked_at": "2", "n": 1}, ["checked_at"]))
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(json.loads(before)["checked_at"], "1")      # the old time stays: when content last changed

    def test_json_real_change_is_written_with_its_new_time(self):
        path = self.folder / "r.json"
        write_json_if_changed(path, {"checked_at": "1", "n": 1}, ["checked_at"])
        self.assertTrue(write_json_if_changed(path, {"checked_at": "2", "n": 2}, ["checked_at"]))
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"checked_at": "2", "n": 2})

    def test_json_is_lf_bytes_and_an_older_crlf_file_settles_once(self):
        path = self.folder / "r.json"
        path.write_bytes(b'{\r\n  "checked_at": "1",\r\n  "n": 1\r\n}')
        self.assertTrue(write_json_if_changed(path, {"checked_at": "2", "n": 1}, ["checked_at"]))   # layout fixed
        self.assertNotIn(b"\r\n", path.read_bytes())
        self.assertTrue(path.read_bytes().endswith(b"}\n"))
        self.assertFalse(write_json_if_changed(path, {"checked_at": "3", "n": 1}, ["checked_at"]))

    def test_text_generated_line_only_change_is_not_written(self):
        path = self.folder / "r.md"
        write_text_if_changed(path, "# R\nGenerated 1\nbody\n", ["Generated "])
        before = path.read_bytes()
        self.assertFalse(write_text_if_changed(path, "# R\nGenerated 2\nbody\n", ["Generated "]))
        self.assertEqual(path.read_bytes(), before)

    def test_text_real_change_is_written(self):
        path = self.folder / "r.md"
        write_text_if_changed(path, "# R\nGenerated 1\nbody\n", ["Generated "])
        self.assertTrue(write_text_if_changed(path, "# R\nGenerated 2\nnew body\n", ["Generated "]))
        self.assertIn(b"new body", path.read_bytes())
        self.assertNotIn(b"\r\n", path.read_bytes())


@unittest.skipUnless(HAS_DBT_STATE, "needs a dbt manifest (dbt parse or dbt build)")
class GovernanceReportTest(TempProject):
    def run_check(self) -> None:
        import check_governance
        with contextlib.redirect_stdout(io.StringIO()):
            check_governance.run(self.project)

    def test_check_governance_twice_leaves_report_json_unchanged(self):
        self.run_check()
        report = self.project.governance_dir / "report.json"
        before = report.read_bytes()
        self.run_check()
        self.assertEqual(report.read_bytes(), before)

    def test_check_governance_writes_a_real_change(self):
        self.run_check()
        report = self.project.governance_dir / "report.json"
        data = json.loads(report.read_text(encoding="utf-8"))
        data["rubric_counts"] = {"passed": -1}                      # pretend the last run found something else
        report.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        self.run_check()
        self.assertNotEqual(json.loads(report.read_text(encoding="utf-8"))["rubric_counts"], {"passed": -1})


class ScanFingerprintTest(ScanProject):
    def scan_and_save(self) -> dict:
        result = scan.run_scan(scan.FixtureScanner(self.fixture_dir), ALL_ON, FILTERS_ON)
        scan_store.save(self.project, result)
        return scan_store.load(self.project, result["run_id"])

    def test_two_scans_of_an_unchanged_tenant_have_one_fingerprint(self):
        first, second = self.scan_and_save(), self.scan_and_save()
        self.assertNotEqual(first["run_id"], second["run_id"])
        self.assertEqual(scan.content_fingerprint(first), scan.content_fingerprint(second))

    def test_a_changed_tenant_changes_the_fingerprint(self):
        first = self.scan_and_save()
        self.set_tenant(detailed_metadata=False)
        self.assertNotEqual(scan.content_fingerprint(first), scan.content_fingerprint(self.scan_and_save()))

    def test_exposure_report_scan_line_shows_the_fingerprint_not_the_run_id(self):
        import ai_exposure_report
        saved = self.scan_and_save()
        from unittest import mock
        from countersign_core.project import ROOT_VARIABLE
        with mock.patch.dict("os.environ", {ROOT_VARIABLE: str(self.project.root)}):
            lines = "\n".join(ai_exposure_report.service_scan_section([]))
        self.assertNotIn(saved["run_id"], lines)
        self.assertIn(scan.content_fingerprint(saved), lines)


if __name__ == "__main__":
    unittest.main()
