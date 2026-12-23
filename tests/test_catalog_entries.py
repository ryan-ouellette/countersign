"""Signed catalog entries (Connectors C8d, commit 2): preparing, checking, signing (single and batch), rejecting, revoking, the
statuses and the catalog check. Every test signs in a throwaway project with a made-up signer; the real ledger is never opened
for writing."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import shutil
import sys
import unittest
from unittest import mock

import yaml

from tests.support import IDENTITY, SIGNER, TempProject, copy_fec_model, needs_dbt_state
from tests.test_metric_links import A, KEY, LinkProject
from tests.test_model_signing import ALEX, ORDERS, SAM, SigningProject

import review_catalog
import sign
from countersign_core import catalog_entries as ce, catalog_entry, catalog_rules as R, catalog_write_log as log, ledger, rules
from countersign_core import settings_edit, snapshots
from countersign_core.catalog_openmetadata_write import metric_now
from countersign_core.catalog import config_for
from countersign_core.identity import acting
from countersign_core.ledger_store import ledger_store
from countersign_core.signing import BatchFilters, commit, commit_batch, plan_batch, plan_catalog, revoke

NET, AVERAGE, FINANCE = A + "1", A + "3", A + "4"
ENTRY = f"catalogentry:{KEY}:"
GOOD_TEXT = "Total order value after discounts and returns, in US dollars. Orders that were cancelled are not counted."
OTHER_TEXT = "Order value divided by the number of orders, for every order that was not cancelled, in US dollars."
ENTRIES = BatchFilters("contoso-sales", "catalog-entry")


def acting_as(module, who):
    """The commands ask the identity source who is there; a test answers for it."""
    return mock.patch.object(module, "acting", lambda project, identity=None: acting(project, identity=who))


class EntryProject(LinkProject):
    """The made-up model, owned by Sam, a fresh made-up read, and a clock that moves a minute at a time, always in the past."""

    def setUp(self):
        super().setUp()
        self.time = dt.datetime.now(dt.timezone.utc).replace(microsecond=0) - dt.timedelta(hours=3)
        self.stamp()

    def tick(self):
        self.time += dt.timedelta(minutes=1)
        return self.time

    def stamp(self, metrics=None):
        """The newest read, as if it had just finished; metrics: OpenMetadata's own records, as they are now."""
        at = self.tick().strftime("%Y-%m-%dT%H:%M:%SZ")

        def change(saved):
            saved["finished_at"] = at
            if metrics is not None:
                known = {m["uid"]: m for m in saved["read"]["metrics"]}
                config = config_for(self.project)
                saved["read"]["metrics"] = [metric_now(m, config, KEY) | {k: known[m["id"]][k] for k in ("models", "terms")}
                                            for m in metrics.values()]
        self.edit_read(change)

    def state(self):
        return ce.load(self.project)

    def typed(self, metric, **fields):
        """An entry a person typed."""
        uid = ce.find_metric(self.state(), metric)
        for attribute, text in fields.items():
            ce.prepare(self.state(), metric, [attribute], "typed")
            path = ce.entry_path(self.project, KEY, uid)
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            data["fields"][attribute]["value"] = text
            path.write_text(yaml.safe_dump(data), encoding="utf-8")
        return ENTRY + uid

    def plan_entry(self, *metrics, who=SAM, signer="sam-sample"):
        return plan_catalog(self.project, list(metrics), signer, identity=who)

    def sign_entry(self, metric="MET-0101", **fields):
        self.typed(metric, **(fields or {"description": GOOD_TEXT}))
        plan = self.plan_entry(metric)
        self.assertTrue(plan.ok, self.why(plan))
        return commit(plan)[0]

    def refusal(self, metric="MET-0101", **kw):
        plan = self.plan_entry(metric, **kw)
        self.assertFalse(plan.ok)
        before = self.entries()
        with self.assertRaises(ledger.LedgerError):
            commit(plan)
        self.assertEqual(self.entries(), before)
        return self.why(plan)

    def entry_status(self, uid=NET):
        return next(s for s in ce.statuses(self.state()) if s.metric == uid)

    def written(self, event, before, after, attribute="description", uid=NET):
        """A line in the write log, as apply_catalog.py writes it."""
        line = {"at": self.tick().isoformat(), "event": event, "catalog": KEY, "run_by": "sam-sample", "items": [
            {"metric": uid, "id": "MET-0101", "entry": "x", "version": [0.1, 0.2],
             "fields": {attribute: [log.value_sha(before), log.value_sha(after)]}}]}
        with open(self.project.catalog_writes_log, "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")

    def review(self, *argv, who=SAM):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), acting_as(ce, who):
            code = review_catalog.main(list(argv), project=self.project)
        return code, out.getvalue()

    def held(self, uid=NET):
        report = R.run(self.project, entries=ce.facts(self.project))
        return [f for f in report.findings if f.rule_id == R.HELD]


