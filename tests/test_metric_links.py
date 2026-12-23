"""Signed metric links (R-056) and the business or supporting choice (R-057), Connectors C8c, commit 1: what is signed, single
and batch sign-off, every refusal, the statuses and the catalog checks. Every test signs in a throwaway project with a
made-up signer and the made-up catalog; the real ledger is only read."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import unittest
from unittest import mock

from tests.support import MODEL_FIXTURE_REL, copy_fec_model
from tests.test_bulk_signoff import BulkProject
from tests.test_model_signing import ALEX, MARGIN, NOTES, ORDERS, SAM, SigningProject

import scan_catalog
import sign
from countersign_core import catalog, catalog_rules as R, dbt_state, ledger, metric_link as ml, model_rules, pbi_items as pi
from countersign_core import pbi_links as L, rules, settings_edit, signing, snapshots
from countersign_core.fingerprint import fingerprint
from countersign_core.ledger_store import ledger_store
from countersign_core.project import Project
from countersign_core.settings import SettingsError, load_settings
from countersign_core.signing import BatchFilters, commit, plan_batch, plan_link, revoke

REVENUE = "pbi:contoso-sales:measure:Sales:Net Revenue"
ROWS = "pbi:contoso-sales:measure:Sales:_Rows"
TAG = "0c0a0000-0000-4000-8000-00000000010"
A = "3f2b6c1e-0000-4000-8000-0000000000a"
LINK = "pbilink:contoso-sales:" + TAG
KEY = "adce0b99"
LINKS = BatchFilters("contoso-sales", "link")


class LinkProject(BulkProject):
    """The made-up model, public and owned by Sam, and a fresh read of the made-up catalog. No drafts."""

    def setUp(self):
        SigningProject.setUp(self)
        self.own("sam-sample")
        self.bulk(roles=["Business Owner"], enabled=True)
        self.read()

    def set(self, key, value):
        settings_edit.set_value(self.project.settings, key, value)

    def cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = scan_catalog.main(list(argv), project=self.project)
        return code, out.getvalue()

    def read(self):
        code, out = self.cli("--read")
        self.assertEqual(code, 0, out)

    def edit_read(self, change):
        """Change the newest saved read, as a later read of a changed catalog would."""
        path = max((self.project.root / "scans" / "catalog").glob("*.json"))
        saved = json.loads(path.read_text(encoding="utf-8"))
        change(saved)
        path.write_text(json.dumps(saved), encoding="utf-8")

    def metric(self, number, **fields):
        def change(saved):
            next(m for m in saved["read"]["metrics"] if m["uid"] == A + str(number)).update(fields)
        self.edit_read(change)

    @property
    def sales(self):
        return self.project.root / MODEL_FIXTURE_REL / "definition" / "tables" / "Sales.tmdl"

    def edit_model(self, old, new, count=1):
        text = self.sales.read_text(encoding="utf-8")
        self.assertEqual(text.count(old), count, old)
        self.sales.write_bytes(text.replace(old, new).encode("utf-8"))

    def annotate(self, number, value):
        """Give measure number's lineageTag this annotation, as the writer will (C8c, commit 2); None takes it out."""
        lines = [x for x in self.sales.read_text(encoding="utf-8").splitlines()]
        at = next(i for i, x in enumerate(lines) if x.strip() == f"lineageTag: {TAG}{number}")
        end = next((i for i in range(at + 1, len(lines)) if lines[i].startswith("\t") and not lines[i].startswith("\t\t")), len(lines))
        kept = [x for x in lines[at + 1:end] if "Countersign_MetricLink" not in x]
        new = [] if value is None else ["\t\tannotation Countersign_MetricLink = " + json.dumps(value, separators=(",", ":"))]
        self.sales.write_bytes(("\n".join(lines[:at + 1] + new + kept + lines[end:]) + "\n").encode("utf-8"))

    def annotate_signed(self, number, entry, metric=None):
        value = {"v": 1, "classification": ml.SUPPORTING} if metric is None else {"v": 1, "catalog": KEY, "metric": metric, "id": None}
        self.annotate(number, {**value, "signed": ml.short(entry["fingerprint"])})

    def link(self, measure, metric=None, who=SAM, signer="sam-sample", supporting=False):
        return plan_link(self.project, L.Wish(measure, metric, supporting), signer, identity=who)

    def sign_link(self, measure, metric=None, supporting=False):
        plan = self.link(measure, metric, supporting=supporting)
        self.assertTrue(plan.ok, plan.problems)
        return commit(plan)[0]

    def refused(self, *args, **kw):
        plan = self.link(*args, **kw)
        self.assertFalse(plan.ok)
        with self.assertRaises(ledger.LedgerError):
            commit(plan)
        self.nothing_written()
        return "; ".join(plan.problems + [p for c in plan.checks for p in c.problems])

    def status(self, number):
        models = pi.load(self.project)
        return next(s for s in L.statuses(self.project, models, L.load_catalog(self.project)) if s.item == LINK + str(number))

    def checks(self):
        return R.run(self.project, links=L.facts(self.project))

    def finding(self, rule, subject):
        return next(f for f in self.checks().findings if f.rule_id == rule and f.subject == subject)


