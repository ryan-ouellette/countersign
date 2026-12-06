"""Signer roles (decision I, ledger field L1): where a role comes from, what the ledger records, and what verify checks."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path

from tests.support import IDENTITY, ROOT, SIGNER, TempProject, needs_dbt_state

from countersign_core import ledger
from countersign_core.ledger_store import JsonlLedgerStore
from countersign_core.signing import commit, item_statuses, plan_sign, revoke, verify

METRIC = "metric:total_independent_expenditures"
OPPOSING = "metric:independent_expenditures_opposing"
REAL_LEDGER = ROOT / "governance" / "signoffs.jsonl"
TODAY = dt.date(2026, 11, 27)
SIGNERS = """signers:
  {signer}:
    name: {name}
    email: {email}
{role}"""


def entry(item: str, **extra) -> dict:
    return {"item": item, "kind": "metric", "action": "sign", "fingerprint": "sha256:aaa", "signer": SIGNER,
            "git_name": "Test Signer", "git_email": "signer@contoso.example", "signed_on": "2026-11-27",
            "signed_at": "2026-11-27T12:00:00+00:00", "rubric_version": 1, "rubric_hash": "sha256:r", **extra}


def write_chained(path: Path, entries: list[dict]) -> None:
    """Write entries with a valid chain but no format checks, so tests can build invalid ledgers."""
    prev, lines = ledger.GENESIS, []
    for e in entries:
        raw = ledger.serialize({**e, "prev": prev})
        lines.append(raw)
        prev = ledger.line_hash(raw)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


ROLE_2 = {"schema": 2, "signer_role": "Business Owner"}


class LedgerFormat(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "signoffs.jsonl"
        self.store = JsonlLedgerStore(self.path)

    def tearDown(self):
        self._tmp.cleanup()

    def problems(self, entries: list[dict]) -> list[str]:
        write_chained(self.path, entries)
        self.assertEqual(ledger.verify_chain(self.store), [], "test setup: the chain itself should be intact")
        return ledger.verify_entries(self.store)

    def test_the_real_ledger_verifies_and_is_untouched(self):
        before = REAL_LEDGER.read_bytes()
        self.assertGreaterEqual(len(JsonlLedgerStore(REAL_LEDGER).read_lines()), 55)
        self.assertEqual(ledger.verify_chain(JsonlLedgerStore(REAL_LEDGER)), [])
        self.assertEqual(ledger.verify_entries(JsonlLedgerStore(REAL_LEDGER)), [])
        first_55 = [line.entry for line in JsonlLedgerStore(REAL_LEDGER).read_lines()[:55]]
        self.assertTrue(all("schema" not in e and "signer_role" not in e for e in first_55))
        self.assertEqual(REAL_LEDGER.read_bytes(), before)

    def test_pre_role_entries_then_role_entries_are_valid(self):
        self.assertEqual(self.problems([entry("metric:a"), entry("metric:b", **ROLE_2)]), [])

    def test_schema_2_without_a_role_fails(self):
        problems = self.problems([entry("metric:a"), entry("metric:b", schema=2)])
        self.assertEqual(problems, ["line 2: schema 2 entry without a signer_role"])

    def test_an_entry_without_a_role_after_the_cutoff_fails(self):
        problems = self.problems([entry("metric:a", **ROLE_2), entry("metric:b")])
        self.assertEqual(len(problems), 1)
        self.assertIn("line 2: a schema 1 entry after the schema 2 entry on line 1; schema numbers never go down",
                      problems[0])

    def test_an_unknown_schema_number_fails(self):
        problems = self.problems([entry("metric:a", schema=4, signer_role="Business Owner")])
        self.assertEqual(problems, ["line 1: unknown schema 4 (known: 1, 2, 3)"])

    def test_an_unknown_recorded_role_fails(self):
        problems = self.problems([entry("metric:a", schema=2, signer_role="Data Steward")])
        self.assertIn("line 1: signer_role 'Data Steward' is not one of", problems[0])

    def test_a_role_on_a_pre_role_entry_fails(self):
        problems = self.problems([entry("metric:a", signer_role="Business Owner")])
        self.assertEqual(problems, ["line 1: signer_role on an entry without a schema"])

    def test_changing_a_role_breaks_the_chain(self):
        write_chained(self.path, [entry("metric:a", **ROLE_2), entry("metric:b", **ROLE_2)])
        lines = self.path.read_text(encoding="utf-8").splitlines()
        lines[0] = lines[0].replace('"Business Owner"', '"Product Owner"')
        self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.assertEqual(ledger.verify_entries(self.store), [])     # still a valid role...
        problems = ledger.verify_chain(self.store)                  # ...but the next entry no longer matches
        self.assertEqual(len(problems), 1)
        self.assertIn("line 2: chain broken", problems[0])

    def test_append_refuses_an_invalid_new_entry(self):
        write_chained(self.path, [entry("metric:a", **ROLE_2)])
        before = self.path.read_bytes()
        for bad in (entry("metric:b"), entry("metric:b", schema=2), entry("metric:b", schema=2, signer_role="CEO")):
            with self.assertRaises(ledger.LedgerError):
                ledger.append(self.store, [bad], self.store.head())
        self.assertEqual(self.path.read_bytes(), before)


@needs_dbt_state
class SigningRoles(TempProject):
    def write_signers(self, role="Business Owner"):
        role_line = f"    role: {role}\n" if role is not None else ""
        text = SIGNERS.format(signer=SIGNER, name=IDENTITY.name, email=IDENTITY.email, role=role_line)
        self.project.signers.write_text(text, encoding="utf-8")

    def write_allowed(self, allowed: str | None):
        """Set signing.allowed_roles in organization.yml (step 4: it lives there now); None removes it."""
        path = self.project.settings
        line = f"  allowed_roles: {allowed}" if allowed is not None else ""
        text, n = re.subn(r"(?m)^  allowed_roles: .*$", line, path.read_text(encoding="utf-8"))
        self.assertEqual(n, 1, "test setup: organization.yml should have one allowed_roles line")
        if allowed is None:
            text = text.replace("signing:\n", "signing: {}\n")
        path.write_text(text, encoding="utf-8")

    def plan(self, *refs, role=None, signer=SIGNER):
        return plan_sign(self.project, list(refs or [METRIC]), signer, identity=IDENTITY, today=TODAY, role=role)

    def refused(self, plan, words: str):
        self.assertFalse(plan.ok)
        self.assertTrue(any(words in p for p in plan.problems), plan.problems)

    def test_new_entries_record_the_role_from_signers_yml(self):
        [e] = commit(self.plan())
        self.assertEqual((e["schema"], e["section"], e["signer_role"]), (3, "metadata", "Business Owner"))
        self.assertEqual(ledger.verify_entries(self.store), [])

    def test_a_matching_typed_role_is_accepted(self):
        [e] = commit(self.plan(role="Business Owner"))
        self.assertEqual(e["signer_role"], "Business Owner")

    def test_revoke_records_the_role(self):
        commit(self.plan())
        e = revoke(self.project, METRIC, SIGNER, "under review", identity=IDENTITY)
        self.assertEqual((e["action"], e["schema"], e["section"], e["signer_role"]),
                         ("revoke", 3, "metadata", "Business Owner"))

    def test_a_mismatched_typed_role_is_refused(self):
        self.refused(self.plan(role="Product Owner"), "does not match")

    def test_an_unknown_typed_role_is_refused(self):
        self.refused(self.plan(role="Chief Data Officer"), "is not one of")

    def test_an_unknown_role_in_signers_yml_is_refused(self):
        self.write_signers(role="Data Steward")
        self.refused(self.plan(), "is not one of")

    def test_a_role_not_in_allowed_roles_is_refused(self):
        self.write_allowed("[Business Analyst]")
        self.refused(self.plan(), "is not in signing.allowed_roles in governance/organization.yml")

    def test_an_allowed_role_outside_the_three_is_refused(self):
        self.write_allowed("[Business Owner, Data Steward]")
        self.refused(self.plan(), "only Business Analyst, Business Owner, Product Owner can ever sign")

    def test_a_signer_without_a_role_is_refused(self):
        self.write_signers(role=None)
        self.refused(self.plan(), "there is no default role")

    def test_missing_allowed_roles_is_refused(self):
        self.write_allowed(None)
        self.refused(self.plan(), "signing.allowed_roles: missing")

    def test_a_missing_signers_file_is_refused(self):
        self.project.signers.unlink()
        self.refused(self.plan(), "governance/signers.yml does not exist")

    def test_an_unlisted_signer_is_refused(self):
        self.refused(self.plan(signer="someone-else"), "is not listed")

    def test_revoke_follows_the_same_role_rules(self):
        commit(self.plan())
        with self.assertRaises(ledger.LedgerError):
            revoke(self.project, METRIC, SIGNER, "under review", identity=IDENTITY, role="Product Owner")
        self.write_allowed("[Product Owner]")
        with self.assertRaises(ledger.LedgerError):
            revoke(self.project, METRIC, SIGNER, "under review", identity=IDENTITY)

    def test_changing_a_role_in_signers_yml_leaves_past_entries_valid(self):
        commit(self.plan())
        self.write_signers(role="Product Owner")
        result = verify(self.project)
        self.assertEqual((result.chain_problems, result.entry_problems), ([], []))
        self.assertEqual(item_statuses(self.project)[METRIC].status, ledger.SIGNED)
        [e] = commit(self.plan(OPPOSING))
        self.assertEqual(e["signer_role"], "Product Owner")

    def test_pre_role_entries_are_never_rewritten(self):
        lines = REAL_LEDGER.read_bytes().decode("utf-8").replace("\r\n", "\n").split("\n")[:55]
        before = ("\n".join(lines) + "\n").encode("utf-8")
        self.ledger_path.write_bytes(before)
        self.sign_reviews_and_metric()
        after = self.ledger_path.read_bytes()
        self.assertTrue(after.startswith(before), "the first 55 entries were rewritten")
        self.assertEqual(hashlib.sha256(after[:len(before)]).hexdigest(), hashlib.sha256(before).hexdigest())
        new_lines = after[len(before):].decode("utf-8").splitlines()
        self.assertEqual(len(new_lines), 2)                       # one revoke, one sign
        self.assertTrue(all(json.loads(x)["schema"] == 3 for x in new_lines))
        self.assertEqual(ledger.verify_chain(self.store) + ledger.verify_entries(self.store), [])

    def sign_reviews_and_metric(self):
        revoke(self.project, METRIC, SIGNER, "re-check", identity=IDENTITY)
        commit(self.plan())


if __name__ == "__main__":
    unittest.main()
