"""Reading a whole Power BI model from its PBIP files (Connectors C5, R-047): the made-up model's counts, keys, places
and fingerprints; people restricted (R-037); and every way a model or file is "not checked" (R-072). All offline."""

from __future__ import annotations

import shutil
import unittest

from tests.support import MODEL_FIXTURE, MODEL_FIXTURE_REL, ModelCopy, ScanProject, make_directory_link

from countersign_core import m_source as ms
from countersign_core import pbip_model as pm
from countersign_core.service_scan import identity_patterns

MAX = 2048 * 1024
PATTERNS = identity_patterns()
# The fixture's content fingerprint: what the reader keeps from the made-up model. A deliberate change to the fixture
# (or to what the reader keeps) updates this pin in the same commit.
FIXTURE_FINGERPRINT = "cb80b6d644d0f45d"   # C8a commit 3 added the Metrics table
PLANTED = ("jordan", "C:\\Users", "personal/")


def fixture_model() -> pm.Model:
    return pm.read_model(MODEL_FIXTURE_REL, MODEL_FIXTURE, MAX, PATTERNS)


class TheFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = fixture_model()

    def test_reads_cleanly(self):
        self.assertIsNone(self.model.problem)
        self.assertEqual(self.model.not_checked, [])
        self.assertEqual(self.model.left_alone, ["diagramLayout.json"])
        self.assertEqual((self.model.key, self.model.name, self.model.pbism_version),
                         ("contoso-sales", "Contoso Sales", "4.2"))
        self.assertEqual(self.model.logical_id, "0c0a0000-0000-4000-8000-00000000c0de")

    def test_counts(self):
        c = pm.counts(self.model)
        self.assertEqual((c["files_read"], c["tables"], c["columns"], c["columns_visible"], c["columns_hidden"]),
                         (21, 10, 24, 18, 6))
        self.assertEqual(c["tables_by_kind"], {"Power Query": 6, "calculated": 2, "entered data": 1,
                                               "calculation group": 1, "no partition": 0})
        self.assertEqual((c["columns_described"], c["measures"], c["measures_described"], c["measures_in_folders"]),
                         (13, 5, 3, 4))
        self.assertEqual((c["relationships"], c["synonyms"], c["synonym_tables"], c["synonym_items"], c["cultures"]),
                         (4, 9, 3, 4, 1))
        self.assertEqual((c["roles"], c["role_permissions"], c["expressions"], c["parameters"]), (1, 1, 2, 2))
        self.assertEqual(c["sources"], {ms.DATABASE: 1, ms.NATIVE_SQL: 2, ms.FILE: 1, ms.WEB: 0, ms.CALCULATED: 3,
                                        ms.ENTERED: 1, ms.UNKNOWN: 2})
        self.assertEqual(c["restricted"], 4)

    def test_each_table_source(self):
        got = {t.name: (t.kind, t.source.kind, t.source.objects) for t in self.model.tables}
        self.assertEqual(got["Sales"], ("Power Query", ms.NATIVE_SQL, ("dbo.Orders", "dbo.Returns")))
        self.assertEqual(got["Customers"], ("Power Query", ms.DATABASE, ("dbo.Customer",)))
        self.assertEqual(got["Targets"], ("Power Query", ms.FILE, ("targets.csv",)))
        self.assertEqual(got["Returns"], ("Power Query", ms.NATIVE_SQL, ("dbo.Orders", "dbo.Returns")))
        self.assertEqual(got["Date"], ("calculated", ms.CALCULATED, ()))
        self.assertEqual(got["Regions"], ("entered data", ms.ENTERED, ()))
        self.assertEqual(got["Time Intelligence"][0], "calculation group")
        self.assertEqual(got["Legacy Orders"][1], ms.UNKNOWN)
        self.assertEqual(got["Partner Feed"][1], ms.UNKNOWN)
        targets = next(t for t in self.model.tables if t.name == "Targets")
        self.assertTrue(targets.source_restricted)
        self.assertFalse(next(t for t in self.model.tables if t.name == "Sales").source_restricted)

    def test_columns_keep_summarize_hidden_and_not_set(self):
        cols = {(c.table, c.name): c for c in self.model.columns}
        self.assertEqual(cols[("Sales", "CustomerID")].summarize_by, "sum")
        self.assertEqual(cols[("Customers", "CustomerKey")].summarize_by, "none")
        self.assertTrue(cols[("Customers", "CustomerKey")].hidden)
        self.assertIsNone(cols[("Returns", "OrderID")].summarize_by)          # not set in the file
        self.assertTrue(cols[("Returns", "OrderID")].numeric)
        self.assertFalse(cols[("Customers", "CustomerCode")].numeric)
        self.assertTrue(cols[("Sales", "Net Amount")].calculated)

    def test_measures_keep_folders_and_descriptions(self):
        ms_ = {m.name: m for m in self.model.measures}
        self.assertEqual(ms_["Net Revenue"].display_folder, "Revenue")
        self.assertTrue(ms_["Net Revenue"].description.startswith("Revenue from completed orders"))
        self.assertIsNone(ms_["Order Count"].description)
        self.assertTrue(ms_["_Rows"].hidden)
        self.assertEqual(ms_["Margin %"].expression.splitlines()[0], "DIVIDE(")

    def test_keys_places_and_lineage_tags_for_c6_and_c7(self):
        m = next(x for x in self.model.measures if x.name == "Net Revenue")
        self.assertEqual(m.key, "pbi:contoso-sales:measure:Sales:Net Revenue")
        self.assertEqual(m.lineage_tag, "0c0a0000-0000-4000-8000-000000000101")
        self.assertEqual(m.place.file, "definition/tables/Sales.tmdl")
        self.assertEqual(m.place.description_lines, (5, 5))
        self.assertEqual(m.place.line, 6)
        undescribed = next(x for x in self.model.measures if x.name == "Order Count")
        self.assertIsNone(undescribed.place.description_lines)
        self.assertTrue(all(x.fingerprint.startswith("sha256:")
                            for x in [*self.model.tables, *self.model.columns, *self.model.measures]))
        self.assertEqual(len({x.key for x in [*self.model.tables, *self.model.columns, *self.model.measures]}), 39)

    def test_synonyms_skip_the_name_and_generated_or_suggested_terms(self):
        amount = next(c for c in self.model.columns if (c.table, c.name) == ("Sales", "Amount"))
        self.assertEqual(amount.synonyms, ("revenue", "sales amount"))
        sales = next(t for t in self.model.tables if t.name == "Sales")
        self.assertEqual(sales.synonyms, ("orders",))

    def test_ai_instructions(self):
        cp = self.model.copilot
        self.assertEqual((cp.instructions_chars is not None, cp.schema, cp.verified_answers), (True, True, 1))

    def test_people_are_restricted_and_say_only_where(self):
        where = {r.where for r in self.model.restricted}
        self.assertEqual(where, {"expression DataFolder", "measure Sales[Notes Link] expression",
                                 "partition Targets source", "role Region Managers"})
        for r in self.model.restricted:
            for planted in PLANTED:
                self.assertNotIn(planted, r.where)

    def test_content_fingerprint_is_pinned_and_the_same_twice(self):
        self.assertEqual(self.model.content_fingerprint, FIXTURE_FINGERPRINT)
        again = fixture_model()
        self.assertEqual(again.content_fingerprint, self.model.content_fingerprint)
        self.assertEqual([(x.key, x.fingerprint) for x in again.columns],
                         [(x.key, x.fingerprint) for x in self.model.columns])


