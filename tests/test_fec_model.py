"""The FEC demo model (Connectors C5, commit 3): powerbi/FEC.SemanticModel, written from the Parquet schemas, then opened,
refreshed and saved in Power BI Desktop by the owner on 2026-12-13. Read from the repository as committed: what the
reader sees, its pinned fingerprint, and the checks that matter for it. A deliberate change to the model (C6 drafts,
C7 write-back, or another save in Desktop) updates the pins here in the same commit. All offline."""

from __future__ import annotations

import unittest

from tests.support import HAS_MANIFEST, ROOT

from countersign_core import m_source, model_rules as mr, pbip_model as pm, rules
from countersign_core.project import Project
from countersign_core.service_scan import identity_patterns_for

FEC = ROOT / "powerbi" / "FEC.SemanticModel"
FEC_FINGERPRINT = "2ef9eb30b3537665"      # the same with CRLF (Desktop) or LF (a Linux checkout) line endings
MARTS = {"Independent Expenditures": "fct_independent_expenditures", "Candidates": "dim_candidates",
         "Committees": "dim_committees"}


class FecModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project = Project(ROOT)
        cls.patterns = identity_patterns_for(cls.project)
        cls.model = pm.read_model("powerbi/FEC.SemanticModel", FEC, 2048 * 1024, cls.patterns)
        names, why = mr._dbt_models(cls.project)
        cls.findings = {(f.rule_id, f.subject): f
                        for f in mr.check_model(cls.model, mr.load_book(cls.project), names, why, cls.patterns)}

    def test_it_is_configured_in_the_demo(self):
        self.assertIn("powerbi/FEC.SemanticModel", [c for c, _ in pm.models_from_settings(self.project).folders])

    def test_read_cleanly_and_pinned(self):
        self.assertIsNone(self.model.problem)
        self.assertEqual(self.model.not_checked, [])
        self.assertEqual(self.model.content_fingerprint, FEC_FINGERPRINT)
        c = pm.counts(self.model)
        self.assertEqual((c["tables"], c["columns"], c["measures"], c["relationships"], c["synonyms"]),
                         (7, 69, 4, 5, 2))

    def test_no_person_anywhere(self):
        self.assertEqual(self.model.restricted, [])
        self.assertEqual(self.model.restricted_names, set())

    def test_three_tables_read_the_exported_marts(self):
        for table, mart in MARTS.items():
            t = next(t for t in self.model.tables if t.name == table)
            self.assertEqual(t.source.kind, m_source.FILE)
            self.assertEqual(list(t.source.link_names), [mart])

    @unittest.skipUnless(HAS_MANIFEST, "needs the dbt manifest (dbt parse) for the dbt link")
    def test_each_table_links_to_its_dbt_mart(self):
        for table, mart in MARTS.items():
            f = self.findings[(mr.SOURCE, table)]
            self.assertEqual(f.status, rules.PASSED)
            self.assertIn(f"dbt: {mart}", f.notes)

    def test_desktops_date_tables_are_calculated_and_hidden(self):
        auto = [t for t in self.model.tables if t.name.startswith(("LocalDateTable_", "DateTableTemplate_"))]
        self.assertEqual(len(auto), 4)
        self.assertTrue(all(t.hidden and t.source.kind == m_source.CALCULATED for t in auto))

    def test_year_columns(self):
        # Desktop rewrote the fact table and set election_cycle to Sum; it left Candidates alone, so election_year
        # still has no summarize setting in its file: not checked, never passed
        cycle = self.findings[(mr.ID_COLUMNS, "Independent Expenditures[election_cycle]")]
        self.assertEqual((cycle.status, cycle.reasons),
                         (rules.FAILED, ["a year column set to Sum: set Summarize by to Don't summarize"]))
        self.assertEqual(self.findings[(mr.ID_COLUMNS, "Candidates[election_year]")].status, rules.NOT_CHECKED)

    def test_id_columns_are_text_and_hidden_on_the_fact_table(self):
        for column in ("ie_id", "spender_id", "candidate_id"):
            self.assertEqual(self.findings[(mr.ID_COLUMNS, f"Independent Expenditures[{column}]")].status, mr.NOTHING)
            self.assertEqual(self.findings[(mr.COLUMN_DESC, f"Independent Expenditures[{column}]")].status, mr.NOTHING)

    def test_measures(self):
        self.assertEqual(self.findings[(mr.MEASURE_DESC, "Independent Expenditures[Total Independent Expenditures]")]
                         .status, rules.PASSED)
        self.assertEqual(self.findings[(mr.MEASURE_DESC, "Independent Expenditures[Candidates Targeted]")].status,
                         rules.PASSED)
        blank = self.findings[(mr.MEASURE_DESC, "Independent Expenditures[Independent Expenditures Opposing]")]
        self.assertEqual((blank.status, blank.reasons), (rules.FAILED, ["description is missing"]))
        helper = self.findings[(mr.MEASURE_DESC, "Independent Expenditures[_Rows]")]
        self.assertEqual((helper.status, helper.notes), (rules.PASSED, ["supporting measure"]))

    def test_synonyms_on_amount(self):
        amount = next(c for c in self.model.columns if c.table == "Independent Expenditures" and c.name == "amount")
        self.assertEqual(sorted(amount.synonyms), ["spend", "spending"])


if __name__ == "__main__":
    unittest.main()
