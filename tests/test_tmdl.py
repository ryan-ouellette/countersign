"""The TMDL reader (Connectors C5): objects, properties, descriptions, expressions, and every line it refuses to place.
All offline, on made-up text."""

from __future__ import annotations

import unittest

from tests import support  # noqa: F401  (puts scripts/ on the path)

from countersign_core.tmdl import TmdlError, parse, unquote

T = "\t"


def tm(text: str) -> str:
    """Write test TMDL with 4 spaces per level; TMDL itself uses tabs."""
    return text.replace("    ", T)


class Objects(unittest.TestCase):
    def test_table_with_described_measure_column_and_partition(self):
        nodes = parse(tm("""/// One row per order.
table Sales
    lineageTag: abc

    /// Revenue after returns.
    measure 'Net Revenue' = SUM(Sales[Amount])
        formatString: 0.00
        displayFolder: Revenue

    column CustomerID
        dataType: int64
        isHidden
        summarizeBy: sum

    partition Sales = m
        mode: import
        source =
                let
                    Source = Sql.Database("sql.contoso.example", "SalesDW")
                in
                    Source
"""), "t.tmdl")
        self.assertEqual(len(nodes), 1)
        table = nodes[0]
        self.assertEqual((table.kind, table.name, table.description), ("table", "Sales", "One row per order."))
        self.assertEqual(table.description_lines, (1, 1))
        measure = table.child("measure")[0]
        self.assertEqual((measure.name, measure.value), ("Net Revenue", "SUM(Sales[Amount])"))
        self.assertEqual(measure.description, "Revenue after returns.")
        self.assertEqual(measure.props["displayFolder"], "Revenue")
        column = table.child("column")[0]
        self.assertIs(column.props["isHidden"], True)
        self.assertEqual(column.props["summarizeBy"], "sum")
        partition = table.child("partition")[0]
        self.assertEqual(partition.value, "m")
        self.assertEqual(partition.props["source"].splitlines()[0], "let")
        self.assertIn('Sql.Database("sql.contoso.example", "SalesDW")', partition.props["source"])
        self.assertEqual(table.end_line, 21)

    def test_a_multi_line_measure_keeps_its_lines_and_stops_at_its_properties(self):
        node = parse(tm("""table T
    measure 'Margin %' =
            DIVIDE(
                [A],
                [B]
            )
        formatString: 0.0%
"""), "t.tmdl")[0].child("measure")[0]
        self.assertEqual(node.value, "DIVIDE(\n\t[A],\n\t[B]\n)")
        self.assertEqual(node.props["formatString"], "0.0%")

    def test_fenced_expression(self):
        node = parse(tm("""expression Q = ```
        let
            x = 1
        in
            x
        ```
"""), "e.tmdl")[0]
        self.assertTrue(node.value.startswith("let"))
        self.assertIn("x = 1", node.value)

    def test_quoted_names_with_a_quote_inside(self):
        node = parse("table 'Bob''s Sales'\n", "t.tmdl")[0]
        self.assertEqual(node.name, "Bob's Sales")

    def test_bare_word_with_children_is_an_object_and_alone_is_a_flag(self):
        nodes = parse(tm("""model Model
    dataAccessOptions
        legacyRedirects
    culture: en-US

ref table Sales
"""), "m.tmdl")
        model = nodes[0]
        self.assertEqual(model.child("dataAccessOptions")[0].props["legacyRedirects"], True)
        self.assertEqual(model.props["culture"], "en-US")
        self.assertEqual((nodes[1].kind, nodes[1].name), ("ref", "table Sales"))

    def test_a_property_expression_may_carry_its_own_properties(self):
        culture = parse(tm("""cultureInfo en-US
    linguisticMetadata =
            {"Version": "1.0.0"}
        contentType: json
"""), "c.tmdl")[0]
        self.assertEqual(culture.props["linguisticMetadata"], '{"Version": "1.0.0"}')
        self.assertEqual(culture.child("linguisticMetadata")[0].props["contentType"], "json")

    def test_unknown_object_kinds_are_kept(self):
        node = parse(tm("table T\n    futureThing Something\n        size: 3\n"), "t.tmdl")[0]
        self.assertEqual(node.child("futureThing")[0].props["size"], "3")

    def test_windows_line_endings(self):
        node = parse("table T\r\n\tcolumn C\r\n\t\tdataType: string\r\n", "t.tmdl")[0]
        self.assertEqual(node.child("column")[0].props["dataType"], "string")

    def test_unquote(self):
        self.assertEqual(unquote("'Revenue Folder'"), "Revenue Folder")
        self.assertEqual(unquote('"a ""b"""'), 'a "b"')
        self.assertEqual(unquote("plain"), "plain")


class Refused(unittest.TestCase):
    def assertRefused(self, text: str, line: int, words: str) -> None:
        with self.assertRaises(TmdlError) as raised:
            parse(tm(text), "bad.tmdl")
        self.assertEqual(raised.exception.line, line, raised.exception)
        self.assertIn(words, raised.exception.message)
        self.assertIn("bad.tmdl line", str(raised.exception))

    def test_indented_too_deep(self):
        self.assertRefused("table T\n            column C\n", 2, "indented deeper")

    def test_spaces_for_indentation(self):
        self.assertRefused("table T\n  column C\n", 2, "spaces")

    def test_unclosed_quoted_name(self):
        self.assertRefused("table 'Open\n", 1, "isn't closed")

    def test_unclosed_fence(self):
        self.assertRefused("expression Q = ```\n        let x = 1 in x\n", 1, "fenced")

    def test_description_above_nothing(self):
        self.assertRefused("table T\n    /// lost\n", 2, "describ")
        self.assertRefused("table T\n    /// lost", 2, "describes nothing")

    def test_description_above_a_property(self):
        self.assertRefused("table T\n    /// lost\n    lineageTag: x\n", 2, "above a property")

    def test_property_outside_an_object(self):
        self.assertRefused("dataType: int64\n", 1, "outside any object")

    def test_text_after_a_name(self):
        self.assertRefused("table T extra\n", 1, "unexpected text")


if __name__ == "__main__":
    unittest.main()
