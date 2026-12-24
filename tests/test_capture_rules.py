"""The rules on the rest of a tenant capture (Connectors C4b, commit 3): connection names (R-079), gateways, capacities,
pipelines and apps (R-083), the reserved security groups line, the roll-up without reserved lines, app copies of
reports in the scan, and the replay of a real capture with --rules --tenant-run. All offline: the fixture capture and
scan, copies changed in memory, made-up real-adapter captures and scans saved in a throwaway project, and a stubbed
clock. No test reads a real capture or scan, or reaches Microsoft."""

from __future__ import annotations

import contextlib
import copy
import datetime as dt
import io
import os
import unittest
from dataclasses import replace
from unittest import mock

from tests import support  # noqa: F401  (puts scripts/ on the path)
from tests.support import ROOT, ScanProject

from countersign_core import capture_rules as cr
from countersign_core import rules
from countersign_core import scan_store
from countersign_core import service_rules as sr
from countersign_core import service_scan as scan
from countersign_core import source_key
from countersign_core import tenant_capture as tc
from countersign_core import tenant_rules as tr
from countersign_core.project import ROOT_VARIABLE, Project
from countersign_core.settings import load_setting, settings_problems

T0 = dt.datetime(2026, 12, 14, 10, 0, 0, tzinfo=dt.timezone.utc)
SOON = T0 + dt.timedelta(hours=1)
BOOK = sr.load_rulebook(Project(ROOT))
PATTERNS = scan.identity_patterns()
REAL_KEY = "a1b2c3d4e5f6"


def fixture_scan() -> dict:
    saved = scan.run_scan(scan.FixtureScanner(ROOT / scan.FIXTURE_DIR, now=lambda: T0),
                          {o: True for o in scan.OPTIONS}, {f: True for f in scan.WORKSPACE_FILTERS})
    saved["run_id"] = "20261214T100000Z-fixture-abc123"
    return saved


def fixture_capture(started: dt.datetime = T0, **requested) -> dict:
    parts = {p: requested.get(p, True) for p in tc.PARTS}
    saved = tc.run_capture(tc.FixtureTenant(ROOT / tc.FIXTURE_TENANT_DIR), parts, max_pages=50,
                           max_app_user_calls=requested.get("max_app_user_calls", 100), patterns=PATTERNS,
                           started=started)
    saved["run_id"], saved["server_started_at"] = "20261214T100000Z-fixture-def456", scan.iso(started)
    return saved


SCAN = fixture_scan()
CAPTURE = fixture_capture()
BASELINE = tr.read_baseline(ROOT / tr.FIXTURE_BASELINE)


def changed(change, saved: dict | None = None) -> dict:
    out = copy.deepcopy(CAPTURE if saved is None else saved)
    change(out)
    return out


def run(capture: dict | None = None, saved: dict | None = None, now: dt.datetime = SOON, book: sr.Rulebook = BOOK,
        **more) -> sr.RulesReport:
    inp = tr.TenantInput(more.pop("adapter", "fixture"), CAPTURE if capture is None else capture, BASELINE, **more)
    return sr.evaluate(SCAN if saved is None else saved, inp.adapter, book, now, inp)


REPORT = run()


def row(report: sr.RulesReport, rule: str, item: str | None = None) -> sr.Finding:
    return next(f for f in report.findings if f.rule_id == rule and f.item == item)


def outcome(report: sr.RulesReport, rule: str, item: str | None = None) -> tuple[str, tuple[str, ...]]:
    f = row(report, rule, item)
    return f.status, f.codes


def with_book(**changes) -> sr.Rulebook:
    return replace(BOOK, capture=replace(BOOK.capture, **changes))


