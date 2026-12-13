"""The Service rule runner and its rules (Connectors C3: R-075 to R-078; C4a: R-079 to R-082). All offline: the fixture tenant,
copies of it changed in memory, and a stubbed clock. No real scan is ever read."""

from __future__ import annotations

import contextlib
import copy
import datetime as dt
import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from tests import support  # noqa: F401  (puts scripts/ on the path)
from tests.support import ROOT, ScanProject

from countersign_core import rules
from countersign_core import scan_store
from countersign_core import service_rules as sr
from countersign_core import service_scan as scan
from countersign_core import tenant_capture as tc
from countersign_core import tenant_rules as tr
from countersign_core.project import ROOT_VARIABLE, Project
from countersign_core.settings import SettingsError, load_setting, settings_problems

ALL_ON = {o: True for o in scan.OPTIONS}
FILTERS_ON = {f: True for f in scan.WORKSPACE_FILTERS}
T0 = dt.datetime(2026, 12, 14, 10, 0, 0, tzinfo=dt.timezone.utc)
SOON = T0 + dt.timedelta(hours=1)
HAS, MEM, FIL, BYP = sr.HAS_ROLE, sr.MEMBERS, sr.FILTERS, sr.BYPASS
BOOK = sr.load_rulebook(Project(ROOT))


def fixture_scan(**options) -> dict:
    chosen = {o: options.get(o, True) for o in scan.OPTIONS}
    filters = {f: options.get(f, True) for f in scan.WORKSPACE_FILTERS}
    saved = scan.run_scan(scan.FixtureScanner(ROOT / scan.FIXTURE_DIR, now=lambda: T0), chosen, filters)
    saved["run_id"] = "20261214T100000Z-fixture-abc123"
    return saved


FIXTURE = fixture_scan()


def fixture_capture() -> dict:
    """The fixture tenant capture (C4b), taken at T0."""
    saved = tc.run_capture(tc.FixtureTenant(ROOT / tc.FIXTURE_TENANT_DIR), {p: True for p in tc.PARTS}, max_pages=50,
                           max_app_user_calls=100, patterns=scan.identity_patterns(), started=T0)
    saved["run_id"], saved["server_started_at"] = "20261214T100000Z-fixture-def456", "2026-12-14T10:00:00Z"
    return saved


CAPTURE = fixture_capture()
BASELINE = tr.read_baseline(ROOT / tr.FIXTURE_BASELINE)


def tenant_input(adapter: str = "fixture") -> tr.TenantInput:
    return tr.TenantInput(adapter, CAPTURE, BASELINE) if adapter != "none" else tr.TenantInput("none")


def book(**changes) -> sr.Rulebook:
    from dataclasses import replace
    return replace(BOOK, **changes)


def model(saved: dict, name: str) -> dict:
    return next(d for w in saved["result"]["workspaces"] for d in w.get("datasets", []) if d["name"] == name)


def workspace(saved: dict, name: str) -> dict:
    return next(w for w in saved["result"]["workspaces"] if w["name"] == name)


def find(report: sr.RulesReport, rule: str, model_name: str, role: str | None = None) -> sr.Finding:
    return next(f for f in report.findings if f.rule_id == rule and f.model == model_name and f.role == role)


def evaluate(saved: dict | None = None, adapter: str = "fixture", now: dt.datetime = SOON, **changes) -> sr.RulesReport:
    return sr.evaluate(FIXTURE if saved is None else saved, adapter, book(**changes) if changes else BOOK, now,
                       tenant_input(adapter))


def scan_findings(report: sr.RulesReport) -> list[sr.Finding]:
    return [f for f in report.findings if f.rule_id not in sr.TENANT_RULES]


def edited(change) -> dict:
    saved = copy.deepcopy(FIXTURE)
    change(saved)
    return saved


class ExpectedTable(unittest.TestCase):
    """Every row of the plan's expected-results table (section 2), from expected_rules.json."""

    def test_fixture_matches_expected_rules_json(self):
        expected = sr.load_expected(ROOT)
        self.assertEqual(sr.differences(evaluate(), expected), [])
        self.assertEqual(len(expected["rows"]), 106)            # C4b: 13 tenant settings rows, then 17 capture rows
        c3 = [r for r in expected["rows"] if r["rule"] in sr.RLS_RULES]
        self.assertEqual(len(c3), 21)              # C3's 20 rows, plus R-078 on Finance - Reports (no models)

    def test_r075_rows(self):
        r = evaluate()
        self.assertEqual(find(r, HAS, "Finance Model").status, rules.PASSED)
        self.assertEqual(find(r, HAS, "Sales Model").status, rules.PASSED)
        self.assertEqual(find(r, HAS, "Budget Model").status, rules.PASSED)
        f = find(r, HAS, "Campaign Spend Upload")
        self.assertEqual((f.status, f.result.problems), (rules.FAILED, ("no RLS role (level confidential)",)))
        f = find(r, HAS, "Marketing Model")
        self.assertEqual(f.status, rules.NOT_CHECKED)
        self.assertEqual(f.result.not_checked, ("Microsoft couldn't read this model's schema (schemaRetrievalError)",))

    def test_r076_rows(self):
        r = evaluate()
        f = find(r, MEM, "Finance Model", "Region Managers")
        self.assertEqual(f.result.problems, ("1 individual member (members must be groups)",))
        self.assertEqual(find(r, MEM, "Finance Model", "Empty Role").result.problems, ("no members",))
        self.assertEqual(find(r, MEM, "Sales Model", "All Sales").status, rules.PASSED)
        self.assertEqual(find(r, MEM, "Budget Model", "Cost Centre").status, rules.PASSED)
        self.assertEqual(find(r, MEM, "Marketing Model").status, rules.NOT_CHECKED)
        self.assertEqual(find(r, MEM, "Campaign Spend Upload").status, sr.NOTHING)

    def test_personal_and_deleted_workspaces_are_left_out_by_default(self):
        names = {f.workspace for f in evaluate().findings}
        self.assertEqual(names, {"Sales Analytics", "Finance", "Marketing Sandbox", "Finance - Reports",
                                 sr.DATA_SOURCES, sr.TENANT, "(connections)", "(gateways)", "(capacities)",
                                 "(pipelines)", "(apps)"})

    def test_tenant_lines(self):
        r = evaluate()
        self.assertEqual(sr.rule_line(r, HAS), "service.rls.has_role (R-075): models: 3 passed, 1 failed, 1 not checked")
        self.assertEqual(sr.rule_line(r, MEM), "service.rls.members_are_groups (R-076): roles: 2 passed, 2 failed; "
                                               "models: 1 not checked, 1 nothing to check")
        self.assertEqual(sr.rule_line(r, FIL), "service.rls.filters (R-077): roles: 2 passed, 2 failed; "
                                               "models: 1 not checked, 1 nothing to check")
        self.assertEqual(sr.rule_line(r, BYP), "service.rls.bypass (R-078): workspaces: 2 failed, 1 not checked, "
                                               "1 nothing to check")
        self.assertEqual(sr.rule_line(r, sr.ENVIRONMENT), "service.connections.environment (R-079): data sources: "
                                                          "3 passed, 2 failed")
        self.assertEqual(sr.rule_line(r, sr.PRODUCTION_ONLY), "service.connections.production_only (R-080): models: "
                                                              "1 passed, 3 failed, 1 nothing to check")
        self.assertEqual(r.overall.status, rules.FAILED)
        self.assertEqual(r.access_as_of, "2026-12-14T10:00:00Z")

    def test_differences_name_a_changed_row(self):
        expected = sr.load_expected(ROOT)
        expected["rows"][0]["status"] = "failed"
        found = sr.differences(evaluate(), expected)
        self.assertEqual(len(found), 1)
        self.assertIn("Sales Analytics / Finance Model: got passed [], expected failed []", found[0])
        expected["rows"].pop()
        self.assertTrue(any("(missing)" in line for line in sr.differences(evaluate(), expected)))

    def test_same_results_twice_in_a_row(self):
        first, second = evaluate(), evaluate()
        self.assertEqual(sr.expected_rows(first), sr.expected_rows(second))
        self.assertEqual(sr.report_lines(first, where=True), sr.report_lines(second, where=True))


