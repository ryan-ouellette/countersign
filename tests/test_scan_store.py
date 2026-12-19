"""Where Service scans are saved (scans/service/): run names, whole-file writes, pruning, and the refusals."""

from __future__ import annotations

import datetime as dt
import json

from tests.support import ScanProject

from countersign_core import scan_store
from countersign_core import service_scan as scan

ALL_ON = {o: True for o in scan.OPTIONS}
FILTERS_ON = {f: True for f in scan.WORKSPACE_FILTERS}


class ScanStore(ScanProject):

    def scan(self, complete: bool = True, started: dt.datetime | None = None) -> dict:
        statuses = (scan.SUCCEEDED,) if complete else ("Running",)
        return scan.run_scan(scan.FixtureScanner(self.fixture_dir, statuses=statuses), ALL_ON, FILTERS_ON,
                             started=started)

    def test_run_names_sort_by_time_and_carry_the_adapter(self):
        early = scan_store.new_run_id("fixture", dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.timezone.utc))
        late = scan_store.new_run_id("fixture", dt.datetime(2026, 11, 2, 3, 4, 5, tzinfo=dt.timezone.utc))
        self.assertTrue(early.startswith("20260102T030405Z-fixture-"))
        self.assertLess(early, late)
        self.assertRegex(late, scan_store.RUN_ID)

    def test_a_scan_is_written_whole_and_reads_back_the_same(self):
        saved = self.scan()
        path = scan_store.save(self.project, saved)
        self.assertEqual(path.parent, scan_store.scans_dir(self.project))
        self.assertEqual([p.name for p in path.parent.iterdir()], [path.name])      # no temporary file left
        back = scan_store.load(self.project, saved["run_id"])
        self.assertEqual(back["counts"], scan.count(back["result"]))
        self.assertEqual(list(back)[:2], ["scan_format", "run_id"])
        self.assertEqual(scan_store.runs(self.project), [saved["run_id"]])

    def test_pruning_keeps_the_newest_runs_and_the_newest_complete_one(self):
        base = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
        complete = self.scan(started=base)
        scan_store.save(self.project, complete)
        later = []
        for hour in range(1, 4):
            s = self.scan(complete=False, started=base + dt.timedelta(hours=hour))
            scan_store.save(self.project, s)
            later.append(s["run_id"])
        removed = scan_store.prune(self.project, keep=2)
        self.assertEqual(removed, [later[0]])
        self.assertEqual(set(scan_store.runs(self.project)), {later[2], later[1], complete["run_id"]})

    def save_as(self, adapter: str, started: dt.datetime, complete: bool = True, tenant_key: str | None = None) -> str:
        saved = self.scan(complete=complete, started=started)
        saved["adapter"] = adapter
        if tenant_key:
            saved["tenant_key"] = tenant_key
        scan_store.save(self.project, saved)
        return saved["run_id"]

    def test_fixture_runs_never_push_out_a_real_tenants_scans(self):
        """Connectors C2: the pipeline saves a fixture scan on every run; the owner's real scan must survive."""
        base = dt.datetime(2026, 12, 8, 1, tzinfo=dt.timezone.utc)
        real = self.save_as("powerbi_admin_api", base)
        fixture = [self.save_as("fixture", base + dt.timedelta(hours=h)) for h in range(1, 6)]
        removed = scan_store.prune(self.project, keep=2)
        self.assertNotIn(real, removed)
        self.assertEqual(set(scan_store.runs(self.project)), {real, fixture[-1], fixture[-2]})

    def test_the_newest_complete_and_newest_run_of_each_adapter_are_kept(self):
        base = dt.datetime(2026, 12, 8, 1, tzinfo=dt.timezone.utc)
        old_complete = self.save_as("powerbi_admin_api", base)
        new_complete = self.save_as("powerbi_admin_api", base + dt.timedelta(hours=1))
        newest_failed = self.save_as("powerbi_admin_api", base + dt.timedelta(hours=2), complete=False)
        for h in range(3, 8):
            self.save_as("fixture", base + dt.timedelta(hours=h))
        removed = scan_store.prune(self.project, keep=1)
        self.assertIn(old_complete, removed)
        kept = set(scan_store.runs(self.project))
        self.assertTrue({new_complete, newest_failed} <= kept)
        self.assertEqual(len(kept), 3)

    def test_each_tenant_keeps_its_own_newest_complete_scan(self):
        base = dt.datetime(2026, 12, 8, 1, tzinfo=dt.timezone.utc)
        tenant_a = self.save_as("powerbi_admin_api", base, tenant_key="aaaaaaaaaaaa")
        tenant_b = self.save_as("powerbi_admin_api", base + dt.timedelta(hours=1), tenant_key="bbbbbbbbbbbb")
        unknown = self.save_as("powerbi_admin_api", base + dt.timedelta(hours=2))
        self.save_as("powerbi_admin_api", base + dt.timedelta(hours=3), tenant_key="bbbbbbbbbbbb")
        removed = scan_store.prune(self.project, keep=1)
        self.assertEqual(removed, [tenant_b])
        self.assertTrue({tenant_a, unknown} <= set(scan_store.runs(self.project)))

    def test_a_run_file_that_cant_be_read_is_kept(self):
        base = dt.datetime(2026, 12, 8, 1, tzinfo=dt.timezone.utc)
        broken = self.save_as("fixture", base)
        (scan_store.scans_dir(self.project) / f"{broken}.json").write_text("{not json", encoding="utf-8")
        for h in range(1, 4):
            self.save_as("fixture", base + dt.timedelta(hours=h))
        scan_store.prune(self.project, keep=1)
        self.assertIn(broken, scan_store.runs(self.project))

    def test_pruning_never_touches_a_file_that_isnt_a_run(self):
        scan_store.save(self.project, self.scan())
        other = scan_store.scans_dir(self.project) / "notes.json"
        other.write_text("{}", encoding="utf-8")
        scan_store.save(self.project, self.scan())
        scan_store.prune(self.project, keep=1)
        self.assertTrue(other.exists())
        self.assertEqual(len(scan_store.runs(self.project)), 1)

    def test_a_folder_git_doesnt_ignore_is_refused(self):
        (self.project.root / ".gitignore").write_text("data/\n", encoding="utf-8")
        with self.assertRaises(scan_store.ScanStoreError) as raised:
            scan_store.save(self.project, self.scan())
        self.assertIn("not git-ignored", str(raised.exception))
        self.assertFalse((self.project.root / "scans").exists())

    def test_a_secret_or_bearer_token_is_refused_and_never_repeated(self):
        secret = "planted-client-secret-value"
        token = "eyJ" + "h" * 16 + "." + "p" * 16 + "." + "s" * 8
        for planted, given in ((secret, [secret]), (token, [])):
            with self.subTest(planted=planted[:6]):
                saved = self.scan()
                saved["result"]["workspaces"][0]["description"] = f"note: {planted}"
                with self.assertRaises(scan_store.ScanStoreError) as raised:
                    scan_store.save(self.project, saved, secrets=given)
                self.assertNotIn(planted, str(raised.exception))
        self.assertEqual(scan_store.runs(self.project), [])
        json.dumps(saved)                                            # the in-memory scan is untouched otherwise



