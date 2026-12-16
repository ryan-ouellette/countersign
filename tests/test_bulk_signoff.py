"""Bulk sign-off (R-093, Connectors C6b commit 3): picking the set, adding items back, the typed answers, and the write. Every
test runs in a throwaway project with a made-up signer; the real ledger is never opened for writing."""

from __future__ import annotations

import contextlib
import io
import json
import time
import unittest
from unittest import mock

from tests.support import IDENTITY, MODEL_FIXTURE_REL, SIGNER, TempProject, needs_dbt_state
from tests.test_model_signing import ALEX, GOOD, MARGIN, ORDERS, SAM, SEGMENT, SigningProject

import sign
from countersign_core import ledger, model_drafting as md, pbi_items as pi, settings_edit, signing, snapshots
from countersign_core.ledger_store import ledger_store
from countersign_core.signing import BatchFilters, commit, commit_batch, plan_batch, plan_sign, revoke

AMOUNT = "pbi:contoso-sales:column:Sales:Amount"
ORDER_DATE = "pbi:contoso-sales:column:Sales:OrderDate"
CITED = [ORDER_DATE, AMOUNT, ORDERS]                   # cite the reference note; every other draft is a best guess
SALES = BatchFilters("contoso-sales")


class BulkProject(SigningProject):
    """The made-up model, public and owned by Sam, with three cited drafts and nine best guesses."""

    def setUp(self):
        super().setUp()
        self.own("sam-sample")
        self.bulk(roles=["Business Owner"], enabled=True)
        cited = {"best_guess": False, "evidence": [{"id": "ref:orders.md#3", "used_for": "what is counted"}]}
        self.draft({key: dict(cited) for key in CITED})

    def own(self, owner):
        entry = {"folder": MODEL_FIXTURE_REL, "sensitivity": "public", "lowered_because": "Made-up data only"}
        settings_edit.set_value(self.project.settings, "model_source.folders", [entry | ({"owner": owner} if owner else {})])

    def bulk(self, **values):
        for key, value in values.items():
            settings_edit.set_value(self.project.settings, f"signing.bulk.{key}", value)

    def batch(self, filters=SALES, include=(), who=SAM, signer="sam-sample"):
        return plan_batch(self.project, signer, filters, include, identity=who)

    @staticmethod
    def ids(batch):
        return [c.item.id for c in batch.plan.checks]

    @staticmethod
    def can_add(batch):
        return [o.item for o in batch.left_out if o.can_add]

    def reason(self, batch, item):
        return next(o.reason for o in batch.left_out if o.item == item)

    def write(self, batch):
        return commit_batch(batch, reviewed=True, count=len(batch.plan.checks))

    def nothing_written(self):
        self.assertEqual((self.entries(), self.snapshots()), ([], []))

    def intact(self):
        store = ledger_store(self.project)
        self.assertEqual(ledger.verify_chain(store) + ledger.verify_entries(store), [])


