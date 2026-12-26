"""Tables built outside dbt (lineage step L2, commit 3): the counts for each warehouse, "What built it?" in the view, possible builders on
the gap box, the numbers-only command and the Status screen's lines. Made-up, recorded answers only."""

from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import fake_lineage as fl
from tests import fake_warehouse as fw
from tests.support import HAS_MANIFEST, demo_copy
from tests.test_lineage import Lineage

import scan_lineage
import scan_warehouse
from countersign_core import (lineage_draw as ld, lineage_outside as lo, lineage_rules as lr, lineage_view as lv, settings_edit, status)

STAGE = [("dbo.S", "DW.dbo.FILES")]


class Base(Lineage):
    def counted(self) -> lo.Counted:
        report = lr.run(self.project)
        one, = lo.count(report.built, report.scanned)
        return one

    def kinds(self, one: lo.Counted) -> dict[str, int]:
        return {k: n for k, n in one.kinds.items() if n}

    def sql(self, answers: dict, tables=None, **options) -> lo.Counted:
        fw.write(self.project.root, {"DW": answers})
        self.set_up(tables or {"T": fl.db("T")}, **{"warehouses": [fw.WAREHOUSE], "loads": [], "nodes": [], **options})
        return self.counted()

    def snow(self, answers: dict, tables=None, **options) -> lo.Counted:
        fw.write_account(self.project.root, answers)
        self.set_up(tables or {"T": fw.sf("T")}, **{"warehouses": [fw.SNOW], "loads": [], "nodes": [], **options})
        return self.counted()

    def asked(self) -> dict[str, tuple[str, str]]:
        table = lv.build(lr.run(self.project)).models[0].tables[0]
        return {q: (a, why) for q, a, why in table.asked[0][1]}


class Lines(Base):
    """Which line a table is counted on."""

    def test_what_sql_server_can_say(self):
        one = self.sql(fw.database(["dbo.T", "dbo.L", "dbo.M"], {"dbo.V": ["dbo.T"]}, {"dbo.p": ["dbo.T"]}, {"dbo.Syn": "dbo.T"}),
                       nodes=[fl.dbt_node("model.p.m", "dbo", "M")], loads=[{"table": "dbo.L", "file": "l.csv", "at": "2026-01-01"}])
        self.assertEqual(self.kinds(one), {lo.BY_DBT: 1, lo.OTHER_SQL: 1, lo.FILES: 1, lo.NOTHING: 1})
        self.assertEqual(one.total, 4, "a procedure and a synonym aren't tables")
        self.assertEqual(one.unexplained, [lo.Unexplained("dbo.T", possible=True, used=True)])
        self.assertIn("Nothing recorded 1 (1 with a possible builder): dbo.T. Used by Power BI: ", one.nothing_line())
        self.assertEqual(one.procedures, "read 1 of 1 procedure")
        self.assertNotIn("shares", one.outside_line())

    def test_what_snowflake_can_say(self):
        one = self.snow(fw.account(["dbo.T", "dbo.S", "dbo.W", "dbo.N", "dbo.OLD", "SHARED.dbo.X"], {"dbo.V": ["dbo.S"]},
                                   [("dbo.T", "dbo.S"), ("dbo.W", None)], STAGE, dynamic={"dbo.D": ["dbo.S"]},
                                   others=[("dbo.E", "EXTERNAL TABLE")], dates={"dbo.OLD": (fw.BEFORE, fw.BEFORE)}))
        self.assertEqual(self.kinds(one), {lo.OTHER_SQL: 3, lo.FILES: 1, lo.FROM_SHARE: 1, lo.NOTHING: 2, lo.UNCHECKED: 2})
        self.assertEqual({u.label: u.why for u in one.unexplained},
                         {"dbo.N": "nothing wrote or loaded it", "dbo.W": "written, and nothing says from where"})
        self.assertIn("history from 2026-03-03 to 2026-05-31 21:00 UTC", one.title())
        self.assertEqual(one.procedures, "")

    def test_a_view_in_a_share_is_the_shares(self):
        self.assertEqual(self.kinds(self.snow(fw.account(views={"SHARED.dbo.V": ["SHARED.dbo.X"]}))), {lo.FROM_SHARE: 1})

    def test_a_table_that_only_writes_itself_has_nothing_recorded(self):
        self.assertEqual(self.kinds(self.snow(fw.account(["dbo.T"], writes=[("dbo.T", "dbo.T")]))), {lo.NOTHING: 1})

    def test_a_table_dbt_only_reads_isnt_built_by_dbt(self):
        source = [fl.dbt_node("source.p.raw.t", "dbo", "T"), fl.dbt_node("model.p.m", "dbo", "M", "source.p.raw.t")]
        self.assertEqual(self.kinds(self.sql(fw.database(["dbo.T", "dbo.M"]), nodes=source)), {lo.BY_DBT: 1, lo.NOTHING: 1})

    def test_names_that_differ_only_in_case_arent_all_dbts(self):
        one = self.snow(fw.account(["dbo.T", "dbo.t"]), nodes=[fl.dbt_node("model.p.t", "dbo", "T")])
        self.assertEqual(self.kinds(one), {lo.UNCHECKED: 2})

    def test_declared_tables_stay_under_nothing_recorded(self):
        for matches in ({"warehouse": "test-dw", "table": "T"}, {"server": fl.SERVER, "table": "T"}):
            said = [{"id": "d", "label": "Nightly", "kind": "load", "owner": "Team", "matches": [matches]}]
            one = self.sql(fw.database(["dbo.T", "dbo.U"]), declared_sources=said)
            self.assertEqual([(u.label, u.declared) for u in one.unexplained], [("dbo.T", True), ("dbo.U", False)], matches)
            self.assertIn("Nothing recorded 2 (1 declared)", one.nothing_line())

    def test_what_power_bi_uses_comes_first_however_far_behind(self):
        one = self.sql(fw.database(["dbo.A", "dbo.Z"], {"dbo.T": ["dbo.Z"]}))
        self.assertEqual([(u.label, u.used) for u in one.unexplained], [("dbo.Z", True), ("dbo.A", False)])
        self.assertEqual(one.used, 1)

    def test_a_long_list_is_cut_and_says_so(self):
        one = self.sql(fw.database([f"dbo.T{i:02}" for i in range(13)]))
        self.assertIn("dbo.T09 and 3 more", one.nothing_line())
        self.assertNotIn("dbo.T10", one.nothing_line())

    def test_only_one_model_asked_for_changes_no_number(self):
        self.sql(fw.database(["dbo.T"]))
        report = lr.run(self.project, where="nobody")
        self.assertEqual(lo.count(report.built, report.scanned)[0].used, 1)


