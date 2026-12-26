"""Lineage, upstream (lineage step L1, commit 2, R-051): every source of a query, the six statuses, matching with dbt, load and
export records, declared sources, owners, the store and the command. Made-up models and records only."""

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
from tests.support import HAS_MANIFEST, ROOT, ScanProject, demo_copy

import export_marts
import load_fec
import scan_lineage
from countersign_core import (lineage_graph as lg, lineage_rules as lr, lineage_store as ls, m_source as ms, rules,
                              settings as org, settings_edit)
from countersign_core.project import Project

GOOD, LOADED, BAD = fl.db("Good"), fl.db("Loaded"), fl.db("Nowhere")
WEB = 'Json.Document(Web.Contents("https://feed.contoso.example/rates?key=k"))'
UNKNOWN = 'Contoso.Feed("x")'
TYPED = '#table({"a"}, {{1}})'
FEED = {"id": "feed", "label": "Rates feed", "kind": "web feed", "owner": "Treasury team",
        "matches": [{"host": "feed.contoso.example"}]}
SECOND_ORG = ROOT / "fixtures" / "lineage" / "second_org"


def both(*parts: str) -> str:
    return f"Table.Combine({{{', '.join(parts)}}})"


class EverySource(unittest.TestCase):
    """m_source.sources_of."""

    def found(self, m, queries=None, params=None, depth=5):
        return [(o.kind, o.name) for o in ms.sources_of(m, queries or {}, params or {}, depth)]

    def reasons(self, m, queries=None, depth=5):
        return " | ".join(o.reason or "" for o in ms.sources_of(m, queries or {}, {}, depth))

    def test_a_merge_gives_both_sides(self):
        m = f'let A = {GOOD}, B = Csv.Document(File.Contents("D:\\x\\b.csv")), J = Table.NestedJoin(A, "k", B, "k", "B") in J'
        self.assertEqual(self.found(m), [(ms.DATABASE, "Good"), (ms.FILE, "b.csv")])

    def test_an_append_of_other_queries_follows_each_one(self):
        self.assertEqual(self.found("Table.Combine({A, B})", {"A": GOOD, "B": LOADED}),
                         [(ms.DATABASE, "Good"), (ms.DATABASE, "Loaded")])

    def test_typed_rows_merged_with_a_table_hide_neither(self):
        self.assertEqual(self.found(both(GOOD, TYPED)), [(ms.DATABASE, "Good"), (ms.ENTERED, None)])

    def test_two_servers_with_the_same_table_are_two_sources(self):
        found = ms.sources_of(both(fl.db("T", server="one"), fl.db("T", server="two")), {}, {})
        self.assertEqual([o.server for o in found], ["one", "two"])

    def test_a_step_nothing_uses_isnt_a_source(self):
        self.assertEqual(self.found(f"let Old = {UNKNOWN}, New = {GOOD} in New"), [(ms.DATABASE, "Good")])

    def test_a_let_inside_a_call(self):
        self.assertEqual(self.found(f"let S = Table.FromRows(Json.Document(Binary.Decompress(Binary.FromText(\"x\"))), "
                                    f"let _t = type text in type table [a = _t]) in S"), [(ms.ENTERED, None)])

    def test_snowflake_navigation_keeps_database_and_schema(self):
        m = ('let S = Snowflake.Databases("a.example", "WH"), D = S{[Name="DB",Kind="Database"]}[Data], '
             'C = D{[Name="PUB",Kind="Schema"]}[Data], T = C{[Name="ORD",Kind="Table"]}[Data] in T')
        o, = ms.sources_of(m, {}, {})
        self.assertEqual((o.type, o.server, o.database, o.schema, o.name), ("Snowflake", "a.example", "DB", "PUB", "ORD"))

    def test_native_sql_reads_every_table_and_says_what_it_cant(self):
        m = ('Value.NativeQuery(Sql.Database("s", "d"), "SELECT * FROM dbo.A JOIN Other.dbo.B ON 1=1 CROSS APPLY dbo.f(1) x")')
        found = ms.sources_of(m, {}, {})
        self.assertEqual([(o.database, o.name) for o in found if o.kind == ms.DATABASE], [("d", "A"), ("Other", "B")])
        self.assertIn("a table function", self.reasons(m))

    def test_a_cte_is_not_a_table_and_the_table_behind_it_is(self):
        reads, why = ms.sql_reads("WITH x AS (SELECT * FROM dbo.A) SELECT * FROM x", "tsql")
        self.assertEqual((reads, why), ([(None, "dbo", "A")], []))

    def test_temporary_tables_staged_files_and_procedures_cant_be_told(self):
        self.assertIn("temporary", ms.sql_reads("SELECT * FROM #t", "tsql")[1][0])
        self.assertTrue(ms.sql_reads("SELECT * FROM @stage/x", "snowflake")[1])
        self.assertIn("EXEC", ms.sql_reads("EXEC dbo.x", "tsql")[1][0])

    def test_loops_depth_and_dynamic_parts_are_reasons(self):
        self.assertIn("loop", self.reasons("A", {"A": "B", "B": "A"}))
        self.assertIn("loop", self.reasons("let a = b, b = a in a"))
        self.assertIn("queries deep", self.reasons("Q0", {f"Q{i}": f"Q{i + 1}" for i in range(10)}, depth=3))
        self.assertIn("built from parts", self.reasons('Sql.Database(Text.Lower("S"), "d"){[Schema="a",Item="b"]}[Data]'))
        self.assertIn("isn't a query", self.reasons("Missing"))
        self.assertIn("can't be followed", self.reasons('Expression.Evaluate("1")'))
        self.assertIn("handed to another function", self.reasons('List.Transform({"a"}, File.Contents)'))

    def test_brackets_that_dont_match_are_unknown(self):
        self.assertEqual(self.found("let A = Table.Combine({ in A")[0][0], ms.UNKNOWN)

    def test_a_table_on_a_shared_connection(self):
        o, = ms.entity_source('AnalysisServices.Database("powerbi://x", "Other")', "Customers", None, {}, {})
        self.assertEqual((o.kind, o.database, o.name), (ms.MODEL, "Other", "Customers"))
        o, = ms.entity_source('Sql.Database("s", "d")', "Orders", "dbo", {}, {})
        self.assertEqual((o.kind, o.schema, o.name), (ms.DATABASE, "dbo", "Orders"))
        self.assertEqual(ms.entity_source(UNKNOWN, "x", None, {}, {})[0].kind, ms.UNKNOWN)


