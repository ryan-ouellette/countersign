"""Lineage, the Service side and downstream (lineage step L1, commit 3): scanned models, report files, what is built on a model,
who is seen using it, declared consumers, what is at risk, the owner order and the count-only check. Made-up scans, captures and
reports in throwaway projects only."""

from __future__ import annotations

import contextlib
import copy
import datetime as dt
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import fake_lineage as fl
from tests.support import HAS_MANIFEST, ROOT, demo_copy
from tests.test_lineage import BAD, FEED, GOOD, TYPED, UNKNOWN, WEB, Lineage

import scan_catalog
import scan_lineage
import scan_service
from countersign_core import (lineage_graph as lg, lineage_rules as lr, lineage_store as ls, lineage_usage as lu,
                              m_source as ms, metric_link, model_files, pbi_links, report_files as rf, rules,
                              settings as org, settings_edit)
from countersign_core.settings import SettingsError, load_setting

NOW = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
PBI = "powerbi://api.powerbi.com/v1.0/myorg/"
CONSUMER = {"id": "tool", "name": "Planning tool", "kind": "outside tool", "uses": "metadata", "owner": "Planning team",
            "models": ["pbi:test"]}


def other_model(workspace: str, name: str, table: str) -> str:
    return f'AnalysisServices.Database("{PBI}{workspace}", "{name}", [Query="EVALUATE \'{table}\'"])'


class Downstream(Lineage):
    """One model on disk (Test) and, when a test saves one, a made-up scan."""

    def scan(self, *workspaces, age_hours=1, **kw):
        return fl.save_scan(self.project, list(workspaces), NOW - dt.timedelta(hours=age_hours), **kw)

    def report(self, **kw) -> lr.LineageReport:
        return lr.run(self.project, NOW, **kw)

    def usage(self, key="pbi:test", **kw) -> lu.Usage:
        return self.report(**kw).usage[key]

    def spaces(self, model_tables=None, **more):
        """Model 10 in Sales; its report 20 with an app copy 21, report 22 in another workspace, a dashboard and an app."""
        dash = {"id": fl.guid(30), "displayName": "Board", "tiles": [{"id": "a", "reportId": fl.guid(21)}, {"id": "b"}]}
        return (work(1, "Sales", [fl.scan_model(10, "M", model_tables or {"A": GOOD, "B": BAD}, {"N": "SUM(B[k])"})],
                     [fl.scan_report(20, "Overview", 10), fl.scan_report(21, "[App] Overview", 10, originalReportId=fl.guid(20),
                                                                          appId=fl.guid(40))], dashboards=[dash], **more),
                work(2, "Finance", [], [fl.scan_report(22, "Summary", 10), fl.scan_report(23, "Lost", 99, datasetWorkspaceId=fl.guid(98)),
                                        fl.scan_report(24, "Paginated", None, reportType="PaginatedReport")]))

    @staticmethod
    def risks(usage, *kinds) -> dict[str, str]:
        return {u.name: u.risk for u in usage.built if not kinds or u.kind in kinds}

    def set(self, name, value):
        settings_edit.set_value(self.project.settings, name, value)


def work(n, name, datasets=(), reports=(), **more) -> dict:
    return {"id": fl.guid(n), "name": name, "datasets": list(datasets), "reports": list(reports), **more}


def svc(n: int) -> str:
    return f"svc:model:{fl.guid(n)}"


# ---------------------------------------------------------------- scanned models