class Changes(ModelCopy):
    def read(self) -> pm.Model:
        return pm.read_model("copy", self.folder, MAX, PATTERNS)

    def test_editing_one_measure_changes_only_its_fingerprint(self):
        before = {x.key: x.fingerprint for x in [*self.read().measures, *self.read().columns]}
        path = self.folder / "definition" / "tables" / "Sales.tmdl"
        path.write_bytes(path.read_bytes().replace(b"DISTINCTCOUNT(Sales[OrderID])", b"COUNT(Sales[OrderID])"))
        after = {x.key: x.fingerprint for x in [*self.read().measures, *self.read().columns]}
        changed = [k for k in before if before[k] != after[k]]
        self.assertEqual(changed, ["pbi:contoso-sales:measure:Sales:Order Count"])

    def test_an_organization_pattern_restricts_too(self):
        self.write("definition/tables/Extra.tmdl",
                   "/// Kept on \\\\files.contoso.example\\home\\sam\\notes.\ntable Extra\n\tcolumn A\n\t\tdataType: string\n")
        org = identity_patterns({"home_share": r'(?i)\\\\files\.contoso\.example\\home\\[^\\\s"'']+'})
        model = pm.read_model("copy", self.folder, MAX, org)
        self.assertIn("table Extra description", {r.where for r in model.restricted})
        self.assertNotIn("table Extra description", {r.where for r in self.read().restricted})

    def test_a_restricted_name_is_never_shown(self):
        self.write("definition/tables/Personal.tmdl", "table 'jordan.sample@contoso.example'\n\tcolumn A\n"
                                                      "\t\tdataType: string\n")
        model = self.read()
        name = "jordan.sample@contoso.example"
        self.assertEqual(model.shown(name), pm.HIDDEN_NAME)
        self.assertIn("table name", {r.where for r in model.restricted})


