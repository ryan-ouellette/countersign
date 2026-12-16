"""The organization settings file (governance/organization.yml) and its starter template (step 2a)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

from tests.support import ROOT, TempProject, start_from_known_adapters

from countersign_core import settings as S
from countersign_core import settings_edit
from countersign_core.project import Project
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
        self.remove_setting("adapters.ledger_store")
        self.remove_setting("notices.admin_alert_after")
        problems = self.problems()
        self.assertIn("adapters.ledger_store: missing", problems)
        self.assertIn("notices.admin_alert_after: missing", problems)

    # 6
    def test_unknown_key_is_named_with_a_suggestion(self):
        settings_edit.rename_key(self.project.settings, "adapters.ledger_store", "ledger_stor")
        problems = self.problems()
        self.assertIn("adapters.ledger_stor: unknown key (did you mean ledger_store?)", problems)
        self.assertIn("adapters.ledger_store: missing", problems)
        settings_edit.add_top_level(self.project.settings, "extra_section", {})
        self.assertProblem("extra_section: unknown key")

    # 7
    def test_duplicate_key_is_refused(self):
        settings_edit.repeat_key(self.project.settings, "toggles.built_in_catalog")
        self.assertProblem("'built_in_catalog' is written twice")

    # 8
    def test_wrong_types_are_caught(self):
        self.set_setting("retention.backup_days", "90")
        self.set_setting("notices.admin_alert_after", True)
        self.set_setting("conventions.naming", [])
        self.set_setting("toggles.emergency_admin_signing", "no")
        problems = self.problems()
        self.assertIn('retention.backup_days: must be a whole number of at least 1, found text "90"', problems)
        self.assertIn("notices.admin_alert_after: must be a whole number of at least 1, found true/false (true)", problems)
        self.assertTrue(any(p.startswith("conventions.naming: must be a map") for p in problems), problems)
        self.assertTrue(any(p.startswith("toggles.emergency_admin_signing: must be true or false") for p in problems), problems)

    # 9
    def test_unknown_adapter_is_refused(self):
        self.set_setting("adapters.identity", "git_signer")
        self.set_setting("adapters.ai_providers", ["claude", "gpt"])
        problems = self.problems()
        self.assertIn('adapters.identity: unknown adapter "git_signer"; built: git_signers', problems)
        self.assertIn('adapters.ai_providers: unknown provider "gpt"; choose from claude, gemini, ollama', problems)

    # 10
    def test_known_but_unbuilt_adapter_is_refused(self):
        self.set_setting("adapters.semantic_model_platform", "power_bi")
        self.set_setting("adapters.ai_providers", ["claude", "azure_openai", "claude"])
        self.set_setting("adapters.source_systems", ["snowflake"])
        problems = self.problems()
        self.assertIn("adapters.semantic_model_platform: power_bi isn't built yet; must be dbt", problems)
        self.assertIn("adapters.ai_providers: azure_openai isn't built yet; choose from claude, gemini, ollama", problems)
        self.assertIn("adapters.ai_providers: lists claude more than once", problems)
        self.assertIn("adapters.source_systems: snowflake isn't built yet; must stay []", problems)

    # 11
    def test_unbuilt_toggle_off_its_default_is_refused(self):
        self.set_setting("toggles.separation_of_duties.default", True)
        self.set_setting("toggles.governed_renames.per_model", {"fct_independent_expenditures": False})
        self.set_setting("toggles.built_in_catalog", True)
        problems = self.problems()
        self.assertIn("toggles.separation_of_duties.default: separation of duties isn't built yet; it must stay false",
                      problems)
        self.assertIn("toggles.governed_renames.per_model: governed renames isn't built yet; per-model settings must stay {}",
                      problems)
        self.assertIn("toggles.built_in_catalog: the built-in catalog isn't built yet; it must stay false", problems)

    # 12
    def test_naming_patterns_must_compile(self):
        self.set_setting("conventions.naming", {"model": "^fct_[a-z_]+$", "metric": "([a-z"})
        problems = self.problems()
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith("conventions.naming.metric: not a valid regular expression"), problems)

    # 13
    def test_retention_and_notices_must_be_whole_numbers_of_at_least_one(self):
        self.set_setting("retention.backup_days", 0)
        self.set_setting("notices.naming_notice_every_days", 2.5)
        problems = self.problems()
        self.assertIn("retention.backup_days: must be a whole number of at least 1, found a number (0)", problems)
        self.assertTrue(any(p.startswith("notices.naming_notice_every_days: must be a whole number") for p in problems))
        self.set_setting("retention.backup_days", 30)
        self.set_setting("notices.naming_notice_every_days", 14)
        self.assertEqual(load_settings(self.project).get("retention.backup_days"), 30)   # recorded-only values may change

    # 14
    def test_every_problem_is_listed_in_one_run(self):
        self.set_setting("settings_version", 2)
        self.set_setting("files.rubric", "../rubric.yml")
        self.set_setting("adapters.governance_catalog", "collibra")
        self.set_setting("toggles.role_names_to_ai", True)
        self.set_setting("conventions.catalog_attribute_map", {"owner": "maybe"})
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
        settings_edit.set_value(self.path(TEMPLATE), "toggles.emergency_admin_signing", True)
        bad = run()
        self.assertEqual(bad.returncode, 1, bad.stdout)
        self.assertIn("governance/templates/organization.yml has 1 problem(s)", bad.stdout)

    # 16 (step 4)
    def test_allowed_roles_must_be_a_list_of_known_roles_without_repeats(self):
        good = ["Business Analyst", "Business Owner", "Product Owner"]
        cases = [("Business Owner", "signing.allowed_roles: must be a list of roles, found text"),
                 ([], "signing.allowed_roles: is empty, so nobody could sign"),
                 (["Business Owner", "Data Steward"],
                  'signing.allowed_roles: unknown role "Data Steward"; only Business Analyst, Business Owner, '
                  "Product Owner can ever sign"),
                 (["Business Owner", "Business Owner"],
                  "signing.allowed_roles: lists Business Owner more than once")]
        for new, expected in cases:
            with self.subTest(new=new):
                self.set_setting("signing.allowed_roles", new)
                self.assertProblem(expected)
                self.set_setting("signing.allowed_roles", good)
        self.assertEqual(load_settings(self.project).get("signing.allowed_roles"),
                         ["Business Analyst", "Business Owner", "Product Owner"])

    # 17 (step 4)
    def test_template_lists_the_three_roles_and_check_settings_shows_them(self):
        self.path(DEMO).write_text(self.path(TEMPLATE).read_text(encoding="utf-8"), encoding="utf-8")
        self.assertEqual(load_settings(self.project).get("signing.allowed_roles"),
                         ["Business Analyst", "Business Owner", "Product Owner"])
        rows = {key: note for key, _, note in S.describe(load_settings(self.project))}
        self.assertEqual(rows["signing.allowed_roles"], "built; read by signing from step 4")

    # Connectors C6b, commit 2
    def test_bulk_signing_roles_and_limit(self):
        self.assertEqual(load_settings(Project(ROOT)).get("signing.bulk"),
                         {"enabled": True, "roles": ["Business Owner"], "max_items": 50})
        cases = [("roles", ["Data Steward"], 'signing.bulk.roles: unknown role "Data Steward"'),
                 ("roles", "Business Owner", "signing.bulk.roles: must be a list of roles, found text"),
                 ("roles", ["Business Owner", "Business Owner"], "signing.bulk.roles: lists Business Owner more than once"),
                 ("max_items", 1, "signing.bulk.max_items: must be a whole number from 2 to 1000"),
                 ("max_items", 1001, "signing.bulk.max_items: must be a whole number from 2 to 1000"),
                 ("max_items", True, "signing.bulk.max_items: must be a whole number from 2 to 1000"),
                 ("enabled", "on purpose", "signing.bulk.enabled: must be true or false"),
                 ("enabled", True, "signing.bulk.enabled: bulk sign-off is on, but signing.bulk.roles is empty")]
        good = load_settings(self.project).get("signing.bulk")
        for key, value, expected in cases:
            with self.subTest(key=key, value=value):
                self.set_setting(f"signing.bulk.{key}", value)
                self.assertProblem(expected)
                self.set_setting(f"signing.bulk.{key}", good[key])
        load_settings(self.project)

    def test_a_bulk_role_must_be_an_allowed_role(self):
        self.set_setting("signing.bulk.roles", ["Business Owner"])
        load_settings(self.project)
        self.set_setting("signing.allowed_roles", ["Product Owner"])
        self.assertProblem("signing.bulk.roles: Business Owner isn't in signing.allowed_roles")

    def test_the_bulk_settings_are_required_and_the_template_lets_nobody_sign_in_bulk(self):
        template = yaml.safe_load(self.path(TEMPLATE).read_text(encoding="utf-8"))
        self.assertEqual(template["signing"]["bulk"], {"enabled": False, "roles": [], "max_items": 50})
        self.remove_setting("signing.bulk.max_items")
        self.assertProblem("signing.bulk.max_items: missing")

    # 18 (Connectors C1a)
    def test_demo_scans_the_fixture_with_every_option_and_keeps_30_runs(self):
        s = load_settings(self.project)
        self.assertEqual(s.get("adapters.service_scanner"), "fixture")       # every temporary copy starts here
        # The demo as committed says fixture too (the owner's own copy may be switched for a live run; git has the
        # file CI and every commit see).
        committed = subprocess.run(["git", "show", f"HEAD:{DEMO}"], cwd=ROOT, capture_output=True, timeout=60)
        if committed.returncode != 0:
            self.skipTest("no committed governance/organization.yml to read")
        # Only the adapter is read: other keys may be added in the same change, before they are committed.
        self.assertEqual(yaml.safe_load(committed.stdout.decode("utf-8"))["adapters"]["service_scanner"], "fixture")
        self.assertEqual(s.get("service_scan"), {
            "lineage": True, "datasource_details": True, "dataset_schema": True, "dataset_expressions": True,
            "artifact_users": True, "exclude_personal_workspaces": True, "exclude_inactive_workspaces": True,
            "keep_runs": 30, "poll_seconds": 30, "batch_minutes": 30, "scans_in_flight": 16,
            "full_scan_every_hours": 24,
            "identity_patterns": {"home_share": r"(?i)\\\\files\.contoso\.example\\home\\[^\\\s" + "\"']+"}})

    # 19
    def test_template_scans_nothing_until_an_admin_picks_an_adapter(self):
        self.path(DEMO).write_text(self.path(TEMPLATE).read_text(encoding="utf-8"), encoding="utf-8")
        s = load_settings(self.project)
        self.assertEqual(s.get("adapters.service_scanner"), "none")
        self.assertEqual(s.get("service_scan.keep_runs"), 30)

    # 20
    def test_service_scanner_missing_unknown_or_unbuilt_is_refused(self):
        original = self.path(DEMO).read_text(encoding="utf-8")
        for value, expected in (
                (..., "adapters.service_scanner: missing"),
                ("powerbi",
                 'adapters.service_scanner: unknown adapter "powerbi"; built: none, fixture, powerbi_admin_api'),
                (["fixture"], "adapters.service_scanner: must be one adapter name, found a list")):
            with self.subTest(value=value):
                if value is ...:
                    self.remove_setting("adapters.service_scanner")
                else:
                    self.set_setting("adapters.service_scanner", value)
                self.assertIn(expected, self.problems())
                with self.assertRaises(SettingsError):
                    S.load_setting(self.project, "adapters.service_scanner")
                self.path(DEMO).write_text(original, encoding="utf-8")

    # 21
    def test_keep_runs_must_be_a_whole_number_from_1_to_1000(self):
        for bad in (0, 1001, 2.5, True, "thirty"):
            with self.subTest(bad=bad):
                self.set_setting("service_scan.keep_runs", bad)
                self.assertTrue(any(p.startswith("service_scan.keep_runs: must be a whole number from 1 to 1000")
                                    for p in self.problems()))
                self.set_setting("service_scan.keep_runs", 30)
        self.remove_setting("service_scan.keep_runs")
        self.assertIn("service_scan.keep_runs: missing", self.problems())

    # 22
    def test_scan_options_must_be_true_or_false(self):
        self.set_setting("service_scan.artifact_users", "yes please")
        self.set_setting("service_scan.dataset_schema", 1)
        problems = self.problems()
        self.assertIn('service_scan.artifact_users: must be true or false, found text "yes please"', problems)
        self.assertIn("service_scan.dataset_schema: must be true or false, found a number (1)", problems)

    # 23 (Connectors C1b)
    def test_the_real_scanner_is_a_built_adapter(self):
        self.set_setting("adapters.service_scanner", "powerbi_admin_api")
        self.assertEqual(S.load_setting(self.project, "adapters.service_scanner"), "powerbi_admin_api")
        self.assertEqual(load_settings(self.project).get("adapters.service_scanner"), "powerbi_admin_api")

    def _range(self, key: str, good: int, low: int, high: int, bad: tuple) -> None:
        for value in bad:
            with self.subTest(key=key, value=value):
                self.set_setting(f"service_scan.{key}", value)
                self.assertTrue(any(p.startswith(f"service_scan.{key}: must be a whole number from {low} to {high}")
                                    for p in self.problems()), self.problems())
                self.set_setting(f"service_scan.{key}", good)
        self.remove_setting(f"service_scan.{key}")
        self.assertIn(f"service_scan.{key}: missing", self.problems())

    # 24
    def test_poll_seconds_is_30_to_60(self):
        self._range("poll_seconds", 30, 30, 60, (29, 61, 45.5, True))

    # 25
    def test_batch_minutes_is_5_to_120(self):
        self._range("batch_minutes", 30, 5, 120, (4, 121, "thirty"))

    # 26
    def test_scans_in_flight_is_1_to_16(self):
        self._range("scans_in_flight", 16, 1, 16, (0, 17, 8.0))

    # 26b (Connectors C2)
    def test_full_scan_every_hours_is_1_to_720(self):
        self._range("full_scan_every_hours", 24, 1, 720, (0, 721, 24.5, "24", True))

    # 27 (Connectors C1c)
    def test_identity_patterns_add_to_the_built_in_ones_demo_has_one_template_none(self):
        self.assertEqual(list(load_settings(self.project).get("service_scan.identity_patterns")), ["home_share"])
        rows = {key: note for key, _, note in S.describe(load_settings(self.project))}
        for name in S.IDENTITY_PATTERNS_BUILT_IN:
            self.assertIn(name, rows["service_scan.identity_patterns"])
        self.path(DEMO).write_text(self.path(TEMPLATE).read_text(encoding="utf-8"), encoding="utf-8")
        self.assertEqual(load_settings(self.project).get("service_scan.identity_patterns"), {})

    # 28
    def test_an_identity_pattern_must_compile_and_the_error_names_it(self):
        self.set_setting("service_scan.identity_patterns", {"home_share": "([a-z"})
        problems = self.problems()
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith("service_scan.identity_patterns.home_share: not a valid regular "
                                               "expression ("), problems)
        with self.assertRaises(SettingsError):
            S.load_setting(self.project, "service_scan.identity_patterns")

    # 29
    def test_a_built_in_pattern_cant_be_replaced_or_switched_off(self):
        for name in S.IDENTITY_PATTERNS_BUILT_IN:
            with self.subTest(name=name):
                for value in ("", "nothing", None, False):
                    self.set_setting("service_scan.identity_patterns", {name: value})
                    self.assertIn(f"service_scan.identity_patterns.{name}: is built in and always on; it can't be "
                                  "replaced or switched off. Use another name for your own pattern", self.problems())

    # 30
    def test_empty_matching_too_long_not_text_and_bad_names_are_refused(self):
        key = "service_scan.identity_patterns"
        for value, expected in (
                ({"everything": ".*"}, f"{key}.everything: matches empty text, so every value would be restricted"),
                ({"long": "a" * 301}, f"{key}.long: longer than 300 characters"),
                ({"number": 5}, f"{key}.number: must be a regular expression as text, found a number (5)"),
                ({"bad name!": "x"}, f"{key}: a name must be letters, digits and _ (one name not shown)"),
                (["x"], f"{key}: must be a map of name to regular expression ({{}} for none), found a list")):
            with self.subTest(value=value):
                self.set_setting(key, value)
                self.assertIn(expected, self.problems())


class ReformattedSettingsTest(SettingsTest):
    """Every settings test again, on a copy laid out differently (four-space indentation, block lists, flow maps,
    comments moved) and switched to powerbi_admin_api, as an editor's format-on-save or the owner's live-run switch
    would leave it. Tests change settings by meaning, so none depends on the file's layout."""

    def setUp(self):
        super().setUp()
        settings_edit.set_value(self.project.settings, "adapters.service_scanner", "powerbi_admin_api")
        settings_edit.reformat(self.project.settings)
        start_from_known_adapters(self.project)          # what TempProject does with any copy it makes


