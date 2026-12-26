"""Answers a warehouse's own admin exported (lineage step L2): the SQL and the note the admin gets, every check a file goes through, how an
export is dated, and how it is marked. Made-up files in temporary folders only: nothing here connects to anything."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import fake_lineage as fl
from tests import fake_warehouse as fw
from tests.support import ROOT
from tests.test_lineage import Lineage

import scan_warehouse
from countersign_core import (lineage_draw as ld, lineage_graph as lg, lineage_outside as lo, lineage_rules as lr, lineage_view as lv, rules,
                              settings_edit, status, warehouse as wh, warehouse_files as wf, warehouse_sql as ws, warehouse_store as store)
from countersign_core.project import Project
from countersign_core.settings import load_setting

SQL, SNOW = fw.saved_by_admin(fw.WAREHOUSE), fw.saved_by_admin(fw.SNOW)
NOW = dt.datetime(2026, 6, 1, 12, tzinfo=dt.timezone.utc)
AT = "2026-06-01T11:00:00Z"


def nobody(_text):
    return None


def ago(**time) -> str:
    return store.now_text(dt.datetime.now(dt.timezone.utc) - dt.timedelta(**time))


class Files(unittest.TestCase):
    """One warehouse's folder, read at a time the test picks."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "scans" / "warehouse_files" / "test-dw"
        self.answers = {"DW": fw.database(["dbo.T", "dbo.U"], {"dbo.V": ["dbo.T"]}, {"dbo.p": ["dbo.T"]}, {"dbo.S": "[dbo].[T]"})}

    def files(self, entry=SQL, answers=None, at=AT):
        return fw.exported(entry, answers or self.answers, at)

    def read(self, files=None, entry=SQL, tool="powershell", others=()):
        shutil.rmtree(self.folder, ignore_errors=True)
        fw.save_export(self.folder, self.files() if files is None else files, tool)
        return wf.read(self.folder, entry, others, nobody, NOW)[0]

    def refused(self, words: str, files=None, **options) -> str:
        with self.assertRaises(wf.FileProblem) as e:
            self.read(files, **options)
        self.assertIn(words, str(e.exception))
        return str(e.exception)

    def changed(self, part: str, change) -> dict:
        """The files, with one file's lines (its header first) changed in place."""
        files = self.files()
        change(files[part, "DW"])
        return files


class Same(Files):
    """A file says the same as the recorded answer it was made from."""

    def same(self, entry: dict, answers: dict, recorded: wh.WarehouseRead, at: str, tool: str):
        shutil.rmtree(self.folder, ignore_errors=True)
        fw.save_export(self.folder, fw.exported(entry, answers, at), tool)
        found, _ = wf.read(self.folder, entry, (), nobody, wh.moment(at))
        a, b = found.as_dict(), recorded.as_dict()
        for d in (a, b):                                                 # an export has no procedures, and says how it was made
            for key in ("how", "newest", "builders", "procedures"):
                d.pop(key)
            for parts in d["parts"].values():
                parts.pop(ws.BUILDERS, None)
        self.assertEqual(a, b)
        self.assertEqual((found.how, found.read_at), (wh.EXPORTED, at))

    def test_every_made_up_warehouse_of_the_demo_however_it_was_saved(self):
        entries = [w for w in load_setting(Project(ROOT), "lineage.warehouses") if w["reader"] != "none"]
        self.assertGreaterEqual(len(entries), 4)
        for entry in entries:
            data = json.loads((ROOT / entry["read"]["recorded"] / "answers.json").read_text(encoding="utf-8"))
            recorded = wh.recorded(entry, lambda rel: json.loads((ROOT / rel).read_text(encoding="utf-8")), nobody)
            for tool in ("powershell", "ssms") if entry["reader"] == "sqlserver" else ("snowflake",):
                with self.subTest(entry["name"], tool=tool):
                    self.same(entry, data.get("databases") or data["account"], recorded, data["read_at"], tool)

    def test_names_with_commas_quotes_and_other_alphabets(self):
        self.answers["DW"]["objects"]["rows"].append(["dbo", 'Größe, "2" [x]', "U"])
        for tool in ("powershell", "ssms"):
            self.assertIn(wh.Name("DW", "dbo", 'Größe, "2" [x]'), self.read(tool=tool).objects)

    def test_an_empty_answer_isnt_a_missing_file(self):
        self.answers["DW"] = fw.database(["dbo.T"])
        self.assertEqual(self.read().part("DW", ws.SYNONYMS), wh.Part(wh.PRESENT))
        files = self.files()
        del files[ws.SYNONYMS, "DW"]
        self.assertEqual(self.read(files).part("DW", ws.SYNONYMS), wh.Part(wh.MISSING, wf.NO_FILE))

    def test_procedures_are_not_checked_and_never_none(self):
        found = self.read()
        self.assertEqual(found.part("DW", ws.BUILDERS), wh.Part(wh.MISSING, wf.NO_PROCEDURES))
        self.assertEqual(found.procedures_line(), "not checked: an export doesn't include procedures, and it has 1")
        self.assertFalse(found.complete)
        self.answers["DW"] = fw.database(["dbo.T"])
        self.assertEqual(self.read().procedures_line(), "it has no procedures")

    def test_a_complete_answer_over_the_limit_is_cut_off(self):
        entry = {**SQL, "read": {**SQL["read"], "max_rows": 2}}
        found = self.read(self.files(entry), entry)
        self.assertEqual(found.part("DW", ws.OBJECTS).state, wh.PARTIAL)
        self.assertEqual(found.part("DW", ws.SYNONYMS).state, wh.PRESENT)

    def test_a_database_without_files_is_not_checked(self):
        entry = {**SQL, "read": {**SQL["read"], "databases": ["DW", "Other"]}}
        found = self.read(self.files(entry), entry)
        self.assertEqual((found.part("DW", ws.OBJECTS).state, found.part("Other", ws.OBJECTS)), (wh.PRESENT, wh.Part(wh.MISSING, wf.NO_FILE)))

    def test_snowflake_without_its_history(self):
        files = self.files(SNOW, fw.account(["dbo.T"], {"dbo.V": ["dbo.T"]}))
        del files[ws.WRITES, ""]
        found = self.read(files, SNOW, "snowflake")
        self.assertEqual((found.part("DW", ws.WRITES).why, found.part("DW", ws.LOADS).state), (wf.NO_FILE, wh.PRESENT))