class GraphWalk(unittest.TestCase):
    @staticmethod
    def graph(ends: dict[str, list[str]], edges: list[tuple[str, str]]) -> lg.Graph:
        g = lg.Graph()
        for key in {k for e in edges for k in e} | set(ends):
            g.add(lg.Node(key, "x", key, tuple(lg.End(s, s) for s in ends.get(key, ()))))
        for a, b in edges:
            g.link(a, b, "reads", lg.BY_RECORD, "test")
        return g

    def status(self, g, hops=20):
        return lg.status_of([r.end for r in lg.trace(g, "t", hops).ends])

    def test_every_mix_of_ends(self):
        good, decl, bad, unk, typed = lg.RECORDED, lg.DECLARED_END, lg.BROKEN_END, lg.UNKNOWN_END, lg.TYPED
        for ends, expected in (([good], lg.TRACED), ([good, good], lg.TRACED), ([decl], lg.DECLARED), ([good, decl], lg.DECLARED),
                               ([good, bad], lg.PARTLY), ([good, unk], lg.PARTLY), ([decl, bad], lg.PARTLY),
                               ([decl, unk], lg.PARTLY), ([bad], lg.BROKEN), ([bad, unk], lg.BROKEN), ([unk], lg.COULDNT),
                               ([typed], lg.NO_SOURCE), ([typed, good], lg.TRACED), ([typed, bad], lg.BROKEN),
                               ([typed, unk], lg.COULDNT), ([], lg.COULDNT)):
            self.assertEqual(lg.status_of([lg.End(s, s) for s in ends]), expected, ends)
        self.assertEqual(lg.status_of([lg.End(typed, ""), lg.End(good, "")], typed_is_fine=False), lg.PARTLY)

    def test_a_loop_is_never_traced(self):
        g = self.graph({"end": [lg.RECORDED]}, [("a", "t"), ("b", "a"), ("a", "b"), ("end", "b")])
        self.assertEqual(self.status(g), lg.PARTLY)
        self.assertEqual(self.status(self.graph({}, [("a", "t"), ("t", "a")])), lg.COULDNT)

    def test_too_many_steps_is_never_traced(self):
        edges = [("n1", "t"), ("n2", "n1"), ("n3", "n2")]
        g = self.graph({"n3": [lg.RECORDED]}, edges)
        self.assertEqual((self.status(g, 3), self.status(g, 2)), (lg.TRACED, lg.COULDNT))

    def test_a_node_nothing_is_known_about_is_never_traced(self):
        self.assertEqual(self.status(self.graph({}, [("a", "t")])), lg.COULDNT)

    def test_a_shared_node_reached_twice_isnt_a_loop(self):
        g = self.graph({"end": [lg.RECORDED]}, [("a", "t"), ("b", "t"), ("end", "a"), ("end", "b")])
        self.assertEqual(self.status(g), lg.TRACED)

    def test_the_order_things_are_added_in_changes_nothing(self):
        nodes = [lg.Node("a", "x", "one", (lg.End("broken", "r"),)), lg.Node("a", "x", "two", (lg.End("recorded", "s"),)),
                 lg.Node("b", "x", "b")]
        made = []
        for order in (nodes, nodes[::-1]):
            g = lg.Graph()
            for n in order:
                g.add(n)
            made.append(g.as_dict())
        self.assertEqual(*made)


