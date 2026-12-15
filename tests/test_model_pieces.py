"""What one Power BI model item may send to AI (Connectors C6, commit 1): DAX stripping, the level of each piece, and what
is never built. Uses the made-up model (contoso.example) and its planted people. All offline: no model is called."""

from __future__ import annotations

import unittest

from tests.support import MODEL_FIXTURE, MODEL_FIXTURE_REL, ROOT, ModelCopy

from countersign_core import model_levels as ml, model_pieces as mp, pbip_model as pm
from countersign_core.ai_policy import STRIP_COMMENTS, STRIP_LITERALS
from countersign_core.project import Project
from countersign_core.service_scan import identity_patterns_for

PEOPLE = ("jordan.sample", "jordan_contoso_example", "Users\\jordan")   # planted in the made-up model
NEVER = PEOPLE + ("Csv.Document", "File.Contents", "Sql.Database", "Parquet.Document", "DataFolder",
                  "contoso-sql", "IsParameterQuery")
REASON = "Made-up sales data with no real customers in it"


def level(sensitivity="internal", suggestion="confidential", **extra):
    entry = {"folder": MODEL_FIXTURE_REL, "sensitivity": sensitivity, "lowered_because": REASON, **extra}
    return ml.model_level(entry, ml.Suggestion(suggestion, "basis"), "confidential")


class StripExpression(unittest.TestCase):
    def strip(self, text, mode=STRIP_LITERALS):
        return mp.strip_expression(text, mode)

    def test_comments_are_always_removed(self):
        for mode in (STRIP_LITERALS, STRIP_COMMENTS):
            self.assertEqual(self.strip("SUM(T[a]) // a note\n-- another\n/* a\nblock */ + 1", mode), "SUM(T[a])\n  + 1")

    def test_literals_become_a_placeholder(self):
        self.assertEqual(self.strip('CALCULATE([X], T[a] = "oppose")'), 'CALCULATE([X], T[a] = "…")')
        self.assertEqual(self.strip('T[a] = "say ""hi"" now" && T[b] = "y"'), 'T[a] = "…" && T[b] = "…"')

    def test_strip_comments_keeps_literals(self):
        self.assertEqual(self.strip('T[a] = "oppose" // why', STRIP_COMMENTS), 'T[a] = "oppose"')

    def test_names_are_not_literals(self):
        self.assertEqual(self.strip("SUM('Sales ''EU'''[Net -- Amount]) + [x // y]"),
                         "SUM('Sales ''EU'''[Net -- Amount]) + [x // y]")

    def test_comment_markers_inside_a_literal_stay_inside_it(self):
        self.assertEqual(self.strip('"https://contoso.example/a" & T[b]'), '"…" & T[b]')
        self.assertEqual(self.strip('"https://contoso.example/a"', STRIP_COMMENTS), '"https://contoso.example/a"')

    def test_an_unclosed_literal_or_comment_runs_to_the_end(self):
        self.assertEqual(self.strip('T[a] = "jordan.sample is here'), 'T[a] = "…"')
        self.assertEqual(self.strip("T[a] /* jordan.sample"), "T[a]")

    def test_an_unknown_mode_is_refused(self):
        with self.assertRaises(ValueError):
            mp.strip_expression("x", "keep_everything")

    def test_expression_levels(self):
        self.assertEqual(mp.expression_level(level("public", "public"), STRIP_LITERALS), "public")
        self.assertEqual(mp.expression_level(level("public", "public"), STRIP_COMMENTS), "confidential")
        self.assertEqual(mp.expression_level(level("restricted"), STRIP_COMMENTS), "restricted")
        unclassified = ml.model_level({"folder": MODEL_FIXTURE_REL}, ml.Suggestion("public", "b"), "confidential")
        self.assertIsNone(mp.expression_level(unclassified, STRIP_COMMENTS))