class ScannedModels(Downstream):
    def rows_of(self, **kw):
        return {(r.model, r.table): r for r in self.report(**kw).scan_rows}

    def test_tables_are_traced_with_the_same_records(self):
        self.set_up({"T": GOOD}, declared_sources=[FEED])
        self.scan(work(1, "Sales", [fl.scan_model(10, "M", {"A": GOOD, "B": BAD, "C": UNKNOWN, "D": WEB, "E": TYPED,
                                                            "F": f"Table.Combine({{{GOOD}, {BAD}}})"})]))
        rows = {t: (r.lineage, r.status) for (_, t), r in self.rows_of().items()}
        self.assertEqual(rows, {"A": (lg.TRACED, rules.PASSED), "B": (lg.BROKEN, rules.FAILED), "C": (lg.COULDNT, rules.NOT_CHECKED),
                                "D": (lg.DECLARED, rules.PASSED), "E": (lg.NO_SOURCE, rules.PASSED), "F": (lg.PARTLY, rules.FAILED)})

    def test_they_never_change_the_model_files_rows(self):
        self.set_up({"T": GOOD})
        before = [r.as_dict() for r in self.report().rows]
        self.scan(work(1, "Sales", [fl.scan_model(10, "Test", {"T": BAD})]))
        after = self.report()
        self.assertEqual([r.as_dict() for r in after.rows], before)
        self.assertIn("1 passed, 0 failed", after.rollup_line())
        self.assertIn("0 passed, 1 failed", after.rollup_line(scan=True))

    def test_no_scan_an_old_one_and_an_incomplete_one_are_not_checked(self):
        self.set_up({"T": GOOD})
        self.assertIn("no saved Power BI Service scan", self.report().scanned.problem)
        old = self.scan(work(1, "Sales", [fl.scan_model(10, "M", {"A": GOOD})]), age_hours=24 * 9)
        report = self.report()
        self.assertIn("older than service_scan.full_scan_every_hours", report.scanned.problem)
        self.assertEqual((report.scan_rows, report.scanned.models), ([], []))
        self.assertTrue(any("older than" in x for x in report.usage["pbi:test"].not_listed))
        self.assertEqual(self.rows_of(scan_run=old)[("Sales / M", "A")].lineage, lg.TRACED)       # as of its own time
        self.scan(work(1, "Sales", [fl.scan_model(10, "M", {"A": GOOD})]), complete=False)
        self.assertIn("incomplete", self.report().scanned.problem)

    def test_a_model_microsoft_couldnt_read_a_stale_workspace_and_an_empty_model(self):
        self.set_up({"T": GOOD})
        self.scan(work(1, "Sales", [fl.scan_model(10, "Unreadable", {"A": GOOD}, schemaRetrievalError="made up"),
                                    fl.scan_model(11, "Empty", {})]),
                  work(2, "Old", [fl.scan_model(12, "M", {"A": GOOD})]),
                  freshness={fl.guid(2): {"stale": True, "scanned_at": "2026-01-01T00:00:00Z", "reason": "made up"}})
        report = self.report()
        rows = {r.model: r for r in report.scan_rows}
        self.assertEqual({r.status for r in rows.values()}, {rules.NOT_CHECKED})
        self.assertIn("lists no tables", rows["Sales / Empty"].reasons[0])
        self.assertIn("stale", rows["Old / M"].reasons[0])
        self.assertTrue(any(x.startswith("Stale workspaces: 1") for x in report.scanned.unseen))

    def test_a_table_with_no_query_is_never_passed(self):
        self.set_up({"T": GOOD})
        model = fl.scan_model(10, "M", {"A": GOOD, "B": GOOD})
        del model["tables"][1]["source"]
        self.scan(work(1, "Sales", [model]))
        self.assertEqual(self.rows_of()[("Sales / M", "B")].status, rules.NOT_CHECKED)

    def test_parameters_and_shared_queries_are_followed(self):
        self.set_up({"T": GOOD})
        self.scan(work(1, "Sales", [fl.scan_model(
            10, "M", {"A": 'Sql.Database(Server, "DW"){[Schema="dbo",Item="Good"]}[Data]', "B": "Shared"},
            expressions=[{"name": "Server", "expression": f'"{fl.SERVER}" meta [IsParameterQuery=true, Type="Text"]'},
                         {"name": "Shared", "expression": BAD}])]))
        self.assertEqual([r.lineage for r in self.rows_of().values()], [lg.TRACED, lg.BROKEN])

    def test_a_scanned_model_reading_another_is_joined_by_workspace_and_name(self):
        self.set_up({"T": GOOD})
        base = fl.scan_model(10, "Base", {"A": GOOD, "B": BAD})
        reads = {"X": other_model("Sales", "Base", "A"), "Y": other_model("Sales", "Base", "B"),
                 "Z": other_model("Elsewhere", "Base", "A")}
        self.scan(work(1, "Sales", [base]), work(2, "Finance", [fl.scan_model(11, "Reader", reads)]))
        report = self.report()
        rows = {r.table: r for r in report.scan_rows if r.model == "Finance / Reader"}
        self.assertEqual([rows[t].lineage for t in "XYZ"], [lg.TRACED, lg.BROKEN, lg.COULDNT])
        self.assertIn("isn't in the scan", rows["Z"].reasons[0])
        self.assertEqual(self.risks(report.usage[svc(10)], "model"), {"Finance / Reader": lu.AT_RISK})

    def test_two_scanned_models_of_one_name_cant_be_told(self):
        self.set_up({"T": GOOD})
        self.scan(work(1, "Sales", [fl.scan_model(10, "Base", {"A": GOOD}), fl.scan_model(12, "Base", {"A": GOOD}),
                                    fl.scan_model(11, "Reader", {"X": other_model("Sales", "Base", "A")})]))
        self.assertIn("more than one", self.rows_of()[("Sales / Reader", "X")].reasons[0])

    def test_upstream_dataflows_and_models_are_notes(self):
        self.set_up({"T": GOOD})
        flow = {"objectId": fl.guid(50), "name": "Cleanup"}
        self.scan(work(1, "Sales", [
            fl.scan_model(10, "Base", {"A": BAD}),
            fl.scan_model(11, "Reader", {"X": GOOD}, {"N": "SUM(X[k])"}, upstreamDataflows=[{"targetDataflowId": fl.guid(50)}],
                          upstreamDatasets=[{"targetDatasetId": fl.guid(10)}])], [fl.scan_report(20, "R", 11)], dataflows=[flow]))
        report = self.report()
        notes = report.usage[svc(11)].notes
        self.assertEqual(len(notes), 2)
        self.assertIn("dataflow Cleanup", notes[0])
        self.assertIn("model Base", notes[1])
        self.assertEqual(self.risks(report.usage[svc(10)], "model"), {"Sales / Reader": lu.POSSIBLY})
        self.assertEqual(self.risks(report.usage[svc(11)], "report", "measure"),        # fed by a doubtful model
                         {"R": lu.POSSIBLY, "N": lu.NO_RISK})

    def test_a_personal_workspace_is_never_named(self):
        self.set_up({"T": GOOD})
        self.set("service_scan.exclude_personal_workspaces", False)
        person = work(3, "PersonalWorkspace Jordan Sample", [fl.scan_model(10, "Scratch", {"A": GOOD})],
                      [fl.scan_report(20, "Jordan's draft", 11)], type="PersonalGroup")
        self.scan(person, work(1, "Sales", [fl.scan_model(11, "M", {"A": GOOD})]))
        report = self.report()
        text = json.dumps(report.as_dict(), default=str)
        self.assertNotIn("Jordan", text)
        self.assertIn("Reports in personal workspaces: 1, counted here and not named", report.scanned.unseen)
        self.assertEqual(self.risks(report.usage[svc(11)], "report"), {})
        self.set("service_scan.exclude_personal_workspaces", True)
        self.assertTrue(any("Personal workspaces: not scanned" in x for x in self.report().scanned.unseen))

    def test_the_order_of_the_scan_changes_nothing(self):
        self.set_up({"T": GOOD})
        spaces = [work(1, "Sales", [fl.scan_model(10, "A", {"X": GOOD, "Y": BAD}), fl.scan_model(11, "B", {"Z": GOOD})],
                       [fl.scan_report(20, "R", 10), fl.scan_report(21, "S", 11)]),
                  work(2, "Finance", [], [fl.scan_report(22, "R", 10)])]
        self.scan(*copy.deepcopy(spaces))
        first = self.report().content()
        turned = copy.deepcopy(spaces)[::-1]
        for w in turned:
            w["datasets"], w["reports"] = w["datasets"][::-1], w["reports"][::-1]
            for d in w["datasets"]:
                d["tables"] = d["tables"][::-1]
        self.scan(*turned)
        self.assertEqual(self.report().content(), first)


