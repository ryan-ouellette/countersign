"""The metric ending (Connectors C8c, commit 2): the split, what each part of Countersign does with the ending, its statuses, and
apply_model.py writing, replacing, taking out and undoing endings and link annotations. Every write happens in a throwaway copy
of the project with a made-up signer and the made-up catalog; nothing under powerbi/ or governance/ is ever written."""

from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.support import MODEL_FIXTURE, ROOT
from tests.test_metric_links import A, KEY, LINK, REVENUE, ROWS, LinkProject
from tests.test_model_signing import ORDERS, SAM
from tests.test_model_writeback import CommandLine as WriterCommands, MAX, SALES_FILE, WriteProject, all_items, model_at

import ai_exposure_report
import apply_model
import sign
from countersign_core import (catalog_rules as R, ledger, metric_ending as me, metric_link as ml, model_drafting as md,
                              model_write_log as wl, model_writeback as mw, pbi_items as pi, pbi_links as L, pbip_model, rules,
                              settings_edit)
from countersign_core.project import Project
from countersign_core.service_scan import identity_patterns
from countersign_core.settings import SettingsError, load_settings
from countersign_core.signing import plan_sign, revoke

ENDING = "Metric: Net revenue (MET-0101)"
RENAMED = "Metric: Net sales revenue (MET-0101)"
BODY = "Revenue from completed orders in US dollars, after returns, with tax and shipping left out."
RULE = me.EndingRule()


class Split(unittest.TestCase):
    def test_body_and_ending(self):
        for text in (f"{BODY}\n\n{ENDING}", f"{BODY} {ENDING}", f"{BODY}\n{ENDING}  \n", f"{BODY}\r\n\r\n{ENDING}"):
            self.assertEqual(RULE.split(text), (BODY, ENDING), repr(text))
        self.assertEqual(RULE.split(ENDING), (None, ENDING))
        self.assertEqual(RULE.split(None), (None, None))
        self.assertEqual(RULE.split(""), ("", None))

    def test_what_is_not_an_ending_is_left_whole(self):
        for text in (BODY, f"{ENDING}\n\n{BODY}", f"{BODY}\n\n{ENDING} and more.", "The Metric: Net revenue (MET 0101)",
                     "Revenue (in dollars).", "Submetric: Net revenue (MET-0101)", "Metric:\nNet revenue (MET-0101)", "  spaced  "):
            self.assertEqual(RULE.split(text), (text, None), repr(text))

    def test_of_two_endings_only_the_last_is_split_off(self):
        body, ending = RULE.split(f"{BODY}\n\n{ENDING}\n\n{RENAMED}")
        self.assertEqual((body, ending), (f"{BODY}\n\n{ENDING}", RENAMED))
        self.assertTrue(RULE.ends_like(body))

    def test_another_template_and_the_id_pattern(self):
        kpi = me.EndingRule("KPI {name} [{id}]", r"^KPI-\d+$")
        self.assertEqual(kpi.split("X.\n\nKPI Net revenue [KPI-1]"), ("X.", "KPI Net revenue [KPI-1]"))
        for text in (f"X.\n\n{ENDING}", "X.\n\nKPI Net revenue [MET-1]"):
            self.assertEqual(kpi.split(text), (text, None))

    def test_a_built_ending_always_splits_off_again(self):
        for name in ("Net revenue", "Revenue (net)", "Net  revenue", "{id}", "Déjà vu"):
            ending, why = RULE.build(name, "MET-0101")
            self.assertIsNone(why, name)
            self.assertEqual(RULE.split(me.add_to(BODY, ending)), (BODY, ending))
        self.assertEqual(RULE.build("{id}", "MET-0101")[0], "Metric: {id} (MET-0101)")

    def test_names_and_ids_that_cannot_be_written(self):
        for name, uid in (("Net\nrevenue", "MET-1"), ("Net\u2028revenue", "MET-1"), ("Net\trevenue", "MET-1"), ("Net", "MET 1"),
                          ("Net", "MET(1)"), ("", "MET-1"), ("Net", "MET\n1"),
                          ("Metric: odd (X-1)", "MET-1")):
            ending, why = RULE.build(name, uid)
            self.assertIsNone(ending, (name, uid))
            self.assertTrue(why)

    def test_a_long_description_is_split_quickly(self):
        import time
        start = time.perf_counter()
        for text in ("Metric: a (" * 3000, "word " * 6000, "Metric: " + "a" * 30000):
            RULE.split(text)
        self.assertLess(time.perf_counter() - start, 5)


