"""Seeds a model depends on are covered (decision G), and removing the in-file signature fields (decision C)
changed exactly the items listed in docs/plans/review_app.md."""

from __future__ import annotations

import json
import unittest

from tests.support import ROOT, TempProject, needs_dbt_state

from countersign_core import ledger
from countersign_core.governance import evaluate
from countersign_core.items import load_items, old_signature_fields
from countersign_core.lineage import upstream_seeds
from countersign_core.rubric import load_rubric, rubric_version
from countersign_core.signing import item_statuses, plan_sign
from tests.support import IDENTITY, SIGNER

FACT = "model:fct_independent_expenditures"
DIM_COMMITTEES = "model:dim_committees"
DIM_CANDIDATES = "model:dim_candidates"
REVIEWS = "fec_semantic/seeds/filing_reviews.csv"
GROUPS = "fec_semantic/seeds/committee_interest_groups.csv"
GROUPS_HEADER = "committee_id,interest_group,classification_source,source_url,added_on"
ROW_A = "C00000001,crypto,Example list,https://example.org/a,2026-11-26"
ROW_B = "C00000002,labor,Example list,https://example.org/b,2026-11-26"

# Decisions C, F and G changed exactly these signed items (re-measured before the change, 2026-11-26).
RESIGNED_FOR_STEP_3 = {
    "review:1707511", "review:1763978", "review:1766323", "review:1766664", "review:1767013",
    "review:1778759", "review:1798067", FACT, DIM_COMMITTEES,
}


class SeedLineage(TempProject):
    def test_seeds_are_found_through_the_full_ref_chain(self):
        self.assertEqual(upstream_seeds(self.project, "fct_independent_expenditures"), ["filing_reviews"])
        self.assertEqual(upstream_seeds(self.project, "dim_committees"), ["committee_interest_groups"])
        self.assertEqual(upstream_seeds(self.project, "dim_candidates"), [])

    def test_a_seed_reached_through_an_upstream_model_counts(self):
        self.path("fec_semantic/models/marts/scratch_downstream.sql").write_text(
            "select * from {{ ref('dim_committees') }}\n", encoding="utf-8")
        self.assertEqual(upstream_seeds(self.project, "scratch_downstream"), ["committee_interest_groups"])


class ContentSignedSeeds(TempProject):
    def fingerprints(self) -> dict[str, str]:
        return {i: it.fingerprint for i, it in load_items(self.project).items()}

    def write_groups(self, *rows: str, newline: str = "\n") -> None:
        self.path(GROUPS).write_bytes((newline.join((GROUPS_HEADER,) + rows) + newline).encode("utf-8"))

    def changed_by(self, change) -> set[str]:
        before = self.fingerprints()
        change()
        after = self.fingerprints()
        return {i for i in before if before[i] != after[i]}

    def test_adding_a_row_changes_only_dim_committees(self):
        self.assertEqual(self.changed_by(lambda: self.write_groups(ROW_A)), {DIM_COMMITTEES})

    def test_changing_its_column_types_counts(self):
        self.assertEqual(self.changed_by(lambda: self.edit("fec_semantic/dbt_project.yml",
                                                           "        added_on: date", "        added_on: varchar")),
                         {DIM_COMMITTEES})

    def test_row_order_quoting_and_line_endings_do_not_count(self):
        self.write_groups(ROW_A, ROW_B)
        before = self.fingerprints()[DIM_COMMITTEES]
        self.write_groups(ROW_B, ROW_A.replace("crypto", '"crypto"'), newline="\r\n")
        self.assertEqual(self.fingerprints()[DIM_COMMITTEES], before)

    def test_its_files_join_the_models_source_files(self):
        files = {self.project.rel(p) for p in load_items(self.project)[DIM_COMMITTEES].source_files}
        self.assertIn(GROUPS, files)
        self.assertIn("fec_semantic/dbt_project.yml", files)