class Fixture(unittest.TestCase):
    """The fixture's expected rows for the new rules (plan section 13)."""

    def test_each_rule_on_the_fixture(self):
        want = {
            (cr.NAMES, "PROD - Finance DW"): (rules.PASSED, ()),
            (cr.NAMES, "PROD - Finance DW Copy"): (rules.FAILED, ("wrong_environment",)),
            (cr.NAMES, "Sales warehouse"): (rules.FAILED, ("no_pattern",)),
            (cr.NAMES, "Campaign files"): (rules.FAILED, ("personal_storage", "no_pattern")),
            (cr.GATEWAY_SETUP, "Contoso Gateway"): (rules.PASSED, ()),
            (cr.GATEWAY_SETUP, cr.PERSONAL_GATEWAY): (rules.FAILED, ("personal_gateway",)),
            (cr.CAPACITY_STATE, "Contoso P1"): (rules.PASSED, ()),
            (cr.CAPACITY_STATE, "Contoso Trial"): (rules.FAILED, ("state_suspended",)),
            (cr.CAPACITY_ADMINS, "Contoso P1"): (rules.PASSED, ()),
            (cr.CAPACITY_ADMINS, "Contoso Trial"): (rules.FAILED, ("few_admins",)),
            (cr.PIPELINE_USERS, "Finance Release"): (rules.PASSED, ()),
            (cr.PIPELINE_USERS, "Old Pipeline"): (rules.FAILED, ("orphaned",)),
            (cr.PIPELINE_STAGES, "Finance Release"): (rules.PASSED, ()),
            (cr.PIPELINE_STAGES, "Old Pipeline"): (rules.NOT_CHECKED, ("workspace_not_in_scan",)),
            (cr.APP_USERS, "Sales App"): (rules.PASSED, ()),
            (cr.APP_USERS, "Marketing App"): (rules.FAILED, ("guest_user", "individual_user")),
            (cr.SECURITY_GROUPS, None): (rules.NOT_CHECKED, ("not_built",)),
        }
        got = {(f.rule_id, f.item): (f.status, f.codes) for f in REPORT.findings if f.rule_id in cr.CAPTURE_RULES}
        self.assertEqual(got, want)

    def test_findings_sit_under_their_part(self):
        self.assertEqual({f.workspace for f in REPORT.findings if f.rule_id in cr.CAPTURE_RULES},
                         {"(connections)", "(gateways)", "(capacities)", "(pipelines)", "(apps)", sr.TENANT})
        self.assertEqual(row(REPORT, cr.CAPACITY_STATE, "Contoso Trial").subject, "(capacities) / Contoso Trial")

    def test_notes_for_unassigned_stages(self):
        self.assertEqual(row(REPORT, cr.PIPELINE_STAGES, "Finance Release").notes,
                         ("1 stage with no workspace assigned",))
        self.assertEqual(row(REPORT, cr.PIPELINE_STAGES, "Old Pipeline").notes,
                         ("2 stages with no workspace assigned",))

    def test_the_wording(self):
        lines = sr.report_lines(REPORT)
        for expected in (
                "  service.connections.names  (connections) / PROD - Finance DW Copy: the name says production, but it "
                "points at test (SQL sql-test.contoso.example / FinanceDW)",
                "  service.connections.names  (connections) / Sales warehouse: the name matches no naming pattern "
                "(expected one of PROD - *)",
                "  service.capacity.state  (capacities) / Contoso Trial: state Suspended",
                "  service.capacity.admins  (capacities) / Contoso Trial: 1 admin listed (at least 2)",
                "  service.pipeline.users  (pipelines) / Old Pipeline: no users (an orphaned pipeline: nobody can "
                "manage it)",
                "  service.app.users  (apps) / Marketing App: 1 guest and 1 individual among its users (app users "
                "must be groups)",
                "  service.gateway.setup  (gateways) / (personal gateway): personal gateways aren't allowed "
                "(service_rules.gateways.setup.allow_personal is false)"):
            with self.subTest(line=expected[:60]):
                self.assertIn(expected, lines)

    def test_rule_lines(self):
        self.assertEqual(sr.rule_line(REPORT, cr.NAMES),
                         "service.connections.names (R-079): connections: 1 passed, 3 failed; only connections shared "
                         "with the scanner are seen; how many others exist is unknown")
        self.assertEqual(sr.rule_line(REPORT, cr.CAPACITY_ADMINS),
                         "service.capacity.admins (R-083): capacities: 1 passed, 1 failed")
        self.assertEqual(sr.rule_line(REPORT, cr.SECURITY_GROUPS),
                         "service.security_groups (R-083): not built (reserved: always not checked, and not counted "
                         "in the roll-up)")
        self.assertEqual(len(sr.RULE_ORDER), 25)
        self.assertEqual(sum(len(g) for _t, g in sr.RULE_GROUPS), 25)
        self.assertEqual(len(sr.RULE_GROUPS), 7)

    def test_count_lines(self):
        lines = sr.report_lines(REPORT)
        self.assertIn("Workspaces looked up in scan 20261214T100000Z-fixture-abc123 (same tenant, taken "
                      "2026-12-14T10:00:00Z; IDs, names and data sources only)", lines)
        self.assertIn("Data sources in the scan that use a gateway or connection the scanner can't see: 0", lines)
        self.assertIn("Workspaces in the scan on a capacity the capacity list doesn't show: 0", lines)

    def test_same_results_twice(self):
        again = run()
        self.assertEqual(sr.expected_rows(again), sr.expected_rows(REPORT))


class Names(unittest.TestCase):

    def conn(self, name: str, kind: str = "SQL", path: str = "sql01.contoso.example;FinanceDW") -> dict:
        return {"id": "c1", "displayName": name, "connectionDetails": {"type": kind, "path": path}}

    def judge(self, c: dict, book: sr.Rulebook = BOOK):
        return cr.judge_name(c, book.capture, PATTERNS, lambda ref: sr.environment_of(ref, book))

    def test_three_outcomes(self):
        self.assertEqual(self.judge(self.conn("PROD - X"))[0].status, rules.PASSED)
        result, codes, *_ = self.judge(self.conn("TEST - X"))
        self.assertEqual((result.status, codes), (rules.FAILED, ["wrong_environment"]))
        self.assertIn("the name says test, but it points at production", result.problems[0])
        result, codes, *_ = self.judge(self.conn("Finance warehouse"))
        self.assertEqual((result.status, codes), (rules.FAILED, ["no_pattern"]))

    def test_no_pattern_as_a_note(self):
        result, codes, notes, note_codes = self.judge(self.conn("Finance warehouse"), with_book(no_pattern="note"))
        self.assertEqual((result.status, codes, note_codes), (rules.PASSED, [], ["no_pattern"]))
        self.assertIn("expected one of PROD - *", notes[0])

    def test_unknown_environment_is_not_checked(self):
        result, codes, *_ = self.judge(self.conn("PROD - Public Data", "Web", "https://www.fec.gov/"))
        self.assertEqual((result.status, codes), (rules.NOT_CHECKED, ["environment_unknown"]))
        self.assertIn("Web www.fec.gov matches no environment", result.not_checked[0])

    def test_personal_storage_fails_and_never_shows_the_path(self):
        c = self.conn("PROD - Files", "Web", "https://contoso-my.sharepoint.example/personal/planted_person_contoso_"
                                             "example/Documents/x.csv")
        result, codes, *_ = self.judge(c)
        self.assertEqual((result.status, codes), (rules.FAILED, ["personal_storage"]))
        self.assertNotIn("planted_person", " ".join(result.reasons))

    def test_a_name_with_a_person_inside_isnt_shown(self):
        capture = changed(lambda s: s["data"]["connections"][0].update(displayName="jordan@contoso.example's DW"))
        names = [f.item for f in run(capture).of(cr.NAMES)]
        self.assertIn(cr.NAME_HIDDEN, names)
        self.assertNotIn("jordan@contoso.example's DW", names)

    def test_none_shared(self):
        report = run(changed(lambda s: s["data"].update(connections=[])))
        self.assertEqual([(f.kind, f.status, f.codes) for f in report.of(cr.NAMES)],
                         [("tenant", rules.NOT_CHECKED, ("none_shared",))])
        self.assertIn("no connections are shared with the scanner", report.of(cr.NAMES)[0].result.not_checked[0])

    def test_empty_patterns_is_nothing_to_check(self):
        report = run(book=with_book(name_patterns=()))
        self.assertEqual(report.of(cr.NAMES), [])
        self.assertIn("nothing to check (the rulebook has no naming patterns", sr.rule_line(report, cr.NAMES))

    def test_patterns_ignore_case(self):
        self.assertEqual(self.judge(self.conn("prod - lower"))[0].status, rules.PASSED)