class Lineage(ScanProject):
    def set_up(self, tables, **kw):
        fl.set_up(self.project, settings_edit.set_value, tables, **kw)

    def rows(self, tables=None, **kw) -> dict[str, lr.Row]:
        if tables is not None:
            self.set_up(tables, **kw)
        return {r.table: r for r in lr.run(self.project).rows}

    def one(self, m, **kw) -> lr.Row:
        return self.rows({"T": m}, **kw)["T"]

    def assertRow(self, row, lineage, status, *words):
        self.assertEqual((row.lineage, row.status), (lineage, status), row.reasons)
        for w in words:
            self.assertIn(w, "; ".join(row.reasons + row.notes))


class Statuses(Lineage):
    def test_each_status_and_mix_of_branches(self):
        P, F, N = rules.PASSED, rules.FAILED, rules.NOT_CHECKED
        rows = self.rows({"dbt": GOOD, "loaded": LOADED, "merged": both(GOOD, LOADED), "partly": both(GOOD, BAD),
                          "partly unknown": both(GOOD, UNKNOWN), "broken": BAD, "broken and unknown": both(BAD, UNKNOWN),
                          "unknown": UNKNOWN, "typed": TYPED, "typed and good": both(TYPED, GOOD), "declared": WEB,
                          "declared and good": both(WEB, GOOD), "declared and broken": both(WEB, BAD),
                          "native": f'Value.NativeQuery(Sql.Database("{fl.SERVER}", "DW"), "SELECT * FROM dbo.Good, dbo.Nowhere")'},
                         declared_sources=[FEED])
        want = {"dbt": (lg.TRACED, P), "loaded": (lg.TRACED, P), "merged": (lg.TRACED, P), "partly": (lg.PARTLY, F),
                "partly unknown": (lg.PARTLY, F), "broken": (lg.BROKEN, F), "broken and unknown": (lg.BROKEN, F),
                "unknown": (lg.COULDNT, N), "typed": (lg.NO_SOURCE, P), "typed and good": (lg.TRACED, P),
                "declared": (lg.DECLARED, P), "declared and good": (lg.DECLARED, P), "declared and broken": (lg.PARTLY, F),
                "native": (lg.PARTLY, F)}
        self.assertEqual({t: (r.lineage, r.status) for t, r in rows.items()}, want)
        self.assertTrue(rows["native"].native)
        self.assertEqual(len(rows["broken and unknown"].reasons), 2)

    def test_no_source_follows_its_setting(self):
        self.set_up({"typed": TYPED, "mixed": both(TYPED, GOOD)})
        settings_edit.set_value(self.project.settings, "model_checks.lineage.no_source", "fail")
        rows = self.rows()
        self.assertRow(rows["typed"], lg.NO_SOURCE, rules.FAILED, "typed in")
        self.assertRow(rows["mixed"], lg.PARTLY, rules.FAILED, "typed in")

    def test_calculated_tables_follow_what_they_use(self):
        rows = self.rows({"Good": GOOD, "Bad one": BAD, "Alone": "dax:CALENDAR(DATE(2024,1,1), DATE(2024,12,31))",
                          "Uses good": "dax:SUMMARIZE(Good, Good[a])", "Uses both": "dax:UNION(Good, 'Bad one')",
                          "Wrong": "dax:FILTER('Not here', TRUE())", "Comment": "dax:{1} // 'Bad one'"})
        self.assertEqual({t: r.lineage for t, r in rows.items() if t not in ("Good", "Bad one")},
                         {"Alone": lg.NO_SOURCE, "Uses good": lg.TRACED, "Uses both": lg.PARTLY, "Wrong": lg.COULDNT,
                          "Comment": lg.NO_SOURCE})

    def test_calculated_tables_that_use_each_other_are_a_loop(self):
        rows = self.rows({"A": "dax:SELECTCOLUMNS(B, \"x\", 1)", "B": "dax:UNION(A, Good)", "Good": GOOD})
        self.assertRow(rows["A"], lg.PARTLY, rules.FAILED, "loop")

    def test_switched_off_and_nothing_configured(self):
        self.set_up({"T": GOOD})
        settings_edit.set_value(self.project.settings, "lineage.enabled", False)
        self.assertEqual(lr.run(self.project).problem, "lineage.enabled is false")
        settings_edit.set_value(self.project.settings, "lineage.enabled", True)
        settings_edit.set_value(self.project.settings, "adapters.model_source", "none")
        self.assertIn("model_source is none", lr.run(self.project).problem)

    def test_a_model_or_file_that_cant_be_read_is_not_checked(self):
        self.set_up({"T": GOOD, "U": GOOD})
        tables = self.project.root / "models" / "Test.SemanticModel" / "definition" / "tables"
        fl.write(tables / "T1.tmdl", "table 'U'\n   spaces\n")
        rows = self.rows()
        self.assertRow(rows[lr.UNREAD_FILES], lg.COULDNT, rules.NOT_CHECKED, "couldn't be read")
        settings_edit.set_value(self.project.settings, "model_source.folders", ["models/Gone.SemanticModel"])
        self.assertRow(self.rows()[lr.WHOLE_MODEL], lg.COULDNT, rules.NOT_CHECKED)

    def test_two_models_of_one_name_are_not_checked(self):
        self.set_up({"T": GOOD})
        shutil.copytree(self.project.root / "models", self.project.root / "other")
        settings_edit.set_value(self.project.settings, "lineage.extra_folders", ["other/Test.SemanticModel"])
        self.assertEqual({r.status for r in lr.run(self.project).rows}, {rules.NOT_CHECKED})


