"""A Power BI model's level for AI drafting (Connectors C6, commit 1): the folder entries in organization.yml, Countersign's
suggestion from lineage, the rule for a level below it, who may receive the model's metadata, and the Status lines.
All offline: no model is called."""

from __future__ import annotations

import copy
import dataclasses
import unittest

from tests.support import HAS_MANIFEST, MODEL_FIXTURE, MODEL_FIXTURE_REL, ROOT, ScanProject

from ai_gateway import Gateway
from countersign_core import m_source, model_levels as ml, pbip_model as pm, settings as org, settings_edit
from countersign_core.ai_policy import load_policy
from countersign_core.policy_baseline import DEMO_MODEL_LEVELS
from countersign_core.project import Project
from countersign_core.service_scan import identity_patterns_for

FEC_REL = "powerbi/FEC.SemanticModel"
REASON = "Made-up sales data with no real customers in it"


def problems(value):
    return org.value_problems("model_source.folders", value)


class FolderEntries(unittest.TestCase):
    def test_a_plain_folder_still_works(self):
        self.assertEqual(problems([MODEL_FIXTURE_REL]), [])
        self.assertEqual(org.model_entry(MODEL_FIXTURE_REL),
                         {"folder": MODEL_FIXTURE_REL, "sensitivity": None, "lowered_because": None, "owner": None})

    def test_a_map_with_every_key(self):
        entry = {"folder": FEC_REL, "sensitivity": "internal", "lowered_because": REASON, "owner": "a-signer"}
        self.assertEqual(problems([entry]), [])
        self.assertEqual(org.model_entry(entry), entry)

    def test_each_level_is_accepted_and_nothing_else(self):
        for level in org.LEVELS:
            self.assertEqual(problems([{"folder": FEC_REL, "sensitivity": level}]), [], level)
        for bad in ("secret", "", 3, None):
            found = problems([{"folder": FEC_REL, "sensitivity": bad}])
            self.assertTrue(any(".sensitivity: must be one of" in p for p in found), (bad, found))

    def test_a_map_needs_a_folder_and_known_keys(self):
        self.assertIn("model_source.folders[0]: a folder entry written as a map needs folder:",
                      problems([{"sensitivity": "public"}]))
        found = problems([{"folder": FEC_REL, "sensitivty": "public"}])
        self.assertTrue(any("unknown key (did you mean sensitivity?)" in p for p in found), found)

    def test_lowered_because_needs_a_level_and_a_sentence(self):
        self.assertTrue(any("only goes with a sensitivity level" in p
                            for p in problems([{"folder": FEC_REL, "lowered_because": REASON}])))
        self.assertTrue(any("must be a sentence" in p
                            for p in problems([{"folder": FEC_REL, "sensitivity": "public", "lowered_because": "ok"}])))
        self.assertTrue(any("at most" in p for p in problems(
            [{"folder": FEC_REL, "sensitivity": "public", "lowered_because": "x" * 600}])))

    def test_owner_is_a_signer_id(self):
        self.assertTrue(any(".owner: must be a signer ID" in p
                            for p in problems([{"folder": FEC_REL, "owner": "Not An ID!"}])))

    def test_the_folder_rules_still_apply_inside_a_map(self):
        self.assertTrue(any("must be a PBIP semantic model folder" in p
                            for p in problems([{"folder": "powerbi/FEC", "sensitivity": "public"}])))
        self.assertTrue(any("listed twice" in p for p in problems([FEC_REL, {"folder": FEC_REL}])))

    def test_the_demo_entries_are_the_pinned_ones(self):
        block = org.load_setting(Project(ROOT), "model_source")
        found = {e["folder"]: (e["sensitivity"], e["lowered_because"] is not None)
                 for e in map(org.model_entry, block["folders"])}
        self.assertEqual(found, DEMO_MODEL_LEVELS)

    def test_the_reader_keeps_each_entry(self):
        plan = pm.models_from_settings(Project(ROOT))
        self.assertEqual(plan.entries[FEC_REL]["sensitivity"], "public")
        self.assertIsNone(plan.entries[MODEL_FIXTURE_REL]["sensitivity"])
        self.assertIn(FEC_REL, [c for c, _ in plan.folders])