class SourceOfConnection(unittest.TestCase):

    def test_forms(self):
        ref = source_key.source_of_connection("SQL", "sql01.contoso.example;FinanceDW", PATTERNS)
        self.assertEqual((ref.type, ref.server, ref.database), ("sql", "sql01.contoso.example", "financedw"))
        ref = source_key.source_of_connection("Web", "https://www.fec.gov/data/", PATTERNS)
        self.assertEqual((ref.host, ref.shown), ("www.fec.gov", "Web www.fec.gov (path not shown)"))
        ref = source_key.source_of_connection("Folder", r"\\files01\share\finance", PATTERNS)
        self.assertEqual(ref.host, "files01")
        ref = source_key.source_of_connection("File", r"C:\Users\someone\x.csv", PATTERNS)
        self.assertTrue(ref.personal)
        ref = source_key.source_of_connection("AnalysisServices", "asazure://westus.example/model", PATTERNS)
        self.assertEqual(ref.host, "westus.example")
        ref = source_key.source_of_connection("Odbc", "dsn01", PATTERNS)
        self.assertEqual(ref.server, "dsn01")

    def test_unreadable_has_no_address(self):
        for path in (None, "", 42):
            with self.subTest(path=path):
                ref = source_key.source_of_connection("SQL", path, PATTERNS)
                self.assertIn(source_key.NO_ADDRESS, ref.shown)
                self.assertIsNone(sr.environment_of(ref, BOOK))


class Gateways(unittest.TestCase):

    def judge(self, g: dict, **changes):
        return cr.judge_gateway(g, replace(BOOK.capture, **changes))

    def test_outcomes(self):
        self.assertEqual(self.judge({"type": "OnPremises", "numberOfMemberGateways": 2})[0].status, rules.PASSED)
        result, codes, *_ = self.judge({"type": "OnPremises", "numberOfMemberGateways": 1})
        self.assertEqual((result.status, codes), (rules.FAILED, ["few_members"]))
        self.assertEqual(result.problems, ("1 member gateway in the cluster (at least 2)",))
        self.assertEqual(self.judge({"type": "OnPremises"})[1], ["members_unknown"])
        self.assertEqual(self.judge({"type": "OnPremises", "numberOfMemberGateways": True})[1], ["members_unknown"])
        self.assertEqual(self.judge({"type": "VirtualNetwork"})[0].status, rules.PASSED)
        self.assertEqual(self.judge({"type": "SomethingNew"})[1], ["unknown_type"])
        self.assertEqual(self.judge({"type": "OnPremisesPersonal"})[1], ["personal_gateway"])
        self.assertEqual(self.judge({"type": "OnPremisesPersonal"}, allow_personal_gateways=True)[0].status,
                         rules.PASSED)

    def test_none_shared(self):
        report = run(changed(lambda s: s["data"].update(gateways=[])))
        self.assertEqual([(f.status, f.codes) for f in report.of(cr.GATEWAY_SETUP)],
                         [(rules.NOT_CHECKED, ("none_shared",))])


class Capacities(unittest.TestCase):

    def test_states(self):
        for state, want in (("Active", rules.PASSED), ("active", rules.PASSED), ("Suspended", rules.FAILED),
                            ("Deleted", rules.FAILED), ("ProvisionFailed", rules.FAILED), ("Invalid", rules.FAILED),
                            ("Provisioning", rules.NOT_CHECKED), ("UpdatingSku", rules.NOT_CHECKED),
                            ("Deleting", rules.NOT_CHECKED), (None, rules.NOT_CHECKED), ("Odd state!", rules.NOT_CHECKED)):
            with self.subTest(state=state):
                self.assertEqual(cr.judge_capacity_state({"state": state}, BOOK.capture)[0].status, want)
        result, codes, *_ = cr.judge_capacity_state({"state": "Odd state!"}, BOOK.capture)
        self.assertEqual(codes, ["state_not_judged"])
        self.assertNotIn("Odd state!", " ".join(result.reasons))

    def test_admins(self):
        book = BOOK.capture
        self.assertEqual(cr.judge_capacity_admins({"admins": ["a", "b"]}, book)[0].status, rules.PASSED)
        result, codes, *_ = cr.judge_capacity_admins({"admins": []}, book)
        self.assertEqual((result.status, codes, list(result.reasons)),
                         (rules.NOT_CHECKED, ["admins_not_listed"],
                          ["not checked: Microsoft listed no admins for this capacity (trial capacities may not "
                           "report them)"]))
        self.assertEqual(cr.judge_capacity_admins({"admins": [" "]}, book)[1], ["admins_not_listed"])
        result, codes, *_ = cr.judge_capacity_admins({"admins": ["a"]}, book)
        self.assertEqual((result.status, codes, result.problems),
                         (rules.FAILED, ["few_admins"], ("1 admin listed (at least 2)",)))
        self.assertEqual(cr.judge_capacity_admins({"admins": ["a", " "]}, book)[1], ["few_admins"])
        self.assertEqual(cr.judge_capacity_admins({}, book)[1], ["admins_unknown"])
        self.assertEqual(cr.judge_capacity_admins({"admins": ["a"]}, replace(book, min_capacity_admins=1))[0].status,
                         rules.PASSED)

    def test_no_capacities_is_nothing_to_check(self):
        report = run(changed(lambda s: s["data"].update(capacities=[])))
        self.assertEqual(report.of(cr.CAPACITY_STATE), [])
        self.assertIn("nothing to check (no capacities)", sr.rule_line(report, cr.CAPACITY_STATE))