class Matching(Lineage):
    def test_case_and_the_dbt_database_name_dont_matter(self):
        nodes = [{**n, "database": name, "relation_name": f'"{name}"."{n["schema"]}"."{n["name"]}"'}
                 for name in ("ci",) for n in fl.GOOD_NODES]
        self.assertRow(self.one(fl.db("GOOD", "DBO"), nodes=nodes), lg.TRACED, rules.PASSED)

    def test_a_dbt_model_of_the_same_name_in_another_schema_or_warehouse_is_no_match(self):
        self.assertRow(self.one(fl.db("Good", "other")), lg.BROKEN, rules.FAILED, "reached other.Good in Test warehouse")
        self.assertRow(self.one(fl.db("Good", database="Elsewhere")), lg.COULDNT, rules.NOT_CHECKED, "no reader for that")

    def test_two_dbt_items_for_one_table_cant_be_told(self):
        nodes = fl.GOOD_NODES + [fl.dbt_node("model.q.good", "dbo", "good")]
        self.assertRow(self.one(GOOD, nodes=nodes), lg.COULDNT, rules.NOT_CHECKED, "model.p.good, model.q.good")

    def test_two_warehouses_that_match_cant_be_told(self):
        second = {**fl.WAREHOUSE, "name": "second", "label": "Second"}
        self.assertRow(self.one(GOOD, warehouses=[fl.WAREHOUSE, second]), lg.COULDNT, rules.NOT_CHECKED, "more than one")

    def test_a_missing_or_broken_record_is_couldnt_check_not_broken(self):
        self.set_up({"T": BAD})
        for name in ("manifest.json", "loads.jsonl"):
            path = self.project.root / "records" / name
            kept = path.read_bytes()
            path.write_bytes(b"{not json")
            self.assertRow(self.rows()["T"], lg.COULDNT, rules.NOT_CHECKED)
            path.unlink()
            self.assertRow(self.rows()["T"], lg.COULDNT, rules.NOT_CHECKED, "doesn't exist")
            path.write_bytes(kept)
        self.assertRow(self.rows()["T"], lg.BROKEN, rules.FAILED)

    def test_a_warehouse_with_no_records_is_couldnt_check(self):
        bare = {**fl.WAREHOUSE, "dbt_manifest": None, "load_records": [], "export_records": []}
        self.assertRow(self.one(GOOD, warehouses=[bare]), lg.COULDNT, rules.NOT_CHECKED, "no reader for that warehouse")

    def test_a_dbt_source_nothing_loads_and_a_model_built_from_nothing(self):
        self.assertRow(self.one(GOOD, loads=[]), lg.BROKEN, rules.FAILED, "no load record fills it")
        self.assertRow(self.one(GOOD, nodes=[fl.dbt_node("model.p.good", "dbo", "Good")]), lg.BROKEN, rules.FAILED,
                       "names nothing it is built from")
        self.assertRow(self.one(GOOD, nodes=[fl.dbt_node("model.p.good", "dbo", "Good", "model.p.gone")]), lg.COULDNT,
                       rules.NOT_CHECKED, "doesn't describe it")

    def test_a_table_named_without_its_schema(self):
        m = f'Value.NativeQuery(Sql.Database("{fl.SERVER}", "DW"), "SELECT * FROM Good")'
        self.assertRow(self.one(m), lg.COULDNT, rules.NOT_CHECKED, "without its schema")

    def test_the_newest_load_record_wins_in_any_order(self):
        old, new = ({"table": "dbo.Loaded", "file": f, "at": at} for f, at in (("old.csv", "2025-01-01T00:00:00Z"),
                                                                               ("new.csv", "2026-01-01T00:00:00+00:00")))
        for loads in ([old, new], [new, old]):
            self.assertRow(self.one(LOADED, loads=loads), lg.TRACED, rules.PASSED, "new.csv")

    def test_records_that_name_no_table_are_counted(self):
        self.set_up({"T": LOADED}, loads=[*fl.GOOD_LOADS, {"file": "x.csv"}, {"table": "noschema", "file": "y.csv"}])
        report = lr.run(self.project)
        self.assertEqual(report.built.notes, ["Test warehouse: 2 of 4 load records name no table or no file, and were left out"])

    def test_table_from_reads_older_lines(self):
        record = {**fl.WAREHOUSE["load_records"][0], "table_from": {"feed": {"l": "dbo.Loaded"}}}
        row = self.one(LOADED, loads=[{"feed": "l", "file": "l.csv"}], warehouses=[{**fl.WAREHOUSE, "load_records": [record]}])
        self.assertRow(row, lg.TRACED, rules.PASSED, "l.csv")

    def test_exported_files_go_back_to_their_mart(self):
        exports = [{"file": "out/good.parquet", "schema": "dbo", "mart": "Good"},
                   {"file": "out/bad.parquet", "schema": "dbo", "mart": "Nowhere"}]
        file = 'Parquet.Document(File.Contents("D:\\repo\\{}"))'.format
        rows = self.rows({"good": file("out\\good.parquet"), "bad": file("out\\bad.parquet"),
                          "other": file("elsewhere\\good.parquet")}, exports=exports)
        self.assertRow(rows["good"], lg.TRACED, rules.PASSED)
        self.assertRow(rows["bad"], lg.BROKEN, rules.FAILED, "dbo.Nowhere")
        self.assertRow(rows["other"], lg.BROKEN, rules.FAILED, "personal location")            # a local drive

    def test_another_model_is_followed_when_its_configured(self):
        def through(model, table):
            return (f"raw:\tpartition X = entity\n\t\tmode: directQuery\n\t\tsource\n\t\t\tentityName: {table}\n"
                    f"\t\t\texpressionSource: {model}\n")
        self.set_up({"good": through("Known", "Good"), "bad": through("Known", "Bad"), "gone": through("Known", "Gone"),
                     "far": through("Far", "Good")},
                    queries={"Known": 'AnalysisServices.Database("powerbi://x", "Other")',
                             "Far": 'AnalysisServices.Database("powerbi://x", "Not here")'})
        folder = fl.write_model(self.project.root, "Other", {"Good": GOOD, "Bad": BAD})
        settings_edit.set_value(self.project.settings, "lineage.extra_folders", [folder])
        rows = {r.table: r.lineage for r in lr.run(self.project, where="Test").rows}
        self.assertEqual(rows, {"good": lg.TRACED, "bad": lg.BROKEN, "gone": lg.COULDNT, "far": lg.COULDNT})


