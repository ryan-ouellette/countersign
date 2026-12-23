"""New catalog metrics from measures (Connectors C8d, commit 3): the match check, shells, making the metric, and the status the catalog
gives it, which is never shown as a person's approval. Every test runs in a throwaway project with the network blocked."""

from __future__ import annotations

import datetime as dt
import json
import unittest

import yaml

from tests.test_catalog_entries import NET
from tests.test_catalog_writes import WriteProject
from tests.fake_openmetadata import NEW_ID, RememberingOpenMetadata
from tests.test_model_signing import ALEX, SAM

from countersign_core import catalog_default as default, catalog_entries as ce, catalog_entry, catalog_rules as R, catalog_shells as S
from countersign_core import catalog_store, catalog_write_log as log, catalog_writes as cw, ledger, metric_match as M, rules, snapshots
from countersign_core.catalog_openmetadata_write import CannotPatch, create_body
from countersign_core.signing import BatchFilters, commit, commit_batch, plan_batch, plan_catalog, revoke

MEASURE = "pbi:contoso-sales:measure:Sales:Average Net Order Value"
TAG = "0c0a0000-0000-4000-8000-000000000109"
SHELL = f"catalogshell:contoso-sales:{TAG}"
TEXT = "Average amount of one order after returns, in US dollars. Orders that were cancelled before shipping are not counted."
PROBLEM = "Approved by catalog default, nobody signed off"
BLOCK = f"""
	/// {TEXT}
	measure 'Average Net Order Value' = AVERAGE(Sales[Amount]) // a note to myself
		formatString: \\$#,0.00
		displayFolder: Revenue
		lineageTag: {TAG}

"""


class Matching(unittest.TestCase):
    METRICS = {
        "a": {"display_name": "Total independent expenditures", "name": "x_a", "attributes": {}},
        "b": {"display_name": "Net revenue", "name": "net_revenue", "attributes": {}},
        "c": {"display_name": "Money in", "name": "money_in", "attributes": {
            "calculation_type": "SUM", "unit": "DOLLARS", "methodology": "SELECT SUM(return_amount) FROM sales"}},
        "d": {"display_name": None, "name": None, "withheld": {"name": "a person", "display_name": "a person"}, "attributes": {}}}

    def test_same_names_ignore_capitals_spaces_and_underscores(self):
        for name in ("Net Revenue", "net_revenue", "NetRevenue", " NET  revenue "):
            self.assertEqual(M.match([name], M.Measured(), self.METRICS).same, ["b"], name)

    def test_half_of_the_longer_names_words(self):
        found = M.match(["Independent Expenditures Supporting"], M.Measured(), self.METRICS)
        self.assertEqual((found.same, found.near["a"]), ([], "2 of 3 words"))
        self.assertNotIn("a", M.match(["Independent Spending Supporting Someone"], M.Measured(), self.METRICS).near)

    def test_the_same_calculation_unit_and_column(self):
        measured = M.Measured("SUM", "dollars", frozenset({"ReturnAmount"}))
        self.assertEqual(M.match(["Refunds"], measured, self.METRICS).near["c"], M.SAME_CALCULATION)
        for other in (M.Measured("COUNT", "dollars", frozenset({"ReturnAmount"})), M.Measured("SUM", "a percentage", frozenset({"ReturnAmount"})),
                      M.Measured("SUM", "dollars", frozenset({"Cost"})), M.Measured("SUM", "dollars"), M.Measured()):
            self.assertNotIn("c", M.match(["Refunds"], other, self.METRICS).near)

    def test_a_withheld_name_has_to_be_looked_at(self):
        self.assertIn("d", M.match(["Refunds"], M.Measured(), self.METRICS).near)


