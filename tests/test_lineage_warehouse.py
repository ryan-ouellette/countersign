"""What a warehouse says about itself (lineage step L2, commit 1): the common form, SQL Server's answers, how they join the graph,
the settings, the store and the command. Made-up, recorded answers only: nothing here connects to anything."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import fake_lineage as fl
from tests import fake_warehouse as fw
from tests import test_lineage
from tests.support import HAS_MANIFEST, ROOT, ScanProject, demo_copy
from tests.test_lineage import SECOND_ORG, Lineage

import scan_lineage
import scan_warehouse
from countersign_core import (lineage_graph as lg, lineage_rules as lr, lineage_store as ls, lineage_view as lv, rules, scan_store,
                              settings_edit, warehouse as wh, warehouse_sqlserver as ws, warehouse_store as store)
from countersign_core.project import Project


def parsed(answers: dict, databases=("DW",), max_rows=1000, max_procedures=50) -> wh.WarehouseRead:
    return ws.parse(answers, list(databases), fw.AT, max_rows, max_procedures)


class Names(unittest.TestCase):
    def test_a_dot_inside_quotes_doesnt_split_a_name(self):
        for text, wanted in (("a", ["a"]), ("dbo.T", ["dbo", "T"]), ("[My.DB].[dbo].[A ]]b]", ["My.DB", "dbo", "A ]b"]),
                             ('"x.y"."T ""q"""', ["x.y", 'T "q"']), ("srv.db..T", ["srv", "db", "", "T"]), ("DB . dbo . T", ["DB", "dbo", "T"])):
            self.assertEqual(wh.split_name(text), wanted, text)

    def test_what_isnt_a_name(self):
        for text in ("", "a.", "a.b.c.d.e", "[open", "a b", "a..b.c.d"):
            self.assertIsNone(wh.split_name(text), text)