class Shape(unittest.TestCase):
    def test_ids_and_words(self):
        self.assertEqual(catalog_entry.parse_id(catalog_entry.entry_id(KEY, NET)), (KEY, NET))
        for bad in ("catalogentry:x", f"pbilink:{KEY}:{NET}", ENTRY):
            self.assertIsNone(catalog_entry.parse_id(bad), bad)
        self.assertTrue(catalog_entry.same_words("One  two.\nThree", "One two. Three"))
        self.assertFalse(catalog_entry.same_words("One", "Two"))
        self.assertFalse(catalog_entry.same_words(None, "Two"))


class Preparing(EntryProject):
    def test_typed_starts_with_what_the_catalog_holds_and_drafts_are_git_ignored(self):
        code, out = self.review("prepare", "MET-0101", "--field", "description", "--typed")
        self.assertEqual(code, 0, out)
        path = ce.entry_path(self.project, KEY, NET)
        self.assertTrue(path.exists())
        from countersign_core.scan_store import is_git_ignored
        self.assertTrue(is_git_ignored(self.project, path))
        self.assertEqual(set(ce.read_entry(path)["fields"]), {"description"})

    def test_a_second_prepare_adds_a_field(self):
        self.typed("MET-0101", description=GOOD_TEXT)
        ce.prepare(self.state(), "MET-0101", ["exclusion_rules"], "typed")
        found = ce.read_entry(ce.entry_path(self.project, KEY, NET))["fields"]
        self.assertEqual(list(found), ["description", "exclusion_rules"])
        self.assertEqual(found["description"]["value"], GOOD_TEXT)

    def test_a_signed_entrys_fields_are_carried_over(self):
        self.sign_entry()
        ce.entry_path(self.project, KEY, NET).unlink()
        done = ce.prepare(self.state(), "MET-0101", ["exclusion_rules"], "typed")
        self.assertEqual(done.fields["description"]["value"], GOOD_TEXT)
        self.assertIn("kept from the signed entry: description", done.notes)

    def test_what_cant_be_prepared(self):
        for metric, attribute, origin, why in (
                ("MET-9999", "description", "typed", "no metric"),
                ("MET-0101", "description", "dbt:nothing", "no dbt metric"),
                ("MET-0101", "denominator", f"measure:{ORDERS}", "description only"),
                ("MET-0101", "description", "measure:pbi:contoso-sales:measure:Sales:Nope", ""),
                ("MET-0101", "description", f"measure:{ORDERS}", "isn't signed now"),
                ("MET-0101", "display_name", "typed", "can't be written")):
            with self.subTest(metric=metric, origin=origin, attribute=attribute), self.assertRaises(ce.EntryError) as caught:
                ce.prepare(self.state(), metric, [attribute], origin)
            self.assertIn(why, str(caught.exception))
        self.assertFalse(self.project.catalog_drafts_dir.exists())

    def test_a_property_the_catalog_doesnt_have(self):
        def change(saved):
            saved["openmetadata"] = {"properties": {"metric": {"missing": [self.exclusions()], "other_case": {}}}}
        self.edit_read(change)
        with self.assertRaises(ce.EntryError) as caught:
            ce.prepare(self.state(), "MET-0101", ["exclusion_rules"], "typed")
        self.assertIn("not set up", str(caught.exception))

    def exclusions(self):
        return ce.load(self.project).field_name("exclusion_rules").removeprefix("extension.")

    def test_from_a_signed_measure(self):
        self.draft_cited()
        self.sign(ORDERS)
        text = SigningProject.status(self).definition["description"]
        done = ce.prepare(self.state(), "MET-0101", ["description"], f"measure:{ORDERS}")
        self.assertEqual(done.fields["description"]["value"], catalog_entry.clean(text))
        plan = self.plan_entry("MET-0101")
        self.assertTrue(plan.ok, self.why(plan))
        self.assertIn(f"from measure:{ORDERS}", "\n".join(plan.checks[0].catalog.shown))
        commit(plan)
        revoke(self.project, ORDERS, "sam-sample", "made-up reason", identity=SAM)
        self.assertEqual(self.entry_status().status, ce.NOT_IN_CATALOG)
        self.assertIn("its source changed since signing", "; ".join(self.entry_status().notes))

    def test_a_broken_file_is_named_and_signs_nothing(self):
        self.typed("MET-0101", description=GOOD_TEXT)
        path = ce.entry_path(self.project, KEY, NET)
        for text in ("a: [", "- 1", "catalog: x\nmetric: y\nfields: {status: {from: typed, value: Approved}}",
                     "catalog: x\nmetric: y\nfields: {}"):
            path.write_text(text, encoding="utf-8")
            self.assertIn("can't be read as a catalog entry", self.refusal())

    def test_reject_keeps_the_file_and_names_nobody_else(self):
        self.typed("MET-0101", description=GOOD_TEXT)
        self.assertEqual(self.review("reject", "MET-0101", "--reason", " ")[0], 1)
        code, out = self.review("reject", "MET-0101", "--reason", "Not our words")
        self.assertEqual(code, 0, out)
        folder = ce.entry_path(self.project, KEY, NET).parent
        kept = list((folder / "rejected").glob("*.yml"))
        self.assertEqual(len(kept), 1)
        self.assertIn("REJECTED by sam-sample", kept[0].read_text(encoding="utf-8"))
        self.assertEqual(ce.prepared(self.state()), [])
        self.assertIn("nothing is prepared", self.refusal())
        self.assertEqual(self.entries(), [])