class Shape(unittest.TestCase):
    def test_what_a_signature_covers(self):
        self.assertEqual(ml.definition("m", "t", catalog="k", metric="u"),
                         {"kind": "pbi_link", "item": "pbilink:m:t", "model": "m", "lineage_tag": "t", "catalog": "k",
                          "metric": "u", "classification": "business_metric"})
        self.assertEqual(ml.definition("m", "t"),
                         {"kind": "pbi_link", "item": "pbilink:m:t", "model": "m", "lineage_tag": "t",
                          "classification": "supporting_measure"})
        for half in ({"catalog": "k"}, {"metric": "u"}):
            with self.assertRaises(ValueError):
                ml.definition("m", "t", **half)

    def test_each_part_of_it_moves_the_fingerprint(self):
        found = {fingerprint(ml.definition(*args, **kw)) for args, kw in (
            (("m", "t"), {"catalog": "k", "metric": "u"}), (("n", "t"), {"catalog": "k", "metric": "u"}),
            (("m", "s"), {"catalog": "k", "metric": "u"}), (("m", "t"), {"catalog": "j", "metric": "u"}),
            (("m", "t"), {"catalog": "k", "metric": "v"}), (("m", "t"), {}))}
        self.assertEqual(len(found), 6)

    def test_the_catalogs_key_comes_from_its_name_when_it_has_one(self):
        self.assertEqual(catalog.catalog_key_for("demo", "fixture", "x"), KEY)
        self.assertEqual(catalog.catalog_key_for("demo", "openmetadata", "http://localhost:8585"), KEY)
        self.assertEqual(catalog.catalog_key_for(None, "fixture", "x"), catalog.catalog_key_of("fixture", "x"))

    def test_every_entry_in_the_real_ledger_still_verifies(self):
        store = ledger_store(Project())
        self.assertEqual(ledger.verify_chain(store) + ledger.verify_entries(store), [])
        self.assertGreaterEqual(len(ledger.entries(store)), 100)


