"""The tenant settings rules (Connectors C4b, commit 2): the baseline (R-070) and the rulebook (R-083), judged on saved
tenant captures. All offline: the fixture capture, copies of it changed in memory, made-up real-adapter captures saved
in a throwaway project, and a stubbed clock. No test reads a real capture or reaches Microsoft."""

from __future__ import annotations

import contextlib
import copy
import datetime as dt
import io
import json
import os
import unittest
from dataclasses import replace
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
from countersign_core.settings import load_setting, settings_problems

T0 = dt.datetime(2026, 12, 14, 10, 0, 0, tzinfo=dt.timezone.utc)
SOON = T0 + dt.timedelta(hours=1)
BOOK = sr.load_rulebook(Project(ROOT))
BASE, SET = tr.BASELINE, tr.SETTINGS
PLANTED_GROUP = "Planted Group Name"
PLANTED_ID = "00000000-0000-4000-8000-00000000beef"
PLANTED_TEXT = "planted free text value"
PLANTED_URL = "https://planted.contoso.example/x"


def capture(started: dt.datetime = T0, **kwargs) -> dict:
    source = tc.FixtureTenant(ROOT / tc.FIXTURE_TENANT_DIR)
    options = {"max_pages": 50, "max_app_user_calls": 100, "patterns": scan.identity_patterns(), **kwargs}
    saved = tc.run_capture(source, options.pop("requested", {p: True for p in tc.PARTS}), started=started, **options)
    saved["run_id"] = f"{started.strftime('%Y%m%dT%H%M%SZ')}-fixture-def456"
    saved["server_started_at"] = scan.iso(started)
    return saved


CAPTURE = capture()
BASELINE = tr.read_baseline(ROOT / tr.FIXTURE_BASELINE)


def setting(saved: dict, name: str) -> dict:
    return next(s for s in saved["data"]["tenant_settings"] if s["settingName"] == name)


def edited(change, saved: dict | None = None) -> dict:
    out = copy.deepcopy(CAPTURE if saved is None else saved)
    change(out)
    return out


def judge(saved: dict | None = None, baseline: dict | None | str = "fixture", adapter: str = "fixture",
          now: dt.datetime = SOON, named: bool = False, **changes) -> tr.TenantReport:
    book = replace(BOOK.tenant, **changes) if changes else BOOK.tenant
    base = BASELINE if baseline == "fixture" else baseline
    inp = tr.TenantInput(adapter, CAPTURE if saved is None else saved, base, named=named)
    return tr.evaluate(inp, book, now, BOOK.enabled, BOOK.patterns, sr.SETTING)


def row(report: tr.TenantReport, rule: str, name: str | None) -> tr.Row:
    return next(r for r in report.rows if r.rule_id == rule
                and (r.item is None if name is None else (r.item or "").startswith(name + " ") or r.item == name))


def status(r: tr.Row) -> str:
    return sr.NOTHING if r.result is None else r.result.status


# ---------------------------------------------------------------- R-070: the baseline

