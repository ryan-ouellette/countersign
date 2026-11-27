"""Signed-definition snapshots: stored on signing, checked by verify, and the one-time backfill."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import shutil
import unittest

from tests.support import FACT_YML, IDENTITY, SIGNER, TempProject, needs_dbt_state

from countersign_core import ledger, snapshots
from countersign_core.fingerprint import _normalize
from countersign_core.items import load_items
from countersign_core.signing import commit, item_statuses, plan_sign, revoke, verify

METRIC = "metric:total_independent_expenditures"
CYCLE = "dimension:fct_independent_expenditures.election_cycle"
TODAY = dt.date(2026, 11, 25)


def file_hash(path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


@needs_dbt_state
class Snapshots(TempProject):
    def sign(self, *refs):
        plan = plan_sign(self.project, list(refs), SIGNER, identity=IDENTITY, today=TODAY)
        self.assertTrue(plan.ok, [plan.problems] + [(c.item.id, c.problems) for c in plan.checks])
        return commit(plan)

    def files(self):
        d = self.project.signed_dir
        return sorted(d.glob("*.json")) if d.exists() else []

    # ---- written on signing ----
    def test_signing_stores_the_definition_under_its_fingerprint(self):
        [entry] = self.sign(METRIC)
        path = snapshots.snapshot_path(self.project, entry["fingerprint"])
        self.assertTrue(path.exists())
        self.assertEqual(file_hash(path), entry["fingerprint"])
        self.assertEqual(path.name, entry["fingerprint"].removeprefix("sha256:") + ".json")
        item = load_items(self.project)[METRIC]
        self.assertEqual(snapshots.read_snapshot(self.project, entry["fingerprint"]), _normalize(item.definition))
        report = verify(self.project).snapshots
        self.assertTrue(report.ok)
        self.assertEqual((report.count, report.missing, report.unreferenced), (1, [], []))

    def test_snapshots_have_no_line_breaks(self):
        self.sign("model:fct_independent_expenditures")     # includes SQL with many lines
        self.assertTrue(self.files())
        for f in self.files():
            data = f.read_bytes()
            self.assertNotIn(b"\n", data)
            self.assertNotIn(b"\r", data)

    def test_each_signed_item_gets_its_snapshot(self):
        written = self.sign("model:fct_independent_expenditures")
        for e in written:
            self.assertTrue(snapshots.snapshot_path(self.project, e["fingerprint"]).exists(), e["item"])

    def test_revoke_writes_no_snapshot_and_resigning_reuses_the_file(self):
        self.sign(METRIC)
        before = self.files()
        revoke(self.project, METRIC, SIGNER, "under review", identity=IDENTITY)
        self.assertEqual(self.files(), before)
        self.sign(METRIC)
        self.assertEqual(self.files(), before)            # same definition, same file
        self.assertTrue(verify(self.project).snapshots.ok)

    def test_editing_after_signing_keeps_the_old_definition(self):
        [entry] = self.sign(CYCLE)
        self.edit(FACT_YML, "Two-year FEC election cycle, for example 2024.",
                  "Two-year FEC election cycle, for example 2026.")
        old = snapshots.read_snapshot(self.project, entry["fingerprint"])
        self.assertIn("for example 2024", json.dumps(old))
        self.assertEqual(item_statuses(self.project)[CYCLE].status, ledger.EDITED)

    # ---- verify ----
    def test_altered_snapshot_is_reported_and_fails_strict(self):
        [entry] = self.sign(METRIC)
        path = snapshots.snapshot_path(self.project, entry["fingerprint"])
        path.write_bytes(path.read_bytes().replace(b"Total", b"Totl", 1))
        result = verify(self.project)
        self.assertEqual(result.snapshots.altered, [self.project.rel(path)])
        self.assertFalse(result.strict_ok)
        with self.assertRaises(snapshots.SnapshotError):
            snapshots.read_snapshot(self.project, entry["fingerprint"])

    def test_missing_snapshot_is_reported_and_fails_strict(self):
        [entry] = self.sign(METRIC)
        snapshots.snapshot_path(self.project, entry["fingerprint"]).unlink()
        result = verify(self.project)
        self.assertEqual(len(result.snapshots.missing), 1)
        self.assertIn(METRIC, result.snapshots.missing[0])
        self.assertFalse(result.strict_ok)

    def test_unreferenced_snapshot_is_reported_not_a_failure(self):
        self.sign(METRIC)
        snapshots.write_snapshot(self.project, load_items(self.project)[CYCLE])
        result = verify(self.project)
        self.assertEqual(len(result.snapshots.unreferenced), 1)
        self.assertTrue(result.snapshots.ok)
        self.assertTrue(result.strict_ok)

    def test_an_altered_existing_file_is_not_silently_reused(self):
        [entry] = self.sign(METRIC)
        path = snapshots.snapshot_path(self.project, entry["fingerprint"])
        path.write_bytes(b"{}")
        with self.assertRaises(snapshots.SnapshotError):
            snapshots.write_snapshot(self.project, load_items(self.project)[METRIC])

    # ---- one-time backfill of imported entries ----
    def imported_without_snapshots(self):
        written = self.sign_everything(method="imported")   # like the 46 entries imported in 2026
        shutil.rmtree(self.project.signed_dir)               # as if imported before snapshots existed
        return written

    def test_imported_entries_without_snapshots_are_not_a_failure(self):
        written = self.imported_without_snapshots()
        report = verify(self.project).snapshots
        self.assertTrue(report.ok)
        self.assertEqual(len(report.imported_without), len(written))

    def test_backfill_writes_only_unchanged_items_and_never_touches_the_ledger(self):
        written = self.imported_without_snapshots()
        self.edit(FACT_YML, "Two-year FEC election cycle, for example 2024.",
                  "Two-year FEC election cycle, for example 2026.")
        ledger_before = self.project.ledger.read_bytes()

        plan = snapshots.plan_backfill(self.project)
        self.assertFalse(self.files())                  # planning writes nothing
        planned = {item.id for _, item in plan.to_write}
        self.assertNotIn(CYCLE, planned)
        self.assertEqual(len(plan.skipped), 1)
        self.assertIn(CYCLE, plan.skipped[0])
        self.assertIn(METRIC, planned)

        paths = snapshots.backfill(plan)
        self.assertEqual(self.project.ledger.read_bytes(), ledger_before)
        self.assertEqual(len(ledger.entries(self.project.ledger)), len(written))
        for p in paths:
            self.assertEqual(file_hash(p), "sha256:" + p.stem)
        report = verify(self.project).snapshots
        self.assertTrue(report.ok)
        self.assertEqual(report.imported_without, [CYCLE])

        again = snapshots.plan_backfill(self.project)
        self.assertEqual(again.to_write, [])
        self.assertEqual(snapshots.backfill(again), [])
        self.assertEqual(self.project.ledger.read_bytes(), ledger_before)

    def test_backfill_refuses_if_the_ledger_changed_since_planning(self):
        self.imported_without_snapshots()
        plan = snapshots.plan_backfill(self.project)
        revoke(self.project, METRIC, SIGNER, "changed meanwhile", identity=IDENTITY)
        with self.assertRaises(snapshots.SnapshotError):
            snapshots.backfill(plan)
        self.assertFalse(self.files())


if __name__ == "__main__":
    unittest.main()