class SignOne(LinkProject):
    def test_a_link_is_signed_by_stable_id_with_its_snapshot(self):
        entry = self.sign_link(REVENUE, "met-0101")
        self.assertEqual((entry["item"], entry["kind"], entry["signer"], entry["schema"]), (LINK + "1", "pbi_link", "sam-sample", 3))
        self.assertNotIn("note", entry)
        self.assertEqual(snapshots.read_snapshot(self.project, entry["fingerprint"]),
                         ml.definition("contoso-sales", TAG + "1", catalog=KEY, metric=A + "1"))
        self.intact()
        self.assertIn("already signed", self.link(REVENUE, A + "1").skipped[0])

    def test_the_person_sees_the_measure_beside_the_metric(self):
        shown = "\n".join(self.link(REVENUE, "MET-0101").checks[0].link.shown)
        for words in ("SUM(Sales[Amount])", "MET-0101 Net revenue", "Revenue from completed orders", "SUM, DOLLARS"):
            self.assertIn(words, shown)

    def test_a_metric_in_review_can_be_signed_and_says_so(self):
        self.metric(1, status="In Review", meaning="in_progress")
        ready = self.link(REVENUE, "MET-0101").checks[0].link
        self.assertIn("In Review in the catalog. A link doesn't need an approved metric", ready.notes)
        self.assertEqual(ready.attention, [])

    def test_a_supporting_choice_names_no_metric_and_needs_no_catalog(self):
        self.set("adapters.governance_catalog", "none")
        entry = self.sign_link(ROWS, supporting=True)
        self.assertEqual(snapshots.read_snapshot(self.project, entry["fingerprint"]), ml.definition("contoso-sales", TAG + "4"))

    def test_signing_another_metric_replaces_the_link(self):
        first = self.sign_link(REVENUE, "MET-0101")
        ready = self.link(REVENUE, "MET-0103").checks[0].link
        self.assertIn("replaces the signed choice: MET-0101 Net revenue", ready.notes)
        second = self.sign_link(REVENUE, "MET-0103")
        self.assertNotEqual(first["fingerprint"], second["fingerprint"])
        self.assertEqual(L.latest_entries(self.project)[LINK + "1"]["fingerprint"], second["fingerprint"])

    def test_revoke_and_sign_again(self):
        self.sign_link(REVENUE, "MET-0101")
        entry = revoke(self.project, LINK + "1", "sam-sample", "wrong metric", identity=SAM)
        self.assertEqual((entry["kind"], entry["action"]), ("pbi_link", "revoke"))
        self.assertEqual(self.status(1).status, ledger.REVOKED)
        with self.assertRaisesRegex(ledger.LedgerError, "no signature to revoke"):
            revoke(self.project, LINK + "1", "sam-sample", "again", identity=SAM)
        self.sign_link(REVENUE, "MET-0101")
        self.intact()

    def test_only_the_owner_revokes(self):
        self.sign_link(REVENUE, "MET-0101")
        with self.assertRaisesRegex(ledger.LedgerError, "the owner is sam-sample"):
            revoke(self.project, LINK + "1", "alex-example", "mine", identity=ALEX)

    def test_renaming_the_measure_or_changing_its_formula_voids_nothing(self):
        entry = self.sign_link(REVENUE, "MET-0101")
        self.annotate_signed(1, entry, A + "1")
        self.edit_model("measure 'Net Revenue' = SUM(Sales[Amount])", "measure 'Revenue After Returns' = 1 + SUM(Sales[Amount])")
        found = self.status(1)
        self.assertEqual((found.status, found.shown), (ledger.SIGNED, "pbi:contoso-sales:measure:Sales:Revenue After Returns"))


