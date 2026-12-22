"""Writing signed descriptions into Power BI model files, and undoing it (Connectors C7, commit 2). Every write happens in a
throwaway copy of the project with a made-up signer; nothing under powerbi/ or governance/ is ever written."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from tests.support import MODEL_FIXTURE, MODEL_FIXTURE_REL, ROOT, ScanProject, copy_fec_model, make_directory_link
from tests.test_model_signing import ALEX, MARGIN, ORDERS, SAM, SEGMENT, SigningProject

import apply_model
from countersign_core import (ledger, model_write_log as wl, model_writeback as mw, pbi_items as pi, pbip_model, runtime,
                              settings as org, settings_edit)
from countersign_core.model_files import ModelFileRefused
from countersign_core.project import Project
from countersign_core.service_scan import identity_patterns
from countersign_core.signing import revoke

AMOUNT = "pbi:contoso-sales:column:Sales:Amount"
ORDER_DATE = "pbi:contoso-sales:column:Sales:OrderDate"
REVENUE = "pbi:contoso-sales:measure:Sales:Net Revenue"
OWN = "Number of distinct sales orders placed, each order counted once whatever it holds."
SALES_FILE = "definition/tables/Sales.tmdl"
MAX = 2048 * 1024


def model_at(folder: Path):
    return pbip_model.read_model("a model", folder, MAX, identity_patterns())


def all_items(model):
    return [x for t in model.tables for x in (t, *t.columns, *t.measures)]


class Bytes(unittest.TestCase):
    """new_files on copies of both models: only /// lines change, whatever the line endings."""

    TEXTS = ("Plain words about this item.", 'It\'s "quoted", with a \\ backslash, // slashes and an = sign.',
             "Déjà vu: naïve café, 日本語.", "First line.\n\nA third line after a blank one.\n  Indented by two.")

    def copies(self):
        with contextlib.ExitStack() as stack:
            for name, source in (("contoso", MODEL_FIXTURE), ("fec", ROOT / "powerbi" / "FEC.SemanticModel")):
                for style in ("lf", "crlf", "bom", "no_last_line_end"):
                    import tempfile
                    base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
                    folder = base / source.name
                    shutil.copytree(source, folder, ignore=shutil.ignore_patterns(".pbi"))
                    for path in folder.glob("definition/tables/*.tmdl"):
                        data = path.read_bytes().replace(b"\r\n", b"\n")
                        if style in ("crlf", "bom"):
                            data = data.replace(b"\n", b"\r\n")
                        if style == "no_last_line_end":
                            data = data.rstrip(b"\n")
                        path.write_bytes((mw.BOM if style == "bom" else b"") + data)
                    yield f"{name}, {style}", folder

    def test_only_description_lines_change_and_everything_reads_back(self):
        for what, folder in self.copies():
            with self.subTest(what):
                model = model_at(folder)
                texts = {x.key: mw.Block(self.TEXTS[n % 4]) for n, x in enumerate(all_items(model))}
                before = {f: (folder / f).read_bytes() for f in model.files_read}
                changes = mw.new_files(model, identity_patterns(), MAX, 5, texts)
                self.assertEqual({f: (folder / f).read_bytes() for f in model.files_read}, before)       # nothing written yet
                self.assertEqual(sum(len(c.edits) for c in changes), len(texts))
                for c in changes:
                    def others(data):
                        return [x for x in data.removeprefix(mw.BOM).splitlines(True) if not x.lstrip(b"\t").startswith(b"///")]
                    self.assertEqual(others(c.after), others(c.before))
                    self.assertEqual(c.after.startswith(mw.BOM), c.before.startswith(mw.BOM))
                    self.assertEqual(c.after.count(mw.BOM), c.before.count(mw.BOM))
                    if b"\r\n" in c.before:
                        self.assertEqual(c.after.count(b"\n"), c.after.count(b"\r\n"))
                    else:
                        self.assertNotIn(b"\r", c.after)
                    (folder / c.file).write_bytes(c.after)
                again = model_at(folder)
                self.assertEqual({x.key: x.description for x in all_items(again)}, {k: b.text for k, b in texts.items()})

    def test_taking_every_description_out(self):
        for what, folder in self.copies():
            with self.subTest(what):
                changes = mw.new_files(model_at(folder), identity_patterns(), MAX, 5,
                                       {x.key: mw.Block(None) for x in all_items(model_at(folder))})
                self.assertFalse(any(b"///" in c.after for c in changes))

    def test_a_mistake_in_the_new_bytes_is_caught(self):
        _, folder = next(self.copies())
        shutil.copytree(MODEL_FIXTURE, folder, dirs_exist_ok=True)
        model, real = model_at(folder), mw._edited
        for what, spoil in {"another line": lambda b: b.replace(b"summarizeBy: sum", b"summarizeBy: none", 1),
                            "a lost text": lambda b: b.replace(b"/// New text.", b"/// Old text."),
                            "a broken file": lambda b: b + b"\t\t\t\t\tlost"}.items():
            with self.subTest(what), mock.patch.object(mw, "_edited", lambda d, e: spoil(real(d, e))), \
                    self.assertRaises(mw.WritebackError):
                mw.new_files(model, identity_patterns(), MAX, 5, {AMOUNT: mw.Block("New text.")})

    def test_a_file_that_would_be_too_big(self):
        model = model_at(MODEL_FIXTURE)
        size = (MODEL_FIXTURE / SALES_FILE).stat().st_size
        with self.assertRaisesRegex(mw.WritebackError, "max_file_kb"):
            mw.new_files(model, identity_patterns(), size + 10, 5, {ORDERS: mw.Block("A description longer than that.")})


