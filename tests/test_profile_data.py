"""The profiler writes the same file for the same data, so the pipeline leaves no change in git."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import duckdb

from tests.support import ROOT  # noqa: F401  (puts scripts/ on the path)

import profile_data


class Profile(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "profile.json"
        self.con = duckdb.connect(":memory:")
        self.con.execute("create table t as select * from (values ('b', 1), ('a', 2), ('c', 3), ('a', 4), "
                         "('b', 5), ('c', 6), ('d', 7)) as v(name, n)")

    def tearDown(self):
        self.con.close()
        self._tmp.cleanup()

    def test_ties_are_ordered_by_value(self):
        profile = profile_data.build_profile(self.con, "t", 3)
        names = next(c for c in profile["columns"] if c["name"] == "name")
        self.assertEqual([v["value"] for v in names["top_values"]], ["a", "b", "c"])

    def test_an_unchanged_profile_leaves_the_file_byte_identical(self):
        self.assertTrue(profile_data.write_if_changed(self.path, profile_data.build_profile(self.con, "t", 3),
                                                      now="2026-01-01T00:00:00"))
        before = self.path.read_bytes()
        self.assertFalse(profile_data.write_if_changed(self.path, profile_data.build_profile(self.con, "t", 3),
                                                       now="2026-12-01T00:00:00"))
        self.assertEqual(self.path.read_bytes(), before)

    def test_a_changed_profile_is_rewritten_with_a_new_time(self):
        profile_data.write_if_changed(self.path, profile_data.build_profile(self.con, "t", 3), now="2026-01-01T00:00:00")
        self.con.execute("insert into t values ('e', 8)")
        self.assertTrue(profile_data.write_if_changed(self.path, profile_data.build_profile(self.con, "t", 3),
                                                      now="2026-12-01T00:00:00"))
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["profiled_at"], "2026-12-01T00:00:00")
        self.assertEqual(data["row_count"], 8)
