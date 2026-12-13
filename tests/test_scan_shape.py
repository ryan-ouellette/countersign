"""The structure check (Connectors step C2, Part A): a saved scan's shape against the fixture, and the shape of each
answer a live run records. Field paths, types and counts only, never a value. No network: the fixture, the fake
transport and temporary projects."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import unittest
from unittest import mock

from tests import support  # noqa: F401  (puts scripts/ on the path)
from tests.fake_powerbi import FAKE_ENV, FakeTransport, connect, network_blocked
from tests.support import ROOT, ScanProject

from countersign_core import scan_shape, scan_store
from countersign_core import service_scan as scan
from countersign_core.project import ROOT_VARIABLE

ALL_ON = {o: True for o in scan.OPTIONS}
FILTERS_ON = {f: True for f in scan.WORKSPACE_FILTERS}
VOCABULARY = scan_shape.load_vocabulary()
FIXTURE_RESULT = json.loads((ROOT / scan.FIXTURE_DIR / "scan_result.json").read_text(encoding="utf-8"))

# Distinctive made-up values that must never appear in any output: in values, as dictionary keys (including keys that
# look like plain words, and GUID keys), as list items and as header values.
PLANTED = ("zz-planted-value-qx7", "Quillon Marsh", "qxjordan", "aaaa1111-2222-4333-8444-planted00001",
           "planted-header-value-zz9", "plantedPlainWordKey")


def planted_result() -> dict:
    return {
        "workspaces": [{
            "id": PLANTED[3], "name": PLANTED[1], "description": PLANTED[0],
            PLANTED[5]: PLANTED[0],
            "datasets": [{"id": PLANTED[3], "name": PLANTED[0], "tables": [{"name": PLANTED[2], "columns": [
                {"name": PLANTED[0], "dataType": "String", "summarizeBy": None}]}]}],
            "users": [{"displayName": PLANTED[1], "emailAddress": PLANTED[2] + "@contoso.example"}],
            "tags": [PLANTED[0], PLANTED[2]],
            "misc": {PLANTED[3]: {"name": PLANTED[1]}, PLANTED[2]: 1, "Jordan": True},
        }],
        PLANTED[2]: [PLANTED[1]],
    }


def text_of(lines: list[str]) -> str:
    return "\n".join(lines)


class Shape(unittest.TestCase):

    def test_list_items_collapse_into_the_list_path_and_count_together(self):
        found = scan_shape.shape({"workspaces": [{"datasets": [{"tables": [{"columns": [{"name": "a"}, {"name": "b"}]},
                                                                            {"columns": [{"name": "c"}]}]}]}]},
                                 VOCABULARY)
        self.assertEqual(found["workspaces/datasets/tables/columns/name"].count, 3)
        self.assertEqual(found["workspaces/datasets/tables/columns"].types, {"list"})
        self.assertFalse(any("[" in p or any(ch.isdigit() for ch in p) for p in found))

    def test_plain_list_items_show_as_item(self):
        found = scan_shape.shape({"workspaces": [{"tags": ["x", "y", 3]}]}, VOCABULARY)
        self.assertEqual(found["workspaces/tags/(item)"].types, {"text", "number"})
        self.assertEqual(found["workspaces/tags/(item)"].count, 3)

    def test_a_list_at_the_root_is_walked_as_items(self):
        found = scan_shape.shape([{"id": "x"}, {"id": "y"}], VOCABULARY)
        self.assertEqual(found["(item)/id"].count, 2)

    def test_keys_outside_the_vocabulary_are_unlisted_and_counted_not_shown(self):
        found = scan_shape.shape({"workspaces": [{"misc": {"k1": 1, "k2": 2}, "Jordan": 1}]}, VOCABULARY)
        self.assertIn("workspaces/(unlisted key)", found)
        self.assertIn("workspaces/(unlisted key)/(unlisted key)", found)
        lines = scan_shape.compare_lines(found, {})
        self.assertIn("2 distinct keys", text_of(lines))
        self.assertNotIn("Jordan", text_of(lines))
        self.assertNotIn("misc", text_of(lines))

    def test_seven_type_words(self):
        found = scan_shape.shape({"id": "x", "isHidden": True, "rows": 3, "tags": [], "error": {}, "name": None},
                                 VOCABULARY)
        self.assertEqual({w for s in found.values() for w in s.types},
                         {"text", "true/false", "number", "list", "object", "null"})

    def test_both_real_only_fixture_only_and_type_differences(self):
        real = scan_shape.shape({"workspaces": [{"id": "x", "state": 1, "upstreamDatasets": []}]}, VOCABULARY)
        fixture = scan_shape.shape({"workspaces": [{"id": "y", "state": "Active", "sensitivityLabel": {}}]}, VOCABULARY)
        rows = {r[0]: r for r in scan_shape.compare_rows(real, fixture)}
        self.assertEqual(rows["workspaces/id"][1], "both")
        self.assertEqual(rows["workspaces/upstreamDatasets"][1], "real only")
        self.assertEqual(rows["workspaces/sensitivityLabel"][1], "fixture only")
        self.assertIn("type differs", rows["workspaces/state"][5])
        summary = scan_shape.compare_lines(real, fixture)[-1]
        self.assertIn("Types differ on 1 path", summary)

    def test_the_fixture_compared_with_itself_is_all_both(self):
        found = scan_shape.shape(FIXTURE_RESULT, VOCABULARY)
        rows = scan_shape.compare_rows(found, found)
        self.assertTrue(rows)
        self.assertEqual({r[1] for r in rows}, {"both"})
        self.assertFalse(any(r[5] for r in rows))

    def test_no_planted_value_or_key_is_ever_printed(self):
        lines = scan_shape.compare_lines(scan_shape.shape(planted_result(), VOCABULARY),
                                         scan_shape.shape(FIXTURE_RESULT, VOCABULARY))
        out = text_of(lines)
        for planted in PLANTED + ("Jordan", "contoso.example"):
            self.assertNotIn(planted, out)

    def test_every_printed_word_comes_from_the_vocabulary_or_fixed_labels(self):
        rows = scan_shape.compare_rows(scan_shape.shape(planted_result(), VOCABULARY), {})
        self.assertTrue(rows)
        for path, where, types, _, _, note in rows:
            self.assertIn(where, ("both", "real only", "fixture only"))
            self.assertTrue(set(types.split(", ")) <= set(scan_shape.TYPE_WORDS), types)
            self.assertRegex(note, r"\A(\d+ distinct keys?)?\Z")
            for part in path.split("/"):
                self.assertTrue(part in VOCABULARY.fields or part in (scan_shape.UNLISTED, scan_shape.ITEM), part)


class Vocabulary(unittest.TestCase):

    def test_every_fixture_and_recorded_response_key_is_listed(self):
        found = scan_shape.shape(FIXTURE_RESULT, VOCABULARY)
        self.assertFalse([p for p in found if scan_shape.UNLISTED in p])
        responses = json.loads((ROOT / scan_shape.RESPONSES_FILE).read_text(encoding="utf-8"))
        for name, entry in responses.items():
            if name.startswith("_"):
                continue
            bodies = [entry.get("body")]
            if entry.get("body_from"):                      # C4b: a tenant answer's pages, from the made-up tenant
                source = json.loads((ROOT / scan_shape.RESPONSES_FILE.parent.parent / entry["body_from"])
                                    .read_text(encoding="utf-8"))
                bodies = source.get("answers") or list(source["by_app"].values())
            if not name.startswith("token"):                # a token answer's body is never recorded
                for body in bodies:
                    self.assertFalse([p for p in scan_shape.shape(body, VOCABULARY) if scan_shape.UNLISTED in p], name)
            self.assertFalse([h for h in entry["headers"] if VOCABULARY.header(h) == scan_shape.UNLISTED_HEADER], name)

    def test_every_word_is_a_plain_field_name(self):
        data = json.loads((ROOT / scan_shape.VOCABULARY_FILE).read_text(encoding="utf-8"))
        for word in data["scan_fields"] + data["tenant_fields"] + data["header_names"]:
            self.assertRegex(word, scan_shape.WORD)
            # the only "@" allowed is an OData annotation's prefix (@odata.context, C4b): never an address
            self.assertNotIn("@", word.removeprefix("@odata."))

    def test_an_odata_prefix_is_the_only_at_sign_a_word_may_have(self):
        self.assertRegex("@odata.context", scan_shape.WORD)
        for bad in ("@contoso.example", "odata@contoso.example", "@odata.@x", "@@odata.context", "@odata."):
            with self.subTest(bad=bad):
                self.assertIsNone(scan_shape.WORD.fullmatch(bad))

    def test_a_vocabulary_with_anything_else_is_refused(self):
        import tempfile
        from pathlib import Path
        for bad in (["fine", "jordan@contoso.example"], ["has space"], [3], "not a list of words but a string"):
            with self.subTest(bad=str(bad)[:20]), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / scan_shape.VOCABULARY_FILE
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps({"scan_fields": bad, "header_names": []}), encoding="utf-8")
                with self.assertRaises(scan_shape.VocabularyError) as raised:
                    scan_shape.load_vocabulary(Path(tmp))
                self.assertNotIn("jordan", str(raised.exception))

    def test_a_missing_vocabulary_is_refused(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(scan_shape.VocabularyError):
            scan_shape.load_vocabulary(Path(tmp))


class Responses(unittest.TestCase):

    def test_header_values_and_body_values_are_never_kept(self):
        seen = scan_shape.ResponsesSeen(VOCABULARY)
        body = json.dumps({"id": PLANTED[3], "status": PLANTED[0], PLANTED[5]: PLANTED[1]}).encode()
        seen.add("getInfo", 202, {"RequestId": PLANTED[4], "X-Planted-Name-qx": "v"}, body)
        record = seen.record()
        text = json.dumps(record)
        for planted in PLANTED + ("X-Planted-Name-qx",):
            self.assertNotIn(planted, text)
        self.assertEqual(record["getInfo"]["statuses"], [202])
        self.assertEqual(record["getInfo"]["headers"], [scan_shape.UNLISTED_HEADER, "RequestId"])
        self.assertEqual(record["getInfo"]["body"]["id"], "text")

    def test_the_token_body_and_the_scan_result_are_not_recorded(self):
        seen = scan_shape.ResponsesSeen(VOCABULARY)
        seen.add("token", 200, {"Content-Type": "x"}, json.dumps({"access_token": PLANTED[0]}).encode())
        seen.add("scanResult", 200, {"Content-Type": "x"}, json.dumps({"workspaces": [{"id": PLANTED[3]}]}).encode())
        record = seen.record()
        self.assertNotIn("body", record["token"])
        self.assertNotIn("body", record["scanResult"])
        self.assertNotIn(PLANTED[0], json.dumps(record))

    def test_statuses_merge_and_error_bodies_are_kept_apart(self):
        seen = scan_shape.ResponsesSeen(VOCABULARY)
        seen.add("scanStatus", 200, {}, json.dumps({"status": "Running"}).encode())
        seen.add("scanStatus", 429, {"Retry-After": "47"}, json.dumps({"error": {"code": "x"}}).encode())
        seen.add("scanStatus", 200, {}, b"not json")
        entry = seen.record()["scanStatus"]
        self.assertEqual(entry["statuses"], [200, 429])
        self.assertIn("error/code", entry["error_body"])
        self.assertEqual(entry["body"][scan_shape.NOT_JSON], scan_shape.NOT_JSON)
        self.assertNotIn("47", json.dumps(entry))

    def test_the_recorded_responses_by_call(self):
        fixture = scan_shape.fixture_responses(ROOT, VOCABULARY)
        self.assertEqual(fixture["getInfo"]["statuses"], [202])
        self.assertEqual(fixture["modified"]["statuses"], [200])
        self.assertIn("RequestId", fixture["getInfo"]["headers"])
        self.assertIn(429, fixture["any call"]["statuses"])
        self.assertEqual(fixture["scanResult"]["statuses"], [200, 404])

    def test_every_successful_power_bi_answer_carries_request_id_and_date_like_the_trial_tenant(self):
        fixture = scan_shape.fixture_responses(ROOT, VOCABULARY)
        for call in ("modified", "getInfo", "scanStatus", "scanResult"):
            self.assertIn("RequestId", fixture[call]["headers"], call)
            self.assertIn("Date", fixture[call]["headers"], call)
        self.assertNotIn("Location", json.dumps(fixture))      # its value would be a real host; left out
        # The documented error shapes are unchanged: no Date was added to them.
        self.assertNotIn("Date", fixture["any call"]["headers"])
        self.assertEqual(fixture["any call"]["statuses"], [401, 403, 429, 503])

    def test_a_run_from_before_c2_says_what_wasnt_recorded(self):
        lines = scan_shape.responses_lines({"calls": {"counts": {"modified": 1, "getInfo": 1}}}, ROOT, VOCABULARY)
        self.assertIn("getInfo 1, modified 1", lines[0])
        self.assertIn("not recorded by this run", text_of(lines))


class LiveRunRecordsShapes(unittest.TestCase):
    """The real client over the fake transport saves each answer's shape with the scan."""

    def setUp(self):
        stack = contextlib.ExitStack()
        stack.enter_context(network_blocked())
        stack.enter_context(mock.patch.dict(os.environ, {"COUNTERSIGN_OFFLINE": "1"}))
        self.addCleanup(stack.close)

    def test_a_live_run_saves_responses_seen_without_values(self):
        fake = FakeTransport(script={"getInfo": ["error_429_retry_after"]})
        scanner = connect(fake)
        saved = scan.run_scan(scanner, ALL_ON, FILTERS_ON, clock=scanner.clock)
        seen = saved["responses_seen"]
        self.assertEqual(seen["getInfo"]["statuses"], [202, 429])
        self.assertIn("RequestId", seen["getInfo"]["headers"])
        self.assertIn("(item)/id", seen["modified"]["body"])
        for call in ("modified", "getInfo", "scanStatus", "scanResult"):
            self.assertTrue({"RequestId", "Date"} <= set(seen[call]["headers"]), call)
        self.assertEqual(sorted(seen),["getInfo", "modified", "scanResult", "scanStatus", "token"])
        text = json.dumps(seen)
        for value in ("7c1e0d3a-0000-4c00-9000-000000000202", FAKE_ENV["POWERBI_CLIENT_SECRET"], "fake-token",
                      "00000000-0000-4000-8000-000000000101", "Sales Analytics"):
            self.assertNotIn(value, text)
        self.assertNotIn("responses_seen", scan.FINGERPRINT_KEYS)

    def test_a_fixture_run_has_no_responses_seen(self):
        saved = scan.run_scan(scan.FixtureScanner(ROOT / scan.FIXTURE_DIR), ALL_ON, FILTERS_ON)
        self.assertNotIn("responses_seen", saved)