class Setting(LinkProject):
    def test_templates_that_can_and_cannot_be_used(self):
        for good in ("Metric: {name} ({id})", "KPI {name} [{id}]", "Metric {id}: {name}"):
            self.assertIsNone(me.template_problem(good), good)
            self.set("catalog.ending", good)
            load_settings(self.project)
        for bad in ("", None, 5, "Metric: {name}", "Metric: {id}", "Metric: {name} {name} ({id})", "Metric: {name} ({id}) {x}",
                    "Metric:\n{name} ({id})", " Metric: {name} ({id})", "{name} ({id})", "Metric: {name}{id}", "M" * 90 + " {name} ({id})"):
            self.set("catalog.ending", bad)
            with self.assertRaises(SettingsError, msg=repr(bad)) as raised:
                load_settings(self.project)
            self.assertIn("catalog.ending: must", raised.exception.problems[0])

    def test_the_demo_and_the_template_ship_with_the_default(self):
        import yaml
        for path in ("governance/organization.yml", "governance/templates/organization.yml"):
            self.assertEqual(yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))["catalog"]["ending"], me.DEFAULT)


class EndingProject(LinkProject, WriteProject):
    """The made-up model, public and owned by Sam, a fresh catalog read and a draft for every item that needs one. Net Revenue
    starts with no description and no annotation. The project is built once per class, and each test gets its own copy."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._built = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._built.cleanup)
        cls._ready_made = None

    def setUp(self):
        self.desktop = mw.CLOSED
        if type(self)._ready_made is None:
            super().setUp()
            self.describe(None)
            text = self.sales.read_text(encoding="utf-8")
            at = text.index("\n\t\tannotation Countersign_MetricLink", text.index("measure 'Net Revenue'"))
            self.assertLess(at, text.index("measure 'Order Count'"))
            self.sales.write_bytes((text[:at] + text[text.index("\n", at + 1) + 1:]).encode("utf-8"))
            self.draft()
            type(self)._ready_made = Path(self._built.name) / "project"
            shutil.copytree(self.project.root, self._ready_made)
            return
        self._tmp = tempfile.TemporaryDirectory()
        shutil.copytree(self._ready_made, self._tmp.name, dirs_exist_ok=True)
        self.project = Project(Path(self._tmp.name))

    write = WriteProject.write

    def describe(self, text, key="'Net Revenue'"):
        """Put this description above a measure by hand, in place of what is there."""
        lines = self.sales.read_text(encoding="utf-8").split("\n")
        at = next(i for i, x in enumerate(lines) if x.startswith(f"\tmeasure {key}"))
        start = at
        while lines[start - 1].startswith("\t///"):
            start -= 1
        lines[start:at] = [("\t/// " + x).rstrip() for x in text.split("\n")] if text else []
        self.sales.write_bytes("\n".join(lines).encode("utf-8"))

    def signed_text(self, key=REVENUE):
        models = pi.load(self.project)
        return pi.statuses(self.project, models)[key].definition["description"]

    def body(self, key=REVENUE):
        models = pi.load(self.project)
        return pi.statuses(self.project, models)[key].status

    def ending(self, key=REVENUE):
        models, catalog = pi.load(self.project), L.load_catalog(self.project)
        found = L.endings(self.project, models, catalog, L.statuses(self.project, models, catalog))
        return next((e for e in found if e.measure == key), None)

    def measure(self, key=REVENUE):
        return next(m for m in model_at(self.folder).measures if m.key == key)

    def measure_as_configured(self, key=REVENUE):
        """As every part of Countersign reads it, with the project's settings and write log."""
        return pi.load(self.project).items[key][1].item

    def ready(self, write=True):
        """Net Revenue's description and link signed and, with write, in the model."""
        self.sign_all(REVENUE)
        entry = self.sign_link(REVENUE, "MET-0101")
        if write:
            self.write(items=(REVENUE,))
        return entry

    def only(self, include=(), key=REVENUE):
        return self.plan_write(include, items=(key,))

    def codes(self, plan):
        return [o.code for o in plan.left_out]