class Baseline(unittest.TestCase):
    """Each kind of change against the fixture's baseline, and what is never a change."""

    def test_fixture_rows(self):
        r = judge()
        self.assertEqual(r.new_settings, 1)
        self.assertEqual(r.removed_settings, 1)
        self.assertEqual(r.baseline_run, "20261201T090000Z-fixture-b0b0b0")
        failed = {(x.item.split(" ")[0], x.codes) for x in r.rows if x.rule_id == BASE and status(x) == rules.FAILED}
        self.assertEqual(failed, {("PublishToWeb", ("changed_enabled",)), ("ExportToExcelSetting", ("changed_scope",)),
                                  ("CertifyDatasets", ("changed_delegation",)),
                                  ("AdminApisIncludeDetailedMetadata", ("changed_groups",)),
                                  ("ExportRowLimitSetting", ("changed_property",))})
        self.assertEqual(row(r, BASE, "PublishToWeb").result.problems,
                         ("changed since the baseline: enabled false -> true",))
        self.assertEqual(row(r, BASE, "ExportToExcelSetting").result.problems,
                         ("changed since the baseline: scope 1 security group -> 2 security groups",))
        self.assertEqual(row(r, BASE, "CertifyDatasets").result.problems,
                         ("changed since the baseline: workspace admins may override it: no -> yes",))
        self.assertEqual(row(r, BASE, "AdminApisIncludeDetailedMetadata").result.problems,
                         ("changed since the baseline: security groups changed (1 -> 1)",))
        self.assertEqual(row(r, BASE, "ExportRowLimitSetting").result.problems,
                         ("changed since the baseline: property MaxRows 100000 -> 150000",))

    def test_a_title_change_alone_is_not_a_change(self):
        f = row(judge(), BASE, "Printing")
        self.assertEqual((status(f), f.item), (rules.PASSED, 'Printing ("Print dashboards and reports")'))

    def test_new_setting_is_a_note_or_a_failure(self):
        f = row(judge(), BASE, "ServicePrincipalAccessFabricApis")
        self.assertEqual((status(f), f.note_codes), (rules.PASSED, ("new_setting",)))
        self.assertIn("new since the baseline (Microsoft added it, or the baseline is older than it): enabled", f.notes)
        f = row(judge(new_settings="fail"), BASE, "ServicePrincipalAccessFabricApis")
        self.assertEqual((status(f), f.codes), (rules.FAILED, ("new_setting",)))

    def test_removed_setting_is_counted_once_on_a_tenant_row(self):
        f = row(judge(), BASE, None)
        self.assertEqual((status(f), f.note_codes), (rules.PASSED, ("removed_settings",)))
        self.assertEqual(f.notes, ("1 setting in the baseline isn't returned any more (RetiredPreviewSetting)",))
        f = row(judge(removed_settings="fail"), BASE, None)
        self.assertEqual((status(f), f.codes), (rules.FAILED, ("removed_settings",)))

    def test_unchanged_baseline_passes_everything(self):
        same = dict(BASELINE, settings=copy.deepcopy(CAPTURE["data"]["tenant_settings"]))
        r = judge(baseline=same)
        self.assertTrue(all(status(x) == rules.PASSED and not x.notes for x in r.rows if x.rule_id == BASE))
        self.assertEqual((r.new_settings, r.removed_settings), (0, 0))
        self.assertFalse(any(x.kind == "tenant" for x in r.rows if x.rule_id == BASE))

    def test_printing_off_then_on_again(self):
        """The owner's test c: Printing on in the baseline; off is 1 changed, on again is 0 changed."""
        on = dict(BASELINE, settings=copy.deepcopy(CAPTURE["data"]["tenant_settings"]))
        off = edited(lambda s: setting(s, "Printing").update(enabled=False))
        changed = [x for x in judge(off, baseline=on).rows if x.rule_id == BASE and status(x) == rules.FAILED]
        self.assertEqual([(x.item.split(" ")[0], x.result.problems) for x in changed],
                         [("Printing", ("changed since the baseline: enabled true -> false",))])
        self.assertEqual([x for x in judge(baseline=on).rows if status(x) == rules.FAILED and x.rule_id == BASE], [])


class Changes(unittest.TestCase):
    """tenant_rules.changes, one kind at a time."""

    BEFORE = {"settingName": "S", "title": "T", "enabled": True, "canSpecifySecurityGroups": True,
              "enabledSecurityGroups": [{"graphId": "g1", "name": "A"}, {"graphId": "g2", "name": "B"}],
              "delegateToCapacity": False, "delegateToDomain": False, "delegateToWorkspace": False,
              "tenantSettingGroup": "ExportAndSharing",
              "properties": [{"name": "MaxRows", "type": "Integer", "value": "10"},
                             {"name": "Note", "type": "FreeText", "value": PLANTED_TEXT}]}

    def changed(self, **after) -> list[tuple[str, str]]:
        return tr.changes(self.BEFORE, {**copy.deepcopy(self.BEFORE), **after})

    def test_nothing_and_title_only(self):
        self.assertEqual(self.changed(), [])
        self.assertEqual(self.changed(title="Reworded"), [])

    def test_enabled_and_scope(self):
        self.assertEqual(self.changed(enabled=False), [("enabled true -> false", "changed_enabled")])
        self.assertEqual(self.changed(enabledSecurityGroups=[]),
                         [("scope 2 security groups -> the whole organization", "changed_scope")])
        self.assertEqual(self.changed(enabledSecurityGroups=[{"graphId": "g1"}, {"graphId": "g3"}]),
                         [("security groups changed (2 -> 2)", "changed_groups")])
        self.assertEqual(self.changed(enabledSecurityGroups=[{"graphId": "g2"}, {"graphId": "g1"}]), [])   # order

    def test_excluded_groups(self):
        self.assertEqual(self.changed(excludedSecurityGroups=[{"graphId": "x"}]),
                         [("excluded security groups 0 -> 1", "changed_excluded")])

    def test_can_specify_delegation_and_group(self):
        self.assertEqual(self.changed(canSpecifySecurityGroups=False),
                         [("can be limited to security groups: yes -> no", "changed_can_specify")])
        self.assertEqual(self.changed(delegateToCapacity=True, delegateToDomain=None),
                         [("capacity admins may override it: no -> yes", "changed_delegation"),
                          ("domain admins may override it: no -> not given", "changed_delegation")])
        self.assertEqual(self.changed(tenantSettingGroup="DeveloperSettings"),
                         [("moved to another settings group (ExportAndSharing -> DeveloperSettings)",
                           "changed_settings_group")])

    def test_properties(self):
        props = copy.deepcopy(self.BEFORE["properties"])
        props[0]["value"], props[1]["value"] = "20", "another text"
        self.assertEqual(self.changed(properties=props),
                         [("property MaxRows 10 -> 20", "changed_property"),
                          ("property Note changed (value not shown)", "changed_property")])
        kept = copy.deepcopy(self.BEFORE["properties"][:1])
        self.assertEqual(self.changed(properties=kept + [{"name": "New", "type": "Boolean", "value": "true"}]),
                         [("property New added", "changed_property"), ("property Note removed", "changed_property")])
        typed = copy.deepcopy(self.BEFORE["properties"])
        typed[0]["type"] = "FreeText"
        self.assertEqual(self.changed(properties=typed), [("property MaxRows type Integer -> FreeText",
                                                           "changed_property")])

    def test_never_shows_a_group_or_a_restricted_value(self):
        before = dict(self.BEFORE, enabledSecurityGroups=[{"graphId": PLANTED_ID, "name": PLANTED_GROUP}])
        after = dict(copy.deepcopy(self.BEFORE), properties=[{"name": "Note", "type": "FreeText", "value": PLANTED_URL},
                                                             {"name": "MaxRows", "type": "Integer", "value": "x" * 30}])
        text = json.dumps(tr.changes(before, after))
        for planted in (PLANTED_GROUP, PLANTED_ID, PLANTED_TEXT, PLANTED_URL, "x" * 30):
            self.assertNotIn(planted, text)