class NotChecked(unittest.TestCase):
    """Every way a rule can't run (plan section 8): the exact reason, and never passed."""

    def assert_none_passed(self, report: sr.RulesReport, rule: str | None = None) -> None:
        for f in report.findings:
            if rule is None or f.rule_id == rule:
                self.assertNotEqual(f.status, rules.PASSED, f.subject)

    def test_adapter_none(self):
        r = evaluate(adapter="none")
        self.assertEqual(scan_findings(r), [])
        self.assertEqual(r.overall.not_checked,
                         ("no Power BI Service scan is configured (adapters.service_scanner is none)",
                          "no Service scanner configured (adapters.service_scanner is none)"))
        self.assertIn("not checked: no Power BI Service scan is configured", sr.rule_line(r, HAS))

    def test_no_scan(self):
        r = sr.evaluate(None, "fixture", BOOK, SOON)
        self.assertEqual(r.overall.status, rules.NOT_CHECKED)
        self.assertIn("no saved Power BI Service scan yet", r.overall.not_checked[0])

    def test_incomplete_scan_blocks_the_whole_tenant(self):
        def fail_batch(s):
            s["complete"], s["missing_workspaces"] = False, 2
        r = evaluate(edited(fail_batch))
        self.assertEqual(scan_findings(r), [])
        self.assertIn("is incomplete: some workspaces weren't scanned", r.overall.not_checked[0])

    def test_unknown_top_level_part_blocks_the_whole_tenant_even_with_stale_workspaces(self):
        def change(s):
            s["complete"] = False
            s["freshness"][workspace(s, "Finance")["id"]].update(stale=True, reason="throttled")
            s["result"]["somethingNew"] = []
        self.assertEqual(scan_findings(evaluate(edited(change))), [])

    def test_artifact_users_off(self):
        r = evaluate(fixture_scan(artifact_users=False))
        self.assert_none_passed(r, MEM)
        f = find(r, MEM, "Finance Model")
        self.assertEqual(f.codes, ("part_missing_artifact_users",))
        self.assertIn("the Service scan's artifact_users part is missing: not requested", f.result.not_checked[0])
        self.assertEqual(find(r, HAS, "Finance Model").status, rules.PASSED)      # R-075 doesn't need users

    def test_dataset_schema_off(self):
        r = evaluate(fixture_scan(dataset_schema=False))
        rls = [f for f in r.findings if f.rule_id in sr.RLS_RULES]
        for f in rls:
            self.assertNotEqual(f.status, rules.PASSED, f.subject)
        self.assertTrue(all("part_missing_dataset_schema" in f.codes for f in rls))
        # R-079 and R-080 don't need the schema: data sources and lineage are separate parts.
        self.assertEqual(find(r, sr.PRODUCTION_ONLY, "Finance Model").status, rules.PASSED)

    def test_model_without_tables(self):
        r = evaluate(edited(lambda s: model(s, "Sales Model").pop("tables")))
        self.assertEqual(find(r, HAS, "Sales Model").codes, ("no_tables",))
        self.assertEqual(find(r, MEM, "Sales Model").status, rules.NOT_CHECKED)
        self.assertEqual(find(r, HAS, "Finance Model").status, rules.PASSED)      # one model doesn't block the rest

    def test_schema_may_not_be_up_to_date(self):
        r = evaluate(edited(lambda s: model(s, "Sales Model").update(schemaMayNotBeUpToDate=True)))
        f = find(r, HAS, "Sales Model")
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("schema_outdated",)))

    def test_workspace_without_users_list(self):
        r = evaluate(edited(lambda s: workspace(s, "Finance").pop("users")))
        f = find(r, MEM, "Budget Model")
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("no_users_list",)))
        self.assertEqual(find(r, MEM, "Sales Model", "All Sales").status, rules.PASSED)

    def test_access_age_edge(self):
        just_in = evaluate(now=T0 + dt.timedelta(hours=23, minutes=59))
        self.assertEqual(find(just_in, MEM, "Sales Model", "All Sales").status, rules.PASSED)
        too_old = evaluate(now=T0 + dt.timedelta(hours=24))
        f = find(too_old, MEM, "Sales Model")
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("old_access",)))
        self.assertEqual(f.result.not_checked, ("access as of 2026-12-14T10:00:00Z, older than "
                                                "service_scan.full_scan_every_hours (24): run a full scan",))
        self.assert_none_passed(too_old, MEM)
        self.assertEqual(find(too_old, HAS, "Sales Model").status, rules.PASSED)   # schema isn't access data

    def test_access_age_follows_the_setting(self):
        r = evaluate(now=T0 + dt.timedelta(hours=2), full_scan_every_hours=1)
        self.assert_none_passed(r, MEM)

    def test_scan_with_no_time_has_no_access_data(self):
        def change(s):
            for key in ("full_scan_started_at", "server_started_at", "started_at"):
                s.pop(key, None)
        f = find(evaluate(edited(change)), MEM, "Sales Model")
        self.assertEqual(f.codes, ("old_access",))

    def test_changed_snapshot_with_a_stale_workspace(self):
        def change(s):
            s["kind"], s["complete"] = "changed", False
            s["parts"]["workspaces"] = {"status": scan.PARTIAL, "reason": "1 workspace stale (an older copy is kept)"}
            s["freshness"][workspace(s, "Finance")["id"]].update(stale=True, reason="throttled",
                                                                 scanned_at="2026-12-13T09:00:00Z")
        r = evaluate(edited(change))
        for rule in (HAS, MEM):
            f = find(r, rule, "Budget Model")
            self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("stale",)))
            self.assertEqual(f.result.not_checked, ("stale since 2026-12-13T09:00:00Z: the rescan failed (throttled); "
                                                    "an older copy is kept",))
        self.assertEqual(find(r, HAS, "Finance Model").status, rules.PASSED)       # the rest still runs
        self.assertEqual(find(r, MEM, "Finance Model", "Empty Role").status, rules.FAILED)
        self.assertEqual(r.overall.status, rules.FAILED)

    def test_switched_off(self):
        r = evaluate(enabled={rule: False for rule in sr.RULE_ORDER})
        self.assertTrue(r.findings)
        for f in r.findings:
            want = ("not_built",) if f.rule_id in sr.RESERVED else ("switched_off",)   # reserved: always not built
            self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, want))
        self.assertIn("switched off in the rulebook (service_rules.rls.has_role.enabled is false)",
                      find(r, HAS, "Sales Model").result.not_checked)

    def test_a_check_that_raises_fails_without_its_message(self):
        def boom(_subject):
            raise ValueError("zz-planted-person@contoso.example")
        broken = rules.Rule(HAS, sr.RULES[HAS].needs, boom)
        with mock.patch.dict(sr.RULES, {HAS: broken}):
            r = evaluate()
        f = find(r, HAS, "Sales Model")
        self.assertEqual((f.status, f.codes), (rules.FAILED, ("check_error",)))
        self.assertNotIn("zz-planted", " ".join(sr.report_lines(r, where=True)))


class PrintedReasons(unittest.TestCase):
    """A failed result can also carry reasons something wasn't checked (rules.combine): --rules prints those in the
    "Not checked" list, as the Status screen does, and never drops them."""

    def test_a_failed_result_keeps_its_not_checked_reasons(self):
        mixed = rules.combine([rules.failed("1 individual user (app users must be groups)"),
                               rules.not_checked("its workspace is stale in the scan")])
        self.assertEqual(mixed.status, rules.FAILED)
        report = sr.RulesReport(adapter="fixture", findings=[
            sr.Finding(sr.APP_USERS, "app", "(apps)", None, None, mixed, item="Sales App"),
            sr.Finding(sr.CAPACITY_ADMINS, "capacity", "(capacities)", None, None,
                       rules.not_checked("Microsoft listed no admins"), item="Trial")])
        lines = sr.report_lines(report)
        failed = lines[lines.index("Failed (1):") + 1]
        self.assertEqual(failed, "  service.app.users  (apps) / Sales App: 1 individual user (app users must be groups)")
        start = lines.index("Not checked (never counts as passed) (2):")
        self.assertEqual(lines[start + 1:start + 3],
                         ["  service.app.users  (apps) / Sales App: not checked: its workspace is stale in the scan",
                          "  service.capacity.admins  (capacities) / Trial: not checked: Microsoft listed no admins"])
        self.assertEqual(lines[start - 1], "")


class Roles(unittest.TestCase):
    """The roles list: listed, missing, empty, or untrustworthy (plan section 1d)."""

    def roles_case(self, roles, flag) -> sr.RulesReport:
        def change(s):
            m = model(s, "Sales Model")
            m.pop("roles")
            if roles is not None:
                m["roles"] = roles
            if flag is None:
                m.pop("isEffectiveIdentityRolesRequired")
            else:
                m["isEffectiveIdentityRolesRequired"] = flag
        return evaluate(edited(change))

    def test_missing_or_empty_with_flag_false_fails(self):
        for roles in (None, []):
            r = self.roles_case(roles, False)
            self.assertEqual(find(r, HAS, "Sales Model").codes, ("no_role",))
            self.assertEqual(find(r, MEM, "Sales Model").status, sr.NOTHING)

    def test_missing_or_empty_with_flag_true_is_not_checked(self):
        for roles in (None, []):
            r = self.roles_case(roles, True)
            f = find(r, HAS, "Sales Model")
            self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("roles_unreported",)))
            self.assertEqual(f.result.not_checked, ("Power BI says this model has RLS roles, but the scan listed none",))
            self.assertEqual(find(r, MEM, "Sales Model").codes, ("roles_unreported",))
            self.assertEqual(r.roles_unreported, 1)

    def test_missing_or_empty_with_no_flag_is_not_checked(self):
        for roles in (None, []):
            f = find(self.roles_case(roles, None), HAS, "Sales Model")
            self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("rls_flag_missing",)))

    def test_roles_in_a_form_not_read(self):
        f = find(self.roles_case({"name": "x"}, True), HAS, "Sales Model")
        self.assertEqual(f.codes, ("roles_unreadable",))

    def test_listed_roles_pass_whatever_the_flag(self):
        self.assertEqual(find(self.roles_case([{"name": "R", "members": []}], False), HAS, "Sales Model").status,
                         rules.PASSED)


class Levels(unittest.TestCase):
    def test_label_mapped_below_the_needed_levels_passes_with_a_note(self):
        r = evaluate(labels={"00000000-0000-4000-8000-000000000801": "public"})
        f = find(r, HAS, "Finance Model")
        self.assertEqual((f.status, f.note_codes), (rules.PASSED, ("not_required",)))
        self.assertEqual(f.notes, ("no role needed at level public",))

    def test_label_not_in_the_map_counts_as_unclassified(self):
        r = evaluate(labels={})
        f = find(r, HAS, "Finance Model")
        self.assertEqual((f.status, f.note_codes), (rules.PASSED, ("unknown_label",)))
        self.assertIn("counts as confidential", f.notes[0])
        r = evaluate(edited(lambda s: model(s, "Finance Model").update(roles=[], isEffectiveIdentityRolesRequired=False)),
                     labels={})
        self.assertEqual(find(r, HAS, "Finance Model").result.problems, ("no RLS role (level confidential)",))

    def test_label_ids_match_ignoring_case(self):
        upper = edited(lambda s: model(s, "Finance Model")["sensitivityLabel"].update(
            labelId="00000000-0000-4000-8000-000000000801".upper()))
        self.assertEqual(find(evaluate(upper, labels={"00000000-0000-4000-8000-000000000801": "public"}),
                              HAS, "Finance Model").note_codes, ("not_required",))

    def test_unlabelled_follows_unclassified_as(self):
        r = evaluate(unclassified_as="restricted")
        self.assertEqual(find(r, HAS, "Campaign Spend Upload").result.problems, ("no RLS role (level restricted)",))

    def test_organization_can_add_internal(self):
        no_roles = edited(lambda s: model(s, "Finance Model").update(roles=[], isEffectiveIdentityRolesRequired=False))
        mapped = {"00000000-0000-4000-8000-000000000801": "internal"}
        self.assertEqual(find(evaluate(no_roles, labels=mapped), HAS, "Finance Model").status, rules.PASSED)
        self.assertEqual(find(evaluate(no_roles, labels=mapped, levels_needing_role=("internal", "confidential",
                                                                                     "restricted")),
                              HAS, "Finance Model").status, rules.FAILED)


