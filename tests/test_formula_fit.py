"""R-060 check 3, the automatic part (Connectors C8c, commit 3): what a formula calculates, what a format shows, and how both
compare with a metric's calculation type and unit. Plain values only: no project, catalog, ledger or AI."""

from __future__ import annotations

import unittest
from types import SimpleNamespace as NS

from tests.support import ROOT

from countersign_core import formula_fit as F, pbip_model
from countersign_core.service_scan import identity_patterns

DOLLAR_FORMAT = r"\$#,0.00;(\$#,0.00);\$#,0.00"


def model(**formulas):
    """Measures by name, beside a Sales table whose columns include one named like a measure."""
    measures = [NS(name=n, key=n, expression=f, format_string="0") for n, f in formulas.items()]
    columns = [NS(name=c) for c in ("Amount", "Qty", "Price", "Shared")]
    return NS(measures=measures, tables=[NS(name="Sales", columns=columns)])


class FormulaProject(unittest.TestCase):
    def kind(self, formula, **others):
        m = model(M=formula, **others)
        return F.formula_kind(m, m.measures[0])

    def unclear(self, formula, why, **others):
        with self.assertRaises(F.Unclear, msg=formula) as e:
            self.kind(formula, **others)
        self.assertIn(why, str(e.exception), formula)


class Formulas(FormulaProject):
    def test_each_calculation_in_the_table(self):
        for formula, kind in (("SUM(Sales[Amount])", F.SUM), ("sumx(Sales, Sales[Qty] * Sales[Price])", F.SUM),
                              ("SUMX(FILTER(Sales, Sales[Qty] > 1), [Qty] * RELATED(Items[Cost]))", F.SUM),
                              ("COUNT(Sales[Qty])", F.COUNT), ("COUNTA(Sales[Qty])", F.COUNT), ("COUNTROWS(Sales)", F.COUNT),
                              ("DISTINCTCOUNT(Sales[Qty])", F.COUNT), ("AVERAGE(Sales[Qty])", F.AVERAGE),
                              ("AVERAGEX(Sales, Sales[Qty])", F.AVERAGE), ("MIN(Sales[Qty])", F.MIN),
                              ("MAXX(Sales, Sales[Qty])", F.MAX), ("DIVIDE(SUM(Sales[Amount]), COUNTROWS(Sales))", F.RATIO),
                              ("DIVIDE([A], [B], 0)", F.RATIO), ("SUM(Sales[Amount]) / COUNTROWS(Sales)", F.RATIO),
                              ("(SUM(Sales[Amount]) - SUM(Sales[Qty])) / SUM(Sales[Amount])", F.RATIO),
                              ("(SUM(Sales[Amount]))", F.SUM)):
            self.assertEqual(self.kind(formula), kind, formula)

    def test_sums_added_or_subtracted_are_still_a_sum(self):
        self.assertEqual(self.kind("SUM(Sales[Amount]) - SUM(Sales[Qty]) + [Other]", Other="SUM(Sales[Price])"), F.SUM)
        self.unclear("SUM(Sales[Amount]) + COUNTROWS(Sales)", "aren't all sums")
        self.unclear("SUM(Sales[Amount]) + 0", "aren't all sums")
        self.unclear("1 - DIVIDE([A], [B])", "aren't all sums")

    def test_comments_text_and_names_never_read_as_the_calculation(self):
        self.assertEqual(self.kind("SUM(Sales[Amount]) // / COUNTROWS(Sales)"), F.SUM)
        self.assertEqual(self.kind("/* a / b */ SUM('Sales / Orders'[Net / Gross]) -- IF("), F.SUM)
        self.assertEqual(self.kind('CALCULATE(SUM(Sales[Amount]), Sales[Kind] = "a / b, ) IF(")'), F.SUM)

    def test_calculate_and_a_plain_reference_follow_the_other_measure(self):
        self.assertEqual(self.kind('CALCULATE([Base], Sales[Kind] IN {"a", "b"})', Base="SUM(Sales[Amount])"), F.SUM)
        self.assertEqual(self.kind("Sales[base]", Base="COUNTROWS(Sales)"), F.COUNT)
        self.unclear("[Nowhere]", "isn't a measure of this model")
        self.unclear("Sales[Shared]", "isn't a measure of this model", Shared="SUM(Sales[Amount])")       # the column wins

    def test_a_circle_and_a_long_chain_are_unclear(self):
        self.unclear("[M]", "in a circle")
        self.unclear("[A]", "in a circle", A="CALCULATE([B])", B="[A]")
        def chain(n):
            return {f"S{i}": f"[S{i + 1}]" for i in range(1, n)} | {f"S{n}": "SUM(Sales[Amount])"}
        self.assertEqual(self.kind("[S1]", **chain(10)), F.SUM)
        self.unclear("[S1]", "more than 10 other measures", **chain(11))

    def test_the_same_measure_twice_is_no_circle(self):
        self.assertEqual(self.kind("[A] + [A]", A="SUM(Sales[Amount])"), F.SUM)

    def test_everything_else_is_unclear_never_a_guess(self):
        for formula, why in (("VAR x = SUM(Sales[Amount]) RETURN x", "variables"),
                             ("IF([A] > 0, SUM(Sales[Amount]))", "chooses"), ("SWITCH(TRUE(), 1, 2)", "chooses"),
                             ("SUMX(Sales, IF(Sales[Qty] > 1, 1, 0))", "mixed formula"),
                             ("SUMX(Sales, [Base] * 2)", "mixed formula"), ("SUMX(Sales, Sales[Qty] / 2)", "mixed formula"),
                             ("SUMX(Sales, 1)", "mixed formula"), ("SUM(Sales[Amount]) / 1000", "fixed number"),
                             ("DIVIDE(SUM(Sales[Amount]), 1000 * 1000)", "fixed number"),
                             ("SUM(Sales[Amount]) * 1.1", "multiplies"), ("DIVIDE([A], [B]) * 100", "multiplies"),
                             ("-SUM(Sales[Amount])", "starts with a sign"), ("[A] > [B]", "compares"),
                             ('SUM(Sales[Amount]) & "k"', "compares or joins"), ("MIN(Sales[Qty], 3)", "isn't one"),
                             ("TOTALYTD(SUM(Sales[Amount]), 'Date'[Date])", "isn't one"), ("42", "isn't one"),
                             ("", "no formula"), ("SUM(Sales[Amount]", "couldn't be read"), ("SUM)(", "couldn't be read"),
                             ('SUM("open', "couldn't be read"), ("(" * 80 + "1" + ")" * 80, "too deeply")):
            self.unclear(formula, why, Base="SUM(Sales[Amount])")