class Refusals(LinkProject):
    def test_who_signs(self):
        self.assertIn("the owner is sam-sample", self.refused(REVENUE, "MET-0101", who=ALEX, signer="alex-example"))
        self.refused(REVENUE, "MET-0101", who=ALEX)
        self.set("signing.allowed_roles", ["Product Owner"])
        self.refused(REVENUE, "MET-0101")

    def test_the_measure(self):
        self.assertIn("only a measure", self.refused("pbi:contoso-sales:table:Sales", "MET-0101"))
        self.assertIn("isn't in the model", self.refused("pbi:contoso-sales:measure:Sales:Nothing", "MET-0101"))
        self.assertIn("name the measure by its item ID", self.refused("Net Revenue", "MET-0101"))
        self.assertIn("a person is", self.refused(NOTES, supporting=True).replace("contains a person", "a person is"))

    def test_metric_or_supporting_never_both_or_neither(self):
        self.assertIn("say which metric it is", self.refused(REVENUE))
        self.assertIn("say which metric it is", self.refused(REVENUE, "MET-0101", supporting=True))

    def test_a_model_that_is_not_public(self):
        self.set("model_source.folders", [{"folder": MODEL_FIXTURE_REL, "sensitivity": "internal", "owner": "sam-sample"}])
        self.assertIn("only links in a public model", self.refused(REVENUE, "MET-0101"))

    def test_no_lineage_tag_or_a_shared_one(self):
        self.edit_model(f"\t\tlineageTag: {TAG}2\n", f"\t\tlineageTag: {TAG}1\n")
        plan = self.link(REVENUE, "MET-0101")
        self.assertFalse(plan.ok)
        self.assertIn("share its lineageTag", plan.problems[0])
        self.edit_model(f"\t\tlineageTag: {TAG}1\n", "", 2)
        self.assertIn("no lineageTag", self.refused(REVENUE, "MET-0101"))

    def test_a_metric_that_is_not_there_or_not_unique(self):
        self.assertIn("has no metric with this ID", self.refused(REVENUE, "MET-9999"))
        self.metric(3, display_id="MET-0101")
        self.assertIn("has 2 metrics with this ID", self.refused(REVENUE, "MET-0101"))

    def test_a_catalog_without_a_name(self):
        self.set("catalog.id", None)
        self.read()
        self.assertIn("catalog.id isn't set", self.refused(REVENUE, "MET-0101"))

    def test_a_read_saved_under_another_name(self):
        self.set("catalog.id", "other")
        self.assertIn("saved under another catalog.id", self.refused(REVENUE, "MET-0101"))

    def test_no_catalog_an_old_read_and_an_incomplete_one(self):
        self.edit_read(lambda s: s["parts"]["models"].update(state="partial") or s.update(complete=False))
        self.assertIn("is incomplete", self.refused(REVENUE, "MET-0101"))
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=25)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.edit_read(lambda s: s.update(started_at=old, finished_at=old))
        self.assertIn("not checked: the catalog", self.refused(REVENUE, "MET-0101"))
        self.set("adapters.governance_catalog", "none")
        self.assertIn("no catalog is configured", self.refused(REVENUE, "MET-0101"))

    def test_the_made_up_catalog_signs_nothing_outside_a_test_project(self):
        with mock.patch.object(dbt_state, "stand_ins_accepted", return_value=False):
            self.assertIn("the made-up catalog", self.refused(REVENUE, "MET-0101"))
        with mock.patch.object(L, "DEFAULT_ROOT", self.project.root):
            self.assertIn("the made-up catalog", self.refused(REVENUE, "MET-0101"))
        self.assertFalse(L.stand_in_accepted(Project()))

    def test_anything_changed_since_it_was_shown(self):
        def formula():
            self.edit_model("SUM(Sales[Amount]) - SUM", "SUM(Sales[Amount]) + SUM")
        for change in (formula, lambda: self.metric(1, description="Another definition"),
                       lambda: self.metric(1, status="Deprecated", meaning="retired")):
            plan = self.link(REVENUE, "MET-0101")
            self.assertTrue(plan.ok)
            change()
            with self.assertRaisesRegex(ledger.LedgerConflict, "changed since it was"):
                commit(plan)
        self.nothing_written()


class LookCloser(LinkProject):
    def reasons(self, *args, **kw):
        plan = self.link(*args, **kw)
        self.assertTrue(plan.ok, plan.problems)
        return " | ".join(plan.checks[0].link.attention)

    def test_each_warning(self):
        self.assertIn("the catalog doesn't list this metric for contoso-sales", self.reasons(ORDERS, "MET-0109"))
        self.assertIn("Deprecated in the catalog: retired", self.reasons(REVENUE, "MET-0107"))
        self.assertIn("status Rejected isn't in catalog.statuses", self.reasons(REVENUE, "MET-0104"))
        self.assertIn("the model's annotation says MET-0101 Net revenue", self.reasons(REVENUE, "MET-0103"))
        self.assertIn("supporting measures", self.reasons(ROWS, "MET-0103"))
        self.assertIn("readers see it as a business metric", self.reasons(REVENUE, supporting=True))
        self.sign_link(REVENUE, "MET-0101")
        self.assertIn("1 other measure(s) in the model link the same metric", self.reasons(MARGIN, "MET-0101"))