class Refused(Files):
    """Each check, and that a message never says what is in a file."""

    def test_the_file_itself(self):
        self.assertRaises(wf.FileProblem, wf.read, self.folder, SQL, (), nobody, NOW)
        self.refused("empty", {})
        self.read()
        (self.folder / "notes.txt").write_text("x", encoding="utf-8")
        with self.assertRaisesRegex(wf.FileProblem, r"file 4 of 4, in order of name \(part not known\): it isn't a .csv"):
            wf.read(self.folder, SQL, (), nobody, NOW)
        (self.folder / "notes.txt").unlink()
        (self.folder / "more.csv").mkdir()
        with self.assertRaisesRegex(wf.FileProblem, "isn't a .csv"):
            wf.read(self.folder, SQL, (), nobody, NOW)

    def test_a_link_isnt_followed(self):
        self.read()
        with mock.patch.object(wf, "is_link", lambda p: p.suffix == ".csv"), self.assertRaisesRegex(wf.FileProblem, "isn't a .csv"):
            wf.read(self.folder, SQL, (), nobody, NOW)
        with mock.patch.object(wf, "is_link", lambda p: p.name == "warehouse_files"), self.assertRaisesRegex(wf.FileProblem, "is a link"):
            wf.read(self.folder, SQL, (), nobody, NOW)

    def test_a_file_far_too_large(self):
        with mock.patch.object(wf, "BYTES_FOR_A_ROW", 0):
            self.refused("larger than")

    def test_an_extra_column_is_refused_before_any_row_is_read(self):
        def change(lines):
            for i, line in enumerate(lines):
                line.append("planted_heading" if not i else fw.PLANTED[0])
        with mock.patch.object(wf, "_value", side_effect=AssertionError("a row was read")):
            files = {(ws.OBJECTS, "DW"): self.changed(ws.OBJECTS, change)[ws.OBJECTS, "DW"]}
            said = self.refused("columns aren't exactly", files)
        self.assertNotIn("planted", said)

    def test_a_missing_header_a_missing_column_and_another_order(self):
        for change in (lambda lines: lines.pop(0), lambda lines: [line.pop() for line in lines], lambda lines: [line.reverse() for line in lines]):
            said = self.refused("columns aren't exactly", self.changed(ws.OBJECTS, change))
            self.assertNotIn("dbo", said)

    def test_the_wrong_question(self):
        def ask(text):
            return lambda lines: [line.__setitem__(0, text) for line in lines[1:]]
        self.refused("SQL Countersign prints now", self.changed(ws.OBJECTS, ask("objects:000000000000")))
        self.refused("SQL Countersign prints now", self.files({**SQL, "read": {**SQL["read"], "max_rows": 5000}}))
        other = {**SQL, "name": "other-dw"}
        self.refused("another warehouse in settings", self.files(other), others=[other])
        self.refused("isn't in settings", {(p, "Else"): v for (p, _), v in self.files(answers={"Else": self.answers["DW"]}).items()})

    def test_two_files_for_one_question(self):
        self.read()
        shutil.copy(self.folder / "DW-objects.csv", self.folder / "z.csv")
        with self.assertRaisesRegex(wf.FileProblem, r"file 4 of 4.*\(objects\): another file answers the same question"):
            wf.read(self.folder, SQL, (), nobody, NOW)

    def test_a_cut_off_file_and_one_with_more_rows(self):
        self.refused("cut it off", self.changed(ws.OBJECTS, lambda lines: lines.pop()))
        self.refused("more rows than the 5", self.changed(ws.OBJECTS, lambda lines: lines.append(lines[-1])))
        self.refused("no rows", self.changed(ws.OBJECTS, lambda lines: lines.__delitem__(slice(1, None))))
        self.refused("don't belong together", self.changed(ws.OBJECTS, lambda lines: lines[-1].__setitem__(3, "9")))
        self.refused("how many rows", self.changed(ws.SYNONYMS, lambda lines: lines[1].__setitem__(3, "many")))
        self.refused("0 rows, and holds one", self.changed(ws.SYNONYMS, lambda lines: lines[1].__setitem__(3, "0")))

    def test_each_kind_of_value(self):
        def last(column, value):
            return lambda lines: lines[-1].__setitem__(lines[0].index(column), value)
        for part, column, value, words in (
                (ws.OBJECTS, "object_name", "a\nb", "line break"), (ws.OBJECTS, "object_name", "x" * 129, "longer than a name"),
                (ws.OBJECTS, "object_type", "SELECT 'planted'", "isn't a plain word"), (ws.OBJECTS, "object_type", "XX", "doesn't know"),
                (ws.OBJECTS, "object_name", "", "doesn't know"),
                (ws.DEPENDENCIES, "found", "yes", "isn't 0 or 1"), (ws.SYNONYMS, "base_object_name", "x" * 1036, "longer than a name")):
            with self.subTest(column=column, value=value[:10]):
                self.assertNotIn("planted", self.refused(words, self.changed(part, last(column, value))))
        for part, column, value, words in ((ws.OBJECTS, "created", "01/06/2026", "Excel"), (ws.WRITES, "writes", "3.0", "whole number"),
                                           (ws.OBJECTS, "last_altered", "2026-13-45T00:00:00Z", "Excel")):
            files = self.files(SNOW, fw.account(["dbo.T"], writes=[("dbo.T", None)]))
            last(column, value)(files[part, ""])
            self.refused(words, files, entry=SNOW)

    def test_not_utf8_not_csv_and_a_comma_without_quotes(self):
        for data, words in (("a,b".encode("utf-16"), "UTF-8"), (b'asked,"asked_in\n', "CSV file")):
            self.read()
            (self.folder / "DW-objects.csv").write_bytes(data)
            with self.assertRaisesRegex(wf.FileProblem, words):
                wf.read(self.folder, SQL, (), nobody, NOW)
        self.refused("without quotes", self.changed(ws.OBJECTS, lambda lines: lines[-1].append("x")))