class Signing(EntryProject):
    def test_signing_one_entry(self):
        entry = self.sign_entry()
        self.assertEqual((entry["item"], entry["kind"], entry["schema"], entry["section"]), (ENTRY + NET, "catalog_entry", 3, "metadata"))
        definition = snapshots.read_snapshot(self.project, entry["fingerprint"])
        self.assertEqual(definition["fields"], {"description": {"field": "description", "from": "typed", "value": GOOD_TEXT}})
        self.assertEqual(ledger.verify_chain(ledger_store(self.project)) + ledger.verify_entries(ledger_store(self.project)), [])
        self.assertEqual(self.entry_status().status, ce.NOT_IN_CATALOG)
        again = self.plan_entry("MET-0101")
        self.assertIn("already signed", "; ".join(again.skipped))

    def test_any_of_a_metrics_ids_names_it(self):
        self.typed("MET-0101", description=GOOD_TEXT)
        for ref in ("MET-0101", NET, ENTRY + NET):
            self.assertEqual([c.item.id for c in self.plan_entry(ref).checks], [ENTRY + NET], ref)
        self.assertIn("another catalog", self.refusal("catalogentry:00000000:" + NET))

    def test_text_that_may_not_be_signed(self):
        person = "Ask jordan.sample" + "@" + "contoso.example about how the net revenue of each order is worked out."
        for text, why in (("", "is empty"), ("x " * 6000, "longer than"), ("Revenue.", "rubric:"),
                          (person, "a person is inside"), ("tbd", "rubric:"),
                          (GOOD_TEXT + "\x07", "invisible character"),
                          (GOOD_TEXT + "\n\nMetric: Net revenue (MET-0101)", "metric ending")):
            with self.subTest(why=why):
                self.typed("MET-0101", description=text)
                said = self.refusal()
                self.assertIn(why, said)
                self.assertNotIn("jordan", said)

    def test_a_source_must_say_what_is_signed(self):
        self.draft_cited()
        self.sign(ORDERS)
        ce.prepare(self.state(), "MET-0101", ["description"], f"measure:{ORDERS}")
        path = ce.entry_path(self.project, KEY, NET)
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        data["fields"]["description"]["value"] = GOOD_TEXT
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        self.assertIn("isn't the one signed in its source", self.refusal())

    def test_who_may_sign(self):
        self.typed("MET-0101", description=GOOD_TEXT)
        settings_edit.set_value(self.project.settings, "signing.allowed_roles", ["Business Owner", "Product Owner"])
        self.assertIn("only the owner can sign it", self.refusal(who=ALEX, signer="alex-example"))
        self.typed("MET-0104", description=GOOD_TEXT)                       # a model nobody configured
        self.assertIn("nobody can sign for it", self.refusal("MET-0104"))

    def test_reads_that_sign_nothing(self):
        self.typed("MET-0101", description=GOOD_TEXT)
        path = max((self.project.root / "scans" / "catalog").glob("*.json"))
        good = path.read_text(encoding="utf-8")

        def partial(saved):
            saved["parts"]["metrics"] = {"state": "partial", "why": "made up"}

        def old(saved):
            saved["finished_at"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=9)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for change in (partial, old):
            with self.subTest(change.__name__):
                self.edit_read(change)
                plan = self.plan_entry("MET-0101")
                self.assertFalse(plan.ok)
                self.assertIn("not checked: ", "; ".join(plan.problems + [f"not checked: {n}" for c in plan.checks for n in c.not_checked]))
                path.write_text(good, encoding="utf-8")
        with mock.patch.object(ce.pbi_links, "stand_in_accepted", return_value=False):
            self.assertIn(ce.STAND_IN, self.refusal())

    def test_only_public(self):
        self.typed("MET-0101", description=GOOD_TEXT)
        self.set("catalog.sensitivity", "internal")
        self.assertIn("only entries for a public catalog", self.refusal())
        self.set("catalog.sensitivity", "public")
        settings_edit.set_value(self.project.settings, "model_source.folders", [
            {"folder": "fixtures/powerbi_model/contoso/Contoso Sales.SemanticModel", "sensitivity": "internal", "owner": "sam-sample"}])
        self.assertIn("only entries for a public model", self.refusal())

    def test_a_change_between_showing_and_signing_writes_nothing(self):
        self.typed("MET-0101", description=GOOD_TEXT)
        for change in (lambda: self.typed("MET-0101", description=OTHER_TEXT), lambda: self.metric(1, description="Someone changed it.")):
            plan = self.plan_entry("MET-0101")
            self.assertTrue(plan.ok, self.why(plan))
            change()
            with self.assertRaises(ledger.LedgerConflict):
                commit(plan)
            self.assertEqual(self.entries(), [])

    def test_batch_takes_good_entries_and_leaves_the_rest_with_why(self):
        self.typed("MET-0101", description=GOOD_TEXT)
        self.typed("MET-0103", description=GOOD_TEXT + " About 45 orders.")
        batch = plan_batch(self.project, "sam-sample", ENTRIES, (), identity=SAM)
        self.assertEqual(self.ids(batch), [ENTRY + NET])
        self.assertIn("states a figure", self.reason(batch, next(o.item for o in batch.left_out)))
        for name in ("MET-0103", ENTRY + AVERAGE, AVERAGE):
            both = plan_batch(self.project, "sam-sample", ENTRIES, (name,), identity=SAM)
            self.assertEqual(set(self.ids(both)), {ENTRY + NET, ENTRY + AVERAGE}, name)
        for shown, words in ((batch, "contoso-sales: 1 catalog entry\n"), (both, "contoso-sales: 2 catalog entries\n")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                sign.show_batch(shown)
            self.assertIn(words, out.getvalue())
        commit_batch(both, reviewed=True, count=2)
        self.intact()
        self.assertEqual([bool(e.get("batch_exception")) for e in self.entries()], [False, True])
        self.assertEqual(self.ids(plan_batch(self.project, "sam-sample", BatchFilters("contoso-sales"), (), identity=SAM)), [])   # only when asked for

    def test_revoke_by_the_signer_even_without_a_catalog_read(self):
        self.sign_entry()
        shutil.rmtree(self.project.root / "scans")
        self.assertEqual(ce.statuses(self.state())[0].status, ce.NOT_CHECKED)
        revoke(self.project, ENTRY + NET, "sam-sample", "made-up reason", identity=SAM)
        self.assertEqual(ce.statuses(self.state())[0].status, ledger.REVOKED)

    def test_the_command_shows_old_and_new_and_signs(self):
        self.typed("MET-0101", description=GOOD_TEXT)
        out = io.StringIO()
        with mock.patch.object(sign, "Project", lambda: self.project), \
                mock.patch.object(sys, "argv", ["sign.py", "sign", "--catalog", "MET-0101", "--signer", "sam-sample", "--dry-run"]), \
                contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            sign.main()
        self.assertIn(GOOD_TEXT, out.getvalue())
        self.assertIn("in the catalog now:", out.getvalue())
        self.assertEqual(self.entries(), [])


class Statuses(EntryProject):
    def test_each_status(self):
        self.sign_entry()
        old = ce.load(self.project).catalog.metrics[NET]["description"]
        self.assertEqual(self.held()[0].status, rules.FAILED)
        self.written(log.WRITTEN, old, GOOD_TEXT)
        self.assertIn("written after the newest read", self.entry_status().reason)
        self.metric(1, description=GOOD_TEXT.replace(". ", ".  \n"))        # spacing only
        self.stamp()
        self.assertEqual(self.entry_status().status, ce.IN_CATALOG)
        self.assertEqual(self.held()[0].status, rules.PASSED)
        self.metric(1, description="Someone wrote this in the catalog.")
        self.assertEqual(self.entry_status().status, ce.CHANGED_IN_CATALOG)
        self.assertIn("changed in the catalog", self.held()[0].reasons[0])
        self.metric(1, description=None, withheld={"description": "a person is inside it"})
        self.assertEqual(self.entry_status().status, ce.NOT_CHECKED)
        self.metric(1, description=old, withheld={})
        self.written(log.UNDONE, GOOD_TEXT, old)
        self.stamp()
        self.assertEqual(self.entry_status().status, ce.NOT_IN_CATALOG)
        self.assertEqual(self.entry_status().named(ce.TAKEN_OUT), ["description"])

    def test_not_checked_is_never_passed(self):
        self.sign_entry()

        def gone(saved):
            saved["read"]["metrics"] = [m for m in saved["read"]["metrics"] if m["uid"] != NET]
        path = max((self.project.root / "scans" / "catalog").glob("*.json"))
        good = path.read_text(encoding="utf-8")
        self.edit_read(gone)
        self.assertEqual((self.entry_status().status, self.held()[0].status), (ce.NOT_CHECKED, rules.NOT_CHECKED))
        path.write_text(good, encoding="utf-8")
        snapshot = next(self.project.signed_dir.glob("*.json"))
        text = snapshot.read_bytes()
        snapshot.write_bytes(text.replace(b"Total order", b"Altered order"))
        self.assertEqual(self.entry_status().status, ce.NOT_CHECKED)
        snapshot.write_bytes(text)
        self.project.catalog_writes_log.write_text("not json\n", encoding="utf-8")
        self.assertEqual(self.entry_status().status, ce.NOT_CHECKED)
        self.project.catalog_writes_log.unlink()
        self.ledger_break()
        self.assertEqual(self.held()[0].status, rules.NOT_CHECKED)

    def ledger_break(self):
        path = self.project.root / "governance" / "signoffs.jsonl"
        entry = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**entry, "prev": "sha256:" + "0" * 63 + "1"}) + "\n", encoding="utf-8")

    def test_nothing_signed_adds_no_line_and_findings_repeat_no_text(self):
        self.assertEqual(self.held(), [])
        self.sign_entry()
        text = json.dumps([vars(f) if hasattr(f, "__dict__") else str(f) for f in self.held()], default=str)
        self.assertNotIn(GOOD_TEXT, text)
        lines = " ".join(ce.report(self.project).lines)
        self.assertIn("1 not in the catalog yet", lines)