class DeclaredOwnersAndLabels(Lineage):
    def test_a_declared_file_share_and_its_label(self):
        share = {"id": "share", "label": "Lists", "kind": "shared file", "owner": "Buying team",
                 "matches": [{"path": "\\\\files.contoso.example\\supply\\*"}]}
        row = self.one('Excel.Workbook(File.Contents("\\\\files.contoso.example\\supply\\a\\list.xlsx"))',
                       declared_sources=[share], labels=[{"label": "Shared area", "path": "\\\\files.contoso.example\\supply\\*"}])
        self.assertRow(row, lg.DECLARED, rules.PASSED, "Lists")
        self.assertEqual((row.owner, row.sources), ("Buying team", ["Shared area"]))

    def test_a_personal_location_is_never_declared_or_labelled(self):
        everything = {"id": "all", "label": "All", "kind": "file", "owner": "Team", "matches": [{"path": "*jordan*"}, {"path": "*:/*x*"}]}
        for path in ("C:\\Users\\jordan.sample\\x.csv", "D:\\x\\x.csv"):
            row = self.one(f'Csv.Document(File.Contents("{path}"))', declared_sources=[everything],
                           labels=[{"label": "Label", "type": "File"}])
            self.assertRow(row, lg.BROKEN, rules.FAILED, "personal location")
            self.assertEqual((row.personal, row.sources, row.owner), (True, [], lr.NO_OWNER))
            self.assertTrue(any(card.startswith("Move it") for card in row.todo))

    def test_a_personal_branch_fails_a_table_whatever_its_status(self):
        self.set_up({"T": 'Contoso.Feed("C:\\Users\\jordan.sample\\x.csv")'})
        self.assertRow(self.rows()["T"], lg.COULDNT, rules.FAILED)
        settings_edit.set_value(self.project.settings, "model_checks.lineage.personal_storage", "note")
        self.assertRow(self.rows()["T"], lg.COULDNT, rules.NOT_CHECKED)

    def test_a_declared_source_behind_a_recorded_file_stays_traced(self):
        declared = {**FEED, "matches": [{"loaded_file": "good*.csv"}]}
        row = self.one(GOOD, declared_sources=[declared])
        self.assertRow(row, lg.TRACED, rules.PASSED)
        self.assertEqual(row.owner, "Treasury team")

    def test_the_owner_fallback(self):
        self.set_up({"T": BAD, "W": WEB}, declared_sources=[FEED], owners=[{"match": "pbi:test:table:T", "owner": "Table team"}])
        rows = self.rows()
        self.assertEqual((rows["T"].owner, rows["W"].owner), ("Table team", "Treasury team"))
        settings_edit.set_value(self.project.settings, "lineage.owners", [])
        self.assertEqual(self.rows()["T"].owner, lr.NO_OWNER)
        self.assertTrue(self.rows()["T"].todo[-1].startswith("Set an owner"))
        signer = next(iter(org.yaml.safe_load(self.project.signers.read_text(encoding="utf-8"))["signers"]))
        settings_edit.set_value(self.project.settings, "model_source.folders",
                                [{"folder": "models/Test.SemanticModel", "owner": signer}])
        owner = self.rows()["T"].owner
        self.assertNotIn(signer, owner)
        self.assertIn(owner, org.ROLES)

    def test_the_cards_for_a_missing_link(self):
        text = "\n".join(self.one(BAD).todo)
        for words in ("Add the missing link: nothing builds dbo.Nowhere in Test warehouse", "Explain how it's loaded",
                      "Accept as an exception: not built yet"):
            self.assertIn(words, text)