class Dated(Files):
    def test_the_oldest_file_is_the_date_and_the_window_only_shrinks(self):
        files = self.files(SNOW, fw.account(["dbo.T"]), at="2026-06-01T02:00:00Z")
        late = self.files(SNOW, fw.account(["dbo.T"]), at="2026-06-01T10:00:00Z")
        files[ws.WRITES, ""] = late[ws.WRITES, ""]
        found = self.read(files, SNOW)
        self.assertEqual((found.read_at, found.newest), ("2026-06-01T02:00:00Z", "2026-06-01T10:00:00Z"))
        self.assertEqual(found.window, (dt.datetime(2026, 3, 3, 10, tzinfo=dt.timezone.utc), dt.datetime(2026, 5, 31, 23, tzinfo=dt.timezone.utc)))
        self.assertEqual(wh.WarehouseRead.from_dict(json.loads(json.dumps(found.as_dict()))).as_dict(), found.as_dict())

    def test_more_than_a_day_apart_the_future_and_no_date(self):
        files = self.files()
        files[ws.OBJECTS, "DW"] = self.files(at="2026-05-31T10:59:59Z")[ws.OBJECTS, "DW"]
        self.refused("24 hours apart", files)
        self.refused("in the future", self.files(at="2026-06-01T12:10:01Z"))
        self.assertEqual(self.read(self.files(at="2026-06-01T12:10:00Z")).read_at, "2026-06-01T12:10:00Z")
        self.refused("Excel", self.files(at="6/1/2026 11:00"))