class Statuses(EndingProject):
    """Every row of section 7.2."""

    def expect(self, status, words="", body=ledger.SIGNED):
        found = self.ending()
        self.assertEqual((found.status, self.body()), (status, body), found.reason)
        self.assertIn(words, found.reason)

    def test_in_the_model_and_joined_by_desktop(self):
        self.ready()
        self.expect(L.ENDING_RIGHT)
        self.describe(f"{self.signed_text()} {ENDING}")
        self.expect(L.ENDING_RIGHT)
        self.assertEqual(self.only().files, [])

    def test_missing(self):
        self.ready()
        self.describe(self.signed_text())
        self.expect(L.ENDING_MISSING)

    def test_out_of_date_says_both_names(self):
        self.ready()
        self.metric(1, display_name="Net sales revenue")
        self.expect(L.ENDING_OLD, 'the model says "Metric: Net revenue (MET-0101)", the catalog says "Metric: Net sales revenue')
        self.metric(1, display_id="MET-0999")
        self.expect(L.ENDING_OLD, "(MET-0999)")

    def test_without_a_signed_link(self):
        self.sign_all(REVENUE)
        self.write(items=(REVENUE,))
        self.assertIsNone(self.ending())
        self.describe(f"{self.signed_text()}\n\n{ENDING}")
        self.expect(L.ENDING_UNSIGNED, ENDING)
        self.sign_link(REVENUE, "MET-0101")
        self.expect(L.ENDING_RIGHT)
        revoke(self.project, LINK + "1", "sam-sample", "a test", identity=SAM)
        self.expect(L.ENDING_UNSIGNED)

    def test_a_changed_body_is_never_hidden_by_a_right_ending(self):
        self.ready()
        self.describe(f"{BODY} Changed by hand.\n\n{ENDING}")
        self.expect(L.ENDING_NOT_CHECKED, body=pi.CHANGED_IN_MODEL)

    def test_a_body_that_isnt_in_the_model_yet(self):
        self.ready(write=False)
        self.expect(L.ENDING_WAITS, body=pi.NOT_IN_MODEL)

    def test_what_cannot_be_checked(self):
        self.ready()
        for fields, words in (({"display_id": None}, "no ID yet"), ({"display_id": "MET-0101", "display_name": "Net\nrevenue"}, "line break"),
                              ({"display_name": None, "withheld": {"display_name": "a person"}}, "withheld"),
                              ({"withheld": {}, "uid": A + "0"}, "no longer in the catalog")):
            self.metric(1, **fields)
            self.expect(L.ENDING_NOT_CHECKED, words)
        for path in (self.project.root / "scans" / "catalog").glob("*.json"):
            path.unlink()
        self.assertEqual(self.ending().status, L.ENDING_NOT_CHECKED)

    def test_another_catalog(self):
        self.ready()
        self.set("catalog.id", "other")
        self.assertEqual(self.ending().status, L.ENDING_NOT_CHECKED)

    def test_another_template_or_id_pattern_makes_it_out_of_date_and_voids_nothing(self):
        self.ready()
        body = self.signed_text()
        for key, value in (("catalog.ending", "KPI - {name} [{id}]"), ("catalog.metric_id.pattern", "^MET-0[0-9]+$")):
            self.set(key, value)
            self.expect(L.ENDING_OLD, ENDING)
            self.assertEqual((self.measure_as_configured().description, self.measure_as_configured().ending), (body, ENDING))
        self.write(items=(REVENUE,))
        self.expect(L.ENDING_RIGHT)
        self.assertIn(b"\t/// KPI - Net revenue [MET-0101]\n", self.files()[SALES_FILE])
        self.assertNotIn(ENDING.encode(), self.files()[SALES_FILE])

    def test_an_old_ending_nobody_wrote_is_a_persons_words(self):
        self.sign_all(REVENUE)
        self.write(items=(REVENUE,))
        self.describe(f"{self.signed_text()}\n\nKPI - Net revenue [MET-0101]")
        self.assertEqual((self.body(), self.ending()), (pi.CHANGED_IN_MODEL, None))

    def test_a_supporting_measure_has_no_ending(self):
        self.sign_link(ROWS, supporting=True)
        self.assertIsNone(self.ending(ROWS))

    def test_the_hash_is_the_write_logs_own(self):
        rule = me.EndingRule("KPI {name} [{id}]", written=frozenset({pi.text_sha(ENDING)}))
        for text in (f"{BODY}\n\n{ENDING}", f"{BODY} {ENDING}\n"):
            self.assertEqual(rule.split(text), (BODY, ENDING))

    def test_the_catalog_check_line_and_the_counts(self):
        self.ready()
        of = lambda: self.finding(R.LINK_ENDING, "Sales[Net Revenue]")          # noqa: E731
        self.assertEqual((of().status, of().reasons), (rules.PASSED, []))
        self.metric(1, display_name="Net sales revenue")
        self.assertEqual(of().status, rules.FAILED)
        self.assertIn("out of date", of().reasons[0])
        lines = L.report(self.project).models[0].ending_line()
        self.assertIn("0 in the model; 0 missing; 1 out of date", lines)
        self.describe("Other words that nobody signed, long enough to count.")
        self.assertEqual(of().status, rules.NOT_CHECKED)