class ItemPieces(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patterns = identity_patterns_for(Project(ROOT))
        cls.model = pm.read_model(MODEL_FIXTURE_REL, MODEL_FIXTURE, 2048 * 1024, cls.patterns)

    def every(self, lv, mode=STRIP_LITERALS):
        return [mp.item_pieces(self.model, t, i, lv, mode, self.patterns) for t, i in mp.model_items(self.model)]

    def item(self, key, lv=None, mode=STRIP_LITERALS, dbt_link=None, neighbours=mp.DEFAULT_NEIGHBOUR_NAMES):
        table, item = next((t, i) for t, i in mp.model_items(self.model) if i.key == key)
        return mp.item_pieces(self.model, table, item, lv or level(), mode, self.patterns, dbt_link, neighbours)

    def test_only_the_two_new_kinds_and_only_the_items_own_sources(self):
        for result in self.every(level()):
            for piece in result.pieces:
                self.assertIn(piece.kind, mp.KINDS)
                self.assertTrue(piece.source.startswith(("pbi:contoso-sales:",)), piece.source)

    def test_people_m_and_connections_are_never_in_a_piece_below_restricted(self):
        for mode in (STRIP_LITERALS, STRIP_COMMENTS):
            for result in self.every(level(), mode):
                for piece in result.pieces:
                    if piece.sensitivity == "restricted":
                        continue
                    for word in NEVER:
                        self.assertNotIn(word, piece.text, (mode, piece.source))

    def test_with_literals_stripped_no_person_is_in_any_piece_at_all(self):
        for result in self.every(level()):
            for piece in result.pieces:
                for word in PEOPLE:
                    self.assertNotIn(word, piece.text, piece.source)

    def test_a_kept_literal_with_a_person_is_restricted(self):
        r = self.item("pbi:contoso-sales:measure:Sales:Notes Link", mode=STRIP_COMMENTS)
        expression = next(p for p in r.pieces if p.kind == mp.EXPRESSION)
        self.assertEqual(expression.sensitivity, "restricted")
        r = self.item("pbi:contoso-sales:measure:Sales:Notes Link")
        self.assertEqual(next(p for p in r.pieces if p.kind == mp.EXPRESSION).text, '"…"')

    def test_metadata_carries_the_models_level(self):
        r = self.item("pbi:contoso-sales:measure:Sales:Net Revenue")
        self.assertEqual({p.sensitivity for p in r.pieces}, {"internal"})
        self.assertEqual([p.source.rsplit(":", 1)[-1] for p in r.pieces],
                         ["Net Revenue", "Net Revenue#description", "Sales#names", "Sales#source",
                          "Net Revenue#expression"])
        self.assertEqual(r.pieces[0].text, r"measure Sales[Net Revenue]; format string: \$#,0.00;(\$#,0.00);\$#,0.00; "
                                           "display folder: Revenue; hidden: no")

    def test_an_unclassified_model_sends_unclassified_pieces(self):
        lv = ml.model_level({"folder": MODEL_FIXTURE_REL}, ml.Suggestion("confidential", "b"), "confidential")
        r = self.item("pbi:contoso-sales:measure:Sales:Net Revenue", lv)
        self.assertEqual({p.sensitivity for p in r.pieces}, {None})

    def test_a_table_with_a_person_in_its_source_sends_nothing_about_it(self):
        r = self.item("pbi:contoso-sales:table:Targets")
        self.assertFalse([p for p in r.pieces if p.source.endswith("#source")])

    def test_the_source_names_only_the_kind_and_a_linked_dbt_model(self):
        r = self.item("pbi:contoso-sales:table:Sales", dbt_link="fct_orders")
        source = next(p for p in r.pieces if p.source.endswith("#source"))
        self.assertEqual(source.text, "Source of table Sales: native SQL; dbt model fct_orders")
        r = self.item("pbi:contoso-sales:table:Customers")
        self.assertEqual(next(p for p in r.pieces if p.source.endswith("#source")).text,
                         "Source of table Customers: database table")

    def test_neighbour_names_are_capped(self):
        r = self.item("pbi:contoso-sales:table:Sales", neighbours=2)
        names = next(p for p in r.pieces if p.source.endswith("#names")).text
        self.assertEqual(names, "Other names in table Sales: columns: OrderID, CustomerID; measures: none")
        r = self.item("pbi:contoso-sales:table:Sales", neighbours=0)
        self.assertFalse([p for p in r.pieces if p.source.endswith("#names")])

    def test_refused_items(self):
        r = self.item("pbi:contoso-sales:table:Sales", level("restricted"))
        self.assertEqual((r.pieces, r.refused), ((), "the model's level is restricted: nothing from it reaches AI"))
        refused = ml.model_level({"folder": MODEL_FIXTURE_REL, "sensitivity": "public"},
                                 ml.Suggestion("confidential", "basis"), "confidential")
        r = self.item("pbi:contoso-sales:table:Sales", refused)
        self.assertEqual(r.pieces, ())
        self.assertIn("below Countersign's suggestion", r.refused)


class PersonInAName(ModelCopy):
    def test_an_item_or_table_whose_name_has_a_person_is_not_built(self):
        self.write("definition/tables/Owners.tmdl",
                   "table Owners\n\tlineageTag: 1\n\n\tcolumn 'jordan.sample@contoso.example notes'\n"
                   "\t\tdataType: string\n\t\tlineageTag: 2\n\t\tsourceColumn: x\n\n\tcolumn Region\n"
                   "\t\tdataType: string\n\t\tlineageTag: 3\n\t\tsourceColumn: r\n\n"
                   "\tpartition Owners = m\n\t\tmode: import\n\t\tsource = Sql.Database(\"s\", \"d\"){[Item=\"Owners\"]}[Data]\n")
        patterns = identity_patterns_for(Project(ROOT))
        model = pm.read_model("models/x", self.folder, 2048 * 1024, patterns)
        self.assertIsNone(model.problem)
        results = {i.name: mp.item_pieces(model, t, i, level(), STRIP_LITERALS, patterns)
                   for t, i in mp.model_items(model) if t.name == "Owners"}
        person = next(name for name in results if "jordan" in name)
        self.assertEqual(results[person].refused, "its name has a person inside it, so nothing about it may be sent")
        self.assertIsNone(results["Region"].refused)
        self.assertFalse([p for p in results["Region"].pieces if "jordan" in p.text])   # left out of its neighbours

class ExpressionTextPolicy(unittest.TestCase):
    def mechanics(self):
        import yaml
        return yaml.safe_load((ROOT / "governance" / "ai_policy.yml").read_text(encoding="utf-8"))

    def test_the_demo_strips_literals_and_allows_the_two_kinds(self):
        from countersign_core.ai_policy import load_policy
        policy = load_policy(Project(ROOT))
        self.assertEqual(policy["expression_text"], STRIP_LITERALS)
        self.assertTrue({"model_metadata", "expression"} <= set(policy["allowed_kinds"]))
        self.assertNotIn("sample_values", policy["allowed_kinds"])

    def test_only_the_two_values_and_the_key_is_required(self):
        from countersign_core.ai_policy import mechanics_problems
        project = Project(ROOT)
        for bad in ("keep_everything", "", None, True):
            data = {**self.mechanics(), "expression_text": bad}
            self.assertTrue(any(p.startswith("expression_text: must be") for p in mechanics_problems(data, [], project)),
                            bad)
        data = self.mechanics()
        del data["expression_text"]
        self.assertIn("expression_text: missing", mechanics_problems(data, [], project))
        self.assertEqual(mechanics_problems({**self.mechanics(), "expression_text": STRIP_COMMENTS}, [], project), [])


if __name__ == "__main__":
    unittest.main()