# ---------------------------------------------------------------- R-083: the rulebook

class Rulebook(unittest.TestCase):

    def one(self, e: tr.Expectation, saved: dict | None = None) -> tr.Row:
        return row(judge(saved, expected=(e,)), SET, e.setting)

    def test_fixture_rows(self):
        r = judge()
        self.assertEqual([(x.item.split(" ")[0], status(x), x.codes) for x in r.rows if x.rule_id == SET],
                         [("PublishToWeb", rules.FAILED, ("enabled",)), ("ExportToExcelSetting", rules.PASSED, ()),
                          ("CertifyDatasets", rules.FAILED, ("delegation_workspace",))])
        self.assertEqual(row(r, SET, "PublishToWeb").result.problems,
                         ("enabled for the whole organization (the rulebook expects it off)",))
        self.assertEqual(row(r, SET, "CertifyDatasets").result.problems,
                         ("workspace admins may override it (delegation not allowed by the rulebook)",))

    def test_on_and_off(self):
        self.assertEqual(status(self.one(tr.Expectation("ExternalSharingV2", False))), rules.PASSED)
        f = self.one(tr.Expectation("ExternalSharingV2", True))
        self.assertEqual((f.result.problems, f.codes), (("off (the rulebook expects it on)",), ("disabled",)))
        f = self.one(tr.Expectation("ExportToExcelSetting", False))
        self.assertEqual(f.result.problems, ("enabled for 2 security groups (the rulebook expects it off)",))

    def test_scope(self):
        f = self.one(tr.Expectation("PublishToWeb", True, scope="specific_groups"))
        self.assertEqual(f.codes, ("whole_organization",))
        f = self.one(tr.Expectation("ExportToExcelSetting", True, scope="whole_organization"))
        self.assertEqual(f.result.problems, ("enabled for 2 security groups only (the rulebook expects the whole "
                                             "organization)",))
        self.assertEqual(status(self.one(tr.Expectation("PublishToWeb", True, scope="any"))), rules.PASSED)

    def test_excluded_groups(self):
        f = self.one(tr.Expectation("Printing", True, excluded_groups="not_allowed"))
        self.assertEqual((f.result.problems, f.codes), (("excludes 1 security group (not allowed by the rulebook)",),
                                                        ("excluded_groups",)))
        self.assertEqual(status(self.one(tr.Expectation("Printing", True))), rules.PASSED)

    def test_delegation(self):
        f = self.one(tr.Expectation("ExportRowLimitSetting", True, delegation=(("capacity", False),)))
        self.assertEqual(f.codes, ("delegation_capacity",))
        self.assertEqual(status(self.one(tr.Expectation("ExportRowLimitSetting", True,
                                                        delegation=(("capacity", True),)))), rules.PASSED)
        gone = edited(lambda s: setting(s, "ExportRowLimitSetting").pop("delegateToDomain"))
        f = self.one(tr.Expectation("ExportRowLimitSetting", True, delegation=(("domain", False),)), gone)
        self.assertEqual((status(f), f.codes), (rules.NOT_CHECKED, ("delegation_unknown",)))

    def test_a_setting_the_tenant_doesnt_return_is_not_checked(self):
        f = self.one(tr.Expectation("TenantSettingThatDoesNotExist", False))
        self.assertEqual((status(f), f.codes), (rules.NOT_CHECKED, ("setting_not_returned",)))
        self.assertEqual(f.result.not_checked, ("the tenant doesn't return this setting",))

    def test_empty_rulebook_is_nothing_to_check(self):
        r = sr.evaluate(None, "fixture", replace(BOOK, tenant=replace(BOOK.tenant, expected=())), SOON,
                        tr.TenantInput("fixture", CAPTURE, BASELINE))
        self.assertEqual(r.of(SET), [])
        self.assertEqual(sr.rule_line(r, SET), "service.tenant.settings (R-083): nothing to check (the rulebook names "
                                               "no tenant settings (service_rules.tenant_settings.expected is empty))")

    def test_unreadable_answers_are_not_checked(self):
        f = self.one(tr.Expectation("PublishToWeb", False), edited(lambda s: setting(s, "PublishToWeb").update(
            enabled="yes")))
        self.assertEqual((status(f), f.codes), (rules.NOT_CHECKED, ("unreadable",)))
        twice = edited(lambda s: s["data"]["tenant_settings"].append(copy.deepcopy(setting(s, "PublishToWeb"))))
        f = self.one(tr.Expectation("PublishToWeb", False), twice)
        self.assertEqual((status(f), f.codes), (rules.NOT_CHECKED, ("listed_twice",)))

    def test_a_check_that_raises_fails_without_its_message(self):
        with mock.patch.object(tr, "judge_expectation", side_effect=ValueError(PLANTED_TEXT)):
            f = row(judge(), SET, "PublishToWeb")
        self.assertEqual((status(f), f.codes), (rules.FAILED, ("check_error",)))
        self.assertNotIn(PLANTED_TEXT, json.dumps(f.result.problems))