class Picking(BulkProject):
    def test_cited_drafts_are_in_and_best_guesses_are_left_out_to_add_back(self):
        batch = self.batch()
        self.assertTrue(batch.ok, batch.plan.problems)
        self.assertEqual(self.ids(batch), CITED)
        self.assertEqual(len(self.can_add(batch)), 9)
        self.assertEqual(self.reason(batch, SEGMENT), "a best guess")
        self.assertIn("draft it first", self.reason(batch, "pbi:contoso-sales:measure:Sales:Net Revenue"))
        self.nothing_written()

    def test_each_kind_filter(self):
        self.assertEqual(self.ids(self.batch(BatchFilters("contoso-sales", "column"))), [ORDER_DATE, AMOUNT])
        self.assertEqual(self.ids(self.batch(BatchFilters(kind="measure"))), [ORDERS])
        tables = self.batch(BatchFilters("contoso-sales", "table"))
        self.assertEqual(tables.plan.problems, ["nothing to sign"])
        self.assertEqual(len(self.can_add(tables)), 3)

    def test_a_filter_is_needed_and_must_mean_something(self):
        with self.assertRaisesRegex(ledger.LedgerError, "--model or --kind"):
            self.batch(BatchFilters())
        with self.assertRaisesRegex(ledger.LedgerError, "unknown filter value 'review'"):
            self.batch(BatchFilters(kind="review"))
        self.assertIn("no model is called nowhere", self.batch(BatchFilters("nowhere")).plan.problems[0])

    def test_only_items_the_signer_owns(self):
        for owner, words in ((None, "has no owner"), ("alex-example", "the owner is alex-example")):
            self.own(owner)
            batch = self.batch()
            self.assertEqual(self.ids(batch), [])
            self.assertIn(words, batch.left_out[0].reason)

    def test_revoked_items_only_when_asked_for(self):
        commit(self.plan(ORDERS))
        revoke(self.project, ORDERS, "sam-sample", "wrong unit", identity=SAM)
        batch = self.batch()
        self.assertNotIn(ORDERS, self.ids(batch))
        self.assertIn("--status revoked picks it", " ".join(batch.plan.notes).replace("them", "it"))
        self.assertEqual(self.ids(self.batch(BatchFilters("contoso-sales", None, ("revoked",)))), [ORDERS])

    def test_signed_items_are_counted_and_an_edited_one_is_picked(self):
        commit(self.plan(ORDERS, AMOUNT))
        batch = self.batch()
        self.assertEqual((self.ids(batch), sorted(batch.already)), ([ORDER_DATE], sorted([ORDERS, AMOUNT])))
        self.set_text(GOOD + " Returned orders are counted too.")
        self.assertIn("1 signed item(s) have a newer draft: sign those on their own", self.batch().plan.notes)

    def test_a_draft_with_a_warning_or_a_conflict_is_left_out(self):
        self.change_draft("conflicts: []", "conflicts: ['Lines or orders?']")
        self.set_text("What each made-up sales order amounts to, " + "in plain words and with nothing left out, " * 5
                      + "as the note says.", AMOUNT)
        batch = self.batch()
        self.assertEqual(self.ids(batch), [ORDER_DATE])
        self.assertEqual(self.reason(batch, ORDERS), "1 conflict(s) to resolve")
        self.assertIn("warning: ", self.reason(batch, AMOUNT))
        self.assertEqual(self.ids(self.batch(include=[ORDERS])), [ORDER_DATE, ORDERS])

    def test_what_single_sign_off_refuses_is_never_in_a_batch(self):
        self.set_text("Too short", AMOUNT)
        self.change_draft("however many lines it has", "whatever it holds")
        batch = self.batch()
        self.assertEqual(self.ids(batch), [ORDER_DATE])
        for key in (AMOUNT, ORDERS):
            self.assertFalse(self.plan(key).ok)
            self.assertIn("can't be added back", self.batch(include=[key]).plan.problems[0])

    def test_a_model_that_is_not_public_or_not_readable(self):
        settings_edit.set_value(self.project.settings, "model_source.folders",
                                [{"folder": MODEL_FIXTURE_REL, "sensitivity": "internal",
                                  "lowered_because": "Made-up data only", "owner": "sam-sample"}])
        batch = self.batch()
        self.assertEqual(self.ids(batch), [])
        self.assertIn("the model's level is internal", self.reason(batch, ORDERS))
        settings_edit.set_value(self.project.settings, "adapters.model_source", "none")
        self.assertIn("not checked", self.batch(BatchFilters(kind="column")).left_out[0].reason)


class AddingBack(BulkProject):
    def test_a_best_guess_is_signed_as_an_exception(self):
        result = self.write(self.batch(include=[SEGMENT, SEGMENT]))
        by_item = {e["item"]: e for e in result.written}
        self.assertEqual(set(by_item), {*CITED, SEGMENT})
        self.assertEqual((by_item[SEGMENT]["batch_exception"], by_item[SEGMENT]["note"]), (True, pi.BEST_GUESS_NOTE))
        self.assertFalse(any("batch_exception" in by_item[k] or "note" in by_item[k] for k in CITED))

    def test_names_that_cannot_be_added_back(self):
        for name, words in (("pbi:contoso-sales:measure:Sales:Nothing", "not in the set the filters pick"),
                            (ORDERS, "in the batch already"),
                            ("pbi:contoso-sales:measure:Sales:Net Revenue", "draft it first")):
            batch = self.batch(include=[name])
            self.assertFalse(batch.ok)
            self.assertIn(words, "; ".join(batch.plan.problems))
        self.assertFalse(self.batch(BatchFilters("contoso-sales", "measure"), [SEGMENT]).ok)