class WriteProject(SigningProject):
    """The made-up model, public and owned by Sam, with a draft for every item that needs one."""

    def setUp(self):
        super().setUp()
        self.own("sam-sample")
        self.draft()
        self.desktop = mw.CLOSED

    def own(self, owner, sensitivity="public"):
        entry = {"folder": MODEL_FIXTURE_REL, "sensitivity": sensitivity, "lowered_because": "Made-up data only"}
        settings_edit.set_value(self.project.settings, "model_source.folders", [entry | ({"owner": owner} if owner else {})])

    @property
    def folder(self) -> Path:
        return self.project.root / MODEL_FIXTURE_REL

    def files(self) -> dict[str, bytes]:
        return {p.relative_to(self.folder).as_posix(): p.read_bytes() for p in self.folder.rglob("*") if p.is_file()}

    def sign_all(self, *keys):
        self.sign(*(keys or (ORDERS, MARGIN, AMOUNT, SEGMENT)), confirm_best_guess=True)

    def options(self, who=SAM):
        return {"identity": who, "desktop": lambda: self.desktop}

    def plan_write(self, include=(), who=SAM, **filters):
        return mw.plan_write(self.project, "contoso-sales", mw.Filters(**filters), tuple(include), **self.options(who))

    def write(self, **more):
        plan = self.plan_write(**more)
        return mw.write_plan(plan, plan.count)

    def plan_undo(self, backup_id, who=SAM):
        return mw.plan_undo(self.project, backup_id, **self.options(who))

    def undo(self, backup_id):
        plan = self.plan_undo(backup_id)
        return mw.write_plan(plan, plan.count)

    def log(self):
        entries, problem = wl.read_log(self.project)
        self.assertIsNone(problem)
        return entries

    def left(self, plan):
        """Why each item's description is left out; its metric link's own reason comes after that (test_metric_ending.py)."""
        return {o.item: o.code for o in reversed(plan.left_out)}