class Answers(unittest.TestCase):
    """warehouse_sqlserver.parse."""

    def test_the_kinds(self):
        read = parsed({"DW": fw.database(["dbo.T"], {"dbo.V": ["dbo.T"]}, {"dbo.p": []}, {"dbo.S": "dbo.T"},
                                         [["dbo", "f", "IF "], ["dbo", "g", "FN"], ["dbo", "h", "TF"]])})
        self.assertEqual({n.name: k for n, k in read.objects.items()},
                         {"T": "table", "V": "view", "p": "procedure", "S": "synonym", "f": "function", "g": "function", "h": "function"})
        self.assertTrue(read.complete)

    def test_the_database_is_found_whatever_its_case(self):
        self.assertTrue(parsed({"dw": fw.database(["dbo.T"])}).complete)

    def test_exact_spelling_first_then_any_case_if_only_one_fits(self):
        read = parsed({"DW": fw.database(["dbo.Orders", "dbo.ORDERS", "dbo.Other"])})
        self.assertEqual(read.find("dw", "dbo", "Orders").name.name, "Orders")
        self.assertEqual(read.find("DW", "DBO", "OTHER").name.name, "Other")
        self.assertIn("different capital letters", read.find("DW", "dbo", "orders").why)

    def test_not_listed_isnt_called_missing(self):
        self.assertIn("the account can't see it, or it isn't there", parsed({"DW": fw.database()}).find("DW", "dbo", "T").why)

    def test_a_part_that_is_missing_refused_or_in_an_unknown_form(self):
        good = fw.database(["dbo.T"], {"dbo.V": ["dbo.T"]})
        for part in ("objects", "dependencies", "synonyms"):
            for answer, words in ((None, "no answer"), ({"error": 229, "message": fw.PLANTED[2]}, "error 229"),
                                  ({"error": fw.PLANTED[2]}, "refused or failed"), ({"columns": ["x"], "rows": []}, "doesn't know"),
                                  ({"columns": good[part]["columns"], "rows": [["short"]]}, "doesn't know"), ([], "doesn't know")):
                read = parsed({"DW": {**good, part: answer}})
                self.assertEqual(read.part("DW", part).state, wh.MISSING)
                self.assertIn(words, read.part("DW", part).why)
                self.assertNotIn(fw.PLANTED[2], json.dumps(read.as_dict()))
                self.assertFalse(read.complete)

    def test_an_object_kind_nobody_knows_makes_the_list_unusable(self):
        self.assertEqual(parsed({"DW": fw.database(["dbo.T"], others=[["dbo", "x", "ZZ"]])}).part("DW", "objects").state, wh.MISSING)

    def test_a_flag_that_is_neither_yes_nor_no_is_never_a_no(self):
        answers = fw.database(["dbo.T"], {"dbo.V": [fw.dep("dbo.V", "dbo.T", found=None)]})
        self.assertEqual(parsed({"DW": answers}).part("DW", "dependencies").state, wh.MISSING)

    def test_a_cut_off_answer_is_partial(self):
        tables = [f"dbo.T{i}" for i in range(1001)]
        read = parsed({"DW": fw.database(tables)})
        self.assertEqual(read.part("DW", "objects"), wh.Part(wh.PARTIAL, "cut off at 1000 rows (max_rows)"))
        self.assertIsNone(read.find("DW", "dbo", "T1").kind)
        self.assertEqual(parsed({"DW": fw.database(tables[:1000])}).part("DW", "objects").state, wh.PRESENT)

    def test_a_database_the_answers_dont_hold(self):
        read = parsed({"DW": fw.database(["dbo.T"])}, ["DW", "Other"])
        self.assertEqual((read.find("DW", "dbo", "T").kind, read.find("Other", "dbo", "T").kind), ("table", None))
        self.assertIn("isn't one this reader reads", read.find("Third", "dbo", "T").why)

    def test_an_error_on_one_procedure_leaves_the_others(self):
        read = parsed({"DW": fw.database(["dbo.T"], procedures={"dbo.a": ["dbo.T"], "dbo.b": {"error": 2020, "message": fw.PLANTED[2]}})})
        self.assertEqual((read.procedures_read, read.procedures_line()), ((1, 2), "read 1 of 2 procedures"))
        self.assertEqual([p.name for p in read.possible_builders(read.find("DW", "dbo", "T").name)], ["a"])
        self.assertEqual(read.part("DW", "possible_builders").state, wh.PARTIAL)

    def test_a_procedure_that_only_reads_a_table_is_no_builder(self):
        answer = fw.rows("possible_builders", [[None, "dbo", "T", True, False]])
        self.assertEqual(parsed({"DW": fw.database(["dbo.T"], procedures={"dbo.a": answer})}).builders, {})

    def test_the_procedure_limit_shows(self):
        read = parsed({"DW": fw.database(procedures={f"dbo.p{i}": [] for i in range(5)})}, max_procedures=3)
        self.assertEqual(read.procedures_line(), "read 3 of 5 procedures")

    def test_a_change_to_a_table_without_its_schema_isnt_read_in_full(self):
        read = parsed({"DW": fw.database(["dbo.T"], procedures={"dbo.a": [".T"]})})
        self.assertEqual((read.builders, read.procedures_line()), ({}, "read 0 of 1 procedure"))

    def test_how_many_procedures_isnt_known_without_the_list_of_objects(self):
        read = parsed({"DW": {**fw.database(procedures={"dbo.a": []}), "objects": {"error": 1}}})
        self.assertIn("isn't known", read.procedures_line())
        self.assertEqual(read.part("DW", "possible_builders").state, wh.MISSING)

    def test_no_procedures_at_all(self):
        self.assertEqual(parsed({"DW": fw.database(["dbo.T"])}).procedures_line(), "it has no procedures")

    def test_a_procedure_name_with_a_bracket(self):
        answers = fw.database(["dbo.T"], others=[["dbo", "a]b", "P"]])
        answers["possible_builders"]["[dbo].[a]]b]"] = fw.rows("possible_builders", [[None, "DBO", "t", False, True]])
        read = parsed({"DW": answers})
        self.assertEqual([p.name for p in read.possible_builders(wh.Name("DW", "dbo", "T"))], ["a]b"], "by the warehouse's own spelling")

    def test_the_saved_form_comes_back_the_same(self):
        read = parsed({"DW": fw.database(["dbo.T"], {"dbo.V": ["dbo.T", "Else.dbo.X"]}, {"dbo.p": ["dbo.T"]}, {"dbo.S": "srv.db.dbo.T"})})
        again = wh.WarehouseRead.from_dict(json.loads(json.dumps(read.as_dict())))
        self.assertEqual(again.as_dict(), read.as_dict())
        self.assertEqual(again.find("DW", "dbo", "V"), read.find("DW", "dbo", "V"))