class WhoAndHowMany(BulkProject):
    def blocked(self, words, **options):
        batch = self.batch(**options)
        self.assertIn(words, "; ".join(batch.plan.problems))
        with self.assertRaises(ledger.LedgerError):
            self.write(batch)
        self.nothing_written()

    def test_switched_off(self):
        self.bulk(enabled=False)
        self.blocked("bulk sign-off is off")

    def test_a_role_that_may_sign_but_not_in_bulk(self):
        self.own("alex-example")
        self.blocked("the role Product Owner may not sign in bulk", who=ALEX, signer="alex-example")

    def test_somebody_else_at_the_keyboard(self):
        batch = self.batch(who=ALEX)
        self.assertFalse(batch.ok)
        with self.assertRaises(ledger.LedgerError):
            self.write(batch)
        self.nothing_written()

    def test_one_over_the_largest_batch_is_refused_never_cut_short(self):
        self.bulk(max_items=3)
        self.assertTrue(self.batch().ok)
        self.blocked("4 items is more than the largest batch, 3", include=[SEGMENT])

    def test_the_review_and_the_count_are_both_needed(self):
        batch = self.batch()
        for reviewed, count in ((False, 3), ("yes", 3), (True, 2), (True, 4), (True, None), (True, True)):
            with self.assertRaises(ledger.LedgerError):
                commit_batch(batch, reviewed=reviewed, count=count)
        self.nothing_written()


