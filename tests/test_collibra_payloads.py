"""What writing to Collibra would send (Connectors C8d, commit 3): payloads only, against the made-up answers. Nothing sends them."""

from __future__ import annotations

import json
import unittest

from tests.support import ROOT

from countersign_core import catalog_collibra_write as cc
from countersign_core.catalog_writes import FieldChange, MetricChange, NewMetric

NET = "3f2b6c1e-0000-4000-8000-0000000000a1"
PAGES = json.loads((ROOT / "fixtures/catalog/contoso/collibra/attributes.json").read_text(encoding="utf-8"))["answers"]
TYPES = {a["type"]["name"]: a["type"]["id"] for p in PAGES for a in p["results"]}
HELD = {a["type"]["name"]: a for p in PAGES for a in p["results"] if a["asset"]["id"] == NET}
IDS = cc.Ids("made-up-domain", "made-up-metric-type", "made-up-workflow", TYPES)
NEW = NewMetric("catalogshell:m:t", "Average order", {
    "name": {"field": "name", "value": "average_order"}, "display_name": {"field": "displayName", "value": "Average order"},
    "description": {"field": "Definition", "value": "What one order is worth."}, "unit": {"field": "Unit", "value": "DOLLARS"}}, "f")


def change(*fields):
    return MetricChange(NET, "Net revenue", "MET-0101", {}, list(fields), "f")


class Payloads(unittest.TestCase):
    def test_a_field_with_a_value_is_patched_by_its_own_id(self):
        held = HELD["Definition"]
        call, = cc.changed_fields(change(FieldChange("description", "Definition", held["value"], "New text")), IDS, PAGES)
        self.assertEqual(call, ("PATCH", f"/rest/2.0/attributes/{held['id']}", {"value": "New text"}))

    def test_an_empty_field_is_posted(self):
        self.assertNotIn("Numerator", HELD)
        call, = cc.changed_fields(change(FieldChange("numerator", "Numerator", None, "Order value")), IDS, PAGES)
        self.assertEqual(call, ("POST", "/rest/2.0/attributes", {"assetId": NET, "typeId": TYPES["Numerator"], "value": "Order value"}))

    def test_a_new_metric_has_no_status_and_its_fields_come_after(self):
        self.assertEqual(cc.new_metric(NEW, IDS), ("POST", "/rest/2.0/assets", {
            "name": "average_order", "displayName": "Average order", "domainId": "made-up-domain", "typeId": "made-up-metric-type"}))
        self.assertEqual([(c.path, c.body["assetId"], c.body["value"]) for c in cc.new_metric_fields("new-id", NEW, IDS)],
                         [("/rest/2.0/attributes", "new-id", "What one order is worth."), ("/rest/2.0/attributes", "new-id", "DOLLARS")])

    def test_submit(self):
        self.assertEqual(cc.submit(NET, IDS), ("POST", "/rest/2.0/workflowInstances", {
            "workflowDefinitionId": "made-up-workflow", "businessItemIds": [NET], "businessItemType": "ASSET"}))

    def test_what_is_refused(self):
        for kind in cc.LATER:
            with self.assertRaisesRegex(cc.CannotSend, "not built"):
                cc.not_built(kind)
        for bad, why in ((FieldChange("description", "Definition", "Something older", "x"), "changed in the catalog"),
                         (FieldChange("description", "Definition", HELD["Definition"]["value"], None), "emptied"),
                         (FieldChange("name", "name", "a", "b"), "never renames"),
                         (FieldChange("numerator", "Status", None, "x"), "no attribute type"),
                         (FieldChange("numerator", "Unheard Of", None, "x"), "no attribute type")):
            with self.assertRaisesRegex(cc.CannotSend, why):
                cc.changed_fields(change(bad), IDS, PAGES)
        twice = [*PAGES, {"results": [HELD["Definition"]]}]
        with self.assertRaisesRegex(cc.CannotSend, "more than one"):
            cc.changed_fields(change(FieldChange("description", "Definition", HELD["Definition"]["value"], "x")), IDS, twice)


if __name__ == "__main__":
    unittest.main()