@needs_dbt_state
class SignedSeeds(TempProject):
    def setUp(self):
        super().setUp()
        self.sign_everything()
        self.manifest = json.loads(self.project.manifest.read_text(encoding="utf-8"))

    def models(self) -> dict[str, dict]:
        return {m["item"]: m for m in evaluate(self.project, self.manifest)["models"]}

    def assert_fact_waits_on(self, part: str):
        report = evaluate(self.project, self.manifest)
        models = {m["item"]: m for m in report["models"]}
        self.assertFalse(models[FACT]["certified"])
        self.assertIn(part, models[FACT]["unsigned_parts"])
        self.assertTrue(models[DIM_CANDIDATES]["certified"])
        self.assertTrue(models[DIM_COMMITTEES]["certified"])
        for m in report["metrics"]:
            self.assertFalse(m["usable_by_ai"], m["metric"])     # every metric is built on the fact table

    def test_everything_signed_counts_as_signed(self):
        self.assertTrue(all(m["certified"] for m in self.models().values()))

    def test_an_edited_review_makes_the_fact_model_unsigned(self):
        self.edit(REVIEWS, "about 8x the largest", "about 9x the largest")
        self.assert_fact_waits_on(f"review:1707511 ({ledger.EDITED})")

    def test_an_unsigned_review_makes_the_fact_model_unsigned(self):
        with self.path(REVIEWS).open("a", encoding="utf-8", newline="") as f:
            f.write('1700000,,keep,"Checked: the amount is real",claude\n')
        self.assert_fact_waits_on(f"review:1700000 ({ledger.UNSIGNED})")

    def test_signing_the_model_lists_unsigned_reviews_but_does_not_sign_them(self):
        self.edit(REVIEWS, "about 8x the largest", "about 9x the largest")
        self.age_sources()
        self.edit("fec_semantic/models/marts/fct_independent_expenditures.yml",
                  "after removing rows from", "after removing the rows from")
        self.age_sources()
        plan = plan_sign(self.project, [FACT], SIGNER, identity=IDENTITY)
        self.assertEqual([c.item.id for c in plan.checks], [FACT])
        self.assertTrue(any(n.startswith("review:1707511 is edited since signing") for n in plan.notes), plan.notes)
        # a review named in the same command is being signed, so it gets no "sign it on its own" note
        together = plan_sign(self.project, [FACT, "review:1707511"], SIGNER, identity=IDENTITY)
        self.assertEqual(sorted(c.item.id for c in together.checks), [FACT, "review:1707511"])
        self.assertEqual(together.notes, [])

    def test_a_new_row_in_a_content_signed_seed_voids_dim_committees(self):
        self.path(GROUPS).write_text(GROUPS_HEADER + "\n" + ROW_A + "\n", encoding="utf-8")
        statuses = item_statuses(self.project)
        self.assertEqual(statuses[DIM_COMMITTEES].status, ledger.EDITED)
        self.assertEqual(statuses[DIM_CANDIDATES].status, ledger.SIGNED)
        self.assertEqual(statuses[FACT].status, ledger.SIGNED)


class OldSignatureFields(TempProject):
    def test_none_are_left(self):
        self.assertEqual(old_signature_fields(self.project), [])

    def test_a_reappearing_field_is_reported(self):
        self.edit("fec_semantic/models/marts/dim_candidates.yml", "        drafted_by: claude",
                  "        drafted_by: claude\n        certified: true")
        self.assertEqual(old_signature_fields(self.project),
                         ["fec_semantic/models/marts/dim_candidates.yml: model dim_candidates has certified"])


class StepThreeChange(TempProject):
    """Pins the scope of build step 3: against the 46 signatures imported before it, exactly the nine
    planned items show as edited, and the rubric version stays 1. If a later change edits other items,
    this test is expected to need updating."""

    def test_exactly_the_planned_items_changed(self):
        lines = (ROOT / "governance" / "signoffs.jsonl").read_text(encoding="utf-8").splitlines()[:46]
        self.project.ledger.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertEqual(ledger.verify_chain(self.project.ledger), [])
        statuses = item_statuses(self.project)
        self.assertEqual(len(statuses), 46)
        edited = {i for i, s in statuses.items() if s.status == ledger.EDITED}
        self.assertEqual(edited, RESIGNED_FOR_STEP_3)
        self.assertTrue(all(s.status == ledger.SIGNED for i, s in statuses.items() if i not in edited))
        self.assertEqual(rubric_version(load_rubric(self.project)), 1)


if __name__ == "__main__":
    unittest.main()