class Writing(WriteProject):
    def test_signed_texts_go_in_and_count_as_signed(self):
        self.sign_all()
        before, entries = self.files(), self.entries()
        plan = self.plan_write()
        self.assertEqual({e.key for e in plan.edits}, {ORDERS, MARGIN, AMOUNT, SEGMENT})
        self.assertEqual(self.files(), before)
        result = mw.write_plan(plan, 4)
        self.assertEqual((result.count, result.refused_files, result.notes), (4, [], []))
        for key in (ORDERS, MARGIN, AMOUNT, SEGMENT):
            self.assertEqual(self.status(key).status, ledger.SIGNED, key)
        after = self.files()
        self.assertEqual({f for f in after if after[f] != before.get(f)}, {SALES_FILE, "definition/tables/Customers.tmdl"})
        self.assertEqual(self.entries(), entries)
        self.assertEqual((self.plan_write().already, self.plan_write().count), (4, 0))

    def test_adding_and_replacing(self):
        self.sign_all(ORDERS, AMOUNT)
        edits = {e.key: e for e in self.plan_write().edits}
        self.assertEqual((edits[ORDERS].old_text, edits[AMOUNT].old_text), (None, "Amount"))
        self.assertEqual(edits[AMOUNT].old_lines[0], edits[AMOUNT].line - 1)

    def test_filters(self):
        self.sign_all()
        self.assertEqual({e.key for e in self.plan_write(table="customers").edits}, {SEGMENT})
        self.assertEqual({e.key for e in self.plan_write(kind="measure").edits}, {ORDERS, MARGIN})
        self.assertEqual({e.key for e in self.plan_write(items=(AMOUNT,)).edits}, {AMOUNT})
        limited = self.plan_write(limit=1)
        self.assertEqual((limited.count, limited.over_limit), (1, 3))
        with self.assertRaisesRegex(mw.WritebackError, "has no item"):
            self.plan_write(items=("pbi:contoso-sales:measure:Sales:Nothing",))
        with self.assertRaisesRegex(mw.WritebackError, "no configured Power BI model is called other"):
            mw.plan_write(self.project, "other", **self.options())

    def test_the_wrong_count_writes_nothing(self):
        self.sign_all()
        before = self.files()
        with self.assertRaises(mw.WritebackError):
            mw.write_plan(self.plan_write(), 3)
        self.assertEqual((self.files(), mw.backups(self.project)), (before, []))

    def test_a_signed_text_with_line_breaks(self):
        self.describe("Number of distinct sales orders placed.", "", "Each order is counted once.")
        self.sign(ORDERS, from_model=True)
        self.describe()
        self.assertEqual(self.status().status, pi.NOT_IN_MODEL)
        self.write()
        self.assertEqual((self.status().status, self.status().reason), (ledger.SIGNED, ""))
        self.assertIn(b"\t/// Number of distinct sales orders placed.\n\t///\n\t/// Each order is counted once.\n\tmeasure 'Order Count'",
                      self.files()[SALES_FILE])

    def test_signing_again_writes_the_newest_text(self):
        self.sign_all(ORDERS)
        self.set_text(OWN)
        self.sign(ORDERS, confirm_best_guess=True)
        edit, = self.plan_write().edits
        self.assertEqual(edit.new_text, OWN)


class LeftOut(WriteProject):
    def test_every_item_that_cannot_be_written_says_why(self):
        self.sign_all()
        revoke(self.project, MARGIN, "sam-sample", "a test", identity=SAM)
        self.describe(OWN)                                                     # someone else's words: changed in model
        self.change_model("dataType: decimal\n\t\tformatString: \\$#,0.00\n\t\tlineageTag: 0c0a0000-0000-4000-8000-000000000113",
                          "dataType: double\n\t\tformatString: \\$#,0.00\n\t\tlineageTag: 0c0a0000-0000-4000-8000-000000000113")
        plan = self.plan_write()
        left = self.left(plan)
        self.assertEqual((left[MARGIN], left[ORDERS], left[AMOUNT], left[ORDER_DATE]), ("revoked", "changed", "edited", "unsigned"))
        self.assertIn("(data type): review and sign it again", next(o.text for o in plan.left_out if o.item == AMOUNT))
        self.assertEqual({e.key for e in plan.edits}, {SEGMENT})
        self.assertTrue(set(left.values()) <= set(mw.LEFT_OUT_WORDS))

    def test_an_older_rubric_is_never_written(self):
        self.sign_all(ORDERS)
        rubric = self.project.rubric.read_text(encoding="utf-8")
        self.project.rubric.write_text(rubric.replace("version: 1", "version: 2", 1), encoding="utf-8")
        plan = self.plan_write()
        self.assertEqual((self.left(plan)[ORDERS], plan.count), ("older_rubric", 0))

    def test_a_text_that_fails_the_rules_now(self):
        self.sign_all(ORDERS)
        rubric = self.project.rubric.read_text(encoding="utf-8")
        before, after = rubric.split("\npower_bi_measures:")
        self.project.rubric.write_text(before + "\npower_bi_measures:" + after.replace("min_length: 60", "min_length: 600", 1),
                                       encoding="utf-8")
        self.assertEqual(self.left(self.plan_write())[ORDERS], "fails_rules")

    def test_a_missing_or_altered_snapshot(self):
        self.sign_all(ORDERS)
        path, = self.snapshots()
        data = path.read_bytes()
        path.write_bytes(data.replace(b"made-up", b"altered"))
        self.assertEqual(self.left(self.plan_write())[ORDERS], "not_checked")
        path.unlink()
        self.assertEqual(self.left(self.plan_write())[ORDERS], "not_checked")

    def test_an_item_gone_from_the_model(self):
        self.sign_all(ORDERS)
        self.change_model("measure 'Order Count'", "measure 'Orders Counted'")
        self.assertEqual(self.left(self.plan_write())[ORDERS], "gone")

    def test_taken_out_again_is_never_put_back_quietly(self):
        self.sign_all(ORDERS)
        self.write()
        self.describe()
        plan = self.plan_write()
        self.assertEqual((self.left(plan)[ORDERS], plan.count), ("taken_out", 0))
        self.assertEqual(self.write(include=(ORDERS,)).count, 1)
        with self.assertRaisesRegex(mw.WritebackError, "can't be added back: not signed"):
            self.plan_write(include=(ORDER_DATE,))

    def test_an_item_with_a_person_inside_is_not_named(self):
        plan = self.plan_write()
        self.assertIn("person", self.left(plan).values())
        self.assertNotIn("Notes Link", json.dumps(self.left(plan)))