class Writing(BulkProject):
    def test_one_entry_per_item_in_one_batch(self):
        result = self.write(self.batch())
        self.assertEqual([e["item"] for e in result.written], CITED)
        self.assertEqual({(e["batch_id"], e["batch_size"]) for e in result.written}, {(result.batch_id, 3)})
        self.assertEqual((len(self.entries()), len(self.snapshots()), result.dropped), (3, 3, []))
        self.assertEqual(self.status().status, pi.NOT_IN_MODEL)
        self.intact()
        self.assertEqual(ledger.batch_line(self.entries()), "Batches: 1 (3 items)")
        self.assertEqual(self.batch().plan.problems, ["nothing to sign"])

    def test_it_signs_exactly_what_single_sign_off_would(self):
        expected = {c.item.id: c.item.fingerprint for c in self.plan(*CITED).checks}
        self.assertEqual({e["item"]: e["fingerprint"] for e in self.write(self.batch()).written}, expected)

    def test_a_changed_item_is_dropped_and_the_size_is_what_was_written(self):
        batch = self.batch()
        self.set_text(GOOD + " Returned orders are counted too.")
        result = self.write(batch)
        self.assertEqual([e["item"] for e in result.written], [ORDER_DATE, AMOUNT])
        self.assertEqual({e["batch_size"] for e in result.written}, {2})
        self.assertEqual([(d.item, d.reason) for d in result.dropped], [(ORDERS, "it changed since the summary was shown")])
        self.intact()

    def test_an_item_signed_or_gone_or_failing_meanwhile_is_dropped(self):
        batch = self.batch()
        commit(self.plan(ORDERS))
        self.set_text("Too short", AMOUNT)
        self.draft_file(ORDER_DATE).unlink()
        result = self.write(batch)
        self.assertEqual((result.written, result.batch_id, len(self.entries())), ([], None, 1))
        reasons = {d.item: d.reason for d in result.dropped}
        self.assertEqual(reasons[ORDERS], "already signed since the summary was shown")
        self.assertIn("draft it first", reasons[ORDER_DATE])
        self.assertEqual(len(reasons), 3)

    def test_a_conflict_added_meanwhile_is_dropped(self):
        batch = self.batch()
        self.change_draft("conflicts: []", "conflicts: ['Lines or orders?']")
        self.assertEqual([d.item for d in self.write(batch).dropped], [ORDERS])

    def test_a_conflict_reworded_meanwhile_is_dropped(self):
        self.change_draft("conflicts: []", "conflicts: ['Lines or orders?']")
        batch = self.batch(include=[ORDERS])
        self.change_draft("Lines or orders?", "Before or after returns?")
        self.assertEqual([d.item for d in self.write(batch).dropped], [ORDERS])

    def test_a_new_item_is_never_added_to_a_batch_already_shown(self):
        batch = self.batch(BatchFilters("contoso-sales", "column"))
        self.draft({SEGMENT: {"best_guess": True}}, redraft=False)
        commit(self.plan(AMOUNT))
        self.assertEqual([e["item"] for e in self.write(batch).written], [ORDER_DATE])

    def test_two_overlapping_batches_sign_each_item_once(self):
        everything, columns = self.batch(), self.batch(BatchFilters("contoso-sales", "column"))
        self.write(columns)
        result = self.write(everything)
        self.assertEqual([e["item"] for e in result.written], [ORDERS])
        self.assertEqual(sorted(d.item for d in result.dropped), sorted([ORDER_DATE, AMOUNT]))
        self.assertEqual(ledger.batch_line(self.entries()), "Batches: 2 (3 items)")
        self.intact()

    def test_a_problem_with_the_whole_batch_stops_all_of_it(self):
        batch = self.batch()
        self.bulk(enabled=False)
        with self.assertRaisesRegex(ledger.LedgerError, "bulk sign-off is off"):
            self.write(batch)
        self.bulk(enabled=True, max_items=2)
        with self.assertRaisesRegex(ledger.LedgerError, "max_items now allows"):
            self.write(batch)
        self.bulk(max_items=50)
        rubric = self.project.rubric
        rubric.write_text(rubric.read_text(encoding="utf-8").replace("version: 1", "version: 2", 1), encoding="utf-8")
        with self.assertRaisesRegex(ledger.LedgerError, "the rubric changed"):
            self.write(batch)
        self.nothing_written()

    def test_a_failed_append_records_nothing(self):
        batch = self.batch()
        with mock.patch.object(ledger, "append", side_effect=ledger.LedgerConflict("another entry was written")), \
                self.assertRaises(ledger.LedgerConflict):
            self.write(batch)
        self.assertEqual(self.entries(), [])
        self.assertTrue(snapshots.verify_snapshots(self.project).ok)
        self.assertEqual(len(self.write(batch).written), 3)

    def test_a_signed_batch_can_be_revoked_item_by_item(self):
        self.write(self.batch())
        entry = revoke(self.project, ORDERS, "sam-sample", "wrong unit", identity=SAM)
        self.assertFalse(set(ledger.BATCH_FIELDS) & set(entry))
        self.intact()


