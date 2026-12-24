"""Connectors step C2, commit 2: modifiedSince on the allow-list (Microsoft's format and window), Microsoft's time from
the sign-in answer's Date, tenant_key, scan_format 2, and the fixture's "changed since". No network: the fixture, the
fake transport with the network blocked, and stubbed clocks."""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import json
import os
import unittest
from unittest import mock

from tests import support  # noqa: F401  (puts scripts/ on the path)
from tests.fake_powerbi import FAKE_ENV, FakeTransport, connect, network_blocked
from tests.support import ROOT

import powerbi_admin_api as api
from countersign_core import scan_shape
from countersign_core import service_scan as scan

ALL_ON = {o: True for o in scan.OPTIONS}
FILTERS_ON = {f: True for f in scan.WORKSPACE_FILTERS}
NOW = dt.datetime(2026, 12, 14, 10, 0, 0, tzinfo=dt.timezone.utc)
BASE = "https://api.powerbi.com/v1.0/myorg/admin/workspaces/modified"
SALES, FINANCE, MARKETING, REPORTS = (f"00000000-0000-4000-8000-00000000010{i}" for i in (1, 2, 3, 6))


def since_url(moment: dt.datetime, extra: str = "") -> str:
    return f"{BASE}?excludePersonalWorkspaces=true&modifiedSince={api.format_since(moment)}{extra}"


class AllowList(unittest.TestCase):

    def test_microsofts_format(self):
        self.assertEqual(api.format_since(dt.datetime(2026, 12, 14, 8, 30, 3, 999, tzinfo=dt.timezone.utc)),
                         "2026-12-14T08:30:03.0000000Z")

    def test_modified_since_inside_the_window_is_allowed(self):
        for ago in (dt.timedelta(minutes=30), dt.timedelta(hours=1), dt.timedelta(days=30)):
            with self.subTest(ago=ago):
                api.check_request("modified", "GET", since_url(NOW - ago), None, now=NOW)

    def test_outside_the_window_is_refused_without_repeating_the_value(self):
        for ago, why in ((dt.timedelta(minutes=29, seconds=59), "less than 30 minutes"),
                         (dt.timedelta(days=30, seconds=1), "more than 30 days"),
                         (-dt.timedelta(hours=1), "less than 30 minutes")):
            with self.subTest(ago=ago), self.assertRaises(api.NotAllowedCall) as raised:
                api.check_request("modified", "GET", since_url(NOW - ago), None, now=NOW)
            self.assertIn(why, str(raised.exception))
            self.assertNotIn(api.format_since(NOW - ago), str(raised.exception))

    def test_without_microsofts_time_it_is_refused(self):
        with self.assertRaises(api.NotAllowedCall) as raised:
            api.check_request("modified", "GET", since_url(NOW - dt.timedelta(hours=1)), None)
        self.assertIn("Microsoft's time isn't known", str(raised.exception))

    def test_any_other_shape_is_refused(self):
        for value in ("2026-12-14T08:30:00Z", "2026-12-14T08:30:00.0000000", "2026-12-14 08:30:00.0000000Z",
                      "2026-12-14T08:30:00.0000000Z;x", "true", "2026-12-14T08:30:00.1234567Z"):
            with self.subTest(value=value), self.assertRaises(api.NotAllowedCall):
                api.check_request("modified", "GET", f"{BASE}?modifiedSince={value}", None, now=NOW)

    def test_only_the_modified_call_takes_it(self):
        good = api.format_since(NOW - dt.timedelta(hours=1))
        for name, method, url, body in (
                ("scanStatus", "GET", "https://api.powerbi.com/v1.0/myorg/admin/workspaces/scanStatus/"
                                      "aaaaaaaa-0000-4000-8000-000000000001?modifiedSince=" + good, None),
                ("getInfo", "POST", "https://api.powerbi.com/v1.0/myorg/admin/workspaces/getInfo?modifiedSince=" + good,
                 json.dumps({"workspaces": [SALES]}).encode())):
            with self.subTest(name=name), self.assertRaises(api.NotAllowedCall):
                api.check_request(name, method, url, body, now=NOW)

    def test_a_repeated_modified_since_is_refused(self):
        good = api.format_since(NOW - dt.timedelta(hours=1))
        with self.assertRaises(api.NotAllowedCall):
            api.check_request("modified", "GET", since_url(NOW - dt.timedelta(hours=2), f"&modifiedSince={good}"),
                              None, now=NOW)

    def test_the_self_check_refuses_a_time_key_anywhere_else(self):
        for name, since in (("scanStatus", ("modifiedSince",)), ("modified", ("modifiedSince", "createdSince")),
                            ("modified", ())):
            calls = dict(api.ALLOWED_CALLS)
            calls[name] = dataclasses.replace(calls[name], since=since)
            with self.subTest(name=name, since=since), mock.patch.object(api, "ALLOWED_CALLS", calls), \
                    self.assertRaises(scan.ScanStopped):
                api.self_check()
        api.self_check()