class BodyOnly(EndingProject):
    """The rubric, drafting, evidence and signing see the body, never the ending."""

    def test_the_reader_splits_measures_only(self):
        self.describe(f"{BODY}\n\n{ENDING}")
        measure = self.measure()
        self.assertEqual((measure.description, measure.ending, measure.full_description), (BODY, ENDING, f"{BODY}\n\n{ENDING}"))
        self.edit_model("\tcolumn OrderID", f"\t/// {ENDING}\n\tcolumn OrderID")
        column = next(c for c in model_at(self.folder).columns if c.key == "pbi:contoso-sales:column:Sales:OrderID")
        self.assertTrue(column.description.endswith(ENDING))

    def test_an_ending_moves_the_models_fingerprint_and_not_the_items(self):
        self.describe(BODY)
        before = model_at(self.folder)
        self.describe(f"{BODY}\n\n{ENDING}")
        after = model_at(self.folder)
        self.assertNotEqual(before.content_fingerprint, after.content_fingerprint)
        self.assertEqual({x.key: x.fingerprint for x in all_items(before)}, {x.key: x.fingerprint for x in all_items(after)})

    def test_the_rubric_judges_the_body(self):
        from countersign_core import model_rules
        self.describe(f"Too short.\n\n{ENDING}")
        found = [f for m in model_rules.run(self.project).models for f in m.findings if "Net Revenue" in f.subject and "description" in f.rule_id]
        self.assertEqual([f.status for f in found], [rules.FAILED])

    def test_no_ending_in_what_ai_is_sent(self):
        self.describe(f"{BODY}\n\n{ENDING}")
        self.describe(f"Orders, each counted once however many lines it holds, by date.\n\n{ENDING}", "'Order Count'")
        sent = "\n".join(self.draft(redraft=True).prompts)
        self.assertIn("each counted once however many", sent)
        self.assertNotIn(ENDING, sent)
        self.assertNotIn("MET-0101", sent.replace("[catalog:MET-0101]", ""))      # only as the ID of catalog evidence

    def test_a_draft_with_an_ending_is_refused(self):
        self.draft({REVENUE: {"description": f"{BODY}\n\n{ENDING}"}}, redraft=True)
        plan = plan_sign(self.project, [REVENUE], "sam-sample", identity=SAM, confirm_best_guess=True)
        self.assertFalse(plan.ok)

    def test_signing_from_the_model_signs_the_body(self):
        self.describe(f"{BODY}\n\n{ENDING}")
        plan = plan_sign(self.project, [REVENUE], "sam-sample", identity=SAM, from_model=True)
        self.assertTrue(plan.ok, plan.checks[0].problems)
        self.assertEqual(plan.checks[0].item.definition["description"], BODY)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sign.show_plan(plan, "Sign")
        self.assertIn(f'"{ENDING}" under it: the metric ending, not part of what you sign', out.getvalue())

    def test_two_endings_are_refused_from_the_model(self):
        self.describe(f"{BODY}\n\n{ENDING}\n\n{RENAMED}")
        plan = plan_sign(self.project, [REVENUE], "sam-sample", identity=SAM, from_model=True)
        self.assertFalse(plan.ok)
        self.assertIn(me.REFUSED, self.why(plan))