class CommandLine(BulkProject):
    def run_sign(self, *argv, answers=None):
        """sign.py in this process, in the throwaway project, as the made-up signer. answers: what is typed; None: no terminal."""
        out = io.StringIO()
        typed = iter(answers or [])
        stdin = mock.Mock(isatty=lambda: answers is not None)
        with mock.patch.object(sign, "Project", lambda: self.project), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out), mock.patch("countersign_core.identity.GitSigners.current", return_value=SAM), \
                mock.patch("builtins.input", lambda prompt: (out.write(prompt), next(typed))[1]), \
                mock.patch.object(sign.sys, "stdin", stdin), mock.patch.object(sign.sys, "argv", ["sign.py", *argv]), \
                self.assertRaises(SystemExit) as e:
            sign.main()
        return e.exception.code, out.getvalue()

    BATCH = ("sign", "--batch", "--model", "contoso-sales", "--signer", "sam-sample")

    def test_everything_is_shown_then_both_answers_sign_it(self):
        code, out = self.run_sign(*self.BATCH, "--include", SEGMENT, answers=["reviewed", "4"])
        self.assertEqual(code, 0, out)
        for words in (GOOD, "evidence ref:orders.md#3: ", "look closer: a best guess", "BEST GUESS", "contoso-sales: 3 columns, 1 measure",
                      "Evidence: 3 cited, 1 best guess", "Left out: 8 can be added back", "Signed 4 items into"):
            self.assertIn(words, out)
        self.assertNotIn("DISTINCTCOUNT", out)
        self.assertLess(out.index(GOOD), out.index("Type reviewed"))
        self.assertIn("in batch:", self.run_sign("status", "--kind", "pbi")[1])
        self.assertIn("Batches: 1 (4 items, 1 added back on purpose)", self.run_sign("verify")[1])

    def test_a_wrong_answer_or_no_terminal_writes_nothing(self):
        for answers in (["yes"], ["reviewed", "yes"], ["reviewed", "2"], ["reviewed", ""], ["", "3"], None):
            with self.subTest(answers=answers):
                code, out = self.run_sign(*self.BATCH, answers=answers)
                self.assertEqual(code, 1)
                self.assertIn("othing written", out)
        self.nothing_written()

    def test_the_summary_says_when_nothing_was_refused(self):
        self.assertIn("can't be signed: ", self.run_sign(*self.BATCH, "--dry-run")[1])
        batch = self.batch()
        batch.left_out = [o for o in batch.left_out if o.can_add]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            sign.show_batch(batch)
        self.assertIn("Left out: 9 can be added back; nothing was refused", out.getvalue())

    def test_status_for_one_model(self):
        code, out = self.run_sign("status", "--model", "contoso-sales")
        self.assertEqual((code, self.run_sign("status", "--kind", "pbi", "--model", "contoso-sales")[1]), (0, out))
        self.assertIn(ORDERS, out)
        self.assertNotIn("metric:", out)
        for argv in (("--model", "nowhere"), ("--model", "nowhere", "--kind", "pbi"), ("--model", "contoso-sales", "--kind", "metric")):
            code, out = self.run_sign("status", *argv)
            self.assertEqual(code, 1)
            self.assertIn("known: ", out)

    def test_a_dry_run_asks_nothing(self):
        code, out = self.run_sign(*self.BATCH, "--dry-run")
        self.assertEqual(code, 0)
        self.assertNotIn("Type reviewed", out)
        self.nothing_written()

    def test_options_that_do_not_go_together(self):
        for argv, words in (((*self.BATCH, "--yes"), "don't go with --batch"),
                            ((*self.BATCH, "--confirm-best-guess"), "don't go with --batch"),
                            ((*self.BATCH, ORDERS), "takes filters, not item IDs"),
                            (("sign", ORDERS, "--kind", "measure", "--signer", "sam-sample"), "go with --batch"),
                            (("sign", "--signer", "sam-sample"), "name at least one item"),
                            (("sign", "--batch", "--kind", "review", "--signer", "sam-sample"), "invalid choice")):
            code, out = self.run_sign(*argv, answers=["reviewed", "3"])
            self.assertEqual(code, 2, out)
            self.assertIn(words, out)
        self.nothing_written()

    def test_a_dropped_item_is_reported(self):
        real = commit_batch

        def edited_first(batch, **answers):
            self.set_text(GOOD + " Returned orders are counted too.")
            return real(batch, **answers)

        with mock.patch.object(sign, "commit_batch", edited_first):
            code, out = self.run_sign(*self.BATCH, answers=["reviewed", "3"])
        self.assertEqual(code, 1)
        self.assertIn("Signed 2 items into", out)
        self.assertIn(f"dropped {ORDERS}: it changed since the summary was shown", out)


class Speed(BulkProject):
    def test_200_items_are_planned_and_signed_in_reasonable_time(self):
        table = next((self.project.root / "fixtures/powerbi_model/contoso").glob("*/definition/tables/Sales.tmdl"))
        text = table.read_text(encoding="utf-8")
        extra = "".join(f"\tcolumn Detail{i}\n\t\tdataType: string\n\t\tlineageTag: 0c0a0000-0000-4000-8000-0000009{i:05d}\n"
                        f"\t\tsummarizeBy: none\n\t\tsourceColumn: Detail{i}\n\n" for i in range(200))
        table.write_text(text.replace("\tcolumn OrderDate\n", extra + "\tcolumn OrderDate\n", 1), encoding="utf-8")
        self.bulk(max_items=1000)
        key = "pbi:contoso-sales:column:Sales:Detail"
        cited = {"best_guess": False, "evidence": [{"id": "ref:orders.md#3", "used_for": "what is counted"}]}
        self.draft({f"{key}{i}": dict(cited) for i in range(200)})
        started = time.monotonic()
        batch = self.batch()
        result = self.write(batch)
        took = time.monotonic() - started
        self.assertEqual(len(result.written), 203, result.dropped[:3])
        self.assertLess(took, 120, f"planning and signing 203 items took {took:.0f}s")


