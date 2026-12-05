"""The organization settings file (governance/organization.yml) and its starter template (step 2a)."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest

from tests.support import ROOT, TempProject

from countersign_core import settings as S
from countersign_core.settings import MissingSettings, SettingsError, load_settings, settings_problems

DEMO = "governance/organization.yml"
TEMPLATE = "governance/templates/organization.yml"


class SettingsTest(TempProject):

    def problems(self) -> list[str]:
        with self.assertRaises(SettingsError) as raised:
            load_settings(self.project)
        return raised.exception.problems

    def assertProblem(self, fragment: str) -> list[str]:
        problems = self.problems()
        self.assertTrue(any(fragment in p for p in problems), f"{fragment!r} not in {problems}")
        return problems

    # 1
    def test_demo_file_loads_with_the_planned_values(self):
        s = load_settings(self.project)
        self.assertEqual(s.get("settings_version"), 1)
        self.assertEqual(s.get("adapters.identity"), "git_signers")
        self.assertEqual(s.get("adapters.ledger_store"), "jsonl")
        self.assertEqual(s.get("adapters.ai_providers"), ["claude", "gemini", "ollama"])
        self.assertEqual(s.get("adapters.semantic_model_platform"), "dbt")
        self.assertEqual(s.get("adapters.governance_catalog"), "none")
        self.assertEqual(s.get("adapters.source_systems"), [])
        self.assertEqual(s.get("toggles.separation_of_duties"), {"default": False, "per_model": {}})
        self.assertFalse(s.get("toggles.built_in_catalog"))
        self.assertEqual(s.get("conventions.metric_table"), {"name": None, "id_column": None})
        self.assertEqual(s.get("retention.backup_days"), 90)
        self.assertEqual((s.get("notices.naming_notice_every_days"), s.get("notices.admin_alert_after")), (7, 5))
        self.assertEqual(s.get("signing.allowed_roles"), ["Business Analyst", "Business Owner", "Product Owner"])
        self.assertEqual(s.get("sensitivity"), {        # moved from ai_policy.yml in step 8, values unchanged
            "max_sensitivity_sent": "internal", "unclassified_as": "confidential", "user_input_as": "public",
            "sample_values_allowed_for": ["public"], "public_only_providers": ["gemini"],
            "audience_ceilings": {"mcp_agent": "internal"}})

    # 2
    def test_starter_template_is_valid_and_allows_no_ai_provider(self):
        self.assertEqual(settings_problems(self.path(TEMPLATE), self.project), [])
        self.path(DEMO).write_text(self.path(TEMPLATE).read_text(encoding="utf-8"), encoding="utf-8")
        self.assertEqual(load_settings(self.project).get("adapters.ai_providers"), [])

    # 3
    def test_demo_and_template_have_the_same_keys(self):
        demo = load_settings(self.project)
        self.path(DEMO).write_text(self.path(TEMPLATE).read_text(encoding="utf-8"), encoding="utf-8")
        template = load_settings(self.project)
        self.assertEqual([p for p, _, _ in S.describe(demo)], [p for p, _, _ in S.describe(template)])
        self.assertEqual([p for p, _, _ in S.describe(demo)], S.keys())

    # 4
    def test_missing_file_names_the_template(self):
        self.path(DEMO).unlink()
        with self.assertRaises(MissingSettings) as raised:
            load_settings(self.project)
        message = str(raised.exception)
        self.assertIn("governance/organization.yml is missing", message)
        self.assertIn(r"Copy-Item governance\templates\organization.yml governance\organization.yml", message)

    # 5
    def test_missing_key_is_named_by_its_full_path(self):
        self.edit(DEMO, "  ledger_store: jsonl", "")
        self.edit(DEMO, "  admin_alert_after: 5", "")
        problems = self.problems()
        self.assertIn("adapters.ledger_store: missing", problems)
        self.assertIn("notices.admin_alert_after: missing", problems)

    # 6
    def test_unknown_key_is_named_with_a_suggestion(self):
        self.edit(DEMO, "  ledger_store: jsonl", "  ledger_stor: jsonl")
        problems = self.problems()
        self.assertIn("adapters.ledger_stor: unknown key (did you mean ledger_store?)", problems)
        self.assertIn("adapters.ledger_store: missing", problems)
        self.edit(DEMO, "settings_version: 1", "settings_version: 1\nextra_section: {}")
        self.assertProblem("extra_section: unknown key")

    # 7
    def test_duplicate_key_is_refused(self):
        self.edit(DEMO, "  built_in_catalog: false", "  built_in_catalog: false\n  built_in_catalog: false")
        self.assertProblem("'built_in_catalog' is written twice")

    # 8
    def test_wrong_types_are_caught(self):
        self.edit(DEMO, "backup_days: 90", 'backup_days: "90"')
        self.edit(DEMO, "admin_alert_after: 5", "admin_alert_after: true")
        self.edit(DEMO, "naming: {}", "naming: []")
        self.edit(DEMO, "emergency_admin_signing: false", "emergency_admin_signing: \"no\"")
        problems = self.problems()
        self.assertIn('retention.backup_days: must be a whole number of at least 1, found text "90"', problems)
        self.assertIn("notices.admin_alert_after: must be a whole number of at least 1, found true/false (true)", problems)
        self.assertTrue(any(p.startswith("conventions.naming: must be a map") for p in problems), problems)
        self.assertTrue(any(p.startswith("toggles.emergency_admin_signing: must be true or false") for p in problems), problems)

    # 9
    def test_unknown_adapter_is_refused(self):
        self.edit(DEMO, "identity: git_signers", "identity: git_signer")
        self.edit(DEMO, "ai_providers: [claude, gemini, ollama]", "ai_providers: [claude, gpt]")
        problems = self.problems()
        self.assertIn('adapters.identity: unknown adapter "git_signer"; built: git_signers', problems)
        self.assertIn('adapters.ai_providers: unknown provider "gpt"; choose from claude, gemini, ollama', problems)

    # 10
    def test_known_but_unbuilt_adapter_is_refused(self):
        self.edit(DEMO, "semantic_model_platform: dbt", "semantic_model_platform: power_bi")
        self.edit(DEMO, "ai_providers: [claude, gemini, ollama]", "ai_providers: [claude, azure_openai, claude]")
        self.edit(DEMO, "source_systems: []", "source_systems: [snowflake]")
        problems = self.problems()
        self.assertIn("adapters.semantic_model_platform: power_bi isn't built yet; must be dbt", problems)
        self.assertIn("adapters.ai_providers: azure_openai isn't built yet; choose from claude, gemini, ollama", problems)
        self.assertIn("adapters.ai_providers: lists claude more than once", problems)
        self.assertIn("adapters.source_systems: snowflake isn't built yet; must stay []", problems)

    # 11
    def test_unbuilt_toggle_off_its_default_is_refused(self):
        self.edit(DEMO, "separation_of_duties: {default: false, per_model: {}}",
                  "separation_of_duties: {default: true, per_model: {}}")
        self.edit(DEMO, "governed_renames: {default: false, per_model: {}}",
                  "governed_renames: {default: false, per_model: {fct_independent_expenditures: false}}")
        self.edit(DEMO, "built_in_catalog: false", "built_in_catalog: true")
        problems = self.problems()
        self.assertIn("toggles.separation_of_duties.default: separation of duties isn't built yet; it must stay false",
                      problems)
        self.assertIn("toggles.governed_renames.per_model: governed renames isn't built yet; per-model settings must stay {}",
                      problems)
        self.assertIn("toggles.built_in_catalog: the built-in catalog isn't built yet; it must stay false", problems)

    # 12
    def test_naming_patterns_must_compile(self):
        self.edit(DEMO, "naming: {}", "naming: {model: '^fct_[a-z_]+$', metric: '([a-z'}")
        problems = self.problems()
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith("conventions.naming.metric: not a valid regular expression"), problems)

    # 13
    def test_retention_and_notices_must_be_whole_numbers_of_at_least_one(self):
        self.edit(DEMO, "backup_days: 90", "backup_days: 0")
        self.edit(DEMO, "naming_notice_every_days: 7", "naming_notice_every_days: 2.5")
        problems = self.problems()
        self.assertIn("retention.backup_days: must be a whole number of at least 1, found a number (0)", problems)
        self.assertTrue(any(p.startswith("notices.naming_notice_every_days: must be a whole number") for p in problems))
        self.edit(DEMO, "backup_days: 0", "backup_days: 30")
        self.edit(DEMO, "naming_notice_every_days: 2.5", "naming_notice_every_days: 14")
        self.assertEqual(load_settings(self.project).get("retention.backup_days"), 30)   # recorded-only values may change

    # 14
    def test_every_problem_is_listed_in_one_run(self):
        self.edit(DEMO, "settings_version: 1", "settings_version: 2")
        self.edit(DEMO, "rubric: governance/rubric.yml", "rubric: ../rubric.yml")
        self.edit(DEMO, "governance_catalog: none", "governance_catalog: collibra")
        self.edit(DEMO, "role_names_to_ai: false", "role_names_to_ai: true")
        self.edit(DEMO, "catalog_attribute_map: {}", "catalog_attribute_map: {owner: maybe}")
        with self.assertRaises(SettingsError) as raised:
            load_settings(self.project)
        self.assertEqual(len(raised.exception.problems), 5, raised.exception.problems)
        self.assertIn("governance/organization.yml has 5 problems", str(raised.exception))

    # 15
    def test_check_settings_labels_each_setting_and_fails_on_a_bad_file(self):
        def run():
            env = {**os.environ, "COUNTERSIGN_ROOT": str(self.project.root), "PYTHONUTF8": "1"}
            return subprocess.run([sys.executable, str(ROOT / "scripts" / "check_settings.py")],
                                  capture_output=True, text=True, env=env)
        good = run()
        self.assertEqual(good.returncode, 0, good.stdout + good.stderr)
        self.assertIn(f"all {len(S.keys())} settings present and valid", good.stdout)
        self.assertRegex(good.stdout, r"adapters\.identity\s+git_signers\s+built; read from step 4")
        self.assertRegex(good.stdout, r"toggles\.built_in_catalog\s+false\s+not built: must stay false")
        self.assertRegex(good.stdout, r"retention\.backup_days\s+90\s+recorded only")
        self.assertIn("Starter template (governance/templates/organization.yml): valid", good.stdout)
        self.edit(TEMPLATE, "emergency_admin_signing: false", "emergency_admin_signing: true")
        bad = run()
        self.assertEqual(bad.returncode, 1, bad.stdout)
        self.assertIn("governance/templates/organization.yml has 1 problem(s)", bad.stdout)

    # 16 (step 4)
    def test_allowed_roles_must_be_a_list_of_known_roles_without_repeats(self):
        line = "allowed_roles: [Business Analyst, Business Owner, Product Owner]"
        cases = [("allowed_roles: Business Owner", "signing.allowed_roles: must be a list of roles, found text"),
                 ("allowed_roles: []", "signing.allowed_roles: is empty, so nobody could sign"),
                 ("allowed_roles: [Business Owner, Data Steward]",
                  'signing.allowed_roles: unknown role "Data Steward"; only Business Analyst, Business Owner, '
                  "Product Owner can ever sign"),
                 ("allowed_roles: [Business Owner, Business Owner]",
                  "signing.allowed_roles: lists Business Owner more than once")]
        for new, expected in cases:
            with self.subTest(new=new):
                self.edit(DEMO, line, new)
                self.assertProblem(expected)
                self.edit(DEMO, new, line)
        self.assertEqual(load_settings(self.project).get("signing.allowed_roles"),
                         ["Business Analyst", "Business Owner", "Product Owner"])

    # 17 (step 4)
    def test_template_lists_the_three_roles_and_check_settings_shows_them(self):
        self.path(DEMO).write_text(self.path(TEMPLATE).read_text(encoding="utf-8"), encoding="utf-8")
        self.assertEqual(load_settings(self.project).get("signing.allowed_roles"),
                         ["Business Analyst", "Business Owner", "Product Owner"])
        rows = {key: note for key, _, note in S.describe(load_settings(self.project))}
        self.assertEqual(rows["signing.allowed_roles"], "built; read by signing from step 4")

    # 18 (Connectors C1a)
    def test_demo_scans_the_fixture_with_every_option_and_keeps_30_runs(self):
        s = load_settings(self.project)
        self.assertEqual(s.get("adapters.service_scanner"), "fixture")
        self.assertEqual(s.get("service_scan"), {
            "lineage": True, "datasource_details": True, "dataset_schema": True, "dataset_expressions": True,
            "artifact_users": True, "exclude_personal_workspaces": True, "exclude_inactive_workspaces": True,
            "keep_runs": 30, "poll_seconds": 30, "batch_minutes": 30, "scans_in_flight": 16})

    # 19
    def test_template_scans_nothing_until_an_admin_picks_an_adapter(self):
        self.path(DEMO).write_text(self.path(TEMPLATE).read_text(encoding="utf-8"), encoding="utf-8")
        s = load_settings(self.project)
        self.assertEqual(s.get("adapters.service_scanner"), "none")
        self.assertEqual(s.get("service_scan.keep_runs"), 30)

    # 20
    def test_service_scanner_missing_unknown_or_unbuilt_is_refused(self):
        for line, expected in (
                ("", "adapters.service_scanner: missing"),
                ("  service_scanner: powerbi",
                 'adapters.service_scanner: unknown adapter "powerbi"; built: none, fixture, powerbi_admin_api'),
                ("  service_scanner: [fixture]", "adapters.service_scanner: must be one adapter name, found a list")):
            with self.subTest(line=line):
                self.edit(DEMO, "  service_scanner: fixture", line)
                self.assertIn(expected, self.problems())
                with self.assertRaises(SettingsError):
                    S.load_setting(self.project, "adapters.service_scanner")
                self.edit(DEMO, line, "  service_scanner: fixture") if line else self.edit(
                    DEMO, "  semantic_model_platform: dbt", "  service_scanner: fixture\n  semantic_model_platform: dbt")

    # 21
    def test_keep_runs_must_be_a_whole_number_from_1_to_1000(self):
        for bad in ("0", "1001", "2.5", "true", "thirty"):
            with self.subTest(bad=bad):
                self.edit(DEMO, "keep_runs: 30", f"keep_runs: {bad}")
                self.assertTrue(any(p.startswith("service_scan.keep_runs: must be a whole number from 1 to 1000")
                                    for p in self.problems()))
                self.edit(DEMO, f"keep_runs: {bad}", "keep_runs: 30")
        self.edit(DEMO, "keep_runs: 30", "")
        self.assertIn("service_scan.keep_runs: missing", self.problems())

    # 22
    def test_scan_options_must_be_true_or_false(self):
        self.edit(DEMO, "artifact_users: true", "artifact_users: yes please")
        self.edit(DEMO, "dataset_schema: true", "dataset_schema: 1")
        problems = self.problems()
        self.assertIn('service_scan.artifact_users: must be true or false, found text "yes please"', problems)
        self.assertIn("service_scan.dataset_schema: must be true or false, found a number (1)", problems)

    # 23 (Connectors C1b)
    def test_the_real_scanner_is_a_built_adapter(self):
        self.edit(DEMO, "  service_scanner: fixture", "  service_scanner: powerbi_admin_api")
        self.assertEqual(S.load_setting(self.project, "adapters.service_scanner"), "powerbi_admin_api")
        self.assertEqual(load_settings(self.project).get("adapters.service_scanner"), "powerbi_admin_api")

    def _range(self, key: str, good: str, low: int, high: int, bad: tuple[str, ...]) -> None:
        for value in bad:
            with self.subTest(key=key, value=value):
                self.edit(DEMO, f"{key}: {good}", f"{key}: {value}")
                self.assertTrue(any(p.startswith(f"service_scan.{key}: must be a whole number from {low} to {high}")
                                    for p in self.problems()), self.problems())
                self.edit(DEMO, f"{key}: {value}", f"{key}: {good}")
        self.edit(DEMO, f"{key}: {good}", "")
        self.assertIn(f"service_scan.{key}: missing", self.problems())

    # 24
    def test_poll_seconds_is_30_to_60(self):
        self._range("poll_seconds", "30", 30, 60, ("29", "61", "45.5", "true"))

    # 25
    def test_batch_minutes_is_5_to_120(self):
        self._range("batch_minutes", "30", 5, 120, ("4", "121", "thirty"))

    # 26
    def test_scans_in_flight_is_1_to_16(self):
        self._range("scans_in_flight", "16", 1, 16, ("0", "17", "8.0"))


if __name__ == "__main__":
    unittest.main()
