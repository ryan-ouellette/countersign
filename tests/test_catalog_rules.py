"""The catalog checks (Connectors C8a, commit 3; docs/catalog_checks.md): R-061, R-060 checks 1 to 4, R-052, R-059, R-053 and R-063, on the made-up catalog and the made-up model in a throwaway project; the link
annotations the model reader learns; every "not checked" case; scan_catalog.py --checks and the Status screen lines. No
network, nothing to AI or the ledger."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import shutil
import unittest
from unittest import mock

from tests.support import MODEL_FIXTURE_REL, ROOT, ScanProject

import scan_catalog
from countersign_core import catalog_rules as R
from countersign_core import catalog_store as S
from countersign_core import dbt_state, pbi_links, pbip_model as pm
from countersign_core import rules, settings_edit, tmdl
from countersign_core.service_scan import identity_patterns
from countersign_core.settings import SettingsError, load_settings

SALES = "model contoso-sales"
MANIFEST = ROOT / "fec_semantic" / "target" / "manifest.json"
HAS_MANIFEST = MANIFEST.exists()
KEY = "adce0b99"                                    # the made-up catalog's key
A = lambda n: f"3f2b6c1e-0000-4000-8000-0000000000a{n}"       # noqa: E731
LINK = '\t\tannotation Countersign_MetricLink = {"v":1,"catalog":"adce0b99","metric":"%s","id":"%s","signed":null}\n'
PEOPLE_TEXT = ("Jordan Sample", "Alex Example", "Taylor Placeholder", "Sales Analytics", "contoso.example\"", "jordan@")


class CatalogChecksTest(ScanProject):

    def setUp(self):
        super().setUp()
        self.read()

    def run_cli(self, *argv: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = scan_catalog.main(list(argv), project=self.project)
        return code, out.getvalue()

    def read(self, *argv: str) -> None:
        code, out = self.run_cli("--read", *argv)
        assert code in (0, 1), out

    def set(self, key: str, value) -> None:
        settings_edit.set_value(self.project.settings, key, value)

    @property
    def sales_file(self):
        return self.project.root / MODEL_FIXTURE_REL / "definition" / "tables" / "Sales.tmdl"

    def edit_sales(self, old: str, new: str) -> None:
        text = self.sales_file.read_text(encoding="utf-8")
        self.assertEqual(text.count(old), 1, old)
        self.sales_file.write_bytes(text.replace(old, new).encode("utf-8"))

    def link_line(self, uid: str, shown: str) -> str:
        return LINK % (uid, shown)

    def report(self, **kw) -> R.CatalogReport:
        return R.run(self.project, links=pbi_links.facts(self.project), **kw)

    def found(self, report: R.CatalogReport, rule: str, subject: str) -> R.Finding:
        hits = [f for f in report.findings if f.rule_id == rule and f.subject == subject]
        self.assertEqual(len(hits), 1, [f.line() for f in report.findings if f.rule_id == rule])
        return hits[0]

    # ------------------------------------------------------------ the made-up catalog, as pinned

    def test_the_results_match_the_pinned_rows_for_the_made_up_catalog(self):
        expected = R.expected_rows(self.project)
        rows = [r for r in expected["rows"] if r["group"] != "model fec" and r["rule"] != "catalog.entry.held"]
        # this project reads only Contoso, and its ledger has no signed entry
        self.assertEqual(R.compare_expected(self.report(), {"rows": rows}, {r["group"] for r in rows}), [])
        self.assertEqual(self.report().counts(), {"passed": 36, "failed": 12, "not checked": 8, "nothing to check": 4})

    @unittest.skipUnless(HAS_MANIFEST, "needs the dbt manifest (dbt parse): signed entries cite dbt")
    def test_the_pipelines_comparison_with_the_fec_model_too(self):
        # the FEC links and entries are signed in the real ledger and cite the dbt project, so this throwaway project gets copies of
        # both, as in CI: a manifest, no build results, and stand-ins not accepted
        for name in ("signoffs.jsonl", "catalog_writes.jsonl", "model_writes.jsonl"):
            shutil.copy2(ROOT / "governance" / name, self.project.root / "governance" / name)
        dbt = self.project.root / "fec_semantic"
        for part in ("models", "macros", "seeds", "tests"):
            shutil.copytree(ROOT / "fec_semantic" / part, dbt / part)
        shutil.copy2(ROOT / "fec_semantic" / "dbt_project.yml", dbt / "dbt_project.yml")
        (dbt / "target").mkdir()
        shutil.copy2(MANIFEST, dbt / "target" / "manifest.json")
        shutil.copytree(ROOT / "governance" / "signed", self.project.root / "governance" / "signed", dirs_exist_ok=True)
        self.set("model_source.folders", [MODEL_FIXTURE_REL, str(ROOT / "powerbi" / "FEC.SemanticModel")])
        with mock.patch.object(dbt_state, "stand_ins_accepted", lambda: False):
            code, out = self.run_cli("--checks", "--expect-fixture")
        self.assertEqual(code, 0, out)
        self.assertIn("The catalog checks match fixtures/catalog/contoso/expected_checks.json (93 rows;", out)
        self.assertIn("[FAIL] catalog.metric_table  fec: 5 business-metric measures, no table with a METRIC_ID column.", out)

    def test_a_difference_from_the_pinned_rows_exits_3(self):
        self.edit_sales(self.link_line(A(2), "MET-0109"), "")
        code, out = self.run_cli("--checks", "--expect-fixture")
        self.assertEqual(code, 3)
        self.assertIn("The catalog checks differ from fixtures/catalog/contoso/expected_checks.json:", out)
        self.assertIn("missing: catalog.coverage.unknown_to_catalog model contoso-sales Sales[Order Count] (expected failed)", out)

    def test_the_command_prints_each_check_and_the_reserved_line(self):
        code, out = self.run_cli("--checks")
        self.assertEqual(code, 0)
        self.assertIn("catalog.coverage.definition_words (R-060 3): reserved, not built (a person compares the words when "
                      "signing a link); not in the roll-up", out)
        self.assertIn("contoso-sales: links: 3 found in the model, 0 signed and in the model", out)
        self.assertIn("Catalog checks: 36 passed, 12 failed, 8 not checked, 4 nothing to check (1 reserved check not built: "
                      "not counted). Not checked never counts as passing.", out)
        for value in PEOPLE_TEXT:
            self.assertNotIn(value, out)
        self.assertNotIn("SUM(", out)
        self.assertNotIn("Revenue from completed orders", out)

    def test_where_shows_one_model_only(self):
        report = self.report(where="contoso-sales")
        self.assertEqual(report.groups(), [SALES])
        self.assertEqual(self.run_cli("--where", "contoso-sales")[0], 1)          # only with --checks

    # ------------------------------------------------------------ R-061

    def test_a_model_without_the_metric_table_fails_and_countersign_never_adds_one(self):
        (self.project.root / MODEL_FIXTURE_REL / "definition" / "tables" / "Metrics.tmdl").unlink()
        model_file = self.project.root / MODEL_FIXTURE_REL / "definition" / "model.tmdl"
        model_file.write_bytes(model_file.read_bytes().replace(b"ref table Metrics\n", b""))
        f = self.found(self.report(), R.METRIC_TABLE, "contoso-sales")
        self.assertEqual(f.status, rules.FAILED)
        self.assertIn("no table with a METRIC_ID column. Countersign never adds one", f.reasons[0])
        self.assertFalse((self.project.root / MODEL_FIXTURE_REL / "definition" / "tables" / "Metrics.tmdl").exists())

    def test_the_metric_table_name_and_column_are_settings(self):
        self.set("catalog.metric_table", {"name": "Catalog Metrics", "id_column": "METRIC_ID"})
        self.assertEqual(self.found(self.report(), R.METRIC_TABLE, "contoso-sales").status, rules.FAILED)
        self.set("catalog.metric_table", {"name": "metrics", "id_column": "metric_id"})
        self.assertEqual(self.found(self.report(), R.METRIC_TABLE, "contoso-sales").status, rules.PASSED)
        self.set("catalog.metric_table", {"name": None, "id_column": None})
        f = self.found(self.report(), R.METRIC_TABLE, "contoso-sales")
        self.assertEqual((f.status, f.reasons), (rules.NOT_CHECKED, ["catalog.metric_table.id_column isn't set"]))

    def test_a_catalog_record_with_no_model_on_disk_is_checked_from_the_record_alone(self):
        f = self.found(self.report(), R.MODEL_SHELL, "contoso-finance")
        self.assertEqual((f.status, f.reasons), (rules.FAILED, [
            "the catalog's record lists 2 metrics but no table with a METRIC_ID column. Countersign never adds one: "
            "the model's developer does (docs/catalog_checks.md)"]))
        self.assertIsNone(next((x for x in self.report().findings if x.rule_id == R.METRIC_TABLE
                                and x.group == "model contoso-finance"), None))
        f = self.found(self.report(), R.UNLINKED, "contoso-finance")
        self.assertEqual((f.status, f.reasons),
                         (rules.NOT_CHECKED, ["Contoso Finance has a catalog record but isn't in model_source.folders"]))

    # ------------------------------------------------------------ R-060

    def test_check_1_a_covered_metric_no_measure_links(self):
        f = self.found(self.report(), R.UNLINKED, "MET-0103 Average order value")
        self.assertEqual((f.status, f.reasons),
                         (rules.FAILED, ["the catalog says contoso-sales covers it, but no measure links to it"]))
        self.assertEqual(self.found(self.report(), R.UNLINKED, "MET-0101 Net revenue").reasons,
                         ["a measure links to it, but nobody signed that link"])          # signed ones: test_metric_links.py

    def test_check_2_a_link_the_catalog_doesnt_list_for_the_model(self):
        f = self.found(self.report(), R.UNKNOWN, "Sales[Order Count]")
        self.assertEqual(f.reasons, ["links MET-0109 Distinct orders, which the catalog doesn't list for contoso-sales"])
        self.assertEqual(self.found(self.report(), R.UNKNOWN, "Sales[Net Revenue]").notes, ["links MET-0101 Net revenue"])

    def test_check_4_one_metric_two_measures(self):
        f = self.found(self.report(), R.TWO, "MET-0101 Net revenue")
        self.assertEqual(f.reasons, ["linked from 2 measures: Sales[Net Revenue], Sales[Margin %]"])
        self.edit_sales(self.link_line(A(1), "MET-0101").join(["0103\n\n", ""]), "0103\n")
        f = self.found(self.report(), R.TWO, "MET-0101 Net revenue")
        self.assertEqual((f.status, f.notes), (rules.PASSED, ["linked from Sales[Net Revenue]"]))

    def test_links_that_cant_be_used_are_not_checked(self):
        self.edit_sales(self.link_line(A(2), "MET-0109"), '\t\tannotation Countersign_MetricLink = {"v":1,"catalog":\n')
        self.edit_sales(self.link_line(A(1), "MET-0101").join(["0103\n\n", ""]),
                        "0103\n\n" + (LINK % (A(9), "MET-9999")))
        report = self.report()
        bad = self.found(report, R.UNKNOWN, "Sales[Order Count]")
        self.assertEqual((bad.status, bad.reasons),
                         (rules.NOT_CHECKED, ["the Countersign_MetricLink annotation isn't valid (its value isn't JSON)"]))
        gone = self.found(report, R.UNKNOWN, "Sales[Margin %]")
        self.assertEqual(gone.status, rules.NOT_CHECKED)
        self.assertIn(f"metric {A(9)} is no longer in the catalog", gone.reasons[0])

    def test_a_link_to_another_catalog_is_not_checked(self):
        self.edit_sales(self.link_line(A(2), "MET-0109"), self.link_line(A(2), "MET-0109").replace(KEY, "0badcafe"))
        f = self.found(self.report(), R.UNKNOWN, "Sales[Order Count]")
        self.assertEqual(f.reasons, [f"it names another catalog (0badcafe), not the one read ({KEY})"])

    def test_two_measures_sharing_a_lineage_tag_are_not_checked(self):
        self.edit_sales("lineageTag: 0c0a0000-0000-4000-8000-000000000103", "lineageTag: 0c0a0000-0000-4000-8000-000000000101")
        report = self.report()
        for subject in ("Sales[Net Revenue]", "Sales[Margin %]"):
            f = self.found(report, R.UNKNOWN, subject)
            self.assertEqual(f.reasons, ["two measures share lineageTag 0c0a0000-0000-4000-8000-000000000101"])

    def test_a_model_with_no_catalog_record_is_not_checked(self):
        self.set("catalog.coverage.model_key", "extension.nothing")
        self.read()
        report = self.report()
        for rule in (R.UNLINKED, R.UNKNOWN, R.TWO):
            f = self.found(report, rule, "contoso-sales")
            self.assertEqual((f.status, f.reasons), (rules.NOT_CHECKED, ["the catalog has no record for model contoso-sales"]))

    # ------------------------------------------------------------ the metrics

    def test_status_not_in_the_map_or_missing_is_not_checked(self):
        f = self.found(self.report(), R.STATUS, "MET-0104 Gross margin")
        self.assertEqual(f.reasons, ['status "Rejected" isn\'t in catalog.statuses: add it to the map'])
        self.assertEqual(self.found(self.report(), R.REQUIRED, "MET-0104 Gross margin").status, rules.NOT_CHECKED)
        self.assertEqual(self.found(self.report(), R.STATUS, "MET-0101 Net revenue").notes, ["Approved: accepted"])

    def test_required_attributes(self):
        report = self.report()
        self.assertEqual(self.found(report, R.REQUIRED, "MET-0106 Return rate").reasons, ["empty: denominator (a ratio)"])
        self.assertEqual(self.found(report, R.REQUIRED, "no ID yet Repeat customer rate").status, R.NOTHING)
        self.assertEqual(self.found(report, R.REQUIRED, "MET-0107 Orders shipped late").notes, ["retired"])
        self.assertEqual(self.found(report, R.REQUIRED, "MET-0101 Net revenue").status, rules.PASSED)  # notes withheld

    def test_a_weak_catalog_description_fails(self):
        f = self.found(self.report(), R.DESCRIPTION, "MET-0103 Average order value")
        self.assertEqual(f.reasons, ["description is shorter than 60 characters"])
        self.set("model_checks.descriptions.vague.phrases", ["Average order."])
        f = self.found(self.report(), R.DESCRIPTION, "MET-0103 Average order value")
        self.assertIn("the description is a placeholder: it says nothing", f.reasons)

    def test_a_part_not_read_makes_its_checks_not_checked(self):
        (self.project.root / "fixtures" / "catalog" / "contoso" / "openmetadata" / "datamodels.json").unlink()
        self.read()
        report = self.report()
        f = self.found(report, R.UNLINKED, "contoso-sales")
        self.assertEqual(f.reasons, ["part models is missing (no answer for this part)"])
        self.assertEqual(self.found(report, R.METRIC_TABLE, "contoso-sales").status, rules.PASSED)

    def test_what_changed_since_the_read_before_is_notes(self):
        self.assertIn("not compared", self.report().change_lines[0])
        self.read("--fixture-previous")
        self.read()
        lines = self.report().change_lines
        self.assertTrue(lines[0].startswith("catalog.metric.changed (R-063): 1 changed, 1 added, 0 removed since read "))
        self.assertTrue(lines[1].startswith("    [CHANGED] MET-0101 Net revenue: description changed in the catalog"))
        self.assertEqual(lines[2], "    [ADDED] no ID yet Repeat customer rate")
        self.set("catalog.checks.changed_since_last_read", False)
        self.assertIn("switched off", self.report().change_lines[0])

    # ------------------------------------------------------------ settings and not checked

    def test_each_switch_turns_its_check_into_not_checked(self):
        for switch, rule, subject in (("metric_table", R.METRIC_TABLE, "contoso-sales"),
                                      ("consistency", R.UNLINKED, "contoso-sales"),
                                      ("definition_fit", R.FIT, "contoso-sales"),
                                      ("required_attributes", R.REQUIRED, "MET-0106 Return rate"),
                                      ("weak_descriptions", R.DESCRIPTION, "MET-0103 Average order value")):
            self.set(f"catalog.checks.{switch}", False)
            f = self.found(self.report(), rule, subject)
            self.assertEqual((f.status, f.reasons), (rules.NOT_CHECKED, [f"catalog.checks.{switch} is false"]), switch)
            self.set(f"catalog.checks.{switch}", True)

    def test_the_definition_fit_switch_is_true_or_false(self):
        self.set("catalog.checks.definition_fit", "yes")
        with self.assertRaises(SettingsError) as raised:
            load_settings(self.project)
        self.assertIn("catalog.checks.definition_fit", "; ".join(raised.exception.problems))

    def test_check_3_fails_on_a_clear_mismatch_and_names_no_formula(self):
        f = self.found(self.report(), R.FIT, "Sales[Margin %]")
        self.assertEqual((f.status, f.reasons), (rules.FAILED, [
            "links MET-0101 Net revenue", "the metric is a sum, the formula is a ratio",
            "the metric's unit is dollars, the format shows a percentage"]))
        self.edit_sales("DISTINCTCOUNT(Sales[OrderID])", 'IF(TRUE(), DISTINCTCOUNT(Sales[OrderID]))')
        f = self.found(self.report(), R.FIT, "Sales[Order Count]")
        self.assertEqual((f.status, f.reasons), (rules.NOT_CHECKED, ["links MET-0109 Distinct orders",
                                                                     "the formula chooses between results"]))

    def test_check_3_runs_without_the_coverage_checks_and_never_passes_a_link_it_cant_use(self):
        self.set("catalog.checks.consistency", False)
        self.assertEqual(self.found(self.report(), R.FIT, "Sales[Net Revenue]").status, rules.PASSED)
        self.edit_sales(self.link_line(A(2), "MET-0109"), self.link_line("gone", "MET-0109"))
        f = self.found(self.report(), R.FIT, "Sales[Order Count]")
        self.assertEqual((f.status, f.reasons),
                         (rules.NOT_CHECKED, ["its link can't be used: see catalog.coverage.unknown_to_catalog"]))

    def test_a_supporting_measures_note_links_no_metric(self):
        self.edit_sales(self.link_line(A(2), "MET-0109"),
                        '\t\tannotation Countersign_MetricLink = {"v":1,"classification":"supporting_measure","signed":null}\n')
        report = self.report()
        for rule in (R.UNKNOWN, R.FIT):
            self.assertEqual([f for f in report.findings if f.rule_id == rule and f.subject == "Sales[Order Count]"], [])

    def test_no_usable_read_means_every_check_is_not_checked(self):
        later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=2)
        report = self.report(now=later)
        self.assertEqual(report.findings, [])
        self.assertTrue(report.rollup_line().startswith("Catalog checks: not checked: no catalog read in the last 24 hours"))
        self.assertEqual(report.overall, rules.NOT_CHECKED)
        for path in (self.project.root / S.CATALOG_DIR).glob("*.json"):
            path.unlink()
        self.assertIn("no catalog read yet", self.report().problem)
        self.set("adapters.governance_catalog", "none")
        code, out = self.run_cli("--checks")
        self.assertEqual(code, 1)
        self.assertIn("adapters.governance_catalog is none", out)
        self.assertEqual(self.run_cli("--checks", "--if-configured")[0], 0)

    # ------------------------------------------------------------ the reader

    def test_link_annotations_are_read_and_move_no_fingerprint(self):
        folder = self.project.root / MODEL_FIXTURE_REL
        with_links = pm.read_model(str(folder), folder, 1 << 20, identity_patterns())
        text = self.sales_file.read_text(encoding="utf-8")
        for uid, shown in ((A(1), "MET-0101"), (A(2), "MET-0109"), (A(1), "MET-0101")):
            text = text.replace(self.link_line(uid, shown), "", 1)
        self.sales_file.write_bytes(text.encode("utf-8"))
        without = pm.read_model(str(folder), folder, 1 << 20, identity_patterns())
        self.assertEqual(with_links.content_fingerprint, without.content_fingerprint)
        self.assertEqual([m.fingerprint for m in with_links.measures], [m.fingerprint for m in without.measures])
        links = {m.name: m.metric_link for m in with_links.measures if m.metric_link}
        self.assertEqual(links["Order Count"], {"classification": "business_metric", "catalog": KEY, "metric": A(2), "id": "MET-0109", "signed": None})
        self.assertFalse(any(m.metric_link or m.link_problem for m in without.measures))

    def test_a_bad_annotation_is_a_problem_never_a_link(self):
        def link_of(value: str):
            node = tmdl.parse(f"table T\n\tmeasure M = 1\n\t\tannotation Countersign_MetricLink = {value}\n", "x.tmdl")[0]
            return pm.metric_link_of(node.child("measure")[0])
        good = '{"v":1,"catalog":"adce0b99","metric":"m1","id":"MET-0101","signed":"sha256:0123abcd"}'
        self.assertEqual(link_of(good), ({"classification": "business_metric", "catalog": KEY, "metric": "m1", "id": "MET-0101",
                                          "signed": "sha256:0123abcd"}, None))
        self.assertEqual(link_of('{"v":1,"classification":"supporting_measure","signed":null}'),
                         ({"classification": "supporting_measure", "catalog": None, "metric": None, "id": None, "signed": None}, None))
        for value, why in (('{"v":1,"classification":"other"}', "classification must be business_metric or supporting_measure"),
                           ('{"v":1,"classification":"supporting_measure","id":"MET-0101"}', "a supporting measure links no metric"),
                           ("not json", "its value isn't JSON"), ("[1]", "its value isn't a JSON object"),
                           ('{"v":2,"catalog":"adce0b99","metric":"m"}', "v must be 1"),
                           ('{"v":1,"catalog":"x","metric":"m"}', "catalog must be a catalog key (8 hex characters)"),
                           ('{"v":1,"catalog":"adce0b99","metric":""}', "metric must be the catalog's ID for the metric"),
                           ('{"v":1,"catalog":"adce0b99","metric":"m","signed":"yes"}',
                            "signed must be null or sha256: and 8 hex characters"),
                           ('{"v":1,"catalog":"adce0b99","metric":"m","owner":"x"}', "unknown key owner")):
            self.assertEqual(link_of(value), (None, why), value)
        node = tmdl.parse("table T\n\tmeasure M = 1\n\t\tannotation PBI_FormatHint = {\"isGeneralNumber\":true}\n", "x.tmdl")[0]
        self.assertEqual(pm.metric_link_of(node.child("measure")[0]), (None, None))      # Desktop's own: left alone

    # ------------------------------------------------------------ the Status screen

    def test_the_status_screen_lists_the_checks(self):
        from countersign_core.status import _catalog
        section = _catalog(self.project)
        self.assertIsNone(section.check_problem)
        self.assertEqual(section.check_overall, rules.FAILED)
        self.assertIn("model contoso-sales: catalog.coverage.one_metric_two_measures (R-060 4): 1 passed, 1 failed",
                      section.check_lines)
        self.assertIn("catalog.coverage.definition_words (R-060 3): reserved, not built (a person compares the words when "
                      "signing a link); not in the roll-up",
                      section.check_lines)
        self.assertEqual(len(section.check_failed), 12)
        joined = "\n".join(section.check_lines + section.check_failed + section.check_not_checked)
        for value in PEOPLE_TEXT:
            self.assertNotIn(value, joined)


if __name__ == "__main__":
    unittest.main()