class Members(unittest.TestCase):
    def members_case(self, members, **changes) -> sr.Finding:
        def change(s):
            role = model(s, "Sales Model")["roles"][0]
            if members is None:
                role.pop("members")
            else:
                role["members"] = members
        return find(evaluate(edited(change), **changes), MEM, "Sales Model", "All Sales")

    def test_no_members_key_is_empty(self):
        self.assertEqual(self.members_case(None).codes, ("no_members",))

    def test_service_principal_and_app(self):
        for kind in ("App", "ServicePrincipal"):
            f = self.members_case([{"memberId": "a1", "memberType": kind}])
            self.assertEqual(f.result.problems, ("1 app or service principal member (members must be groups)",))

    def test_unknown_missing_or_blank_type_fails_closed(self):
        for member in ({"memberId": "a1", "memberType": "Robot"}, {"memberId": "a1"}, {"memberId": "a1", "memberType": " "},
                       "not a member"):
            f = self.members_case([member])
            self.assertEqual((f.status, f.codes), (rules.FAILED, ("unknown_member_type",)), member)

    def test_type_compared_ignoring_case(self):
        self.assertEqual(self.members_case([{"memberId": "g1", "memberType": "GROUP"}]).status, rules.PASSED)
        self.assertEqual(self.members_case([{"memberId": "u1", "memberType": "user"}]).codes, ("individual_member",))

    def test_a_person_is_counted_once_and_kinds_add_up(self):
        f = self.members_case([{"memberId": "u1", "memberType": "User"}, {"memberId": "U1", "memberType": "User"},
                               {"memberId": "u2", "memberType": "User"}, {"memberId": "a1", "memberType": "App"},
                               {"memberId": "g1", "memberType": "Group"}])
        self.assertEqual(f.result.problems, ("2 individual members (members must be groups)",
                                             "1 app or service principal member (members must be groups)"))

    def test_allowed_types_can_be_extended(self):
        f = self.members_case([{"memberId": "a1", "memberType": "App"}], allowed_member_types=("group", "app"))
        self.assertEqual(f.status, rules.PASSED)


class Names(unittest.TestCase):
    def test_a_name_with_a_person_inside_is_not_shown(self):
        planted = "zz-planted-person" + "@" + "contoso.example"
        r = evaluate(edited(lambda s: model(s, "Finance Model")["roles"][0].update(name=f"{planted} only")))
        self.assertTrue(any(f.role == sr.NAME_HIDDEN for f in r.findings))
        self.assertNotIn("zz-planted", "\n".join(sr.report_lines(r, where=True)))

    def test_personal_workspace_is_never_named(self):
        r = evaluate(fixture_scan(exclude_personal_workspaces=False))
        self.assertIn(sr.PERSONAL, {f.workspace for f in r.findings})
        self.assertNotIn("Analyst One", "\n".join(sr.report_lines(r, where=True)))

    def test_long_and_multi_line_names(self):
        self.assertEqual(sr.safe_name("a\nb", BOOK), "a b")
        self.assertEqual(len(sr.safe_name("x" * 500, BOOK)), sr.MAX_NAME)
        self.assertEqual(sr.safe_name(None, BOOK), sr.NO_NAME)

    def test_no_person_from_the_fixture_in_any_output(self):
        """Every person value in the fixture (names, emails, graph and member IDs, group names) stays out."""
        values = set()

        def walk(node, inside=False):
            if isinstance(node, dict):
                for k, v in node.items():
                    if k in ("users", "members"):
                        walk(v, True)
                    elif inside and isinstance(v, str) and k in scan.PERSON_KEYS | {"memberName", "memberId"}:
                        values.add(v)
                    elif k in ("configuredBy", "configuredById"):
                        values.add(v)
                    else:
                        walk(v, inside)
            elif isinstance(node, list):
                for item in node:
                    walk(item, inside)
        walk(FIXTURE["result"])
        values |= {p["filterExpression"] for w in FIXTURE["result"]["workspaces"] for d in w.get("datasets", [])
                   for role in d.get("roles", []) for p in role.get("tablePermissions", []) if "filterExpression" in p}
        self.assertGreater(len(values), 15)
        text = "\n".join(sr.report_lines(evaluate(), where=True))
        for v in values:
            self.assertNotIn(v, text)


class Filters(unittest.TestCase):
    """R-077: every role filters something, with approved identity functions and no hard-coded person."""

    def role_case(self, perms, **changes) -> sr.Finding:
        def change(s):
            role = model(s, "Sales Model")["roles"][0]
            if perms is None:
                role.pop("tablePermissions")
            else:
                role["tablePermissions"] = perms
        return find(evaluate(edited(change), **changes), FIL, "Sales Model", "All Sales")

    def one(self, text, **changes) -> sr.Finding:
        return self.role_case([{"name": "Orders", "filterExpression": text}], **changes)

    def test_no_table_permissions_filters_nothing(self):
        for perms in (None, []):
            f = self.role_case(perms)
            self.assertEqual((f.status, f.codes), (rules.FAILED, ("filters_nothing",)))
            self.assertEqual(f.result.problems, ("filters nothing (no table permissions)",))

    def test_blank_and_always_true_filters_nothing(self):
        for text in ("", "   ", "TRUE()", "true", "1=1", "1 = 1", "1", "NOT(FALSE())", "NOT FALSE()",
                     "// just a comment", "TRUE() -- always"):
            f = self.one(text)
            self.assertEqual((f.status, f.codes), (rules.FAILED, ("filters_nothing",)), text)
            self.assertEqual(f.result.problems, ("filters nothing (every filter is blank or always true)",))

    def test_one_real_filter_among_always_true_ones_filters_something(self):
        f = self.role_case([{"name": "Orders", "filterExpression": "TRUE()"},
                            {"name": "Product", "filterExpression": "[Owner Email] = USERPRINCIPALNAME()"}])
        self.assertEqual(f.status, rules.PASSED)

    def test_approved_functions_pass(self):
        for text in ("[Sales Rep Email] = USERPRINCIPALNAME()", "[Object] = userobjectid()",
                     "[Key] = CUSTOMDATA()", "PATHCONTAINS([Path], LOOKUPVALUE(Staff[Id], Staff[Upn], USERPRINCIPALNAME()))"):
            self.assertEqual(self.one(text).status, rules.PASSED, text)

    def test_username_fails_by_default_and_can_be_a_note_or_approved(self):
        f = self.one("[Login] = USERNAME()")
        self.assertEqual((f.status, f.codes), (rules.FAILED, ("unapproved_function",)))
        self.assertEqual(f.result.problems, ("filter on table Orders uses USERNAME(), not on the approved list",))
        f = self.one("[Login] = USERNAME()", other_identity_functions="note")
        self.assertEqual((f.status, f.note_codes), (rules.PASSED, ("unapproved_function",)))
        approved = ("USERPRINCIPALNAME", "USERNAME")
        self.assertEqual(self.one("[Login] = USERNAME()", identity_functions=approved).status, rules.PASSED)

    def test_empty_approved_list_fails_every_dynamic_filter(self):
        f = self.one("[Sales Rep Email] = USERPRINCIPALNAME()", identity_functions=())
        self.assertEqual(f.codes, ("unapproved_function",))
        self.assertEqual(self.one('[Region] = "West"', identity_functions=()).status, rules.PASSED)   # static: a note

    def test_static_filter_passes_with_a_note_or_fails(self):
        f = self.one('[Region] = "West"')
        self.assertEqual((f.status, f.note_codes), (rules.PASSED, ("static_filter",)))
        self.assertEqual(f.notes, ("static filter on table Orders (no identity function)",))
        f = self.one('[Region] = "West"', static_filters="fail")
        self.assertEqual((f.status, f.codes), (rules.FAILED, ("static_filter",)))

    def test_hard_coded_kinds(self):
        cases = {
            '[Rep] = "zz-planted-person@contoso.example"': "hardcoded_address",
            '[Path] = "C:\\Users\\zzplanted\\x"': "hardcoded_person",
            '[Object] = "00000000-0000-4000-8000-00000000dead"': "hardcoded_object_id",
            '[Account] = "CONTOSO\\zzplanted"': "hardcoded_sign_in",
            '[Region] IN {"West", "zz-planted-person@contoso.example"}': "hardcoded_address",
            '"zz-planted-person@contoso.example" = \'Orders\'[Rep]': "hardcoded_address",
        }
        for text, code in cases.items():
            f = self.one(text)
            self.assertEqual((f.status, f.codes), (rules.FAILED, (code,)), text)
            shown = "\n".join(f.lines())
            self.assertNotIn("zz", shown)
            self.assertNotIn("dead", shown)
        self.assertEqual(self.one('[Rep] = "zz-planted-person@contoso.example"').result.problems,
                         ("filter on table Orders holds a hard-coded address",))

    # The owner's change at approval: person_columns matches the WHOLE column name.
    def test_person_columns_account_type_is_not_flagged(self):
        self.assertEqual(self.one('[Account Type] = "Premium"').codes, ())

    def test_person_columns_user_region_is_not_flagged(self):
        self.assertEqual(self.one('[User Region] = "West"').codes, ())

    def test_person_columns_manager_level_is_not_flagged(self):
        self.assertEqual(self.one('[Manager Level] = "Senior"').codes, ())

    def test_person_columns_owner_is_flagged(self):
        f = self.one('[Owner] = "jsmith"')
        self.assertEqual((f.status, f.codes), (rules.FAILED, ("hardcoded_user_name",)))
        self.assertEqual(f.result.problems, ("filter on table Orders holds a hard-coded user name",))
        self.assertNotIn("jsmith", "\n".join(f.lines()))

    def test_person_columns_user_email_is_flagged(self):
        f = self.one('[User Email] = "x"')
        self.assertEqual((f.status, f.codes), (rules.FAILED, ("hardcoded_user_name",)))

    def test_person_columns_on_a_table_qualified_column_and_any_case(self):
        self.assertEqual(self.one('"jsmith" = \'Staff\'[OWNER]').codes, ("hardcoded_user_name",))
        self.assertEqual(self.one('Staff[user name] = "jsmith"').codes, ("hardcoded_user_name",))

    def test_comments_and_escaped_quotes_are_read(self):
        self.assertEqual(self.one('[Region] = "West ""side""" /* a "comment" */ // more').status, rules.PASSED)
        self.assertEqual(self.one('-- [Rep] = "zz-planted-person@contoso.example"\n[Region] = "West"').codes, ())

    def test_unreadable_filters_are_not_checked(self):
        for text in ('[Region] = "West', "[Region = 1", "([Region] = 1", "[Region] = 1)", "/* open", "[A] = 1 ! 2",
                     "'Orders[Region] = 1"):
            f = self.one(text)
            self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("filter_unreadable",)), text)
            self.assertEqual(f.result.not_checked, ("couldn't read the filter on table Orders",))
        f = self.one("[A] = 1 && " * 2000 + "TRUE()")
        self.assertEqual(f.codes, ("filter_unreadable",))

    def test_missing_filter_text_is_not_checked(self):
        f = self.role_case([{"name": "Orders"}])
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("filter_missing",)))
        f = self.role_case([{"name": "Orders"}, {"name": "Product", "filterExpression": "[Owner] = \"x\""}])
        self.assertEqual(f.status, rules.FAILED)                     # a problem wins, the gap is still listed
        self.assertIn("filter text for table Orders wasn't returned", f.result.not_checked)

    def test_expressions_off_or_partial(self):
        r = evaluate(fixture_scan(dataset_expressions=False))
        f = find(r, FIL, "Sales Model")
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("part_missing_dataset_expressions",)))

        def partial(s):
            s["parts"]["dataset_expressions"] = {"status": scan.PARTIAL, "reason": "1 of 4"}
            for t_ in model(s, "Sales Model")["tables"]:
                t_.pop("source", None)
                for m in t_.get("measures", []):
                    m.pop("expression", None)
        r = evaluate(edited(partial))
        self.assertEqual(find(r, FIL, "Sales Model").codes, ("no_dax_text",))
        self.assertEqual(find(r, FIL, "Budget Model", "Cost Centre").status, rules.FAILED)
        self.assertEqual(find(r, MEM, "Sales Model", "All Sales").status, rules.PASSED)   # R-076 doesn't need DAX

    def test_dax_reader(self):
        toks = sr.dax_tokens("'Sales Table'[Rep] = \"a\"\"b\" && f(1)")
        self.assertEqual(toks, [("T", "Sales Table"), ("C", "Rep"), ("O", "="), ("S", 'a"b'), ("O", "&&"),
                                ("I", "f"), ("P", "("), ("I", "1"), ("P", ")")])
        self.assertEqual(sr.dax_functions(toks), {"F"})