class Pipelines(unittest.TestCase):

    def test_users(self):
        book = BOOK.capture
        group = {"identifier": "g", "principalType": "Group", "accessRight": "Admin"}
        person = {"identifier": "p@contoso.example", "principalType": "User", "accessRight": "Admin"}
        guest = {"identifier": "x_fabrikam.example#EXT#@contoso.example", "principalType": "User"}
        app = {"identifier": "a", "principalType": "App"}
        self.assertEqual(cr.judge_pipeline_users({"users": [group]}, book)[0].status, rules.PASSED)
        result, codes, *_ = cr.judge_pipeline_users({"users": [person]}, book)
        self.assertEqual((result.problems, codes), (("1 individual user (pipeline users must be groups)",),
                                                    ["individual_user"]))
        result, codes, *_ = cr.judge_pipeline_users({"users": [guest, person, app, group]}, book)
        self.assertEqual(codes, ["guest_user", "individual_user", "app_user"])
        loose = replace(book, pipeline_users_must_be_groups=False)
        self.assertEqual(cr.judge_pipeline_users({"users": [person, app]}, loose)[0].status, rules.PASSED)
        self.assertEqual(cr.judge_pipeline_users({"users": [guest]}, loose)[1], ["guest_user"])
        self.assertEqual(cr.judge_pipeline_users({"users": []}, book)[1], ["orphaned"])
        self.assertEqual(cr.judge_pipeline_users({}, book)[1], ["users_unknown"])
        self.assertEqual(cr.judge_pipeline_users({"users": [{"identifier": "?"}]}, book)[1], ["individual_user"])

    def test_stages(self):
        view = cr.view_of(SCAN)
        ws = "00000000-0000-4000-8000-000000000102"
        self.assertEqual(cr.judge_pipeline_stages({"stages": [{"order": 0, "workspaceId": ws.upper()}]}, view)[0].status,
                         rules.PASSED)
        result, codes, notes, _ = cr.judge_pipeline_stages({"stages": [{"order": 0}, {"order": 1}]}, view)
        self.assertEqual((result, codes, notes), (None, [], ["2 stages with no workspace assigned"]))
        result, codes, *_ = cr.judge_pipeline_stages({"stages": [{"order": 2, "workspaceId": "nope"}]}, view)
        self.assertEqual((result.status, codes), (rules.NOT_CHECKED, ["workspace_not_in_scan"]))
        self.assertIn("the workspace of stage 2 isn't in the scan of this tenant", result.not_checked[0])
        self.assertEqual(cr.judge_pipeline_stages({}, view)[1], ["stages_unknown"])

    def test_stages_without_a_scan_or_on_a_stale_workspace(self):
        stage = {"stages": [{"order": 0, "workspaceId": "00000000-0000-4000-8000-000000000102"}]}
        result, codes, *_ = cr.judge_pipeline_stages(stage, cr.view_of(None, "no saved scan to look workspaces up in"))
        self.assertEqual((result.status, codes), (rules.NOT_CHECKED, ["no_scan"]))
        stale = copy.deepcopy(SCAN)
        stale["freshness"] = {"00000000-0000-4000-8000-000000000102": {"stale": True, "scanned_at": "2026-12-01T00:00:00Z"}}
        result, codes, *_ = cr.judge_pipeline_stages(stage, cr.view_of(stale))
        self.assertEqual((result.status, codes), (rules.NOT_CHECKED, ["workspace_stale"]))

    def test_another_tenants_scan_is_never_used(self):
        other = dict(SCAN, tenant_key="000000000000")
        report = run(saved=other)
        self.assertEqual(outcome(report, cr.PIPELINE_STAGES, "Finance Release"), (rules.NOT_CHECKED, ("no_scan",)))
        self.assertIn("is of another tenant", report.capture.scan.problem)
        self.assertIn("not worked out", sr.report_lines(report)[sr.report_lines(report).index(
            next(l for l in sr.report_lines(report) if l.startswith("Data sources in the scan")))])


class Apps(unittest.TestCase):

    def test_users(self):
        view = cr.view_of(SCAN)
        app = {"id": "a", "workspaceId": "00000000-0000-4000-8000-000000000101"}
        group = {"principalType": "Group", "graphId": "g"}
        person = {"principalType": "User", "userType": "Member"}
        self.assertEqual(cr.judge_app_users(app, [group], BOOK.capture, view)[0].status, rules.PASSED)
        result, codes, *_ = cr.judge_app_users(app, [person], BOOK.capture, view)
        self.assertEqual((result.problems, codes), (("1 individual user (app users must be groups)",),
                                                    ["individual_user"]))
        self.assertEqual(cr.judge_app_users(app, [], BOOK.capture, view)[0], None)
        self.assertEqual(cr.judge_app_users(app, None, BOOK.capture, view)[1], ["users_not_read"])

    def test_workspace_not_in_the_scan(self):
        view = cr.view_of(SCAN)
        app = {"id": "a", "workspaceId": "elsewhere"}
        result, codes, *_ = cr.judge_app_users(app, [{"principalType": "Group"}], BOOK.capture, view)
        self.assertEqual((result.status, codes), (rules.NOT_CHECKED, ["workspace_not_in_scan"]))
        result, codes, *_ = cr.judge_app_users(app, [{"principalType": "User"}], BOOK.capture, view)
        self.assertEqual((result.status, codes), (rules.FAILED, ["individual_user", "workspace_not_in_scan"]))

    def test_users_read_for_some_apps_only(self):
        capture = fixture_capture(max_app_user_calls=1)
        report = run(capture)
        self.assertEqual(outcome(report, cr.APP_USERS, "Marketing App"), (rules.NOT_CHECKED, ("users_not_read",)))
        self.assertEqual(outcome(report, cr.APP_USERS), (rules.NOT_CHECKED, ("part_partial",)))


