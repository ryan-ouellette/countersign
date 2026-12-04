"""The Power BI Service scan (Connectors step C1a): the fixture tenant, batches, parts, classification, access
for rules, the command and the Status screen section. No network: the fixture is files on disk."""

from __future__ import annotations

import json
import os
import subprocess
import sys

from tests.support import ROOT, ScanProject

from countersign_core import rules
from countersign_core import scan_store
from countersign_core import service_scan as scan
from countersign_core.project import ROOT_VARIABLE
from countersign_core.rules import Access
from countersign_core.status import _service_scan

ALL_ON = {o: True for o in scan.OPTIONS}
FILTERS_ON = {f: True for f in scan.WORKSPACE_FILTERS}
# Counted by hand from fixtures/powerbi_service/contoso/scan_result.json, default options (personal and deleted
# workspaces left out).
HAND_COUNT = {"workspaces": 3, "semantic_models": 4, "tables": 7, "columns": 24, "measures": 7, "roles": 4,
              "reports": 5, "dashboards": 1, "dataflows": 1, "data_sources": 3, "people": 5}


class Many:
    """A stand-in scanner with any number of empty workspaces."""
    name, stand_in = "fixture", True

    def __init__(self, count: int):
        self.ids = [f"00000000-0000-4000-8000-{i:012d}" for i in range(count)]
        self.batches: list[int] = []

    def modified_workspaces(self, exclude_personal, exclude_inactive):
        return list(self.ids)

    def request_scan(self, ids, options):
        self.batches.append(len(ids))
        return str(len(self.batches))

    def scan_status(self, scan_id):
        return scan.SUCCEEDED

    def scan_result(self, scan_id):
        size = self.batches[int(scan_id) - 1]
        return {"workspaces": [{"id": str(i), "name": f"W{i}", "users": [], "datasets": []} for i in range(size)]}