class Bypass(unittest.TestCase):
    """R-078: nobody outside a workspace's owning team holds rights that skip RLS."""

    def ws(self, saved=None, name="Sales Analytics", **changes) -> sr.Finding:
        r = evaluate(saved, **changes)
        return next(f for f in r.findings if f.rule_id == BYP and f.workspace == name)

    def users(self, *users, name="Sales Analytics", model_users=None) -> dict:
        def change(s):
            w = workspace(s, name)
            w["users"] = list(users)
            for d in w["datasets"]:
                d["users"] = list(model_users or [])
        return edited(change)

    def test_owning_group_passes(self):
        saved = self.users({"displayName": "Sales Team", "principalType": "Group", "groupUserAccessRight": "Admin"},
                           {"displayName": "Readers", "principalType": "Group", "groupUserAccessRight": "Viewer"})
        f = self.ws(saved)
        self.assertEqual(f.status, rules.PASSED)

    def test_owning_group_matched_by_object_id_and_any_case(self):
        teams = ((("sales*",), frozenset({"00000000-0000-4000-8000-000000000999"})),)
        saved = self.users({"displayName": "x", "graphId": "00000000-0000-4000-8000-000000000999",
                            "principalType": "GROUP", "groupUserAccessRight": "member"})
        self.assertEqual(self.ws(saved, owning_teams=teams).status, rules.PASSED)

    def test_other_group_fails(self):
        saved = self.users({"displayName": "Planted Group Name", "principalType": "Group", "groupUserAccessRight": "Contributor"})
        f = self.ws(saved)
        self.assertEqual(f.result.problems, ("1 group outside the owning team with Contributor access",))
        self.assertEqual(f.codes, ("other_group_access",))
        self.assertNotIn("Planted", "\n".join(f.lines()))

    def test_guest_always_fails_even_with_individuals_not_checked(self):
        guest = {"displayName": "G", "principalType": "User", "userType": "Guest", "groupUserAccessRight": "Member"}
        f = self.ws(self.users(guest), individuals="not_checked")
        self.assertEqual((f.status, f.codes), (rules.FAILED, ("guest_access",)))
        self.assertEqual(f.result.problems, ("1 guest user with Member access (guests are always flagged)",))

    def test_individuals_fail_or_not_checked(self):
        person = {"displayName": "P", "graphId": "p1", "principalType": "User", "groupUserAccessRight": "Admin"}
        f = self.ws(self.users(person))
        self.assertEqual(f.result.problems, ("1 individual with Admin access (access should come through an owning group)",))
        f = self.ws(self.users(person), individuals="not_checked")
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("individual_unknown_team",)))
        self.assertIn("group membership isn't in the scan", f.result.not_checked[0])

    def test_app_counts_as_an_individual(self):
        app = {"displayName": "Pipeline App", "principalType": "App", "groupUserAccessRight": "Admin"}
        self.assertEqual(self.ws(self.users(app)).codes, ("app_access",))

    def test_viewer_is_ignored_unless_added(self):
        viewer = {"displayName": "V", "principalType": "User", "groupUserAccessRight": "Viewer"}
        self.assertEqual(self.ws(self.users(viewer)).status, rules.PASSED)
        f = self.ws(self.users(viewer), access_rights=("admin", "member", "contributor", "viewer"))
        self.assertEqual(f.codes, ("individual_access",))

    def test_model_write_users(self):
        writer = {"displayName": "W", "graphId": "w1", "principalType": "User", "datasetUserAccessRight": "ReadWrite"}
        reader = {"displayName": "R", "graphId": "r1", "principalType": "User", "datasetUserAccessRight": "ReadReshareExplore"}
        f = self.ws(self.users(model_users=[writer, reader]))
        self.assertEqual(f.result.problems, ("1 individual with write permission on 2 semantic models "
                                             "(Finance Model, Sales Model) (access should come through an owning group)",))

    def test_people_counted_once(self):
        a = {"displayName": "A", "graphId": "a1", "principalType": "User", "groupUserAccessRight": "Admin"}
        b = {"displayName": "B", "graphId": "b1", "principalType": "User", "groupUserAccessRight": "Admin"}
        f = self.ws(self.users(a, dict(a), b))
        self.assertEqual(f.result.problems[0], "2 individuals with Admin access (access should come through an owning group)")

    def test_no_owning_team_is_not_checked(self):
        f = self.ws(owning_teams=())
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("no_owning_team",)))

    def test_two_matching_entries_add_up(self):
        teams = ((("sales*",), frozenset({"sales team"})), (("*analytics",), frozenset({"planted group name"})))
        saved = self.users({"displayName": "Sales Team", "principalType": "Group", "groupUserAccessRight": "Admin"},
                           {"displayName": "Planted Group Name", "principalType": "Group", "groupUserAccessRight": "Member"})
        self.assertEqual(self.ws(saved, owning_teams=teams).status, rules.PASSED)

    def test_workspace_without_rls_models_has_nothing_to_check(self):
        def change(s):
            for d in workspace(s, "Finance")["datasets"]:
                d.update(roles=[], isEffectiveIdentityRolesRequired=False)
        self.assertEqual(self.ws(edited(change), name="Finance").status, sr.NOTHING)

    def test_known_rls_model_beats_an_unknown_one(self):
        def change(s):
            model(s, "Campaign Spend Upload").update(roles=[{"name": "R", "members": []}])
        f = self.ws(edited(change), name="Marketing Sandbox")
        self.assertEqual(f.codes, ("no_owning_team",))

    def test_stale_and_old_access(self):
        def stale(s):
            s["complete"] = False
            s["freshness"][workspace(s, "Finance")["id"]].update(stale=True, reason="throttled")
        self.assertEqual(self.ws(edited(stale), name="Finance").codes, ("stale",))
        f = self.ws(now=T0 + dt.timedelta(hours=24))
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("old_access",)))



class Settings(ScanProject):
    """The service_rules block: defaults, floors and what load refuses."""

    def problems(self, dotted: str, value) -> list[str]:
        self.set_setting(dotted, value)
        return [p for p in settings_problems(self.project.settings, self.project) if p.startswith("service_rules")]

    def set_setting(self, dotted, value):
        support.settings_edit.set_value(self.project.settings, dotted, value)

    def test_demo_defaults(self):
        block = load_setting(self.project, "service_rules")
        self.assertEqual(block["rls"]["has_role"], {"enabled": True, "levels_needing_role": ["confidential", "restricted"]})
        self.assertEqual(block["rls"]["members_are_groups"], {"enabled": True, "allowed_member_types": ["Group"]})
        self.assertEqual(sorted(block["sensitivity_labels"].values()), ["confidential", "internal", "public"])

    def test_template_has_no_labels_and_the_same_rules(self):
        template = Project(self.project.root)
        import shutil
        shutil.copy2(self.project.settings_template, self.project.settings)
        block = load_setting(template, "service_rules")
        self.assertEqual(block["sensitivity_labels"], {})
        self.assertEqual(block["rls"]["members_are_groups"]["allowed_member_types"], ["Group"])

    def test_label_map_refusals(self):
        self.assertIn("a label ID must be a GUID", self.problems("service_rules.sensitivity_labels", {"secret": "public"})[0])
        found = self.problems("service_rules.sensitivity_labels", {"00000000-0000-4000-8000-000000000801": "secret"})
        self.assertIn('unknown level "secret"', found[0])
        found = self.problems("service_rules.sensitivity_labels", {"00000000-0000-4000-8000-00000000000a": "public",
                                                                   "00000000-0000-4000-8000-00000000000A": "public"})
        self.assertIn("is listed twice", found[0])
        many = {f"00000000-0000-4000-8000-{i:012d}": "public" for i in range(1001)}
        self.assertIn("at most 1000", self.problems("service_rules.sensitivity_labels", many)[0])
        self.assertIn("must be a map", self.problems("service_rules.sensitivity_labels", [])[0])

    def test_levels_needing_role_floor(self):
        self.assertIn("must include confidential and restricted",
                      self.problems("service_rules.rls.has_role.levels_needing_role", ["restricted"])[0])
        self.assertTrue(self.problems("service_rules.rls.has_role.levels_needing_role", []))
        self.assertIn("more than once", " ".join(self.problems("service_rules.rls.has_role.levels_needing_role",
                                                               ["confidential", "restricted", "restricted"])))
        self.assertEqual(self.problems("service_rules.rls.has_role.levels_needing_role",
                                       ["internal", "confidential", "restricted"]), [])

    def test_member_types_refusals(self):
        key = "service_rules.rls.members_are_groups.allowed_member_types"
        self.assertIn("can't allow User", self.problems(key, ["Group", "user"])[0])
        self.assertIn("non-empty list", self.problems(key, [])[0])
        self.assertIn("more than once", " ".join(self.problems(key, ["Group", "group"])))
        self.assertIn("member type word", self.problems(key, ["a b"])[0])
        self.assertEqual(self.problems(key, ["Group", "App"]), [])

    def test_enabled_must_be_true_or_false(self):
        self.assertIn("must be true or false", self.problems("service_rules.rls.has_role.enabled", "no")[0])

    def test_filters_and_bypass_refusals(self):
        f, b = "service_rules.rls.filters.", "service_rules.rls.bypass."
        cases = [
            (f + "identity_functions", ["USERPRINCIPALNAME", "ME"], "unknown identity function"),
            (f + "identity_functions", ["USERNAME", "username"], "more than once"),
            (f + "other_identity_functions", "warn", "must be one of fail, note"),
            (f + "static_filters", "pass", "must be one of pass_with_note, fail"),
            (f + "person_columns", "(", "not a valid regular expression"),
            (f + "person_columns", "(?i)(owner)?", "matches an empty column name"),
            (f + "person_columns", "x" * 301, "longer than 300"),
            (b + "access_rights", ["Admin", "Member"], "must include Admin, Member, Contributor"),
            (b + "model_write_rights", ["ReadWrite", "ReadWriteReshare", "ReadWriteReshareExplore"], "missing ReadWriteExplore"),
            (b + "individuals", "pass", "must be one of fail, not_checked"),
            ("service_rules.owning_teams", [{"workspaces": ["a"]}], "exactly workspaces and groups"),
            ("service_rules.owning_teams", [{"workspaces": [], "groups": ["g"]}], "non-empty list of names"),
        ]
        original = self.project.settings.read_bytes()
        for dotted, value, words in cases:
            self.project.settings.write_bytes(original)
            found = [p for p in self.problems(dotted, value) if p.startswith(dotted)]
            self.assertTrue(found and words in found[0], (dotted, value, found))
        for dotted, value in ((f + "identity_functions", []),
                              (b + "access_rights", ["Admin", "Member", "Contributor", "Viewer"])):
            self.project.settings.write_bytes(original)
            self.assertEqual(self.problems(dotted, value), [])

    def test_demo_owning_teams_and_template_has_none(self):
        self.assertEqual(len(load_setting(self.project, "service_rules.owning_teams")), 2)
        self.assertNotIn("owning_teams", load_setting(self.project, "service_rules.rls.bypass"))
        import shutil
        shutil.copy2(self.project.settings_template, self.project.settings)
        self.assertEqual(load_setting(self.project, "service_rules.owning_teams"), [])

    def test_a_missing_key_is_refused_and_rules_dont_run(self):
        support.settings_edit.remove_key(self.project.settings, "service_rules.rls.members_are_groups")
        with self.assertRaises(SettingsError):
            sr.load_rulebook(self.project)