class Writing(EndingProject):
    def test_a_new_link_adds_the_ending_and_the_annotation(self):
        entry = self.ready(write=False)
        before = self.files()[SALES_FILE].decode()
        self.write(items=(REVENUE,))
        after = self.files()[SALES_FILE].decode()
        value = json.dumps({"v": 1, "catalog": KEY, "metric": A + "1", "id": "MET-0101", "signed": ml.short(entry["fingerprint"])},
                           separators=(",", ":"))
        text = "".join(f"\t/// {x}\n" if x else "\t///\n" for x in self.signed_text().split("\n"))
        expected = before.replace("\tmeasure 'Net Revenue'", f"{text}\t///\n\t/// {ENDING}\n\tmeasure 'Net Revenue'")
        tag = "\t\tlineageTag: 0c0a0000-0000-4000-8000-000000000101\n"
        expected = expected.replace(tag, f"{tag}\n\t\tannotation Countersign_MetricLink = {value}\n")
        self.assertEqual(after, expected)
        self.assertEqual((self.body(), self.status(1).status, self.ending().status), (ledger.SIGNED, ledger.SIGNED, L.ENDING_RIGHT))
        again = self.only()
        self.assertEqual((again.files, again.already, again.left_out), ([], 1, []))

    def test_a_rename_replaces_only_the_ending_line(self):
        self.ready()
        before = self.files()[SALES_FILE]
        self.metric(1, display_name="Net sales revenue")
        plan = self.only()
        edit = plan.edits[0]
        self.assertEqual((edit.body_changes, edit.ending_changes, edit.links), (False, True, False))
        mw.write_plan(plan, 1)
        self.assertEqual(self.files()[SALES_FILE], before.replace(ENDING.encode(), RENAMED.encode()))

    def test_a_new_display_id_replaces_both(self):
        self.ready()
        before = self.files()[SALES_FILE]
        self.metric(1, display_id="MET-0777")
        self.write(items=(REVENUE,))
        after = self.files()[SALES_FILE]
        block = lambda data: data[data.index(b"measure 'Net Revenue'") - 400:data.index(b"measure 'Order Count'")]     # noqa: E731
        self.assertEqual(block(after), block(before).replace(b"MET-0101", b"MET-0777"))

    def test_a_revoked_link_takes_both_out(self):
        self.sign_all(REVENUE)
        self.write(items=(REVENUE,))
        before = self.files()
        self.sign_link(REVENUE, "MET-0101")
        self.write(items=(REVENUE,))
        revoke(self.project, LINK + "1", "sam-sample", "a test", identity=SAM)
        self.write(items=(REVENUE,))
        self.assertEqual(self.files(), before)
        self.assertEqual((self.body(), self.ending()), (ledger.SIGNED, None))

    def test_without_a_signed_description_only_the_annotation_goes_in(self):
        self.sign_link(REVENUE, "MET-0101")
        plan = self.only()
        self.assertEqual(self.codes(plan), ["unsigned", "ending_waits"])
        mw.write_plan(plan, 1)
        self.assertIsNone(self.measure().full_description)
        self.assertEqual(self.status(1).status, ledger.SIGNED)

    def test_a_body_changed_in_the_model_is_left_alone(self):
        self.ready(write=False)
        self.describe("Other words that nobody signed, long enough to count as a description.")
        plan = self.only()
        self.assertEqual((plan.files, self.codes(plan)), ([], ["changed"]))

    def test_a_supporting_choice_writes_the_annotation_only(self):
        entry = self.sign_link(ROWS, supporting=True)
        before = self.measure(ROWS).full_description
        self.write(items=(ROWS,))
        found = self.measure(ROWS)
        self.assertEqual((found.full_description, found.metric_link["classification"], found.metric_link["signed"]),
                         (before, ml.SUPPORTING, ml.short(entry["fingerprint"])))

    def test_an_annotation_nobody_signed_needs_include(self):
        plan = self.only(key=ORDERS)
        self.assertEqual((plan.files, self.codes(plan)), ([], ["unsigned", "link_unsigned"]))
        plan = self.only((ORDERS,), ORDERS)
        self.assertEqual((plan.count, plan.edits[0].new_link), (1, None))
        mw.write_plan(plan, 1)
        self.assertIsNone(self.measure(ORDERS).metric_link)

    def test_an_ending_nobody_signed_needs_include(self):
        self.sign_all(REVENUE)
        self.write(items=(REVENUE,))
        before = self.files()
        self.describe(f"{self.signed_text()}\n\n{ENDING}")
        self.assertEqual(self.codes(self.only()), ["ending_unsigned"])
        plan = self.only((REVENUE,))
        mw.write_plan(plan, 1)
        self.assertEqual(self.files(), before)

    def test_an_annotation_for_another_metric_is_never_overwritten_quietly(self):
        self.ready()
        self.annotate(1, {"v": 1, "catalog": KEY, "metric": A + "2", "id": "MET-0109", "signed": None})
        self.assertEqual(self.codes(self.only()), ["link_changed"])
        mw.write_plan(self.only((REVENUE,)), 1)
        self.assertEqual(self.measure().metric_link["metric"], A + "1")

    def test_a_link_signed_again_replaces_the_one_signed_before(self):
        self.ready()
        self.sign_link(REVENUE, "MET-0109")
        self.assertEqual(self.status(1).status, L.NOT_IN_MODEL)
        self.write(items=(REVENUE,))
        self.assertEqual((self.measure().metric_link["metric"], self.status(1).status), (A + "2", ledger.SIGNED))
        self.assertIn("MET-0109", self.measure().ending)

    def test_include_puts_back_the_description_first(self):
        """A description that was taken out and an unsigned annotation: one --include never does both."""
        self.sign_all(ORDERS)
        self.undo(self.write(items=(ORDERS,)).backup_id)
        plan = self.only((ORDERS,), ORDERS)
        self.assertEqual((plan.edits[0].body_changes, plan.edits[0].links, self.codes(plan)), (True, False, ["link_unsigned"]))

    def test_include_for_something_it_cannot_help(self):
        with self.assertRaisesRegex(mw.WritebackError, "can't be added back"):
            self.only((REVENUE,))

    def test_an_annotation_that_cannot_be_read_is_left_alone(self):
        self.edit_model('"id":"MET-0109","signed":null}', '"id":"MET-0109"')
        plan = self.only(key=ORDERS)
        self.assertEqual((plan.files, self.codes(plan)), ([], ["unsigned", "link_not_checked"]))

    def test_without_a_usable_read_descriptions_still_go_in(self):
        self.ready(write=False)
        cases = {"no read": lambda: [p.unlink() for p in (self.project.root / "scans" / "catalog").glob("*.json")],
                 "not public": lambda: self.set("catalog.sensitivity", "internal")}
        for what, spoil in reversed(cases.items()):
            with self.subTest(what):
                spoil()
                plan = self.only()
                self.assertEqual((plan.edits[0].body_changes, plan.edits[0].new_ending, plan.edits[0].links), (True, None, False))
                self.assertEqual(self.codes(plan), ["link_not_checked"])

    def test_nothing_is_written_from_the_made_up_catalog_outside_a_test(self):
        self.ready(write=False)
        with mock.patch.object(L, "stand_in_accepted", return_value=False):
            plan = self.only()
            self.assertEqual((plan.edits[0].new_ending, plan.edits[0].links), (None, False))
            self.assertIn("made-up catalog, so nothing can be written from it", plan.left_out[0].text)

    def test_a_link_revoked_after_the_diff_stops_the_write(self):
        self.ready(write=False)
        plan, before = self.only(), self.files()
        revoke(self.project, LINK + "1", "sam-sample", "a test", identity=SAM)
        with self.assertRaisesRegex(mw.WritebackError, "ledger changed"):
            mw.write_plan(plan, 1)
        self.assertEqual(self.files(), before)

    def test_a_catalog_read_after_the_diff_refuses_the_file(self):
        self.ready(write=False)
        plan, before = self.only(), self.files()
        self.metric(1, display_name="Net sales revenue")
        result = mw.write_plan(plan, 1)
        self.assertEqual((result.written, [r.code for _, r in result.refused_files]), ([], ["file_changed"]))
        self.assertEqual(self.files(), before)

    def test_the_count_is_measures_not_lines(self):
        self.ready(write=False)
        plan = self.only()
        self.assertEqual((plan.count, plan.noun), (1, "measure"))
        with self.assertRaisesRegex(mw.WritebackError, "number of measures"):
            mw.write_plan(plan, 3)