class SettingsEditTest(unittest.TestCase):
    """The helper the tests and safety checks use to change a throwaway copy of organization.yml."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.file = Path(self._tmp.name) / "organization.yml"
        shutil.copy2(ROOT / DEMO, self.file)
        self.original = self.file.read_text(encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def test_a_change_keeps_every_comment_and_every_other_line(self):
        settings_edit.set_value(self.file, "adapters.service_scanner", "none")
        before, after = self.original.splitlines(), self.file.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(before), len(after))
        changed = [(a, b) for a, b in zip(before, after) if a != b]
        self.assertEqual(len(changed), 1, changed)
        self.assertIn("service_scanner: none", changed[0][1])
        self.assertIn("#", changed[0][1])                                  # its comment is still there

    def test_it_works_on_block_and_flow_layouts(self):
        settings_edit.reformat(self.file)
        settings_edit.set_value(self.file, "adapters.ai_providers", ["claude"])        # a block list
        settings_edit.set_value(self.file, "service_scan.keep_runs", 5)                # inside a flow map
        settings_edit.set_value(self.file, "signing.allowed_roles", "Business Owner")  # block list to text
        settings_edit.repeat_key(self.file, "toggles.built_in_catalog")
        data, duplicates = S._read(self.file)
        self.assertEqual((data["adapters"]["ai_providers"], data["service_scan"]["keep_runs"],
                          data["signing"]["allowed_roles"]), (["claude"], 5, "Business Owner"))
        self.assertEqual(len(duplicates), 1, duplicates)

    def test_a_missing_key_is_a_clear_error(self):
        with self.assertRaises(settings_edit.SettingsEditError) as raised:
            settings_edit.set_value(self.file, "adapters.no_such_adapter", "x")
        self.assertIn("adapters.no_such_adapter: not found", str(raised.exception))

    def test_it_refuses_the_real_project_folder(self):
        real = ROOT / DEMO
        before = real.read_bytes()
        for change in (lambda: settings_edit.set_value(real, "adapters.service_scanner", "none"),
                       lambda: settings_edit.remove_key(real, "adapters.service_scanner"),
                       lambda: settings_edit.reformat(real)):
            with self.assertRaises(settings_edit.SettingsEditError):
                change()
        self.assertEqual(real.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
