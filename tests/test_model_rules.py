"""The checks on Power BI model files (Connectors C5, commit 2): descriptions through rubric.yml's power_bi_* sections,
vague descriptions, supporting measures (R-057), ID and year columns set to Sum (R-074; year columns are named "year
column", the owner's decision of 2026-12-13), each table's own source (R-051) and its dbt model by name, switched-off
checks shown as not checked, people never shown, and the git-ignored results store. All offline."""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import unittest

from tests.support import HAS_MANIFEST, MODEL_FIXTURE, MODEL_FIXTURE_REL, ROOT, ScanProject, TempProject

import scan_model
from countersign_core import model_results as results
from countersign_core import model_rules as mr
from countersign_core import rules, settings_edit
from countersign_core.project import Project

TABLES = "definition/tables/"


class FixtureProject(ScanProject):
    """The governance files and the made-up model in a throwaway git repository (no dbt project, so no dbt link)."""

    def setUp(self):
        super().setUp()
        self.set("model_checks.lineage.dbt_link", "off")

    def set(self, dotted, value):
        settings_edit.set_value(self.project.settings, dotted, value)

    @property
    def model_dir(self):
        return self.project.root / MODEL_FIXTURE_REL

    def edit_model(self, rel, old, new):
        path = self.model_dir / rel
        text = path.read_bytes().decode("utf-8")
        self.assertEqual(text.count(old), 1, old)
        path.write_bytes(text.replace(old, new).encode("utf-8"))

    def findings(self) -> dict[tuple[str, str], mr.Finding]:
        report = mr.run(self.project)
        self.assertIsNone(report.problem)
        return {(f.rule_id, f.subject): f for f in report.models[0].findings}

    def finding(self, rule_id, subject) -> mr.Finding:
        return self.findings()[(rule_id, subject)]


class TheFixture(unittest.TestCase):
    @unittest.skipUnless(HAS_MANIFEST, "needs the dbt manifest (dbt parse) for the dbt link notes")
    def test_the_repo_matches_expected_checks(self):
        report = mr.run(Project(ROOT))
        model = next(m for m in report.models if m.key == "contoso-sales")
        self.assertEqual(results.compare_expected(model, results.expected_rows(Project(ROOT))), [])

    def test_expected_counts_agree_with_rows(self):
        data = json.loads((ROOT / results.FIXTURE_EXPECTED).read_text(encoding="utf-8"))
        counts = {s: sum(1 for r in data["rows"] if r["status"] == s) for s in mr.STATUSES}
        self.assertEqual(counts, data["counts"])
        self.assertEqual(counts, {"passed": 28, "failed": 15, "not checked": 3, "nothing to check": 11})

    def test_a_difference_is_reported(self):
        rows = results.expected_rows(Project(ROOT))
        changed = [dict(r) for r in rows]
        changed[0]["status"] = "failed"
        model = mr.ModelResult("m", "contoso-sales", "", None,
                               [mr.Finding(r["rule"], r["subject"], r["status"], r["reasons"], r["notes"]) for r in rows],
                               0)
        self.assertEqual(len(results.compare_expected(model, changed)), 1)
        self.assertEqual(len(results.compare_expected(model, rows[1:])), 1)