# ---------------------------------------------------------------- not checked, never a quiet pass (plan section 11)

class NotChecked(unittest.TestCase):

    def only(self, report: tr.TenantReport, rule: str) -> tr.Row:
        found = [x for x in report.rows if x.rule_id == rule]
        self.assertEqual(len(found), 1, found)
        self.assertNotEqual(status(found[0]), rules.PASSED)
        return found[0]

    def both(self, report: tr.TenantReport, code: str, reason: str) -> None:
        for rule in (BASE, SET):
            f = self.only(report, rule)
            self.assertEqual((status(f), f.codes, f.kind), (rules.NOT_CHECKED, (code,), "tenant"))
            self.assertEqual(f.result.not_checked, (reason,))

    def test_adapter_none_and_no_capture(self):
        self.both(tr.evaluate(tr.TenantInput("none"), BOOK.tenant, SOON, BOOK.enabled), "no_adapter",
                  "no Service scanner configured (adapters.service_scanner is none)")
        self.both(tr.evaluate(tr.TenantInput("fixture"), BOOK.tenant, SOON, BOOK.enabled), "no_capture",
                  "no tenant capture yet: run python scripts/scan_service.py --tenant")
        self.both(tr.evaluate(tr.TenantInput(tr.REAL), BOOK.tenant, SOON, BOOK.enabled), "no_capture",
                  "no tenant capture yet: run python scripts/scan_service.py --tenant --live")

    def test_part_missing_or_not_requested(self):
        missing = edited(lambda s: (s["parts"].update(tenant_settings={"state": "missing", "reason": "403 on "
                                                                       "tenantSettings"}),
                                    s["data"].pop("tenant_settings")))
        self.both(judge(missing), "part_missing", "the tenant capture's tenant settings part is missing: 403 on "
                                                  "tenantSettings")
        off = capture(requested={**{p: True for p in tc.PARTS}, "tenant_settings": False})
        self.both(judge(off), "part_not_requested", "the tenant capture's tenant settings part is missing: not "
                                                    "requested (tenant_capture.tenant_settings is false)")

    def test_partial_part_judges_what_it_has(self):
        def partial(s):
            s["parts"]["tenant_settings"] = {"state": "partial", "pages": 50, "reason": "stopped after 50 pages"}
            s["data"]["tenant_settings"] = [x for x in s["data"]["tenant_settings"] if x["settingName"] != "PublishToWeb"]
        r = judge(edited(partial))
        f = row(r, SET, "PublishToWeb")
        self.assertEqual((status(f), f.codes), (rules.NOT_CHECKED, ("part_partial",)))
        self.assertEqual(status(row(r, SET, "ExportToExcelSetting")), rules.PASSED)
        f = row(r, BASE, None)                         # baseline settings not returned can't be told from removed
        self.assertEqual((status(f), f.codes), (rules.NOT_CHECKED, ("part_partial",)))
        self.assertIsNone(r.removed_settings)
        self.assertIn("not worked out", tr.header_lines(r)[-1])

    def test_old_capture_and_a_named_one_judged_as_of_its_own_time(self):
        late = T0 + dt.timedelta(hours=BOOK.tenant.max_age_hours + 1)
        self.both(judge(now=late), "capture_old", "the newest tenant capture is from 2026-12-14T10:00:00Z, older than "
                                                  "tenant_capture.max_age_hours (168): capture again")
        r = judge(now=late, named=True)
        self.assertEqual(row(r, SET, "ExportToExcelSetting").result.status, rules.PASSED)
        self.assertEqual(r.judged_as_of, "2026-12-14T10:00:00Z")
        self.assertIn("judged as of 2026-12-14, not today", tr.header_lines(r)[0])
        self.both(judge(edited(lambda s: (s.update(server_started_at=None, started_at="later")))),
                  "capture_time_unknown", "the tenant capture doesn't say when it was taken: capture again")

    def test_no_baseline_another_tenants_or_an_unreadable_one(self):
        f = self.only(judge(baseline=None), BASE)
        self.assertEqual((f.codes, f.result.not_checked), (("no_baseline",), (
            "no tenant settings baseline: set one with python scripts/scan_service.py --tenant --set-baseline",)))
        f = self.only(judge(baseline=dict(BASELINE, tenant_key="000000000000")), BASE)
        self.assertEqual(f.codes, ("baseline_other_tenant",))
        inp = tr.TenantInput("fixture", CAPTURE, None, baseline_problem="the baseline file is not valid JSON (x)")
        f = self.only(tr.evaluate(inp, BOOK.tenant, SOON, BOOK.enabled), BASE)
        self.assertEqual(f.codes, ("baseline_unreadable",))
        self.assertEqual(status(row(judge(baseline=None), SET, "ExportToExcelSetting")), rules.PASSED)   # unaffected

    def test_switched_off(self):
        r = tr.evaluate(tr.TenantInput("fixture", CAPTURE, BASELINE), BOOK.tenant, SOON,
                        {**BOOK.enabled, BASE: False, SET: False}, switches=sr.SETTING)
        f = self.only(r, BASE)
        self.assertEqual(f.result.not_checked, ("switched off in the rulebook (service_rules.tenant_settings.baseline."
                                                "enabled is false)",))
        self.assertEqual(self.only(r, SET).codes, ("switched_off",))

    def test_no_capture_and_an_empty_rulebook_gives_no_settings_row(self):
        r = tr.evaluate(tr.TenantInput("fixture"), replace(BOOK.tenant, expected=()), SOON, BOOK.enabled)
        self.assertEqual([x.rule_id for x in r.rows], [BASE])