class NotChecked(unittest.TestCase):
    """Every way the capture can't be used: one tenant row per rule, not checked, never a pass (plan section 11)."""

    def rows(self, report, rule):
        return [(f.kind, f.status, f.codes) for f in report.of(rule)]

    def test_no_adapter_no_capture_old_capture(self):
        late = T0 + dt.timedelta(hours=BOOK.tenant.max_age_hours + 2)
        for label, report, code in (
                ("none", sr.evaluate(None, "none", BOOK, SOON, tr.TenantInput("none")), "no_adapter"),
                ("no capture", sr.evaluate(SCAN, "fixture", BOOK, SOON, tr.TenantInput("fixture")), "no_capture"),
                ("old", run(now=late), "capture_old")):
            for rule in cr.CAPTURE_RULES:
                if rule == cr.SECURITY_GROUPS:
                    continue
                with self.subTest(label=label, rule=rule):
                    self.assertEqual(self.rows(report, rule), [("tenant", rules.NOT_CHECKED, (code,))])

    def test_a_named_old_capture_is_judged_as_of_its_own_time(self):
        late = T0 + dt.timedelta(hours=BOOK.tenant.max_age_hours + 2)
        report = run(now=late, named=True)
        self.assertEqual(outcome(report, cr.CAPACITY_STATE, "Contoso P1"), (rules.PASSED, ()))

    def test_part_missing_or_not_requested(self):
        for part, rule_ids in (("connections", (cr.NAMES,)), ("gateways", (cr.GATEWAY_SETUP,)),
                               ("capacities", (cr.CAPACITY_STATE, cr.CAPACITY_ADMINS)),
                               ("pipelines", (cr.PIPELINE_USERS, cr.PIPELINE_STAGES)), ("apps", (cr.APP_USERS,)),
                               ("app_users", (cr.APP_USERS,))):
            report = run(fixture_capture(**{part: False, **({"app_users": False} if part == "apps" else {})}))
            for rule in rule_ids:
                with self.subTest(part=part, rule=rule):
                    self.assertEqual(self.rows(report, rule), [("tenant", rules.NOT_CHECKED, ("part_not_requested",))])

        def drop(s):
            s["parts"]["capacities"] = {"state": "missing", "reason": "403 on capacities"}
            s["data"].pop("capacities")
        report = run(changed(drop))
        self.assertEqual(self.rows(report, cr.CAPACITY_STATE), [("tenant", rules.NOT_CHECKED, ("part_missing",))])
        self.assertIn("the tenant capture's capacities part is missing: 403 on capacities",
                      report.of(cr.CAPACITY_STATE)[0].result.not_checked[0])

    def test_partial_part_judges_what_it_has_and_says_so(self):
        def partial(s):
            s["parts"]["connections"] = {"state": "partial", "pages": 1, "reason": "stopped after 1 page"}
            s["data"]["connections"] = s["data"]["connections"][:2]
        report = run(changed(partial))
        kinds = [(f.kind, f.status) for f in report.of(cr.NAMES)]
        self.assertEqual(kinds, [("connection", rules.PASSED), ("connection", rules.FAILED),
                                 ("tenant", rules.NOT_CHECKED)])
        self.assertEqual(report.of(cr.NAMES)[-1].codes, ("part_partial",))

    def test_switched_off(self):
        enabled = {**BOOK.enabled, **{r: False for r in cr.CAPTURE_RULES}}
        report = run(book=replace(BOOK, enabled=enabled))
        for rule in cr.CAPTURE_RULES:
            want = ("not_built",) if rule == cr.SECURITY_GROUPS else ("switched_off",)
            with self.subTest(rule=rule):
                self.assertEqual(self.rows(report, rule), [("tenant", rules.NOT_CHECKED, want)])
        self.assertIn("service_rules.capacities.state.enabled is false",
                      report.of(cr.CAPACITY_STATE)[0].result.not_checked[0])

    def test_unreadable_part(self):
        report = run(changed(lambda s: s["data"].update(pipelines={"not": "a list"})))
        self.assertEqual(self.rows(report, cr.PIPELINE_USERS), [("tenant", rules.NOT_CHECKED, ("part_unreadable",))])

    def test_a_check_that_raises_fails_without_its_message(self):
        def boom(*_args):
            raise ValueError("zz-planted-person@contoso.example")
        with mock.patch.object(cr, "judge_capacity_state", boom):
            report = run()
        self.assertEqual(outcome(report, cr.CAPACITY_STATE, "Contoso P1"), (rules.FAILED, ("check_error",)))
        self.assertNotIn("zz-planted", " ".join(sr.report_lines(report, where=True)))

    def test_never_passed_without_its_part(self):
        """Every rule on every broken capture: no row is passed."""
        broken = {"no capture": None}
        for part in tc.PARTS:
            def drop(s, p=part):
                s["parts"][p] = {"state": "missing", "reason": "planted failure"}
                s["data"].pop(p, None)
            broken[part] = changed(drop)
        for label, capture in broken.items():
            inp = tr.TenantInput("fixture", capture, BASELINE)
            report = sr.evaluate(SCAN, "fixture", BOOK, SOON, inp)
            for rule in cr.CAPTURE_RULES:
                if cr.PART_OF.get(rule) not in (label, None) and not (label == "apps" and rule == cr.APP_USERS) \
                        and label != "no capture":
                    continue
                with self.subTest(label=label, rule=rule):
                    self.assertTrue(report.of(rule))
                    self.assertTrue(all(f.status == rules.NOT_CHECKED for f in report.of(rule)))


class RollUp(unittest.TestCase):
    """Reserved lines are shown as not built and left out of the roll-up; every other not checked still counts."""

    def all_passing(self) -> sr.RulesReport:
        report = run()
        report.findings = [f for f in report.findings if f.rule_id in sr.RESERVED or f.status == rules.PASSED]
        return report

    def test_reserved_lines_are_left_out(self):
        report = self.all_passing()
        self.assertEqual(report.overall.status, rules.PASSED)
        self.assertEqual(report.rollup_line(), "Tenant: passed (2 reserved checks not built: not counted)")
        self.assertTrue(all(f.status == rules.NOT_CHECKED for f in report.findings if f.rule_id in sr.RESERVED))

    def test_any_other_not_checked_still_counts(self):
        report = self.all_passing()
        f = row(run(), cr.PIPELINE_STAGES, "Old Pipeline")
        report.findings.append(f)
        self.assertEqual(report.overall.status, rules.NOT_CHECKED)
        report = self.all_passing()
        report.findings.append(next(x for x in run().findings if x.rule_id == sr.HAS_ROLE
                                    and x.status == rules.NOT_CHECKED))
        self.assertEqual(report.overall.status, rules.NOT_CHECKED)

    def test_tenant_only_roll_up(self):
        report = sr.tenant_only(tr.TenantInput("fixture", CAPTURE, BASELINE, scan=cr.view_of(SCAN)), BOOK, SOON)
        self.assertEqual(report.rollup_line(), "Tenant capture rules: failed (1 reserved check not built: not counted)")

    def test_reserved_lines_listed_apart(self):
        lines = sr.report_lines(REPORT)
        start = lines.index("Not built (reserved; not counted in the roll-up) (2):")
        self.assertTrue(lines[start + 1].startswith("  service.report.visuals"))
        self.assertTrue(lines[start + 2].startswith("  service.security_groups"))
        not_checked = lines[lines.index(next(l for l in lines if l.startswith("Not checked (never"))):start]
        self.assertFalse([l for l in not_checked if "reserved" in l])