class Formats(unittest.TestCase):
    def test_what_a_format_shows(self):
        for text, shown in ((DOLLAR_FORMAT, F.DOLLARS), ('"$"#,0', F.DOLLARS), ("Currency", F.DOLLARS), ("\\€#,0", F.OTHER_CURRENCY),
                            ("0.0%", F.PERCENT), ("0\\%", F.PERCENT), ("Percent", F.PERCENT), ("0", F.WHOLE), ("#,0", F.WHOLE),
                            ("#,##0;-#,##0", F.WHOLE), ('0 "orders"', F.WHOLE)):
            self.assertEqual(F.format_kind(text), shown, text)

    def test_a_format_that_says_no_unit_is_unclear(self):
        for text in (None, "", " ", "0.00", "General Number", "#,0,", "yyyy-mm-dd", "$0%", '"open'):
            with self.assertRaises(F.Unclear, msg=text):
                F.format_kind(text)


class Fits(unittest.TestCase):
    def fit(self, formula, format_string, kind, unit):
        m = model(M=formula)
        m.measures[0].format_string = format_string
        return F.fit(m, m.measures[0], kind, unit)

    def test_a_ratio_or_percentage_metric_wants_a_ratio(self):
        for kind in ("RATIO", "Percentage"):
            found = self.fit("DIVIDE([A], [B])", "0.0%", kind, "PERCENTAGE")
            self.assertEqual((found.wrong, found.unclear), ([], []))

    def test_a_clear_mismatch_is_wrong_for_the_type_and_for_the_unit(self):
        found = self.fit("COUNTROWS(Sales)", "0.0%", "SUM", "DOLLARS")
        self.assertEqual(found.wrong, ["the metric is a sum, the formula is a count",
                                       "the metric's unit is dollars, the format shows a percentage"])
        self.assertEqual(self.fit("COUNTROWS(Sales)", DOLLAR_FORMAT, "COUNT", "COUNT").wrong,
                         ["the metric's unit is a count, the format shows dollars"])
        self.assertEqual(self.fit("COUNTROWS(Sales)", "\\€0", "COUNT", "COUNT").wrong,
                         ["the metric's unit is a count, the format shows a currency"])

    def test_an_average_written_as_a_ratio_is_unclear(self):
        found = self.fit("DIVIDE([A], [B])", DOLLAR_FORMAT, "AVERAGE", "DOLLARS")
        self.assertEqual(found.wrong, [])
        self.assertIn("many averages are written that way", found.unclear[0])

    def test_an_unknown_type_or_unit_is_unclear(self):
        for kind, unit in (("MEDIAN", "DOLLARS"), (None, "DOLLARS"), ("SUM", "TIMESTAMP"), ("SUM", None), ("SUM", ["DOLLARS"])):
            found = self.fit("SUM(Sales[Amount])", DOLLAR_FORMAT, kind, unit)
            self.assertEqual((found.wrong, len(found.unclear)), ([], 1), (kind, unit))

    def test_a_format_that_only_leaves_the_unit_open_is_unclear(self):
        for text, unit in (("#,0", "DOLLARS"), ("0", "PERCENTAGE"), ("0.00", "COUNT"), (None, "COUNT"), ("\\€0", "DOLLARS")):
            found = self.fit("SUM(Sales[Amount])", text, "SUM", unit)
            self.assertEqual((found.wrong, len(found.unclear)), ([], 1), (text, unit))

    def test_the_fec_measures_fit_the_metrics_they_will_be_linked_to(self):
        folder = ROOT / "powerbi" / "FEC.SemanticModel"
        fec = pbip_model.read_model(str(folder), folder, 1 << 20, identity_patterns())
        measures = {m.name: m for m in fec.measures}
        for name, kind, unit in (("Total Independent Expenditures", "SUM", "DOLLARS"),
                                 ("Independent Expenditures Supporting", "SUM", "DOLLARS"), ("Candidates Targeted", "COUNT", "COUNT")):
            found = F.fit(fec, measures[name], kind, unit)
            self.assertEqual((found.wrong, found.unclear, len(found.right)), ([], [], 2), name)
        found = F.fit(fec, measures["Independent Expenditures Opposing"], "SUM", "DOLLARS")      # its IF shows $0 for no opposing spending
        self.assertEqual((found.wrong, found.unclear), ([], ["the formula chooses between results"]))


if __name__ == "__main__":
    unittest.main()