class Read(Lineage):
    """The reader's answers in the graph."""

    def warehouse(self, databases: dict, tables: dict[str, str], read: dict | None = None, warehouse: dict | None = None, **options):
        fw.write(self.project.root, databases)
        entry = {**fw.WAREHOUSE, "read": {**fw.READ, **(read or {})}, **(warehouse or {})}
        self.set_up(tables, warehouses=[entry], **options)
        return self.rows()

    def one_of(self, answers: dict, m: str = None, **options):
        return self.warehouse({"DW": answers}, {"T": m or fl.db("V")}, **options)["T"]

    def test_a_view_is_followed_to_a_loaded_table(self):
        row = self.one_of(fw.database(["dbo.Loaded"], {"dbo.V": ["dbo.Loaded"]}))
        self.assertRow(row, lg.TRACED, rules.PASSED)

    def test_a_view_on_a_dbt_model_takes_dbts_own_box(self):
        self.assertRow(self.one_of(fw.database(["dbo.Good"], {"dbo.V": ["dbo.Good"]})), lg.TRACED, rules.PASSED)
        keys = set(lr.run(self.project).built.graph.nodes)
        self.assertIn("dbt:model.p.good", keys)
        self.assertNotIn("wh:test-dw:dbo.good", keys)

    def test_a_view_with_one_bad_branch_is_partly_traced(self):
        row = self.one_of(fw.database(["dbo.Loaded", "dbo.Bad"], {"dbo.V": ["dbo.Loaded", "dbo.Bad"]}))
        self.assertRow(row, lg.PARTLY, rules.FAILED, "dbo.Bad")

    def test_views_on_views_a_function_and_a_synonym(self):
        answers = fw.database(["dbo.Loaded"], {"dbo.V": ["dbo.f"], "dbo.W": ["dbo.S"]}, synonyms={"dbo.S": "[dbo].[Loaded]"},
                              others=[["dbo", "f", "IF"]])
        answers["dependencies"]["rows"].append(fw.dep("dbo.f", "dbo.W"))
        self.assertRow(self.one_of(answers), lg.TRACED, rules.PASSED)

    def test_a_table_nothing_fills_is_broken_and_says_what_was_looked_for(self):
        row = self.one_of(fw.database(["dbo.V"]))
        self.assertRow(row, lg.BROKEN, rules.FAILED, "no dbt model, load record or view builds it, and SQL Server doesn't record")
        self.assertEqual(row.builders, ["Possible builder: none found (it has no procedures)"])

    def test_possible_builders_are_named_and_counted(self):
        names = {f"dbo.p{i}": ["dbo.V"] for i in range(5)}
        row = self.one_of(fw.database(["dbo.V"], procedures={**names, "dbo.z": {"error": 2020}}))
        self.assertRow(row, lg.BROKEN, rules.FAILED)
        self.assertEqual(row.builders, ["Possible builders: the procedures dbo.p0, dbo.p1, dbo.p2 and 2 more have code that changes it. "
                                        "Nothing shows that any of them ran (read 5 of 6 procedures, so there may be others)"])
        self.assertTrue(row.todo[0].startswith("Ask whether dbo.p0 or dbo.p1 or dbo.p2 fills dbo.V"))

    def test_a_full_read_says_how_many_procedures(self):
        row = self.one_of(fw.database(["dbo.V"], procedures={"dbo.p": ["dbo.V"], "dbo.q": []}))
        self.assertIn("(read 2 of 2 procedures)", row.builders[0])

    def test_a_possible_builder_is_not_in_the_graph(self):
        self.one_of(fw.database(["dbo.V", "dbo.Loaded"], procedures={"dbo.p": ["dbo.V"]}))
        self.assertNotIn("dbo.p", json.dumps(lr.run(self.project).built.graph.as_dict()))

    def test_a_table_that_ends_well_has_no_builder_note(self):
        row = self.one_of(fw.database(["dbo.Loaded"], procedures={"dbo.p": ["dbo.Loaded"]}), fl.db("Loaded"))
        self.assertEqual((row.lineage, row.builders), (lg.TRACED, []))

    def test_a_view_that_cant_be_pinned_down(self):
        for reads, words in (([fw.dep("dbo.V", ".T")], "without its schema"), ([fw.dep("dbo.V", "dbo.T", found=0)], "couldn't find"),
                             ([fw.dep("dbo.V", "dbo.T", ambiguous=True)], "how it is run"),
                             ([fw.dep("dbo.V", "dbo.T", caller=True)], "how it is run"), ([], "records nothing this view reads")):
            self.assertRow(self.one_of(fw.database(["dbo.T"], {"dbo.V": reads})), lg.COULDNT, rules.NOT_CHECKED, words)

    def test_a_declared_source_closes_a_view_that_cant_be_pinned_down(self):
        mine = {"id": "d", "label": "Legacy", "kind": "database", "owner": "Team", "matches": [{"warehouse": "test-dw", "table": "V"}]}
        answers = fw.database(["dbo.T"], {"dbo.V": [fw.dep("dbo.V", ".T")]})
        self.assertRow(self.one_of(answers, declared_sources=[mine]), lg.DECLARED, rules.PASSED)
        self.assertRow(self.one_of({**answers, "dependencies": {"error": 229}}, declared_sources=[mine]), lg.COULDNT, rules.NOT_CHECKED)

    def test_a_declared_source_doesnt_hide_a_views_broken_branch(self):
        mine = {"id": "d", "label": "Legacy", "kind": "database", "owner": "Team", "matches": [{"warehouse": "test-dw", "table": "V"}]}
        self.assertRow(self.one_of(fw.database(["dbo.Bad"], {"dbo.V": ["dbo.Bad"]}), declared_sources=[mine]), lg.BROKEN, rules.FAILED)

    def test_a_declared_table_behind_a_view_by_address(self):
        mine = {"id": "d", "label": "ERP", "kind": "database", "owner": "ERP team",
                "matches": [{"type": "Sql", "server": fl.SERVER, "database": "DW", "schema": "erp"}]}
        row = self.one_of(fw.database(["erp.T"], {"dbo.V": ["erp.T"]}), declared_sources=[mine])
        self.assertRow(row, lg.DECLARED, rules.PASSED)
        self.assertEqual(row.owner, "ERP team")

    def test_a_dbt_source_that_is_a_view_is_followed(self):
        nodes = [fl.dbt_node("model.p.m", "dbo", "V", "source.p.raw.v"), fl.dbt_node("source.p.raw.v", "raw", "v")]
        answers = fw.database(["dbo.V", "dbo.Loaded"], {"raw.v": ["dbo.Loaded"]})
        self.assertRow(self.one_of(answers, nodes=nodes), lg.TRACED, rules.PASSED)
        broken = self.one_of(fw.database(["dbo.V", "raw.v"]), nodes=nodes)
        self.assertRow(broken, lg.BROKEN, rules.FAILED, "dbt reads it as a source")

    def test_a_loop_of_views_couldnt_be_checked(self):
        self.assertRow(self.one_of(fw.database([], {"dbo.V": ["dbo.W"], "dbo.W": ["dbo.V"]})), lg.COULDNT, rules.NOT_CHECKED, "loop")

    def test_reading_itself_isnt_a_loop(self):
        self.assertRow(self.one_of(fw.database(["dbo.Loaded"], {"dbo.V": ["dbo.V", "dbo.Loaded"]})), lg.TRACED, rules.PASSED)

    def test_a_long_chain_of_views_doesnt_run_out_of_stack(self):
        views = {f"dbo.V{i}": [f"dbo.V{i + 1}"] for i in range(990)}
        row = self.one_of(fw.database(["dbo.V990"], views), fl.db("V0"), read={"max_rows": 5000})
        self.assertRow(row, lg.COULDNT, rules.NOT_CHECKED, "steps back")

    def test_names_that_differ_only_in_case_stay_apart(self):
        answers = fw.database(["dbo.ORD", "dbo.Loaded"], {"dbo.Ord": ["dbo.Loaded"]})
        rows = self.warehouse({"DW": answers}, {"T": fl.db("ORD"), "V": fl.db("Ord"), "Neither": fl.db("ord")})
        self.assertEqual([rows[t].lineage for t in ("T", "V", "Neither")], [lg.BROKEN, lg.TRACED, lg.COULDNT])

    def test_a_procedure_isnt_a_table(self):
        self.assertRow(self.one_of(fw.database(procedures={"dbo.V": []})), lg.COULDNT, rules.NOT_CHECKED, "it's a procedure")

    def test_another_database_the_reader_reads(self):
        two = {"read": {"databases": ["DW", "Stage"]}}
        answers = {"DW": fw.database([], {"dbo.V": ["Stage.dbo.Loaded"]}), "Stage": fw.database(["dbo.Loaded"])}
        row = self.warehouse(answers, {"T": fl.db("V")}, **two)["T"]
        self.assertRow(row, lg.BROKEN, rules.FAILED, "Stage.dbo.Loaded")      # the load record is the main database's

    def test_a_dbt_model_of_one_database_isnt_taken_for_a_table_of_another(self):
        nodes = [{**n, "database": "DW"} for n in fl.GOOD_NODES]
        answers = {"DW": fw.database(["dbo.Good"], {"dbo.V": ["Stage.dbo.Good"]}), "Stage": fw.database(["dbo.Good"])}
        rows = self.warehouse(answers, {"T": fl.db("V"), "G": fl.db("Good")}, {"databases": ["DW", "Stage"]}, nodes=nodes)
        self.assertEqual((rows["T"].lineage, rows["G"].lineage), (lg.BROKEN, lg.TRACED))

    def test_the_database_tells_two_dbt_items_apart(self):
        nodes = [{**n, "database": "DW"} for n in fl.GOOD_NODES] + [{**fl.dbt_node("model.q.good", "dbo", "good"), "database": "Stage"}]
        answers = {"DW": fw.database(["dbo.Good"]), "Stage": fw.database(["dbo.good"])}
        self.assertRow(self.warehouse(answers, {"T": fl.db("Good")}, {"databases": ["DW", "Stage"]}, nodes=nodes)["T"],
                       lg.TRACED, rules.PASSED)

    def test_another_database_or_server_in_settings_is_followed(self):
        fw.write(self.project.root, {"DW": fw.database([], {"dbo.V": ["Else.dbo.X"], "dbo.W": [fw.dep("dbo.W", "Far.dbo.X", "linked")]})})
        fw.write(self.project.root, {"Else": fw.database(["dbo.X"])}, "records/else")
        fw.write(self.project.root, {"Far": fw.database(["dbo.X"])}, "records/far")

        def other(name, server, database):
            return {**fw.WAREHOUSE, "name": name, "label": name, "sources": [{"type": "Sql", "server": server, "database": database}],
                    "dbt_manifest": None, "load_records": [], "export_records": [],
                    "read": {**fw.READ, "databases": [database], "recorded": f"records/{name}"}}
        self.set_up({"T": fl.db("V"), "U": fl.db("W")}, warehouses=[fw.WAREHOUSE, other("else", fl.SERVER, "Else"), other("far", "linked", "Far")])
        rows = self.rows()
        self.assertRow(rows["T"], lg.BROKEN, rules.FAILED, "dbo.X in else")
        self.assertRow(rows["U"], lg.BROKEN, rules.FAILED, "dbo.X in far")
        self.set_up({"T": fl.db("V"), "U": fl.db("W")}, warehouses=[fw.WAREHOUSE])
        self.assertEqual({r.lineage for r in self.rows().values()}, {lg.COULDNT})

    def test_a_server_pattern_and_another_database(self):
        entry = {"sources": [{"type": "Sql", "server": "*.contoso.example", "database": "DW"}]}
        row = self.one_of(fw.database([], {"dbo.V": ["Else.dbo.X"]}), warehouse=entry)
        self.assertRow(row, lg.COULDNT, rules.NOT_CHECKED, "no exact server")

    def test_a_load_record_is_enough_when_the_warehouse_wasnt_read(self):
        self.assertRow(self.one_of({}, fl.db("Loaded")), lg.TRACED, rules.PASSED)

    def test_a_load_record_and_a_view_are_two_branches(self):
        row = self.one_of(fw.database(["dbo.Bad"], {"dbo.Loaded": ["dbo.Bad"]}), fl.db("Loaded"))
        self.assertRow(row, lg.PARTLY, rules.FAILED, "dbo.Bad")

    def test_a_read_nobody_can_use(self):
        path = self.project.root / "records" / "warehouse" / "answers.json"
        for damage, words in ((lambda: path.unlink(), "doesn't exist"), (lambda: path.write_text("{x"), "isn't valid JSON"),
                              (lambda: path.write_text("{}"), "doesn't hold recorded SQL Server answers")):
            self.one_of(fw.database(["dbo.V"]))
            damage()
            report = lr.run(self.project)
            self.assertRow(report.rows[0], lg.COULDNT, rules.NOT_CHECKED, words)
            self.assertTrue(any(n.startswith("Test warehouse: not read: ") for n in report.notes))
            self.assertTrue(any("scan_warehouse.py --read" in card for card in report.rows[0].todo))

    def test_what_built_it(self):
        self.one_of(fw.database(["dbo.V"]))
        answers = {q: a for q, a, _ in lv.build(lr.run(self.project)).models[0].tables[0].asked[0][1]}
        self.assertEqual(answers["A view?"], "No")
        self.one_of({})
        answers = {q: a for q, a, _ in lv.build(lr.run(self.project)).models[0].tables[0].asked[0][1]}
        self.assertEqual(answers["A view?"], "Not checked")

    def test_a_view_is_drawn_between_and_on_the_way_from_its_source(self):
        self.one_of(fw.database(["dbo.Loaded"], {"dbo.V": ["dbo.Loaded"]}))
        view = lv.build(lr.run(self.project))
        boxes = {b.kind for b in view.models[0].tables[0].picture.boxes.values()}
        self.assertTrue(boxes)
        self.assertNotIn("dbo.V", " ".join(name for name, _ in view.sources))
        self.assertTrue(any("Loaded" in name or "loaded" in name for name, _ in view.sources))

    def test_a_reader_turned_off_is_l1(self):
        off = {k: v for k, v in fw.WAREHOUSE.items() if k != "read"}
        self.set_up({"T": fl.db("V")}, warehouses=[{**off, "reader": "none"}])
        self.assertRow(self.rows()["T"], lg.BROKEN, rules.FAILED, "no dbt model or load record builds it")


