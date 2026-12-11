"""The source key (Connectors C4a): what a Power BI data source points at, normalized, and what a finding may show.
All offline: made-up data sources on contoso.example."""

from __future__ import annotations

import unittest

from tests import support  # noqa: F401  (puts scripts/ on the path)

from countersign_core import service_scan as scan
from countersign_core import source_key as sk

PATTERNS = scan.identity_patterns({"home_share": r'(?i)\\\\files\.contoso\.example\\home\\[^\\\s"'']+'})


def ref(type_="Sql", **details) -> sk.SourceRef:
    return sk.source_of({"datasourceType": type_, "connectionDetails": details}, PATTERNS)


class Keys(unittest.TestCase):
    def test_fixture_sql_source(self):
        r = ref(server="sql01.contoso.example", database="FinanceDW")
        self.assertEqual(r.key, "sql|sql01.contoso.example|financedw")
        self.assertEqual(r.shown, "Sql sql01.contoso.example / FinanceDW")
        self.assertEqual((r.personal, r.restricted), (False, False))

    def test_fixture_web_source_hides_its_path(self):
        r = ref("Web", url="https://api.contoso.example/campaigns")
        self.assertEqual(r.key, "web|api.contoso.example|/campaigns")
        self.assertEqual(r.shown, "Web api.contoso.example (path not shown)")
        self.assertEqual((r.host, r.path, r.personal), ("api.contoso.example", "/campaigns", False))

    def test_fixture_onedrive_source_is_personal_and_restricted(self):
        r = ref("Web", url="https://contoso-my.sharepoint.example/personal/jordan_contoso_example/Documents/x.csv")
        self.assertEqual(r.key, "web|contoso-my.sharepoint.example|/personal/jordan_contoso_example/documents/x.csv")
        self.assertEqual(r.shown, "Web contoso-my.sharepoint.example (personal storage; path not shown)")
        self.assertEqual((r.personal, r.restricted, r.patterns_found), (True, True, ("onedrive_personal",)))
        self.assertNotIn("jordan", r.shown)

    def test_two_spellings_of_one_source_share_a_key(self):
        a = ref(server="tcp:SQL01.contoso.example,1433", database="FinanceDW")
        b = ref(server="sql01.contoso.example", database="financedw")
        self.assertEqual(a.key, b.key)
        self.assertEqual(ref("Web", url="HTTPS://API.contoso.example/Campaigns?x=1#top").key,
                         ref("web", url="https://api.contoso.example/campaigns").key)

    def test_a_query_and_fragment_are_left_out(self):
        r = ref("Web", url="https://api.contoso.example/data?token=abc#part")
        self.assertEqual(r.path, "/data")
        self.assertNotIn("abc", r.key + r.shown)

    def test_unc_path(self):
        r = ref("File", path=r"\\files.contoso.example\finance\budget.xlsx")
        self.assertEqual((r.host, r.path), ("files.contoso.example", "/finance/budget.xlsx"))
        self.assertEqual(r.shown, "File files.contoso.example (path not shown)")
        self.assertFalse(r.personal)

    def test_local_drive_is_personal_storage(self):
        r = ref("File", path=r"D:\exports\budget.xlsx")
        self.assertTrue(r.personal)
        self.assertFalse(r.restricted)
        self.assertEqual(r.shown, "File (personal storage; path not shown)")

    def test_each_built_in_pattern_and_the_organizations_own_make_personal_storage(self):
        cases = {
            "onedrive_personal": ref("Web", url="https://contoso-my.sharepoint.example/personal/a_b/x.csv"),
            "email": ref("Exchange", account="someone.planted" + "@" + "contoso.example"),
            "windows_user_folder": ref("File", path=r"C:\Users\someone\x.csv"),
            "mac_user_folder": ref("File", path="/Users/someone/x.csv"),
            "linux_home_folder": ref("File", path="/home/someone/x.csv"),
            "onedrive_consumer": ref("Web", url="https://d.docs.live.net/0123456789abcdef/x.csv"),
            "home_share": ref("File", path=r"\\files.contoso.example\home\someone\x.csv"),
        }
        for name, r in cases.items():
            with self.subTest(name):
                self.assertTrue(r.personal and r.restricted)
                self.assertIn(name, r.patterns_found)
                self.assertNotIn("someone", r.shown)

    def test_a_person_in_the_server_or_database_is_hidden(self):
        r = ref(server="sql01.contoso.example", database="someone" + "@" + "contoso.example")
        self.assertEqual(r.shown, "Sql sql01.contoso.example / (database not shown: a person is inside it) "
                                  "(personal storage)")
        self.assertNotIn("someone", r.shown)

    def test_no_address(self):
        r = ref("Extension", kind="SomeConnector")
        self.assertEqual(r.key, "extension|(no address)")
        self.assertEqual(r.shown, "Extension (no address)")
        self.assertEqual(sk.source_of({}, PATTERNS).key, "unknown|(no address)")

    def test_long_and_multi_line_values_are_one_short_line(self):
        r = ref(server="sql01.contoso.example", database="A\nB " + "x" * 300)
        self.assertNotIn("\n", r.shown)
        self.assertLess(len(r.shown), 200)


class Matching(unittest.TestCase):
    def test_every_field_given_must_match(self):
        r = ref(server="sql01.contoso.example", database="FinanceDW")
        self.assertTrue(sk.matches(r, {"type": "Sql", "server": "sql0?.contoso.example"}))
        self.assertTrue(sk.matches(r, {"server": "SQL01.CONTOSO.EXAMPLE", "database": "finance*"}))
        self.assertFalse(sk.matches(r, {"type": "Web", "server": "sql0?.contoso.example"}))
        self.assertFalse(sk.matches(r, {"server": "*-test.contoso.example"}))

    def test_a_field_the_source_lacks_never_matches(self):
        r = ref("Web", url="https://api.contoso.example/campaigns")
        self.assertFalse(sk.matches(r, {"server": "*"}))
        self.assertTrue(sk.matches(r, {"host": "*.contoso.example"}))
        self.assertTrue(sk.matches(r, {"host": "api.contoso.example", "path": "/campaigns*"}))


if __name__ == "__main__":
    unittest.main()