@needs_dbt_state
class Dbt(TempProject):
    """dbt items in a batch, with the demo's own definitions in a throwaway project."""

    MODEL = "fct_independent_expenditures"

    def setUp(self):
        super().setUp()
        settings_edit.set_value(self.project.settings, "signing.bulk.roles", ["Business Owner"])
        settings_edit.set_value(self.project.settings, "signing.bulk.enabled", True)
        settings_edit.set_value(self.project.settings, "signing.bulk.max_items", 200)

    def batch(self, *filters, include=()):
        return plan_batch(self.project, SIGNER, BatchFilters(*filters), include, identity=IDENTITY)

    def write(self, batch):
        return commit_batch(batch, reviewed=True, count=len(batch.plan.checks))

    def test_a_model_brings_its_parts_and_is_signed(self):
        batch = self.batch(self.MODEL, "model")
        self.assertTrue(batch.ok, batch.plan.problems + [f"{o.item}: {o.reason}" for o in batch.left_out])
        parts = [c for c in batch.plan.checks if c.added_with]
        self.assertTrue(parts and all(c.added_with == f"model:{self.MODEL}" for c in parts))
        self.assertEqual(len(self.write(batch).written), len(parts) + 1)
        self.assertEqual((ledger.verify_chain(self.store), ledger.verify_entries(self.store)), ([], []))

    def test_reviews_are_never_picked_and_the_model_says_it_waits_for_them(self):
        batch = self.batch(self.MODEL)
        self.assertFalse([c for c in batch.plan.checks if c.item.kind == "review"])
        self.assertTrue([n for n in batch.plan.notes if n.startswith("review:") and "sign it on its own" in n])

    def test_metrics_and_dimensions_by_kind(self):
        for kind in ("metric", "dimension", "entity"):
            self.assertEqual({c.item.kind for c in self.batch(None, kind).plan.checks}, {kind})

    def test_a_revoked_part_keeps_its_model_out(self):
        part = f"dimension:{self.MODEL}.support_oppose"
        commit(plan_sign(self.project, [part], SIGNER, identity=IDENTITY))
        revoke(self.project, part, SIGNER, "wrong", identity=IDENTITY)
        batch = self.batch(self.MODEL, "model")
        self.assertEqual(batch.plan.checks, [])
        self.assertIn("can't be signed", next(o.reason for o in batch.left_out if o.item == f"model:{self.MODEL}"))

    def test_a_changed_part_drops_its_model_and_what_came_with_it(self):
        batch = self.batch(self.MODEL, "model")
        part = next(c.item.id for c in batch.plan.checks if c.added_with)
        real = signing._pick

        def changed(*args):
            now = real(*args)
            del now.checks[part]
            return now

        with mock.patch.object(signing, "_pick", changed):
            result = self.write(batch)
        self.assertEqual((result.written, len(result.dropped)), ([], len(batch.plan.checks)))

    def test_without_build_results_nothing_is_signed(self):
        self.project.run_results.unlink()
        batch = self.batch(self.MODEL)
        self.assertEqual(batch.plan.checks, [])
        self.assertTrue(all("not checked" in o.reason or "can't be signed" in o.reason for o in batch.left_out), batch.left_out)

    def test_a_failing_test_is_never_signed_or_added_back(self):
        results = json.loads(self.project.run_results.read_text(encoding="utf-8"))
        for r in results["results"]:
            if r["unique_id"].startswith("test."):
                r["status"] = "fail"
        self.project.run_results.write_text(json.dumps(results), encoding="utf-8")
        metric = "metric:total_independent_expenditures"
        batch = self.batch(None, "metric", include=[metric])
        self.assertNotIn(metric, [c.item.id for c in batch.plan.checks])
        self.assertIn("can't be added back", "; ".join(batch.plan.problems))


del SigningProject, TempProject                        # base classes; their tests run in their own files


if __name__ == "__main__":
    unittest.main()