class AppCopies(unittest.TestCase):
    """An app's copy of a report is not judged separately when its original is in the scan."""

    def sales(self, saved: dict) -> dict:
        return next(w for w in saved["result"]["workspaces"] if w["name"] == "Sales Analytics")

    def test_the_fixture_copy_is_counted_not_judged(self):
        self.assertEqual(REPORT.app_copies, 1)
        items = {f.item for f in REPORT.findings if f.rule_id in sr.REPORT_RULES}
        self.assertNotIn("[App] Sales Overview", items)
        self.assertIn("Sales Overview", items)
        self.assertIn("App copies of reports not judged separately (an app's [App] copy of a report in the scan; the "
                      "original is judged): 1", sr.report_lines(REPORT))
        separation = next(f for f in REPORT.of(sr.SEPARATION) if f.workspace == "Sales Analytics")
        self.assertEqual(separation.notes, ("2 reports in the same workspace as their semantic models",))

    @staticmethod
    def match(*reports) -> tuple[dict, set]:
        """({the copy's position: (its original's, by name or by link)}, the unclear ones)."""
        copies, unclear = sr.app_copies({"reports": list(reports)})
        return {i: (c.original, "name" if c.by_name else "link") for i, c in copies.items()}, unclear

    def test_by_microsofts_link_in_either_spelling(self):
        original = {"id": "R1", "name": "Sales"}
        for field in ("originalReportId", "originalReportObjectId"):
            with self.subTest(field):
                self.assertEqual(self.match(original, {"id": "R2", "appId": "A", field: "r1"}), ({1: (0, "link")}, set()))
                self.assertEqual(self.match(original, {"id": "R2", field: "R1"}), ({1: (0, "link")}, set()))
                self.assertEqual(self.match({"id": "R2", "appId": "A", field: "R9"}), ({}, set()))        # not here
                self.assertEqual(self.match({"id": "R1", "appId": "A", field: "R1"}), ({}, set()))        # itself
        self.assertEqual(self.match(original, {"id": "R3"}, {"id": "R2", "originalReportId": "R1", "originalReportObjectId": "R3"}),
                         ({}, {2}), "two links that disagree")

    def test_two_reports_that_name_each_other_are_both_judged(self):
        self.assertEqual(self.match({"id": "R1", "originalReportId": "R2"}, {"id": "R2", "originalReportId": "R1"}), ({}, {0, 1}))
        self.assertEqual(self.match({"id": "R1"}, {"id": "R2", "originalReportId": "R1"}, {"id": "R3", "originalReportId": "R2"}),
                         ({1: (0, "link")}, {2}))

    def test_by_name_only_when_there_is_no_link(self):
        def original(**more):
            return {"id": "R1", "name": "Sales", "datasetId": "M", **more}

        def app(**more):
            return {"id": "R2", "name": "[App] Sales", "datasetId": "m", "appId": "A", **more}
        matched = ({1: (0, "name")}, set())
        self.assertEqual(self.match(original(), app()), matched)
        self.assertEqual(self.match(original(appId="a"), app()), matched, "the same app")
        for why, first, second in (("no appId", original(), app(appId=None)), ("another app", original(appId="B"), app()),
                                   ("another model", original(datasetId="N"), app()), ("no model", original(datasetId=None), app(datasetId=None)),
                                   ("another name", original(name="sales"), app()), ("no prefix", original(), app(name="Sales")),
                                   ("no space", original(), app(name="[App]Sales")),
                                   ("a link to a report that isn't here", original(), app(originalReportId="R9"))):
            with self.subTest(why):
                self.assertEqual(self.match(first, second), ({}, set()))
        self.assertEqual(self.match(original(), app(), original(id="R3")), ({}, {1}), "two fit, so nothing is matched")

    def without_link(self, second_original: bool = False) -> dict:
        saved = copy.deepcopy(SCAN)
        reports = self.sales(saved)["reports"]
        app = next(r for r in reports if r["name"] == "[App] Sales Overview")
        del app["originalReportObjectId"]
        if second_original:
            reports.append({**next(r for r in reports if r["name"] == "Sales Overview"), "id": "00000000-0000-4000-8000-000000000399"})
        return saved

    def test_the_made_up_scan_without_the_link_is_matched_by_name_and_says_so(self):
        report = run(saved=self.without_link())
        self.assertEqual((report.app_copies, report.copies_by_name, report.copies_unclear), (1, 1, 0))
        self.assertEqual([(f.rule_id, f.item, f.status) for f in report.findings], [(f.rule_id, f.item, f.status) for f in REPORT.findings])
        self.assertIn("original is judged): 1, of which 1 matched by name (Microsoft gave no link to the original)",
                      " ".join(sr.report_lines(report)))
        self.assertNotIn("matched by name", " ".join(sr.report_lines(REPORT)))

    def test_the_made_up_scan_with_two_that_fit_matches_nothing_and_says_so(self):
        report = run(saved=self.without_link(second_original=True))
        self.assertEqual((report.app_copies, report.copies_by_name, report.copies_unclear), (0, 0, 1))
        self.assertIn("[App] Sales Overview", {f.item for f in report.of(sr.LABEL)}, "it is judged itself")
        self.assertIn("App reports whose original can't be told, judged themselves: 1", " ".join(sr.report_lines(report)))

    def test_a_copy_whose_original_isnt_in_the_scan_is_judged(self):
        def lose_original(s):
            w = self.sales(s)
            w["reports"] = [r for r in w["reports"] if r["name"] != "Sales Overview"]
        saved = copy.deepcopy(SCAN)
        lose_original(saved)
        report = run(saved=saved)
        self.assertEqual(report.app_copies, 0)
        self.assertIn("[App] Sales Overview", {f.item for f in report.of(sr.LABEL)})