class Settings(ScanProject):
    def refused(self, name, value, *words):
        settings_edit.set_value(self.project.settings, f"lineage.{name}", value)
        with self.assertRaises(org.SettingsError) as e:
            org.load_setting(self.project, "lineage")
        for w in words:
            self.assertIn(w, str(e.exception))
        return str(e.exception)

    def test_an_owner_that_is_a_person_is_refused_without_repeating_the_name(self):
        listed = org.yaml.safe_load(self.project.signers.read_text(encoding="utf-8"))["signers"]
        sid, signer = next(iter(listed.items()))
        for person in (sid, signer["name"], signer["email"], "jordan.sample" + "@" + "contoso.example"):
            said = self.refused("owners", [{"match": "pbi:x", "owner": person}], "owners[0].owner: names a person")
            self.assertNotIn(person, said)

    def test_a_declared_source_that_matches_everything_is_refused(self):
        for m in ({"type": "Web"}, {"host": "*"}, {"path": "*?*"}, {"schema": "dbo"}, {}):
            self.refused("declared_sources", [{**FEED, "matches": [m]}], "declared_sources[0].matches[0]")

    def test_warehouses(self):
        for change, words in (({"reader": "snowflake"}, "because reader is snowflake"), ({"dbt_manifest": "../m.json"}, "relative path"),
                              ({"dbt_manifest": "scans/x.json"}, "may not be inside"), ({"dbt_manifest": "a.txt"}, "must end in"),
                              ({"sources": [{"type": "Sql"}]}, "at least one of"), ({"name": "Bad Name"}, "short name"),
                              ({"load_records": [{"file": "a.jsonl", "fields": {"file": "f"}}]}, "which field")):
            self.refused("warehouses", [{**fl.WAREHOUSE, **change}], words)
        self.refused("warehouses", [fl.WAREHOUSE, fl.WAREHOUSE], "listed twice")

    def test_labels_and_extra_folders(self):
        self.refused("labels", [{"label": "Anything"}], "must say which sources")
        settings_edit.set_value(self.project.settings, "lineage.labels", [])
        self.refused("extra_folders", [{"folder": "a/B.SemanticModel"}], "must be a folder path")

    def test_the_template_starts_empty(self):
        block = org._read(self.project.settings_template)[0]["lineage"]
        self.assertEqual([block[k] for k in ("extra_folders", "warehouses", "declared_sources", "labels", "owners")], [[]] * 5)