class Command(ScanProject):
    """scan_service.py --compare-fixture in a temporary project."""

    def setUp(self):
        super().setUp()
        stack = contextlib.ExitStack()
        stack.enter_context(network_blocked())
        stack.enter_context(mock.patch.dict(os.environ, {ROOT_VARIABLE: str(self.project.root),
                                                         "COUNTERSIGN_OFFLINE": "1"}))
        self.addCleanup(stack.close)

    def run_main(self, *args: str) -> tuple[int, str, str]:
        import scan_service
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = scan_service.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def save_real(self, result: dict | None = None, started: dt.datetime | None = None) -> str:
        scanner = connect(FakeTransport())
        saved = scan.run_scan(scanner, ALL_ON, FILTERS_ON, clock=scanner.clock, started=started)
        if result is not None:
            saved["result"] = result
        scan_store.save(self.project, saved)
        return saved["run_id"]

    def save_fixture(self, started: dt.datetime | None = None) -> str:
        saved = scan.run_scan(scan.FixtureScanner(self.fixture_dir), ALL_ON, FILTERS_ON, started=started)
        scan_store.save(self.project, saved)
        return saved["run_id"]

    def test_no_real_scan_says_so(self):
        self.save_fixture()
        code, out, _ = self.run_main("--compare-fixture")
        self.assertEqual(code, 1)
        self.assertIn("No saved real-tenant scan", out)

    def test_the_newest_real_scan_is_picked_over_newer_fixture_runs(self):
        start = dt.datetime(2026, 12, 8, 1, tzinfo=dt.timezone.utc)
        real = self.save_real(planted_result(), started=start)
        self.save_fixture(started=start + dt.timedelta(hours=2))
        code, out, err = self.run_main("--compare-fixture")
        self.assertEqual(code, 0, err)
        self.assertIn(f"run {real} (powerbi_admin_api, real tenant)", out)
        self.assertIn("real only", out)
        self.assertIn("No value was printed.", out)
        self.assertIn("getInfo", out)
        for planted in PLANTED + ("Jordan", "contoso.example"):
            self.assertNotIn(planted, out + err)

    def test_a_named_run_is_compared(self):
        run_id = self.save_fixture()
        code, out, _ = self.run_main("--compare-fixture", run_id)
        self.assertEqual(code, 0)
        self.assertIn("fixture, stand-in", out)
        self.assertIn("0 real only, 0 fixture only", out)
        self.assertIn("not recorded by this run", out)

    def test_an_unknown_run_is_refused(self):
        code, _, err = self.run_main("--compare-fixture", "20261208T000000Z-fixture-000000")
        self.assertEqual(code, 1)
        self.assertIn("no saved scan", err)


if __name__ == "__main__":
    unittest.main()