class Undoing(EndingProject):
    def test_undo_gives_back_the_exact_bytes_each_way(self):
        self.sign_all(REVENUE)
        self.write(items=(REVENUE,))
        plain = self.files()
        self.sign_link(REVENUE, "MET-0101")
        first = self.write(items=(REVENUE,))
        linked = self.files()
        self.metric(1, display_id="MET-0777")
        second = self.write(items=(REVENUE,))
        back = self.undo(second.backup_id)
        self.assertEqual(self.files(), linked)
        self.undo(first.backup_id)
        self.assertEqual(self.files(), plain)
        self.assertEqual((self.body(), self.status(1).status, self.ending().status),
                         (ledger.SIGNED, L.NOT_IN_MODEL, L.ENDING_MISSING))
        with self.assertRaises(mw.WritebackError):              # nothing of it is there any more
            self.undo(back.backup_id)

    def test_what_changed_since_stays(self):
        self.ready(write=False)
        done = self.write(items=(REVENUE,))
        self.annotate(1, None)
        plan = self.plan_undo(done.backup_id)
        self.assertEqual((plan.files, self.codes(plan)), ([], ["not_ours"]))

    def test_desktops_own_spacing_doesnt_block_an_undo(self):
        self.ready(write=False)
        before = self.files()
        done = self.write(items=(REVENUE,))
        old = next(x for x in self.sales.read_text(encoding="utf-8").split("\n") if A + "1" in x)       # Net Revenue's comes first
        self.edit_model(old, old.replace('":', '": ').replace(',"', ', "'))
        self.undo(done.backup_id)
        self.assertEqual(self.files(), before)

    def test_undoing_a_link_leaves_a_later_description_alone(self):
        self.sign_link(REVENUE, "MET-0101")
        done = self.write(items=(REVENUE,))
        self.describe(BODY)
        self.undo(done.backup_id)
        self.assertEqual((self.measure().description, self.measure().metric_link), (BODY, None))

    def test_a_write_from_before_links_can_still_be_undone(self):
        self.sign_all(REVENUE)
        before = self.files()
        done = self.write(items=(REVENUE,))
        manifest = json.loads((self.project.model_backups_dir / "contoso-sales" / done.backup_id / mw.MANIFEST).read_text("utf-8"))
        self.assertFalse(any(k.startswith(("ending_", "link_")) for f in manifest["files"] for i in f["items"] for k in i))
        self.undo(done.backup_id)
        self.assertEqual(self.files(), before)


