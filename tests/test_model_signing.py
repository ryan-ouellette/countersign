"""Review and single sign-off of Power BI descriptions (Connectors C6, commit 3). Every test runs in a throwaway project, with
drafts from a stand-in model and a made-up signer. The real ledger is never opened for writing."""

from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import unittest
from unittest import mock

import yaml

from tests.fake_drafter import GOOD, StandIn, evidence_ids, gateway_for, use_contoso
from tests.support import HAS_MANIFEST, ROOT, ScanProject, TempProject

import draft_model as dm
import review_model
import sign
from countersign_core import ledger, model_drafting as md, pbi_items as pi, pbi_review, settings_edit, snapshots
from countersign_core.drafts import DraftError
from countersign_core.identity import GitIdentity
from countersign_core.ledger_store import ledger_store
from countersign_core.signing import commit, plan_sign, revoke

SAM = GitIdentity("Sam Sample", "sam.sample@example.com")
ALEX = GitIdentity("Alex Example", "alex.example@example.com")
PEOPLE = {"signers": {
    "sam-sample": {"name": SAM.name, "email": SAM.email, "role": "Business Owner"},
    "alex-example": {"name": ALEX.name, "email": ALEX.email, "role": "Product Owner"}}}

ORDERS = "pbi:contoso-sales:measure:Sales:Order Count"
MARGIN = "pbi:contoso-sales:measure:Sales:Margin %"
SEGMENT = "pbi:contoso-sales:column:Customers:Segment"
NOTES = "pbi:contoso-sales:measure:Sales:Notes Link"
PASSAGE = "Order counts follow the sales warehouse: one order is counted once, however many lines it has."


class SigningProject(ScanProject):
    """The made-up model set to public, drafted by a stand-in, and two made-up signers."""

    level = "public"

    def setUp(self):
        super().setUp()
        use_contoso(self.project, self.level)
        self.project.signers.write_text(yaml.safe_dump(PEOPLE), encoding="utf-8")
        reference = self.project.root / "reference"
        reference.mkdir()
        self.reference = reference / "orders.md"
        self.reference.write_text(f"# Orders\n\nSource: made up\nSensitivity: public\n\n{PASSAGE}\n", encoding="utf-8")

    # ---- helpers
    def draft(self, answers=None, **options):
        stand_in = StandIn(answers)
        runs, problem = md.load_run(self.project)
        self.assertIsNone(problem)
        with contextlib.redirect_stdout(io.StringIO()):
            dm.draft(self.project, gateway_for(self.project.root, stand_in), "claude", runs, sleep=lambda s: None,
                     clock=lambda: 0.0, **options)
        return stand_in

    def draft_cited(self, key=ORDERS, **fields):
        self.draft({key: {"best_guess": False, "evidence": [{"id": "ref:orders.md#3", "used_for": "what is counted"}],
                          **fields}})

    def plan(self, *keys, who=SAM, signer="sam-sample", **options):
        return plan_sign(self.project, list(keys), signer, identity=who, **options)

    def sign(self, *keys, **options):
        plan = self.plan(*keys, **options)
        self.assertTrue(plan.ok, self.why(plan))
        return commit(plan)

    def refused(self, *keys, **options):
        plan = self.plan(*keys, **options)
        self.assertFalse(plan.ok)
        before = self.entries()
        with self.assertRaises(ledger.LedgerError):
            commit(plan)
        self.assertEqual(self.entries(), before)
        return self.why(plan)

    @staticmethod
    def why(plan):
        return "; ".join(plan.problems + [x for c in plan.checks for x in (*c.problems, *c.not_checked)])

    def entries(self):
        return ledger.entries(ledger_store(self.project))

    def status(self, key=ORDERS):
        return pi.statuses(self.project, pi.load(self.project))[key]

    def draft_file(self, key=ORDERS):
        return md.draft_path(self.project, "contoso-sales", key)

    def change_draft(self, old, new, key=ORDERS):
        path = self.draft_file(key)
        text = path.read_bytes().decode("utf-8")
        self.assertIn(old, text)
        path.write_bytes(text.replace(old, new).encode("utf-8"))

    def set_text(self, text, key=ORDERS):
        """What a person does in an editor: replace description: and leave everything else alone."""
        path = self.draft_file(key)
        head, body = path.read_bytes().decode("utf-8").split("\ndescription:", 1)
        after = body[body.index("\ndrafted_text_sha256:"):]
        path.write_bytes(f"{head}\ndescription: {json.dumps(text)}{after}".encode("utf-8"))

    def change_model(self, old, new, table="Sales"):
        path = next((self.project.root / "fixtures/powerbi_model/contoso").glob(f"*/definition/tables/{table}.tmdl"))
        text = path.read_bytes().decode("utf-8")
        self.assertIn(old, text)
        path.write_bytes(text.replace(old, new, 1).encode("utf-8"))

    def describe(self, *lines, name="measure 'Order Count'", table="Sales"):
        """What a person does in Desktop: replace an item's description. No lines: take it out."""
        path = next((self.project.root / "fixtures/powerbi_model/contoso").glob(f"*/definition/tables/{table}.tmdl"))
        text = path.read_bytes().decode("utf-8")
        new, count = re.subn(rf"(?m)^(?:\t///[^\n]*\n)*\t{re.escape(name)}(?=[ \n])",
                             lambda m: "".join(f"\t/// {line}\n" for line in lines) + f"\t{name}", text)
        self.assertEqual(count, 1)
        path.write_bytes(new.encode("utf-8"))

    def snapshots(self):
        return sorted(self.project.signed_dir.glob("*.json")) if self.project.signed_dir.exists() else []


