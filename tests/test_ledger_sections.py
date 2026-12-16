"""Step 5b (L3): every new entry carries a section and "schema": 3. Older entries are never rewritten."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from tests.support import IDENTITY, ROOT, SIGNER, TempProject, needs_dbt_state  # also puts scripts/ on the path

from countersign_core import ledger
from countersign_core.ledger_store import LEDGER_FILE, JsonlLedgerStore
from countersign_core.signing import commit, item_statuses, plan_sign, revoke

REAL_LEDGER = ROOT / LEDGER_FILE
FIRST_55_SHA256 = "c8dcc9b5548ceb55d8693d9fafe03a03011a171095f2fb3b82c67503f082ab7e"   # as at the end of step 4


def first_55_sha256() -> str:
    """The first 55 entries never change, however many are signed after them."""
    return hashlib.sha256(b"".join(REAL_LEDGER.read_bytes().splitlines(keepends=True)[:55])).hexdigest()
METRIC = "metric:total_independent_expenditures"


def v1(item: str, **extra) -> dict:
    """A schema 1 entry, like the 55 in the real ledger."""
    return {"item": item, "kind": "metric", "action": "sign", "method": "imported", "fingerprint": "sha256:aaa",
            "signer": "someone", "git_name": "Some One", "git_email": "someone@example.com",
            "signed_on": "2026-11-25", "signed_at": "2026-11-25T12:00:00+00:00", "rubric_version": 1,
            "rubric_hash": "sha256:r", **extra}


def v2(item: str, **extra) -> dict:
    return v1(item, method="sign", schema=2, signer_role="Business Owner") | extra


def v3(item: str, **extra) -> dict:
    return v1(item, method="sign", schema=3, section="metadata", signer_role="Business Owner") | extra


def write_chained(path: Path, entries: list[dict]) -> None:
    """A valid chain with no format checks, so tests can build ledgers the code would refuse to write."""
    raws, _ = ledger.chained_lines(ledger.GENESIS, entries)
    path.write_bytes("".join(r + "\n" for r in raws).encode("utf-8"))


def batch(head: str, entries: list[dict], **fields) -> list[dict]:
    """The entries as one valid batch on top of head; fields then replace batch fields to break a rule."""
    return [e | {"batch_id": ledger.batch_id(head, entries), "batch_size": len(entries)} | fields for e in entries]


class Formats(unittest.TestCase):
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

    def refused(self, bad: dict, words: str) -> None:
        write_chained(self.path, [v3("metric:a")])
        before = self.path.read_bytes()
        with self.assertRaises(ledger.LedgerError) as caught:
            ledger.append(self.store, [bad], self.store.head())
        self.assertIn(words, str(caught.exception))
        self.assertEqual(self.path.read_bytes(), before)

    # 21
    def test_the_real_entries_verify_unchanged_and_read_as_metadata(self):
        self.assertEqual(first_55_sha256(), FIRST_55_SHA256)
        store = JsonlLedgerStore(REAL_LEDGER)
        self.assertEqual((ledger.verify_chain(store), ledger.verify_entries(store)), ([], []))
        entries = ledger.entries(store)
        first, later = entries[:55], entries[55:]
        self.assertEqual({ledger.section_of(e) for e in entries}, {"metadata"})
        self.assertEqual({e.get("schema", 1) for e in first}, {1})
        self.assertEqual({e.get("schema", 1) for e in later} - {3}, set())
        self.assertEqual(len(ledger.latest_by_item(first)), 46)

    # 22
    def test_schema_1_then_2_then_3_verifies(self):
        self.assertEqual(self.problems([v1("metric:a"), v2("metric:b"), v3("metric:c")]), [])

    # 23
    def test_schema_numbers_never_go_down(self):
        for older in (v2("metric:b"), v1("metric:b")):
            with self.subTest(schema=older.get("schema", 1)):
                problems = self.problems([v3("metric:a"), older])
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(f"line 2: a schema {older.get('schema', 1)} entry after the schema 3 entry on line 1",
                              problems[0])

    # 24
    def test_schema_3_without_a_section_fails(self):
        e = v3("metric:a")
        del e["section"]
        self.assertEqual(self.problems([e]), ["line 1: schema 3 entry without a section"])

    # 25
    def test_an_unknown_section_fails(self):
        self.assertEqual(self.problems([v3("metric:a", section="scans")]),
                         ["line 1: unknown section 'scans' (known: metadata, service_governance, waivers)"])

    # 26
    def test_a_section_on_an_older_entry_fails(self):
        for e in (v1("metric:a", section="metadata"), v2("metric:a", section="metadata")):
            with self.subTest(schema=e.get("schema", 1)):
                problems = self.problems([e])
                self.assertEqual(len(problems), 1, problems)
                self.assertIn("section on a schema", problems[0])

    # 27
    def test_service_governance_and_waivers_have_no_format_yet(self):
        for section in ("service_governance", "waivers"):
            with self.subTest(section=section):
                self.assertEqual(self.problems([v3("metric:a", section=section)]),
                                 [f"line 1: section {section} has no approved entry format yet"])
                self.refused(v3("metric:b", section=section), "no approved entry format")

    # 28
    def test_metadata_allows_only_sign_and_revoke(self):
        problems = self.problems([v3("metric:a", action="attest", method="attest")])
        self.assertTrue(any("action 'attest' is not allowed in section metadata" in p for p in problems), problems)
        self.assertEqual(self.problems([v3("metric:a", method="imported")]),
                         ["line 1: method 'imported' is not allowed in a schema 3 metadata entry (allowed: sign, revoke)"])
        self.assertEqual(self.problems([v3("metric:a", action="revoke", method="revoke")]),
                         ["line 1: a revoke without a reason"])
        self.assertEqual(self.problems([v3("metric:a", action="revoke", method="revoke", reason="re-check")]), [])
        e = v3("metric:a")
        del e["signer_role"]
        self.assertEqual(self.problems([e]), ["line 1: schema 3 entry without a signer_role"])

    # 29
    def test_machine_output_has_nowhere_to_go(self):
        for field in ("findings", "status", "scan_results", "not_checked"):
            with self.subTest(field=field):
                problems = self.problems([v3("metric:a", **{field: ["x"]})])
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(f"{field} not allowed in a schema 3 entry", problems[0])
                self.refused(v3("metric:b", **{field: ["x"]}), "people's decisions only")

    def test_new_entries_are_always_schema_3(self):
        write_chained(self.path, [v1("metric:a")])
        for old in (v1("metric:b"), v2("metric:b")):
            with self.subTest(schema=old.get("schema", 1)):
                with self.assertRaises(ledger.LedgerError) as caught:
                    ledger.append(self.store, [old], self.store.head())
                self.assertIn("new entries are written as schema 3", str(caught.exception))
                raws, _ = ledger.chained_lines(self.store.head(), [old])
                with self.assertRaises(ledger.LedgerError):
                    self.store.append(raws, self.store.head())          # the store refuses it too

    # 33
    def test_another_section_never_changes_a_metadata_status(self):
        signed = v3("model:x", fingerprint="sha256:now")
        waiver = v3("model:x", section="waivers", action="revoke", fingerprint="sha256:other")
        latest = ledger.latest_by_item([signed, waiver])
        self.assertIs(latest["model:x"], signed)
        self.assertEqual(ledger.status_of("sha256:now", latest["model:x"], 1), ledger.SIGNED)
        self.assertIs(ledger.latest_by_item([signed, waiver], section="waivers")["model:x"], waiver)
        self.assertEqual(ledger.latest_by_item([v1("model:y")])["model:y"]["item"], "model:y")   # old: metadata

    # 34 (the section is inside the hashed entry)
    def test_changing_a_section_breaks_verify(self):
        write_chained(self.path, [v3("metric:a"), v3("metric:b")])
        lines = self.path.read_text(encoding="utf-8").splitlines()
        self.assertIn('"section": "metadata"', lines[0])
        for changed in ('"section": "waivers"', '"section": "service_governance"'):
            with self.subTest(changed=changed):
                edited = [lines[0].replace('"section": "metadata"', changed), lines[1]]
                self.path.write_text("\n".join(edited) + "\n", encoding="utf-8")
                chain = ledger.verify_chain(self.store)
                self.assertEqual(len(chain), 1, chain)
                self.assertIn("line 2: chain broken", chain[0])
                self.assertTrue(ledger.verify_entries(self.store))         # and the format check catches it too


@needs_dbt_state
class Batches(unittest.TestCase):
    """Bulk sign-off's entries (R-093, Connectors C6b commit 2). Nothing writes one yet; these are the ledger's rules."""

    A, B, C = v3("metric:a"), v3("metric:b", fingerprint="sha256:bbb"), v3("metric:c", fingerprint="sha256:ccc")

    setUp, tearDown, problems = Formats.setUp, Formats.tearDown, Formats.problems

    def start(self) -> str:
        write_chained(self.path, [v3("metric:z")])
        return self.store.head()

    def refuse(self, entries: list[dict], words: str) -> None:
        """Refused by ledger.append and by the store itself, with nothing written; and reported by verify."""
        before = self.path.read_bytes()
        head = self.store.head()
        raws, _ = ledger.chained_lines(head, entries)
        for write in (lambda: ledger.append(self.store, entries, head), lambda: self.store.append(raws, head)):
            with self.assertRaises(ledger.LedgerError) as caught:
                write()
            self.assertIn(words, str(caught.exception))
            self.assertEqual(self.path.read_bytes(), before)
        self.path.write_bytes(before + "".join(r + "\n" for r in raws).encode("utf-8"))
        self.assertTrue(any(words in p for p in ledger.verify_entries(self.store)), ledger.verify_entries(self.store))
        self.path.write_bytes(before)

    def test_a_batch_between_single_sign_offs_verifies(self):
        head = self.start()
        good = batch(head, [self.A, self.B])
        good[1]["batch_exception"] = True
        written = ledger.append(self.store, good, head)
        self.assertEqual([e["batch_size"] for e in written], [2, 2])
        ledger.append(self.store, [self.C], self.store.head())
        head = self.store.head()
        ledger.append(self.store, batch(head, [self.A, self.B]), head)         # the same items again: another ID
        self.assertEqual((ledger.verify_chain(self.store), ledger.verify_entries(self.store)), ([], []))
        self.assertEqual(len({e["batch_id"] for e in ledger.entries(self.store) if "batch_id" in e}), 2)

    def test_an_items_status_ignores_the_batch(self):
        head = self.start()
        ledger.append(self.store, batch(head, [self.A, self.B]), head)
        latest = ledger.latest_by_item(ledger.entries(self.store))
        self.assertEqual(ledger.status_of("sha256:aaa", latest["metric:a"], 1), ledger.SIGNED)

    def test_each_entry_needs_both_fields_and_the_right_types(self):
        head = self.start()
        good = batch(head, [self.A])[0]
        no_id, no_size = ({k: v for k, v in good.items() if k != f} for f in ("batch_id", "batch_size"))
        for bad, words in ((no_id, "batch_size without batch_id"), (no_size, "batch_id without batch_size"),
                           (self.A | {"batch_exception": True}, "batch_exception without batch_id"),
                           (good | {"batch_id": "batch:1"}, "batch_id isn't a batch ID"),
                           (good | {"batch_id": 7}, "batch_id isn't a batch ID"),
                           (good | {"batch_size": "1"}, "batch_size must be a whole number"),
                           (good | {"batch_size": True}, "batch_size must be a whole number"),
                           (good | {"batch_size": 0}, "batch_size must be a whole number"),
                           (good | {"batch_exception": False}, "batch_exception is either true or left out")):
            with self.subTest(words=words):
                self.refuse([bad], words)

    def test_a_revoke_is_never_in_a_batch(self):
        head = self.start()
        self.refuse(batch(head, [v3("metric:a", action="revoke", method="revoke", reason="why")]), "batch fields on a revoke")

    def test_the_size_is_the_number_of_entries(self):
        head = self.start()
        full = batch(head, [self.A, self.B, self.C])
        self.refuse(full[:2], "has 2 entries, but batch_size says 3")
        self.refuse(batch(head, [self.A, self.B], batch_size=5), "has 2 entries, but batch_size says 5")

    def test_a_batch_cut_short_at_the_end_of_the_file_is_reported(self):
        head = self.start()
        ledger.append(self.store, batch(head, [self.A, self.B, self.C]), head)
        lines = self.path.read_bytes().splitlines(keepends=True)
        self.path.write_bytes(b"".join(lines[:-1]))
        self.assertEqual(ledger.verify_chain(self.store), [])                  # the chain alone can't see this
        self.assertIn("has 2 entries, but batch_size says 3", "; ".join(ledger.verify_entries(self.store)))

    def test_a_batch_is_consecutive_and_its_id_is_never_used_again(self):
        head = self.start()
        a, b = batch(head, [self.A, self.B])
        self.refuse([a, self.C, b], "is used again")
        written = ledger.append(self.store, [a, b], head)
        self.refuse([self.C | {"batch_id": written[0]["batch_id"], "batch_size": 3}], "but batch_size says 2")
        ledger.append(self.store, [self.C], self.store.head())
        self.refuse([a, b], "is used again")

    def test_one_person_signs_a_batch_at_one_moment(self):
        head = self.start()
        for field, other in (("signer", "other"), ("signer_role", "Product Owner"), ("signed_at", "2026-12-15T00:00:00+00:00"),
                             ("rubric_version", 2)):
            with self.subTest(field=field):
                self.refuse(batch(head, [self.A, self.B | {field: other}]), f"mixes {field}")

    def test_no_item_twice(self):
        head = self.start()
        self.refuse(batch(head, [self.A, self.A | {"fingerprint": "sha256:bbb"}]), "signs an item twice")

    def test_the_id_belongs_to_exactly_these_entries(self):
        head = self.start()
        for entries in (batch(ledger.GENESIS, [self.A, self.B]),
                        batch(head, [self.A, self.B], batch_id=ledger.batch_id(head, [self.B, self.A])),
                        batch(head, [self.A, self.B], batch_id="batch:" + "0" * 16)):
            self.refuse(entries, "doesn't belong to these entries")

    def test_older_entries_have_no_batch_fields(self):
        for old in (v1("metric:a"), v2("metric:a")):
            found = self.problems([old | {"batch_id": "batch:" + "0" * 16, "batch_size": 1}])
            self.assertTrue(any("batches start at schema 3" in p for p in found), found)


class Writing(TempProject):
    # 31
    def test_a_new_sign_writes_section_metadata_and_schema_3(self):
        plan = plan_sign(self.project, [METRIC], SIGNER, identity=IDENTITY)
        self.assertTrue(plan.ok, plan.problems)
        [e] = commit(plan)
        self.assertEqual((e["schema"], e["section"], e["action"], e["method"]), (3, "metadata", "sign", "sign"))
        raw = self.store.read_lines()[-1].raw
        self.assertEqual(raw, ledger.serialize(e))
        keys = list(json.loads(raw))
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(keys[keys.index("schema") + 1], "section")      # sorted: schema, section, signed_at
        self.assertEqual((ledger.verify_chain(self.store), ledger.verify_entries(self.store)), ([], []))
        self.assertEqual(item_statuses(self.project)[METRIC].status, ledger.SIGNED)

    # 32
    def test_a_revoke_writes_section_metadata_and_schema_3_with_its_reason(self):
        commit(plan_sign(self.project, [METRIC], SIGNER, identity=IDENTITY))
        e = revoke(self.project, METRIC, SIGNER, "under review", identity=IDENTITY)
        self.assertEqual((e["schema"], e["section"], e["action"], e["reason"]), (3, "metadata", "revoke", "under review"))
        self.assertEqual(ledger.verify_entries(self.store), [])
        self.assertEqual(item_statuses(self.project)[METRIC].status, ledger.REVOKED)

    def test_the_real_55_lines_then_new_entries_stay_valid(self):
        before = REAL_LEDGER.read_bytes()
        self.ledger_path.write_bytes(before)
        revoke(self.project, METRIC, SIGNER, "re-check", identity=IDENTITY)
        commit(plan_sign(self.project, [METRIC], SIGNER, identity=IDENTITY))
        after = self.ledger_path.read_bytes()
        self.assertTrue(after.startswith(before), "the 55 entries were rewritten")
        new = [json.loads(x) for x in after[len(before):].decode("utf-8").splitlines()]
        self.assertEqual([(e["schema"], e["section"], e["action"]) for e in new],
                         [(3, "metadata", "revoke"), (3, "metadata", "sign")])
        self.assertEqual((ledger.verify_chain(self.store), ledger.verify_entries(self.store)), ([], []))


if __name__ == "__main__":
    unittest.main()
