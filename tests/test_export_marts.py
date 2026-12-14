"""export_marts.py (Connectors C5): the marts copied to Parquet for Power BI Desktop, on a tiny made-up DuckDB file
(never the real one), and kept apart from the model reader, which never touches data."""

from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path

from tests.support import ROOT

import export_marts


class Export(unittest.TestCase):
    def setUp(self):
        import duckdb
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.db = self.base / "tiny.duckdb"
        con = duckdb.connect(str(self.db))
        con.execute("CREATE TABLE main.dim_a AS SELECT * FROM (VALUES ('C001', 'Made-up PAC')) t(committee_id, name)")
        con.execute("CREATE TABLE main.fct_b AS SELECT range AS id, 10.5 AS amount FROM range(3)")
        con.close()

    def tearDown(self):
        self._tmp.cleanup()

    def test_copies_each_mart_with_row_counts_from_queries(self):
        out = self.base / "powerbi"
        written = export_marts.export(self.db, out, ("dim_a", "fct_b"))
        self.assertEqual(written, [("dim_a.parquet", 1), ("fct_b.parquet", 3)])
        self.assertTrue((out / "fct_b.parquet").is_file())
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["dim_a.parquet", "fct_b.parquet"])
        self.assertEqual(export_marts.export(self.db, out, ("dim_a",)), [("dim_a.parquet", 1)])   # again: replaced

    def test_missing_database_and_bad_names_stop(self):
        with self.assertRaises(FileNotFoundError):
            export_marts.export(self.base / "none.duckdb", self.base / "out")
        with self.assertRaises(ValueError):
            export_marts.export(self.db, self.base / "out", ("dim_a; DROP TABLE x",))

    def test_the_real_marts_and_folder(self):
        self.assertEqual(export_marts.MARTS, ("dim_candidates", "dim_committees", "fct_independent_expenditures"))
        self.assertEqual(export_marts.OUT_DIR, ROOT / "data" / "powerbi")

    def test_the_export_and_the_reader_share_no_code(self):
        tree = ast.parse((ROOT / "scripts" / "export_marts.py").read_text(encoding="utf-8"))
        imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        imported |= {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertFalse({m for m in imported if "countersign_core" in m or "scan_model" in m or "pbip" in m})


if __name__ == "__main__":
    unittest.main()