class Batch(LinkProject):
    def test_an_exact_name_and_a_supporting_measure_are_offered(self):
        batch = self.batch(LINKS)
        self.assertTrue(batch.ok, batch.plan.problems)
        self.assertEqual(self.ids(batch), [LINK + "1", LINK + "4"])
        self.assertEqual([c.item.definition["classification"] for c in batch.plan.checks], [ml.BUSINESS, ml.SUPPORTING])
        for measure in (ORDERS, MARGIN):
            self.assertIn("no proposal: no metric the catalog lists for contoso-sales has its name", self.reason(batch, measure))
        self.assertEqual(self.reason(batch, pi.md.HIDDEN_ITEM), pi.PERSON_INSIDE)
        result = self.write(batch)
        self.assertEqual([e["batch_size"] for e in result.written], [2, 2])
        self.assertEqual({e["kind"] for e in result.written}, {"pbi_link"})
        self.intact()
        again = self.batch(LINKS)
        self.assertEqual((again.already, again.plan.problems), ([LINK + "1", LINK + "4"], ["nothing to sign"]))

    def test_two_metrics_with_the_name_offer_nothing(self):
        self.metric(3, display_name="Net  REVENUE")
        batch = self.batch(LINKS)
        self.assertEqual(self.ids(batch), [LINK + "4"])
        self.assertIn("2 metrics the catalog lists for contoso-sales have its name", self.reason(batch, REVENUE))

    def test_two_measures_with_the_same_words_are_both_left_out(self):
        self.edit_model("measure 'Order Count'", "measure 'net_revenue'")
        batch = self.batch(LINKS)
        self.assertEqual(self.ids(batch), [LINK + "4"])
        self.assertEqual(set(self.can_add(batch)), {REVENUE, "pbi:contoso-sales:measure:Sales:net_revenue"})
        self.assertIn("2 measures in this set would link the same metric", self.reason(batch, REVENUE))
        self.assertEqual(len(self.write(self.batch(LINKS, [REVENUE])).written), 2)

    def test_a_retired_metric_is_left_out_until_it_is_added_back_by_its_measure(self):
        self.metric(1, status="Deprecated", meaning="retired")
        batch = self.batch(LINKS)
        self.assertEqual((self.ids(batch), self.can_add(batch)), ([LINK + "4"], [REVENUE]))
        for name in (REVENUE, LINK + "1"):
            added = self.batch(LINKS, [name])
            self.assertEqual([c.exception for c in added.plan.checks], [True, False])
        self.assertTrue(self.write(added).written[0]["batch_exception"])

    def test_a_metric_changed_while_reading_is_dropped_and_the_rest_signed(self):
        batch = self.batch(LINKS)
        self.metric(1, description="Another definition")
        result = self.write(batch)
        self.assertEqual([e["item"] for e in result.written], [LINK + "4"])
        self.assertIn("changed since the summary", result.dropped[0].reason)

    def test_links_only_go_in_when_asked_for(self):
        self.assertFalse([i for i in self.ids(self.batch(BatchFilters("contoso-sales"))) if ml.is_link(i)])
        with self.assertRaisesRegex(ledger.LedgerError, "from the model"):
            self.batch(BatchFilters("contoso-sales", "link", from_model=True))

    def test_a_revoked_link_and_a_model_someone_else_owns(self):
        self.sign_link(REVENUE, "MET-0101")
        revoke(self.project, LINK + "1", "sam-sample", "wrong", identity=SAM)
        self.assertEqual(self.ids(self.batch(LINKS)), [LINK + "4"])
        self.assertEqual(self.ids(self.batch(BatchFilters("contoso-sales", "link", ("revoked",)))), [LINK + "1"])
        self.own("alex-example")
        self.assertIn("the owner is alex-example", self.batch(LINKS).left_out[-1].reason)

    def test_no_catalog_still_offers_the_supporting_measure(self):
        self.set("adapters.governance_catalog", "none")
        batch = self.batch(LINKS)
        self.assertEqual(self.ids(batch), [LINK + "4"])
        self.assertIn("not checked: the catalog", self.reason(batch, REVENUE))