class Saved(Lineage):
    """from: saved, with reads this test saves itself."""

    def saved(self, hours: float, stand_in: bool = False, name: str = "test-dw") -> str:
        now = dt.datetime.now(dt.timezone.utc)
        record = store.record_of(name, parsed({"DW": fw.database(["dbo.Loaded"], {"dbo.V": ["dbo.Loaded"]})}), stand_in=stand_in)
        record["read"]["read_at"] = store.now_text(now - dt.timedelta(hours=hours))
        return store.save(self.project, record).stem

    def setUp(self):
        super().setUp()
        self.set_up({"T": fl.db("V")}, warehouses=[{**fw.WAREHOUSE, "read": {**fw.READ, "from": "saved", "recorded": None}}])

    def test_the_newest_real_read_is_used(self):
        self.assertRow(self.rows()["T"], lg.COULDNT, rules.NOT_CHECKED, "hasn't been read yet")
        self.saved(1)
        self.assertRow(self.rows()["T"], lg.TRACED, rules.PASSED)

    def test_an_old_read_isnt_used(self):
        self.saved(25)
        self.assertRow(self.rows()["T"], lg.COULDNT, rules.NOT_CHECKED, "more than 24 hours ago")

    def test_a_made_up_read_or_another_warehouses_is_never_taken_for_it(self):
        self.saved(1, stand_in=True)
        self.saved(1, name="other")
        self.assertRow(self.rows()["T"], lg.COULDNT, rules.NOT_CHECKED, "hasn't been read yet")

    def test_a_damaged_read(self):
        path = store.scan_store.scans_dir(self.project, store.WAREHOUSE_DIR) / f"{self.saved(1)}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        for broken in ({**data, "read_format": 99}, {**data, "read": {}}, {**data, "read": None}):
            path.write_text(json.dumps(broken), encoding="utf-8")
            self.assertRow(self.rows()["T"], lg.COULDNT, rules.NOT_CHECKED, "isn't in a form")
        path.write_text("{", encoding="utf-8")
        self.assertRow(self.rows()["T"], lg.COULDNT, rules.NOT_CHECKED, "can't be opened")

    def test_pruned_by_warehouse_and_refused_unless_ignored(self):
        for _ in range(3):
            self.saved(1)
        self.saved(1, name="other")
        store.prune(self.project, 1)
        self.assertEqual(sorted(store.load(self.project, r)["warehouse"] for r in store.runs(self.project)), ["other", "test-dw"])
        (self.project.root / ".gitignore").write_text("", encoding="utf-8")
        with self.assertRaises(scan_store.ScanStoreError):
            self.saved(1)


