"""Signing a description the Power BI model already holds (Connectors C7, commit 1): no draft, no evidence, the same refusals. Every
test runs in a throwaway project with a made-up signer; the real ledger is never opened for writing."""

from __future__ import annotations

import contextlib
import io
from unittest import mock

from tests import test_bulk_signoff as bulk
from tests.fake_drafter import GOOD, use_contoso
from tests.support import IDENTITY, SIGNER, TempProject, needs_dbt_state
from tests.test_model_signing import ALEX, NOTES, ORDERS, SigningProject

import sign
from countersign_core import ledger, model_drafting as md, pbi_items as pi, signing, snapshots
from countersign_core.ledger_store import ledger_store
from countersign_core.signing import BatchFilters, commit, plan_batch

REVENUE = "pbi:contoso-sales:measure:Sales:Net Revenue"
REVENUE_TEXT = "Revenue from completed orders, in US dollars, after returns. Excludes tax and shipping."
OWN = "Number of distinct sales orders placed, each order counted once whatever it holds."
FROM_MODEL = BatchFilters("contoso-sales", "measure", from_model=True)


class Single(SigningProject):
    def test_it_is_signed_as_it_is_and_is_in_the_model_at_once(self):
        entry, = self.sign(REVENUE, from_model=True)
        self.assertEqual((entry["item"], entry["note"], entry["schema"]), (REVENUE, pi.FROM_MODEL_NOTE, 3))
        signed = snapshots.read_snapshot(self.project, entry["fingerprint"])
        self.assertEqual((signed["description"], signed["basis"], signed["evidence"], signed["edited_by_person"]),
                         (REVENUE_TEXT, "from_model", [], False))
        self.assertEqual((self.status(REVENUE).status, self.status(REVENUE).counts_as_signed), (ledger.SIGNED, True))
        store = ledger_store(self.project)
        self.assertEqual(ledger.verify_chain(store) + ledger.verify_entries(store), [])
        self.assertIn("already signed", self.plan(REVENUE, from_model=True).skipped[0])

    def test_its_line_breaks_are_kept(self):
        self.describe("Number of distinct sales orders placed.  ", "", "Each order is counted once.")
        entry, = self.sign(ORDERS, from_model=True)
        self.assertEqual(snapshots.read_snapshot(self.project, entry["fingerprint"])["description"],
                         "Number of distinct sales orders placed.\n\nEach order is counted once.")
        self.assertEqual((self.status().status, self.status().reason), (ledger.SIGNED, ""))

    def test_what_is_refused(self):
        self.assertIn("holds no description", self.refused(ORDERS, from_model=True))
        self.assertIn("a person is inside", self.refused(NOTES, from_model=True))
        self.assertIn("isn't in the model any more", self.refused(REVENUE + "s", from_model=True))
        self.describe("Too short")
        self.refused(ORDERS, from_model=True)
        self.describe("Number of distinct sales\torders placed, each order counted once.")
        self.assertIn("control character", self.refused(ORDERS, from_model=True))
        self.assertIn("git user.name does not match", self.refused(REVENUE, from_model=True, who=ALEX))
        self.assertEqual(self.snapshots(), [])

    def test_only_power_bi_items(self):
        self.assertIn("only Power BI items", self.refused("metric:anything", from_model=True))

    def test_a_figure_is_a_warning_that_is_shown(self):
        self.describe("Number of distinct sales orders placed in the 2024 season, each counted once.")
        plan = self.plan(ORDERS, from_model=True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sign.show_plan(plan, "Sign")
        self.assertTrue(plan.ok, self.why(plan))
        self.assertIn("warning: states a figure (2024)", out.getvalue())
        self.assertIn("SIGNED FROM THE MODEL: no draft, no evidence cited", out.getvalue())
        self.assertNotIn("tests passed", out.getvalue())

    def test_a_text_changed_after_it_was_shown_is_not_signed(self):
        plan = self.plan(REVENUE, from_model=True)
        self.describe(OWN, name="measure 'Net Revenue'")
        with self.assertRaises(ledger.LedgerConflict):
            commit(plan)
        self.assertEqual((self.entries(), self.snapshots()), ([], []))

    def test_it_settles_a_description_changed_in_the_model(self):
        self.draft_cited()
        self.sign(ORDERS)
        self.describe(OWN)
        self.assertEqual(self.status().status, pi.CHANGED_IN_MODEL)
        plan = self.plan(ORDERS, from_model=True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sign.show_plan(plan, "Sign")
        self.assertIn(f"replaces the signed text: {GOOD}", out.getvalue())
        commit(plan)
        self.assertEqual((self.status().status, len(self.entries())), (ledger.SIGNED, 2))

    def test_a_draft_is_never_mixed_in_and_is_mentioned(self):
        self.describe(OWN)
        real = md.load_run
        with mock.patch.object(md, "load_run", lambda project: real(project, include_passing=True)):     # --include-passing
            self.draft_cited()
        plan = self.plan(ORDERS, from_model=True)
        self.assertEqual(plan.checks[0].item.definition["description"], OWN)
        self.assertIn("an unsigned draft", plan.checks[0].pbi.notes[0])
        commit(plan)
        self.assertEqual(self.status().definition["description"], OWN)

    def test_the_model_must_be_public(self):
        use_contoso(self.project, "internal")
        self.assertIn("level is internal", self.refused(REVENUE, from_model=True))


class Batch(bulk.BulkProject):
    def test_it_picks_the_texts_in_the_model_and_no_draft(self):
        batch = self.batch(FROM_MODEL)
        self.assertEqual(self.ids(batch), [REVENUE, "pbi:contoso-sales:measure:Sales:_Rows"])
        self.assertIn("holds no description", self.reason(batch, ORDERS))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            sign.show_batch(batch)
        self.assertIn("Signed from the model, no evidence cited: 2", out.getvalue())
        self.assertNotIn("Evidence:", out.getvalue())
        result = self.write(batch)
        self.assertEqual({(e["note"], e["batch_size"]) for e in result.written}, {(pi.FROM_MODEL_NOTE, 2)})
        self.assertEqual(self.status(REVENUE).status, ledger.SIGNED)
        self.intact()

    def test_a_figure_leaves_it_out_until_it_is_added_back(self):
        self.describe("Number of distinct sales orders placed in the 2024 season, each counted once.")
        batch = self.batch(FROM_MODEL)
        self.assertIn(ORDERS, self.can_add(batch))
        result = self.write(self.batch(FROM_MODEL, [ORDERS]))
        self.assertTrue(next(e for e in result.written if e["item"] == ORDERS)["batch_exception"])

    def test_a_text_changed_meanwhile_is_dropped(self):
        batch = self.batch(FROM_MODEL)
        self.describe(OWN, name="measure 'Net Revenue'")
        self.assertEqual([d.item for d in self.write(batch).dropped], [REVENUE])

    def test_a_description_changed_in_the_model_is_picked(self):
        commit(self.plan(ORDERS))
        self.describe(OWN)
        self.assertIn(ORDERS, self.ids(self.batch(FROM_MODEL)))
        only = BatchFilters("contoso-sales", None, ("changed-in-model",), True)
        self.assertEqual(self.ids(self.batch(only)), [ORDERS])

    def test_dbt_kinds_are_refused(self):
        with self.assertRaisesRegex(ledger.LedgerError, "only Power BI items"):
            self.batch(BatchFilters(kind="metric", from_model=True))

    def test_capitals_in_the_model_name_do_not_matter(self):
        self.assertEqual(self.ids(self.batch(BatchFilters("Contoso-SALES"))), self.ids(self.batch()))


class Commands(bulk.BulkProject):
    run_sign = bulk.CommandLine.run_sign

    def test_single_from_the_command_line_then_status(self):
        code, out = self.run_sign("sign", REVENUE, "--signer", "sam-sample", "--from-model", answers=["yes"])
        self.assertEqual(code, 0, out)
        out = self.run_sign("status", "--model", "CONTOSO-Sales")[1]
        self.assertIn(f"  IN MODEL         {REVENUE}  by sam-sample", out)
        self.describe(OWN, name="measure 'Net Revenue'")
        self.assertIn(f"  CHANGED IN MODEL {REVENUE}  by sam-sample", self.run_sign("status", "--kind", "pbi")[1])
        code, out = self.run_sign("verify", "--strict")
        self.assertEqual(code, 1)
        self.assertIn(f"CHANGED IN MODEL {REVENUE}", out)

    def test_batch_from_the_command_line(self):
        code, out = self.run_sign("sign", "--batch", "--model", "contoso-sales", "--kind", "measure", "--signer", "sam-sample",
                                  "--from-model", answers=["reviewed", "2"])
        self.assertEqual(code, 0, out)
        self.assertIn("Signed 2 items into", out)

    def test_it_does_not_go_with_a_best_guess(self):
        code, out = self.run_sign("sign", REVENUE, "--signer", "sam-sample", "--from-model", "--confirm-best-guess")
        self.assertEqual(code, 2, out)
        self.nothing_written()


@needs_dbt_state
class Dbt(TempProject):
    def test_a_dbt_model_is_never_picked_from_the_model(self):
        batch = plan_batch(self.project, SIGNER, BatchFilters("fct_independent_expenditures", from_model=True), identity=IDENTITY)
        self.assertEqual(batch.plan.checks, [])
        self.assertIn("no model is called", "; ".join(batch.plan.problems))

    def test_dbt_names_take_any_case(self):
        self.assertTrue(signing.same_name("FCT_Independent_Expenditures", "fct_independent_expenditures"))
        self.assertFalse(signing.same_name("fct", None))