class ShellProject(WriteProject):
    """The made-up model with one more measure, whose description is signed, and no metric for it in the catalog."""

    def setUp(self):
        super().setUp()
        self.edit_model("\tmeasure 'Order Count'", BLOCK.strip("\n") + "\n\n\tmeasure 'Order Count'")
        self.sign(MEASURE, from_model=True)

    def prepare(self, *turned_down):
        return S.prepare(self.state(), MEASURE, list(turned_down or ("MET-0103",)))

    def sign_shell(self, **changes):
        done = self.prepare()
        if changes:
            data = yaml.safe_load(done.path.read_text(encoding="utf-8")) | changes
            done.path.write_text(yaml.safe_dump(data), encoding="utf-8")
        plan = plan_catalog(self.project, [MEASURE], "sam-sample", identity=SAM)
        self.assertTrue(plan.ok, self.why(plan))
        return commit(plan)[0]

    def make(self, status="Approved", **fake):
        self.fake = RememberingOpenMetadata(new_status=status, **fake)
        self.sign_shell()
        return self.apply("--write", typed=1)

    def shell_status(self):
        return next(s for s in S.statuses(self.state()) if s.item == SHELL)

    def reread(self):
        """The next saved read, carrying over what the one before saw, as scan_catalog.py does."""
        path = max((self.project.root / "scans" / "catalog").glob("*.json"))
        previous = json.loads(path.read_text(encoding="utf-8"))
        for uid in set(self.fake.metrics) - {m["uid"] for m in previous["read"]["metrics"]}:
            self.edit_read(lambda saved: saved["read"]["metrics"].append({"uid": uid, "models": [], "terms": []}))
        self.stamp(self.fake.metrics)

        def carry(saved):
            saved["started_at"] = saved["finished_at"]
            saved.pop("created", None)
            saved["counts"]["metrics_certified"] = sum(1 for m in saved["read"]["metrics"] if m["certified"])
            saved["counts"].pop("metrics_not_approved", None)
            default.carry(self.project, saved, previous)
        self.edit_read(carry)

    def set_status(self, word):
        self.fake.metrics[NEW_ID]["entityStatus"] = word
        self.reread()

    def saved(self):
        return catalog_store.latest_for(self.project, "fixture")

    def status_line(self):
        report = R.run(self.project, entries=S.signed_facts(self.project))
        return next(f for f in report.findings if f.rule_id == R.STATUS and "Average net order value" in f.subject)


class MatchAndShell(ShellProject):
    def test_match_lists_measures_with_no_signed_metric(self):
        code, out = self.review("match", "--model", "Contoso-Sales")
        self.assertEqual(code, 0, out)
        for said in ("SAME NAME  MET-0101 Net revenue (Approved)", "Next: sign the link. A new metric is refused.",
                     "NEAR       MET-0103 Average order value (In Review): 3 of 4 words", '--not MET-0103', "Compared with 13 metrics in read"):
            self.assertIn(said, out)
        self.assertNotIn("jordan", out.lower())
        self.assertNotIn("_Rows", out)                                 # a supporting measure needs no metric
        self.sign_link("pbi:contoso-sales:measure:Sales:Net Revenue", "MET-0101")
        self.assertNotIn("SAME NAME", self.review("match")[1])
        self.assertEqual(self.review("match", "--model", "nope")[0], 1)

    def test_a_near_match_must_be_turned_down_by_name(self):
        code, out = self.review("shell", MEASURE)
        self.assertEqual(code, 1)
        self.assertIn("near a metric that nobody turned down: MET-0103", out)
        self.assertFalse(self.project.catalog_drafts_dir.exists())
        code, out = self.review("shell", MEASURE, "--not", "MET-0103", "MET-0106")
        self.assertEqual(code, 0, out)
        self.assertIn("MET-0106 Return rate isn't a near match", out)
        self.assertIn("turned down:  MET-0103 Average order value", out)

    def test_the_same_name_refuses_a_shell(self):
        measure = "pbi:contoso-sales:measure:Sales:Net Revenue"
        code, out = self.review("shell", measure, "--not", "MET-0101", "MET-0103")
        self.assertEqual((code, "a metric with this name already: MET-0101" in out), (1, True), out)
        done = self.prepare()                                          # nor can the file be given a taken name afterwards
        data = yaml.safe_load(done.path.read_text(encoding="utf-8")) | {"display_name": "Return Rate"}
        done.path.write_text(yaml.safe_dump(data), encoding="utf-8")
        self.assertIn("a metric with this name already: MET-0106", "; ".join(S.to_sign(self.state(), MEASURE).problems))

    def test_what_a_shell_holds(self):
        entry = self.sign_shell()
        self.assertEqual((entry["item"], entry["kind"], entry["schema"]), (SHELL, "catalog_shell", 3))
        signed = snapshots.read_snapshot(self.project, entry["fingerprint"])
        self.assertEqual({a: f["value"] for a, f in signed["fields"].items()}, {
            "name": "average_net_order_value", "display_name": "Average net order value", "description": TEXT,
            "calculation_type": "AVERAGE", "unit": "DOLLARS", "methodology": "AVERAGE(Sales[Amount])"})     # no comment
        self.assertEqual({signed["fields"][a]["from"] for a in ("calculation_type", "unit", "methodology")}, {"formula"})
        self.assertEqual([self.state().catalog.metrics[u]["display_id"] for u in signed["turned_down"]], ["MET-0103"])
        self.intact()
        self.assertEqual(self.shell_status().status, S.NOT_CREATED)

    def test_a_read_that_could_hide_a_metric_makes_no_shell(self):
        for change, why in ((lambda s: s.update(complete=False), "incomplete"),
                            (lambda s: s.update(finished_at="2026-01-01T00:00:00Z"), "old")):
            with self.subTest(why=why):
                path = max((self.project.root / "scans" / "catalog").glob("*.json"))
                kept = path.read_bytes()
                self.edit_read(change)
                for argv in (("match",), ("shell", MEASURE, "--not", "MET-0103")):
                    code, out = self.review(*argv)
                    self.assertEqual(code, 1)
                    self.assertIn("ot checked", out)
                path.write_bytes(kept)

    def test_who_and_what_may_be_signed(self):
        self.prepare()
        plan = plan_catalog(self.project, [MEASURE], "alex-sample", identity=ALEX)
        self.assertIn("only the owner can sign it", self.why(plan))
        revoke(self.project, MEASURE, "sam-sample", "looking again", identity=SAM)
        self.assertIn("isn't signed now", "; ".join(S.to_sign(self.state(), MEASURE).problems))
        plan = plan_catalog(self.project, ["pbi:contoso-sales:measure:Sales:_Rows"], "sam-sample", identity=SAM)
        self.assertFalse(plan.ok)

    def test_batch_revoke_and_reject(self):
        self.prepare()
        filters = BatchFilters("contoso-sales", "catalog-shell")
        batch = plan_batch(self.project, "sam-sample", filters, identity=SAM)
        self.assertEqual([c.item.id for c in batch.plan.checks], [SHELL], batch.plan.problems)
        self.assertEqual(len(commit_batch(batch, reviewed=True, count=1).written), 1)
        self.assertFalse(plan_batch(self.project, "sam-sample", filters, identity=SAM).plan.checks)
        with self.assertRaises(ledger.LedgerError):
            revoke(self.project, SHELL, "alex-sample", "no", identity=ALEX)
        self.assertEqual(revoke(self.project, SHELL, "sam-sample", "no", identity=SAM)["kind"], "catalog_shell")
        self.assertEqual(self.shell_status().status, ledger.REVOKED)
        self.assertIn("Nothing to write", self.apply("--write", typed=1)[1])
        code, out = self.review("reject", MEASURE, "--reason", "not needed")
        self.assertEqual((code, S.prepared(self.state())), (0, []), out)