class WarehouseSettings(ScanProject):
    refused = test_lineage.Settings.refused

    def test_the_read_block(self):
        for change, words in (({"from": "live"}, "read.from"), ({"recorded": None}, "read.recorded"), ({"recorded": "../x"}, "relative path"),
                              ({"recorded": "scans/warehouse"}, "may not be inside"), ({"address": "*.contoso.example"}, "exact host"),
                              ({"address": "https://sql.contoso.example"}, "exact host"), ({"databases": []}, "at least one"),
                              ({"databases": ["D*"]}, "exact name"), ({"databases": ["DW", "dw"]}, "listed twice"),
                              ({"max_rows": 999}, "1000 to"), ({"max_procedures": 0}, "from 1"), ({"max_age_hours": 0}, "from 1"),
                              ({"history_days": 9}, "doesn't know")):
            self.refused("warehouses", [{**fw.WAREHOUSE, "read": {**fw.READ, **change}}], words)

    def test_a_reader_needs_a_read_block_and_none_refuses_one(self):
        self.refused("warehouses", [{k: v for k, v in fw.WAREHOUSE.items() if k != "read"}], "because reader is sqlserver")
        self.refused("warehouses", [{**fw.WAREHOUSE, "reader": "none"}], "goes only with a reader")
        self.refused("warehouses", [{**fw.WAREHOUSE, "read": {k: v for k, v in fw.READ.items() if k != "secret"}}], "missing secret")

    def test_a_secret_typed_in_settings_is_refused_and_never_repeated(self):
        typed = "made-up-pass-9931"
        for change in ({"secret": typed}, {"address": f"{typed}@x"}, {typed: 1}):
            said = self.refused("warehouses", [{**fw.WAREHOUSE, "read": {**fw.READ, **change}}], "warehouses[0].read")
            self.assertNotIn(typed, said)

    def test_a_database_named_after_a_person_is_refused(self):
        said = self.refused("warehouses", [{**fw.WAREHOUSE, "read": {**fw.READ, "databases": ["jordan.sample" + "@" + "contoso.example"]}}],
                            "databases[0]: names a person")
        self.assertNotIn("jordan", said)