class SignedShape(SigningProject):
    def test_a_cited_draft_is_signed_with_one_entry_and_its_snapshot(self):
        self.draft_cited()
        entry, = self.sign(ORDERS)
        self.assertEqual((entry["item"], entry["kind"], entry["schema"], entry["section"], entry["signer"],
                          entry["signer_role"], entry["tests_passed"], "note" in entry),
                         (ORDERS, "pbi_measure", 3, "metadata", "sam-sample", "Business Owner", [], False))
        signed = snapshots.read_snapshot(self.project, entry["fingerprint"])
        self.assertEqual((signed["description"], signed["basis"], signed["edited_by_person"]), (GOOD, "cited", False))
        self.assertEqual(signed["evidence"], [{"id": "ref:orders.md#3", "excerpt_sha256": md._sha(PASSAGE)}])
        self.assertEqual(ledger.verify_chain(ledger_store(self.project))
                         + ledger.verify_entries(ledger_store(self.project)), [])

    def test_a_snapshot_holds_no_formula_and_no_power_query_text(self):
        self.draft()
        table = next(t.key for t in self.run_().targets if t.kind == "table")
        self.sign(ORDERS, MARGIN, table, confirm_best_guess=True)
        text = "".join(p.read_text(encoding="utf-8") for p in self.snapshots())
        for words in ("DISTINCTCOUNT", "DIVIDE", "Sales[", "Sql.Database", "File.Contents", "let\\n"):
            self.assertNotIn(words, text)
        self.assertEqual(len(self.snapshots()), 3)

    def run_(self):
        return md.load_run(self.project)[0][0]

    def test_several_items_are_one_entry_each_with_no_batch_fields(self):
        self.draft()
        written = self.sign(ORDERS, SEGMENT, ORDERS, confirm_best_guess=True)
        self.assertEqual([e["item"] for e in written], [ORDERS, SEGMENT])
        self.assertFalse(any(set(ledger.BATCH_FIELDS) & set(e) for e in written))

    def test_a_persons_edit_is_recorded(self):
        self.draft_cited()
        self.set_text("Number of distinct sales orders placed, counting each order once however many lines it has in the "
                      "warehouse.")
        entry, = self.sign(ORDERS)
        signed = snapshots.read_snapshot(self.project, entry["fingerprint"])
        self.assertTrue(signed["edited_by_person"])
        self.assertIn("counting each order once", signed["description"])


