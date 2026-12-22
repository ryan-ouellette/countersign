"""Writing signed entries into the catalog and undoing it (Connectors C8d, commit 2), against a made-up OpenMetadata that remembers.
Every test runs in a throwaway project with the network blocked and a made-up token."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import unittest
from unittest import mock

from tests.test_catalog_entries import AVERAGE, ENTRY, GOOD_TEXT, NET, OTHER_TEXT, EntryProject, acting_as
from tests.fake_openmetadata import FAKE_ENV, NOW, WRITER_ENV, FakeOpenMetadata, RememberingOpenMetadata, make_token, network_blocked
from tests.test_model_signing import ALEX, SAM

import apply_catalog
import scan_catalog
from countersign_core import catalog_entries as ce, catalog_write_log as log, catalog_writes as cw, ledger, settings_edit
from countersign_core.catalog_openmetadata_write import CannotPatch, patch
from countersign_core.signing import revoke
from countersign_core.status import build_status

LEFT_ALONE = "Text the catalog was given by somebody else."


class WriteProject(EntryProject):
    def setUp(self):
        super().setUp()
        self.fake = RememberingOpenMetadata()

    def env(self):
        soon = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=5)
        return WRITER_ENV | {"OPENMETADATA_WRITE_JWT": make_token(soon, "countersign-writer", "countersign-writer@contoso.example")}

    def apply(self, *argv, typed=None, who=SAM, tty=True):
        """apply_catalog.py, with what the person types when asked for the count."""
        out, stdin = io.StringIO(), mock.Mock(isatty=lambda: tty)
        ask = mock.Mock(return_value="" if typed is None else str(typed))
        with network_blocked(), acting_as(cw, who), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch("sys.stdin", stdin), mock.patch("builtins.input", ask):
            code = apply_catalog.main(list(argv), project=self.project, transport=self.fake, env=self.env(),
                                      clock=mock.Mock(sleep=lambda s: None), now=self.tick())
        return code, out.getvalue()

    def reread(self):
        self.stamp(self.fake.metrics)

    def write_both(self):
        """MET-0101's description and MET-0103's denominator, signed."""
        self.sign_entry("MET-0101")
        self.sign_entry("MET-0103", denominator="Completed orders")

    def lines(self):
        return log.read_log(self.project)[0]

    def text(self, uid=NET):
        return self.fake.metrics[uid].get("description")

    def held(self, uid, attribute):
        value = self.fake.metrics[uid]
        for part in self.state().field_name(attribute).split("."):
            value = value.get(part) if isinstance(value, dict) else None
        return value


class DryRun(WriteProject):
    def test_a_dry_run_sends_nothing_and_shows_old_and_new(self):
        old = self.text()
        self.write_both()
        code, out = self.apply()
        self.assertEqual(code, 0, out)
        for said in ("DRY RUN, nothing is sent", f"- {old}", f"+ {GOOD_TEXT}", "- (empty)", "2 metrics, 2 fields.",
                     "Countersign never sets one", "To write: python scripts/apply_catalog.py --write"):
            self.assertIn(said, out)
        self.assertEqual((self.fake.requests, self.lines(), cw.backups(self.project)), ([], [], []))

    def test_filters(self):
        self.write_both()
        self.assertIn("1 metric, 1 field.", self.apply("--item", "MET-0103")[1])
        self.assertIn("1 more not in this run", self.apply("--limit", "1")[1])
        code, out = self.apply("--item", "MET-9999")
        self.assertEqual((code, "no metric with" in out), (1, True))
        self.assertEqual(self.apply("--include", "MET-0101")[0], 1)          # nothing was changed or undone there

    def test_nothing_signed_nothing_to_write(self):
        self.typed("MET-0101", description=GOOD_TEXT)
        code, out = self.apply("--write", typed=1)
        self.assertEqual(code, 0)
        self.assertIn("Nothing to write", out)
        self.assertEqual(self.fake.requests, [])


class Writing(WriteProject):
    def test_a_write_and_what_it_leaves(self):
        old = self.text()
        self.write_both()
        before = len(self.entries())
        statuses = {k: m.get("entityStatus") for k, m in self.fake.metrics.items()}
        code, out = self.apply("--write", typed=2)
        self.assertEqual(code, 0, out)
        self.assertEqual((self.text(), self.held(AVERAGE, "denominator")), (GOOD_TEXT, "Completed orders"))
        self.assertEqual({k: m.get("entityStatus") for k, m in self.fake.metrics.items()}, statuses)
        self.assertEqual(self.fake.calls, ["version", "whoami", "permissions", *["metricById", "patchMetric", "metricById"] * 2])
        self.assertIn("(unchanged)", out)
        self.assertIn("Metric endings: none is out of date", out)
        self.assertIn("Submit for approval in the catalog by hand: MET-0103.", out)      # MET-0101 is approved already
        self.assertEqual(len(self.entries()), before)
        written = self.lines()
        self.assertEqual([e["event"] for e in written], ["written", "written"])
        self.assertEqual(written[0]["items"][0]["fields"], {"description": [log.value_sha(old), log.value_sha(GOOD_TEXT)]})
        self.assertEqual(self.entry_status().status, ce.NOT_CHECKED)           # until the catalog is read again
        self.reread()
        self.assertEqual({self.entry_status(u).status for u in (NET, AVERAGE)}, {ce.IN_CATALOG})
        self.assertIn("Already right: 2 fields.", self.apply()[1])
        saved = json.loads(next(self.project.catalog_backups_dir.glob("*.json")).read_text(encoding="utf-8"))
        self.assertEqual(saved["items"], [{"metric": NET, "before": {"description": old}},
                                          {"metric": AVERAGE, "before": {"denominator": None}}])

    def test_the_log_holds_ids_and_hashes_only(self):
        self.write_both()
        self.apply("--write", typed=2)
        text = self.project.catalog_writes_log.read_text(encoding="utf-8")
        for secret in (GOOD_TEXT, "Completed", "Net revenue", "net_revenue", "Sample", "Approved"):
            self.assertNotIn(secret, text)

    def test_the_wrong_count_or_no_terminal_sends_nothing(self):
        self.write_both()
        for typed, tty in ((1, True), ("", True), ("yes", True), (2, False)):
            code, out = self.apply("--write", typed=typed, tty=tty)
            self.assertEqual(code, 1, out)
        self.assertEqual((self.fake.requests, self.lines()), ([], []))

    def test_a_metric_that_moved_is_refused_and_the_other_written(self):
        moves = {"description": lambda m: m.update(description=LEFT_ALONE), "version": lambda m: m.update(version=9.9),
                 "status": lambda m: m.update(entityStatus="In Review"),
                 "another field": lambda m: m.update(unitOfMeasurement="COUNT"),
                 "a person inside": lambda m: m.update(description="Ask jordan.sample" + "@" + "contoso.example.")}
        self.write_both()
        for name, move in moves.items():
            with self.subTest(name):
                self.fake = RememberingOpenMetadata()
                move(self.fake.metrics[NET])
                now = self.text()
                self.project.catalog_writes_log.unlink(missing_ok=True)
                code, out = self.apply("--write", typed=2)
                self.assertEqual(code, 1)
                self.assertEqual(self.text(), now)
                self.assertEqual(self.held(AVERAGE, "denominator"), "Completed orders")
                self.assertNotIn(LEFT_ALONE, out)
                self.assertNotIn("jordan", out)
                self.assertEqual([e["event"] for e in self.lines()], ["refused", "written"])

    def test_a_metric_that_is_gone(self):
        self.write_both()
        del self.fake.metrics[NET]
        code, out = self.apply("--write", typed=2)
        self.assertEqual(code, 1)
        self.assertIn("isn't in the catalog any more", out)
        self.assertNotIn(NET, self.fake.metrics)

    def test_a_timeout_is_read_back_and_never_sent_again(self):
        for step, event, code in (("timeout_after", "written", 0), ("not_json", "written", 0), ("timeout", "refused", 1), (500, "refused", 1)):
            with self.subTest(step=step):
                self.project.catalog_writes_log.unlink(missing_ok=True)
                if not self.entries():
                    self.sign_entry("MET-0101")
                self.fake = RememberingOpenMetadata({"patchMetric": [step]})
                found, out = self.apply("--write", typed=1)
                self.assertEqual(found, code, out)
                self.assertEqual(self.fake.calls.count("patchMetric"), 1)
                self.assertEqual([e["event"] for e in self.lines()], [event])

    def test_not_known_stops_the_run(self):
        self.write_both()
        self.fake = RememberingOpenMetadata({"patchMetric": ["timeout_after"], "metricById": ["ok", 403]})
        code, out = self.apply("--write", typed=2)
        self.assertEqual(code, 1)
        self.assertIn("not known", out)
        self.assertIn("1 metric not reached", out)
        self.assertEqual([e["event"] for e in self.lines()], ["not_known"])
        self.assertEqual(self.fake.calls.count("patchMetric"), 1)
        self.reread()                                                       # it did happen, and the next read shows it
        self.assertEqual(self.entry_status().status, ce.IN_CATALOG)

    def test_a_refusal_by_the_catalog_stops_and_repeats_nothing_of_its_answer(self):
        self.write_both()
        for status in (400, 403, 409, 412, 429, 401):
            self.fake = RememberingOpenMetadata({"patchMetric": [status]})
            code, out = self.apply("--write", typed=2)
            self.assertEqual((code, self.fake.calls.count("patchMetric")), (1, 1), status)
            for planted in ("Jordan", "Planted"):
                self.assertNotIn(planted, out)

    def test_connection_lost_between_two_metrics(self):
        self.write_both()
        self.fake = RememberingOpenMetadata({"metricById": ["ok", "ok", "refused"]})
        code, out = self.apply("--write", typed=2)
        self.assertEqual(code, 1)
        self.assertEqual([e["event"] for e in self.lines()], ["written", "refused"])
        self.assertEqual(self.text(), GOOD_TEXT)

    def test_the_catalog_stores_something_else(self):
        self.sign_entry("MET-0101")
        self.fake = RememberingOpenMetadata(after_write=lambda m: m.update(description=m["description"] + " Trimmed"))
        code, out = self.apply("--write", typed=1)
        self.assertEqual(code, 1)
        self.assertIn("not as signed", out)
        self.reread()
        self.assertEqual(self.entry_status().status, ce.NOT_IN_CATALOG)

    def test_a_status_the_catalog_changed_by_itself_is_a_note(self):
        self.sign_entry("MET-0101")
        self.fake = RememberingOpenMetadata(after_write=lambda m: m.update(entityStatus="In Review"))
        code, out = self.apply("--write", typed=1)
        self.assertEqual(code, 0, out)
        self.assertIn("the catalog changed it from Approved to In Review by itself", out)

    def test_only_a_current_signature_is_written(self):
        self.sign_entry("MET-0101")
        self.typed("MET-0101", description=OTHER_TEXT)                        # edited after signing: the signed text is what counts
        self.assertIn(GOOD_TEXT, self.apply()[1])
        self.assertNotIn(OTHER_TEXT, self.apply()[1])
        rubric = self.project.rubric
        good = rubric.read_text(encoding="utf-8")
        rubric.write_text(good.replace("version: 1", "version: 2", 1), encoding="utf-8")
        self.assertIn("sign it again", self.apply()[1])
        rubric.write_text(good, encoding="utf-8")
        snapshot = next(self.project.signed_dir.glob("*.json"))
        text = snapshot.read_bytes()
        snapshot.write_bytes(text.replace(b"Total order", b"Altered order"))
        self.assertIn("not checked", self.apply("--write", typed=1)[1])
        snapshot.write_bytes(text)
        revoke(self.project, ENTRY + NET, "sam-sample", "made-up reason", identity=SAM)
        self.assertIn("revoked", self.apply("--item", "MET-0101")[1])
        self.assertEqual(self.apply("--write", typed=1)[0], 0)
        self.assertEqual(self.fake.requests, [])

    def test_what_stops_everything_before_a_call(self):
        self.sign_entry("MET-0101")
        path = max((self.project.root / "scans" / "catalog").glob("*.json"))
        good, settings = path.read_text(encoding="utf-8"), self.project.settings.read_text(encoding="utf-8")
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=9)).strftime("%Y-%m-%dT%H:%M:%SZ")
        cases = {
            "enabled is false": lambda: self.set("catalog.writeback.enabled", False),
            "level is internal": lambda: self.set("catalog.sensitivity", "internal"),
            "are partial": lambda: self.edit_read(lambda s: s["parts"].update(metrics={"state": "partial", "why": "made up"})),
            "not checked": lambda: self.edit_read(lambda s: s.update(finished_at=old))}
        for said, change in cases.items():
            with self.subTest(said):
                change()
                code, out = self.apply("--write", typed=1)
                self.assertEqual(code, 1)
                self.assertIn(said, out)
                path.write_text(good, encoding="utf-8")
                self.project.settings.write_text(settings, encoding="utf-8")
        with mock.patch.object(ce.pbi_links, "stand_in_accepted", return_value=False):
            self.assertIn("made-up catalog", self.apply("--write", typed=1)[1])
        self.assertEqual(self.fake.requests, [])
        self.assertEqual(self.text(), RememberingOpenMetadata().metrics[NET]["description"])

    def test_someone_elses_entry(self):
        self.sign_entry("MET-0101")
        settings_edit.set_value(self.project.settings, "signing.allowed_roles", ["Business Owner", "Product Owner"])
        code, out = self.apply("--write", typed=1, who=ALEX)
        self.assertIn("you didn't sign it and don't own", out)
        self.assertEqual(self.fake.requests, [])

    def test_a_change_while_the_person_reads(self):
        self.sign_entry("MET-0101")
        plan = cw.plan_write(self.project, identity=SAM)
        self.sign_entry("MET-0103", denominator="Completed orders")
        with self.assertRaises(cw.WritesError) as caught:
            cw.run(plan, 1, mock.Mock(side_effect=AssertionError))
        self.assertIn("ledger changed", str(caught.exception))
        self.assertEqual([e["event"] for e in self.lines()], ["refused"])

    def test_a_backup_that_isnt_git_ignored_writes_nothing(self):
        self.sign_entry("MET-0101")
        (self.project.root / ".gitignore").write_text("scans/\ndrafts/\n", encoding="utf-8")
        code, out = self.apply("--write", typed=1)
        self.assertEqual(code, 1)
        self.assertIn("not git-ignored", out)
        self.assertNotIn("patchMetric", self.fake.calls)

    def test_a_bot_with_other_rights_writes_nothing(self):
        from tests.fake_openmetadata import permissions
        self.sign_entry("MET-0101")
        self.fake = RememberingOpenMetadata(rights=permissions(("Create", "EditDescription", "EditCustomFields", "Delete")))
        code, out = self.apply("--write", typed=1)
        self.assertEqual((code, "patchMetric" in self.fake.calls, self.lines()), (1, False, []), out)


class AfterALiveRead(WriteProject):
    """The way the owner runs it: adapter openmetadata, a live read, a write, a live read."""

    def live_read(self, now):
        from tests.fake_openmetadata import without_ci
        lists = {"metrics": [{"data": list(self.fake.metrics.values()), "paging": {"total": len(self.fake.metrics)}}]}
        out = io.StringIO()
        with network_blocked(), without_ci(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = scan_catalog.main(["--read", "--live"], project=self.project, transport=FakeOpenMetadata(lists=lists), env=FAKE_ENV,
                                     clock=mock.Mock(sleep=lambda s: None), now=now)
        self.assertEqual(code, 0, out.getvalue())

    def test_read_write_read(self):
        self.set("adapters.governance_catalog", "openmetadata")
        at = NOW + dt.timedelta(minutes=5)
        self.live_read(NOW)
        real = ce.pbi_links.load_catalog
        with mock.patch.object(ce.pbi_links, "load_catalog", lambda project, now=None: real(project, now or at)), \
                mock.patch.object(ce.pbi_links, "stand_in_accepted", return_value=False):       # nothing here is made-up data to it
            self.sign_entry("MET-0101")
            self.sign_entry("MET-0103", denominator="Completed orders")
            self.time = at
            code, out = self.apply("--write", typed=2)
            self.assertEqual(code, 0, out)
            self.assertIn("adapter openmetadata", out)
            self.live_read(NOW + dt.timedelta(minutes=30))
            at = NOW + dt.timedelta(minutes=40)
            self.assertEqual({self.entry_status(u).status for u in (NET, AVERAGE)}, {ce.IN_CATALOG})


class Undoing(WriteProject):
    def setUp(self):
        super().setUp()
        self.old = self.text()
        self.write_both()
        code, out = self.apply("--write", typed=2)
        self.assertEqual(code, 0, out)
        self.backup = cw.backups(self.project)[0].backup_id

    def test_undo_puts_back_and_isnt_written_again_without_include(self):
        code, out = self.apply("--undo", self.backup)
        self.assertIn("written after the newest read", out)
        self.reread()
        entries, metrics = len(self.entries()), set(self.fake.metrics)
        code, out = self.apply("--undo", self.backup)
        self.assertEqual((code, "DRY RUN" in out, f"--undo {self.backup} --write" in out), (0, True, True))
        code, out = self.apply("--undo", self.backup, "--write", typed=2)
        self.assertEqual(code, 0, out)
        self.assertEqual((self.text(), self.held(AVERAGE, "denominator")), (self.old, None))
        self.assertEqual((len(self.entries()), set(self.fake.metrics)), (entries, metrics))
        self.assertEqual([(e["event"], e.get("undoes")) for e in self.lines()][2:], [("undone", self.backup)] * 2)
        self.reread()
        self.assertEqual(self.entry_status().status, ce.NOT_IN_CATALOG)
        self.assertIn("undone before", self.apply()[1])
        code, out = self.apply("--write", "--include", "MET-0101", typed=1)
        self.assertEqual((code, self.text()), (0, GOOD_TEXT), out)

    def test_undo_of_one_metric(self):
        self.reread()
        code, out = self.apply("--undo", self.backup, "--item", "MET-0103", "--write", typed=1)
        self.assertEqual(code, 0, out)
        self.assertEqual((self.text(), self.held(AVERAGE, "denominator")), (GOOD_TEXT, None))

    def test_a_field_someone_changed_since_is_left_alone_and_never_overwritten(self):
        self.fake.metrics[NET].update(description=LEFT_ALONE, version=5.0)
        self.reread()
        out = self.apply("--undo", self.backup, "--item", "MET-0101")[1]
        self.assertIn("no longer what that write put there", out)
        self.assertEqual(self.entry_status().status, ce.CHANGED_IN_CATALOG)
        code, out = self.apply("--write", typed=1)
        self.assertIn("someone changed it in the catalog", out)
        self.assertEqual(self.text(), LEFT_ALONE)
        self.assertEqual(self.apply("--write", "--include", "MET-0101", typed=1)[0], 0)
        self.assertEqual(self.text(), GOOD_TEXT)

    def test_backups_are_listed_kept_and_checked(self):
        self.assertIn(self.backup, self.apply("--backups")[1])
        self.assertEqual(self.apply("--undo", "20200101T000000Z")[0], 1)
        path = self.project.catalog_backups_dir / f"{self.backup}.json"
        path.write_text(path.read_text(encoding="utf-8").replace('"denominator"', '"entityStatus"'), encoding="utf-8")
        self.reread()
        self.assertIn("damaged", self.apply("--undo", self.backup)[1])
        self.set("catalog.writeback.keep_backups", 1)
        self.fake.metrics[NET].update(description=LEFT_ALONE, version=5.0)
        self.reread()
        self.apply("--write", "--include", "MET-0101", typed=1)
        found = [b.backup_id for b in cw.backups(self.project)]
        self.assertEqual(len(found), 1)
        self.assertGreater(found[0], self.backup)

    def test_the_status_screen_and_the_exposure_report(self):
        import ai_exposure_report
        self.reread()
        status = build_status(self.project)
        self.assertIn("2 signed and in the catalog", status.catalog_entries[0])
        self.assertTrue(status.last_catalog_write)
        self.assertNotIn(GOOD_TEXT, " ".join(ai_exposure_report.catalog_writes_section(self.project)))
        self.assertIn("Writes: **", " ".join(ai_exposure_report.catalog_writes_section(self.project)))


class Patches(unittest.TestCase):
    PATHS = {"description": "/description", "denominator": "/extension/denominator"}

    @staticmethod
    def change(attribute="description", after="New", field=None):
        return cw.FieldChange(attribute, field or {"description": "description", "denominator": "extension.denominator"}[attribute], None, after)

    def test_tests_come_first_and_empty_fields_are_added(self):
        found = patch([self.change(), self.change("denominator", "orders")], self.PATHS, {"description": "Old", "extension": {}})
        self.assertEqual(found, [{"op": "test", "path": "/description", "value": "Old"},
                                 {"op": "replace", "path": "/description", "value": "New"},
                                 {"op": "add", "path": "/extension/denominator", "value": "orders"}])

    def test_what_is_refused(self):
        for changes, answer, undo in (([self.change("denominator")], {"description": "Old"}, False),          # no extension at all
                                      ([self.change(after=None)], {"description": "Old"}, False),              # emptied outside an undo
                                      ([self.change(field="entityStatus")], {"description": "Old"}, False),
                                      ([self.change("denominator")], {"extension": {"denominator": ["a"]}}, False)):
            with self.assertRaises(CannotPatch):
                patch(changes, self.PATHS, answer, undo)
        self.assertEqual(patch([self.change(after=None)], self.PATHS, {"description": "Old"}, True)[-1], {"op": "remove", "path": "/description"})


if __name__ == "__main__":
    unittest.main()