class StoreAndCommand(Lineage):
    def command(self, *args):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COUNTERSIGN_ROOT": str(self.project.root)}), mock.patch("sys.argv", ["x", *args]), \
                contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as e:
            scan_lineage.main()
        return e.exception.code, out.getvalue()

    def test_saved_only_when_something_changed(self):
        self.set_up({"T": GOOD})
        now = dt.datetime.now(dt.timezone.utc)
        self.assertIsNotNone(ls.save(self.project, lr.run(self.project, now), 5))
        self.assertIsNone(ls.save(self.project, lr.run(self.project, now + dt.timedelta(hours=1)), 5))
        self.set_up({"T": BAD})
        self.assertIsNotNone(ls.save(self.project, lr.run(self.project, now), 5))
        found = ls.runs(self.project)
        self.assertEqual((len(found), ls.load(self.project, found[0])["content"]["rows"][0]["lineage"]), (2, lg.BROKEN))
        self.set_up({"T": UNKNOWN})
        ls.save(self.project, lr.run(self.project, now), 1)
        self.assertEqual(len(ls.runs(self.project)), 1)

    def test_not_saved_unless_git_ignores_it(self):
        self.set_up({"T": GOOD})
        (self.project.root / ".gitignore").write_text("", encoding="utf-8")
        with self.assertRaises(ls.LineageStoreError):
            ls.save(self.project, lr.run(self.project), 5)
        self.assertEqual(ls.runs(self.project), [])

    def test_the_command(self):
        self.set_up({"T": BAD, "U": GOOD})
        code, out = self.command("--checks")
        self.assertEqual(code, 0)
        self.assertIn("[FAIL] model.table.lineage  Test / T: broken chain: reached dbo.Nowhere in Test warehouse", out)
        self.assertNotIn("Test / U", out)
        self.assertIn("Graph saved", out)
        self.assertIn("nothing new saved", self.command("--build")[1])
        code, out = self.command("--checks", "--where", "Test")
        self.assertIn("[OK] model.table.lineage  Test / U: traced", out)
        self.assertIn("To do: Add the missing link", out)
        self.assertEqual(self.command("--checks", "--where", "Nope")[0], 1)
        self.assertRegex(self.command("--list")[1], r"^\d{8}T\d{6}Z\n$")

    def test_a_difference_from_the_expected_rows_exits_3(self):
        source = self.project.root / "fixtures" / "lineage" / "contoso" / "expected_lineage.json"
        data = json.loads(source.read_text(encoding="utf-8"))
        data["rows"] = [{"subject": "Test / T", "lineage": lg.TRACED}]
        self.set_adapter("none")                                # no scanned models here
        source.write_text(json.dumps(data), encoding="utf-8")
        self.set_up({"T": GOOD})
        self.assertEqual(self.command("--checks", "--expect-fixture")[0], 0)
        self.set_up({"T": BAD})
        code, out = self.command("--checks", "--expect-fixture")
        self.assertEqual(code, 3)
        self.assertIn("Test / T: lineage 'Broken chain', expected 'Traced'", out)

    def test_nothing_configured(self):
        settings_edit.set_value(self.project.settings, "adapters.model_source", "none")
        self.assertEqual((self.command()[0], self.command("--if-configured")[0]), (1, 0))


