"""The Service rule runner and the RLS rules (Connectors C3, commit 1: R-075 and R-076). All offline: the fixture tenant,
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
from countersign_core.project import ROOT_VARIABLE, Project
from countersign_core.settings import SettingsError, load_setting, settings_problems

ALL_ON = {o: True for o in scan.OPTIONS}
FILTERS_ON = {f: True for f in scan.WORKSPACE_FILTERS}
T0 = dt.datetime(2026, 12, 14, 10, 0, 0, tzinfo=dt.timezone.utc)
SOON = T0 + dt.timedelta(hours=1)
HAS, MEM = sr.HAS_ROLE, sr.MEMBERS
BOOK = sr.load_rulebook(Project(ROOT))


def fixture_scan(**options) -> dict:
    chosen = {o: options.get(o, True) for o in scan.OPTIONS}
    filters = {f: options.get(f, True) for f in scan.WORKSPACE_FILTERS}
    saved = scan.run_scan(scan.FixtureScanner(ROOT / scan.FIXTURE_DIR, now=lambda: T0), chosen, filters)
    saved["run_id"] = "20261214T100000Z-fixture-abc123"
    return saved


FIXTURE = fixture_scan()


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
    return sr.evaluate(FIXTURE if saved is None else saved, adapter, book(**changes) if changes else BOOK, now)


def edited(change) -> dict:
    saved = copy.deepcopy(FIXTURE)
    change(saved)
    return saved


class ExpectedTable(unittest.TestCase):
    """Every row of the plan's expected-results table (section 2), from expected_rules.json."""

    def test_fixture_matches_expected_rules_json(self):
        expected = sr.load_expected(ROOT)
        self.assertEqual(sr.differences(evaluate(), expected), [])
        self.assertEqual(len(expected["rows"]), 11)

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
        self.assertEqual(names, {"Sales Analytics", "Finance", "Marketing Sandbox"})

    def test_tenant_lines(self):
        r = evaluate()
        self.assertEqual(sr.rule_line(r, HAS), "service.rls.has_role (R-075): models: 3 passed, 1 failed, 1 not checked")
        self.assertEqual(sr.rule_line(r, MEM), "service.rls.members_are_groups (R-076): roles: 2 passed, 2 failed; "
                                               "models: 1 not checked, 1 nothing to check")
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
        self.assertEqual(r.findings, [])
        self.assertEqual(r.overall.not_checked,
                         ("no Power BI Service scan is configured (adapters.service_scanner is none)",))
        self.assertIn("not checked: no Power BI Service scan is configured", sr.rule_line(r, HAS))

    def test_no_scan(self):
        r = sr.evaluate(None, "fixture", BOOK, SOON)
        self.assertEqual(r.overall.status, rules.NOT_CHECKED)
        self.assertIn("no saved Power BI Service scan yet", r.overall.not_checked[0])

    def test_incomplete_scan_blocks_the_whole_tenant(self):
        def fail_batch(s):
            s["complete"], s["missing_workspaces"] = False, 2
        r = evaluate(edited(fail_batch))
        self.assertEqual(r.findings, [])
        self.assertIn("is incomplete: some workspaces weren't scanned", r.overall.not_checked[0])

    def test_unknown_top_level_part_blocks_the_whole_tenant_even_with_stale_workspaces(self):
        def change(s):
            s["complete"] = False
            s["freshness"][workspace(s, "Finance")["id"]].update(stale=True, reason="throttled")
            s["result"]["somethingNew"] = []
        self.assertEqual(evaluate(edited(change)).findings, [])

    def test_artifact_users_off(self):
        r = evaluate(fixture_scan(artifact_users=False))
        self.assert_none_passed(r, MEM)
        f = find(r, MEM, "Finance Model")
        self.assertEqual(f.codes, ("part_missing_artifact_users",))
        self.assertIn("the Service scan's artifact_users part is missing: not requested", f.result.not_checked[0])
        self.assertEqual(find(r, HAS, "Finance Model").status, rules.PASSED)      # R-075 doesn't need users

    def test_dataset_schema_off(self):
        r = evaluate(fixture_scan(dataset_schema=False))
        self.assert_none_passed(r)
        self.assertTrue(all("part_missing_dataset_schema" in f.codes for f in r.findings))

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
        r = evaluate(enabled={HAS: False, MEM: False})
        self.assertTrue(r.findings)
        for f in r.findings:
            self.assertEqual((f.status, f.codes), (rules.NOT_CHECKED, ("switched_off",)))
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
        self.assertGreater(len(values), 15)
        text = "\n".join(sr.report_lines(evaluate(), where=True))
        for v in values:
            self.assertNotIn(v, text)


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

    def test_a_missing_key_is_refused_and_rules_dont_run(self):
        support.settings_edit.remove_key(self.project.settings, "service_rules.rls.members_are_groups")
        with self.assertRaises(SettingsError):
            sr.load_rulebook(self.project)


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
        code, out, err = self.run_main("--rules", "--expect-fixture")
        self.assertEqual(code, 0, err)
        self.assertIn("service.rls.has_role (R-075): models: 3 passed, 1 failed, 1 not checked", out)
        self.assertIn("Results match fixtures/powerbi_service/contoso/expected_rules.json", out)
        self.assertIn("Nothing was sent to AI. Nothing was written to the ledger.", out)

    def test_a_different_result_exits_3(self):
        self.run_main()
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


if __name__ == "__main__":
    unittest.main()