class Blocked(unittest.TestCase):

    def setUp(self):
        stack = contextlib.ExitStack()
        stack.enter_context(network_blocked())
        stack.enter_context(mock.patch.dict(os.environ, {"COUNTERSIGN_OFFLINE": "1"}))
        self.addCleanup(stack.close)


class Client(Blocked):

    def test_microsofts_time_comes_from_the_sign_in_answer(self):
        fake = FakeTransport(server_time=NOW)
        client = connect(fake)
        self.assertIsNone(client.server_now())
        client.modified_workspaces(True, True)
        self.assertEqual(client.server_now(), NOW)
        self.assertEqual(client.server_started_at, "2026-12-14T10:00:00Z")
        client.clock.sleep(90)
        self.assertEqual(client.server_now(), NOW + dt.timedelta(seconds=90))

    def test_a_date_on_a_later_answer_never_moves_microsofts_time(self):
        # Every Power BI answer carries a Date (the trial tenant, 2026-12-09); only the sign-in answer's is used.
        fake = FakeTransport(server_time=NOW)
        client = connect(fake)
        client.modified_workspaces(True, True)
        fake.server_time = NOW + dt.timedelta(hours=5)       # later answers now say a different time
        client.modified_workspaces(True, True)
        self.assertEqual(fake.names(), ["token", "modified", "modified"])
        self.assertEqual(client.server_now(), NOW)
        self.assertEqual(client.server_started_at, "2026-12-14T10:00:00Z")

    def test_changed_since_returns_only_what_changed_after_it(self):
        fake = FakeTransport(server_time=NOW)
        client = connect(fake)
        self.assertEqual(client.modified_workspaces(True, True, since=NOW - dt.timedelta(hours=1)), [FINANCE])
        self.assertEqual(client.modified_workspaces(True, True, since=NOW - dt.timedelta(days=4)), [FINANCE, MARKETING])
        sent = [r.url for r in fake.requests if FakeTransport.identify(r) == "modified"]
        self.assertTrue(all("modifiedSince=2026-12-" in u and ".0000000Z" in u for u in sent))
        self.assertEqual(fake.names()[0], "token")           # signed in before the time was used

    def test_a_too_recent_since_is_refused_before_anything_reaches_power_bi(self):
        fake = FakeTransport(server_time=NOW)
        client = connect(fake)
        with self.assertRaises(api.NotAllowedCall):
            client.modified_workspaces(True, True, since=NOW - dt.timedelta(minutes=10))
        self.assertEqual(fake.names(), ["token"])

    def test_no_date_header_means_no_changed_since_question(self):
        fake = FakeTransport(server_time=NOW, date_header=False)
        client = connect(fake)
        with self.assertRaises(scan.ScanStopped) as raised:
            client.modified_workspaces(True, True, since=NOW - dt.timedelta(hours=1))
        self.assertIn("no readable Date", str(raised.exception))
        self.assertEqual(fake.names(), ["token"])

    def test_a_429_on_the_changed_since_call_is_retried(self):
        fake = FakeTransport(server_time=NOW, script={"modified": ["error_429_retry_after"]})
        client = connect(fake)
        self.assertEqual(client.modified_workspaces(True, True, since=NOW - dt.timedelta(hours=1)), [FINANCE])
        self.assertEqual(fake.names().count("modified"), 2)

    def test_the_clock_difference_is_worked_out(self):
        client = api.AdminApiScanner(FAKE_ENV["POWERBI_TENANT_ID"], FAKE_ENV["POWERBI_CLIENT_ID"],
                                     FAKE_ENV["POWERBI_CLIENT_SECRET"], FakeTransport(server_time=NOW),
                                     clock=scan.SimulatedClock(), started=NOW + dt.timedelta(minutes=7))
        client.modified_workspaces(True, True)
        self.assertEqual(client.clock_skew_seconds(), 420)

    def test_tenant_key_is_a_hash_never_the_tenant_id(self):
        client = connect(FakeTransport())
        key = client.tenant_key()
        self.assertRegex(key, r"\A[0-9a-f]{12}\Z")
        self.assertNotIn(key, FAKE_ENV["POWERBI_TENANT_ID"])
        self.assertEqual(key, scan.tenant_key_of(FAKE_ENV["POWERBI_TENANT_ID"].upper()))

    def test_a_live_full_scan_saves_format_2_with_microsofts_time_and_the_tenant_key(self):
        fake = FakeTransport(server_time=NOW)
        client = connect(fake)
        saved = scan.run_scan(client, ALL_ON, FILTERS_ON, clock=client.clock)
        self.assertEqual((saved["scan_format"], saved["kind"], saved["kind_reason"]), (2, "full", None))
        self.assertEqual(saved["server_started_at"], "2026-12-14T10:00:00Z")
        self.assertEqual(saved["tenant_key"], client.tenant_key())
        self.assertNotIn(FAKE_ENV["POWERBI_TENANT_ID"], json.dumps(saved))
        self.assertTrue({"kind", "kind_reason", "tenant_key", "server_started_at"}.isdisjoint(scan.FINGERPRINT_KEYS))