class Stopped(WriteProject):
    def setUp(self):
        super().setUp()
        self.sign_all()
        self.before = self.files()

    def stopped(self, code, words, plan=None, **more):
        plan = plan or self.plan_write(**more)
        self.assertIn(code, [r.code for r in plan.stops])
        self.assertIn(words, "; ".join(r.text for r in plan.stops))
        with self.assertRaises(mw.WritebackError):
            mw.write_plan(plan, plan.count)
        self.assertEqual(self.files(), self.before)
        self.assertEqual((mw.backups(self.project), self.log()[-1]["event"]), ([], "refused"))
        self.assertIn(code, [e["reason"] for e in self.log()])

    def test_desktop_is_running_or_cannot_be_checked(self):
        self.desktop = mw.RUNNING
        self.stopped("desktop_running", "Power BI Desktop is running")
        self.desktop = mw.UNKNOWN
        self.stopped("desktop_unknown", "not checked")

    def test_desktop_started_between_the_diff_and_the_write(self):
        plan = self.plan_write()
        self.desktop = mw.RUNNING
        with self.assertRaisesRegex(mw.WritebackError, "Desktop is running"):
            mw.write_plan(plan, plan.count)
        self.assertEqual(self.files(), self.before)

    def test_who_may_write(self):
        self.stopped("not_owner", "the model's owner is sam-sample", who=ALEX)
        settings_edit.set_value(self.project.settings, "signing.allowed_roles", ["Product Owner"])
        self.stopped("identity", "not in signing.allowed_roles")
        settings_edit.set_value(self.project.settings, "signing.allowed_roles", ["Business Owner"])
        self.own(None)
        self.stopped("not_owner", "the model has no owner")

    def test_switched_off(self):
        settings_edit.set_value(self.project.settings, "model_writeback.enabled", False)
        self.assertEqual(self.plan_write().count, 4)                           # the dry run still works
        self.stopped("off", "model_writeback.enabled is false")

    def test_ci_writes_only_in_a_temporary_copy(self):
        with mock.patch.object(runtime, "in_ci", return_value=True):
            self.assertEqual(self.plan_write().stops, [])
            with mock.patch.object(mw, "DEFAULT_ROOT", self.project.root):
                self.stopped("ci", "writes never run in CI")

    def test_a_model_that_is_not_public(self):
        self.own("sam-sample", "internal")
        self.stopped("not_public", "level is internal")
        self.assertNotIn("pbi:", json.dumps(self.log()))

    def test_a_file_that_cannot_be_read(self):
        (self.folder / "definition/tables/Broken.tmdl").write_bytes(b"table Broken\n\t\t\t\tlost\n")
        self.before = self.files()
        self.stopped("not_checked", "The model has to read cleanly before a write")

    def test_a_broken_or_changed_ledger(self):
        plan = self.plan_write()
        self.sign_all(ORDER_DATE)
        with self.assertRaisesRegex(mw.WritebackError, "the ledger changed since the diff was shown"):
            mw.write_plan(plan, plan.count)
        path = self.project.root / "governance" / "signoffs.jsonl"
        path.write_bytes(path.read_bytes().replace(b"Business Owner", b"Product Owner", 1))
        self.stopped("ledger", "the ledger has a problem")

    def test_a_write_log_that_cannot_be_read(self):
        self.project.model_writes_log.write_text("not json\n", encoding="utf-8")
        plan = self.plan_write()
        self.assertEqual([r.code for r in plan.problems], ["write_log"])