class Missing(Base):
    """An answer that isn't there is said, and never becomes nothing recorded."""

    def test_no_manifest_or_load_records(self):
        self.sql(fw.database(["dbo.T"], {"dbo.V": ["dbo.T"]}))
        (self.project.root / "records" / "manifest.json").unlink()
        one = self.counted()
        self.assertEqual(self.kinds(one), {lo.UNCHECKED: 2}, "dbt could build either")
        self.assertIn("Built by dbt: not checked (no usable dbt manifest", one.dbt_line())
        self.assertNotIn("manifest.json", one.dbt_line(False))
        self.sql(fw.database(["dbo.T"], {"dbo.V": ["dbo.T"]}))
        (self.project.root / "records" / "loads.jsonl").unlink()
        one = self.counted()
        self.assertEqual(self.kinds(one), {lo.OTHER_SQL: 1, lo.UNCHECKED: 1})
        self.assertTrue(any(g.startswith("Load records: not checked") for g in one.gaps()))

    def test_no_manifest_in_settings_is_said_beside_the_zero(self):
        one = self.sql(fw.database(["dbo.T"]), warehouses=[{**fw.WAREHOUSE, "dbt_manifest": None}])
        self.assertEqual(one.dbt_line(), "Built by dbt 0 (no dbt manifest in settings)")

    def test_a_list_that_wasnt_read_in_full(self):
        one = self.sql({**fw.database(["dbo.T"]), "objects": {"error": 229}})
        self.assertEqual((one.total, one.unlisted), (0, (1, 1)))
        self.assertTrue(any("so there may be more tables" in line for line in one.lines(False)))

    def test_a_history_that_wasnt_read(self):
        good = fw.account(["dbo.T", "dbo.S", "dbo.N"], writes=[("dbo.T", "dbo.S")], loads=STAGE)
        self.assertEqual(self.kinds(self.snow(good)), {lo.OTHER_SQL: 1, lo.FILES: 1, lo.NOTHING: 1})
        one = self.snow({**good, "writes": {"error": 3001}})
        self.assertEqual(self.kinds(one), {lo.FILES: 1, lo.UNCHECKED: 2})
        self.assertIn("  Not read in full: history of writes (2 databases)", one.lines(False))

    def test_without_a_reader_only_what_the_records_name(self):
        self.set_up({"T": fl.db("Good")})
        one = self.counted()
        self.assertTrue(one.known_only)
        self.assertEqual(one.nothing_line(), "Nothing recorded: not checked")
        self.assertIn("whatever else is in it", one.unchecked_line())
        self.assertIn("known from dbt and load records only", one.title())

    def test_a_read_that_cant_be_used(self):
        self.sql(fw.database(["dbo.T"]))
        (self.project.root / "records" / "warehouse" / "answers.json").unlink()
        one = self.counted()
        self.assertTrue(one.known_only)
        self.assertIn("doesn't exist", " ".join(one.lines()))
        self.assertIn("  The warehouse's own answers can't be used", one.lines(False))

    def test_lineage_switched_off(self):
        self.sql(fw.database(["dbo.T"]))
        settings_edit.set_value(self.project.settings, "lineage.enabled", False)
        self.assertEqual(command(self.project, "--counts")[0], 1)