class FecModel(LinkProject):
    def test_the_fec_models_six_measures_are_all_offered(self):
        copy_fec_model(self.project.root)
        self.set("model_source.folders", [{"folder": "powerbi/FEC.SemanticModel", "sensitivity": "public",
                                           "lowered_because": "Public FEC data", "owner": "sam-sample"}])
        batch = self.batch(BatchFilters("fec", "link"))
        self.assertTrue(batch.ok, batch.plan.problems)
        offered = {c.item.name: c.link.shown[3] for c in batch.plan.checks}
        self.assertEqual(offered, {
            "Total Independent Expenditures": "signed as: MET-0001 Total independent expenditures",
            "Independent Expenditures Opposing": "signed as: MET-0002 Independent expenditures opposing",
            "Candidates Targeted": "signed as: MET-0003 Candidates targeted",
            "Share of Spending Opposing": "signed as: MET-0004 Share of spending opposing",
            "Independent Expenditures Supporting": "signed as: MET-0006 Independent expenditures supporting",
            "_Rows": "signed as: a supporting measure, no metric"})
        self.assertEqual((batch.left_out, len(self.write(batch).written)), ([], 6))


class Statuses(LinkProject):
    def test_from_unsigned_to_signed_in_the_model(self):
        self.assertEqual(self.status(1).status, ledger.UNSIGNED)
        entry = self.sign_link(REVENUE, "MET-0101")
        self.assertEqual(self.status(1).status, L.NOT_IN_MODEL)              # the annotation names it without this signature
        self.annotate(1, None)
        self.assertEqual(self.status(1).status, L.NOT_IN_MODEL)
        self.annotate_signed(1, entry, A + "1")
        self.assertTrue(self.status(1).counts_as_signed)
        self.annotate_signed(1, entry, A + "3")
        found = self.status(1)
        self.assertEqual((found.status, found.reason), (L.CHANGED_IN_MODEL, "the model says MET-0103 Average order value"))
        self.assertEqual([s.item for s in L.report(self.project).changed], [LINK + "1"])
        self.annotate_signed(1, entry)
        self.assertEqual(self.status(1).reason, "the model says supporting measure")

    def test_not_checked_never_counts(self):
        entry = self.sign_link(REVENUE, "MET-0101")
        self.annotate_signed(1, entry, A + "1")
        self.assertTrue(self.status(1).counts_as_signed)
        path = max((self.project.root / "scans" / "catalog").glob("*.json"))
        kept = path.read_text(encoding="utf-8")
        cases = [(lambda: self.edit_read(lambda s: s["read"].update(metrics=[])), "is no longer in the catalog"),
                 (lambda: self.edit_read(lambda s: s["parts"]["metrics"].update(state="partial")), "its metrics are partial"),
                 (lambda: self.set("catalog.id", "other") or self.read(), "it names another catalog")]
        for change, words in cases:
            path.write_text(kept, encoding="utf-8")
            change()
            found = self.status(1)
            self.assertEqual((found.status, found.counts_as_signed), (L.NOT_CHECKED, False), words)
            self.assertIn(words, found.reason)

    def test_a_measure_that_is_gone_and_an_annotation_that_cannot_be_read(self):
        self.sign_link(REVENUE, "MET-0101")
        self.annotate(1, {"v": 1, "classification": ml.SUPPORTING, "metric": "x", "signed": None})
        self.assertIn("a supporting measure links no metric", self.status(1).reason)
        self.edit_model(f"lineageTag: {TAG}1", f"lineageTag: {TAG}9")
        self.assertIn("no measure in the model has this lineageTag", self.status(1).reason)
        self.assertEqual([s.item for s in L.report(self.project).missing], [LINK + "1"])

    def test_revoked_but_still_in_the_model(self):
        self.sign_link(REVENUE, "MET-0101")
        revoke(self.project, LINK + "1", "sam-sample", "wrong", identity=SAM)
        self.assertIn("still in the model", self.status(1).reason)
        self.assertEqual(self.finding(R.LINK_SIGNED, "Sales[Net Revenue]").status, rules.FAILED)
        self.annotate(1, None)
        self.assertEqual(self.status(1).reason, "")
        self.assertFalse([f for f in self.checks().findings if f.rule_id == R.LINK_SIGNED and f.subject == "Sales[Net Revenue]"])

    def test_the_counts_per_model(self):
        report = L.report(self.project)
        self.assertEqual(report.models[0].undecided, 3)
        self.sign_link(REVENUE, "MET-0101")
        line = L.report(self.project).models[0].line()
        self.assertIn("0 signed and in the model; 1 signed, not yet in the model; 2 in the model but not signed", line)
        self.assertIn("2 business measure(s) with no signed link", line)