@needs_dbt_state
class FromDbt(TempProject):
    """The FEC demo's own two examples (docs/plans/catalog_writes.md, section 13), signed by the listed signer in a throwaway copy."""

    def setUp(self):
        super().setUp()
        import scan_catalog
        from tests.support import ROOT
        copy_fec_model(self.project.root)
        shutil.copytree(ROOT / "fixtures" / "catalog", self.project.root / "fixtures" / "catalog")
        shutil.copy2(ROOT / ".gitignore", self.project.root / ".gitignore")
        import subprocess
        subprocess.run(["git", "init", "-q", str(self.project.root)], check=True, capture_output=True, timeout=60)
        settings_edit.set_value(self.project.settings, "model_source.folders", [
            {"folder": "powerbi/FEC.SemanticModel", "sensitivity": "public", "owner": SIGNER}])
        path = self.project.root / "fixtures" / "catalog" / "contoso" / "openmetadata" / "metrics.json"
        answers = json.loads(path.read_text(encoding="utf-8"))       # as the catalog was before the owner's real run (C8e)
        metrics = {(m.get("extension") or {}).get("metricId"): m for page in answers["answers"] for m in page["data"]}
        metrics["MET-0003"]["description"] = "Candidates."
        del metrics["MET-0004"]["extension"]["denominator"]
        path.write_text(json.dumps(answers), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(scan_catalog.main(["--read"], project=self.project), 0)

    def test_the_two_fec_examples(self):
        with self.assertRaises(ce.EntryError) as caught:
            ce.prepare(ce.load(self.project), "MET-0003", ["description"], "dbt:candidates_targeted")
        self.assertIn("isn't signed now", str(caught.exception))
        self.sign_everything()
        ce.prepare(ce.load(self.project), "MET-0003", ["description"], "dbt:candidates_targeted")
        ce.prepare(ce.load(self.project), "MET-0004", ["denominator"], "dbt:share_of_spending_opposing")
        with self.assertRaises(ce.EntryError):
            ce.prepare(ce.load(self.project), "MET-0004", ["exclusion_rules"], "dbt:share_of_spending_opposing")
        plan = plan_catalog(self.project, ["MET-0003", "MET-0004"], SIGNER, identity=IDENTITY)
        self.assertTrue(plan.ok, [(c.problems, c.not_checked) for c in plan.checks] + plan.problems)
        commit(plan)
        found = {s.label.split(" ")[0]: s for s in ce.statuses(ce.load(self.project))}
        self.assertEqual({k: (s.status, s.notes) for k, s in found.items()},
                         {"MET-0003": (ce.NOT_IN_CATALOG, []), "MET-0004": (ce.NOT_IN_CATALOG, [])})
        revoke(self.project, "metric:candidates_targeted", SIGNER, "made-up reason", identity=IDENTITY)
        found = {s.label.split(" ")[0]: s for s in ce.statuses(ce.load(self.project))}
        self.assertEqual(found["MET-0003"].notes, ["description: its source changed since signing"])
        self.assertEqual(found["MET-0003"].status, ce.NOT_IN_CATALOG)

    def test_without_a_manifest_the_level_is_not_checked(self):
        self.sign_everything()
        self.project.manifest.unlink()
        with self.assertRaises(ce.EntryError):
            ce.prepare(ce.load(self.project), "MET-0003", ["description"], "dbt:candidates_targeted")


if __name__ == "__main__":
    unittest.main()