class People(unittest.TestCase):
    """People found: one person written as a graph ID, a sign-in name or an address in several places counts once."""

    def test_the_trial_tenant_shape(self):
        data = {"capacities": [{"admins": []}],
                "apps": [{"id": "a1", "publishedBy": "Owner Person"}],
                "pipelines": [{"users": [{"identifier": "owner@contoso.example", "principalType": "User"}]}],
                "app_users": {"a1": [{"displayName": "Owner Person", "emailAddress": "owner@contoso.example",
                                      "identifier": "owner@contoso.example", "graphId": "g-1",
                                      "principalType": "User"}]}}
        self.assertEqual(tc.people_and_groups(data), (2, 0))      # the publisher is a display name: not matched
        data["apps"][0]["publishedBy"] = "OWNER@contoso.example"
        self.assertEqual(tc.people_and_groups(data), (1, 0))
        data["capacities"][0]["admins"] = ["g-1"]
        self.assertEqual(tc.people_and_groups(data), (1, 0))

    def test_display_names_are_never_matched(self):
        data = {"app_users": {"a": [{"displayName": "Sam", "graphId": "1", "principalType": "User"},
                                    {"displayName": "Sam", "graphId": "2", "principalType": "User"}]}}
        self.assertEqual(tc.people_and_groups(data), (2, 0))

    def test_chains_join(self):
        data = {"pipelines": [{"users": [{"identifier": "x@contoso.example", "principalType": "User"}]}],
                "capacities": [{"admins": ["g-9"]}],
                "app_users": {"a": [{"identifier": "x@contoso.example", "graphId": "g-9", "principalType": "User"}]}}
        self.assertEqual(tc.people_and_groups(data), (1, 0))

    def test_groups(self):
        data = {"tenant_settings": [{"enabledSecurityGroups": [{"graphId": "G", "name": "Team"}]}],
                "app_users": {"a": [{"graphId": "g", "identifier": "g", "principalType": "Group"}]},
                "pipelines": [{"users": [{"identifier": "other", "principalType": "Group"}]}]}
        self.assertEqual(tc.people_and_groups(data), (0, 2))

    def test_fixture_counts_unchanged(self):
        self.assertEqual((CAPTURE["counts"]["people"], CAPTURE["counts"]["groups"]), (7, 7))

    def test_show_works_it_out_again_from_the_data(self):
        saved = copy.deepcopy(CAPTURE)
        saved["counts"]["people"] = 99
        self.assertTrue(any(l.startswith("People found: 7 ") for l in tc.summary_lines(saved)))


class Settings(ScanProject):

    def problems(self, dotted: str, value) -> list[str]:
        support.settings_edit.set_value(self.project.settings, dotted, value)
        return settings_problems(self.project.settings, self.project)

    def test_demo_and_template(self):
        self.assertEqual(settings_problems(Project(ROOT).settings, Project(ROOT)), [])
        template = sr.capture_rules.book_from(load_setting(Project(ROOT), "service_rules"))
        self.assertEqual(template.name_patterns[0], ("production", ("PROD - *",)))
        text = (ROOT / "governance" / "templates" / "organization.yml").read_text(encoding="utf-8")
        self.assertIn("      patterns: {}", text)
        self.assertIn("  security_groups:", text)

    def test_refused(self):
        original = self.project.settings.read_bytes()
        s = "service_rules."
        for dotted, value, words in (
                (s + "security_groups.enabled", True, "isn't built yet"),
                (s + "connections.names.patterns", ["PROD - *"], "must be a map"),
                (s + "connections.names.patterns", {"production": []}, "non-empty list"),
                (s + "connections.names.patterns", {"production": ["*"]}, "only * and ?"),
                (s + "connections.names.no_pattern", "pass", "must be one of"),
                (s + "capacities.admins.min_admins", 0, "1 to 20"),
                (s + "gateways.setup.min_members", 12, "1 to 11"),
                (s + "pipelines.users.users_must_be_groups", "yes", "true or false"),
                (s + "apps.users.enabled", None, "true or false")):
            with self.subTest(dotted=dotted, value=value):
                self.project.settings.write_bytes(original)
                found = self.problems(dotted, value)
                self.assertTrue(any(words in p for p in found), found)

    def test_allowed(self):
        original = self.project.settings.read_bytes()
        for dotted, value in (("service_rules.connections.names.patterns", {}),
                              ("service_rules.connections.names.no_pattern", "note"),
                              ("service_rules.gateways.setup.allow_personal", True)):
            with self.subTest(dotted=dotted):
                self.project.settings.write_bytes(original)
                self.assertEqual(self.problems(dotted, value), [])