class Printed(unittest.TestCase):
    def test_the_note_comes_first_and_every_other_line_is_sql(self):
        for entry, parts in ((SQL, 3), (SNOW, 5)):
            text = ws.export_script(entry)
            note, *statements = text.split("\n\n-- ")
            self.assertTrue(all(line.startswith("--") for line in note.splitlines()))
            for words in ("WHAT EACH ONE READS: names, kinds, times and counts", "rows of your tables", "the text of queries",
                          "the code of views", "error messages", "people: no user names", "Open them in a text editor", "to confirm" if parts == 3 else "10,000"):
                self.assertIn(words, note)
            self.assertEqual(len(statements), parts)
            for s in statements:
                self.assertTrue(s.split("\n", 1)[1].startswith("SELECT ") and s.endswith(";"))
        for words in ("Invoke-Sqlcmd", "Export-Csv", "-NoTypeInformation -Encoding UTF8", "Include column headers"):
            self.assertIn(words, ws.export_script(SQL))

    def test_the_limits_are_filled_in_and_a_quote_cant_end_a_name(self):
        entry = {**SNOW, "read": {**SNOW["read"], "databases": ["D'W\\", ":max_rows"], "history_days": 30}}
        text = ws.exports_for(entry)[ws.WRITES].text + ws.exports_for(entry)[ws.OBJECTS].text
        self.assertIn("IN ('D''W\\\\', ':max_rows')", text)
        self.assertIn("DATEADD(day, -30, ", text)
        self.assertEqual(text.count("LIMIT 1001"), 2)
        note = ws.export_script({**SQL, "read": {**SQL["read"], "databases": ["D'W\r\nDROP TABLE x"]}}).split("\n\n-- ")[0]
        self.assertTrue(all(line.startswith("--") for line in note.splitlines()))
        self.assertIn("'D''W??DROP TABLE x'", note)

    def test_other_settings_or_another_warehouse_ask_another_question(self):
        asked = {ws.exports_for(e)[ws.OBJECTS].asked for e in (SQL, {**SQL, "name": "b"}, {**SQL, "read": {**SQL["read"], "max_rows": 5000}}, SNOW)}
        self.assertEqual(len(asked), 4)
        self.assertEqual(ws.exports_for(SQL), ws.exports_for({**SQL, "label": "Another label"}))

    @unittest.skipUnless(sys.platform == "win32", "Windows PowerShell")
    def test_what_powershell_really_writes_can_be_read(self):
        """Export-Csv on database rows, as the printed command uses it. Invoke-Sqlcmd itself needs a server."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "scans" / "warehouse_files" / "test-dw"
            files = fw.exported(SQL, {"DW": fw.database(["dbo.T"], others=[("dbo", 'Größe, "2"', "U")])}, AT)
            folder.mkdir(parents=True)
            for (part, _), lines in files.items():
                (Path(tmp) / f"{part}.json").write_text(json.dumps(lines), encoding="utf-8")
            script = ("$ErrorActionPreference = 'Stop'; foreach ($part in 'objects', 'dependencies', 'synonyms') { "
                      "$lines = Get-Content \"$env:FROM\\$part.json\" -Raw -Encoding UTF8 | ConvertFrom-Json; $t = New-Object System.Data.DataTable; "
                      "foreach ($c in $lines[0]) { [void]$t.Columns.Add($c) }; "
                      "foreach ($r in $lines[1..($lines.Count - 1)]) { [void]$t.Rows.Add([object[]]$r) }; "
                      "$t.Rows | Export-Csv -Path \"$env:FROM\\scans\\warehouse_files\\test-dw\\$part.csv\" -NoTypeInformation -Encoding UTF8 }")
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], check=True, capture_output=True, timeout=120,
                           env={**os.environ, "FROM": tmp})
            found, count = wf.read(folder, SQL, (), nobody, NOW)
        self.assertEqual((count, sorted(n.name for n in found.objects)), (3, ['Größe, "2"', "T"]))


class Imported(Lineage):
    """The whole way: files in, a dated and marked read out."""

    def setUp(self):
        super().setUp()
        self.answers = {"DW": fw.database(["dbo.Loaded"], {"dbo.V": ["dbo.Loaded"]}, {"dbo.p": ["dbo.Loaded"]})}
        self.set_up({"T": fl.db("V")}, warehouses=[SQL])
        self.folder = self.project.root / "scans" / "warehouse_files" / "test-dw"

    def command(self, *args, ci: str = ""):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COUNTERSIGN_ROOT": str(self.project.root), "CI": ci, "TF_BUILD": ""}), \
                mock.patch("sys.argv", ["x", *args]), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                self.assertRaises(SystemExit) as e:
            scan_warehouse.main()
        return e.exception.code, out.getvalue()

    def bring(self, at: str, **options):
        shutil.rmtree(self.folder, ignore_errors=True)
        fw.save_export(self.folder, fw.exported(SQL, self.answers, at))
        return self.command("--import", "--where", "test-dw", **options)

    def test_an_import_is_used_dated_and_marked(self):
        self.assertRow(self.rows()["T"], lg.COULDNT, rules.NOT_CHECKED, "--export-sql")
        at = ago(hours=2)
        code, out = self.bring(at)
        self.assertEqual(code, 0, out)
        when = at[:16].replace("T", " ")
        self.assertIn(f"exported by an admin on {when} UTC", out)
        self.assertIn("3 checked", out)
        self.assertNotIn("dbo", out)
        self.assertNotIn("code changes: 0", out)
        self.assertRow(self.rows()["T"], lg.TRACED, rules.PASSED)
        report = lr.run(self.project)
        one, = lo.count(report.built, report.scanned)
        for names in (True, False):
            text = "\n".join(one.lines(names))
            self.assertIn(f"(SQL Server, exported by an admin on {when} UTC): 2 tables and views", text)
            self.assertIn("can't tell whether a file was edited", text)
        page = ld.page(lv.build(report))
        for words in (f"exported by an admin on {when} UTC", "tell whether a file was edited", f"(from an admin&#x27;s export, {at[:10]})"):
            self.assertIn(words, page)
        self.assertIn("exported by an admin", " ".join(status._lineage(self.project).warehouses))
        self.assertTrue(list(self.folder.iterdir()), "the files are the owner's to delete")

    def test_an_old_export_never_looks_fresh(self):
        code, out = self.bring(ago(hours=25))
        self.assertEqual((code, "Lineage won't use it" in out), (0, True))
        self.assertRow(self.rows()["T"], lg.COULDNT, rules.NOT_CHECKED, "more than 24 hours ago")

    def test_an_older_export_never_replaces_a_newer_one_and_the_same_changes_nothing(self):
        first = ago(hours=2)
        self.bring(first)
        self.assertIn("already imported", self.bring(first)[1])
        code, out = self.bring(ago(hours=3))
        self.assertEqual((code, "is older than the read" in out, len(store.runs(self.project))), (1, True, 1))
        self.assertEqual((self.bring(ago(hours=1))[0], len(store.runs(self.project))), (0, 2))

    def test_when_it_refuses(self):
        self.assertEqual(self.bring(ago(hours=1), ci="true")[0], 1)
        self.assertEqual(self.command("--import")[0], 2)
        self.assertEqual(self.command("--import", "--where", "nope")[0], 1)
        shutil.copy(next(self.folder.iterdir()), self.folder / "z.csv")
        code, out = self.command("--import", "--where", "test-dw")
        self.assertEqual((code, "nothing was saved" in out), (1, True))
        ignore = (self.project.root / ".gitignore").read_text(encoding="utf-8")
        (self.project.root / ".gitignore").write_text("", encoding="utf-8")
        self.assertIn("not git-ignored", self.bring(ago(hours=1))[1])
        (self.project.root / ".gitignore").write_text(ignore, encoding="utf-8")
        settings_edit.set_value(self.project.settings, "lineage.warehouses", [fw.WAREHOUSE])
        self.assertIn("Set read.from to saved", self.bring(ago(hours=1))[1])
        self.assertEqual(store.runs(self.project), [])

    def test_the_sql_is_printed_and_nothing_is_saved(self):
        code, out = self.command("--export-sql", ci="true")
        self.assertEqual((code, out.strip()), (0, ws.export_script(SQL)))
        self.assertEqual(store.runs(self.project), [])

    def test_made_up_answers_say_so(self):
        fw.write(self.project.root, self.answers)
        settings_edit.set_value(self.project.settings, "lineage.warehouses", [fw.WAREHOUSE])
        report = lr.run(self.project)
        one, = lo.count(report.built, report.scanned)
        self.assertIn("made up, as of 2026-01-02 00:00 UTC", one.title())
        self.assertNotIn("admin", "\n".join(one.lines()))


if __name__ == "__main__":
    unittest.main()