def command(project, *args, script=scan_warehouse) -> tuple[int, str]:
    out = io.StringIO()
    with mock.patch.dict(os.environ, {"COUNTERSIGN_ROOT": str(project.root)}), mock.patch("sys.argv", ["x", *args]), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            script.main()
        except SystemExit as stop:
            return stop.code, out.getvalue()
    return 0, out.getvalue()


class Questions(Base):
    """What built it?"""

    def test_sql_server(self):
        self.sql(fw.database(["dbo.T"], procedures={"dbo.p": ["dbo.T"]}))
        self.assertEqual({q: a for q, (a, _) in self.asked().items()}, {
            "Built by a dbt model?": "No", "A view?": "No", "Written by recorded SQL?": "Not checked", "Loaded from files?": "No"})
        self.assertEqual(self.asked()["Written by recorded SQL?"][1], "SQL Server doesn't record it")

    def test_snowflake(self):
        def answers(**kinds):
            self.snow(fw.account(**kinds))
            return [a for a, _ in self.asked().values()]
        self.assertEqual(answers(tables=["dbo.T"], loads=[("dbo.T", "DW.dbo.FILES")]), ["No", "No", "No", "Yes", "No"])
        self.assertEqual(self.asked()["Loaded from files?"], ("Yes", "stage dbo.FILES"))
        self.assertIn("history from 2026-03-03", self.asked()["Written by recorded SQL?"][1])
        self.assertEqual(answers(tables=["dbo.T"], writes=[("dbo.T", None)]), ["No", "No", "Yes", "No", "No"])
        self.assertIn("nothing says from where", self.asked()["Written by recorded SQL?"][1])
        self.assertEqual(answers(tables=["dbo.T"], writes=[("dbo.T", fw.USER, "Stage")])[3], "Yes")
        self.assertEqual(self.asked()["Loaded from files?"][1], "stage a personal location")

    def test_a_share_and_answers_that_are_missing(self):
        self.snow(fw.account(["SHARED.dbo.T"]), {"T": fw.sf("T", database="SHARED")})
        self.assertEqual([a for a, _ in self.asked().values()], ["No", "No", "Not checked", "Not checked", "Yes"])
        self.snow({**fw.account(["dbo.T"]), "writes": {"error": 3001}})
        self.assertEqual([a for a, _ in self.asked().values()], ["No", "No", "Not checked", "Not checked", "No"])
        self.snow({**fw.account(["dbo.T"]), "databases": {"error": 3001}})
        self.assertEqual(self.asked()["From a share?"][0], "Not checked")
        self.snow({})
        self.assertEqual({a for a, _ in list(self.asked().values())[1:]}, {"Not checked"})

    def test_a_branch_that_ends_well_is_asked_about_too(self):
        self.snow(fw.account(["dbo.S", "dbo.N"], {"dbo.T": ["dbo.S", "dbo.N"]}, loads=STAGE))
        table = lv.build(lr.run(self.project)).models[0].tables[0]
        self.assertEqual([name for name, _ in table.asked], ["dbo.N", "dbo.S"], "where a branch stops comes first")

    def test_a_possible_builder_is_words_on_the_gap_box(self):
        self.sql(fw.database(["dbo.T"], procedures={"dbo.p": ["dbo.T"], "dbo.q": {"error": 2020}}))
        view = lv.build(lr.run(self.project))
        table = view.models[0].tables[0]
        gap, = [b for b in table.picture.boxes.values() if b.kind == lv.GAP]
        self.assertEqual(gap.sub, "nothing recorded builds it. Possible builder: dbo.p (code only)")
        self.assertFalse([b for b in table.picture.boxes.values() if "dbo.p" in " ".join(b.lines)], "never a box of its own")
        self.assertIn("(read 1 of 2 procedures, so there may be others)", table.maybe["dbo.T"])
        page = ld.page(view)
        self.assertIn("Nothing shows that it ran (read 1 of 2 procedures", page)
        self.assertIn("Ask whether dbo.p fills dbo.T", page)

    def test_a_share_has_words_of_its_own(self):
        self.snow(fw.account(["SHARED.dbo.T"]), {"T": fw.sf("T", database="SHARED")})
        picture = lv.build(lr.run(self.project)).models[0].picture
        self.assertIn(["From a share"], [b.lines for b in picture.boxes.values()])

    def test_what_the_warehouse_adds_to_dbt_is_on_the_page(self):
        self.snow(fw.account(["dbo.T", "dbo.FIX"], writes=[("dbo.T", "dbo.FIX")]), nodes=[fl.dbt_node("model.p.t", "dbo", "T")])
        page = ld.page(lv.build(lr.run(self.project)))
        self.assertIn("What the warehouse adds", page)
        self.assertIn("is also filled outside dbt, from dbo.FIX", page)


