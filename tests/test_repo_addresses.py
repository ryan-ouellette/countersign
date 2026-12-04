"""Which email addresses may be written in the repo: listed signers anywhere, reserved example domains only
under fixtures/ and tests/, nothing else anywhere (step 2b, with the exception from 2026-12-03)."""

from __future__ import annotations

import unittest

from tests.support import ROOT

from countersign_core import repo_addresses as ra
from countersign_core.project import Project

AT = "@"                                          # addresses are built here, so this file stays clean either way
RESERVED = [f"analyst1{AT}contoso.example", f"a{AT}example.com", f"b{AT}example.org", f"c{AT}example.net"]
REAL = f"someone{AT}contoso.com"


class RepoAddresses(unittest.TestCase):

    def setUp(self):
        self.allowed = ra.signer_addresses(Project(ROOT))

    def test_reserved_domains_are_allowed_under_fixtures_and_tests(self):
        for rel in ("fixtures/powerbi_service/contoso/scan_result.json", "tests/test_anything.py"):
            self.assertEqual(ra.address_problems(rel, "\n".join(RESERVED), self.allowed), [], rel)
        self.assertFalse(ra.is_reserved("example.invalid"))
        self.assertFalse(ra.is_reserved("notexample.com"))

    def test_reserved_domains_are_refused_everywhere_else(self):
        for rel in ("scripts/x.py", "docs/plans/x.md", "README.md", "fixtures.json", "my_tests/x.py"):
            problems = ra.address_problems(rel, RESERVED[0], self.allowed)
            self.assertEqual(len(problems), 1, rel)
            self.assertIn("outside fixtures/ and tests/", problems[0])

    def test_a_real_domain_is_refused_even_under_fixtures_and_tests_and_never_repeated(self):
        for rel in ("fixtures/a.json", "tests/test_x.py", "docs/x.md"):
            problems = ra.address_problems(rel, f"line one\nwrite to {REAL}\n", self.allowed)
            self.assertEqual(len(problems), 1, rel)
            self.assertIn(":2:", problems[0])
            self.assertNotIn(REAL, problems[0])
            self.assertNotIn("contoso.com", problems[0])

    def test_a_listed_signers_address_is_allowed_anywhere(self):
        self.assertTrue(self.allowed)
        for address in self.allowed:
            self.assertEqual(ra.address_problems("governance/signoffs.jsonl", address.upper(), self.allowed), [])