class OneFile(WriteProject):
    """What stops one file only."""

    def setUp(self):
        super().setUp()
        self.sign_all()

    def test_a_file_changed_since_the_diff_is_refused_and_the_other_is_written(self):
        plan = self.plan_write()
        self.change_model("summarizeBy: sum", "summarizeBy: none", table="Sales")
        result = mw.write_plan(plan, plan.count)
        self.assertEqual([f.file for f in result.written], ["definition/tables/Customers.tmdl"])
        self.assertEqual([(f, r.code) for f, r in result.refused_files], [(SALES_FILE, "file_changed")])
        self.assertEqual([(e["event"], e.get("file")) for e in self.log()][:2],
                         [("written", "definition/tables/Customers.tmdl"), ("refused", SALES_FILE)])

    def test_a_file_that_cannot_be_replaced(self):
        real = os.replace

        def replace(source, target):
            if Path(target).name == "Sales.tmdl":
                raise PermissionError("in use")
            real(source, target)

        before = self.files()[SALES_FILE]
        with mock.patch.object(mw.os, "replace", replace):
            result = self.write()
        self.assertEqual([(f, r.code) for f, r in result.refused_files], [(SALES_FILE, "in_use")])
        self.assertEqual(self.files()[SALES_FILE], before)
        self.assertFalse([f for f in self.files() if "countersign-part" in f])
        self.assertEqual(self.undo(result.backup_id).count, 1)                  # the file that was written can be undone

    def test_nothing_written_leaves_no_backup(self):
        with mock.patch.object(mw.os, "replace", side_effect=PermissionError("in use")):
            result = self.write()
        self.assertEqual((result.written, result.backup_id, mw.backups(self.project)), ([], None, []))

    def test_an_item_declared_twice(self):
        (self.folder / "definition/tables/Again.tmdl").write_bytes(b"table Sales\n\tmeasure 'Order Count' = 1\n")
        plan = self.plan_write()
        self.assertIn((SALES_FILE, "declared_twice"), [(f, r.code) for f, r in plan.refused_files])
        self.assertNotIn(SALES_FILE, [f.file for f in plan.files])

    def test_a_write_log_that_cannot_be_added_to_stops_after_one_file(self):
        with mock.patch.object(mw, "_log", side_effect=OSError("disk full")):
            result = self.write()
        self.assertEqual((len(result.written), [r.code for _, r in result.refused_files]), (1, ["write_log"]))
        self.assertIn("isn't logged", result.notes[0])

    def test_only_tmdl_files_inside_the_model(self):
        for rel in ("../outside.tmdl", "definition/../../outside.tmdl", ".pbi/cache.abf", "definition.pbism", "Copilot/schema.json",
                    "definition/x.json", "definition/.pbi/x.tmdl"):
            change = mw.FileChange(rel, b"", b"planted", [])
            self.assertEqual(mw._replace_model_file(self.folder, change, MAX).code, "file_refused", rel)
        outside = self.project.root / "outside"
        outside.mkdir()
        (outside / "x.tmdl").write_bytes(b"table X\n")
        make_directory_link(self.folder / "definition" / "linked", outside)
        change = mw.FileChange("definition/linked/x.tmdl", b"table X\n", b"planted", [])
        self.assertEqual(mw._replace_model_file(self.folder, change, MAX).code, "file_refused")
        self.assertEqual((outside / "x.tmdl").read_bytes(), b"table X\n")


