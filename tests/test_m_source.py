"""Where a Power BI table's data comes from, read from its own M text (Connectors C5, R-051 first phase): every source
kind, native SQL through sqlglot, parameters, other queries, and every way a source can't be checked. Made-up queries."""

from __future__ import annotations

import unittest

from tests import support  # noqa: F401  (puts scripts/ on the path)

from countersign_core import m_source as ms

PARAMS = {"ServerName": "sql.contoso.example", "DataFolder": "D:\\Shared\\Contoso"}


def src(m: str, queries: dict | None = None, params: dict | None = None, **kw) -> ms.Source:
    return ms.source_of(m, queries or {}, PARAMS if params is None else params, **kw)


class Kinds(unittest.TestCase):
    def test_database_table_by_navigation(self):
        s = src('let Source = Sql.Database(ServerName, "SalesDW"), T = Source{[Schema="dbo",Item="Customer"]}[Data] '
                'in T')
        self.assertEqual((s.kind, s.objects, s.link_names), (ms.DATABASE, ("dbo.Customer",), ("Customer",)))
        self.assertEqual(s.location, "sql.contoso.example / SalesDW")
        self.assertTrue(s.traced)

    def test_snowflake_navigation_by_kind(self):
        s = src('let Source = Snowflake.Databases("acct.contoso.example", "WH"), '
                'Db = Source{[Name="SALES",Kind="Database"]}[Data], Sc = Db{[Name="PUBLIC",Kind="Schema"]}[Data], '
                'T = Sc{[Name="ORDERS",Kind="Table"]}[Data] in T')
        self.assertEqual((s.kind, s.objects), (ms.DATABASE, ("PUBLIC.ORDERS",)))

    def test_native_sql_through_value_native_query_with_escapes(self):
        s = src('let Source = Sql.Database("s", "d"), Q = Value.NativeQuery(Source, "SELECT o.Id#(lf)FROM dbo.Orders o'
                '#(lf)JOIN dbo.Returns r ON r.Id = o.Id", null, [EnableFolding=true]) in Q')
        self.assertEqual((s.kind, s.objects), (ms.NATIVE_SQL, ("dbo.Orders", "dbo.Returns")))
        self.assertEqual(s.link_names, ("Orders", "Returns"))

    def test_native_sql_in_the_query_option_with_a_cte_and_select_star(self):
        s = src('let Source = Sql.Database("s", "d", [Query="WITH recent AS (SELECT * FROM sales.dbo.Orders) '
                'SELECT * FROM recent"]) in Source')
        self.assertEqual((s.kind, s.objects), (ms.NATIVE_SQL, ("sales.dbo.Orders",)))

    def test_odbc_query(self):
        s = src('Odbc.Query("dsn=Warehouse", "select * from main.fct_independent_expenditures")')
        self.assertEqual((s.kind, s.link_names), (ms.NATIVE_SQL, ("fct_independent_expenditures",)))

    def test_file_through_a_parameter_keeps_only_the_file_name(self):
        s = src('let Source = Parquet.Document(File.Contents(DataFolder & "\\fct_independent_expenditures.parquet")) '
                'in Source')
        self.assertEqual((s.kind, s.objects, s.link_names),
                         (ms.FILE, ("fct_independent_expenditures.parquet",), ("fct_independent_expenditures",)))
        self.assertEqual(s.addresses, ("D:\\Shared\\Contoso\\fct_independent_expenditures.parquet",))
        self.assertNotIn("Shared", ms.describe(s))

    def test_web_keeps_the_host_only(self):
        s = src('Json.Document(Web.Contents("https://api.contoso.example/v1/orders?key=abc"))')
        self.assertEqual((s.kind, s.objects), (ms.WEB, ("api.contoso.example",)))
        self.assertNotIn("orders", ms.describe(s))

    def test_entered_data_is_recognised_and_never_decoded(self):
        s = src('let Source = Table.FromRows(Json.Document(Binary.Decompress(Binary.FromText("i45W", '
                'BinaryEncoding.Base64), Compression.Deflate))) in Source')
        self.assertEqual((s.kind, s.objects, s.addresses), (ms.ENTERED, (), ()))
        self.assertEqual(src('#table({"A"}, {{"x"}})').kind, ms.ENTERED)

    def test_another_query_is_followed(self):
        queries = {"Sales": 'Sql.Database("s", "d"){[Schema="dbo",Item="Orders"]}[Data]'}
        s = src("let Source = Sales, Kept = Table.SelectRows(Source, each [Amount] > 0) in Kept", queries)
        self.assertEqual((s.kind, s.objects, s.via), (ms.DATABASE, ("dbo.Orders",), ("Sales",)))
        self.assertIn("through Sales", ms.describe(s))

    def test_a_step_named_like_another_query_is_not_a_reference(self):
        queries = {"Orders": 'Sql.Database("s", "d"){[Schema="dbo",Item="Orders"]}[Data]'}
        s = src('let Orders = Csv.Document(File.Contents("D:\\x\\orders.csv")) in Orders', queries)
        self.assertEqual((s.kind, s.objects), (ms.FILE, ("orders.csv",)))