class FixtureScan(ScanProject):

    def scanner(self, **kwargs) -> scan.FixtureScanner:
        return scan.FixtureScanner(self.fixture_dir, **kwargs)

    def do_scan(self, options=None, filters=None, **kwargs) -> dict:
        return scan.run_scan(kwargs.pop("scanner", None) or self.scanner(), {**ALL_ON, **(options or {})},
                             {**FILTERS_ON, **(filters or {})}, **kwargs)

    # ---- the fixture and batches
    def test_fixture_counts_match_a_hand_count(self):
        saved = self.do_scan()
        self.assertEqual(saved["counts"], HAND_COUNT)
        self.assertTrue(saved["complete"])
        self.assertTrue(saved["stand_in"])

    def test_personal_and_deleted_workspaces_are_left_out_by_default(self):
        names = [w["name"] for w in self.do_scan()["result"]["workspaces"]]
        self.assertEqual(names, ["Sales Analytics", "Finance", "Marketing Sandbox"])

    def test_turning_the_filters_off_includes_them(self):
        saved = self.do_scan(filters={"exclude_personal_workspaces": False, "exclude_inactive_workspaces": False})
        self.assertEqual(saved["counts"]["workspaces"], 5)
        self.assertEqual(saved["counts"]["semantic_models"], 5)
        self.assertEqual(saved["counts"]["people"], 6)            # the deleted workspace's former admin

    def test_250_workspaces_make_batches_of_100_100_and_50(self):
        many = Many(250)
        saved = self.do_scan(scanner=many)
        self.assertEqual(many.batches, [100, 100, 50])
        self.assertEqual(saved["counts"]["workspaces"], 250)
        self.assertEqual([b["workspaces"] for b in saved["batches"]], [100, 100, 50])

    # ---- parts (R-072)
    def test_each_option_off_marks_its_part_not_requested(self):
        for option in scan.OPTIONS:
            with self.subTest(option=option):
                part = self.do_scan(options={option: False})["parts"][option]
                self.assertEqual(part["status"], scan.MISSING)
                self.assertIn("not requested", part["reason"])

    def test_tenant_settings_off_mark_schema_and_expressions_missing_with_an_unknown_cause(self):
        self.set_tenant(detailed_metadata=False)
        parts = self.do_scan()["parts"]
        self.assertEqual(parts["dataset_schema"]["status"], scan.MISSING)
        self.assertIn(scan.UNKNOWN_CAUSE, parts["dataset_schema"]["reason"])
        self.assertNotIn("Enhance admin APIs", parts["dataset_schema"]["reason"])   # the cause isn't certain
        self.assertEqual(parts["dataset_expressions"]["status"], scan.MISSING)
        self.set_tenant(detailed_metadata=True, dax_and_mashup_expressions=False)
        parts = self.do_scan()["parts"]
        self.assertEqual(parts["dataset_expressions"]["status"], scan.MISSING)
        self.assertIn(scan.UNKNOWN_CAUSE, parts["dataset_expressions"]["reason"])

    def test_a_schema_error_makes_the_schema_partial_naming_the_model(self):
        part = self.do_scan()["parts"]["dataset_schema"]
        self.assertEqual(part["status"], scan.PARTIAL)
        self.assertIn("Marketing Model", part["reason"])
        self.assertIn("1 of 4", part["reason"])

    def test_users_missing_on_some_workspaces_is_partial(self):
        data = json.loads((self.fixture_dir / "scan_result.json").read_text(encoding="utf-8"))
        del data["workspaces"][1]["users"]
        (self.fixture_dir / "scan_result.json").write_text(json.dumps(data), encoding="utf-8")
        part = self.do_scan()["parts"]["artifact_users"]
        self.assertEqual(part["status"], scan.PARTIAL)
        self.assertIn("Finance", part["reason"])

    # ---- batches that don't finish
    def test_a_failed_batch_makes_the_scan_incomplete_with_its_workspaces(self):
        class Refusing(scan.FixtureScanner):
            def request_scan(self, ids, options):
                raise scan.ScanError("the service refused this batch")
        saved = self.do_scan(scanner=Refusing(self.fixture_dir))
        self.assertFalse(saved["complete"])
        self.assertEqual(saved["batches"][0]["status"], "failed")
        self.assertEqual(len(saved["batches"][0]["workspace_ids"]), 3)
        self.assertIn("refused", saved["batches"][0]["reason"])
        self.assertEqual(saved["parts"]["workspaces"]["status"], scan.PARTIAL)

    def test_an_unknown_status_polls_to_the_limit_and_is_recorded(self):
        clock = scan.SimulatedClock()
        saved = self.do_scan(scanner=self.scanner(statuses=("Running", "Paused")), clock=clock)
        self.assertFalse(saved["complete"])
        self.assertIn("'Paused'", saved["batches"][0]["reason"])
        self.assertGreaterEqual(clock.elapsed, scan.DEADLINE_SECONDS - scan.POLL_MAX)
        self.assertLessEqual(clock.elapsed, scan.DEADLINE_SECONDS)
        self.assertEqual(clock.waits[:4], [5.0, 10.0, 20.0, 30.0])
        self.assertEqual(saved["counts"]["workspaces"], 0)

    def test_not_started_then_succeeded_reads_the_result(self):
        scanner = self.scanner(statuses=("NotStarted", "NotStarted", scan.SUCCEEDED))
        saved = self.do_scan(scanner=scanner)
        self.assertTrue(saved["complete"])
        self.assertEqual([c[0] for c in scanner.calls],
                         ["modified", "getInfo", "scanStatus", "scanStatus", "scanStatus", "scanResult"])

    def test_sign_in_refused_stops_the_scan(self):
        class Stopped(scan.FixtureScanner):
            def modified_workspaces(self, *_):
                raise scan.ScanStopped("sign-in refused")
        with self.assertRaises(scan.ScanStopped):
            self.do_scan(scanner=Stopped(self.fixture_dir))

    # ---- access for rules
    def test_service_access_gives_present_parts_only(self):
        access = scan.service_access(self.do_scan(), "fixture")
        for a in (Access.SERVICE_ADMIN_SCAN, Access.SERVICE_SCAN_USERS, Access.SERVICE_SCAN_EXPRESSIONS,
                  Access.SERVICE_SCAN_LINEAGE, Access.SERVICE_SCAN_DATASOURCES):
            self.assertTrue(access.has(a), a)
        self.assertFalse(access.has(Access.SERVICE_SCAN_SCHEMA))         # partial counts as missing for now
        rule = rules.Rule("service.users", frozenset({Access.SERVICE_SCAN_USERS}), lambda _: [])
        self.assertEqual(rules.run(rule, access).status, rules.PASSED)

    def test_partial_and_missing_parts_make_a_rule_not_checked_with_the_reason(self):
        rule = rules.Rule("service.schema", frozenset({Access.SERVICE_SCAN_SCHEMA}), lambda _: [])
        result = rules.run(rule, scan.service_access(self.do_scan(), "fixture"))
        self.assertEqual(result.status, rules.NOT_CHECKED)
        self.assertIn("Marketing Model", result.not_checked[0])
        result = rules.run(rule, scan.service_access(self.do_scan(options={"dataset_schema": False}), "fixture"))
        self.assertIn("not requested", result.not_checked[0])

    def test_an_incomplete_scan_gives_no_service_access(self):
        saved = {**self.do_scan(), "complete": False}
        access = scan.service_access(saved, "fixture")
        self.assertEqual(access.available, frozenset())
        self.assertIn("incomplete", access.why_missing(Access.SERVICE_SCAN_USERS))

    def test_adapter_none_or_no_scan_gives_no_service_access(self):
        for scan_record, adapter, words in ((None, "none", "adapters.service_scanner is none"),
                                            (None, "fixture", "scan_service.py")):
            access = scan.service_access(scan_record, adapter)
            self.assertEqual(access.available, frozenset())
            for a in scan.SERVICE_ACCESS:
                self.assertIn(words, access.why_missing(a))

    # ---- classification (R-037)
    def test_people_and_rls_filters_are_restricted(self):
        pieces = scan.pieces(self.do_scan()["result"])
        level = {p: lvl for p, _, lvl in pieces}
        for path in ("workspaces/users/emailAddress", "workspaces/users/displayName", "workspaces/users/graphId",
                     "workspaces/datasets/roles/members/memberName", "workspaces/datasets/configuredBy",
                     "workspaces/datasets/roles/tablePermissions/filterExpression", "workspaces/reports/createdBy",
                     "workspaces/datasets/endorsementDetails/certifiedBy"):
            self.assertEqual(level.get(path), scan.RESTRICTED, path)
        for path, text, lvl in pieces:
            if "@" in text:
                self.assertEqual(lvl, scan.RESTRICTED, path)

    def test_dax_power_query_and_servers_take_the_unclassified_level(self):
        level = {p: lvl for p, _, lvl in scan.pieces(self.do_scan()["result"], "confidential")}
        for path in ("workspaces/datasets/tables/measures/expression", "workspaces/datasets/tables/source/expression",
                     "datasourceInstances/connectionDetails/server", "workspaces/name"):
            self.assertEqual(level.get(path), "confidential", path)

    def test_scanner_for_reads_the_adapter(self):
        self.assertIsInstance(scan.scanner_for(self.project), scan.FixtureScanner)
        self.set_adapter("  service_scanner: none")
        self.assertIsNone(scan.scanner_for(self.project))