class Undo(WriteProject):
    def setUp(self):
        super().setUp()
        self.sign_all()
        self.before, self.signed = self.files(), self.entries()
        self.first = self.write()

    def test_it_gives_back_the_exact_bytes_and_the_signatures_stand(self):
        result = self.undo(self.first.backup_id)
        self.assertEqual((result.count, self.files()), (4, self.before))
        self.assertEqual((self.status().status, self.entries()), (pi.NOT_IN_MODEL, self.signed))
        self.assertEqual(self.left(self.plan_write())[ORDERS], "taken_out")

    def test_an_undo_can_be_undone(self):
        after = self.files()
        self.undo(self.undo(self.first.backup_id).backup_id)
        self.assertEqual(self.files(), after)
        self.assertEqual([e["event"] for e in self.log() if e["event"] != "left_out"], ["written"] * 2 + ["undone"] * 4)

    def test_what_was_saved_since_survives(self):
        self.change_model("summarizeBy: sum", "summarizeBy: none")
        self.describe(OWN)
        plan = self.plan_undo(self.first.backup_id)
        self.assertEqual(self.left(plan), {ORDERS: "not_ours"})
        mw.write_plan(plan, plan.count)
        sales = self.files()[SALES_FILE]
        self.assertIn(OWN.encode(), sales)
        self.assertIn(b"/// Amount\n", sales)
        self.assertEqual(sales.count(b"summarizeBy: none"), self.before[SALES_FILE].count(b"summarizeBy: none") + 1)

    def test_line_endings_changed_since(self):
        path = self.folder / SALES_FILE
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        self.undo(self.first.backup_id)
        self.assertEqual(self.files()[SALES_FILE], self.before[SALES_FILE].replace(b"\n", b"\r\n"))

    def test_a_damaged_or_unknown_backup(self):
        saved = self.project.model_backups_dir / "contoso-sales" / self.first.backup_id
        (saved / "files" / SALES_FILE).write_bytes(b"table Sales\n")
        with self.assertRaisesRegex(mw.WritebackError, "is damaged"):
            self.plan_undo(self.first.backup_id)
        self.assertIn("is damaged", mw.backups(self.project)[0].line)
        for name in ("20260101T000000Z-contoso-sales", "../../governance", ""):
            with self.assertRaisesRegex(mw.WritebackError, "there is no backup"):
                self.plan_undo(name)

    def test_only_the_newest_backups_are_kept(self):
        settings_edit.set_value(self.project.settings, "model_writeback.keep_backups", 2)
        last = self.first.backup_id
        for _ in range(3):
            last = self.undo(last).backup_id
        kept = [b.backup_id for b in mw.backups(self.project)]
        self.assertEqual((len(kept), kept[0]), (2, last))

    def test_backups_made_in_one_second_keep_their_order_after_pruning(self):
        """CI #19: with every backup in the same second, pruning freed the plain name, the next backup took it, and it
        sorted as the oldest. With the clock frozen on the first backup's second this happens every time."""
        import datetime as dt
        settings_edit.set_value(self.project.settings, "model_writeback.keep_backups", 2)
        stamp = self.first.backup_id[:16]
        frozen = dt.datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc)
        made = [self.first.backup_id]
        with mock.patch.object(mw, "_now", return_value=frozen):
            for _ in range(4):
                made.append(self.undo(made[-1]).backup_id)
        self.assertEqual(made, [f"{stamp}-contoso-sales"] + [f"{stamp}-contoso-sales-{n:03d}" for n in range(2, 6)])
        self.assertEqual([b.backup_id for b in mw.backups(self.project)], [made[-1], made[-2]])

    def test_a_new_backup_sorts_after_old_unpadded_names_and_a_later_stamp(self):
        root = self.project.model_backups_dir / "contoso-sales"
        for name in ("20261201T000000Z-contoso-sales", "20261201T000000Z-contoso-sales-2",
                     "20261201T000000Z-contoso-sales-10", "20261201T000000Z-contoso-sales-3"):
            (root / name).mkdir(parents=True)
        order = [f.name[len("20261201T000000Z-contoso-sales"):] for f in mw._backup_folders(self.project, "contoso-sales")
                 if f.name.startswith("20261201")]
        self.assertEqual(order, ["", "-2", "-3", "-10"])
        newest = mw._backup_folders(self.project, "contoso-sales")[-1].name
        self.assertEqual(mw._new_backup_id(self.project, "contoso-sales", "20261130T000000Z")[:16], newest[:16])
        self.assertEqual(mw._new_backup_id(self.project, "contoso-sales", "20991231T235959Z"),
                         "20991231T235959Z-contoso-sales")


