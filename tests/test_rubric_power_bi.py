"""Adding the Power BI sections to rubric.yml (Connectors C5, commit 2) leaves everything already signed as it was: every
ledger entry still verifies, and no signed dbt item becomes "signed under an older rubric" or "edited since signing"
(the owner's answer to Q9, 2026-12-13). Read only: this reads the repository's own ledger and files, and writes
nothing."""

from __future__ import annotations

import unittest

from tests.support import ROOT

from countersign_core import catalog, catalog_entry, catalog_fixture, ledger, metric_link, pbi_items, pbi_links, snapshots
from countersign_core.fingerprint import fingerprint
from countersign_core.project import Project
from countersign_core.rubric import load_rubric, rubric_version
from countersign_core.signing import verify

POWER_BI_SECTIONS = ("power_bi_tables", "power_bi_columns", "power_bi_measures")
DRAFT_SECTION = "power_bi_drafts"           # AI drafts of Power BI descriptions (C6, commit 2)
# The rubric without its Power BI sections, as it was before C5 (commit 4841045): the sections dbt items are judged by.
# A deliberate change to them changes this pin in the same commit, and the owner re-signs what it affects.
DBT_RUBRIC_FINGERPRINT = "sha256:1821d4202b4fe8b3eed278b6ee362655954082185858f8e426ca35e4b064dba5"


class SignedItemsStaySigned(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = Project(ROOT)
        cls.rubric = load_rubric(cls.project)
        cls.result = verify(cls.project)

    def test_the_power_bi_sections_are_there(self):
        for section in POWER_BI_SECTIONS:
            self.assertIn("description", self.rubric[section]["rules"])

    def test_the_draft_section_leaves_the_metric_rule_alone(self):
        self.assertEqual(self.rubric[DRAFT_SECTION], {"evidence": {"required": True, "best_guess_instead": True},
                                                      "best_guess": {"confirm_at_sign_off": True}})
        self.assertTrue(self.rubric["metrics"]["rules"]["meta.evidence"]["required"])

    def test_the_dbt_part_of_the_rubric_is_unchanged(self):
        dbt_part = {k: v for k, v in self.rubric.items() if k not in (*POWER_BI_SECTIONS, DRAFT_SECTION)}
        self.assertEqual(fingerprint(dbt_part), DBT_RUBRIC_FINGERPRINT)

    def test_the_rubric_version_did_not_go_up(self):
        signed_under = {int(e.get("rubric_version") or 0) for e in ledger.entries(self._store())}
        self.assertEqual(rubric_version(self.rubric), max(signed_under))

    def test_every_ledger_entry_still_verifies(self):
        self.assertEqual(self.result.chain_problems, [])
        self.assertEqual(self.result.entry_problems, [])
        self.assertTrue(self.result.snapshots.ok, (self.result.snapshots.altered, self.result.snapshots.missing))

    def test_no_signed_item_needs_signing_again(self):
        latest = ledger.latest_by_item(ledger.entries(self._store()))
        signed = {i for i, e in latest.items() if e.get("action") != "revoke"}
        self.assertTrue(signed)
        power_bi = {i for i in signed if pbi_items.is_pbi(i)}          # their statuses come from the model files
        models = pbi_items.load(self.project)
        found = pbi_items.statuses(self.project, models)
        self.assertEqual({i: found[i].status for i in power_bi if found[i].status not in (ledger.SIGNED, pbi_items.NOT_IN_MODEL)},
                         {})
        links = {i for i in signed if metric_link.is_link(i)}          # so do these (C8c), judged with the committed catalog
        found = {s.item: s for s in pbi_links.statuses(self.project, models, self._catalog())}
        self.assertEqual({i: found[i].status for i in links if found[i].status not in (ledger.SIGNED, pbi_links.NOT_IN_MODEL)}, {})
        entries = {i for i in signed if catalog_entry.is_entry(i) or catalog_entry.is_shell(i)}      # and these (C8d): no rubric voids one
        latest = ledger.latest_by_item(ledger.entries(self._store()))
        self.assertEqual({i for i in entries if snapshots.read_snapshot(self.project, latest[i]["fingerprint"]) is None}, set())
        signed -= power_bi | links | entries
        statuses = {i: self.result.statuses[i].status for i in signed if i in self.result.statuses}
        self.assertEqual(set(statuses), signed, "a signed item is no longer found in the project")
        self.assertEqual({i: s for i, s in statuses.items() if s != ledger.SIGNED}, {})
        self.assertEqual(self.result.by_status(ledger.OLDER_RUBRIC), [])
        self.assertEqual(self.result.by_status(ledger.EDITED), [])

    def _catalog(self):
        """The made-up catalog as committed (it has the owner's six FEC metrics under their real IDs), so no saved read is needed."""
        config = catalog.config_for(self.project)
        read = catalog_fixture.FixtureCatalog(ROOT / catalog_fixture.FIXTURE_DIR, config).read()
        return pbi_links.Catalog(key=read.catalog_key, metrics={m["uid"]: m for m in read.as_dict()["metrics"]})

    def _store(self):
        from countersign_core.ledger_store import ledger_store
        return ledger_store(self.project)


if __name__ == "__main__":
    unittest.main()