class Suggestion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        patterns = identity_patterns_for(Project(ROOT))
        cls.contoso = pm.read_model(MODEL_FIXTURE_REL, MODEL_FIXTURE, 2048 * 1024, patterns)
        cls.fec = pm.read_model(FEC_REL, ROOT / FEC_REL, 2048 * 1024, patterns)

    @staticmethod
    def nodes(**levels):
        return {name: {"name": name, "resource_type": "model",
                       **({"config": {"meta": {"sensitivity": level}}} if level else {})}
                for name, level in levels.items()}

    def test_every_table_traced_to_public_marts_suggests_public(self):
        s = ml.suggest(self.fec, self.nodes(fct_independent_expenditures="public", dim_candidates="public",
                                            dim_committees="public"), None, "confidential")
        self.assertEqual((s.level, s.basis, s.problem), ("public", "3 tables, 3 dbt models, all public", None))

    def test_the_highest_traced_level_wins(self):
        s = ml.suggest(self.fec, self.nodes(fct_independent_expenditures="internal", dim_candidates="public",
                                            dim_committees="public"), None, "confidential")
        self.assertEqual(s.level, "internal")

    def test_an_unclassified_or_missing_dbt_model_counts_as_unclassified(self):
        s = ml.suggest(self.fec, self.nodes(fct_independent_expenditures=None, dim_candidates="public",
                                            dim_committees="public"), None, "confidential")
        self.assertEqual(s.level, "confidential")
        self.assertIn("1 traced to an unclassified dbt model", s.basis)
        s = ml.suggest(self.fec, self.nodes(dim_candidates="public"), None, "confidential")
        self.assertEqual(s.level, "confidential")
        self.assertIn("2 not traced to a dbt model", s.basis)

    def test_untraced_tables_suggest_unclassified_and_derived_tables_are_left_out(self):
        s = ml.suggest(self.contoso, {}, None, "confidential")
        self.assertEqual((s.level, s.basis), ("confidential", "6 tables, 6 not traced to a dbt model"))

    def test_no_manifest_is_not_checked_when_a_table_could_link(self):
        s = ml.suggest(self.fec, None, "no manifest yet", "confidential")
        self.assertIsNone(s.level)
        self.assertEqual(s.problem, "Countersign's suggestion needs the dbt manifest: no manifest yet")

    # ---- every source of a table counts, not only the first (L1)
    SQL = 'Sql.Database("sql.contoso.example", "SalesDW")'

    def one_table(self, m_text, queries=None):
        """The model with one table left, reading m_text."""
        table = copy.copy(next(t for t in self.fec.tables if t.name == "Candidates"))
        table.name, table.source_restricted = "Mixed", False
        table.source = m_source.source_of(m_text, queries or {}, {})
        table.origins = m_source.sources_of(m_text, queries or {}, {})
        return dataclasses.replace(self.fec, tables=[table])

    def item(self, name):
        return self.SQL + '{[Schema="dbo", Item="' + name + '"]}[Data]'

    def suggested(self, m_text, nodes, queries=None):
        return ml.suggest(self.one_table(m_text, queries), nodes, None, "confidential")

    def test_a_merged_table_takes_the_highest_level_of_all_its_sources(self):
        merged = f"Table.NestedJoin({self.item('Orders')}, \"k\", {self.item('Pay')}, \"k\", \"p\")"
        s = self.suggested(merged, self.nodes(orders="public", pay="restricted"))
        self.assertEqual((s.level, s.basis), ("restricted", "1 table, 2 dbt models"))
        s = self.suggested(merged, self.nodes(orders="public", pay="public"))
        self.assertEqual((s.level, s.basis), ("public", "1 table, 2 dbt models, all public"))

    def test_native_sql_takes_the_highest_level_of_every_table_it_reads(self):
        sql = f"Value.NativeQuery({self.SQL}, \"SELECT * FROM dbo.Orders o JOIN dbo.Pay p ON p.k = o.k\")"
        self.assertEqual(self.suggested(sql, self.nodes(orders="public", pay="internal")).level, "internal")

    def test_a_second_source_that_traces_to_nothing_counts_as_unclassified(self):
        for other in ('Csv.Document(File.Contents("C:\\files\\targets.csv"))', self.item("Unknown"),
                      'Contoso.Feed("x")', 'Json.Document(Web.Contents("https://feed.contoso.example/r"))'):
            s = self.suggested(f"Table.Combine({{{self.item('Orders')}, {other}}})", self.nodes(orders="public"))
            self.assertEqual((s.level, s.basis), ("confidential", "1 table, 1 dbt model, all public, 1 with another "
                                                                  "source not traced to a dbt model"), other)

    def test_a_source_reached_through_another_query_counts(self):
        s = self.suggested("Table.Combine({First, Second})", self.nodes(orders="public", pay="restricted"),
                           {"First": self.item("Orders"), "Second": self.item("Pay")})
        self.assertEqual(s.level, "restricted")

    def test_the_suggestion_is_never_lower_than_the_first_source_alone_gave(self):
        """The rule before L1 took the first dbt model found by name. Every mix of levels: at least as strict now."""
        def before(table, nodes):
            node = next((nodes[n.lower()] for n in table.source.link_names if n.lower() in nodes), None)
            level = node and node.get("config", {}).get("meta", {}).get("sensitivity")
            return level or "confidential"
        a, b = self.item("Orders"), self.item("Pay")
        queries = {"First": a, "Second": b}
        shapes = [a, f"Table.Combine({{{a}, {b}}})", f"Table.Combine({{{b}, {a}}})", "Table.Combine({First, Second})",
                  f"Value.NativeQuery({self.SQL}, \"SELECT * FROM dbo.Orders, dbo.Pay\")", "First",
                  f"let x = {b} in {a}", 'Contoso.Feed("x")']
        checked = 0
        for shape in shapes:
            for one in (*ml.LEVELS, None, "missing"):
                for two in (*ml.LEVELS, None, "missing"):
                    nodes = self.nodes(**{k: v for k, v in (("orders", one), ("pay", two)) if v != "missing"})
                    model = self.one_table(shape, queries)
                    now = ml.suggest(model, nodes, None, "confidential").level
                    was = before(model.tables[0], nodes)
                    self.assertGreaterEqual(ml.LEVELS.index(now), ml.LEVELS.index(was), (shape, one, two))
                    checked += 1
        self.assertEqual(checked, 288)

    @unittest.skipUnless(HAS_MANIFEST, "needs the dbt manifest (dbt parse)")
    def test_the_real_fec_model_suggests_public(self):
        project = Project(ROOT)
        plan = pm.models_from_settings(project)
        found = ml.levels(project, plan, {c: (self.fec if c == FEC_REL else self.contoso) for c, _ in plan.folders})
        self.assertEqual((found[FEC_REL].suggestion.level, found[FEC_REL].problem), ("public", None))
        self.assertEqual(found[MODEL_FIXTURE_REL].effective, "confidential")