class Shown(Base):
    def test_the_page_the_commands_and_the_status_screen_agree(self):
        one = self.sql(fw.database(["dbo.T"], procedures={"dbo.p": ["dbo.T"]}))
        report = lr.run(self.project)
        page = ld.page(lv.build(report))
        self.assertIn("Built outside dbt", page)
        for line in one.lines()[1:]:
            self.assertIn(ld.esc(line.strip()), page)
        self.assertNotIn("Every table and view a warehouse lists", ld.page(lv.build(report, "Test")), "one model's file has no panel")
        section = status._lineage(self.project)
        self.assertEqual(section.warehouses, [f"{one.title()}. {one.short()}"])
        self.assertIn("read 1 of 1 procedure", section.warehouses[0])
        code, out = command(self.project, script=scan_lineage)
        self.assertEqual(code, 0)
        for line in one.lines():
            self.assertIn(line, out)

    def test_a_warehouse_without_a_reader_has_no_status_line(self):
        self.set_up({"T": fl.db("Good")})
        self.assertEqual(status._lineage(self.project).warehouses, [])

    def test_the_counts_command(self):
        self.sql(fw.database(["dbo.T"], procedures={"dbo.p": ["dbo.T"]}))
        code, out = command(self.project, "--counts")
        self.assertEqual(code, 0)
        self.assertIn("Warehouse 1 (SQL Server, made up, as of 2026-01-02 00:00 UTC): 1 table and view", out)
        self.assertEqual(out.count("read 1 of 1 procedure"), 1, "said once")
        for name in ("dbo", "Test", "test-dw"):
            self.assertNotIn(name, out)
        self.assertFalse((self.project.root / "scans").exists() and any((self.project.root / "scans").rglob("*.json")), "nothing is saved")
        self.assertEqual(command(self.project, "--counts", "--where", "test-dw")[1], out)
        self.assertEqual(command(self.project, "--counts", "--where", "nope")[0], 1)

    def test_a_broken_setting_isnt_quoted_in_the_counts(self):
        self.sql(fw.database(["dbo.T"]))
        settings_edit.set_value(self.project.settings, "lineage.warehouses", [{**fw.WAREHOUSE, "name": "Secret Name"}])
        code, out = command(self.project, "--counts")
        self.assertEqual((code, "Secret Name" in out), (1, False))

    def test_with_no_model_at_all(self):
        self.sql(fw.database(["dbo.T"]))
        settings_edit.set_value(self.project.settings, "adapters.model_source", "none")
        code, out = command(self.project, "--counts")
        self.assertEqual(code, 0)
        self.assertIn("Used by Power BI: at least 0", out)


class Demo(unittest.TestCase):
    @unittest.skipUnless(HAS_MANIFEST, "needs the dbt manifest (dbt parse)")
    def test_section_7_of_the_plan(self):
        """The table in docs/plans/lineage_warehouse.md, written out by hand: dbt, other SQL, files, shares, nothing, not checked."""
        with tempfile.TemporaryDirectory() as tmp:
            report = lr.run(demo_copy(Path(tmp) / "demo"))
            found = {c.label: c for c in lo.count(report.built, report.scanned)}
        self.assertEqual({k: tuple(c.kinds[line] for line in lo.KINDS) for k, c in found.items()}, {
            "FEC warehouse": (11, 0, 3, 0, 0, 0), "Sales warehouse": (8, 1, 6, 0, 1, 0), "Finance warehouse": (0, 1, 0, 0, 3, 0),
            "Orders warehouse": (0, 1, 0, 0, 2, 0), "Stores cloud": (1, 2, 3, 2, 2, 1)})
        self.assertEqual({k: (sum(u.declared for u in c.unexplained), sum(u.possible for u in c.unexplained)) for k, c in found.items()}, {
            "FEC warehouse": (0, 0), "Sales warehouse": (0, 1), "Finance warehouse": (2, 0), "Orders warehouse": (1, 1), "Stores cloud": (0, 0)})


del Lineage


if __name__ == "__main__":
    unittest.main()
