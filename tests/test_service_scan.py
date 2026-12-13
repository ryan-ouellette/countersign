"""The Power BI Service scan (Connectors step C1a): the fixture tenant, batches, parts, classification, access
for rules, the command and the Status screen section. No network: the fixture is files on disk."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest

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
# workspaces left out). Reports include the app copy "[App] Sales Overview" (C4b commit 3): the scan counts what
# Microsoft returns; only the rules skip it.
HAND_COUNT = {"workspaces": 4, "semantic_models": 5, "tables": 8, "columns": 28, "measures": 8, "roles": 4,
              "reports": 8, "dashboards": 1, "dataflows": 1, "data_sources": 5, "people": 6}
# The uploaded CSV (Connectors C1c): its OneDrive path names the uploader in these two values.
ONEDRIVE_PATHS = ["workspaces/datasets/tables/source/expression", "datasourceInstances/connectionDetails/url"]
BUILT_IN = scan.identity_patterns()
# One made-up value per built-in pattern, as it might sit in ordinary text. The address is joined at run time, so
# no address is written in this file's lines that the repo address check would flag as a real one.
PLANTED = {
    "onedrive_personal": 'Web.Contents("https://contoso-my.sharepoint.example/personal/jordan_contoso_example/x.csv")',
    "email": "Uploaded by jordan" + "@" + "contoso.example from the CSV export",
    "windows_user_folder": 'File.Contents("C:\\Users\\jordan\\Documents\\budget.xlsx")',
    "mac_user_folder": 'File.Contents("/Users/jordan/Documents/budget.xlsx")',
    "linux_home_folder": 'Csv.Document(File.Contents("/home/jordan/exports/budget.csv"))',
    "onedrive_consumer": "https://d.docs.live.net/1a2b3c4d5e6f7a8b/Documents/budget.xlsx",
}


class Many:
    """A stand-in scanner with any number of empty workspaces."""
    name, stand_in = "fixture", True

    def __init__(self, count: int):
        self.ids = [f"00000000-0000-4000-8000-{i:012d}" for i in range(count)]
        self.batches: list[int] = []
        self.open: set[str] = set()
        self.most_in_flight = 0

    def modified_workspaces(self, exclude_personal, exclude_inactive):
        return list(self.ids)

    def request_scan(self, ids, options):
        self.batches.append(len(ids))
        self.open.add(str(len(self.batches)))
        self.most_in_flight = max(self.most_in_flight, len(self.open))
        return str(len(self.batches))

    def scan_status(self, scan_id):
        return scan.SUCCEEDED

    def scan_result(self, scan_id):
        self.open.discard(scan_id)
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
        self.assertEqual(names, ["Sales Analytics", "Finance", "Marketing Sandbox", "Finance - Reports"])

    def test_turning_the_filters_off_includes_them(self):
        saved = self.do_scan(filters={"exclude_personal_workspaces": False, "exclude_inactive_workspaces": False})
        self.assertEqual(saved["counts"]["workspaces"], 6)
        self.assertEqual(saved["counts"]["semantic_models"], 6)
        self.assertEqual(saved["counts"]["people"], 7)            # the deleted workspace's former admin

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
        self.assertIn("1 of 5", part["reason"])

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
        self.assertEqual(len(saved["batches"][0]["workspace_ids"]), 4)
        self.assertIn("refused", saved["batches"][0]["reason"])
        self.assertEqual(saved["parts"]["workspaces"]["status"], scan.PARTIAL)

    def test_an_unknown_status_polls_to_the_limit_and_is_recorded(self):
        clock = scan.SimulatedClock()
        saved = self.do_scan(scanner=self.scanner(statuses=("Running", "Paused")), clock=clock)
        self.assertFalse(saved["complete"])
        self.assertIn("'Paused'", saved["batches"][0]["reason"])
        self.assertGreaterEqual(clock.elapsed, scan.DEADLINE_SECONDS - scan.POLL_SECONDS)
        self.assertLessEqual(clock.elapsed, scan.DEADLINE_SECONDS)
        self.assertEqual(set(clock.waits), {scan.POLL_SECONDS})          # every 30 seconds (Microsoft: 30 to 60)
        self.assertEqual(saved["counts"]["workspaces"], 0)
        self.assertEqual(saved["missing_workspaces"], 4)

    # ---- C1b: the scheduler, an exact Failed, and why models have no tables
    def test_an_exact_failed_status_fails_that_batch_at_once(self):
        clock = scan.SimulatedClock()
        saved = self.do_scan(scanner=self.scanner(statuses=("NotStarted", scan.FAILED)), clock=clock)
        self.assertFalse(saved["complete"])
        batch = saved["batches"][0]
        self.assertEqual((batch["status"], batch["kind"]), ("failed", "failed_status"))
        self.assertEqual(len(batch["workspace_ids"]), 4)
        self.assertLess(clock.elapsed, scan.DEADLINE_SECONDS / 2)          # didn't poll to the limit

    def test_failed_and_unknown_statuses_in_one_run_other_batches_carry_on(self):
        class Mixed(Many):
            def scan_status(self, scan_id):
                return {"1": scan.FAILED, "2": scan.SUCCEEDED}.get(scan_id, "Mystery")
        many = Mixed(250)
        saved = scan.run_scan(many, ALL_ON, FILTERS_ON, clock=scan.SimulatedClock(), deadline_seconds=300)
        self.assertEqual([b["status"] for b in saved["batches"]], ["failed", scan.SUCCEEDED, "failed"])
        self.assertEqual([b.get("kind") for b in saved["batches"]], ["failed_status", None, "not_finished"])
        self.assertEqual(saved["missing_workspaces"], 150)

    def test_poll_seconds_and_in_flight_follow_the_settings(self):
        many = Many(250)
        clock = scan.SimulatedClock()
        scan.run_scan(many, ALL_ON, FILTERS_ON, clock=clock, poll_seconds=60, in_flight=2)
        self.assertEqual(set(clock.waits), {60.0})
        self.assertLessEqual(many.most_in_flight, 2)
        self.assertEqual(many.batches, [100, 100, 50])

    def test_a_schema_retrieval_error_is_recorded_in_microsofts_words(self):
        part = self.do_scan()["parts"]["dataset_schema"]
        marketing = next(m for m in part["models"] if m["name"] == "Marketing Model")
        self.assertIn("Microsoft says: schemaRetrievalError", marketing["cause"])
        self.assertIn("could not be read", marketing["cause"])

    def test_a_model_without_tables_and_no_error_keeps_unknown_with_microsofts_causes(self):
        data = json.loads((self.fixture_dir / "scan_result.json").read_text(encoding="utf-8"))
        model = next(d for w in data["workspaces"] for d in w.get("datasets", []) if d.get("tables"))
        del model["tables"]
        (self.fixture_dir / "scan_result.json").write_text(json.dumps(data), encoding="utf-8")
        part = self.do_scan()["parts"]["dataset_schema"]
        silent = next(m for m in part["models"] if m["name"] == model["name"])
        self.assertIn(scan.UNKNOWN_CAUSE, silent["cause"])
        self.assertIn("never refreshed or republished", silent["cause"])

    def test_the_fixture_records_its_calls(self):
        saved = self.do_scan()
        self.assertEqual(saved["calls"]["counts"]["getInfo"], 1)
        self.assertEqual(saved["calls"]["counts"]["scanResult"], 1)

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
        pieces = scan.pieces(self.do_scan()["result"], "confidential", BUILT_IN)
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
        pieces = scan.pieces(self.do_scan()["result"], "confidential", BUILT_IN)
        # Keyed by text, not path: the uploaded CSV's query shares its path with the SQL ones and is restricted.
        level = {text: lvl for _, text, lvl in pieces}
        for path in ("workspaces/datasets/tables/measures/expression", "datasourceInstances/connectionDetails/server",
                     "workspaces/name"):
            self.assertTrue(all(lvl == "confidential" for p, _, lvl in pieces if p == path), path)
        sql = [t for p, t, _ in pieces if p == "workspaces/datasets/tables/source/expression" and "Sql.Database" in t]
        self.assertEqual(len(sql), 6)
        for text in sql + ["sql01.contoso.example", "https://api.contoso.example/campaigns",
                           "https://fixture.contoso.example/dataflows/customer-cleanup/model.json"]:
            self.assertEqual(level.get(text), "confidential", text)

    # ---- people inside text (Connectors C1c, R-037)
    def test_the_uploaded_csvs_onedrive_path_restricts_the_whole_url_and_query(self):
        result = self.do_scan()["result"]
        found = scan.text_identities(result, BUILT_IN)
        self.assertEqual(sorted(p for p, _ in found), sorted(ONEDRIVE_PATHS))
        self.assertTrue(all(names == ("onedrive_personal",) for _, names in found))
        for path, text, level in scan.pieces(result, "confidential", BUILT_IN):
            if "/personal/" in text:
                self.assertEqual(level, scan.RESTRICTED, path)
                self.assertIn(path, ONEDRIVE_PATHS)

    def test_each_built_in_pattern_restricts_a_value_anywhere_in_the_scan(self):
        for name, text in PLANTED.items():
            with self.subTest(pattern=name):
                result = {"workspaces": [{"name": "W", "description": text,
                                          "datasets": [{"expressions": [{"name": "P", "expression": text}]}]}],
                          "datasourceInstances": [{"connectionDetails": {"path": text}}]}
                levels = {p: lvl for p, _, lvl in scan.pieces(result, "confidential", BUILT_IN)}
                for path in ("workspaces/description", "workspaces/datasets/expressions/expression",
                             "datasourceInstances/connectionDetails/path"):
                    self.assertEqual(levels[path], scan.RESTRICTED, path)
                self.assertEqual(levels["workspaces/name"], "confidential")
                self.assertTrue(all(name in names for _, names in scan.text_identities(result, BUILT_IN)))

    def test_names_that_are_not_people_stay_unclassified(self):
        for text in ("sql01.contoso.example", "https://api.contoso.example/campaigns",
                     "https://api.contoso.example/home/index", "https://api.contoso.example/app/Users/list",
                     'let Source = Sql.Database("sql01.contoso.example", "FinanceDW") in Source',
                     "[Sales Rep Email] = USERPRINCIPALNAME()", "SUM(Revenue[Amount])"):
            with self.subTest(text=text):
                self.assertEqual(BUILT_IN.found_in(text), ())

    def test_an_organizations_own_pattern_is_honoured(self):
        share = r'Folder.Files("\\files.contoso.example\home\jordan\exports")'
        result = {"datasourceInstances": [{"connectionDetails": {"path": share}}]}
        self.assertEqual(scan.text_identities(result, BUILT_IN), [])
        mine = scan.identity_patterns({"home_share": r"(?i)\\\\files\.contoso\.example\\home\\[^\\\s]+"})
        self.assertEqual(scan.text_identities(result, mine),
                         [("datasourceInstances/connectionDetails/path", ("home_share",))])
        self.assertEqual(scan.identity_patterns_for(self.project).names[-1], "home_share")   # the demo's own

    def test_a_built_in_pattern_cant_be_replaced(self):
        patterns = scan.identity_patterns({"email": "nothing-matches-this"})
        self.assertEqual(dict(patterns.patterns)["email"].pattern, scan.IDENTITY_PATTERNS_BUILT_IN["email"])

    def test_a_personal_workspaces_name_is_restricted(self):
        result = self.do_scan(filters={"exclude_personal_workspaces": False})["result"]
        levels = {t: lvl for p, t, lvl in scan.pieces(result, "confidential", BUILT_IN) if p == "workspaces/name"}
        self.assertEqual(levels["PersonalWorkspace Analyst One"], scan.RESTRICTED)
        self.assertEqual(levels["Sales Analytics"], "confidential")

    def test_a_scan_saved_before_c1c_is_classified_on_read(self):
        saved = self.do_scan()
        saved["sensitivity"] = {"default": "confidential", "note": "the note a scan saved before C1c carries"}
        saved.pop("identity_patterns", None)
        scan_store.save(self.project, saved)
        before = scan.content_fingerprint(scan_store.latest(self.project))
        back = scan_store.latest(self.project)
        self.assertEqual(len(scan.text_identities(back["result"], scan.identity_patterns_for(self.project))), 2)
        self.assertEqual(scan.content_fingerprint(back), before)
        self.assertNotIn("text_identities", back["counts"])          # computed on read, never stored

    def test_the_new_scan_notes_its_patterns(self):
        note = self.do_scan(identity_pattern_names=("onedrive_personal", "home_share"))["sensitivity"]
        self.assertEqual(note["identity_patterns"], ["onedrive_personal", "home_share"])
        self.assertIn("a person inside its text", note["note"])

    def test_scanner_for_reads_the_adapter(self):
        self.assertIsInstance(scan.scanner_for(self.project), scan.FixtureScanner)
        self.set_adapter("none")
        self.assertIsNone(scan.scanner_for(self.project))


class FixtureMatchesTheTrialTenant(unittest.TestCase):
    """The fixture carries what the trial tenant's scanner returned on 2026-12-09 (C2, commit 4), with made-up values."""

    def setUp(self):
        self.result = json.loads((ROOT / scan.FIXTURE_DIR / "scan_result.json").read_text(encoding="utf-8"))
        self.workspaces = self.result["workspaces"]
        self.datasets = [d for w in self.workspaces for d in w["datasets"]]
        self.reports = [r for w in self.workspaces for r in w["reports"]]

    def test_every_workspace_has_datamarts_and_every_person_a_user_type(self):
        for w in self.workspaces:
            self.assertEqual(w["datamarts"], [], w["id"])
            for u in w["users"]:
                self.assertEqual("userType" in u, u["principalType"] == "User", u["displayName"])
        types = {u["displayName"]: u.get("userType") for w in self.workspaces for u in w["users"]}
        self.assertEqual(types["Contractor One"], "Guest")    # the contractor with Member access is an external user

    def test_semantic_models_carry_the_configurer_id_flags_and_users(self):
        graph = {u["emailAddress"]: u["graphId"] for d in self.datasets for u in d["users"] if "emailAddress" in u}
        for d in self.datasets:
            self.assertEqual(d["configuredById"], graph[d["configuredBy"]], d["name"])
            self.assertEqual(d["isEffectiveIdentityRequired"], bool(d.get("roles")), d["name"])
            self.assertEqual(d["isEffectiveIdentityRolesRequired"], bool(d.get("roles")), d["name"])
            self.assertTrue(d["users"], d["name"])
            for u in d["users"]:
                self.assertIn("datasetUserAccessRight", u)
                self.assertIn("graphId", u)

    def test_reports_carry_creator_and_modifier_ids_and_their_users_graph_ids(self):
        for r in self.reports:
            self.assertRegex(r["createdById"], r"^00000000-0000-4000-8000-0000000009\d\d$")
            self.assertRegex(r["modifiedById"], r"^00000000-0000-4000-8000-0000000009\d\d$")
            for u in r.get("users") or []:
                self.assertIn("graphId", u)
                self.assertIn("userType", u)

    def test_a_calculated_column_and_the_upload_without_summarize_settings(self):
        columns = {(d["name"], t["name"], c["name"]): c for d in self.datasets for t in d.get("tables") or []
                   for c in t["columns"]}
        self.assertIn("IF(", columns[("Finance Model", "Revenue", "Amount Band")]["expression"])
        upload = [c for (model, _, _), c in columns.items() if model == "Campaign Spend Upload"]
        self.assertEqual(len(upload), 3)
        self.assertFalse(any("summarizeBy" in c for c in upload))   # as the real scanner: 0 of 69 columns had it
        self.assertEqual(columns[("Finance Model", "Revenue", "CustomerID")]["summarizeBy"], "Sum")   # the ID-summed case stays

    def test_person_ids_are_restricted_and_not_counted_as_extra_people(self):
        saved = scan.run_scan(scan.FixtureScanner(ROOT / scan.FIXTURE_DIR), ALL_ON, FILTERS_ON)
        self.assertEqual(saved["counts"]["people"], 6)
        for path, _, level in scan.pieces(saved["result"], "confidential", BUILT_IN):
            if path.rsplit("/", 1)[-1] in ("configuredById", "createdById", "modifiedById", "graphId", "userType"):
                self.assertEqual(level, scan.RESTRICTED, path)