class Levels(unittest.TestCase):
    PUBLIC = ml.Suggestion("public", "basis")
    CONF = ml.Suggestion("confidential", "basis")
    UNKNOWN = ml.Suggestion(None, "basis", "needs the dbt manifest")

    def level(self, suggestion, **entry):
        return ml.model_level({"folder": FEC_REL, **entry}, suggestion, "confidential")

    def test_no_level_is_unclassified(self):
        lv = self.level(self.PUBLIC)
        self.assertEqual((lv.level, lv.piece_level, lv.effective, lv.problem), (None, None, "confidential", None))

    def test_no_level_takes_a_higher_suggestion(self):
        lv = self.level(ml.Suggestion("restricted", "basis"))
        self.assertEqual((lv.piece_level, lv.effective), ("restricted", "restricted"))

    def test_at_or_above_the_suggestion_needs_nothing(self):
        for level in ("public", "internal", "restricted"):
            self.assertIsNone(self.level(self.PUBLIC, sensitivity=level).problem, level)

    def test_below_the_suggestion_needs_a_reason(self):
        lv = self.level(self.CONF, sensitivity="internal")
        self.assertEqual(lv.problem, "the model's level internal is below Countersign's suggestion confidential (basis): "
                                     "add lowered_because to the model's entry in organization.yml, or raise the level")
        lv = self.level(self.CONF, sensitivity="internal", lowered_because=REASON)
        self.assertIsNone(lv.problem)
        self.assertTrue(lv.lowered)
        self.assertIn(REASON, lv.where_from())

    def test_an_unknown_suggestion_blocks_a_level_unless_a_reason_is_given(self):
        self.assertIn("can't be compared", self.level(self.UNKNOWN, sensitivity="public").problem)
        self.assertIsNone(self.level(self.UNKNOWN, sensitivity="public", lowered_because=REASON).problem)
        self.assertIsNone(self.level(self.UNKNOWN, sensitivity="restricted").problem)
        self.assertIsNone(self.level(self.UNKNOWN).problem)