ENV, PROD = sr.ENVIRONMENT, sr.PRODUCTION_ONLY


def source_finding(report: sr.RulesReport, shown_start: str) -> sr.Finding:
    return next(f for f in report.findings if f.rule_id == ENV and (f.item or "").startswith(shown_start))


def instance(saved: dict, source_id_end: str) -> dict:
    return next(i for i in saved["result"]["datasourceInstances"] if i["datasourceId"].endswith(source_id_end))


class DataSources(unittest.TestCase):
    """R-079 (properties half): which environment each data source is in (plan section 3)."""

    def test_expected_rows(self):
        r = evaluate()
        self.assertEqual(source_finding(r, "Sql sql01").status, rules.PASSED)
        self.assertEqual(source_finding(r, "Sql sql-test").status, rules.PASSED)        # test is a known environment
        f = source_finding(r, "Web api")
        self.assertEqual((f.status, f.result.problems),
                         (rules.FAILED, ("matches no environment in service_rules.connections.environments",)))
        f = source_finding(r, "Web contoso-my")
        self.assertEqual((f.status, f.result.problems), (rules.FAILED, ("points at personal storage",)))
        self.assertEqual(f.subject, "(data sources) / Web contoso-my.sharepoint.example (personal storage; path not "
                                    "shown)")

    def test_unknown_and_personal_can_be_notes(self):
        r = evaluate(unknown_sources="note", personal_storage="note")
        for start, code in (("Web api", "unknown_environment"), ("Web contoso-my", "personal_storage")):
            f = source_finding(r, start)
            self.assertEqual((f.status, f.note_codes), (rules.PASSED, (code,)))

    def test_personal_storage_is_checked_before_the_map(self):
        everything = (("production", ({"host": "contoso-my.sharepoint.example"}, {"type": "sql", "server": "*"})),)
        r = evaluate(environments=everything)
        self.assertEqual(source_finding(r, "Web contoso-my").status, rules.FAILED)

    def test_first_matching_environment_wins(self):
        envs = (("test", ({"server": "sql01.contoso.example"},)), ("production", ({"server": "sql0?.contoso.example"},)))
        r = evaluate(environments=envs)
        self.assertIn(("Sql sql01.contoso.example / FinanceDW", "test", "result.datasourceInstances[0]"),
                      r.environments)
        self.assertEqual(find(r, PROD, "Finance Model").status, rules.FAILED)

    def test_no_environment_map_is_not_checked_except_personal_storage(self):
        r = evaluate(environments=())
        f = source_finding(r, "Sql sql01")
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("no_environment_map",)))
        self.assertEqual(f.result.not_checked,
                         ("no environment map (service_rules.connections.environments is empty)",))
        self.assertEqual(source_finding(r, "Web contoso-my").status, rules.FAILED)
        self.assertEqual(find(r, PROD, "Finance Model").status, rules.NOT_CHECKED)
        self.assertEqual(find(r, PROD, "Campaign Spend Upload").status, rules.FAILED)    # personal needs no map
        self.assertEqual(find(r, PROD, "Budget Model").status, rules.NOT_CHECKED)

    def test_datasource_details_off(self):
        r = evaluate(fixture_scan(datasource_details=False))
        found = r.of(ENV)
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0].status, found[0].codes), (rules.NOT_CHECKED, ("part_missing_datasource_details",)))
        for f in r.of(PROD):
            self.assertNotEqual(f.status, rules.PASSED, f.subject)

    def test_lineage_off(self):
        r = evaluate(fixture_scan(lineage=False))
        self.assertEqual(source_finding(r, "Sql sql01").status, rules.PASSED)    # data sources still listed
        for f in r.of(PROD):
            self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("part_missing_lineage",)), f.subject)

    def test_a_source_used_only_by_a_stale_workspace_is_not_checked(self):
        def change(s):
            s["kind"], s["complete"] = "changed", False
            s["freshness"][workspace(s, "Finance")["id"]].update(stale=True, reason="throttled",
                                                                 scanned_at="2026-12-13T09:00:00Z")
        r = evaluate(edited(change))
        f = source_finding(r, "Sql sql-test")                           # only Budget Model, in Finance, reads it
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("stale",)))
        self.assertEqual(source_finding(r, "Sql sql01").status, rules.PASSED)   # Sales Analytics reads it too
        self.assertEqual(find(r, PROD, "Budget Model").codes, ("stale",))
        self.assertEqual(find(r, PROD, "Finance Model").status, rules.PASSED)

    def test_switched_off(self):
        r = evaluate(enabled={**BOOK.enabled, ENV: False})
        self.assertTrue(r.of(ENV))
        self.assertTrue(all(f.codes == ("switched_off",) for f in r.of(ENV)))
        self.assertIn("service_rules.connections.environment.enabled is false", r.of(ENV)[0].result.not_checked[0])

    def test_no_data_sources_is_nothing_to_check(self):
        r = evaluate(edited(lambda s: s["result"].update(datasourceInstances=[])))
        self.assertEqual(r.of(ENV), [])
        self.assertEqual(sr.rule_line(r, ENV), "service.connections.environment (R-079): nothing to check (no data sources)")

    def test_where_lists_where_each_source_points_without_a_path(self):
        lines = sr.report_lines(evaluate(), where=True)
        start = lines.index("Where each data source points (5):")
        self.assertEqual(lines[start + 3], "  Web api.contoso.example (path not shown): matches no environment  "
                                           "[result.datasourceInstances[2]]")
        text = "\n".join(lines)
        for hidden in ("/campaigns", "jordan", "/personal/", "fec_ie_2024"):
            self.assertNotIn(hidden, text)


class ProductionOnly(unittest.TestCase):
    """R-080: certified models read only production data sources (plan section 4)."""

    def edit_model(self, name, **values) -> dict:
        def change(s):
            m = model(s, name)
            for key, value in values.items():
                if value is None:
                    m.pop(key, None)
                else:
                    m[key] = value
        return edited(change)

    def test_expected_rows(self):
        r = evaluate()
        self.assertEqual(find(r, PROD, "Finance Model").status, rules.PASSED)     # its upstream dataflow is too
        self.assertEqual(find(r, PROD, "Sales Model").status, sr.NOTHING)          # promoted isn't checked
        self.assertEqual(find(r, PROD, "Budget Model").result.problems,
                         ("reads 1 data source in test (certified models must use production sources)",))
        self.assertEqual(find(r, PROD, "Marketing Model").result.problems,
                         ("reads 1 data source that matches no environment (certified models must use production "
                          "sources)",))
        self.assertEqual(find(r, PROD, "Campaign Spend Upload").result.problems,
                         ("reads 1 data source in personal storage (certified models must use production sources)",))

    def test_promoted_can_be_added(self):
        f = find(evaluate(endorsements_checked=("certified", "promoted")), PROD, "Sales Model")
        self.assertEqual(f.status, rules.PASSED)

    def test_missing_endorsement_is_not_endorsed(self):
        f = find(evaluate(self.edit_model("Budget Model", endorsementDetails=None)), PROD, "Budget Model")
        self.assertEqual(f.status, sr.NOTHING)

    def test_an_endorsement_value_not_known_is_not_checked(self):
        for value in ({"endorsement": "Gold"}, {"certifiedBy": "x"}, "Certified", {"endorsement": 3}):
            with self.subTest(value=value):
                f = find(evaluate(self.edit_model("Budget Model", endorsementDetails=value)), PROD, "Budget Model")
                self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("unknown_endorsement",)))
                self.assertEqual(f.result.not_checked, ("endorsement value isn't one Countersign knows",))

    def test_endorsement_compared_ignoring_case(self):
        saved = self.edit_model("Sales Model", endorsementDetails={"endorsement": " CERTIFIED "})
        self.assertEqual(find(evaluate(saved), PROD, "Sales Model").status, rules.PASSED)

    def test_zero_sources_is_not_checked_or_a_note(self):
        saved = self.edit_model("Finance Model", datasourceUsages=[], upstreamDataflows=[])
        f = find(evaluate(saved), PROD, "Finance Model")
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("no_sources",)))
        self.assertEqual(f.result.not_checked, ("the scan lists no data sources for this model",))
        f = find(evaluate(saved, no_sources="pass_with_note"), PROD, "Finance Model")
        self.assertEqual((f.status, f.note_codes), (rules.PASSED, ("no_sources",)))

    def test_an_upstream_model_is_left_to_the_lineage_step(self):
        saved = self.edit_model("Finance Model", upstreamDatasets=[{"targetDatasetId": "x", "groupId": "y"}])
        f = find(evaluate(saved), PROD, "Finance Model")
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("upstream_model",)))
        self.assertEqual(f.result.not_checked,
                         ("reads 1 other semantic model; its sources are checked by the lineage step (later)",))
        saved = self.edit_model("Budget Model", upstreamDatamarts=[{"targetDatamartId": "x"}])
        f = find(evaluate(saved), PROD, "Budget Model")
        self.assertEqual(f.status, rules.FAILED)                      # a production failure still fails
        self.assertIn("upstream_model", f.codes)

    def test_parts_that_cant_be_followed(self):
        cases = {
            "source_not_described": {"datasourceUsages": [{"datasourceInstanceId": "00000000-0000-4000-8000-000000000799"}]},
            "misconfigured_source": {"misconfiguredDatasourceUsages": [{"datasourceInstanceId": "z"}]},
            "dataflow_not_in_scan": {"upstreamDataflows": [{"targetDataflowId": "nowhere", "groupId": "nowhere"}],
                                     "datasourceUsages": []},
        }
        for code, values in cases.items():
            with self.subTest(code):
                f = find(evaluate(self.edit_model("Finance Model", **values)), PROD, "Finance Model")
                self.assertEqual(f.status, rules.NOT_CHECKED)
                self.assertIn(code, f.codes)

    def test_upstream_dataflow_sources_count(self):
        def change(s):
            instance(s, "0704")                                       # make sure the personal source is listed
            next(d for w in s["result"]["workspaces"] for d in w.get("dataflows", []))["datasourceUsages"] = [
                {"datasourceInstanceId": "00000000-0000-4000-8000-000000000704"}]
        f = find(evaluate(edited(change)), PROD, "Finance Model")
        self.assertEqual(f.result.problems,
                         ("reads 1 data source in personal storage (certified models must use production sources)",))

    def test_a_source_listed_twice_counts_once(self):
        saved = self.edit_model("Budget Model", datasourceUsages=[
            {"datasourceInstanceId": "00000000-0000-4000-8000-000000000705"},
            {"datasourceInstanceId": "00000000-0000-4000-8000-000000000705".upper()}])
        self.assertEqual(find(evaluate(saved), PROD, "Budget Model").result.problems,
                         ("reads 1 data source in test (certified models must use production sources)",))

    def test_a_local_drive_and_a_home_share_are_personal_storage(self):
        for details in ({"path": r"C:\exports\budget.xlsx"}, {"path": r"\\files.contoso.example\home\someone\b.xlsx"}):
            with self.subTest(details=details):
                def change(s, details=details):
                    instance(s, "0705").update(datasourceType="File", connectionDetails=details)
                f = find(evaluate(edited(change)), PROD, "Budget Model")
                self.assertIn("personal_storage", f.codes)
                self.assertNotIn("someone", " ".join(f.lines()))

    def test_switched_off(self):
        r = evaluate(enabled={**BOOK.enabled, PROD: False})
        self.assertTrue(all(f.codes == ("switched_off",) for f in r.of(PROD)))
        self.assertEqual(len(r.of(PROD)), 5)

    def test_endorsed_count(self):
        self.assertEqual(evaluate().endorsed, 6)
        self.assertIn("Endorsed items seen in this scan (promoted or certified models and reports): 6",
                      sr.report_lines(evaluate()))