# ---------------------------------------------------------------- the runner, the lines and what is never shown

class Runner(unittest.TestCase):

    def report(self, **kw) -> sr.RulesReport:
        return sr.evaluate(None, "fixture", BOOK, SOON, tr.TenantInput("fixture", kw.get("capture", CAPTURE), BASELINE))

    def test_tenant_rules_run_when_the_scan_cant(self):
        r = self.report()
        self.assertIn("not checked: no saved Power BI Service scan yet", sr.rule_line(r, sr.HAS_ROLE))
        self.assertEqual(sr.rule_line(r, BASE), "service.tenant.baseline (R-070): settings: 4 passed, 5 failed; "
                                                "tenant: 1 passed")
        self.assertEqual(sr.rule_line(r, SET), "service.tenant.settings (R-083): settings: 1 passed, 2 failed")
        self.assertEqual(r.overall.status, rules.FAILED)          # a scan that can't run never hides a failure

    def test_report_lines_name_settings_and_count_groups_only(self):
        def plant(s):
            x = setting(s, "ExportToExcelSetting")
            x["enabledSecurityGroups"].append({"graphId": PLANTED_ID, "name": PLANTED_GROUP})
            setting(s, "HelpLinkSetting")["properties"] += [{"name": "P1", "type": "FreeText", "value": PLANTED_TEXT},
                                                            {"name": "P2", "type": "Url", "value": PLANTED_URL}]
        text = "\n".join(sr.report_lines(self.report(capture=edited(plant)), where=True))
        self.assertIn("scope 1 security group -> 3 security groups", text)
        self.assertIn("property P1 added", text)
        for planted in (PLANTED_GROUP, PLANTED_ID, PLANTED_TEXT, PLANTED_URL, "Finance Team", "Certifiers",
                        "data-help@contoso.example", "00000000-0000-4000-8000-000000000301"):
            self.assertNotIn(planted, text)

    def test_a_title_with_a_person_inside_isnt_shown(self):
        c = edited(lambda s: setting(s, "PublishToWeb").update(title="Ask jordan@contoso.example"))
        f = row(judge(c), SET, "PublishToWeb")
        self.assertEqual(f.item, "PublishToWeb")

    def test_same_results_twice_and_from_a_fresh_read(self):
        first, second = self.report(), self.report(capture=json.loads(json.dumps(CAPTURE)))
        self.assertEqual(sr.expected_rows(first), sr.expected_rows(second))
        self.assertEqual(sr.report_lines(first), sr.report_lines(second))

    def test_fixture_capture_defaults(self):
        self.assertTrue(sr.capture_matches_fixture_defaults(CAPTURE))
        self.assertFalse(sr.capture_matches_fixture_defaults(capture(requested={**{p: True for p in tc.PARTS},
                                                                                "gateways": False})))
        self.assertFalse(sr.capture_matches_fixture_defaults(dict(CAPTURE, adapter=tr.REAL)))
        self.assertFalse(sr.capture_matches_fixture_defaults(None))