class ScanCommand(ScanProject):
    """scripts/scan_service.py, pointed at the temporary project with COUNTERSIGN_ROOT."""

    def command(self, *args: str) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k != ROOT_VARIABLE} | {ROOT_VARIABLE: str(self.project.root),
                                                                              "PYTHONUTF8": "1"}
        return subprocess.run([sys.executable, str(ROOT / "scripts" / "scan_service.py"), *args], env=env,
                              capture_output=True, text=True, timeout=120)

    def test_adapter_none_says_not_configured(self):
        self.set_adapter("  service_scanner: none")
        run = self.command()
        self.assertEqual(run.returncode, 1)
        self.assertIn("not checked", run.stdout)
        self.assertEqual(self.command("--if-configured").returncode, 0)
        self.assertFalse((self.project.root / "scans").exists())

    def test_dry_run_reads_and_saves_nothing(self):
        run = self.command("--dry-run")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("nothing will be read or saved", run.stdout)
        self.assertIn("getArtifactUsers", run.stdout)
        self.assertFalse((self.project.root / "scans").exists())

    def test_a_scan_is_saved_and_its_counts_come_from_the_file(self):
        run = self.command()
        self.assertEqual(run.returncode, 0, run.stderr)
        saved = scan_store.latest(self.project)
        self.assertEqual(saved["counts"], HAND_COUNT)
        self.assertIn(f"Scanned {scan.counts_line(saved['counts'])}", run.stdout)
        self.assertIn(f"People found: {HAND_COUNT['people']}", run.stdout)
        self.assertIn("Nothing was sent to AI", run.stdout)
        self.assertNotIn("@", run.stdout)                               # no address is ever printed

    def test_a_run_can_turn_an_option_off(self):
        self.assertEqual(self.command("--no-users").returncode, 0)
        saved = scan_store.latest(self.project)
        self.assertFalse(saved["options"]["artifact_users"])
        self.assertEqual(saved["parts"]["artifact_users"]["status"], scan.MISSING)
        self.assertEqual(saved["counts"]["people"], 4)       # configuredBy and role members still name people


class StatusSection(ScanProject):

    def test_adapter_none(self):
        self.set_adapter("  service_scanner: none")
        self.assertIn("every Service rule shows not checked", _service_scan(self.project).headline)

    def test_a_complete_scan_shows_counts_and_parts(self):
        saved = scan.run_scan(scan.FixtureScanner(self.fixture_dir), ALL_ON, FILTERS_ON)
        scan_store.save(self.project, saved)
        section = _service_scan(self.project)
        self.assertIn("complete", section.headline)
        self.assertIn("stand-in", section.headline)
        self.assertEqual(section.people, HAND_COUNT["people"])
        self.assertIn("Partial parts: dataset_schema", section.parts[1])

    def test_an_incomplete_scan_says_so(self):
        scanner = scan.FixtureScanner(self.fixture_dir, statuses=("Running",))
        scan_store.save(self.project, scan.run_scan(scanner, ALL_ON, FILTERS_ON))
        self.assertIn("incomplete", _service_scan(self.project).headline)