class LogAndBackup(WriteProject):
    def test_an_undo_gives_back_oddly_written_lines(self):
        path = self.folder / SALES_FILE
        path.write_bytes(path.read_bytes().replace(b"\t/// Amount\n", b"\t///Amount  \n"))
        self.sign_all(AMOUNT)
        odd = self.files()
        self.undo(self.write().backup_id)
        self.assertEqual(self.files(), odd)

    def test_the_log_holds_hashes_and_no_text(self):
        self.sign_all()
        result = self.write()
        line = self.log()[0]
        self.assertEqual((line["model"], line["model_level"], line["run_by"], line["backup_id"]),
                         ("contoso-sales", "public", "sam-sample", result.backup_id))
        item = line["items"][0]
        self.assertEqual(item["after"], pi.text_sha(self.status(item["item"]).definition["description"]))
        self.assertTrue(item["signed"].startswith("sha256:"))
        text = self.project.model_writes_log.read_text(encoding="utf-8")
        for words in ("What this item records", "DISTINCTCOUNT", "jordan", SAM.email, SAM.name):
            self.assertNotIn(words, text)
        self.assertEqual(wl.counts(self.log()), {"writes": 1, "descriptions": 4, "undos": 0, "put_back": 0, "refusals": 0,
                                                 "endings": 0, "links": 0, "endings_put_back": 0, "links_put_back": 0})
        self.assertIn("4 description(s) written to contoso-sales", wl.last_write(self.project))

    def test_the_exposure_report_counts_writes(self):
        import ai_exposure_report
        self.assertIn("Writes: **0** (0 descriptions)", ai_exposure_report.model_writes_section(self.project)[-1])
        self.sign_all()
        self.undo(self.write().backup_id)
        line = ai_exposure_report.model_writes_section(self.project)[-1]
        self.assertIn("Writes: **1** (4 descriptions). Undos: **1** (4 descriptions). Refusals: 0.", line)
        self.project.model_writes_log.write_text("not json\n", encoding="utf-8")
        self.assertIn("Not checked", ai_exposure_report.model_writes_section(self.project)[-1])

    def test_an_unreadable_log_is_not_checked(self):
        self.assertIn("none yet", wl.last_write(self.project))
        self.project.model_writes_log.write_text('{"event": "written"}\n', encoding="utf-8")
        self.assertIn("not checked", wl.last_write(self.project))

    def test_backups_are_ignored_by_git(self):
        self.sign_all()
        self.write()
        listed = subprocess.run(["git", "status", "--short", "--untracked-files=all"], cwd=self.project.root, capture_output=True,
                                text=True, timeout=60).stdout
        self.assertIn("governance/model_writes.jsonl", listed)
        self.assertNotIn("backups/", listed)


class CommandLine(WriteProject):
    def run_apply(self, *argv, answers=None):
        """apply_model.py in this process, as the made-up signer. answers: what is typed; None: no terminal."""
        out, typed = io.StringIO(), iter(answers or [])
        stdin = mock.Mock(isatty=lambda: answers is not None)
        with mock.patch.object(apply_model, "Project", lambda: self.project), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out), mock.patch("countersign_core.identity.GitSigners.current", return_value=SAM), \
                mock.patch.object(mw, "desktop_state", lambda: self.desktop), \
                mock.patch("builtins.input", lambda prompt: (out.write(prompt), next(typed))[1]), \
                mock.patch.object(apply_model.sys, "stdin", stdin), \
                mock.patch.object(apply_model.sys, "argv", ["apply_model.py", *argv]), self.assertRaises(SystemExit) as e:
            apply_model.main()
        return e.exception.code, out.getvalue()

    def test_dry_run_write_undo(self):
        self.sign_all()
        before = self.files()
        code, out = self.run_apply("--model", "Contoso-Sales")
        self.assertEqual(code, 0, out)
        for words in ("(dry run: nothing is written)", f"@@ line 68 @@ {AMOUNT}", "-    /// Amount", "+    /// What this item records",
                      "Summary: 4 descriptions in 2 files: 3 to add, 1 to replace.", f"  {ORDER_DATE}: not signed",
                      "To write: add --write"):
            self.assertIn(words, out)
        for words in ("DISTINCTCOUNT", "jordan", "Notes Link"):
            self.assertNotIn(words, out)
        self.assertEqual((self.files(), self.log()), (before, []))
        code, out = self.run_apply("--model", "contoso-sales", "--write", answers=["4"])
        self.assertEqual(code, 0, out)
        self.assertIn("Written: 4 descriptions in 2 files (backup ", out)
        self.assertIn("4 signed and in the model", out)
        backup_id = mw.backups(self.project)[0].backup_id
        self.assertIn(f"{backup_id}  before a write by sam-sample: 4 description(s) in 2 file(s)", self.run_apply("--backups")[1])
        code, out = self.run_apply("--undo", backup_id)
        self.assertEqual(code, 0, out)
        self.assertIn("3 to take out, 1 to put back", out)
        code, out = self.run_apply("--undo", backup_id, "--write", answers=["4"])
        self.assertEqual((code, self.files()), (0, before), out)
        self.assertIn("Undone: 4 descriptions in 2 files put back", out)

    def test_every_item_in_the_diff_has_a_line_under_it(self):
        self.sign_all()
        _, out = self.run_apply("--model", "contoso-sales")
        lines = out.splitlines()
        heads = [n for n, line in enumerate(lines) if line.startswith("@@")]
        self.assertEqual(len(heads), 4)
        for n in heads:
            self.assertRegex(lines[n + 1], r"^[-+](    )?///", lines[n])
        self.assertNotIn("\t", out)
        plan = mw.Plan(self.project, mw.UNDONE, "contoso-sales", "public")
        plan.files = [mw.FileChange(SALES_FILE, b"", b"", [mw.Edit(ORDERS, 3, None, None, None)])]
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            apply_model.show_diff(plan)
        self.assertIn(f"{ORDERS}\n (no description before or after)", printed.getvalue())

    def test_nothing_is_written_without_the_count_at_a_terminal(self):
        self.sign_all()
        before = self.files()
        for answers in (None, ["yes"], ["3"], [""]):
            code, out = self.run_apply("--model", "contoso-sales", "--write", answers=answers)
            self.assertEqual((code, self.files()), (1, before), out)
            self.assertIn("othing written", out)

    def test_a_refused_write_never_asks(self):
        self.sign_all()
        self.desktop = mw.RUNNING
        code, out = self.run_apply("--model", "contoso-sales", "--write", answers=["4"])
        self.assertEqual(code, 1)
        self.assertNotIn("Type the number", out)
        self.assertEqual(self.log()[-1]["reason"], "desktop_running")

    def test_options_that_do_not_go_together(self):
        for argv in ((), ("--yes",), ("--undo", "x", "--model", "fec"), ("--undo", "x", "--limit", "1"), ("--backups", "--write"),
                     ("--model", "fec", "--limit", "0")):
            self.assertEqual(self.run_apply(*argv)[0], 2, argv)