class Command(Lineage):
    def command(self, *args, script=scan_warehouse):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COUNTERSIGN_ROOT": str(self.project.root)}), mock.patch("sys.argv", ["x", *args]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), self.assertRaises(SystemExit) as e:
            script.main()
        return e.exception.code, out.getvalue()

    def setUp(self):
        super().setUp()
        fw.write(self.project.root, {"DW": fw.database(["dbo.T"], procedures={"dbo.p": ["dbo.T"], "dbo.q": {"error": 2020}}, planted=True)})
        self.set_up({"T": fl.db("T")}, warehouses=[fw.WAREHOUSE])

    def test_read_prints_counts_and_never_a_table(self):
        code, out = self.command("--read")
        self.assertEqual(code, 0)
        self.assertIn("read 1 of 2 procedures", out)
        self.assertIn("1 table, 0 views", out)
        self.assertNotIn("dbo.", out)
        saved = store.load(self.project, store.runs(self.project)[0])
        self.assertEqual((saved["warehouse"], saved["stand_in"], saved["complete"]), ("test-dw", True, False))
        self.assertIn("-sqlserver-", self.command("--list")[1])

    def test_the_dry_run_prints_every_statement_and_opens_nothing(self):
        (self.project.root / "records" / "warehouse" / "answers.json").unlink()
        code, out = self.command("--dry-run")
        self.assertEqual(code, 0)
        for words in ("sys.objects", "sys.sql_expression_dependencies", "sys.synonyms", "dm_sql_referenced_entities", "a live read would be refused"):
            self.assertIn(words, out)
        self.assertEqual(store.runs(self.project), [])

    def test_the_setup_statements(self):
        code, out = self.command("--setup-sql", "--where", "test-dw")
        self.assertEqual(code, 0)
        self.assertIn("GRANT VIEW DEFINITION TO countersign_reader;", out)
        self.assertNotIn("PASSWORD =", out.upper())

    def test_nothing_configured_skipped_and_broken(self):
        self.assertEqual(self.command("--read", "--where", "nope")[0], 1)
        fw.write(self.project.root, {}, reader="other")
        self.assertEqual(self.command("--read")[0], 1)
        settings_edit.set_value(self.project.settings, "lineage.warehouses", [{**fw.WAREHOUSE, "read": {**fw.READ, "from": "saved"}}])
        code, out = self.command("--read", "--if-configured")
        self.assertEqual((code, "skipped" in out), (0, True))
        settings_edit.set_value(self.project.settings, "lineage.warehouses", [])
        self.assertEqual((self.command("--read")[0], self.command("--read", "--if-configured")[0]), (1, 0))

    def test_the_lineage_command_shows_the_possible_builder(self):
        code, out = self.command("--checks", script=scan_lineage)
        self.assertEqual(code, 0)
        self.assertIn("    Possible builder: the procedure dbo.p has code that changes it. Nothing shows that it ran (read 1 of 2 procedures", out)