class LogAndScreen(EndingProject):
    run_apply = WriterCommands.run_apply

    def test_the_log_holds_hashes_only_and_counts_each_part(self):
        self.ready()
        line = self.log()[0]["items"][0]
        self.assertEqual(line["after"], pi.text_sha(self.signed_text()))
        self.assertEqual((line["ending_before"], line["ending_after"]), (None, pi.text_sha(ENDING)))
        self.assertEqual((line["link_before"], line["link_after"]), (None, mw.link_sha(self.measure().metric_link)))
        text = self.project.model_writes_log.read_text(encoding="utf-8")
        for words in ("Net revenue", "MET-0101", A + "1", self.signed_text()):
            self.assertNotIn(words, text)
        self.metric(1, display_name="Net sales revenue")
        self.write(items=(REVENUE,))
        n = wl.counts(self.log())
        self.assertEqual((n["writes"], n["descriptions"], n["endings"], n["links"]), (2, 1, 2, 1))
        self.assertIn("2** (1 descriptions, 2 metric endings, 1 metric links)", ai_exposure_report.model_writes_section(self.project)[-1])
        self.assertIn("1 measure(s) or other item(s) written to", wl.last_write(self.project))

    def test_the_dry_run_and_the_typed_count(self):
        self.ready()
        self.metric(1, display_name="Net sales revenue")
        code, out = self.run_apply("--model", "contoso-sales", "--item", REVENUE)
        self.assertEqual(code, 0, out)
        for words in (f"-    /// {ENDING}", f"+    /// {RENAMED}", "     /// ",
                      "1 measure in 1 file. Descriptions: 0 to add, 0 to replace, 0 to remove. "
                      "Endings: 0 to add, 1 to replace, 0 to remove. Links: 0 to add, 0 to replace, 0 to remove"):
            self.assertIn(words, out)
        self.assertNotIn("SUM(", out)
        code, out = self.run_apply("--model", "contoso-sales", "--item", REVENUE, "--write", answers=["1"])
        self.assertEqual(code, 0, out)
        self.assertIn("Type the number of measures", out)
        self.assertIn("Written: 1 measure in 1 file", out)

    def test_the_annotation_is_shown_and_status_names_the_ending(self):
        self.ready(write=False)
        _, out = self.run_apply("--model", "contoso-sales", "--item", REVENUE)
        self.assertRegex(out, r"\n\+        annotation Countersign_MetricLink = \{")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sign._pbi_status(self.project, "contoso-sales")
        self.assertIn(L.ENDING_WAITS, out.getvalue())


