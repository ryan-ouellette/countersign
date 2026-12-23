"""Saved catalog reads and scan_catalog.py (Connectors C8a, commit 2; docs/plans/catalog.md section 8): the store in the
git-ignored scans/catalog/, pruning, the lock, what changed since the last read (R-063), the command and the Status
screen's Catalog section. All on the made-up catalog in a throwaway project: no network, nothing to AI or the ledger."""

from __future__ import annotations

import contextlib
import copy
import datetime as dt
import io
import json
import os
import time
import unittest
from unittest import mock

from tests.support import ROOT, ScanProject

import scan_catalog
from countersign_core import catalog as C
from countersign_core import catalog_fixture as F
from countersign_core import catalog_store as S
from countersign_core import scan_store, settings_edit
from countersign_core.settings import SettingsError, load_settings

M = lambda n: f"3f2b6c1e-0000-4000-8000-0000000000a{n}"        # the fixture's metric IDs
PEOPLE_TEXT = ("Jordan Sample", "Alex Example", "Taylor Placeholder", "Sales Analytics", "contoso.example\"",
               "9d0c0000-0000-4000-8000", "jordan@")


class CatalogStoreTest(ScanProject):

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = scan_catalog.main(list(argv), project=self.project)
        return code, out.getvalue(), err.getvalue()

    def set(self, key: str, value) -> None:
        settings_edit.set_value(self.project.settings, key, value)

    def source(self, previous: bool = False) -> F.FixtureCatalog:
        folder = self.project.root / F.FIXTURE_DIR
        return F.FixtureCatalog(folder / "previous" if previous else folder, C.config_for(self.project))

    def record(self, previous: bool = False, started: str = "2026-12-18T10:00:00Z", **settings) -> dict:
        read = self.source(previous).read()
        return S.record_of(read, started, started, {"statuses": {}, **settings}, stand_in=True)

    def saved(self, previous: bool = False, started: str = "2026-12-18T10:00:00Z") -> dict:
        record = self.record(previous, started)
        record["changes"] = S.changes_since(record, S.latest_for(self.project, "fixture", record["catalog_key"]))
        S.save(self.project, record)
        return S.load(self.project, record["run_id"])

    @property
    def folder(self):
        return self.project.root / S.CATALOG_DIR

    # ------------------------------------------------------------ the saved form

    def test_a_record_holds_parts_counts_fingerprints_and_its_settings(self):
        r = self.record(statuses={"Approved": "accepted"})
        self.assertTrue(r["complete"])
        self.assertEqual(r["counts"]["metrics"], 13)
        self.assertEqual(set(r["fingerprints"]), {"metrics", "terms", "models"})
        self.assertEqual(len(r["fingerprints"]["metrics"]), 13)
        self.assertEqual(r["settings"], {"statuses": {"Approved": "accepted"}})
        self.assertTrue(r["stand_in"])
        self.assertNotIn("fixture_copy", r)

    def test_the_content_fingerprint_ignores_when_it_ran(self):
        a = self.record(started="2026-12-18T10:00:00Z")
        b = self.record(started="2026-12-19T11:30:00Z")
        self.assertEqual(a["content_fingerprint"], b["content_fingerprint"])
        self.assertNotEqual(a["content_fingerprint"], self.record(previous=True)["content_fingerprint"])

    def test_a_saved_read_keeps_no_person_and_no_withheld_text(self):
        text = json.dumps(self.saved())
        for value in PEOPLE_TEXT:
            self.assertNotIn(value, text)
        self.assertRegex(text, r'"user:[0-9a-f]{12}"')

    # ------------------------------------------------------------ the store

    def test_save_refuses_a_folder_git_doesnt_ignore(self):
        (self.project.root / ".gitignore").write_text("data/\n", encoding="utf-8")
        with self.assertRaises(S.CatalogStoreError) as raised:
            S.save(self.project, self.record())
        self.assertIn("is not git-ignored, so the read was not saved", str(raised.exception))
        self.assertFalse(self.folder.exists())

    def test_save_refuses_a_token_shaped_value(self):
        record = self.record()
        record["read"]["metrics"][0]["description"] = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijk"
        with self.assertRaises(S.CatalogStoreError) as raised:
            S.save(self.project, record)
        self.assertIn("shaped like a bearer token", str(raised.exception))
        self.assertEqual(S.runs(self.project), [])

    def test_a_read_in_the_same_second_still_sorts_after_the_earlier_one(self):
        ids = [self.saved(started="2026-12-18T10:00:00Z")["run_id"] for _ in range(4)]
        self.assertEqual(S.runs(self.project), list(reversed(ids)))
        self.assertTrue(ids[-1].startswith("20261218T100003Z-fixture-"))
        self.assertEqual(S.latest_for(self.project, "fixture")["run_id"], ids[-1])

    def test_runs_load_and_resolve(self):
        first = self.saved(started="2026-12-18T10:00:00Z")
        second = self.saved(started="2026-12-18T11:00:00Z")
        self.assertEqual(S.runs(self.project), [second["run_id"], first["run_id"]])
        self.assertEqual(S.resolve(self.project, first["run_id"][-6:]), first["run_id"])
        self.assertEqual(S.resolve(self.project, second["run_id"]), second["run_id"])
        with self.assertRaises(S.CatalogStoreError):
            S.resolve(self.project, "abcdef")
        self.assertEqual(S.latest_for(self.project, "fixture")["run_id"], second["run_id"])
        self.assertIsNone(S.latest_for(self.project, "openmetadata"))
        self.assertIsNone(S.latest_for(self.project, "fixture", "00000000"))
        self.assertEqual(second["read_format"], S.READ_FORMAT)

    def test_prune_keeps_reads_per_catalog_and_the_newest_complete(self):
        for hour in range(10, 14):
            self.saved(started=f"2026-12-18T{hour}:00:00Z")
        other = self.record(started="2026-12-18T09:00:00Z")
        other["catalog_key"] = "0badcafe"
        S.save(self.project, other)
        incomplete = self.record(started="2026-12-18T15:00:00Z")
        incomplete["complete"] = False
        S.save(self.project, incomplete)
        removed = S.prune(self.project, 2)
        left = S.runs(self.project)
        self.assertEqual(len(removed), 3)
        self.assertIn(other["run_id"], left)                        # another catalog's only read stays
        self.assertIn(incomplete["run_id"], left)                   # the newest read
        complete_left = [r for r in left if S.load(self.project, r).get("complete")]
        self.assertEqual(len(complete_left), 2)                     # the newest complete read of each catalog

    def test_one_read_at_a_time(self):
        with S.lock(self.project):
            with self.assertRaises(scan_store.ScanStoreError) as raised:
                with S.lock(self.project):
                    pass
            self.assertIn("another catalog read is running", str(raised.exception))
        self.assertFalse((self.folder / ".lock").exists())

    def test_a_lock_left_by_a_crash_is_taken_over(self):
        self.folder.mkdir(parents=True)
        lock = self.folder / ".lock"
        lock.write_text("old\n", encoding="utf-8")
        old = time.time() - 3 * 3600
        os.utime(lock, (old, old))
        with S.lock(self.project):
            self.assertIn("catalog read", lock.read_text(encoding="utf-8"))
        self.assertFalse(lock.exists())

    def test_the_service_scan_lock_is_unchanged(self):
        with scan_store.run_lock(self.project):
            self.assertTrue((self.project.root / "scans" / "service" / ".lock").exists())
            with self.assertRaises(scan_store.ScanStoreError) as raised:
                with scan_store.run_lock(self.project):
                    pass
            self.assertIn("another scan is running", str(raised.exception))
            with S.lock(self.project):                              # a catalog read has its own lock
                pass

    # ------------------------------------------------------------ freshness

    def test_freshness_says_why_a_read_cant_be_used(self):
        saved = self.saved(started="2026-12-18T10:00:00Z")
        at = lambda h: dt.datetime(2026, 12, 18, 10, tzinfo=dt.timezone.utc) + dt.timedelta(hours=h)
        self.assertIsNone(S.freshness(saved, 24, at(23)))
        self.assertEqual(S.freshness(saved, 24, at(25)),
                         f"not checked: no catalog read in the last 24 hours (newest: {saved['run_id']}): run python "
                         "scripts/scan_catalog.py --read")
        self.assertEqual(S.freshness(None, 24), "not checked: no catalog read yet: run python scripts/scan_catalog.py --read")
        self.assertIn("has no finish time", S.freshness({**saved, "finished_at": None}, 24, at(1)))

    # ------------------------------------------------------------ changed since the last read (R-063)

    def test_no_earlier_read_is_not_compared(self):
        self.assertEqual(S.changes_since(self.record(), None), {"since": None, "why": "no earlier read of this catalog"})

    def test_what_changed_since_the_earlier_copy(self):
        before = self.saved(previous=True, started="2026-12-17T10:00:00Z")
        after = self.saved(started="2026-12-18T10:00:00Z")
        metrics = after["changes"]["metrics"]
        self.assertEqual(after["changes"]["since"], before["run_id"])
        self.assertEqual(metrics["changed"], [{"uid": M(1), "fields": ["description"]}])
        self.assertEqual(metrics["added"], [M(5)])
        self.assertEqual(metrics["removed"], [])
        self.assertEqual(metrics["stamp_only"], [M(2)])
        for kind in ("terms", "models"):
            self.assertEqual(after["changes"][kind], {"changed": [], "added": [], "removed": [], "stamp_only": []})

    def test_the_same_catalog_twice_changes_nothing(self):
        self.saved(started="2026-12-18T10:00:00Z")
        again = self.saved(started="2026-12-18T11:00:00Z")
        for kind in S.KINDS:
            self.assertEqual(again["changes"][kind], {"changed": [], "added": [], "removed": [], "stamp_only": []})

    def test_a_metric_gone_from_the_catalog_is_removed(self):
        self.saved(started="2026-12-18T10:00:00Z")
        later = self.saved(previous=True, started="2026-12-18T11:00:00Z")
        self.assertEqual(later["changes"]["metrics"]["removed"], [M(5)])

    def test_owners_are_compared_by_how_many_never_by_who(self):
        old = self.record()
        new = copy.deepcopy(old)
        owners = new["read"]["metrics"][0]["attributes"]["business_owner"]
        owners[0] = C.person_ref("user", "someone-else")
        new["fingerprints"] = S.item_fingerprints(new["read"])
        self.assertEqual(S.changes_since(new, {**old, "run_id": "r"})["metrics"]["changed"], [])
        owners.append(C.person_ref("user", "a-second-owner"))
        new["fingerprints"] = S.item_fingerprints(new["read"])
        self.assertEqual(S.changes_since(new, {**old, "run_id": "r"})["metrics"]["changed"],
                         [{"uid": M(1), "fields": ["business_owner"]}])

    def test_a_part_not_fully_read_is_not_compared(self):
        self.saved(started="2026-12-18T10:00:00Z")
        record = S.record_of(self.source().read(skip=("terms",)), "2026-12-18T11:00:00Z", "2026-12-18T11:00:00Z", {})
        changes = S.changes_since(record, S.latest_for(self.project, "fixture"))
        self.assertEqual(changes["terms"], {"not_compared": "part terms is missing in this read"})
        self.assertIn("changed", changes["metrics"])
        self.assertFalse(record["complete"])

    def test_a_description_that_is_also_an_attribute_is_named_once(self):
        a = {"uid": "x", "description": "old", "attributes": {"description": "old", "unit": "USD"}, "version": "1"}
        b = {"uid": "x", "description": "new", "attributes": {"description": "new", "unit": "EUR"}, "version": "2"}
        self.assertEqual(S.changed_fields(a, b), ["description", "unit"])

    # ------------------------------------------------------------ scan_catalog.py

    def test_read_saves_and_prints_counts_only(self):
        code, out, err = self.run_cli("--read")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Catalog read: fixture (openmetadata shape, stand-in: the made-up catalog), catalog ", out)
        self.assertIn("Parts: metrics present, terms present, models present, stamps present.", out)
        self.assertIn("Metrics: 13 (candidate 1, in progress 5, accepted 4, retired 1; status not in the map 2; "
                      "no status 0; certified 4)", out)
        self.assertIn("12 with an ID, 1 with no ID yet", out)
        self.assertIn("Models: 4 catalog records (1 matches a model in model_source.folders, 3 don't)", out)
        self.assertIn("People: 3 people and 2 teams", out)
        self.assertIn("Changed since the last read: not compared (no earlier read of this catalog)", out)
        self.assertIn('2 metrics have a status not in the map ("Rejected")', out)
        self.assertIn("(git-ignored). Nothing was sent to AI; nothing went to the ledger.", out)
        for value in PEOPLE_TEXT:
            self.assertNotIn(value, out)
        self.assertEqual(len(S.runs(self.project)), 1)
        self.assertFalse((self.folder / ".lock").exists())

    def test_reading_the_earlier_copy_first_shows_what_changed(self):
        code, out, _ = self.run_cli("--read", "--fixture-previous")
        self.assertEqual(code, 0)
        self.assertIn("its previous copy", out)
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("metrics: 1 changed (description), 1 added, 0 removed, 1 with only a new version stamp "
                      "(a note, not a change)", out)

    def test_a_dry_run_reads_and_saves_nothing(self):
        code, out, _ = self.run_cli("--read", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("nothing will be read or saved", out)
        self.assertIn("keep the newest 20 reads of each adapter and catalog", out)
        self.assertFalse(self.folder.exists())

    def test_adapter_none_reads_nothing(self):
        self.set("adapters.governance_catalog", "none")
        code, out, _ = self.run_cli("--read")
        self.assertEqual(code, 1)
        self.assertIn("No catalog is configured", out)
        self.assertEqual(self.run_cli("--read", "--if-configured")[0], 0)
        self.assertFalse(self.folder.exists())

    def test_the_collibra_shape_reads_the_same_counts(self):
        for key, value in F.collibra_settings(ROOT).items():
            self.set(f"catalog.{key}", value)
        self.set("catalog.fixture_shape", "collibra")
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("Catalog read: fixture (collibra shape", out)
        self.assertIn("Metrics: 13 (candidate 1, in progress 5, accepted 4, retired 1;", out)
        self.assertIn("Coverage: 10 metric-to-model pairs, from relation \"covers\"", out)
        code, _, err = self.run_cli("--fixture-previous")
        self.assertEqual(code, 1)
        self.assertIn("in OpenMetadata's shape only", err)

    def test_an_incomplete_read_is_saved_and_exits_1(self):
        (self.project.root / F.FIXTURE_DIR / "openmetadata" / "glossaryTerms.json").unlink()
        code, out, _ = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("terms missing (no answer for this part)", out)
        saved = S.latest_for(self.project, "fixture")
        self.assertFalse(saved["complete"])
        code, out, _ = self.run_cli("--list")
        self.assertIn("INCOMPLETE", out)
        self.assertIn("not present: terms", out)

    def test_list_and_show(self):
        self.assertIn("No saved catalog reads yet.", self.run_cli("--list")[1])
        self.run_cli()
        run_id = S.runs(self.project)[0]
        code, out, _ = self.run_cli("--list")
        self.assertIn(f"{run_id}  complete  metrics 13  not present: none", out)
        code, out, _ = self.run_cli("--show", run_id[-6:])
        self.assertEqual(code, 0)
        self.assertIn(f"run {run_id}", out)
        self.assertEqual(self.run_cli("--show", "ffffff")[0], 1)

    def test_keep_runs_prunes_older_reads(self):
        self.set("catalog.keep_runs", 2)
        with mock.patch.object(scan_catalog, "_now", side_effect=[f"2026-12-18T1{i}:00:0{j}Z"
                                                                    for i in range(3) for j in range(2)]):
            for _ in range(3):
                code, out, _ = self.run_cli()
        self.assertIn("Removed 1 older read (keep_runs 2).", out)
        self.assertEqual(len(S.runs(self.project)), 2)

    def test_bad_settings_stop_before_anything_is_read(self):
        self.set("catalog.keep_runs", 0)
        code, _, err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("catalog.keep_runs: must be a whole number from 1 to 1000, found a number (0)", err)
        self.assertFalse(self.folder.exists())

    def test_in_ci_only_none_and_fixture_are_read(self):
        real = scan_catalog.load_setting
        fake = lambda project, key: "openmetadata" if key == "adapters.governance_catalog" else real(project, key)
        with mock.patch.dict(os.environ, {"CI": "true"}), mock.patch.object(scan_catalog, "load_setting", fake):
            code, _, err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("a real catalog is never read in CI", err)
        self.assertFalse(self.folder.exists())
        with mock.patch.dict(os.environ, {"CI": "true"}):
            self.assertEqual(self.run_cli()[0], 0)

    def test_the_settings_for_reads(self):
        s = load_settings(self.project)
        self.assertEqual((s.get("catalog.keep_runs"), s.get("catalog.max_age_hours")), (20, 24))
        self.set("catalog.max_age_hours", 721)
        with self.assertRaises(SettingsError) as raised:
            load_settings(self.project)
        self.assertIn("catalog.max_age_hours: must be a whole number from 1 to 720, found a number (721)", raised.exception.problems)

    # ------------------------------------------------------------ the Status screen

    def test_the_status_screen_shows_the_newest_read(self):
        from countersign_core.status import _catalog
        section = _catalog(self.project)
        self.assertEqual(section.headline, "Catalog: no read saved yet for adapter fixture. Run python "
                                           "scripts/scan_catalog.py --read")
        self.run_cli("--fixture-previous")
        self.run_cli()
        section = _catalog(self.project)
        self.assertTrue(section.headline.startswith(f"Catalog: fixture, newest read {S.runs(self.project)[0]}, "))
        self.assertTrue(section.headline.endswith(", complete, stand-in: the made-up catalog"))
        self.assertIsNone(section.stale)
        joined = "\n".join(section.lines)
        self.assertIn("Metrics: 13", joined)
        self.assertIn("1 changed (description)", joined)
        for value in PEOPLE_TEXT:
            self.assertNotIn(value, joined)
        later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=2)
        self.assertIn("no catalog read in the last 24 hours", _catalog(self.project, later).stale)
        self.set("adapters.governance_catalog", "none")
        self.assertIn("every catalog check shows not checked", _catalog(self.project).headline)


if __name__ == "__main__":
    unittest.main()