class Making(ShellProject):
    def test_the_metric_is_made_once_and_its_status_is_a_problem(self):
        code, out = self.make()
        self.assertEqual(code, 1, out)
        self.assertIn("Average net order value: created (no ID yet). Version 0.1.", out)
        self.assertIn(f"PROBLEM: {PROBLEM}. Countersign never sets a status: in the catalog, set it to In Review by hand, then read the "
                      "catalog once while it's In Review.", out)
        self.assertEqual(self.fake.calls, ["version", "whoami", "permissions", "metricByName", "createMetric", "metricById"])
        made = self.fake.metrics[NEW_ID]
        self.assertEqual(made["metricExpression"], {"language": "External", "code": "AVERAGE(Sales[Amount])"})
        sent = json.loads(next(r.body for r in self.fake.requests if r.method == "POST"))
        self.assertEqual(set(sent), {"name", "displayName", "description", "metricType", "unitOfMeasurement", "metricExpression"})
        line = self.lines()[-1]
        self.assertEqual((line["event"], line["items"][0]["metric"], line["items"][0]["status"]), ("created", NEW_ID, "Approved"))
        text = self.project.catalog_writes_log.read_text(encoding="utf-8")
        for secret in ("verage", TEXT[:20], "contoso.example"):
            self.assertNotIn(secret, text)
        self.reread()
        self.assertEqual((self.shell_status().status, self.shell_status().metric), (S.CREATED, NEW_ID))
        self.assertIn("Nothing to write", self.apply("--write", typed=1)[1])                 # never offered again
        self.assertIn("created already", "; ".join(S.to_sign(self.state(), MEASURE).problems))
        with self.assertRaises(ce.EntryError):
            self.prepare()

    def test_a_dry_run_shows_it_and_sends_nothing(self):
        self.sign_shell()
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        for said in ("a NEW metric", "1 new metric.", "near matches turned down: MET-0103", "nobody signed that off"):
            self.assertIn(said, out)
        self.assertEqual(self.fake.requests, [])
        self.assertIn("1 new metric.", self.apply("--item", MEASURE)[1])
        self.assertNotIn("new metric.", self.apply("--item", "MET-0101")[1])

    def test_a_name_taken_since_the_read_is_refused(self):
        self.sign_shell()
        self.fake.metrics[NET]["name"] = "average_net_order_value"
        code, out = self.apply("--write", typed=1)
        self.assertEqual((code, "has a metric with this name now" in out), (1, True), out)
        self.assertNotIn("createMetric", self.fake.calls)

    def test_a_measure_changed_since_signing_is_not_created(self):
        self.sign_shell()
        self.edit_model("AVERAGE(Sales[Amount]) //", "MAX(Sales[Amount]) //")
        code, out = self.apply("--write", typed=1)
        self.assertIn("Left out: 1", out)
        self.assertEqual(self.fake.requests, [])

    def test_no_answer_is_looked_up_and_never_sent_again(self):
        code, out = self.make(script={"createMetric": ["timeout_after"]})
        self.assertIn("created (no ID yet)", out)
        self.assertEqual(self.fake.calls.count("createMetric"), 1)
        self.assertEqual(self.fake.calls[-1], "metricByName")
        self.assertEqual(self.lines()[-1]["items"][0]["metric"], NEW_ID)

    def test_an_unreadable_answer_is_looked_up_too(self):
        self.assertIn("created (no ID yet)", self.make(script={"createMetric": ["not_json"]})[1])

    def test_no_answer_and_no_metric_is_not_known_until_the_next_read(self):
        code, out = self.make(script={"createMetric": ["timeout"]})
        self.assertEqual((code, "not known" in out), (1, True), out)
        self.assertEqual(self.lines()[-1]["event"], "not_known")
        self.assertEqual(self.shell_status().status, S.NOT_CHECKED)
        self.assertIn("Left out: 1", self.apply("--write", typed=1)[1])
        self.assertEqual(self.fake.calls.count("createMetric"), 1)
        self.reread()                                                  # a whole read without it: it never was made
        self.assertEqual(self.shell_status().status, S.NOT_CREATED)

    def test_a_create_that_turned_up_later_is_still_nobodys_approval(self):
        self.make(script={"createMetric": ["timeout"]})
        self.fake.new_status = "Approved"
        self.fake.metrics[NEW_ID] = {**self.fake.metrics[NET], "id": NEW_ID, "name": "average_net_order_value",
                                     "fullyQualifiedName": "average_net_order_value", "displayName": "Average net order value",
                                     "entityStatus": "Approved", "extension": {}}
        self.reread()
        self.assertEqual(self.shell_status().status, S.CREATED)
        self.assertEqual((self.status_line().status, self.status_line().reasons), (rules.FAILED, [PROBLEM]))

    def test_a_refused_create_leaves_nothing(self):
        code, out = self.make(script={"createMetric": [403]})
        self.assertEqual((code, self.lines()[-1]["event"]), (1, "refused"), out)
        self.assertNotIn("Jordan", out)

    def test_undo_never_deletes_the_metric(self):
        self.make()
        self.reread()
        backup = cw.backups(self.project)[0]
        self.assertIn("1 new metric(s), which can't be undone", backup.line)
        code, out = self.apply("--undo", backup.backup_id, "--write", typed=1)
        self.assertIn("Countersign never deletes a metric. To retire it, set it to Deprecated in the catalog, by hand", out)
        self.assertIn(NEW_ID, self.fake.metrics)
        self.assertNotIn("DELETE", {r.method for r in self.fake.requests})

    def test_a_create_and_an_edit_in_one_run(self):
        self.sign_entry("MET-0101")
        self.sign_shell()
        code, out = self.apply("--write", typed=2)
        self.assertIn("1 metric, 1 field; 1 new metric.", out)
        self.assertEqual([e["event"] for e in self.lines()], ["written", "created"])
        self.reread()
        backup = cw.backups(self.project)[0].backup_id
        out = self.apply("--undo", backup, "--write", typed=1)[1]
        self.assertIn("MET-0101 Net revenue: put back", out)
        self.assertIn(NEW_ID, self.fake.metrics)

    def test_the_body_takes_only_what_a_shell_holds(self):
        for bad in ({"status": {"field": "entityStatus", "value": "Approved"}}, {"name": {"field": "owners", "value": "x"}},
                    {"exclusion_rules": {"field": "extension.exclusions", "value": "x"}}):
            with self.assertRaises(CannotPatch):
                create_body(bad)