class Desktop(unittest.TestCase):
    def state(self, stdout=b"", code=0, **more):
        with mock.patch.object(mw.subprocess, "run", **(more or {"return_value": mock.Mock(stdout=stdout, returncode=code)})):
            return mw.desktop_state()

    def test_what_the_list_of_programs_says(self):
        other = b'"explorer.exe","10","Console","1","9 K"\r\n'
        self.assertEqual(self.state(other), mw.CLOSED)
        self.assertEqual(self.state(other + b'"PBIDesktop.exe","11","Console","1","9 K"\r\n'), mw.RUNNING)
        self.assertEqual(self.state(b""), mw.UNKNOWN)
        self.assertEqual(self.state(b"ERROR: no"), mw.UNKNOWN)
        self.assertEqual(self.state(other, 1), mw.UNKNOWN)
        self.assertEqual(self.state(side_effect=FileNotFoundError()), mw.UNKNOWN)


class Settings(ScanProject):
    def test_the_demo_is_on_and_the_template_off(self):
        self.assertEqual(org.load_settings(Project(ROOT)).get("model_writeback"), {"enabled": True, "keep_backups": 20})
        template = org.settings_problems(self.project.settings_template, self.project)
        self.assertEqual(template, [])
        self.assertIn("enabled: false", self.project.settings_template.read_text("utf-8").split("\nmodel_writeback:")[1][:500])

    def test_bad_values_stop(self):
        for value in (0, 1001, "20"):
            settings_edit.set_value(self.project.settings, "model_writeback.keep_backups", value)
            self.assertTrue(org.settings_problems(self.project.settings, self.project), value)


class FecCopy(ScanProject):
    def test_the_copy_has_its_42_gaps_whatever_the_real_files_hold(self):
        copy_fec_model(self.project.root)
        model = model_at(self.project.root / "powerbi" / "FEC.SemanticModel")
        self.assertEqual(sorted(x.name for x in all_items(model) if x.description),
                         ["Candidates Targeted", "Total Independent Expenditures", "_Rows"])
        texts = {x.key: mw.Block("Some words about it.") for x in all_items(model)}
        with self.assertRaises(ModelFileRefused):
            mw._only_tmdl("definition/x.json")
        self.assertEqual(sum(len(c.edits) for c in mw.new_files(model, identity_patterns(), MAX, 5, texts)), len(texts))


if __name__ == "__main__":
    unittest.main()
