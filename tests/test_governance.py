"""The governance check: its item IDs are the ledger's, and AI usability needs everything a metric relies on."""

from __future__ import annotations

import json
import unittest

from tests.support import TempProject, needs_dbt_state

from countersign_core import ledger
from countersign_core.governance import evaluate, filter_items, item_ids_named
from countersign_core.items import load_items
from countersign_core.rubric import entity_to_semantic_model

DIM_COMMITTEES_YML = "fec_semantic/models/marts/dim_committees.yml"
FACT_YML = "fec_semantic/models/marts/fct_independent_expenditures.yml"
CATEGORY = "dimension:dim_committees.committee_category"
SUPER_PAC = "super_pac_independent_expenditures"


@needs_dbt_state
class Governance(TempProject):
    def setUp(self):
        super().setUp()
        self.sign_everything()
        self.manifest = json.loads(self.project.manifest.read_text(encoding="utf-8"))

    def report(self) -> dict:
        return evaluate(self.project, self.manifest)

    def metric(self, report: dict, name: str) -> dict:
        return next(m for m in report["metrics"] if m["metric"] == name)

    def test_every_item_the_check_names_is_a_ledger_item(self):
        report = self.report()
        named = item_ids_named(report)
        items = load_items(self.project)
        in_ledger = ledger.latest_by_item(ledger.entries(self.project.ledger))
        self.assertTrue(any(i.startswith("entity:") for i in named))
        self.assertEqual(named - items.keys(), set(), "named by the governance check but not a governed item")
        self.assertEqual(named - in_ledger.keys(), set(), "named by the governance check but not in the ledger")

    def test_when_everything_is_signed_nothing_shows_unsigned(self):
        report = self.report()
        for m in report["models"]:
            self.assertTrue(m["certified"], m["model"])
            self.assertEqual(m["unsigned_parts"], [], m["model"])
        self.assertTrue(all(m["usable_by_ai"] for m in report["metrics"]))

    def test_filter_dimensions_are_found(self):
        metric = next(m for m in self.manifest["metrics"].values() if m["name"] == SUPER_PAC)
        found, unresolved = filter_items(self.manifest, metric, entity_to_semantic_model(self.manifest))
        self.assertEqual(found, {CATEGORY, "entity:dim_committees.committee"})
        self.assertEqual(unresolved, [])

    def test_edited_filter_dimension_makes_the_metric_unusable(self):
        self.edit(DIM_COMMITTEES_YML, "super_pac, hybrid_pac, pac, party,", "super_pac, hybrid_pac, pac, parties,")
        report = self.report()
        super_pac = self.metric(report, SUPER_PAC)
        self.assertFalse(super_pac["usable_by_ai"])
        self.assertIn(f"{CATEGORY} ({ledger.EDITED})", super_pac["waiting_on_items"])
        self.assertTrue(self.metric(report, "total_independent_expenditures")["usable_by_ai"])

    def test_edited_input_metric_makes_the_derived_metric_unusable(self):
        self.edit(FACT_YML, "where the spender reported opposing the candidate.",
                  "where the spender reported opposing that candidate.")
        # Until dbt parse runs again, every metric in the edited file is not checked, so none is usable
        report = self.report()
        total = self.metric(report, "total_independent_expenditures")
        self.assertEqual((total["rubric_status"], total["usable_by_ai"]), ("not checked", False))
        self.assertIn("run dbt parse", total["not_checked"][0])
        self.age_sources()                                   # as if dbt parse ran after the edit
        report = self.report()
        share = self.metric(report, "share_of_spending_opposing")
        self.assertFalse(share["usable_by_ai"])
        self.assertIn(f"metric:independent_expenditures_opposing ({ledger.EDITED})", share["waiting_on_items"])
        self.assertTrue(self.metric(report, "total_independent_expenditures")["usable_by_ai"])


if __name__ == "__main__":
    unittest.main()