def trial_capture(project: Project, started: dt.datetime, workspace_id: str) -> str:
    """A made-up capture saved as if from the real adapter, in the shape of the owner's test d capture (counts only:
    1 capacity whose admins list is empty, 1 pipeline with 1 individual user and 1 of 3 stages assigned, 1 app with
    1 individual user, 1 shared Web connection named PROD - Public Data, no gateways)."""
    record = copy.deepcopy(CAPTURE)
    person = {"displayName": "Owner Person", "emailAddress": "owner@contoso.example",
              "identifier": "owner@contoso.example", "graphId": "00000000-0000-4000-8000-0000000000aa",
              "principalType": "User", "appUserAccessRight": "ReadReshareExplore", "userType": "Member"}
    record["data"] = {
        "tenant_settings": record["data"]["tenant_settings"],
        "connections": [{"id": "c-1", "displayName": "PROD - Public Data", "connectivityType": "ShareableCloud",
                         "connectionDetails": {"type": "Web", "path": "https://www.fec.gov/"}}],
        "gateways": [],
        "capacities": [{"id": "cap-1", "displayName": "Trial capacity", "admins": [], "state": "Active", "sku": "FT1"}],
        "pipelines": [{"id": "p-1", "displayName": "Test Pipeline",
                       "users": [{"identifier": "owner@contoso.example", "principalType": "User",
                                  "accessRight": "Admin"}],
                       "stages": [{"order": 0, "workspaceId": workspace_id, "workspaceName": "Finance Sandbox"},
                                  {"order": 1}, {"order": 2}]}],
        "apps": [{"id": "app-1", "name": "Sales Demo", "publishedBy": "Owner Person",
                  "workspaceId": "00000000-0000-4000-8000-000000000101"}],
        "app_users": {"app-1": [person]},
    }
    record["counts"] = tc.counts(record["data"], PATTERNS)
    record.update(adapter=tr.REAL, stand_in=False, tenant_key=REAL_KEY, started_at=scan.iso(started),
                  server_started_at=scan.iso(started))
    record.pop("run_id", None)
    tc.save(project, record)
    return record["run_id"]


def trial_scan(project: Project, started: dt.datetime, tenant_key: str = REAL_KEY) -> str:
    record = copy.deepcopy(SCAN)
    record.update(adapter=tr.REAL, stand_in=False, tenant_key=tenant_key, started_at=scan.iso(started),
                  server_started_at=scan.iso(started))
    record.pop("run_id", None)
    scan_store.save(project, record)
    return record["run_id"]


class Replay(ScanProject):
    """--rules --tenant-run on a real-adapter capture: tenant-only, workspaces looked up in the same tenant's scan."""

    def setUp(self):
        super().setUp()
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.dict(os.environ, {ROOT_VARIABLE: str(self.project.root),
                                                         "COUNTERSIGN_OFFLINE": "1"}))
        self.addCleanup(stack.close)

    def run_main(self, *args: str) -> tuple[int, str, str]:
        import scan_service
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = scan_service.main(list(args), clock=scan.SimulatedClock())
        return code, out.getvalue(), err.getvalue()

    def test_the_trial_tenant_shape(self):
        ws = "00000000-0000-4000-8000-000000000102"
        run_id = trial_capture(self.project, T0, ws)
        scan_run = trial_scan(self.project, T0 + dt.timedelta(seconds=5))
        trial_scan(self.project, T0 + dt.timedelta(seconds=2), tenant_key="ffffffffffff")   # another tenant: never used
        code, out, err = self.run_main("--rules", "--tenant-run", run_id[-6:])
        self.assertEqual(code, 0, err)
        for line in ("service.capacity.state (R-083): capacities: 1 passed",
                     "service.capacity.admins (R-083): capacities: 1 not checked",
                     "service.pipeline.users (R-083): pipelines: 1 failed",
                     "service.pipeline.stages (R-083): pipelines: 1 passed",
                     "service.app.users (R-083): apps: 1 failed",
                     "service.gateway.setup (R-083): tenant: 1 not checked",
                     "service.connections.names (R-079): connections: 1 not checked; only connections shared with the "
                     "scanner are seen; how many others exist is unknown",
                     "service.security_groups (R-083): not built (reserved: always not checked, and not counted in the "
                     "roll-up)",
                     f"Workspaces looked up in scan {scan_run} (same tenant, taken 2026-12-14T10:00:05Z; IDs, names "
                     "and data sources only)",
                     "Tenant capture rules: failed (1 reserved check not built: not counted)",
                     "  service.capacity.admins  (capacities) / Trial capacity: not checked: Microsoft listed no "
                     "admins for this capacity (trial capacities may not report them)",
                     "  service.pipeline.stages  (pipelines) / Test Pipeline: 2 stages with no workspace assigned"):
            with self.subTest(line=line[:50]):
                self.assertIn(line, out.splitlines())
        for leak in ("owner@contoso.example", "Owner Person", "00000000-0000-4000-8000-0000000000aa", "fec.gov/"):
            self.assertNotIn(leak, out)
        self.assertNotIn("service.rls.", out)
        self.assertNotIn("Service rules on run", out)

    def test_no_scan_of_this_tenant_near_the_capture(self):
        run_id = trial_capture(self.project, T0, "00000000-0000-4000-8000-000000000102")
        trial_scan(self.project, T0 + dt.timedelta(hours=BOOK.full_scan_every_hours + 1))
        code, out, _ = self.run_main("--rules", "--tenant-run", run_id[-6:])
        self.assertEqual(code, 0)
        self.assertIn("service.pipeline.stages (R-083): pipelines: 1 not checked", out)
        self.assertIn("Workspaces looked up in: no scan (no saved scan of this tenant within 24 hours of the capture",
                      out)

    def test_show_counts_people_once(self):
        run_id = trial_capture(self.project, T0, "x")
        code, out, _ = self.run_main("--tenant", "--show", run_id)
        self.assertEqual(code, 0)
        self.assertIn("People found: 2 (classified restricted;", out)     # the publisher is only a display name


class StatusScreen(ScanProject):

    def test_tenant_capture_line(self):
        from countersign_core import status
        section = status._tenant_capture(self.project)
        self.assertEqual(section.headline, "Tenant capture: none saved yet for adapter fixture. Run python "
                                           "scripts/scan_service.py --tenant")
        trial_capture(self.project, T0, "x")
        support.settings_edit.set_value(self.project.settings, "adapters.service_scanner", "powerbi_admin_api")
        section = status._tenant_capture(self.project)
        self.assertTrue(section.headline.startswith("Tenant capture: "))
        self.assertTrue(section.headline.endswith("complete, real tenant (read only)"))
        self.assertIn("capacities 1", section.counts_line)
        self.assertEqual(section.people_line, "People found: 2, groups found: 5; classified restricted, never named "
                                              "and never sent to AI")
        support.settings_edit.set_value(self.project.settings, "adapters.service_scanner", "none")
        self.assertIn("none (adapters.service_scanner is none)", status._tenant_capture(self.project).headline)


if __name__ == "__main__":
    unittest.main()