class GeneratedLists(unittest.TestCase):
    def kinds(self, m):
        return [o.kind for o in ms.sources_of(m, {}, {})]

    def test_a_generated_list_is_typed_in(self):
        self.assertEqual(self.kinds("let S = List.Dates(#date(2026,1,1), 365, #duration(1,0,0,0)), T = Table.FromList(S) in T"),
                         [ms.ENTERED])

    def test_a_source_or_an_unknown_function_beside_it_is_never_hidden(self):
        self.assertEqual(self.kinds(f"Table.Combine({{Table.FromList(List.Dates(#date(2026,1,1), 3, x)), {GOOD}}})")[-1], ms.DATABASE)
        self.assertIn(ms.UNKNOWN, self.kinds("Table.AddColumn(Table.FromList(List.Numbers(1, 3)), \"n\", each Contoso.Feed(\"x\"))"))
        self.assertIn(ms.DATABASE, self.kinds(f"List.Numbers(1, Table.RowCount({GOOD}))"))


# ---------------------------------------------------------------- report files

class ReportFiles(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def read(self, pages=None, **kw) -> rf.Report:
        rel = fl.write_report(self.root, "R", pages if pages is not None else {"One": [fl.fld("Column", "T", "k")]}, **kw)
        return rf.read_report(rel, self.root / rel, 1024 * 1024)

    def test_every_kind_of_field(self):
        T = {"SourceRef": {"Entity": "T"}}
        cases = {
            "column": (fl.fld("Column", "T", "k"), {rf.Field("T", "k", rf.COLUMN)}),
            "measure": (fl.fld("Measure", "T", "m"), {rf.Field("T", "m", rf.MEASURE)}),
            "aggregation": ({"Aggregation": {"Expression": fl.fld("Column", "T", "k"), "Function": 0}}, {rf.Field("T", "k", rf.COLUMN)}),
            "hierarchy": ({"HierarchyLevel": {"Expression": {"Hierarchy": {"Expression": T, "Hierarchy": "H"}}, "Level": "Year"}},
                          {rf.Field("T", "", rf.COLUMN)}),
            "date hierarchy": ({"HierarchyLevel": {"Expression": {"Hierarchy": {"Expression": {"PropertyVariationSource": {
                "Expression": T, "Name": "Variation", "Property": "Date"}}, "Hierarchy": "Date Hierarchy"}}, "Level": "Year"}},
                {rf.Field("T", "Date", rf.COLUMN)}),
            "filter alias": ({"From": [{"Name": "a", "Entity": "T", "Type": 0}], "Where": [{"Condition": {"Column": {
                "Expression": {"SourceRef": {"Source": "a"}}, "Property": "k"}}}]}, {rf.Field("T", "k", rf.COLUMN)}),
        }
        for name, (data, wanted) in cases.items():
            with self.subTest(name):
                self.assertEqual(rf.fields_in({"visual": [data]}), wanted)

    def test_a_field_with_no_table_makes_the_page_a_problem(self):
        report = self.read({"One": [{"Column": {"Expression": {"SourceRef": {"Source": "gone"}}, "Property": "k"}}], "Two": []})
        self.assertEqual([bool(p.problems) for p in report.pages], [True, False])

    def test_pages_in_order_with_their_names(self):
        report = self.read({"Zebra": [], "Apple": [fl.fld("Column", "T", "k")]})
        self.assertEqual([(p.label, p.visuals) for p in report.pages], [("Zebra", 0), ("Apple", 1)])
        self.assertEqual(report.model_path, (self.root / "models" / "Test.SemanticModel").resolve())

    def test_a_filter_on_the_whole_report_counts_for_every_page(self):
        report = self.read({"One": [], "Two": []}, extra={"definition/report.json": {"filterConfig": fl.fld("Column", "T", "k")}})
        self.assertEqual([p.fields for p in report.pages], [{rf.Field("T", "k", rf.COLUMN)}] * 2)

    def test_what_cant_be_read_is_said(self):
        for extra, words in (({"definition.pbir": "{not json"}, "definition.pbir couldn't be read"),
                             ({"definition/report.json": None, "report.json": {}}, "older single-file format"),
                             ({"definition/report.json": None}, "no definition/report.json"),
                             ({"definition/pages/pages.json": "[]"}, "couldn't be read"),
                             ({"definition/pages/pages.json": {"pageOrder": ["p0", "gone"]}}, "a page whose files aren't there")):
            with self.subTest(words), tempfile.TemporaryDirectory() as tmp:
                rel = fl.write_report(Path(tmp), "R", {"One": []}, extra=extra)
                self.assertIn(words, rf.read_report(rel, Path(tmp) / rel, 10 ** 6).problem)
        self.assertIn("doesn't exist", rf.read_report("x", self.root / "Nope.Report", 10 ** 6).problem)

    def test_a_broken_or_too_large_visual_is_a_problem_on_its_page(self):
        self.assertEqual(self.read(extra={"definition/pages/p0/visuals/v9/visual.json": "{"}).pages[0].problems,
                         ["a visual couldn't be read"])
        rel = fl.write_report(self.root, "Big", {"One": [{"x": "y" * 5000}]})
        self.assertTrue(rf.read_report(rel, self.root / rel, 2000).pages[0].problems)

    def test_the_service_model_a_report_reads(self):
        for connection in ({"connectionString": f"Data Source=x;semanticmodelid={fl.guid(7)}"}, {"pbiModelDatabaseName": fl.guid(7)}):
            report = self.read(extra={"definition.pbir": {"datasetReference": {"byConnection": connection}}})
            self.assertEqual((report.model_id, report.model_path), (fl.guid(7), None))

    def test_the_allow_lists_are_apart(self):
        self.assertTrue(model_files.allowed("definition/pages/a/visuals/b/visual.json", report=True))
        for rel in ("definition/pages/a/visuals/b/visual.json", "definition.pbir"):
            self.assertFalse(model_files.allowed(rel))
        for rel in ("definition/tables/T.tmdl", ".pbi/localSettings.json", "definition/pages/a/visuals/b/mobile.json",
                    "StaticResources/x.json"):
            self.assertFalse(model_files.allowed(rel, report=True))


class ReportPages(Downstream):
    """What each page of a report on disk uses, and its risk."""

    def pages(self, visuals: dict[str, list], *formulas, tables=None, **kw) -> dict[str, lu.Use]:
        self.set_up(tables or {"Good": GOOD, "Bad": BAD}, report_folders=["models/R.Report"])
        fl.add_formulas(self.project.root, 0, "column k", *formulas)
        fl.add_formulas(self.project.root, 1, "column k")
        fl.write_report(self.project.root, "R", visuals, **kw)
        return {u.name: u for u in self.usage().built if u.kind.startswith("report")}

    def test_at_risk_and_no_known_risk(self):
        found = self.pages({"A": [fl.fld("Column", "Good", "k")], "B": [fl.fld("Column", "Bad", "k")], "C": []})
        self.assertEqual({k: u.risk for k, u in found.items()},
                         {"A": lu.NO_RISK, "B": lu.AT_RISK, "C": lu.NO_RISK, "R": lu.AT_RISK})
        self.assertIn("it has no visuals", found["C"].note)

    def test_measures_and_calculated_columns_are_followed(self):
        found = self.pages({"M": [fl.fld("Measure", "Good", "Two")], "C": [fl.fld("Column", "Good", "calc")]},
                           "measure One = SUM(Bad[k])", "measure Two = [One] + 1", "column calc = RELATED(Bad[k])")
        self.assertEqual((found["M"].risk, found["C"].risk), (lu.AT_RISK, lu.AT_RISK))

    def test_a_field_the_model_doesnt_have_is_couldnt_check(self):
        found = self.pages({"A": [fl.fld("Column", "Good", "gone")], "B": [fl.fld("Measure", "Nope", "x")]})
        for page in "AB":
            self.assertEqual(found[page].risk, lu.POSSIBLY)
            self.assertIn("couldn't check: it names a field the model doesn't have", found[page].note)

    def test_an_unread_visual_never_hides_a_known_risk(self):
        found = self.pages({"A": [fl.fld("Column", "Bad", "k")]}, extra={"definition/pages/p0/visuals/v9/visual.json": "{"})
        self.assertEqual(found["A"].risk, lu.AT_RISK)

    def test_reports_that_read_no_configured_model(self):
        self.set_up({"T": GOOD}, report_folders=["models/R.Report", "models/S.Report"])
        fl.write_report(self.project.root, "R", {"A": []}, model="Another")
        self.assertEqual(sum("Report R: it reads a model that isn't one of the model folders" in n or "Report S:" in n
                             for n in self.report().notes), 2)

    def test_the_older_format_is_not_listed_and_possibly_at_risk(self):
        self.pages({"A": []}, extra={"definition/report.json": None, "report.json": {}})
        usage = self.usage()
        self.assertEqual(self.risks(usage, "report"), {"R": lu.POSSIBLY})
        self.assertTrue(any("older single-file format" in x for x in usage.not_listed))


# ---------------------------------------------------------------- formulas and risk

class Formulas(Downstream):
    def found(self, *formulas, tables=None) -> dict[str, lu.Use]:
        self.set_up(tables or {"Good": GOOD, "Bad": BAD, "Odd": UNKNOWN})
        fl.add_formulas(self.project.root, 0, "column k", *formulas)
        for i in (1, 2):
            fl.add_formulas(self.project.root, i, "column k")
        return {u.name: u for u in self.usage().built}

    def test_the_three_risks(self):
        found = self.found("measure Fine = SUM(Good[k])", "measure Broken = SUM(Bad[k])", "measure Unknown = COUNTROWS(Odd)",
                           "measure Chain = [Broken] * 2", "measure Lost = [Nowhere]", "measure Constant = 1")
        self.assertEqual({k: u.risk for k, u in found.items()},
                         {"Fine": lu.NO_RISK, "Broken": lu.AT_RISK, "Unknown": lu.AT_RISK, "Chain": lu.AT_RISK,
                          "Lost": lu.POSSIBLY, "Constant": lu.NO_RISK})
        self.assertTrue(any("Formulas that couldn't be followed: 1" in x for x in self.usage().not_listed))

    def test_a_personal_table_is_a_risk(self):
        found = self.found("measure P = COUNTROWS(Mine)", tables={
            "Good": GOOD, "Mine": 'Csv.Document(File.Contents("D:\\private\\x.csv"))', "Third": GOOD})
        self.assertEqual(found["P"].risk, lu.AT_RISK)

    def test_names_made_in_the_formula_are_fine(self):
        found = self.found('measure N = SUMX(ADDCOLUMNS(Good, "x", 1), [x])')
        self.assertEqual((found["N"].risk, found["N"].note), (lu.NO_RISK, ""))

    def test_a_loop_of_measures_ends(self):
        self.assertEqual(self.found("measure A = [B]", "measure B = [A] + SUM(Bad[k])")["A"].risk, lu.AT_RISK)

    def test_a_calculated_table_through_a_calculated_column(self):
        """The upstream side follows a calculated column too: a table built from one reaches its source."""
        self.set_up({"Good": GOOD, "Bad": BAD, "Calc": "dax:SELECTCOLUMNS(Good, \"a\", Good[calc])"})
        fl.add_formulas(self.project.root, 0, "column calc = RELATED(Bad[k])")
        fl.add_formulas(self.project.root, 1, "column k")
        self.assertEqual(self.rows()["Calc"].lineage, lg.PARTLY)


# ---------------------------------------------------------------- reports, dashboards and apps in the scan

class ScanUses(Downstream):
    def test_every_report_across_workspaces_and_copies_under_the_original(self):
        self.set_up({"T": GOOD})
        self.scan(*self.spaces())
        report = self.report()
        built = [u for u in report.usage[svc(10)].built if u.kind == "report"]
        self.assertEqual([(u.name, u.where, u.note, u.risk) for u in built],
                         [("Summary", "Finance", "another workspace", lu.POSSIBLY), ("Overview", "Sales", "1 app copy", lu.POSSIBLY)])
        unseen = " | ".join(report.scanned.unseen)
        self.assertIn("Reports whose model isn't in the scan: 1 (Lost)", unseen)
        self.assertIn("(paginated reports): 1 (Paginated)", unseen)
        self.assertIn("Dashboard tiles whose model the scan doesn't give: 1", unseen)
        self.assertNotIn("[App]", json.dumps(report.as_dict(), default=str))

    def test_measures_and_dashboards_and_no_known_risk(self):
        self.set_up({"T": GOOD})
        self.scan(*self.spaces())
        usage = self.usage(svc(10))
        self.assertEqual(self.risks(usage, "measure", "dashboard"), {"N": lu.AT_RISK, "Board": lu.POSSIBLY})
        self.scan(*self.spaces({"A": GOOD, "B": GOOD}))
        self.assertEqual(set(self.risks(self.usage(svc(10))).values()), {lu.NO_RISK})

    def test_apps_by_their_copies_and_the_tenant_capture(self):
        self.set_up({"T": GOOD})
        self.scan(*self.spaces())
        report = self.report()
        self.assertEqual([a.name for a in report.scanned.apps], ["(name not known: no tenant capture)"])
        self.assertTrue(any("no tenant capture of this tenant" in x for x in report.scanned.unseen))
        fl.save_apps(self.project, NOW - dt.timedelta(hours=1), {40: "Sales app", 41: "Quiet app"})
        report = self.report()
        self.assertEqual(self.risks(report.usage[svc(10)], "app"), {"Sales app": lu.POSSIBLY})
        self.assertTrue(any("Apps with no copy in the scan" in x and "Quiet app" in x for x in report.scanned.unseen))

    def test_an_old_capture_names_no_app(self):
        self.set_up({"T": GOOD})
        self.scan(*self.spaces())
        fl.save_apps(self.project, NOW - dt.timedelta(days=60), {40: "Sales app"})
        self.assertIn("older than tenant_capture.max_age_hours", self.report().scanned.app_problem)

    def test_a_model_file_is_joined_only_by_the_setting(self):
        self.set_up({"T": GOOD})
        model = fl.scan_model(10, "Test", {"T": GOOD})
        self.scan(work(1, "Sales", [model], [fl.scan_report(20, "Overview", 10)]))
        usage = self.usage()
        self.assertEqual(self.risks(usage, "report"), {})
        self.assertTrue(any("isn't matched with a scanned model" in x for x in usage.not_listed))
        self.assertTrue(any("same name" in n and "isn't confirmed" in n for n in usage.notes))
        self.set("lineage.same_model", [{"folder": "models/Test.SemanticModel", "model_id": fl.guid(10)}])
        self.assertEqual(self.risks(self.usage(), "report"), {"Overview": lu.NO_RISK})
        self.set("lineage.same_model", [{"folder": "models/Test.SemanticModel", "model_id": fl.guid(77)}])
        self.assertTrue(any("isn't in the scan" in x for x in self.usage().not_listed))


class SeenUse(Downstream):
    def test_only_captured_days_count_and_missing_days_are_said(self):
        self.set_up({"T": GOOD})
        self.scan(*self.spaces())
        self.assertIn("not captured", self.usage(svc(10)).seen.problem)
        fl.save_activity(self.project, NOW, {
            1: [("report", 20, 10, "ViewReport", 5), ("report", 21, 10, "ViewReport", 2), ("report", 22, 10, "ExportReport", 1)],
            2: [("report", 88, 10, "ViewReport", 1), ("report", 20, 10, "MadeUpActivity", 3)],
            40: [("report", 20, 10, "ViewReport", 1000)]})
        usage = self.usage(svc(10))
        self.assertEqual((usage.seen.complete, usage.seen.missing), (2, 28))
        self.assertEqual((usage.seen.counts["viewed"], usage.seen.counts["Excel"]), (8, 0))
        self.assertEqual(usage.seen.unmapped, {"MadeUpActivity": 3})
        self.assertEqual({name: s.counts["viewed"] for name, s in usage.seen_by_report}, {"Overview": 7, "Summary": 0})
        self.assertEqual(usage.seen_only, 1)                                     # report 88: seen, not in the scan

    def test_use_never_makes_a_risk_or_changes_the_saved_content(self):
        self.set_up({"T": GOOD})
        self.scan(*self.spaces())
        before = self.report().content()
        fl.save_activity(self.project, NOW, {1: [("report", 20, 10, "ViewReport", 5)]})
        report = self.report()
        self.assertEqual(report.content(), before)
        self.assertEqual(report.as_dict()["inputs"]["seen"][svc(10)]["counts"]["viewed"], 5)

    def test_another_tenants_days_are_never_used(self):
        self.set_up({"T": GOOD})
        self.scan(*self.spaces())
        with mock.patch.object(fl, "TENANT", "ffffffffffff"):
            fl.save_activity(self.project, NOW, {1: [("report", 20, 10, "ViewReport", 5)]})
        self.assertIsNotNone(self.usage(svc(10)).seen.problem)


# ---------------------------------------------------------------- consumers, metrics, owners, settings

class DeclaredConsumers(Downstream):
    def test_a_consumer_has_its_owner_and_is_never_built_or_seen(self):
        self.set_up({"T": BAD}, consumers=[CONSUMER, {**CONSUMER, "id": "other", "models": ["pbi:else*"]}])
        usage = self.usage()
        self.assertEqual([(u.name, u.risk, u.owner, u.note) for u in usage.declared],
                         [("Planning tool", lu.POSSIBLY, "Planning team", "uses its metadata")])
        self.assertEqual(usage.built, [])
        self.assertIsNotNone(usage.seen.problem)

    def test_an_unreadable_model_still_shows_its_consumer(self):
        self.set_up({"T": GOOD}, consumers=[CONSUMER])
        (self.project.root / "models" / "Test.SemanticModel" / "definition.pbism").unlink()
        import shutil
        shutil.rmtree(self.project.root / "models" / "Test.SemanticModel")
        self.assertEqual([(u.name, u.risk) for u in self.usage().declared], [("Planning tool", lu.POSSIBLY)])


class CatalogMetrics(Downstream):
    LINK = json.dumps({"v": 1, "catalog": "adce0b99", "metric": "3f2b6c1e-0000-4000-8000-0000000000a1", "id": "MET-0101",
                       "signed": None})

    def test_signed_or_not_and_the_measures_own_risk(self):
        self.set_up({"T": BAD})
        fl.add_formulas(self.project.root, 0, f"measure N = COUNTROWS(T)\n\t\tannotation Countersign_MetricLink = {self.LINK}")
        self.assertIn("not checked", next(u for u in self.usage().built if u.kind == "catalog metric").note)
        use = next(u for u in self.usage(links=metric_link.Facts(problem=None)).built if u.kind == "catalog metric")
        self.assertEqual((use.name, use.risk), ("MET-0101", lu.AT_RISK))
        self.assertIn("isn't signed", use.note)


class OwnerOrder(Downstream):
    TEAMS = [{"workspaces": ["Sales*"], "groups": ["Sales Team"]}]

    def owner(self):
        return self.report().rows[0].owner

    def test_the_workspaces_teams_come_after_settings_and_before_the_signer(self):
        self.set_up({"T": BAD})
        signer = next(iter(org.yaml.safe_load(self.project.signers.read_text(encoding="utf-8"))["signers"]))
        self.set("model_source.folders", [{"folder": "models/Test.SemanticModel", "owner": signer}])
        self.set("service_rules.owning_teams", self.TEAMS)
        self.scan(work(1, "Sales East", [fl.scan_model(10, "Test", {"A": BAD, "B": WEB})]))
        report = self.report()
        self.assertIn(report.rows[0].owner, org.ROLES)                           # the name alone joins nothing
        self.assertEqual({r.owner for r in report.scan_rows}, {"Sales Team"})
        self.set("lineage.same_model", [{"folder": "models/Test.SemanticModel", "model_id": fl.guid(10)}])
        self.assertEqual(self.owner(), "Sales Team")
        self.set("lineage.owners", [{"match": "pbi:test", "owner": "Table team"}])
        self.assertEqual(self.owner(), "Table team")

    def test_a_team_with_a_person_inside_it_is_never_shown(self):
        teams = [{"workspaces": ["sales"], "groups": ["jordan" + "@" + "contoso.example", "B team", "A team"]}]
        unsafe = lambda text: "@" in text                                        # noqa: E731
        self.assertEqual(lr._workspace_teams(teams, "Sales", unsafe), "A team, B team")
        self.assertIsNone(lr._workspace_teams(teams, "", unsafe))                 # a personal workspace has no team

    def test_the_catalog_is_asked_last_and_names_nobody(self):
        self.set_up({"T": BAD})
        read = {"models": [{"uid": "m1", "model_key": "test"}],
                "metrics": [{"models": ["m1"], "attributes": {"business_owner": ["user:abcdef123456"]}}]}
        with mock.patch.object(lr.catalog_store, "latest_for", return_value={"read": read}), \
                mock.patch.object(lr.catalog_store, "freshness", return_value=None):
            report = self.report()
            self.assertEqual(report.rows[0].owner, lr.IN_CATALOG)
            self.assertNotIn("abcdef123456", json.dumps(report.as_dict(), default=str))
            read["metrics"][0]["attributes"] = {}
            self.assertEqual(self.owner(), lr.NO_OWNER)

    def test_a_catalog_that_cant_be_read_is_said(self):
        self.set_up({"T": BAD})
        self.assertEqual(self.owner(), lr.NO_OWNER)
        self.assertTrue(any(n.startswith("Whether the catalog holds an owner: not checked") for n in self.report().notes))
        self.set("adapters.governance_catalog", "none")
        self.assertFalse(any("the catalog" in n for n in self.report().notes))


class NewSettings(Downstream):
    def problems(self, name, value) -> str:
        self.set(f"lineage.{name}", value)
        with self.assertRaises(SettingsError) as e:
            load_setting(self.project, "lineage")
        return str(e.exception)

    def test_consumers(self):
        self.assertIn("data or metadata", self.problems("consumers", [{**CONSUMER, "uses": "both"}]))
        self.assertIn("models", self.problems("consumers", [{**CONSUMER, "models": ["*"]}]))
        self.assertIn("consumers", self.problems("consumers", [CONSUMER, CONSUMER]))
        person = "jordan" + "@" + "contoso.example"
        self.assertNotIn(person, self.problems("consumers", [{**CONSUMER, "owner": person}]))
        self.set("lineage.consumers", [CONSUMER])
        self.assertEqual(load_setting(self.project, "lineage")["consumers"], [CONSUMER])

    def test_report_folders_and_same_model(self):
        for bad in (["../R.Report"], ["powerbi/R"], ["a/.pbi/R.Report"], ["a\\R.Report"], ["a/R.Report", "A/r.report"], "a/R.Report"):
            with self.subTest(bad):
                self.assertIn("lineage.report_folders", self.problems("report_folders", bad))
        self.set("lineage.report_folders", [])
        self.assertIn("model_id", self.problems("same_model", [{"folder": "a/M.SemanticModel", "model_id": "M"}]))
        self.assertIn("folder", self.problems("same_model", [{"folder": "a/M", "model_id": fl.guid(1)}]))


# ---------------------------------------------------------------- the command

class Command(Downstream):
    def command(self, *args):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COUNTERSIGN_ROOT": str(self.project.root)}), mock.patch("sys.argv", ["x", *args]), \
                contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as e:
            scan_lineage.main()
        return e.exception.code, out.getvalue()

    def test_where_takes_a_scanned_model_and_prints_the_three_lists_apart(self):
        self.set_up({"T": GOOD}, consumers=[{**CONSUMER, "models": [svc(10)]}])
        self.scan(*self.spaces())
        fl.save_activity(self.project, NOW, {1: [("report", 20, 10, "ViewReport", 5)]})
        code, out = self.command("--checks", "--where", "M")
        self.assertEqual(code, 0)
        built, declared, seen = (out.index(w) for w in ("  Built on it", "  Declared in settings", "  Seen using it"))
        self.assertTrue(built < declared < seen)
        self.assertIn("(1 captured, 0 partly, 29 missing). A missing day is never counted as zero use", out)
        self.assertIn("report Overview: viewed 5", out)
        self.assertNotIn("Graph saved", out)
        code, out = self.command("--checks")
        self.assertIn("R-051, scanned models: 1 passed, 1 failed, 0 not checked", out)

    def test_app_copies_matched_by_name_or_unclear_are_said(self):
        self.set_up({"T": GOOD})
        app = fl.scan_report(21, "[App] Overview", 10, appId=fl.guid(40))
        self.scan(work(1, "Sales", [fl.scan_model(10, "M", {"A": GOOD})], [fl.scan_report(20, "Overview", 10), app]))
        self.assertEqual([(u.name, u.note) for u in self.usage(svc(10)).built if u.kind == "report"],
                         [("Overview", "1 app copy (1 matched by name)")])
        run_id = self.scan(work(1, "Sales", [fl.scan_model(10, "M", {"A": GOOD})],
                                [fl.scan_report(20, "Overview", 10), fl.scan_report(22, "Overview", 10), app]), age_hours=0.5)
        self.assertEqual(sorted(u.name for u in self.usage(svc(10)).built if u.kind == "report"), ["Overview", "Overview", "[App] Overview"])
        self.assertIn("App reports whose original can't be told, so each counts as a report of its own: 1", self.report().scanned.unseen)
        self.assertIn("App copies 0 (0 matched by name, 1 unclear and counted as reports)", self.command("--scan-counts", run_id)[1])

    def test_use_that_isnt_use_and_deleted_reports_are_counted_apart(self):
        self.set_up({"T": GOOD})
        run_id = self.scan(*self.spaces())
        fl.save_activity(self.project, NOW, {1: [("report", 20, 10, "ViewReport", 3), ("report", 20, 10, "EditReport", 2),
                                                 ("report", 77, 10, "ViewReport", 1), ("report", 77, 10, "DeleteReport", 1),
                                                 ("report", 78, 10, "ViewReport", 1), ("report", 20, 10, "ShareReport", 1),
                                                 ("report", 78, None, "ExportArtifact", 1)]})      # 78 again, with no model: once
        seen = self.usage(svc(10)).seen
        self.assertEqual((seen.counts["viewed"], seen.aside, seen.unmapped), (5, {"made or changed (not use)": 3}, {}))
        self.assertIn("not mapped 0. Known and not use: 4. Reports seen but not in the scan 2, of which 1 have a delete event",
                      self.command("--scan-counts", run_id)[1])

    def test_scan_counts(self):
        self.set_up({"T": GOOD})
        code, out = self.command("--scan-counts")
        self.assertEqual(code, 1)
        self.assertIn("Not checked: no saved scan that can be used", out)
        run_id = self.scan(*self.spaces(), age_hours=24 * 20)
        self.assertEqual(self.command("--scan-counts")[0], 1)
        code, out = self.command("--scan-counts", run_id)
        self.assertEqual(code, 0)
        self.assertIn("Models 1, of which 0 with no tables to follow. Tables 2: 1 traced, 0 partly traced, 0 declared source, 1 "
                      "broken chain", out)
        self.assertIn("Reports 4: on a model in the scan 2, model not in the scan 1, no model given 1. App copies 1 (0 matched by "
                      "name, 0 unclear and counted as reports). In another workspace than their model 1", out)
        self.assertEqual(self.command("--scan-counts", "20260101T000000Z-fixture-abcdef")[0], 1)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.command("--scan-counts", "--checks")[0], 2)

    def test_a_scan_alone_is_enough(self):
        self.set_up({"T": GOOD})
        self.set("adapters.model_source", "none")
        self.scan(*self.spaces())
        code, out = self.command("--checks")
        self.assertEqual(code, 0)
        self.assertIn("Sales / M: 2 tables: 1 traced, 1 broken chain", out)