class Choices(LinkProject):
    def test_a_signed_choice_wins_over_the_convention_both_ways(self):
        def supporting():
            runs = pi.load(self.project).items
            return {k for k in (REVENUE, ROWS) if runs[k][1].supporting}
        self.assertEqual(supporting(), {ROWS})
        self.sign_link(REVENUE, supporting=True)
        self.sign_link(ROWS, "MET-0103")
        self.assertEqual(supporting(), {REVENUE})
        chosen = pi.signed_choices(self.project)
        self.assertEqual(chosen, {("contoso-sales", TAG + "1"): ml.SUPPORTING, ("contoso-sales", TAG + "4"): ml.BUSINESS})
        for tag in "14":
            revoke(self.project, LINK + tag, "sam-sample", "test", identity=SAM)
        self.assertEqual((supporting(), pi.signed_choices(self.project)), ({ROWS}, {}))

    def test_the_model_checks_use_the_choices_they_are_given(self):
        def rules_for(choices):
            report = model_rules.run(self.project, choices=choices)
            return [f.as_row() if hasattr(f, "as_row") else (f.rule_id, f.subject, f.status, f.reasons)
                    for m in report.models for f in m.findings]
        self.assertEqual(rules_for({}), rules_for({("contoso-sales", TAG + "4"): ml.SUPPORTING}))
        self.assertNotEqual(rules_for({}), rules_for({("contoso-sales", TAG + "4"): ml.BUSINESS}))


class Checks(LinkProject):
    def test_only_a_signed_link_in_the_model_covers_a_metric(self):
        covered = lambda: self.finding(R.UNLINKED, "MET-0101 Net revenue")          # noqa: E731
        self.assertEqual(covered().reasons, ["a measure links to it, but nobody signed that link"])
        entry = self.sign_link(REVENUE, "MET-0101")
        self.assertEqual(covered().reasons, ["its link is signed, but not in the model yet"])
        self.assertIn("not in the model yet", self.finding(R.LINK_SIGNED, "Sales[Net Revenue]").reasons[0])
        self.annotate_signed(1, entry, A + "1")
        self.assertEqual(covered().status, rules.PASSED)
        found = self.finding(R.LINK_SIGNED, "Sales[Net Revenue]")
        self.assertEqual((found.status, found.notes), (rules.PASSED, ["signed as MET-0101 Net revenue"]))

    def test_without_the_ledgers_word_nothing_passes(self):
        entry = self.sign_link(REVENUE, "MET-0101")
        self.annotate_signed(1, entry, A + "1")
        for facts in (ml.NOT_LOOKED_UP, ml.Facts("the sign-off ledger has problems")):
            report = R.run(self.project, links=facts)
            mine = [f for f in report.findings if f.rule_id == R.LINK_SIGNED
                    or (f.rule_id == R.UNLINKED and f.subject == "MET-0101 Net revenue")]
            self.assertEqual([(f.status, f.reasons) for f in mine], [(rules.NOT_CHECKED, [facts.problem])] * 2)

    def test_a_broken_ledger_is_not_checked(self):
        self.sign_link(REVENUE, "MET-0101")
        self.sign_link(ROWS, supporting=True)
        path = self.project.root / "governance" / "signoffs.jsonl"
        path.write_bytes(path.read_bytes().replace(b"Business Owner", b"Product Owner", 1))
        self.assertIn("the sign-off ledger has problems", L.facts(self.project).problem)