class ConnectionSettings(ScanProject):
    """service_rules.owning_teams (moved from rls.bypass) and service_rules.connections: defaults and floors."""

    def problems(self, dotted: str, value) -> list[str]:
        support.settings_edit.set_value(self.project.settings, dotted, value)
        return [p for p in settings_problems(self.project.settings, self.project) if p.startswith("service_rules")]

    def test_demo_and_template(self):
        conn = load_setting(self.project, "service_rules.connections")
        self.assertEqual([e["name"] for e in conn["environments"]], ["production", "test", "development"])
        self.assertEqual((conn["production"], conn["environment"]["unknown"], conn["production_only"]["no_sources"]),
                         (["production"], "fail", "not_checked"))
        import shutil
        shutil.copy2(self.project.settings_template, self.project.settings)
        conn = load_setting(self.project, "service_rules.connections")
        self.assertEqual((conn["environments"], conn["production"]), ([], ["production"]))
        self.assertEqual(conn["production_only"]["endorsements_checked"], ["Certified"])

    def test_refusals(self):
        c = "service_rules.connections."
        good_env = [{"name": "production", "sources": [{"server": "sql01.contoso.example"}]}]
        cases = [
            (c + "environments", "x", "must be a list"),
            (c + "environments", [{"name": "production"}], "exactly name and sources"),
            (c + "environments", [{"name": "prod env", "sources": [{"server": "a"}]}], "plain word"),
            (c + "environments", good_env * 2, "listed twice"),
            (c + "environments", [{"name": "test", "sources": []}], "non-empty list of sources"),
            (c + "environments", [{"name": "test", "sources": [{"type": "Sql"}]}], "type alone"),
            (c + "environments", [{"name": "test", "sources": [{"server": "a", "port": "1"}]}], "unknown key port"),
            (c + "environments", [{"name": "test", "sources": [{"server": ""}]}], "1 to 200 characters"),
            (c + "environments", [{"name": f"e{i}", "sources": [{"server": "a"}]} for i in range(101)], "at most 100"),
            (c + "environments", [{"name": "production", "sources": [{"server": "*"}]}], "isn't only * and ?"),
            (c + "environments", [{"name": "production", "sources": [{"database": "FinanceDW"}]}], "isn't only * and ?"),
            (c + "production", [], "non-empty list"),
            (c + "production", ["live"], "live isn't an environment"),
            (c + "environment.unknown", "pass", "must be one of fail, note"),
            (c + "environment.personal_storage", "ignore", "must be one of fail, note"),
            (c + "production_only.endorsements_checked", ["Promoted"], "must include Certified"),
            (c + "production_only.endorsements_checked", ["Certified", "Gold"], "unknown endorsement"),
            (c + "production_only.no_sources", "pass", "must be one of not_checked, pass_with_note"),
            (c + "production_only.enabled", "yes", "must be true or false"),
        ]
        original = self.project.settings.read_bytes()
        for dotted, value, words in cases:
            with self.subTest(dotted=dotted, value=str(value)[:60]):
                self.project.settings.write_bytes(original)
                found = self.problems(dotted, value)
                self.assertTrue(any(words in p for p in found), found)

    def test_allowed(self):
        c = "service_rules.connections."
        original = self.project.settings.read_bytes()
        for dotted, value in ((c + "environments", []),
                              (c + "environments", [{"name": "production", "sources": [{"host": "*.contoso.example"}]},
                                                    {"name": "other", "sources": [{"database": "*"}]}]),
                              (c + "production_only.endorsements_checked", ["promoted", "Certified"])):
            with self.subTest(dotted=dotted):
                self.project.settings.write_bytes(original)
                self.assertEqual(self.problems(dotted, value), [])

    def test_rulebook_reads_the_block(self):
        book_ = sr.load_rulebook(self.project)
        self.assertEqual(book_.environments[0], ("production", ({"type": "sql", "server": "sql0?.contoso.example"},)))
        self.assertEqual((book_.production, book_.endorsements_checked), (frozenset({"production"}), ("certified",)))
        self.assertEqual(sr.owners_of("Finance - Reports", book_), frozenset({"finance team", "finance admins"}))


def finding(report: sr.RulesReport, rule: str, workspace_name: str, item: str | None = None) -> sr.Finding:
    return next(f for f in report.findings if f.rule_id == rule and f.workspace == workspace_name and f.item == item)


def report_item(saved: dict, name: str) -> dict:
    return next(r for w in saved["result"]["workspaces"] for r in w.get("reports", []) if r["name"] == name)


def user(kind: str, right: str, name: str) -> dict:
    """A made-up workspace user: kind is group, individual, guest or app."""
    base = {"groupUserAccessRight": right, "displayName": name, "identifier": name.lower().replace(" ", ".")}
    if kind == "group":
        return {**base, "principalType": "Group"}
    if kind == "app":
        return {**base, "principalType": "App"}
    return {**base, "principalType": "User", "userType": "Guest" if kind == "guest" else "Member"}


ADM, ROL, NAM, SEP = sr.ADMINS, sr.ROLES, sr.NAMING, sr.SEPARATION
OWN, END, LAB, SRC = sr.OWNER, sr.REPORT_ENDORSEMENT, sr.LABEL, sr.SOURCE_MODEL