class CouldntCheck(unittest.TestCase):
    def assertUnknown(self, source: ms.Source, words: str) -> None:
        self.assertEqual(source.kind, ms.UNKNOWN)
        self.assertFalse(source.traced)
        self.assertIn(words, source.reason)
        self.assertIn("couldn't check", ms.describe(source))

    def test_stored_procedures(self):
        self.assertUnknown(src('Sql.Database("s", "d", [Query="EXEC dbo.usp_LegacyOrders"])'), "stored procedure (EXEC)")
        self.assertUnknown(src('Value.NativeQuery(Snowflake.Databases("a"), "CALL refresh()")'),
                           "stored procedure (CALL)")

    def test_sql_built_from_parts(self):
        self.assertUnknown(src('let T = "Orders", Q = Value.NativeQuery(Sql.Database("s", "d"), "SELECT * FROM " & T) '
                               'in Q'), "dynamic SQL")

    def test_sql_that_isnt_a_query_or_doesnt_parse(self):
        self.assertUnknown(src('Value.NativeQuery(Sql.Database("s", "d"), "DELETE FROM dbo.Orders")'), "not a query")
        self.assertUnknown(src('Value.NativeQuery(Sql.Database("s", "d"), "SELECT FROM WHERE (((")'), "couldn't be parsed")

    def test_unknown_function(self):
        self.assertUnknown(src('Contoso.Feed("https://partners.contoso.example/feed")'), "unknown function Contoso.Feed")

    def test_database_without_a_table(self):
        self.assertUnknown(src('Sql.Database("s", "d")'), "names no table")

    def test_file_path_from_unknown_parts(self):
        self.assertUnknown(src('Csv.Document(File.Contents(Folder & "\\x.csv"))', params={}), "file path is built")

    def test_loop_and_depth(self):
        loop = {"A": "B", "B": "A"}
        self.assertUnknown(src("A", loop, _seen=("Start",)), "loop")
        chain = {f"Q{i}": f"Q{i + 1}" for i in range(10)}
        self.assertUnknown(src("Q0", chain, max_depth=3), "more than 3 queries deep")

    def test_nothing_recognised(self):
        self.assertUnknown(src("let x = 1 in x"), "no known source function")


class Parameters(unittest.TestCase):
    def test_parameter_value(self):
        self.assertEqual(ms.parameter_value('"C:\\Data" meta [IsParameterQuery=true, Type="Text"]'), "C:\\Data")
        self.assertIsNone(ms.parameter_value('let x = "a" in x'))
        self.assertIsNone(ms.parameter_value("42 meta [IsParameterQuery=true]"))


if __name__ == "__main__":
    unittest.main()