class Bytes(unittest.TestCase):
    """new_files on copies of both models: only /// lines and the one annotation change, whatever the line endings."""

    VALUE = '{"v":1,"classification":"supporting_measure","signed":"sha256:00000000"}'

    def copies(self):
        for source in (MODEL_FIXTURE, ROOT / "powerbi" / "FEC.SemanticModel"):
            for style in ("lf", "crlf", "bom", "no_last_line_end"):
                with tempfile.TemporaryDirectory() as base:
                    folder = Path(base) / source.name
                    shutil.copytree(source, folder, ignore=shutil.ignore_patterns(".pbi"))
                    for path in folder.glob("definition/tables/*.tmdl"):
                        data = path.read_bytes().replace(b"\r\n", b"\n")
                        data = data.replace(b"\n", b"\r\n") if style in ("crlf", "bom") else data
                        data = data.rstrip(b"\r\n") if style == "no_last_line_end" else data
                        path.write_bytes((mw.BOM if style == "bom" else b"") + data)
                    yield f"{source.name}, {style}", folder

    def change(self, folder, block):
        model = model_at(folder)
        changes = mw.new_files(model, identity_patterns(), MAX, 5, {m.key: block(m) for m in model.measures if not m.link_problem})
        for c in changes:
            (folder / c.file).write_bytes(c.after)
        return changes

    def test_add_then_take_out_gives_the_same_bytes(self):
        for what, folder in self.copies():
            with self.subTest(what):
                # start with no ending and no link: the FEC model has the owner's (C8c, commit 4)
                self.change(folder, lambda m: mw.Block(m.description, link=mw.Link(None)) if m.ending
                            else mw.Block(m.full_description, keep=True, link=mw.Link(None)))
                self.assertFalse([m.key for m in model_at(folder).measures if m.ending or m.metric_link])
                before = {p.name: p.read_bytes() for p in folder.glob("definition/tables/*.tmdl")}
                changes = self.change(folder, lambda m: mw.Block(me.add_to(m.description or "Words.", ENDING), link=mw.Link(self.VALUE)))
                self.assertTrue(changes)
                for c in changes:
                    if b"\r\n" in c.before:
                        self.assertEqual(c.after.count(b"\n"), c.after.count(b"\r\n"))
                    lines = re.findall(rb"[^\n]*\n|[^\n]+", c.after)
                    self.assertEqual(sum(b"Countersign_MetricLink" in x for x in lines), len(c.edits))
                for m in model_at(folder).measures:
                    self.assertEqual((m.ending, m.metric_link["classification"]), (ENDING, ml.SUPPORTING))
                had = {m.key for c in changes for m in c.edits if m.old_text}
                self.change(folder, lambda m: mw.Block(m.description if m.key in had else None, link=mw.Link(None)))
                self.assertEqual({p.name: p.read_bytes() for p in folder.glob("definition/tables/*.tmdl")}, before)

    def test_next_to_desktops_own_annotation(self):
        _, folder = next(self.copies())
        path = folder.parent / "other" / MODEL_FIXTURE.name
        shutil.copytree(MODEL_FIXTURE, path)
        sales = path / SALES_FILE
        tag = "\t\tlineageTag: 0c0a0000-0000-4000-8000-000000000104\n"
        text = sales.read_text(encoding="utf-8").replace(tag, f"{tag}\n\t\tannotation PBI_FormatHint = {{\"isGeneralNumber\":true}}\n")
        sales.write_bytes(text.encode("utf-8"))
        model = model_at(path)
        change = mw.new_files(model, identity_patterns(), MAX, 5, {ROWS: mw.Block(None, keep=True, link=mw.Link(self.VALUE))})[0]
        hint = "\t\tannotation PBI_FormatHint = {\"isGeneralNumber\":true}\n"
        self.assertEqual(change.after.decode(), text.replace(hint, f"{hint}\n\t\tannotation Countersign_MetricLink = {self.VALUE}\n"))

    def test_a_mistake_in_the_new_bytes_is_caught(self):
        model, real = model_at(MODEL_FIXTURE), mw._edited
        block = {REVENUE: mw.Block(me.add_to(BODY, ENDING), link=mw.Link(self.VALUE))}
        for what, spoil in {"another line": lambda b: b.replace(b"summarizeBy: sum", b"summarizeBy: none", 1),
                            "another ending": lambda b: b.replace(ENDING.encode(), RENAMED.encode()),
                            "another link": lambda b: b.replace(b"sha256:00000000", b"sha256:11111111"),
                            "someone else's link": lambda b: b.replace(b'"id":"MET-0109"', b'"id":"MET-0108"')}.items():
            with self.subTest(what), mock.patch.object(mw, "_edited", lambda d, e: spoil(real(d, e))), \
                    self.assertRaises(mw.WritebackError):
                mw.new_files(model, identity_patterns(), MAX, 5, block)


class SignedFecTexts(unittest.TestCase):
    def test_none_of_the_signed_fec_descriptions_ends_like_the_configured_ending(self):
        from countersign_core.project import Project
        from countersign_core.settings import load_setting
        rule = me.rule_from(load_setting(Project(), "catalog"))
        texts = [json.loads(p.read_text(encoding="utf-8")) for p in (ROOT / "governance" / "signed").glob("*.json")]
        texts = [t for t in texts if str(t.get("kind", "")).startswith("pbi_") and t["kind"] != ml.KIND and t.get("model") == "fec"]
        self.assertGreaterEqual(len({t["item"] for t in texts}), 45)
        self.assertFalse([t["item"] for t in texts if rule.ends_like(t["description"])])


if __name__ == "__main__":
    unittest.main()