class BestGuess(SigningProject):
    def test_it_needs_its_own_confirmation(self):
        self.draft()
        self.assertIn("--confirm-best-guess", self.refused(ORDERS))
        entry, = self.sign(ORDERS, confirm_best_guess=True)
        self.assertEqual(entry["note"], pi.BEST_GUESS_NOTE)

    def test_yes_is_not_that_confirmation(self):
        self.draft()
        out = io.StringIO()
        args = mock.Mock(items=[ORDERS], signer="sam-sample", role=None, dry_run=False, yes=True, confirm_best_guess=False,
                         from_model=False)
        with mock.patch.object(sign, "Project", lambda: self.project), contextlib.redirect_stdout(out), \
                mock.patch("countersign_core.identity.GitSigners.current", return_value=SAM):
            code = sign.cmd_sign(args)
        self.assertEqual((code, self.entries()), (1, []))
        self.assertIn("BEST GUESS", out.getvalue())
        self.assertIn(GOOD, out.getvalue())

    def test_calling_it_cited_in_the_file_does_not_help(self):
        self.draft()
        self.change_draft("basis: best_guess", "basis: cited")
        self.assertIn("never both or neither", self.refused(ORDERS, confirm_best_guess=True))
        self.change_draft("evidence: []", "evidence:\n- {id: 'ref:orders.md#3', used_for: x, excerpt: '" + PASSAGE + "'}")
        self.assertIn("isn't what the draft log records", self.refused(ORDERS))

    def test_best_guesses_switched_off(self):
        self.draft()
        rubric = self.project.rubric
        rubric.write_text(rubric.read_text(encoding="utf-8").replace("best_guess_instead: true",
                                                                     "best_guess_instead: false"), encoding="utf-8")
        self.assertIn("best guesses are off", self.refused(ORDERS, confirm_best_guess=True))


class Refusals(SigningProject):
    def test_no_draft(self):
        self.assertIn("draft it first", self.refused(ORDERS))

    def test_an_item_that_does_not_exist(self):
        self.assertIn("isn't in the model any more", self.refused("pbi:contoso-sales:measure:Sales:Nothing"))
        self.assertIn("no configured Power BI model", self.refused("pbi:other:measure:Sales:Nothing"))

    def test_a_stale_draft(self):
        self.draft_cited()
        self.change_model("measure 'Order Count' = ", "measure 'Order Count' = 0 + ")
        self.assertIn("the item changed since it was drafted", self.refused(ORDERS))

    def test_a_failing_draft_whatever_the_file_says(self):
        self.draft_cited(description="Too short")
        self.change_draft("check: fail", "check: pass")
        self.refused(ORDERS)

    def test_a_figure_added_by_hand(self):
        self.draft_cited()
        self.set_text(GOOD + " About 4,200 orders a year.")
        self.assertIn("states a figure (4200)", self.refused(ORDERS))

    def test_an_edited_excerpt(self):
        self.draft_cited()
        self.change_draft("however many lines it has", "whatever it holds")
        self.assertIn("changed since it was drafted", self.refused(ORDERS))

    def test_a_source_that_changed_or_went_away(self):
        self.draft_cited()
        self.reference.write_text(self.reference.read_text(encoding="utf-8").replace("once", "twice"), encoding="utf-8")
        self.assertIn("ref:orders.md#3 changed since it was drafted", self.refused(ORDERS))
        self.reference.unlink()
        self.assertIn("ref:orders.md#3 changed since it was drafted", self.refused(ORDERS))

    def test_a_draft_the_log_does_not_know(self):
        self.draft_cited()
        self.project.draft_log.unlink()
        plan = self.plan(ORDERS)
        self.assertIn("the draft log has no line for this draft", self.why(plan))
        self.assertFalse(plan.ok)

    def test_a_person_typed_into_the_draft(self):
        self.draft_cited()
        self.set_text(GOOD + " Ask jordan.sample@contoso.example.")
        self.assertIn("a person inside", self.refused(ORDERS))

    def test_an_item_with_a_person_in_its_formula(self):
        why = self.refused(NOTES)
        self.assertIn(pi.PERSON_INSIDE, why)
        self.assertNotIn("Notes Link", why)

    def test_only_the_owner_can_sign_when_one_is_set(self):
        self.draft_cited()
        entry = {"folder": settings_folder(self.project), "sensitivity": "public", "lowered_because": "Made-up data only",
                 "owner": "alex-example"}
        settings_edit.set_value(self.project.settings, "model_source.folders", [entry])
        self.assertIn("the owner is alex-example", self.refused(ORDERS))
        self.sign(ORDERS, who=ALEX, signer="alex-example")
        with self.assertRaises(ledger.LedgerError):
            revoke(self.project, ORDERS, "sam-sample", "why", identity=SAM)

    def test_someone_who_is_not_the_signer(self):
        self.draft_cited()
        self.refused(ORDERS, who=ALEX)
        self.refused(ORDERS, who=GitIdentity("Nobody", "nobody@example.com"), signer="nobody")

    def test_a_draft_edited_between_the_prompt_and_the_write(self):
        self.draft_cited()
        plan = self.plan(ORDERS)
        self.assertTrue(plan.ok, self.why(plan))
        self.set_text(GOOD + " Returned orders are counted too.")
        with self.assertRaises(ledger.LedgerConflict):
            commit(plan)
        self.assertEqual((self.entries(), self.snapshots()), ([], []))

    def test_one_bad_item_stops_the_whole_command(self):
        self.draft_cited()
        self.refused(ORDERS, "pbi:contoso-sales:measure:Sales:Nothing")
        self.assertEqual(self.entries(), [])