class Workspaces(unittest.TestCase):
    """R-081: admins, roles, naming and separation, and how they split with R-078."""

    def test_fixture_rows(self):
        r = evaluate()
        f = finding(r, ADM, "Finance")
        self.assertEqual((f.status, f.result.problems), (rules.FAILED, ("1 admin (at least 2, or one admin group)",)))
        self.assertEqual(finding(r, ADM, "Finance - Reports").status, rules.PASSED)
        f = finding(r, ROL, "Finance - Reports")
        self.assertEqual(f.result.problems, ("1 group outside the owning team with Contributor access",))
        f = finding(r, ROL, "Sales Analytics")
        self.assertEqual((f.status, f.notes), (rules.PASSED, (sr.BYPASS_NOTE,)))
        self.assertEqual(finding(r, ROL, "Finance").status, sr.NOTHING)
        self.assertEqual(finding(r, NAM, "Finance - Reports").status, rules.PASSED)
        self.assertEqual(finding(r, NAM, "Marketing Sandbox").result.problems,
                         ("name doesn't match service_rules.workspaces.naming.patterns",))
        f = finding(r, SEP, "Sales Analytics")
        self.assertEqual((f.status, f.notes), (rules.PASSED, ("2 reports in the same workspace as their semantic models",)))
        self.assertEqual(finding(r, SEP, "Finance - Reports").notes, ())

    def test_tenant_lines(self):
        r = evaluate()
        self.assertEqual(sr.rule_line(r, ADM), "service.workspace.admins (R-081): workspaces: 1 passed, 3 failed")
        self.assertEqual(sr.rule_line(r, ROL), "service.workspace.roles (R-081): workspaces: 1 passed, 1 failed, "
                                               "2 nothing to check")
        self.assertEqual(sr.rule_line(r, NAM), "service.workspace.naming (R-081): workspaces: 1 passed, 3 failed")
        self.assertEqual(sr.rule_line(r, SEP), "service.workspace.separation (R-081): workspaces: 4 passed")

    def reports_users(self, users: list[dict]) -> dict:
        return edited(lambda s: workspace(s, "Finance - Reports").__setitem__("users", users))

    def test_one_admin_group_is_enough_with_a_note(self):
        saved = self.reports_users([user("group", "Admin", "Finance Admins")])
        f = finding(evaluate(saved), ADM, "Finance - Reports")
        self.assertEqual((f.status, f.notes), (rules.PASSED, ("1 admin group (group membership isn't in the scan)",)))
        f = finding(evaluate(saved, a_group_is_enough=False), ADM, "Finance - Reports")
        self.assertEqual(f.result.problems, ("1 admin (at least 2)",))

    def test_min_admins(self):
        saved = self.reports_users([user("group", "Admin", "Finance Admins"), user("group", "Admin", "Finance Team")])
        self.assertEqual(finding(evaluate(saved, min_admins=3, a_group_is_enough=False), ADM,
                                 "Finance - Reports").result.problems, ("2 admins (at least 3)",))
        self.assertEqual(finding(evaluate(saved, min_admins=1), ADM, "Finance - Reports").notes, ())
        f = finding(evaluate(self.reports_users([])), ADM, "Finance - Reports")
        self.assertEqual(f.result.problems, ("0 admins (at least 2, or one admin group)",))

    def test_admins_must_be_groups_where_bypass_does_not_apply(self):
        saved = self.reports_users([user("group", "Admin", "Finance Admins"), user("individual", "Admin", "Person A"),
                                    user("guest", "Admin", "Person B"), user("app", "Admin", "Robot C")])
        f = finding(evaluate(saved), ADM, "Finance - Reports")
        self.assertEqual(f.result.problems, ("1 guest user with Admin access (admins must be groups)",
                                             "1 individual with Admin access (admins must be groups)",
                                             "1 app with Admin access (admins must be groups)"))
        self.assertEqual(set(f.codes), {"guest_admin", "individual_admin", "app_admin"})
        self.assertEqual(finding(evaluate(saved, admins_must_be_groups=False), ADM, "Finance - Reports").status,
                         rules.PASSED)

    def test_an_individual_admin_is_reported_once(self):
        """R-078 owns Admin on an RLS workspace (Finance), R-081 elsewhere (Finance - Reports)."""
        saved = edited(lambda s: (workspace(s, "Finance")["users"].append(user("individual", "Admin", "Person D")),
                                  workspace(s, "Finance - Reports")["users"].append(
                                      user("individual", "Admin", "Person D"))))
        r = evaluate(saved)
        self.assertNotIn("individual_admin", finding(r, ADM, "Finance").codes)
        self.assertIn("individual_access", finding(r, BYP, "Finance").codes)
        self.assertIn("individual_admin", finding(r, ADM, "Finance - Reports").codes)
        self.assertEqual(finding(r, BYP, "Finance - Reports").status, sr.NOTHING)

    def test_roles(self):
        saved = self.reports_users([user("group", "Admin", "Finance Admins"), user("group", "Member", "Finance Team"),
                                    user("individual", "Member", "Person E"), user("guest", "Contributor", "Person F"),
                                    user("individual", "Viewer", "Person G"), user("group", "Viewer", "Any Readers")])
        f = finding(evaluate(saved), ROL, "Finance - Reports")
        self.assertEqual(f.result.problems, (
            "1 guest user with Contributor access (guests are always flagged)",
            "1 individual with Member access (access should come through an owning group)",
            "1 individual with Viewer access (viewers must be groups)"))
        f = finding(evaluate(saved, viewers="anyone"), ROL, "Finance - Reports")
        self.assertNotIn("individual_viewer", f.codes)
        f = finding(evaluate(saved, viewers="owning_team"), ROL, "Finance - Reports")
        self.assertIn("other_group_viewer", f.codes)

    def test_roles_without_an_owning_team_are_not_checked(self):
        saved = self.reports_users([user("group", "Admin", "Finance Admins"), user("group", "Member", "Finance Team")])
        f = finding(evaluate(saved, owning_teams=()), ROL, "Finance - Reports")
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("no_owning_team",)))
        saved = self.reports_users([user("group", "Viewer", "Any Readers")])
        self.assertEqual(finding(evaluate(saved, owning_teams=()), ROL, "Finance - Reports").status, rules.PASSED)
        f = finding(evaluate(saved, owning_teams=(), viewers="owning_team"), ROL, "Finance - Reports")
        self.assertEqual(f.status, rules.NOT_CHECKED)

    def test_naming_patterns(self):
        r = evaluate(naming=("sales*", "finance"))
        self.assertEqual(finding(r, NAM, "Sales Analytics").status, rules.PASSED)
        self.assertEqual(finding(r, NAM, "Finance").status, rules.PASSED)
        self.assertEqual(finding(r, NAM, "Finance - Reports").status, rules.FAILED)

    def test_separation_fail(self):
        f = finding(evaluate(same_workspace="fail"), SEP, "Finance")
        self.assertEqual((f.status, f.result.problems),
                         (rules.FAILED, ("1 report in the same workspace as its semantic model",)))

    def test_users_part_missing_or_old(self):
        saved = edited(lambda s: s["parts"].__setitem__("artifact_users", {"status": scan.MISSING, "reason": "off"}))
        r = evaluate(saved)
        for rule in (ADM, ROL):
            self.assertEqual(finding(r, rule, "Finance - Reports").status, rules.NOT_CHECKED)
        self.assertEqual(finding(r, NAM, "Finance - Reports").status, rules.PASSED)
        r = evaluate(now=T0 + dt.timedelta(hours=30))
        self.assertEqual(finding(r, ADM, "Finance - Reports").codes, ("old_access",))

    def test_lineage_missing(self):
        saved = edited(lambda s: s["parts"].__setitem__("lineage", {"status": scan.MISSING, "reason": "off"}))
        r = evaluate(saved)
        for rule, item in ((SEP, None), (LAB, "Budget Summary"), (SRC, "Budget Summary")):
            self.assertEqual(finding(r, rule, "Finance - Reports", item).status, rules.NOT_CHECKED)
        self.assertEqual(finding(r, OWN, "Finance - Reports", "Budget Summary").status, rules.PASSED)

    def test_stale_workspace(self):
        def stale(s):
            s["freshness"] = {w["id"]: {"stale": w["name"] == "Finance", "scanned_at": "2026-12-13T09:00:00Z",
                                        "reason": "throttled"} for w in s["result"]["workspaces"]}
            s["complete"] = False
        r = evaluate(edited(stale))
        for rule in (ADM, ROL, NAM, SEP):
            self.assertEqual(finding(r, rule, "Finance").codes, ("stale",))
        self.assertEqual(finding(r, OWN, "Finance", "Budget vs Actual").codes, ("stale",))
        f = finding(r, SRC, "Finance - Reports", "Budget Summary")        # its model sits in the stale workspace
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("model_stale",)))
        f = finding(r, LAB, "Finance - Reports", "Budget Summary")
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("model_stale",)))


class Reports(unittest.TestCase):
    """R-082: owner, endorsement, label, source model and the reserved visuals line."""

    def test_fixture_rows(self):
        r = evaluate()
        self.assertEqual(finding(r, OWN, "Marketing Sandbox", "Campaigns").codes, ("no_owning_team",))
        self.assertEqual(finding(r, END, "Finance", "Budget vs Actual").result.problems,
                         ("not promoted or certified (required in this workspace)",))
        self.assertEqual(finding(r, END, "Sales Analytics", "Sales Overview").status, sr.NOTHING)
        self.assertEqual(finding(r, LAB, "Finance", "Budget vs Actual").result.problems,
                         ("label internal is lower than its semantic model's level, confidential",))
        self.assertEqual(finding(r, LAB, "Finance", "Monthly Statement").result.problems,
                         ("no sensitivity label (no semantic model: counts as confidential)",))
        f = finding(r, LAB, "Finance - Reports", "Partner Revenue")
        self.assertEqual((f.status, f.result.not_checked),
                         (rules.FAILED, ("its semantic model isn't in this scan, so the levels can't be compared",)))
        f = finding(r, SRC, "Finance - Reports", "Partner Revenue")
        self.assertEqual((f.status, f.result.not_checked),
                         (rules.NOT_CHECKED, ("its semantic model is in a workspace this scan doesn't cover",)))
        self.assertEqual(finding(r, SRC, "Finance", "Monthly Statement").status, sr.NOTHING)
        self.assertEqual(finding(r, SRC, "Finance - Reports", "Budget Summary").status, rules.PASSED)

    def test_tenant_lines(self):
        r = evaluate()
        self.assertEqual(sr.rule_line(r, OWN), "service.report.owner (R-082): reports: 6 passed, 1 not checked")
        self.assertEqual(sr.rule_line(r, END), "service.report.endorsement (R-082): reports: 1 passed, 3 failed, "
                                               "3 nothing to check")
        self.assertEqual(sr.rule_line(r, LAB), "service.report.label (R-082): reports: 2 passed, 5 failed")
        self.assertEqual(sr.rule_line(r, SRC), "service.report.source_model (R-082): reports: 5 passed, "
                                               "1 not checked, 1 nothing to check")
        self.assertEqual(sr.rule_line(r, sr.VISUALS), "service.report.visuals (R-082): not built (reserved: always "
                                                      "not checked, and not counted in the roll-up)")

    def test_visuals_is_always_not_checked(self):
        for enabled in (False, True):                 # load refuses true; the runner never runs it either way
            r = evaluate(enabled={**BOOK.enabled, sr.VISUALS: enabled})
            [f] = r.of(sr.VISUALS)
            self.assertEqual((f.status, f.codes, f.result.not_checked), (rules.NOT_CHECKED, ("not_built",),
                                                                         (sr.VISUALS_REASON,)))

    def test_endorsement_settings(self):
        self.assertEqual(evaluate(required_in=()).of(END)[0].status, sr.NOTHING)
        self.assertTrue(all(f.status == sr.NOTHING for f in evaluate(required_in=()).of(END)))
        f = finding(evaluate(accepted=("certified",)), END, "Finance - Reports", "Budget Summary")
        self.assertEqual(f.result.problems, ("not certified (required in this workspace)",))
        saved = edited(lambda s: report_item(s, "Budget Summary").__setitem__("endorsementDetails",
                                                                             {"endorsement": "Gold"}))
        f = finding(evaluate(saved), END, "Finance - Reports", "Budget Summary")
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("unknown_endorsement",)))

    def test_label_settings(self):
        f = finding(evaluate(at_least_model_level=False), LAB, "Finance", "Budget vs Actual")
        self.assertEqual(f.status, rules.PASSED)
        f = finding(evaluate(at_least_model_level=False), LAB, "Finance - Reports", "Partner Revenue")
        self.assertEqual((f.status, f.codes), (rules.FAILED, ("no_label",)))
        saved = edited(lambda s: report_item(s, "Orders Detail").__setitem__("sensitivityLabel", {"labelId": "zz"}))
        f = finding(evaluate(saved), LAB, "Sales Analytics", "Orders Detail")
        self.assertEqual((f.status, f.note_codes), (rules.PASSED, ("unknown_label",)))
        r = evaluate(labels={**BOOK.labels, "00000000-0000-4000-8000-000000000802": "restricted"})
        self.assertEqual(finding(r, LAB, "Finance", "Budget vs Actual").status, rules.PASSED)

    def test_label_on_a_report_whose_model_needs_none(self):
        """Only the levels listed need a label (the settings floor keeps confidential and restricted listed)."""
        r = evaluate(levels_needing_label=("restricted",))
        self.assertEqual(finding(r, LAB, "Sales Analytics", "Orders Detail").status, rules.PASSED)
        self.assertEqual(finding(r, LAB, "Finance", "Monthly Statement").status, rules.PASSED)
        self.assertEqual(finding(r, LAB, "Finance", "Budget vs Actual").status, rules.FAILED)   # still lower

    def test_source_model_settings(self):
        f = finding(evaluate(model_endorsement=("certified",)), SRC, "Sales Analytics", "Orders Detail")
        self.assertEqual((f.status, f.result.problems), (rules.FAILED, ("its semantic model isn't certified",)))
        self.assertEqual(finding(evaluate(model_endorsement=()), SRC, "Sales Analytics", "Orders Detail").status,
                         rules.PASSED)
        saved = edited(lambda s: report_item(s, "Budget Summary").__setitem__(
            "datasetId", "00000000-0000-4000-8000-000000000288"))               # Finance is scanned, the model isn't
        f = finding(evaluate(saved), SRC, "Finance - Reports", "Budget Summary")
        self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("model_not_in_scan",)))

    def test_owner_follows_owning_teams(self):
        r = evaluate(owning_teams=())
        self.assertTrue(all(f.status == rules.NOT_CHECKED for f in r.of(OWN)))

    def test_a_report_name_with_a_person_inside_is_hidden(self):
        saved = edited(lambda s: report_item(s, "Campaigns").__setitem__("name", "planted.person@contoso.example"))
        r = evaluate(saved)
        self.assertTrue(any(f.item == sr.NAME_HIDDEN for f in r.of(OWN)))
        self.assertNotIn("planted.person", "\n".join(sr.report_lines(r, where=True)))

    def test_same_results_twice(self):
        self.assertEqual(sr.expected_rows(evaluate()), sr.expected_rows(evaluate()))