class ScanCommand(ScanProject):
    """scripts/scan_service.py, pointed at the temporary project with COUNTERSIGN_ROOT."""

    def command(self, *args: str) -> subprocess.CompletedProcess:
        env = {k: v for k, v in os.environ.items() if k != ROOT_VARIABLE} | {ROOT_VARIABLE: str(self.project.root),
                                                                              "PYTHONUTF8": "1"}
        return subprocess.run([sys.executable, str(ROOT / "scripts" / "scan_service.py"), *args], env=env,
                              capture_output=True, text=True, timeout=120)

    def test_adapter_none_says_not_configured(self):
        self.set_adapter("none")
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
        self.assertIn("Values with a person inside text: 2, classified restricted (workspaces/datasets/tables/source/"
                      "expression, datasourceInstances/connectionDetails/url)", run.stdout)
        self.assertNotIn("jordan", run.stdout)
        self.assertIn("Nothing was sent to AI", run.stdout)
        self.assertNotIn("@", run.stdout)                               # no address is ever printed

    def test_a_run_can_turn_an_option_off(self):
        self.assertEqual(self.command("--no-users").returncode, 0)
        saved = scan_store.latest(self.project)
        self.assertFalse(saved["options"]["artifact_users"])
        self.assertEqual(saved["parts"]["artifact_users"]["status"], scan.MISSING)
        self.assertEqual(saved["counts"]["people"], 5)       # configuredBy and role members still name people


    def test_identities_prints_counts_and_paths_never_a_value(self):
        saved = scan.run_scan(scan.FixtureScanner(self.fixture_dir), ALL_ON, FILTERS_ON)
        saved["result"]["workspaces"][0]["description"] = PLANTED["email"]
        saved["result"]["workspaces"][0]["odd key: jordan"] = PLANTED["windows_user_folder"]
        scan_store.save(self.project, saved)
        run = self.command("--identities")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("Values with a person inside text: 4, all classified restricted", run.stdout)
        self.assertIn("datasourceInstances/connectionDetails/url", run.stdout)
        self.assertIn("workspaces/(key not shown)", run.stdout)
        self.assertIn("(onedrive_personal)", run.stdout)
        self.assertIn("Data source types with a person inside text: Web", run.stdout)
        self.assertIn("Values that match a pattern but are not restricted: 0", run.stdout)
        self.assertIn("No value was printed.", run.stdout)
        for value in ("jordan", "@", "sharepoint", "Users", "contoso", "/personal/"):
            self.assertNotIn(value, run.stdout)

    def test_identities_picks_the_newest_real_tenant_scan(self):
        fixture = scan.run_scan(scan.FixtureScanner(self.fixture_dir), ALL_ON, FILTERS_ON)
        real = {**scan.run_scan(scan.FixtureScanner(self.fixture_dir), ALL_ON, FILTERS_ON), "adapter": "powerbi_admin_api",
                "stand_in": False}
        real["started_at"] = "2026-12-01T00:00:00Z"                  # older than the fixture scan saved after it
        real_path = scan_store.save(self.project, real)
        scan_store.save(self.project, fixture)
        run = self.command("--identities")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn(f"Run {real_path.stem} (powerbi_admin_api, real tenant)", run.stdout)

    def test_identities_with_no_saved_scan(self):
        run = self.command("--identities")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("No saved Service scans yet", run.stdout)


class StatusSection(ScanProject):

    def test_adapter_none(self):
        self.set_adapter("none")
        self.assertIn("every Service rule shows not checked", _service_scan(self.project).headline)

    def test_a_complete_scan_shows_counts_and_parts(self):
        saved = scan.run_scan(scan.FixtureScanner(self.fixture_dir), ALL_ON, FILTERS_ON)
        scan_store.save(self.project, saved)
        section = _service_scan(self.project)
        self.assertIn("complete", section.headline)
        self.assertIn("stand-in", section.headline)
        self.assertEqual(section.people, HAND_COUNT["people"])
        self.assertEqual(section.text_identities_line,
                         "Values with a person inside text: 2, classified restricted and never sent to AI")
        self.assertIn("Partial parts: dataset_schema", section.parts[1])

    def test_an_incomplete_scan_says_so(self):
        scanner = scan.FixtureScanner(self.fixture_dir, statuses=("Running",))
        scan_store.save(self.project, scan.run_scan(scanner, ALL_ON, FILTERS_ON))
        self.assertIn("incomplete", _service_scan(self.project).headline)