def settings_folder(project):
    from countersign_core.settings import load_setting, model_entry
    return model_entry(load_setting(project, "model_source")["folders"][0])["folder"]


class NotPublic(SigningProject):
    level = "internal"

    def test_nothing_of_it_can_be_signed(self):
        self.draft_cited()
        self.assertIn("the model's level is internal", self.refused(ORDERS))
        self.assertEqual(self.snapshots(), [])

    def test_a_rejection_logs_only_a_hash_of_the_reason(self):
        self.draft_cited()
        moved = pbi_review.reject_powerbi_draft(self.project, ORDERS, "Counts lines, not orders", identity=SAM)
        line = json.loads(self.project.draft_log.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((line["event"], line["model_level"], "reason" in line), ("rejected", "internal", False))
        self.assertIn("reason_sha256", line)
        self.assertIn("Counts lines, not orders", (self.project.root / moved).read_text(encoding="utf-8"))


class EvidenceNotPublic(SigningProject):
    """A public model whose draft rests on a document that isn't public: its text must not reach git. Such a document isn't
    sent for a public model any more, so these tests switch that rule off to prove the ones behind it hold on their own."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(md, "public_only", lambda ctx: False)
        patcher.start()
        self.addCleanup(patcher.stop)

    SECRET = "Number of distinct sales orders, leaving out the ones the pricing desk voided."

    def relabel(self, level):
        text = self.reference.read_text(encoding="utf-8")
        line = next(x for x in text.splitlines() if x.startswith("Sensitivity:"))
        self.reference.write_text(text.replace(line, f"Sensitivity: {level}" if level else "Note: no level"),
                                  encoding="utf-8")

    def log(self):
        return [json.loads(x) for x in self.project.draft_log.read_text(encoding="utf-8").splitlines()]

    def drafted(self, key=ORDERS):
        return next(e for e in self.log() if e["event"] == "drafted" and e["item"] == key)

    def test_it_is_refused_with_the_reason_and_nothing_is_written(self):
        self.relabel("internal")
        self.draft_cited()
        why = self.refused(ORDERS)
        self.assertIn("cites evidence that isn't public (ref:orders.md#3, internal)", why)
        self.assertEqual((self.entries(), self.snapshots()), ([], []))

    def test_the_log_keeps_only_hashes(self):
        self.relabel("internal")
        self.draft_cited(description=self.SECRET, conflicts=["The pricing desk disagrees."])
        line = self.drafted()
        self.assertEqual((line["model_level"], line["evidence_not_public"], line["conflicts"]),
                         ("public", ["ref:orders.md#3"], 1))
        self.assertEqual(line["description_sha256"], md._sha(self.SECRET))
        self.assertNotIn("description", line)
        self.assertNotIn("pricing desk", self.project.draft_log.read_text(encoding="utf-8"))

    def test_a_badly_written_citation_of_it_is_hashed_too(self):
        self.relabel("internal")
        for evidence in ([{"id": "ref:orders.md#3"}], ["ref:orders.md#3"]):
            self.draft({ORDERS: {"best_guess": False, "description": self.SECRET, "evidence": evidence}}, redraft=True)
        self.assertNotIn("pricing desk", self.project.draft_log.read_text(encoding="utf-8"))

    def test_public_evidence_still_keeps_its_text(self):
        self.draft_cited()
        self.assertEqual((self.drafted()["description"], self.drafted()["evidence_not_public"]), (GOOD, []))

    def test_a_source_made_internal_after_drafting_blocks_signing(self):
        self.draft_cited()
        self.relabel("internal")
        self.assertIn("ref:orders.md#3, internal", self.refused(ORDERS))

    def test_a_source_made_public_after_drafting_needs_a_new_draft(self):
        self.relabel("internal")
        self.draft_cited()
        self.relabel("public")
        self.assertIn("ref:orders.md#3, when it was drafted", self.refused(ORDERS))

    def test_a_source_with_no_level_is_not_public(self):
        self.draft_cited()
        self.relabel(None)
        runs = pi.load(self.project).runs
        self.assertIsNone(md.source_level(runs[0].context, "ref:orders.md#3"))
        self.assertIn("ref:orders.md#", self.refused(ORDERS))

    def test_review_says_why_and_gives_no_sign_command(self):
        self.relabel("internal")
        self.draft_cited()
        r = pbi_review.review(self.project, ORDERS)
        self.assertTrue(r.check.ok, r.check.problems)
        self.assertIn("isn't public", r.cant_sign)

    def test_a_rejection_reason_is_hashed(self):
        self.relabel("internal")
        self.draft_cited()
        pbi_review.reject_powerbi_draft(self.project, ORDERS, "Repeats the pricing desk rule", identity=SAM)
        self.assertIn("reason_sha256", self.log()[-1])
        self.assertNotIn("pricing desk", self.project.draft_log.read_text(encoding="utf-8"))


class ModelMadePublicLater(SigningProject):
    """Drafted from internal evidence while the model was internal, then the model was made public."""

    level = "internal"

    def test_the_old_draft_still_cannot_be_signed(self):
        self.reference.write_text(self.reference.read_text(encoding="utf-8").replace("public", "internal"), encoding="utf-8")
        self.draft_cited()
        use_contoso(self.project, "public")
        self.assertIn("cites evidence that isn't public", self.refused(ORDERS))


class Statuses(SigningProject):
    def setUp(self):
        super().setUp()
        self.draft_cited()

    def test_unsigned_then_signed_but_not_in_the_model(self):
        self.assertEqual(self.status().status, ledger.UNSIGNED)
        self.sign(ORDERS)
        status = self.status()
        self.assertEqual((status.status, status.counts_as_signed), (pi.NOT_IN_MODEL, False))

    def test_the_signed_text_in_the_file_makes_it_signed(self):
        self.sign(ORDERS)
        self.change_model("\tmeasure 'Order Count'", f"\t/// {GOOD}\n\tmeasure 'Order Count'")
        status = self.status()
        self.assertEqual((status.status, status.counts_as_signed), (ledger.SIGNED, True))
        self.assertIn("already signed", self.plan(ORDERS).skipped[0])

    def test_another_text_in_the_file_is_changed_in_the_model(self):
        self.sign(ORDERS)
        self.describe("Something else entirely.")
        status = self.status()
        self.assertEqual((status.status, status.counts_as_signed), (pi.CHANGED_IN_MODEL, False))
        report = pi.report(self.project)
        self.assertEqual([s.key for s in report.edited], [ORDERS])
        self.assertIn("1 description changed in the model since signing", report.lines[0])

    def test_one_changed_letter_or_mark_is_another_text(self):
        self.sign(ORDERS)
        for text in (GOOD.lower(), GOOD.rstrip(".")):
            self.describe(text)
            self.assertEqual(self.status().status, pi.CHANGED_IN_MODEL)

    def test_a_rewrapped_text_is_still_signed_and_says_so(self):
        self.sign(ORDERS)
        first, rest = GOOD.split(" ", 1)
        self.describe(first, rest)
        status = self.status()
        self.assertEqual((status.status, status.counts_as_signed), (ledger.SIGNED, True))
        self.assertIn("same words, different line breaks", status.reason)
        self.describe(GOOD)
        self.assertEqual(self.status().reason, "")

    def test_a_description_taken_out_again_is_not_in_the_model(self):
        self.sign(ORDERS)
        self.describe(GOOD)
        self.describe()
        self.assertEqual(self.status().status, pi.NOT_IN_MODEL)

    def test_a_changed_item_voids_the_signature_and_the_reason_says_what(self):
        self.sign(ORDERS)
        self.change_model("measure 'Order Count' = ", "measure 'Order Count' = 0 + ")
        status = self.status()
        self.assertEqual((status.status, status.reason), (ledger.EDITED, "the item changed since it was signed (formula)"))
        self.describe("Something else entirely.")
        status = self.status()
        self.assertEqual(status.status, ledger.EDITED)
        self.assertIn("(formula); its description in the model changed too", status.reason)

    def test_status_needs_no_draft(self):
        self.sign(ORDERS)
        shutil.rmtree(md.drafts_root(self.project))
        self.assertEqual(self.status().status, pi.NOT_IN_MODEL)
        self.assertIn("already signed", self.plan(ORDERS).skipped[0])

    def test_an_older_rubric(self):
        self.sign(ORDERS)
        self.change_model("\tmeasure 'Order Count'", f"\t/// {GOOD}\n\tmeasure 'Order Count'")
        rubric = self.project.rubric
        rubric.write_text(rubric.read_text(encoding="utf-8").replace("version: 1", "version: 2", 1), encoding="utf-8")
        self.assertEqual(self.status().status, ledger.OLDER_RUBRIC)

    def test_revoke_then_sign_again(self):
        self.sign(ORDERS)
        revoke(self.project, ORDERS, "sam-sample", "wrong unit", identity=SAM)
        self.assertEqual(self.status().status, ledger.REVOKED)
        with self.assertRaises(ledger.LedgerError):
            revoke(self.project, ORDERS, "sam-sample", "again", identity=SAM)
        self.sign(ORDERS)
        self.assertEqual(self.status().status, pi.NOT_IN_MODEL)

    def test_a_renamed_item_is_reported_and_can_still_be_revoked(self):
        self.sign(ORDERS)
        self.change_model("measure 'Order Count'", "measure 'Orders Placed'")
        report = pi.report(self.project)
        self.assertEqual([s.key for s in report.missing], [ORDERS])
        self.assertIn("isn't in the model any more", report.missing[0].reason)
        revoke(self.project, ORDERS, "sam-sample", "renamed", identity=SAM)
        self.assertEqual(pi.report(self.project).missing, [])

    def test_a_damaged_or_missing_snapshot_is_not_checked(self):
        self.sign(ORDERS)
        path, = self.snapshots()
        path.write_bytes(path.read_bytes() + b" ")
        self.assertEqual(self.status().status, pi.NOT_CHECKED)
        path.unlink()
        self.assertEqual(self.status().status, pi.NOT_CHECKED)

    def test_no_models_configured_is_not_checked(self):
        self.sign(ORDERS)
        settings_edit.set_value(self.project.settings, "adapters.model_source", "none")
        self.assertEqual(self.status().status, pi.NOT_CHECKED)
        self.assertIn("Not checked: adapters.model_source is none", pi.report(self.project).lines[0])

    def test_a_newer_draft_replaces_the_signed_text(self):
        self.sign(ORDERS)
        newer = "Number of distinct sales orders, counting an order once however many lines it has, returned orders included."
        self.set_text(newer)
        plan = self.plan(ORDERS)
        self.assertEqual(plan.checks[0].status_before, pi.NOT_IN_MODEL)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sign.show_plan(plan, "Sign")
        self.assertIn(f"replaces the signed text: {GOOD}", out.getvalue())
        commit(plan)
        self.assertEqual(self.status().definition["description"], newer)


class ReferencedMeasures(SigningProject):
    def test_a_change_to_a_base_measure_voids_what_rests_on_it(self):
        self.change_model("measure 'Order Count' = ", "measure 'Order Count' = [Net Revenue] * 0 + ")
        self.draft_cited()
        self.sign(ORDERS)
        self.assertEqual(self.status().status, pi.NOT_IN_MODEL)
        self.change_model("measure 'Net Revenue' = ", "measure 'Net Revenue' = 2 * ")
        self.assertEqual(self.status().status, ledger.EDITED)

    def test_references_are_followed_and_a_loop_ends(self):
        self.change_model("measure _Rows = ", "measure _Rows = [Order Count] + ")
        self.change_model("measure 'Net Revenue' = ", "measure 'Net Revenue' = [_rows] + ")
        self.change_model("measure 'Order Count' = ", "measure 'Order Count' = [Net Revenue] + ")
        model = self.model()
        order = next(m for m in model.measures if m.name == "Order Count")
        self.assertEqual({k.split(":")[-1] for k in pi.referenced_measures(model, order.expression)},
                         {"Net Revenue", "_Rows", "Order Count"})

    def test_a_name_in_a_comment_or_text_is_no_reference(self):
        model = self.model()
        self.assertEqual(pi.referenced_measures(model, '1 // [Net Revenue]\n & "[Order Count]"'), {})
        self.assertEqual(pi.referenced_measures(model, None), {})

    def model(self):
        return md.load_models(self.project, drafting=False)[0][0].context.model


class ChangedEvidence(SigningProject):
    def setUp(self):
        super().setUp()
        self.draft_cited()
        self.sign(ORDERS)

    def line(self):
        return pi.report(self.project).models[0].evidence_line()

    def test_unchanged_evidence_counts_none(self):
        self.assertIn("0 of 1 signed items cite evidence that changed", self.line())

    def test_a_changed_source_is_counted_and_the_signature_stands(self):
        self.reference.write_text(self.reference.read_text(encoding="utf-8").replace("once", "twice"), encoding="utf-8")
        self.assertIn("1 of 1 signed items cite evidence that changed", self.line())
        self.assertIn("the signatures stay valid", self.line())
        self.assertEqual(self.status().status, pi.NOT_IN_MODEL)

    def test_the_status_screen_shows_the_count(self):
        from countersign_core import status
        self.reference.unlink()
        lines, evidence = status._pbi_signing(self.project)
        self.assertIn("1 signed, not yet in the model", lines[0])
        self.assertIn("1 of 1 signed items cite evidence that changed", evidence[0])

    def test_nothing_signed_shows_no_line(self):
        revoke(self.project, ORDERS, "sam-sample", "start again", identity=SAM)
        self.assertIsNone(self.line())


class Review(SigningProject):
    def show(self, *argv):
        out = io.StringIO()
        with mock.patch.object(review_model, "Project", lambda: self.project), \
                mock.patch("sys.argv", ["review_model.py", *argv]), contextlib.redirect_stdout(out), \
                self.assertRaises(SystemExit) as e:
            review_model.main()
        return e.exception.code, out.getvalue()

    def test_review_shows_the_draft_beside_its_evidence_and_changes_nothing(self):
        self.draft_cited(conflicts=["The note says lines, the name says orders."])
        before = self.draft_file().read_bytes()
        code, out = self.show("review", ORDERS)
        self.assertEqual(code, 0)
        for words in (GOOD, PASSAGE, "supports: what is counted", "Status: unsigned", "business metric", "CONFLICT",
                      "Check: PASS", f'sign "{ORDERS}" --signer <your signer ID>'):
            self.assertIn(words, out)
        self.assertNotIn("DISTINCTCOUNT", out)
        self.assertEqual(self.draft_file().read_bytes(), before)

    def test_review_of_a_best_guess_names_the_extra_flag(self):
        self.draft()
        _, out = self.show("review", ORDERS)
        self.assertIn("BEST GUESS", out)
        self.assertIn("--confirm-best-guess", out)

    def test_the_first_200_characters_are_marked(self):
        self.assertEqual(review_model.marked("a" * 201), "a" * 200 + " [200] a")
        self.assertEqual(review_model.marked("a" * 200), "a" * 200)

    def test_review_without_a_draft_or_with_a_person_inside(self):
        self.assertIn("draft it first", self.show("review", ORDERS)[0])
        code, out = self.show("review", NOTES)
        self.assertIn("a person is inside", code)
        self.assertNotIn("jordan", str(code) + out)

    def test_check_after_an_edit_updates_the_header_and_keeps_the_text(self):
        self.draft_cited()
        self.set_text("Too short")
        code, out = self.show("check", ORDERS)
        self.assertEqual(code, 1)
        text = self.draft_file().read_text(encoding="utf-8")
        self.assertIn("# Check result: FAIL", text)
        self.assertIn("\ncheck: fail\n", text)
        self.assertIn('\ndescription: "Too short"\n', text)
        self.set_text(GOOD)
        self.assertEqual(self.show("check", ORDERS)[0], 0)
        self.assertIn("# Check result: PASS", self.draft_file().read_text(encoding="utf-8"))
        self.sign(ORDERS)

    def test_reject_moves_the_draft_and_the_next_run_drafts_it_again(self):
        self.draft_cited()
        moved = pbi_review.reject_powerbi_draft(self.project, ORDERS, "Counts lines, not orders", identity=SAM)
        self.assertFalse(self.draft_file().exists())
        self.assertIn("/rejected/", moved)
        line = json.loads(self.project.draft_log.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((line["event"], line["item"], line["rejected_by"], line["signer_role"], line["reason"]),
                         ("rejected", ORDERS, "sam-sample", "Business Owner", "Counts lines, not orders"))
        self.assertEqual(self.draft().asked, [[ORDERS]])

    def test_reject_is_refused_without_a_reason_or_a_listed_person(self):
        self.draft_cited()
        for reason, who in (("  ", SAM), ("why", GitIdentity("Nobody", "nobody@example.com")),
                            ("Ask jordan.sample@contoso.example", SAM)):
            with self.assertRaises(DraftError):
                pbi_review.reject_powerbi_draft(self.project, ORDERS, reason, identity=who)
        self.assertTrue(self.draft_file().exists())
        self.assertNotIn("jordan", self.project.draft_log.read_text(encoding="utf-8"))


class Passages(SigningProject):
    def test_titles_and_source_notes_are_no_evidence_and_the_numbering_stays(self):
        self.assertEqual([p["id"] for p in md.reference_passages(self.project)], ["ref:orders.md#3"])

    def test_the_fec_passage_about_amendments_is_offered(self):
        ids = {p["id"] for p in md.reference_passages(Project_at_root())}
        self.assertIn("ref:fec_independent_expenditures.md#5", ids)
        self.assertFalse({"ref:fec_independent_expenditures.md#1", "ref:fec_independent_expenditures.md#2"} & ids)


def Project_at_root():
    from countersign_core.project import Project
    return Project(ROOT)


@unittest.skipUnless(HAS_MANIFEST, "needs the dbt manifest (dbt parse)")
class Fec(TempProject):
    """The FEC demo model in a throwaway project: evidence from dbt, and dbt items next to Power BI items."""

    PARTY = "pbi:fec:column:Candidates:party"

    def setUp(self):
        super().setUp()
        shutil.copytree(ROOT / "powerbi" / "FEC.SemanticModel", self.project.root / "powerbi" / "FEC.SemanticModel",
                        ignore=shutil.ignore_patterns(".pbi"))
        shutil.copytree(ROOT / "reference", self.project.root / "reference")
        self.project.signers.write_text(yaml.safe_dump(PEOPLE), encoding="utf-8")
        settings_edit.set_value(self.project.settings, "model_source.folders",
                                [{"folder": "powerbi/FEC.SemanticModel", "sensitivity": "public"}])
        runs, _ = md.load_run(self.project, table="Candidates")
        self.stand_in = StandIn()
        with contextlib.redirect_stdout(io.StringIO()):
            dm.draft(self.project, gateway_for(self.project.root, self.stand_in), "claude", runs, sleep=lambda s: None)

    def plan(self, *keys):
        return plan_sign(self.project, list(keys), "sam-sample", identity=SAM)

    def test_a_draft_that_cites_dbt_is_signed(self):
        plan = self.plan(self.PARTY)
        self.assertTrue(plan.ok, SigningProject.why(plan))
        commit(plan)
        self.assertEqual(pi.statuses(self.project, pi.load(self.project))[self.PARTY].status, pi.NOT_IN_MODEL)

    def test_review_says_whether_the_dbt_source_is_signed(self):
        r = pbi_review.review(self.project, self.PARTY)
        self.assertEqual([(s.id, s.signed) for s in r.sources], [("dbt:dim_candidates.party", "unsigned in Countersign")])

    def test_without_a_manifest_a_dbt_citation_is_not_checked(self):
        commit(self.plan(self.PARTY))
        (self.project.manifest).unlink()
        plan = self.plan("pbi:fec:column:Candidates:office")
        self.assertFalse(plan.ok)
        self.assertIn("couldn't be checked", SigningProject.why(plan))
        self.assertIn("1 couldn't be checked", pi.report(self.project).models[0].evidence_line())

    def test_a_dbt_item_and_a_power_bi_item_in_one_command_are_both_checked(self):
        plan = self.plan(self.PARTY, "dimension:dim_candidates.party")
        self.assertEqual({c.item.kind for c in plan.checks}, {"pbi_column", "dimension"})

    def test_every_evidence_id_offered_can_be_looked_up_again(self):
        ctx = pi.load(self.project).runs[0].context
        for eid in evidence_ids(self.stand_in.prompts[0]):
            text, why = md.source_now(ctx, eid)
            self.assertIsNone(why)
            self.assertIn(f"{text}", self.stand_in.prompts[0], eid)


class RealLedger(unittest.TestCase):
    def test_every_entry_still_verifies(self):
        store = ledger_store(Project_at_root())
        self.assertEqual(ledger.verify_chain(store) + ledger.verify_entries(store), [])

    def test_dbt_items_never_include_power_bi_ones(self):
        from countersign_core.items import load_items
        self.assertFalse([i for i in load_items(Project_at_root()) if pi.is_pbi(i)])


if __name__ == "__main__":
    unittest.main()