class Settings(LinkProject):
    def test_catalog_id_is_a_short_name_or_null(self):
        for value in (None, "demo", "main-2"):
            self.set("catalog.id", value)
            load_settings(self.project)
        for value in ("", "Demo", "a b", "-a", 5, "a" * 51):
            self.set("catalog.id", value)
            with self.assertRaises(SettingsError) as raised:
                load_settings(self.project)
            self.assertIn("catalog.id: must be null or a short name", raised.exception.problems[0])

    def test_the_status_screen_counts_links_per_model(self):
        from countersign_core.status import _link_signing
        self.assertEqual(_link_signing(self.project), [L.report(self.project).models[0].line()])
        self.set("catalog.id", "")
        self.assertIn("ot checked: ", _link_signing(self.project)[0])


class Commands(LinkProject):
    def sign_cli(self, *argv, answers=()):
        out, typed = io.StringIO(), iter(answers)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(sign, "Project", lambda: self.project), mock.patch("sys.argv", ["sign.py", *argv]), \
                mock.patch.object(sign, "ask", lambda prompt: next(typed, None)), \
                mock.patch.object(signing, "acting", self.as_sam(signing.acting)), self.assertRaises(SystemExit) as stop:
            sign.main()
        return stop.exception.code, out.getvalue()

    @staticmethod
    def as_sam(real):
        return lambda project, *args, **kw: real(project, *args, **{**kw, "identity": SAM})

    def test_metrics_lists_ids_and_names_no_person_or_description(self):
        code, out = self.cli("--metrics")
        self.assertEqual(code, 0)
        self.assertIn(f"catalog key {KEY}", out)
        self.assertRegex(out, r"MET-0101 +Net revenue +Approved +" + A + "1")
        self.assertRegex(out, r"\(no ID yet\) +Repeat customer rate")
        for words in ("Revenue from completed", "Sales Analytics", "jordan", "SUM("):
            self.assertNotIn(words, out)

    def test_sign_a_link_then_status_and_verify(self):
        args = ("sign", "--link", REVENUE, "--metric", "MET-0101", "--signer", "sam-sample")
        code, out = self.sign_cli(*args, "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("signed as: MET-0101 Net revenue", out)
        self.nothing_written()
        code, out = self.sign_cli(*args, answers=["yes"])
        self.assertEqual(code, 0, out)
        code, out = self.sign_cli("status", "--kind", "link", "--model", "Contoso-Sales")
        self.assertRegex(out, r"LINK NOT IN MODEL YET .*Net Revenue -> MET-0101 Net revenue.*by sam-sample")
        self.annotate(1, {"v": 1, "catalog": KEY, "metric": A + "3", "id": None, "signed": None})
        code, out = self.sign_cli("verify", "--strict")
        self.assertEqual(code, 1, out)
        self.assertIn("LINK CHANGED IN MODEL", out)
        code, out = self.sign_cli("verify", "--strict-ledger")
        self.assertEqual(code, 0, out)

    def test_a_batch_shows_each_link_and_needs_both_answers(self):
        args = ("sign", "--batch", "--kind", "link", "--model", "contoso-sales", "--signer", "sam-sample")
        code, out = self.sign_cli(*args, answers=["reviewed", "3"])
        self.assertEqual(code, 1)
        self.assertIn("Metric links: 1; supporting measures: 1", out)
        self.assertIn("signed as: a supporting measure, no metric", out)
        self.nothing_written()
        code, out = self.sign_cli(*args, answers=["reviewed", "2"])
        self.assertEqual((code, len(self.entries())), (0, 2), out)

    def test_options_that_do_not_go_together(self):
        for argv in (("--link", REVENUE), ("--link", REVENUE, "--metric", "x", "--supporting"), ("--metric", "x"),
                     ("--link", REVENUE, "--supporting", "--batch")):
            self.assertEqual(self.sign_cli("sign", "--signer", "sam-sample", *argv)[0], 2, argv)


if __name__ == "__main__":
    unittest.main()