# ---------------------------------------------------------------- settings

class Settings(ScanProject):
    """service_rules.tenant_settings: the demo, the template and what load refuses."""

    def problems(self, dotted: str, value) -> list[str]:
        support.settings_edit.set_value(self.project.settings, dotted, value)
        return [p for p in settings_problems(self.project.settings, self.project) if p.startswith("service_rules")]

    def test_demo_and_template(self):
        block = load_setting(self.project, "service_rules.tenant_settings")
        self.assertEqual(block["baseline"], {"enabled": True, "new_settings": "note", "removed_settings": "note"})
        self.assertEqual([e["setting"] for e in block["expected"]], ["PublishToWeb", "ExportToExcelSetting",
                                                                     "CertifyDatasets"])
        import shutil
        shutil.copy2(self.project.settings_template, self.project.settings)
        self.assertEqual(load_setting(self.project, "service_rules.tenant_settings.expected"), [])
        self.assertEqual(sr.load_rulebook(self.project).tenant.expected, ())

    def test_refused(self):
        x = "service_rules.tenant_settings.expected"
        cases = [
            ([{"setting": "Publish To Web", "enabled": False}], "must be Microsoft's settingName"),
            ([{"setting": "A", "enabled": False}, {"setting": "a", "enabled": True}], "is listed twice"),
            ([{"setting": "A", "enabled": "no"}], "enabled: must be true or false"),
            ([{"setting": "A"}], "enabled: missing"),
            ([{"enabled": True}], "setting: missing"),
            ([{"setting": "A", "enabled": False, "scope": "any"}], "only goes with enabled: true"),
            ([{"setting": "A", "enabled": False, "excluded_groups": "allowed"}], "only goes with enabled: true"),
            ([{"setting": "A", "enabled": True, "scope": "everyone"}], "must be one of whole_organization"),
            ([{"setting": "A", "enabled": True, "excluded_groups": "maybe"}], "must be one of allowed, not_allowed"),
            ([{"setting": "A", "enabled": True, "value": 3}], "unknown key value"),
            ([{"setting": "A", "enabled": True, "delegation": {"tenant": False}}], "unknown key tenant"),
            ([{"setting": "A", "enabled": True, "delegation": {"workspace": "no"}}], "must be true or false"),
            ([{"setting": "A", "enabled": True, "delegation": {}}], "must be a map of capacity"),
            ([{"setting": f"S{i}", "enabled": True} for i in range(501)], "at most 500"),
            ("PublishToWeb", "must be a list"),
        ]
        original = self.project.settings.read_bytes()
        for value, words in cases:
            with self.subTest(words=words):
                self.project.settings.write_bytes(original)
                found = self.problems(x, value)
                self.assertTrue(any(words in p for p in found), found)
        for dotted, value, words in (("service_rules.tenant_settings.baseline.new_settings", "pass", "note, fail"),
                                     ("service_rules.tenant_settings.baseline.removed_settings", 1, "note, fail"),
                                     ("service_rules.tenant_settings.baseline.enabled", "yes", "true or false")):
            self.project.settings.write_bytes(original)
            self.assertTrue(any(words in p for p in self.problems(dotted, value)))

    def test_allowed(self):
        x = "service_rules.tenant_settings.expected"
        original = self.project.settings.read_bytes()
        for value in ([], [{"setting": "CertifyDatasets", "enabled": True, "scope": "any",
                            "excluded_groups": "not_allowed", "delegation": {"capacity": True}}],
                      [{"setting": "PublishToWeb", "enabled": False, "delegation": {"workspace": False}}]):
            self.project.settings.write_bytes(original)
            self.assertEqual(self.problems(x, value), [])


# ---------------------------------------------------------------- the baseline file and the commands

def real_capture(project: Project, started: dt.datetime, printing: bool = True, tenant_key: str = "a1b2c3d4e5f6",
                 **changes) -> str:
    """A made-up capture saved as if from the real adapter (no network), with Printing on or off."""
    record = capture(started)
    record.update(adapter=tr.REAL, stand_in=False, tenant_key=tenant_key, **changes)
    setting(record, "Printing")["enabled"] = printing
    record.pop("run_id")
    tc.save(project, record)
    return record["run_id"]