class Descriptions(FixtureProject):
    def test_missing_short_and_vague(self):
        self.assertEqual(self.finding(mr.TABLE_DESC, "Customers").reasons, ["description is missing"])
        self.assertEqual(self.finding(mr.TABLE_DESC, "Partner Feed").reasons,
                         ["description is shorter than 30 characters", "the description is a placeholder: it says nothing"])
        self.assertEqual(self.finding(mr.COLUMN_DESC, "Sales[Amount]").reasons,
                         ["description is shorter than 20 characters", "the description only repeats the name"])

    def test_a_long_placeholder_still_fails(self):
        self.set("model_checks.descriptions.vague.phrases", ["to be written later by the analytics team"])
        self.edit_model(TABLES + "Partner Feed.tmdl", "/// TBD", "/// To be written later by the analytics team.")
        self.assertEqual(self.finding(mr.TABLE_DESC, "Partner Feed").reasons,
                         ["the description is a placeholder: it says nothing"])

    def test_same_as_name_can_be_a_note(self):
        self.set("model_checks.descriptions.vague.same_as_name", "note")
        f = self.finding(mr.COLUMN_DESC, "Sales[Amount]")
        self.assertEqual(f.reasons, ["description is shorter than 20 characters"])
        self.assertEqual(f.notes, ["the description only repeats the name"])

    def test_hidden_items_need_none_unless_asked(self):
        self.assertEqual(self.finding(mr.COLUMN_DESC, "Sales[Cost]").status, mr.NOTHING)
        self.set("model_checks.descriptions.hidden_columns_need_description", True)
        self.assertEqual(self.finding(mr.COLUMN_DESC, "Sales[Cost]").status, rules.FAILED)

    def test_supporting_measures_need_only_a_short_description(self):
        self.assertEqual(self.finding(mr.MEASURE_DESC, "Sales[_Rows]").notes, ["supporting measure"])
        self.set("model_checks.supporting_measures.hidden", False)
        self.set("model_checks.supporting_measures.display_folders", [])
        f = self.finding(mr.MEASURE_DESC, "Sales[_Rows]")
        self.assertEqual((f.status, f.notes), (rules.FAILED, ["business metric"]))

    def test_switched_off_is_not_checked(self):
        self.set("model_checks.descriptions.enabled", False)
        statuses = {f.status for (r, _), f in self.findings().items() if r in (mr.TABLE_DESC, mr.COLUMN_DESC,
                                                                                mr.MEASURE_DESC)}
        self.assertEqual(statuses, {rules.NOT_CHECKED})

    def test_rubric_lengths_come_from_rubric_yml(self):
        path = self.project.root / "governance" / "rubric.yml"
        path.write_text(path.read_text(encoding="utf-8").replace("      min_length: 30\n", "      min_length: 5\n", 1),
                        encoding="utf-8")
        self.assertEqual(self.finding(mr.TABLE_DESC, "Date").status, rules.PASSED)

    def test_an_unknown_rubric_check_is_not_checked(self):
        path = self.project.root / "governance" / "rubric.yml"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("power_bi_tables:\n  rules:\n    description:\n      required: true\n",
                                     "power_bi_tables:\n  rules:\n    description:\n      required: true\n"
                                     "      must_be_dbt_model: true\n"), encoding="utf-8")
        self.assertEqual(self.finding(mr.TABLE_DESC, "Sales").status, rules.NOT_CHECKED)


class IdAndYearColumns(FixtureProject):
    def test_year_columns_say_year_column(self):
        f = self.finding(mr.ID_COLUMNS, "Date[Year]")
        self.assertEqual((f.status, f.reasons),
                         (rules.FAILED, ["a year column set to Sum: set Summarize by to Don't summarize"]))
        self.assertEqual(self.finding(mr.ID_COLUMNS, "Sales[CustomerID]").reasons,
                         ["an ID column set to Sum: set Summarize by to Don't summarize"])

    def test_the_template_has_no_year_pattern(self):
        template = Project(ROOT).root / "governance" / "templates" / "organization.yml"
        shutil.copy2(template, self.project.settings)
        self.set("adapters.model_source", "pbip_folder")
        self.set("model_source.folders", [MODEL_FIXTURE_REL])
        self.set("model_checks.lineage.dbt_link", "off")
        self.assertNotIn((mr.ID_COLUMNS, "Date[Year]"), self.findings())
        self.assertIn((mr.ID_COLUMNS, "Sales[CustomerID]"), self.findings())

    def test_summarize_missing_is_not_checked_never_passed(self):
        f = self.finding(mr.ID_COLUMNS, "Returns[OrderID]")
        self.assertEqual(f.status, rules.NOT_CHECKED)
        self.assertIn("summarizeBy isn't set", f.reasons[0])

    def test_dont_summarize_passes_and_count_only_when_allowed(self):
        self.assertEqual(self.finding(mr.ID_COLUMNS, "Sales[OrderID]").status, rules.PASSED)
        self.edit_model(TABLES + "Sales.tmdl", "000000000111\n\t\tsummarizeBy: sum", "000000000111\n\t\tsummarizeBy: count")
        self.assertEqual(self.finding(mr.ID_COLUMNS, "Sales[CustomerID]").status, rules.FAILED)
        self.set("model_checks.id_columns.summarize_allowed", ["none", "count"])
        self.assertEqual(self.finding(mr.ID_COLUMNS, "Sales[CustomerID]").status, rules.PASSED)

    def test_text_and_date_columns_have_nothing_to_check(self):
        self.assertEqual(self.finding(mr.ID_COLUMNS, "Partner Feed[FeedID]").status, mr.NOTHING)
        self.assertEqual(self.finding(mr.ID_COLUMNS, "Sales[OrderDate]").status, mr.NOTHING)

    def test_relationship_columns_can_be_switched_off(self):
        self.set("model_checks.id_columns.relationship_columns", False)
        self.assertNotIn((mr.ID_COLUMNS, "Sales[OrderDate]"), self.findings())

    def test_switched_off_is_not_checked(self):
        self.set("model_checks.id_columns.enabled", False)
        statuses = {f.status for (r, _), f in self.findings().items() if r == mr.ID_COLUMNS}
        self.assertEqual(statuses, {rules.NOT_CHECKED})