class Fixture(unittest.TestCase):

    def fixture(self, now: dt.datetime = NOW) -> scan.FixtureScanner:
        return scan.FixtureScanner(ROOT / scan.FIXTURE_DIR, now=lambda: now)

    def test_changed_since_from_changes_json(self):
        fixture = self.fixture()
        self.assertEqual(fixture.modified_workspaces(True, True, since=NOW - dt.timedelta(hours=1)), [FINANCE])
        self.assertEqual(fixture.modified_workspaces(True, True, since=NOW - dt.timedelta(days=5)), [FINANCE, MARKETING])
        self.assertEqual(fixture.modified_workspaces(True, True, since=NOW - dt.timedelta(minutes=40)), [])
        self.assertEqual(fixture.modified_workspaces(True, True), [SALES, FINANCE, MARKETING, REPORTS])
        self.assertEqual(fixture.modified_workspaces(True, True, since=NOW - dt.timedelta(days=20)),
                         [SALES, FINANCE, MARKETING, REPORTS])

    def test_like_microsoft_it_refuses_outside_the_window(self):
        for ago in (dt.timedelta(minutes=10), dt.timedelta(days=31)):
            with self.subTest(ago=ago), self.assertRaises(scan.ScanStopped):
                self.fixture().modified_workspaces(True, True, since=NOW - ago)

    def test_a_fixture_scan_is_format_2_full_with_the_fixtures_tenant_key(self):
        saved = scan.run_scan(self.fixture(), ALL_ON, FILTERS_ON, started=NOW)
        self.assertEqual((saved["scan_format"], saved["kind"], saved["kind_reason"]), (2, "full", None))
        self.assertEqual(saved["tenant_key"], scan.tenant_key_of("contoso.example"))
        self.assertEqual(saved["server_started_at"], "2026-12-14T10:00:00Z")
        self.assertEqual(saved["counts"]["workspaces"], 4)

    def test_format_1_scans_read_as_full_with_no_tenant(self):
        old = {"scan_format": 1, "adapter": "powerbi_admin_api", "complete": True}
        self.assertEqual(scan.scan_kind(old), "full")
        self.assertIsNone(scan.tenant_of(old))
        self.assertIsNone(scan.tenant_of({"tenant_key": "not-a-key"}))
        self.assertEqual(scan.scan_kind({"kind": "changed"}), "changed")


class Vocabulary(unittest.TestCase):

    def test_microsofts_dataset_flags_are_listed_with_their_source(self):
        data = json.loads((ROOT / scan_shape.VOCABULARY_FILE).read_text(encoding="utf-8"))
        words = scan_shape.load_vocabulary().fields
        for name in ("isEffectiveIdentityRequired", "isEffectiveIdentityRolesRequired", "ContentProviderType",
                     "targetStorageMode", "summarizeBy"):
            self.assertIn(name, words)
        for name in ("isEffectiveIdentityRequired", "isEffectiveIdentityRolesRequired"):
            self.assertTrue(all("Datasets" in page for page in data["_sources"]["documented_elsewhere"][name]))
        self.assertNotIn("https://", json.dumps(data))           # no real host under fixtures/
        seen = {path.rsplit("/", 1)[-1] for path in data["_sources"]["seen_on_trial_tenant_not_documented"]}
        for undocumented in ("storageMode", "columnType", "contentProviderType", "originalReportObjectId", "configuredById"):
            self.assertIn(undocumented, words)
            self.assertIn(undocumented, seen, "on no page of the scanner's, so it is listed only because a real scan returned it")


if __name__ == "__main__":
    unittest.main()