class DefaultStatus(ShellProject):
    def certified(self):
        return self.saved()["counts"]["metrics_certified"]

    def test_the_problem_stays_until_a_read_sees_it_change(self):
        self.make()
        self.reread()
        others = sum(1 for m in self.saved()["read"]["metrics"] if m["certified"] and m["uid"] != NEW_ID)
        self.assertEqual((self.status_line().status, self.status_line().reasons), (rules.FAILED, [PROBLEM]))
        self.assertEqual(self.certified(), others)
        self.assertIn("not counted as certified", "\n".join(catalog_store.summary_lines(self.saved())))
        self.reread()                                                  # another read of the same status clears nothing
        self.assertEqual(self.status_line().status, rules.FAILED)
        self.set_status("In Review")
        self.assertEqual((self.status_line().status, self.status_line().notes), (rules.PASSED, ["In Review: in_progress"]))
        self.set_status("Approved")
        self.assertEqual(self.status_line().status, rules.PASSED)
        self.assertIn(default.CLEARED_WORDS, self.status_line().notes)
        self.assertEqual(self.certified(), others + 1)
        self.reread()                                                  # each read carries it over
        self.assertEqual(self.status_line().status, rules.PASSED)

    def test_a_change_nobody_read_clears_nothing_and_lost_reads_bring_it_back(self):
        self.make()
        self.reread()
        self.fake.metrics[NEW_ID]["entityStatus"] = "In Review"
        self.fake.metrics[NEW_ID]["entityStatus"] = "Approved"
        self.reread()
        self.assertEqual(self.status_line().status, rules.FAILED)
        self.set_status("In Review")
        self.set_status("Approved")
        self.edit_read(lambda saved: saved.pop("created"))
        self.assertEqual(self.status_line().status, rules.FAILED)

    def test_a_status_not_in_the_map_doesnt_clear_it(self):
        self.make()
        self.set_status("Unprocessed")
        self.assertEqual(self.status_line().status, rules.NOT_CHECKED)
        self.set_status("Approved")
        self.assertEqual(self.status_line().status, rules.FAILED)

    def test_given_in_review_and_approved_with_no_change_seen(self):
        code, out = self.make("In Review")
        self.assertEqual(code, 0, out)
        self.assertIn("Status: In Review, given by the catalog.", out)
        self.assertNotIn("PROBLEM", out)
        self.reread()
        self.assertEqual(self.status_line().status, rules.PASSED)
        before = self.certified()
        self.set_status("Approved")
        self.assertEqual(self.status_line().status, rules.NOT_CHECKED)
        self.assertIn("whether a person or the catalog approved it can't be told", self.status_line().reasons[0])
        self.assertEqual(self.certified(), before)

    def test_a_log_that_cant_be_read_approves_nothing(self):
        self.make()
        self.reread()
        self.project.catalog_writes_log.write_text("not json\n", encoding="utf-8")
        report = R.run(self.project)
        lines = [f for f in report.findings if f.rule_id == R.STATUS and f.notes == [] and "can't be told" in " ".join(f.reasons)]
        self.assertTrue(lines)
        self.assertFalse([f for f in report.findings if f.rule_id == R.STATUS and f.status == rules.PASSED and "Approved" in " ".join(f.notes)])
        self.reread()
        self.assertEqual(self.certified(), 0)

    def test_new_text_on_an_approved_metric_says_nobody_approved_it(self):
        self.sign_entry("MET-0101")
        self.sign_entry("MET-0103", denominator="Completed orders")
        code, out = self.apply("--write", typed=2)
        self.assertEqual(code, 0, out)                                 # a note, not a problem
        self.assertEqual(out.count(default.UNAPPROVED_TEXT), 1)
        self.assertIn(f"Status: Approved (unchanged); {default.UNAPPROVED_TEXT}", out)

    def test_a_metric_somebody_else_made_isnt_covered(self):
        report = R.run(self.project)
        self.assertEqual(next(f for f in report.findings if f.rule_id == R.STATUS and "MET-0101" in f.subject).notes, ["Approved: accepted"])


if __name__ == "__main__":
    unittest.main()