# ---------------------------------------------------------------- the demo

@unittest.skipUnless(HAS_MANIFEST, "needs the dbt manifest (dbt parse)")
class DemoDownstream(unittest.TestCase):
    """The committed fixtures in a temporary copy, scanned there: the plan's section 6.4."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.project = demo_copy(Path(cls._tmp.name) / "demo")
        with mock.patch.dict(os.environ, {"COUNTERSIGN_ROOT": str(cls.project.root)}), contextlib.redirect_stdout(io.StringIO()):
            for args in (["--if-configured"], ["--tenant", "--if-configured"], ["--activity", "--if-configured"]):
                scan_service.main(args)
            with mock.patch("sys.argv", ["x", "--read", "--if-configured"]), contextlib.suppress(SystemExit):
                scan_catalog.main()
        cls.report = lr.run(cls.project, links=pbi_links.facts(cls.project))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_the_plans_scanned_rows(self):
        got = {(r.model.split(" / ")[1], r.table): r.lineage for r in self.report.scan_rows}
        self.assertEqual(got, {("Finance Model", "Revenue"): lg.DECLARED, ("Finance Model", "Customer"): lg.DECLARED,
                               ("Finance Model", "Date"): lg.NO_SOURCE, ("Sales Model", "Orders"): lg.DECLARED,
                               ("Sales Model", "Product"): lg.BROKEN, ("Budget Model", "Budget"): lg.DECLARED,
                               ("Budget Model", "CostCentre"): lg.BROKEN, ("Campaign Spend Upload", "fec_ie_2024"): lg.BROKEN,
                               ("Marketing Model", lr.WHOLE_MODEL): lg.COULDNT})
        self.assertEqual(self.report.counts(self.report.scan_rows), {rules.PASSED: 5, rules.FAILED: 3, rules.NOT_CHECKED: 1})

    def test_everything_pinned(self):
        expected = ls.expected(self.project)
        self.assertEqual(lr.compare_expected(self.report.rows, expected["rows"]), [])
        self.assertEqual(lr.compare_expected(self.report.scan_rows, expected["scan_rows"]), [])
        self.assertEqual(lr.compare_usage(self.report.usage, expected["used_by"]), [])
        changed = copy.deepcopy(expected["used_by"])
        changed["pbi:contoso-supply"]["built_on_it"][0]["risk"] = lu.AT_RISK
        self.assertEqual(len(lr.compare_usage(self.report.usage, changed)), 2)

    def test_the_supply_report_and_fec(self):
        supply = {u.name: u.risk for u in self.report.usage["pbi:contoso-supply"].built if u.kind == "report page"}
        self.assertEqual(supply, {"Shipping": lu.NO_RISK, "Suppliers": lu.AT_RISK})
        fec = self.report.usage["pbi:fec"]
        self.assertEqual({u.risk for u in fec.built}, {lu.NO_RISK})
        self.assertEqual([u.name for u in fec.declared], ["Metric catalog"])

    def test_no_filter_value_is_kept(self):
        self.assertIn("Made-Up Filter Value", "".join(p.read_text(encoding="utf-8") for p in (
            ROOT / "fixtures" / "lineage" / "contoso" / "Supply Overview.Report").rglob("visual.json")))
        self.assertNotIn("Made-Up Filter", json.dumps(self.report.as_dict(), default=str))


if __name__ == "__main__":
    unittest.main()