class Demo(unittest.TestCase):
    @unittest.skipUnless(HAS_MANIFEST, "needs the dbt manifest (dbt parse)")
    def test_the_scanned_models(self):
        """Section 8.3 of docs/plans/lineage_warehouse.md, written out by hand."""
        rows = {r["subject"]: r["lineage"] for r in ls.expected(Project(ROOT))["scan_rows"]}
        self.assertEqual({k.split(" / ", 1)[1]: v for k, v in rows.items()}, {
            "Finance Model / Revenue": lg.DECLARED, "Finance Model / Customer": lg.DECLARED, "Finance Model / Date": lg.NO_SOURCE,
            "Budget Model / Budget": lg.DECLARED, "Budget Model / CostCentre": lg.BROKEN, "Sales Model / Orders": lg.DECLARED,
            "Sales Model / Product": lg.BROKEN, "Campaign Spend Upload / fec_ie_2024": lg.BROKEN,
            "Marketing Model / (the whole model)": lg.COULDNT})

    def test_the_demos_warehouses(self):
        """The object counts behind section 7 of the plan: tables and views, without procedures."""
        with tempfile.TemporaryDirectory() as tmp:
            built = lr.run(demo_copy(Path(tmp) / "demo")).built.builder
        counted = {w.name: sum(k in wh.COUNTED for k in w.read.objects.values()) for w in built.warehouses if w.read}
        self.assertEqual(counted, {"contoso-sales-dw": 16, "contoso-finance-dw": 4, "contoso-orders-dw": 3, "contoso-stores-cloud": 11})

    def test_the_second_organization_can_turn_the_reader_on_from_settings_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "coffee"
            shutil.copytree(SECOND_ORG, root)
            project = Project(root)
            from countersign_core.settings import load_setting
            entry, = load_setting(project, "lineage.warehouses")
            source = entry["sources"][0]
            fw.write(root, {source["database"]: fw.database()})
            settings_edit.set_value(project.settings, "lineage.warehouses", [
                {**entry, "reader": "sqlserver", "read": {**fw.READ, "databases": [source["database"]]}}])
            rows = {r.table: r.lineage for r in lr.run(project).rows}
        self.assertEqual((rows["Cups Sold"], rows["Loyalty Cards"]), (lg.TRACED, lg.COULDNT), "a table the reader doesn't list isn't broken")


if __name__ == "__main__":
    unittest.main()