class Demo(unittest.TestCase):
    PLAN = {"FEC / Independent Expenditures": lg.TRACED, "FEC / Candidates": lg.TRACED, "FEC / Committees": lg.TRACED,
            "Contoso Sales / Sales": lg.TRACED, "Contoso Sales / Returns": lg.TRACED, "Contoso Sales / Customers": lg.BROKEN,
            "Contoso Sales / Targets": lg.BROKEN, "Contoso Sales / Regions": lg.NO_SOURCE, "Contoso Sales / Date": lg.NO_SOURCE,
            "Contoso Sales / Metrics": lg.NO_SOURCE, "Contoso Sales / Time Intelligence": lg.NO_SOURCE,
            "Contoso Sales / Legacy Orders": lg.COULDNT, "Contoso Sales / Partner Feed": lg.COULDNT,
            "Contoso Supply / Shipments": lg.TRACED, "Contoso Supply / Stock Levels": lg.TRACED,
            "Contoso Supply / Open Orders": lg.TRACED, "Contoso Supply / Supplier Scorecard": lg.PARTLY,
            "Contoso Supply / Exchange Rates": lg.DECLARED, "Contoso Supply / Suppliers": lg.DECLARED,
            "Contoso Supply / Sales Customers": lg.BROKEN, "Contoso Supply / Old Stock": lg.COULDNT,
            "Contoso Stores / Store Sales": lg.TRACED, "Contoso Stores / Store Targets": lg.TRACED,
            "Contoso Stores / Footfall": lg.PARTLY, "Contoso Stores / Weather by Store": lg.DECLARED,
            "Contoso Stores / Price List": lg.BROKEN, "Contoso Stores / Staff Uploads": lg.BROKEN,
            "Contoso Stores / Postcodes": lg.COULDNT, "Contoso Stores / Old Promotions": lg.COULDNT}

    def test_the_pinned_rows_are_the_plans(self):
        """Section 6.3 of docs/plans/lineage.md, written out by hand. Sales and Returns trace since L2 reads the view dbo.Returns;
        Contoso Stores is section 7 of docs/plans/lineage_warehouse.md."""
        rows = ls.expected_rows(Project(ROOT))                  # a committed file
        self.assertEqual({r["subject"]: r["lineage"] for r in rows}, self.PLAN)
        self.assertEqual([sum(r["status"] == s for r in rows) for s in (rules.PASSED, rules.FAILED, rules.NOT_CHECKED)], [17, 7, 5])
        self.assertEqual((sum(r["native"] for r in rows), sum(r["personal"] for r in rows)), (4, 2))

    @unittest.skipUnless(HAS_MANIFEST, "needs the dbt manifest (dbt parse)")
    def test_the_demo_gives_the_pinned_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = demo_copy(Path(tmp) / "demo")
            report, expected = lr.run(project), ls.expected(project)
        self.assertEqual(lr.compare_expected(report.rows, expected["rows"], ("owner",)), [])       # no catalog read here
        self.assertEqual(dict(report.models).get("FEC"), 4)                      # automatic date tables left out

    def test_the_second_organization(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "coffee"
            shutil.copytree(SECOND_ORG, root)
            rows = {r.table: (r.lineage, r.owner) for r in lr.run(Project(root)).rows}
        self.assertEqual(rows, {"Cups Sold": (lg.TRACED, "Shop reporting team"), "Bean Prices": (lg.DECLARED, "Bean buying team"),
                                "Loyalty Cards": (lg.BROKEN, "Shop reporting team"), "Weather": (lg.COULDNT, "Shop reporting team")})


class Records(unittest.TestCase):
    def test_the_export_record_changes_only_with_the_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "record.json"
            self.assertTrue(export_marts.write_record([("b.parquet", 5), ("a.parquet", 1)], "data/powerbi", path))
            self.assertFalse(export_marts.write_record([("a.parquet", 9), ("b.parquet", 7)], "data/powerbi", path))
            self.assertEqual([r["mart"] for r in json.loads(path.read_text(encoding="utf-8"))["exports"]], ["a", "b"])

    def test_the_committed_export_record_names_every_mart(self):
        rows = json.loads(export_marts.RECORD.read_text(encoding="utf-8"))["exports"]
        self.assertEqual(rows, [{"file": f"data/powerbi/{m}.parquet", "schema": export_marts.SCHEMA, "mart": m}
                                for m in sorted(export_marts.MARTS)])

    def test_the_load_log_says_where_a_file_came_from_and_never_a_local_path(self):
        url = "https://www.fec.gov/files/x.zip"
        self.assertEqual(load_fec.origin_of(url, True, False), {"origin": url, "downloaded": True})
        self.assertEqual(load_fec.origin_of(url, False, True), {"origin": "given with --file", "downloaded": False})
        self.assertEqual(load_fec.origin_of(url, False, False)["origin"], "a file already in data/raw")


if __name__ == "__main__":
    unittest.main()
