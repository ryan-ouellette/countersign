"""Signing: every check at sign-off, what lands in the ledger, and how edits and rubric changes show up."""

from __future__ import annotations

import datetime as dt
import unittest

from tests.support import FACT_YML, IDENTITY, INT_SQL, SIGNER, TempProject, needs_dbt_state

from countersign_core import ledger
from countersign_core.identity import GitIdentity
from countersign_core.signing import (commit, item_statuses, model_is_signed, plan_import_yaml, plan_sign,
                                      revoke, verify)

METRIC = "metric:total_independent_expenditures"
FACT = "model:fct_independent_expenditures"
CYCLE = "dimension:fct_independent_expenditures.election_cycle"
TODAY = dt.date(2026, 11, 25)


@needs_dbt_state
class Signing(TempProject):
    def sign(self, *refs, identity=IDENTITY, signer=SIGNER):
        plan = plan_sign(self.project, list(refs), signer, identity=identity, today=TODAY)
        self.assertTrue(plan.ok, [plan.problems] + [(c.item.id, c.problems) for c in plan.checks])
        return commit(plan)

    def status(self, item_id):
        return item_statuses(self.project)[item_id].status

    # ---- what a sign-off writes ----
    def test_sign_writes_a_complete_chained_entry(self):
        [e] = self.sign(METRIC)
        self.assertEqual(e["item"], METRIC)
        self.assertEqual((e["signer"], e["git_name"], e["git_email"]), (SIGNER, IDENTITY.name, IDENTITY.email))
        self.assertEqual(e["signed_on"], "2026-11-25")
        self.assertEqual(e["rubric_version"], 1)
        self.assertEqual(e["prev"], ledger.GENESIS)
        self.assertIn("not_null_fct_independent_expenditures_amount", e["tests_passed"])
        self.assertEqual(self.status(METRIC), ledger.SIGNED)
        self.assertEqual(ledger.verify_chain(self.project.ledger), [])

    def test_signing_a_model_signs_its_dimensions_and_entities_separately(self):
        written = self.sign(FACT)
        ids = {e["item"] for e in written}
        self.assertIn(FACT, ids)
        self.assertIn(CYCLE, ids)
        self.assertIn("entity:fct_independent_expenditures.committee", ids)
        self.assertTrue(model_is_signed(item_statuses(self.project), "fct_independent_expenditures"))

    def test_already_signed_items_are_skipped(self):
        self.sign(METRIC)
        plan = plan_sign(self.project, [METRIC], SIGNER, identity=IDENTITY)
        self.assertFalse(plan.ok)
        self.assertIn("nothing to sign", plan.problems)

    # ---- refusals ----
    def test_git_identity_must_match_the_signer(self):
        plan = plan_sign(self.project, [METRIC], SIGNER, identity=GitIdentity("Someone Else", IDENTITY.email))
        self.assertFalse(plan.ok)
        self.assertTrue(any("user.name" in p for p in plan.problems))
        plan = plan_sign(self.project, [METRIC], SIGNER, identity=GitIdentity(IDENTITY.name, "other@example.com"))
        self.assertTrue(any("user.email" in p for p in plan.problems))

    def test_unlisted_signer_is_refused(self):
        plan = plan_sign(self.project, [METRIC], "nobody", identity=IDENTITY)
        self.assertTrue(any("not listed" in p for p in plan.problems))

    def test_only_the_owner_can_sign(self):
        self.path("governance/signers.yml").write_text(
            "signers:\n  someone-else:\n    name: Someone Else\n    email: else@example.com\n", encoding="utf-8")
        plan = plan_sign(self.project, [METRIC], "someone-else",
                         identity=GitIdentity("Someone Else", "else@example.com"))
        self.assertFalse(plan.ok)
        self.assertTrue(any("only the owner" in p for p in plan.checks[0].problems))

    def test_failing_test_blocks_signing(self):
        self.set_test_status("not_null_fct_independent_expenditures_amount", "fail")
        plan = plan_sign(self.project, [METRIC], SIGNER, identity=IDENTITY)
        self.assertFalse(plan.ok)
        self.assertTrue(any("did not pass" in p for p in plan.checks[0].problems))
        with self.assertRaises(ledger.LedgerError):
            commit(plan)
        self.assertFalse(self.project.ledger.exists())

    def test_warning_tests_are_recorded_not_blocking(self):
        self.set_test_status("not_null_fct_independent_expenditures_amount", "warn")
        [e] = self.sign(METRIC)
        self.assertIn("not_null_fct_independent_expenditures_amount", e["tests_warned"])

    def test_changes_since_the_last_build_block_signing(self):
        self.edit(FACT_YML, "Each transaction counts once", "Each transaction counts exactly once")
        plan = plan_sign(self.project, [METRIC], SIGNER, identity=IDENTITY)
        self.assertTrue(any("run dbt build" in p for p in plan.checks[0].problems))

    def test_upstream_sql_change_since_the_build_blocks_the_model(self):
        self.edit(INT_SQL, "r.file_num desc", "r.file_num asc")
        plan = plan_sign(self.project, [FACT], SIGNER, identity=IDENTITY)
        fact = next(c for c in plan.checks if c.item.id == FACT)
        self.assertTrue(any("int_ie__current_filings.sql" in p for p in fact.problems))

    def test_rubric_failure_blocks_signing(self):
        self.edit(FACT_YML, "label: Total independent expenditures", "label: ''")
        # the rubric reads the manifest, so simulate the rebuilt manifest without the label
        import json
        manifest = json.loads(self.project.manifest.read_text(encoding="utf-8"))
        for m in manifest["metrics"].values():
            if m["name"] == "total_independent_expenditures":
                m["label"] = ""
        self.project.manifest.write_text(json.dumps(manifest), encoding="utf-8")
        self.age_sources()
        plan = plan_sign(self.project, [METRIC], SIGNER, identity=IDENTITY)
        self.assertTrue(any(p.startswith("rubric: label") for p in plan.checks[0].problems))

    # ---- after signing ----
    def test_editing_a_signed_item_voids_only_that_signature(self):
        self.sign(FACT, METRIC)
        self.edit(FACT_YML, "Two-year FEC election cycle, for example 2024.",
                  "Two-year FEC election cycle, for example 2026.")
        statuses = item_statuses(self.project)
        self.assertEqual(statuses[CYCLE].status, ledger.EDITED)
        self.assertEqual(statuses[FACT].status, ledger.SIGNED)
        self.assertEqual(statuses[METRIC].status, ledger.SIGNED)
        self.assertFalse(model_is_signed(statuses, "fct_independent_expenditures"))
        result = verify(self.project)
        self.assertFalse(result.strict_ok)
        self.assertEqual([s.item.id for s in result.by_status(ledger.EDITED)], [CYCLE])

    def test_changing_the_amendment_rule_voids_the_fact_model(self):
        self.sign(FACT)
        self.edit(INT_SQL, "r.file_num desc", "r.file_num asc")
        self.assertEqual(self.status(FACT), ledger.EDITED)

    def test_loosening_a_test_to_warn_voids_the_items_it_covers(self):
        self.sign(FACT, "model:dim_candidates", METRIC)
        self.edit("fec_semantic/tests/assert_large_expenditures_reviewed.sql", "select", "{{ config(severity = 'warn') }}\nselect")
        statuses = item_statuses(self.project)
        self.assertEqual(statuses[FACT].status, ledger.EDITED)
        self.assertEqual(statuses[METRIC].status, ledger.EDITED)
        self.assertEqual(statuses["model:dim_candidates"].status, ledger.SIGNED)

    def test_raising_the_rubric_version_marks_older_signatures(self):
        self.sign(METRIC)
        self.edit("governance/rubric.yml", "version: 1", "version: 2")
        self.assertEqual(self.status(METRIC), ledger.OLDER_RUBRIC)
        self.assertTrue(verify(self.project).strict_ok)   # reported, not a failure
        self.sign(METRIC)                                  # signing again clears it
        self.assertEqual(self.status(METRIC), ledger.SIGNED)

    def test_revoke(self):
        self.sign(METRIC)
        revoke(self.project, METRIC, SIGNER, "definition under review", identity=IDENTITY)
        self.assertEqual(self.status(METRIC), ledger.REVOKED)
        with self.assertRaises(ledger.LedgerError):
            revoke(self.project, METRIC, SIGNER, "again", identity=IDENTITY)

    # ---- one-time import of the in-file signatures ----
    def test_import_yaml_plans_everything_and_keeps_original_dates(self):
        plan = plan_import_yaml(self.project, SIGNER, identity=IDENTITY)
        self.assertTrue(plan.ok, plan.problems)
        ids = {c.item.id for c in plan.checks}
        self.assertIn(FACT, ids)
        self.assertIn(CYCLE, ids)                         # dimensions inherit the model's signature
        self.assertIn(METRIC, ids)
        self.assertTrue(any(i.startswith("review:") for i in ids))
        self.assertFalse(self.project.ledger.exists())    # planning writes nothing
        written = commit(plan)
        self.assertTrue(all(e["method"] == "imported" and e["signed_on"] == "2026-11-24" for e in written))
        self.assertTrue(verify(self.project).strict_ok)
        again = plan_import_yaml(self.project, SIGNER, identity=IDENTITY)
        self.assertFalse(again.ok)
        self.assertTrue(all("already in the ledger" in s for s in again.skipped))


if __name__ == "__main__":
    unittest.main()