class NotChecked(ModelCopy):
    def read(self, folder=None) -> pm.Model:
        return pm.read_model("models/copy", folder or self.folder, MAX, PATTERNS)

    def test_folder_missing(self):
        model = self.read(self.base / "Nowhere.SemanticModel")
        self.assertEqual(model.problem, "folder not found: models/copy")

    def test_model_bim_instead_of_tmdl(self):
        shutil.rmtree(self.folder / "definition")
        self.write("model.bim", "{}")
        self.assertIn("model.bim (TMSL), which Countersign doesn't read", self.read().problem)

    def test_no_pbism(self):
        (self.folder / "definition.pbism").unlink()
        self.assertEqual(self.read().problem, "not a PBIP semantic model folder: definition.pbism is missing")

    def test_a_file_that_wont_parse_is_not_checked_and_its_items_are_missing(self):
        self.write("definition/tables/Broken.tmdl", "table Broken\n\t\t\tcolumn Deep\n")
        model = self.read()
        self.assertIsNone(model.problem)
        self.assertEqual([f for f, _ in model.not_checked], ["definition/tables/Broken.tmdl"])
        self.assertIn("line 2: indented deeper", model.not_checked[0][1])
        self.assertNotIn("Broken", [t.name for t in model.tables])
        self.assertNotIn("definition/tables/Broken.tmdl", model.files_read)

    def test_a_file_too_big_is_not_checked(self):
        self.write("definition/tables/Huge.tmdl", "table Huge\n" + "\t/// x\n\tcolumn C\n" * 1)
        model = pm.read_model("copy", self.folder, 2 * 1024, PATTERNS)
        self.assertTrue(any("too big to be a model file" in r for _, r in model.not_checked))

    def test_a_link_inside_the_folder_is_not_checked(self):
        outside = self.base / "elsewhere"
        outside.mkdir()
        (outside / "x.tmdl").write_text(f"table X\n\t/// {self.MARKER}\n\tcolumn C\n", encoding="utf-8")
        make_directory_link(self.folder / "definition" / "linked", outside)
        model = self.read()
        self.assertIn(("definition/linked", "definition/linked: a link isn't followed"), model.not_checked)
        self.assertNotIn("X", [t.name for t in model.tables])

    def test_no_copilot_folder_means_ai_instructions_not_set(self):
        shutil.rmtree(self.folder / "Copilot")
        cp = self.read().copilot
        self.assertFalse(cp.present)
        self.assertIsNone(cp.instructions_chars)

    def test_linguistic_metadata_that_isnt_json(self):
        self.write("definition/cultures/en-US.tmdl", "cultureInfo en-US\n\tlinguisticMetadata =\n\t\t\t<xml/>\n"
                                                     "\t\tcontentType: xml\n")
        model = self.read()
        self.assertTrue(any("isn't JSON" in p for p in model.synonym_problems))


class FromSettings(ScanProject):
    def test_the_fixture_is_configured(self):
        plan = pm.models_from_settings(self.project)
        self.assertIsNone(plan.problem)
        self.assertEqual([c for c, _ in plan.folders], [MODEL_FIXTURE_REL])
        self.assertTrue(plan.folders[0][1].is_dir())
        self.assertEqual(plan.max_bytes, 2048 * 1024)

    def test_adapter_none_and_no_folders_are_not_checked_with_the_reason(self):
        from countersign_core import settings_edit
        settings_edit.set_value(self.project.settings, "model_source.folders", [])
        self.assertEqual(pm.models_from_settings(self.project).problem,
                         "model_source.folders is empty: add a *.SemanticModel folder")
        settings_edit.set_value(self.project.settings, "adapters.model_source", "none")
        self.assertEqual(pm.models_from_settings(self.project).problem,
                         "adapters.model_source is none: no Power BI model files are read")


if __name__ == "__main__":
    unittest.main()