class SameSecond(ScanProject):
    """Scans and tenant captures saved in one second (the clock frozen) sort in the order they were saved, whatever
    their random tags. The tags are fixed so the second one would sort first by tag alone: the old IDs failed every
    time."""

    def test_scans_saved_in_one_second_sort_in_order(self):
        from unittest import mock
        started = dt.datetime(2026, 12, 19, 10, 0, 0, tzinfo=dt.timezone.utc)
        ids = []
        with mock.patch.object(scan_store._random, "token_hex", side_effect=["ffffff", "eeeeee", "000000"]):
            for _ in range(3):
                saved = scan.run_scan(scan.FixtureScanner(self.fixture_dir), ALL_ON, FILTERS_ON, started=started)
                ids.append(scan_store.save(self.project, saved).stem)
        self.assertEqual(scan_store.runs(self.project), list(reversed(ids)))
        self.assertTrue(ids[-1].startswith("20261219T100002Z-fixture-"))
        self.assertEqual(scan_store.latest_for(self.project, "fixture")["run_id"], ids[-1])

    def test_tenant_captures_saved_in_one_second_sort_in_order(self):
        from unittest import mock
        from countersign_core import tenant_capture as tc
        from tests.test_tenant_capture import fixture_capture
        ids = []
        with mock.patch.object(scan_store._random, "token_hex", side_effect=["ffffff", "eeeeee", "000000"]):
            for _ in range(3):
                record = fixture_capture()
                record["started_at"] = "2026-12-19T10:00:00Z"
                ids.append(tc.save(self.project, record).stem)
        self.assertEqual(tc.runs(self.project), list(reversed(ids)))
        self.assertEqual(tc.latest_for(self.project, "fixture")["run_id"], ids[-1])