class WhoMayReceive(unittest.TestCase):
    def test_the_ceiling_matches_the_gateways_for_every_audience(self):
        gateway = Gateway(env={}, responder=lambda *a: "")
        policy = load_policy(Project(ROOT))
        for audience in ("claude", "gemini", "ollama", "mcp_agent", "someone_else"):
            self.assertEqual(ml.ceiling(policy, audience), gateway._ceiling(audience), audience)

    def test_may_receive(self):
        policy = load_policy(Project(ROOT))
        public = ml.model_level({"folder": FEC_REL, "sensitivity": "public"}, Levels.PUBLIC, "confidential")
        internal = ml.model_level({"folder": FEC_REL, "sensitivity": "internal"}, Levels.PUBLIC, "confidential")
        unclassified = ml.model_level({"folder": FEC_REL}, Levels.PUBLIC, "confidential")
        restricted = ml.model_level({"folder": FEC_REL, "sensitivity": "restricted"}, Levels.PUBLIC, "confidential")
        refused = ml.model_level({"folder": FEC_REL, "sensitivity": "internal"}, Levels.CONF, "confidential")
        self.assertTrue(ml.may_receive(policy, "gemini", public))
        self.assertFalse(ml.may_receive(policy, "gemini", internal))
        self.assertTrue(ml.may_receive(policy, "claude", internal))
        for lv in (unclassified, restricted, refused):
            for audience in ("claude", "gemini", "ollama", "mcp_agent"):
                self.assertFalse(ml.may_receive(policy, audience, lv), (lv, audience))


class StatusLines(ScanProject):
    def test_the_made_up_model_unclassified_sends_nothing(self):
        lines = ml.status_lines(self.project)
        self.assertEqual(len(lines), 1)
        self.assertIn("Contoso Sales.SemanticModel: level confidential (no level set: unclassified", lines[0])
        self.assertIn("Nothing may be sent", lines[0])

    def test_a_lowered_level_shows_its_reason_or_why_it_is_refused(self):
        entry = {"folder": MODEL_FIXTURE_REL, "sensitivity": "internal"}
        settings_edit.set_value(self.project.settings, "model_source.folders", [entry])
        line = ml.status_lines(self.project)[0]
        self.assertIn("Not checked for drafting: the model's level internal can't be compared", line)
        settings_edit.set_value(self.project.settings, "model_source.folders", [{**entry, "lowered_because": REASON}])
        line = ml.status_lines(self.project)[0]
        self.assertIn(f"lowered below the suggestion because: {REASON}", line)
        self.assertIn("May draft with: claude, ollama.", line)           # gemini is public only

    def test_restricted_sends_nothing(self):
        settings_edit.set_value(self.project.settings, "model_source.folders",
                                [{"folder": MODEL_FIXTURE_REL, "sensitivity": "restricted"}])
        self.assertIn("Nothing from this model reaches AI (restricted)", ml.status_lines(self.project)[0])

    def test_no_provider_allowed(self):
        settings_edit.set_value(self.project.settings, "adapters.ai_providers", [])
        settings_edit.set_value(self.project.settings, "model_source.folders",
                                [{"folder": MODEL_FIXTURE_REL, "sensitivity": "public", "lowered_because": REASON}])
        self.assertIn("No AI provider is allowed", ml.status_lines(self.project)[0])

    def test_the_adapter_off(self):
        settings_edit.set_value(self.project.settings, "adapters.model_source", "none")
        self.assertEqual(ml.status_lines(self.project),
                         ["Not checked: adapters.model_source is none: no Power BI model files are read"])


if __name__ == "__main__":
    unittest.main()