class BaselineFile(ScanProject):

    def test_set_from_a_real_capture_keeps_the_previous_and_protects_its_run(self):
        first = real_capture(self.project, T0)
        record, path = tr.set_baseline(self.project, first, tr.REAL)
        self.assertEqual((record["run_id"], len(record["settings"])), (first, 9))
        self.assertEqual(path, self.project.root / "scans" / "tenant" / "baseline.json")
        self.assertTrue(scan_store.is_git_ignored(self.project, path))
        second = real_capture(self.project, T0 + dt.timedelta(minutes=5))
        tr.set_baseline(self.project, second[-6:], tr.REAL)            # the last six characters are enough
        self.assertEqual(json.loads(path.with_name("baseline.previous.json").read_text(encoding="utf-8"))["run_id"],
                         first)
        self.assertEqual(sorted(tr.protected_runs(self.project)), sorted([first, second]))
        for n in range(3):
            real_capture(self.project, T0 + dt.timedelta(hours=1, minutes=n))
        tc.prune(self.project, 1, protect=tr.protected_runs(self.project))
        self.assertIn(first, tc.runs(self.project))
        self.assertIn(second, tc.runs(self.project))
        self.assertEqual(tc.runs(self.project)[1:], [second, first])          # keep 1: the newest, and these two
        self.assertNotIn("baseline", " ".join(tc.runs(self.project)))   # never listed as a capture

    def test_newest_real_capture_with_settings_present_by_default(self):
        good = real_capture(self.project, T0)
        real_capture(self.project, T0 + dt.timedelta(minutes=5),
                     parts={**CAPTURE["parts"], "tenant_settings": {"state": "missing", "reason": "403"}})
        record, _ = tr.set_baseline(self.project, None, tr.REAL)
        self.assertEqual(record["run_id"], good)

    def test_refused(self):
        tc.save(self.project, capture(T0))
        fixture_run = tc.runs(self.project)[0]
        partial = real_capture(self.project, T0 + dt.timedelta(minutes=1),
                               parts={**CAPTURE["parts"], "tenant_settings": {"state": "partial", "pages": 50,
                                                                              "reason": "stopped after 50 pages"}})
        cases = ((fixture_run, tr.REAL, "the fixture's baseline is committed"),
                 (None, "fixture", "a baseline is set from a real tenant's capture"),
                 (partial, tr.REAL, "tenant settings part is partial (stopped after 50 pages)"),
                 (None, tr.REAL, "no saved real-tenant capture has its tenant settings part present"))
        for run_id, adapter, words in cases:
            with self.subTest(words=words), self.assertRaises(tr.BaselineError) as raised:
                tr.set_baseline(self.project, run_id, adapter)
            self.assertIn(words, str(raised.exception))
        good = real_capture(self.project, T0 + dt.timedelta(minutes=2))
        with mock.patch.object(scan_store, "is_git_ignored", return_value=False), \
                self.assertRaises(tr.BaselineError):
            tr.set_baseline(self.project, good, tr.REAL)
        self.assertFalse((self.project.root / "scans" / "tenant" / "baseline.json").exists())

    def test_resolve_capture(self):
        run = real_capture(self.project, T0)
        self.assertEqual(tr.resolve_capture(self.project, run[-6:]), run)
        self.assertEqual(tr.resolve_capture(self.project, run), run)
        for bad, words in (("zzzzzz", "not a run ID"), ("abcdef", "no saved capture ends in abcdef")):
            with self.assertRaises(scan_store.ScanStoreError) as raised:
                tr.resolve_capture(self.project, bad)
            self.assertIn(words, str(raised.exception))
        with mock.patch.object(tc, "runs", return_value=[run, run.replace("2026", "2025", 1)]), \
                self.assertRaises(scan_store.ScanStoreError) as raised:
            tr.resolve_capture(self.project, run[-6:])
        self.assertIn("2 saved captures end in", str(raised.exception))

    def test_unreadable_baseline(self):
        path = self.project.root / "scans" / "tenant" / "baseline.json"
        path.parent.mkdir(parents=True)
        path.write_text("{not json", encoding="utf-8")
        inp = tr.load_input(self.project, tr.REAL)
        self.assertIn("not valid JSON", inp.baseline_problem)
        path.write_text(json.dumps({"baseline_format": 9, "settings": []}), encoding="utf-8")
        self.assertIn("isn't a baseline", tr.load_input(self.project, tr.REAL).baseline_problem)