class WorkspaceReportSettings(ScanProject):
    """service_rules.workspaces and service_rules.reports: defaults and floors."""

    def problems(self, dotted: str, value) -> list[str]:
        support.settings_edit.set_value(self.project.settings, dotted, value)
        return [p for p in settings_problems(self.project.settings, self.project) if p.startswith("service_rules")]

    def test_demo_and_template(self):
        book_ = sr.load_rulebook(self.project)
        self.assertEqual((book_.min_admins, book_.a_group_is_enough, book_.viewers, book_.naming, book_.same_workspace),
                         (2, True, "groups", ("?* - ?*",), "note"))
        self.assertEqual((book_.required_in, book_.model_endorsement), (("finance*",), ("promoted", "certified")))
        self.assertFalse(book_.enabled[sr.VISUALS])
        import shutil
        shutil.copy2(self.project.settings_template, self.project.settings)
        book_ = sr.load_rulebook(self.project)
        self.assertEqual((book_.required_in, book_.model_endorsement, book_.owning_teams), ((), (), ()))

    def test_refusals(self):
        w, r = "service_rules.workspaces.", "service_rules.reports."
        cases = [
            (w + "admins.min_admins", 0, "1"),
            (w + "admins.min_admins", 21, "20"),
            (w + "admins.a_group_is_enough", "yes", "must be true or false"),
            (w + "roles.viewers", "everyone", "must be one of groups, owning_team, anyone"),
            (w + "naming.patterns", [], "non-empty list"),
            (w + "naming.patterns", ["*"], "only * and ?"),
            (w + "naming.patterns", ["?*?"], "only * and ?"),
            (w + "naming.patterns", ["x" * 201], "1 to 200 characters"),
            (w + "naming.patterns", ["a"] * 201, "at most 200"),
            (w + "separation.same_workspace", "warn", "must be one of note, fail"),
            (r + "endorsement.required_in", "Finance*", "list of workspace patterns"),
            (r + "endorsement.accepted", ["Promoted"], "must include Certified"),
            (r + "endorsement.accepted", ["Certified", "Gold"], "unknown endorsement"),
            (r + "label.levels_needing_label", ["restricted"], "must include confidential, restricted"),
            (r + "label.levels_needing_label", ["confidential", "restricted", "secret"], "unknown level"),
            (r + "source_model.model_endorsement", ["Gold"], "unknown endorsement"),
            (r + "visuals.enabled", True, "isn't built yet"),
        ]
        original = self.project.settings.read_bytes()
        for dotted, value, words in cases:
            with self.subTest(dotted=dotted, value=str(value)[:60]):
                self.project.settings.write_bytes(original)
                found = self.problems(dotted, value)
                self.assertTrue(any(words in p for p in found), found)

    def test_allowed(self):
        r = "service_rules.reports."
        original = self.project.settings.read_bytes()
        for dotted, value in ((r + "endorsement.required_in", ["*"]), (r + "endorsement.required_in", []),
                              (r + "endorsement.accepted", ["Certified"]),
                              (r + "label.levels_needing_label", ["internal", "confidential", "restricted"]),
                              ("service_rules.workspaces.roles.viewers", "anyone")):
            with self.subTest(dotted=dotted):
                self.project.settings.write_bytes(original)
                self.assertEqual(self.problems(dotted, value), [])


class Command(ScanProject):
    """scan_service.py --rules on a temporary project: reads only, never a real scan."""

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

    def test_rules_after_a_fixture_scan_match_the_expected_results(self):
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(self.run_main("--tenant")[0], 0)
        code, out, err = self.run_main("--rules", "--expect-fixture")
        self.assertEqual(code, 0, err)
        self.assertIn("service.rls.has_role (R-075): models: 3 passed, 1 failed, 1 not checked", out)
        self.assertIn("Results match fixtures/powerbi_service/contoso/expected_rules.json", out)
        self.assertIn("Nothing was sent to AI. Nothing was written to the ledger.", out)

    def test_a_different_result_exits_3(self):
        self.run_main()
        self.run_main("--tenant")
        path = self.project.root / sr.EXPECTED_FILE
        data = json.loads(path.read_text(encoding="utf-8"))
        data["rows"][0]["status"] = "failed"
        path.write_text(json.dumps(data), encoding="utf-8")
        code, _, err = self.run_main("--rules", "--expect-fixture")
        self.assertEqual(code, 3)
        self.assertIn("1 result(s) different", err)

    def test_other_options_are_not_compared(self):
        self.run_main("--no-users")
        code, out, _ = self.run_main("--rules", "--expect-fixture")
        self.assertEqual(code, 0)
        self.assertIn("Expected results not compared", out)

    def test_no_scan_and_adapter_none(self):
        code, out, _ = self.run_main("--rules")
        self.assertEqual(code, 0)
        self.assertIn("not checked: no saved Power BI Service scan yet", out)
        self.set_adapter("none")
        code, out, _ = self.run_main("--rules", "--if-configured")
        self.assertEqual(code, 0)
        self.assertIn("not checked: no Power BI Service scan is configured", out)

    def test_pipeline_never_reads_a_real_scan(self):
        self.set_adapter("powerbi_admin_api")
        with mock.patch.object(sr, "run", side_effect=AssertionError("must not run")):
            code, out, _ = self.run_main("--rules", "--if-configured", "--expect-fixture")
        self.assertEqual(code, 0)
        self.assertIn("run only by hand", out)

    def test_broken_rulebook_exits_1(self):
        support.settings_edit.set_value(self.project.settings, "service_rules.rls.has_role.enabled", "yes")
        code, _, err = self.run_main("--rules")
        self.assertEqual(code, 1)
        self.assertIn("the rulebook can't be read", err)

    def test_where_shows_paths_only_and_needs_rules(self):
        self.run_main()
        code, out, _ = self.run_main("--rules", "--where")
        self.assertEqual(code, 0)
        self.assertIn("[result.workspaces[0].datasets[0].roles[0]]", out)
        self.assertEqual(self.run_main("--where")[0], 1)

    def test_rules_read_the_configured_adapters_newest_scan_only(self):
        self.run_main()
        folder = scan_store.scans_dir(self.project)
        (folder / "29991231T235959Z-powerbi_admin_api-ffffff.json").write_text("not json", encoding="utf-8")
        saved = scan_store.latest_for(self.project, "fixture")      # would raise if the other file were opened
        self.assertEqual(saved["adapter"], "fixture")
        self.assertIsNone(scan_store.latest_for(self.project, "none"))
        code, out, err = self.run_main("--rules")
        self.assertEqual(code, 0, err)

    def test_reading_the_rules_changes_no_file(self):
        self.run_main()
        before = {p: p.read_bytes() for p in self.project.root.rglob("*") if p.is_file() and ".git" not in p.parts}
        self.run_main("--rules", "--where", "--expect-fixture")
        after = {p: p.read_bytes() for p in self.project.root.rglob("*") if p.is_file() and ".git" not in p.parts}
        self.assertEqual(before, after)


    def test_status_screen_section(self):
        from countersign_core import status
        self.run_main()
        self.run_main("--tenant")
        section = status._service_rules(self.project)
        self.assertIsNone(section.problem)
        self.assertEqual(section.overall, rules.FAILED)
        self.assertEqual(len(section.rule_lines), 25)
        self.assertEqual([(title, len(lines)) for title, lines in section.rule_groups],
                         [("Row-level security", 4), ("Data sources", 2), ("Workspaces", 4), ("Reports", 5),
                          ("Tenant settings", 3), ("Connections and gateways", 2),
                          ("Capacities, pipelines and apps", 5)])
        self.assertEqual(section.rollup_line, "Tenant: failed (2 reserved checks not built: not counted)")
        self.assertEqual(len(section.not_built), 2)
        self.assertIn("App copies of reports not judged separately (an app's [App] copy of a report in the scan; the "
                      "original is judged): 1", section.count_lines)
        self.assertEqual(section.endorsed_line, "Endorsed items seen in this scan (promoted or certified models and "
                                                "reports): 6")
        self.assertEqual(len(section.failed), 46)             # C4b: 5 baseline changes, 2 rulebook failures, then 9
                                                              # lines on connections, gateways, capacities, pipelines, apps
        self.assertEqual(len(section.not_checked), 9)         # C4b: a pipeline stage; the reserved visuals line is
                                                              # listed as not built instead
        self.assertEqual(len(section.notes), 9)               # C4b: a new setting, a removed one, unassigned stages
        self.assertEqual(len(section.rows), 106)
        self.assertTrue(all(line.endswith(")") or ":" in line for line in section.failed))

    def test_status_screen_section_with_a_broken_rulebook(self):
        from countersign_core import status
        support.settings_edit.set_value(self.project.settings, "service_rules.rls.bypass.individuals", "pass")
        self.assertIn("the rulebook can't be read", status._service_rules(self.project).problem)

    def test_exposure_report_counts_findings_sent_to_ai(self):
        import ai_exposure_report as report
        lines = report.service_scan_section([])
        self.assertIn("Service rule findings delivered to AI: **0** (counted from the audit log). Nothing in "
                      "Countersign sends findings to AI.", lines)
        lines = report.service_scan_section([{"sent_by_source_type": {"service_rules": 2}}])
        self.assertTrue(any("Service rule findings delivered to AI: **2**" in line for line in lines))


if __name__ == "__main__":
    unittest.main()