class Sources(FixtureProject):
    def test_kinds(self):
        self.assertEqual(self.finding(mr.SOURCE, "Sales").notes, ["native SQL: dbo.Orders, dbo.Returns"])
        self.assertEqual(self.finding(mr.SOURCE, "Date").notes, ["no source (calculated table)"])
        self.assertEqual(self.finding(mr.SOURCE, "Legacy Orders").status, rules.NOT_CHECKED)

    def test_personal_storage_fails_without_showing_the_path(self):
        f = self.finding(mr.SOURCE, "Targets")
        self.assertEqual(f.status, rules.FAILED)
        self.assertNotIn("jordan", f.line())
        self.assertNotIn("targets.csv", f.line())
        self.set("model_checks.lineage.personal_storage", "note")
        self.assertEqual(self.finding(mr.SOURCE, "Targets").status, rules.PASSED)

    def test_no_source_can_fail(self):
        self.set("model_checks.lineage.no_source", "fail")
        self.assertEqual(self.finding(mr.SOURCE, "Regions").reasons, ["no source (entered data)"])

    def test_switched_off_is_not_checked(self):
        self.set("model_checks.lineage.enabled", False)
        self.assertEqual(self.finding(mr.SOURCE, "Sales").status, rules.NOT_CHECKED)

    def test_dbt_link_without_a_manifest_says_so(self):
        self.set("model_checks.lineage.dbt_link", "by_name")
        notes = self.finding(mr.SOURCE, "Customers").notes
        self.assertTrue(notes[1].startswith("dbt link not checked: "), notes)


@unittest.skipUnless(HAS_MANIFEST, "needs the dbt manifest (dbt parse)")
class DbtLink(TempProject):
    def test_a_table_read_from_a_mart_links_to_it(self):
        target = self.project.root / MODEL_FIXTURE_REL
        shutil.copytree(MODEL_FIXTURE, target)
        path = target / "definition" / "tables" / "Customers.tmdl"
        path.write_bytes(path.read_bytes().replace(b'Item="Customer"', b'Item="dim_candidates"'))
        report = mr.run(self.project)
        f = next(f for f in report.models[0].findings if (f.rule_id, f.subject) == (mr.SOURCE, "Customers"))
        self.assertEqual(f.notes, ["database table: dbo.dim_candidates", "dbt: dim_candidates"])


class WholeModel(FixtureProject):
    def test_a_missing_folder_makes_every_check_not_checked(self):
        shutil.rmtree(self.model_dir)
        report = mr.run(self.project)
        self.assertEqual({f.status for f in report.models[0].findings}, {rules.NOT_CHECKED})
        self.assertEqual(report.overall, rules.NOT_CHECKED)

    def test_adapter_none(self):
        self.set("adapters.model_source", "none")
        report = mr.run(self.project)
        self.assertIsNotNone(report.problem)
        self.assertEqual(report.overall, rules.NOT_CHECKED)

    def test_a_broken_file_is_not_checked(self):
        self.edit_model(TABLES + "Date.tmdl", "\tcolumn Year", "    column Year")
        self.assertEqual(self.finding(mr.READ, "Contoso Sales").status, rules.NOT_CHECKED)

    def test_no_description_expression_or_person_in_any_result(self):
        text = json.dumps(mr.run(self.project).as_dict())
        for planted in ("jordan", "Users\\\\", "SELECT", "Sql.Database", "sql.contoso.example", "@contoso",
                        "Net revenue after returns"):
            self.assertNotIn(planted, text)


class ResultsStore(FixtureProject):
    def run_checks(self, expect=False):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = scan_model.run_checks(self.project, None, False, expect)
        return code, out.getvalue()

    def saved(self):
        return sorted((self.project.root / "scans" / "model").glob("*.json"))

    def test_saved_once_then_quiet(self):
        code, text = self.run_checks()
        self.assertEqual(code, 0, text)
        self.assertEqual(len(self.saved()), 1)
        self.run_checks()
        self.assertEqual(len(self.saved()), 1)

    def test_kept_runs(self):
        self.set("model_source.keep_runs", 2)
        for summarize in ("count", "average", "max"):
            self.edit_model(TABLES + "Date.tmdl", "summarizeBy: " + ("sum" if summarize == "count" else prev),
                            "summarizeBy: " + summarize)
            prev = summarize
            self.run_checks()
        self.assertEqual(len(self.saved()), 2)

    def test_scans_model_is_git_ignored(self):
        import subprocess
        self.run_checks()
        found = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all", "scans"],
                               cwd=self.project.root, capture_output=True, text=True, timeout=60).stdout
        self.assertEqual(found, "")

    def test_expect_fixture_without_a_dbt_manifest_reports_a_difference(self):
        self.set("model_checks.lineage.dbt_link", "by_name")
        code, text = self.run_checks(expect=True)
        self.assertEqual(code, 3, text)
        self.assertIn("differ from", text)


if __name__ == "__main__":
    unittest.main()