class Command(ScanProject):
    """scan_service.py --tenant --set-baseline and --rules --tenant-run on a throwaway project: no network."""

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

    def test_replay_of_the_printing_test(self):
        """Test c's shape: a baseline with Printing on; two captures with it off; one with it on again."""
        base = real_capture(self.project, T0)
        off1 = real_capture(self.project, T0 + dt.timedelta(minutes=20), printing=False)
        off2 = real_capture(self.project, T0 + dt.timedelta(minutes=40), printing=False)
        on = real_capture(self.project, T0 + dt.timedelta(minutes=60))
        code, out, err = self.run_main("--tenant", "--set-baseline", base[-6:])
        self.assertEqual(code, 0, err)
        self.assertIn(f"Tenant settings baseline set from capture {base}", out)
        self.assertIn("9 settings", out)
        for run, line in ((off1, "settings: 8 passed, 1 failed"), (off2, "settings: 8 passed, 1 failed"),
                          (on, "settings: 9 passed")):
            code, out, err = self.run_main("--rules", "--tenant-run", run[-6:])
            self.assertEqual(code, 0, err)
            self.assertIn(f"service.tenant.baseline (R-070): {line}", out)
            self.assertIn(f"Tenant settings rules on capture {run} (powerbi_admin_api, complete;", out)
            self.assertIn("judged as of 2026-12-14, not today", out)
            self.assertIn("Settings new since the baseline: 0. Settings in the baseline not returned any more: 0", out)
        code, out, _ = self.run_main("--rules", "--tenant-run", off1[-6:])
        self.assertIn('Printing ("Print dashboards and reports"): changed since the baseline: enabled true -> false',
                      out)

    def test_set_baseline_refuses_the_fixture_and_options_go_with_their_command(self):
        self.run_main("--tenant")
        code, _, err = self.run_main("--tenant", "--set-baseline")
        self.assertEqual(code, 1)
        self.assertIn("No baseline was set: a baseline is set from a real tenant's capture", err)
        self.assertEqual(self.run_main("--set-baseline")[0], 1)
        code, _, err = self.run_main("--tenant-run", "abcdef")
        self.assertEqual(code, 1)
        self.assertIn("--tenant-run go with --rules", err)
        code, _, err = self.run_main("--tenant", "--rules", "--tenant-run", "abcdef")
        self.assertEqual(code, 1)

    def test_tenant_run_shows_only_the_tenant_rules(self):
        """A fixture scan and a real capture are never printed or rolled up as one tenant."""
        self.run_main()                                              # a fixture scan is there
        base = real_capture(self.project, T0)
        off = real_capture(self.project, T0 + dt.timedelta(minutes=20), printing=False)
        self.assertEqual(self.run_main("--tenant", "--set-baseline", base[-6:])[0], 0)
        code, out, err = self.run_main("--rules", "--tenant-run", off[-6:])
        self.assertEqual(code, 0, err)
        lines = out.splitlines()
        self.assertTrue(lines[0].startswith("Tenant capture rules only (--tenant-run): the Service rules on a scan "
                                            "are not run"))
        self.assertIn("Tenant capture rules: failed (1 reserved check not built: not counted)", lines)
        self.assertNotIn("Service rules on run", out)
        self.assertFalse([l for l in lines if l.startswith("Tenant: ")])
        for rule in ("service.rls.", "service.connections.environment", "service.connections.production_only",
                     "service.workspace.", "service.report."):
            with self.subTest(rule=rule):
                self.assertNotIn(rule, out)
        self.assertIn("service.tenant.baseline (R-070)", out)
        self.assertIn("service.tenant.settings (R-083)", out)
        self.assertNotIn("Models whose RLS flag", out)
        code, out, _ = self.run_main("--rules")                      # without --tenant-run: the usual report
        self.assertIn("Service rules on run", out)
        self.assertTrue([l for l in out.splitlines() if l.startswith("Tenant: ")])

    def test_tenant_run_goes_with_no_scan_run_and_no_expected_results(self):
        for args in (("--rules", "20261201T000000Z-fixture-abcdef", "--tenant-run", "abcdef"),
                     ("--rules", "--expect-fixture", "--tenant-run", "abcdef")):
            with self.subTest(args=args):
                code, _, err = self.run_main(*args)
                self.assertEqual(code, 1)
                self.assertIn("--tenant-run shows only the rules on a tenant capture", err)

    def test_rules_with_an_unknown_capture(self):
        code, _, err = self.run_main("--rules", "--tenant-run", "abcdef")
        self.assertEqual(code, 1)
        self.assertIn("no saved capture ends in abcdef", err)

    def test_the_fixture_reads_its_committed_baseline(self):
        self.run_main()
        self.run_main("--tenant")
        code, out, err = self.run_main("--rules", "--expect-fixture")
        self.assertEqual(code, 0, err)
        self.assertIn("Baseline: capture 20261201T090000Z-fixture-b0b0b0", out)
        self.assertIn("Results match fixtures/powerbi_service/contoso/expected_rules.json", out)
        self.assertFalse((self.project.root / "scans" / "tenant" / "baseline.json").exists())


if __name__ == "__main__":
    unittest.main()
