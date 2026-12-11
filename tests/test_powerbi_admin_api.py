"""The real Power BI scanner client (Connectors step C1b): the allow-lists, sign-in, secrets, limits, retries and
stops, all through a fake transport with recorded responses, a simulated clock and the network blocked. No test
here reaches Microsoft, and none reads a real .env."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

from tests import support  # noqa: F401  (puts scripts/ on the path)
from tests.fake_powerbi import (FAKE_ENV, FAKE_SECRET, FAKE_TOKEN, FIXTURE, FakeTransport, NetworkBlocked, connect,
                                network_blocked)
from tests.support import ScanProject

import powerbi_admin_api as api
from countersign_core import scan_store
from countersign_core import service_scan as scan
from countersign_core.project import ROOT_VARIABLE

ALL_ON = {o: True for o in scan.OPTIONS}
FILTERS_ON = {f: True for f in scan.WORKSPACE_FILTERS}
SCAN_GUID = "aaaaaaaa-0000-4000-8000-000000000001"


class Blocked(unittest.TestCase):
    """Every test runs with the network blocked and offline mode on, as in CI."""

    def setUp(self):
        stack = contextlib.ExitStack()
        stack.enter_context(network_blocked())
        stack.enter_context(mock.patch.dict(os.environ, {"COUNTERSIGN_OFFLINE": "1"}))
        self.addCleanup(stack.close)
        self.clock = scan.SimulatedClock()
        self.notes: list[str] = []

    def client(self, transport: FakeTransport, **kwargs) -> api.AdminApiScanner:
        return connect(transport, clock=self.clock, notes=self.notes, **kwargs)

    def scan_with(self, transport: FakeTransport, **kwargs) -> dict:
        return scan.run_scan(self.client(transport), ALL_ON, FILTERS_ON, clock=self.clock, notify=self.notes.append,
                             **kwargs)


class AllowList(Blocked):
    def test_token_request_shape(self):
        fake = FakeTransport()
        client = self.client(fake)
        client.modified_workspaces(True, True)
        token = fake.requests[0]
        self.assertEqual((token.method, fake.identify(token)), ("POST", "token"))
        self.assertEqual(token.url, f"https://login.microsoftonline.com/{FAKE_ENV['POWERBI_TENANT_ID']}/oauth2/v2.0/token")
        form = dict(urllib.parse.parse_qsl(token.body.decode()))
        self.assertEqual(form, {"client_id": FAKE_ENV["POWERBI_CLIENT_ID"], "client_secret": FAKE_SECRET,
                                "grant_type": "client_credentials", "scope": api.TOKEN_SCOPE})
        self.assertNotIn(FAKE_SECRET, token.url)
        self.assertNotIn("Authorization", token.headers)

    def test_modified_request_follows_the_settings(self):
        fake = FakeTransport()
        self.client(fake).modified_workspaces(True, False)
        url = fake.requests[1].url
        self.assertEqual(url, "https://api.powerbi.com/v1.0/myorg/admin/workspaces/modified?"
                              "excludePersonalWorkspaces=true&excludeInActiveWorkspaces=false")
        self.assertEqual(fake.requests[1].headers["Authorization"], f"Bearer {FAKE_TOKEN}")

    def test_getinfo_request_follows_the_options(self):
        fake = FakeTransport()
        client = self.client(fake)
        ids = client.modified_workspaces(True, True)
        client.request_scan(ids, {**ALL_ON, "artifact_users": False, "lineage": False})
        request = fake.requests[-1]
        self.assertEqual(request.method, "POST")
        self.assertEqual(dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(request.url).query)),
                         {"lineage": "false", "datasourceDetails": "true", "datasetSchema": "true",
                          "datasetExpressions": "true", "getArtifactUsers": "false"})
        self.assertEqual(json.loads(request.body), {"workspaces": ids})

    def test_status_and_result_paths_come_from_the_scan_id(self):
        fake = FakeTransport(statuses=("scanStatus_succeeded",))
        self.scan_with(fake)
        urls = [r.url for r in fake.requests if fake.identify(r) in ("scanStatus", "scanResult")]
        self.assertEqual(urls, [f"https://api.powerbi.com/v1.0/myorg/admin/workspaces/scanStatus/{SCAN_GUID}",
                                f"https://api.powerbi.com/v1.0/myorg/admin/workspaces/scanResult/{SCAN_GUID}"])

    def test_another_path_is_refused_before_the_transport(self):
        fake = FakeTransport()
        client = self.client(fake)
        with self.assertRaises(api.NotAllowedCall):
            api.check_request("modified", "GET", "https://api.powerbi.com/v1.0/myorg/admin/groups", None)
        with self.assertRaises(api.NotAllowedCall):
            client._send("deleteGroup")
        self.assertEqual(fake.requests, [])

    def test_another_method_is_refused(self):
        for method in ("PUT", "PATCH", "DELETE", "POST"):
            with self.subTest(method=method), self.assertRaises(api.NotAllowedCall):
                api.check_request("modified", method, "https://api.powerbi.com/v1.0/myorg/admin/workspaces/modified", None)

    def test_an_extra_query_key_is_refused_including_modified_since(self):
        base = "https://api.powerbi.com/v1.0/myorg/admin/workspaces/modified?"
        for query in ("modifiedSince=2026-12-01T00:00:00Z", "excludePersonalWorkspaces=yes",
                      "excludePersonalWorkspaces=true&excludePersonalWorkspaces=false", "top=10"):
            with self.subTest(query=query), self.assertRaises(api.NotAllowedCall):
                api.check_request("modified", "GET", base + query, None)

    def test_another_host_or_http_is_refused(self):
        for url in ("http://api.powerbi.com/v1.0/myorg/admin/workspaces/modified",
                    "https://api.powerbi.example/v1.0/myorg/admin/workspaces/modified",
                    "https://login.microsoftonline.com/v1.0/myorg/admin/workspaces/modified",
                    "https://api.powerbi.com:8443/v1.0/myorg/admin/workspaces/modified"):
            with self.subTest(url=url), self.assertRaises(api.NotAllowedCall):
                api.check_request("modified", "GET", url, None)

    def test_ids_must_be_guids(self):
        with self.assertRaises(api.NotAllowedCall):
            api.check_request("scanStatus", "GET",
                              "https://api.powerbi.com/v1.0/myorg/admin/workspaces/scanStatus/../groups", None)
        with self.assertRaises(api.NotAllowedCall):
            api.check_request("getInfo", "POST", "https://api.powerbi.com/v1.0/myorg/admin/workspaces/getInfo",
                              json.dumps({"workspaces": ["not-a-guid"]}).encode())
        with self.assertRaises(api.MissingKeys) as raised:
            api.connect(None, transport=FakeTransport(), env={**FAKE_ENV, "POWERBI_TENANT_ID": "contoso.example"})
        self.assertIn("POWERBI_TENANT_ID", str(raised.exception))
        self.assertNotIn("contoso.example", str(raised.exception))

    def test_redirects_are_refused(self):
        handler = api._NoRedirects()
        self.assertIsNone(handler.redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example/"))

    def test_every_call_has_a_timeout(self):
        fake = FakeTransport()
        self.scan_with(fake)
        self.assertTrue(fake.requests)
        self.assertEqual({r.timeout for r in fake.requests}, {api.TIMEOUT_SECONDS})

    def test_the_real_transport_reaches_no_network_in_tests(self):
        request = api.Request("GET", "https://api.powerbi.com/v1.0/myorg/admin/workspaces/modified", {}, None, 5)
        with self.assertRaises(api.Offline):
            api.UrllibTransport().send(request)                       # offline mode, as in CI
        with mock.patch.object(api.runtime, "offline", return_value=False):
            with self.assertRaises(api.TransportTimeout) as raised:  # past offline mode, the block still holds
                api.UrllibTransport().send(request)
        self.assertIn("NetworkBlocked", str(raised.exception) + repr(NetworkBlocked))


class Secrets(Blocked):
    def test_a_missing_key_stops_before_any_call(self):
        for key in api.ENV_KEYS:
            fake = FakeTransport()
            with self.subTest(key=key), self.assertRaises(api.MissingKeys) as raised:
                api.connect(None, transport=fake, env={k: v for k, v in FAKE_ENV.items() if k != key})
            self.assertIn(f"{key} is missing or empty in .env", str(raised.exception))
            self.assertIn("before any call", str(raised.exception))
            self.assertEqual(fake.requests, [])
            for value in FAKE_ENV.values():
                self.assertNotIn(value, str(raised.exception))

    def test_an_empty_key_counts_as_missing(self):
        with self.assertRaises(api.MissingKeys) as raised:
            api.connect(None, transport=FakeTransport(), env={**FAKE_ENV, "POWERBI_CLIENT_SECRET": "   "})
        self.assertIn("POWERBI_CLIENT_SECRET is missing or empty", str(raised.exception))

    def test_all_missing_keys_are_listed_together(self):
        with self.assertRaises(api.MissingKeys) as raised:
            api.connect(None, transport=FakeTransport(), env={})
        for key in api.ENV_KEYS:
            self.assertIn(key, str(raised.exception))

    def test_offline_refuses_before_env_is_read(self):
        with mock.patch.object(api, "read_env_file") as reader, self.assertRaises(api.Offline) as raised:
            api.connect(None)
        reader.assert_not_called()
        self.assertIn(".env was not read", str(raised.exception))

    def test_ci_refuses_even_with_every_key(self):
        with mock.patch.dict(os.environ, {"CI": "true", "COUNTERSIGN_OFFLINE": ""}), \
                mock.patch.object(api, "read_env_file", return_value=dict(FAKE_ENV)) as reader:
            with self.assertRaises(api.Offline):
                api.connect(None)
            reader.assert_not_called()

    def test_only_the_three_keys_and_only_from_the_env_file(self):
        with tempfile.TemporaryDirectory() as folder:
            env_file = Path(folder) / ".env"
            env_file.write_text("GEMINI_API_KEY=fake-other\n# comment\nPOWERBI_TENANT_ID=\"%s\"\nexport POWERBI_CLIENT_ID=%s\n"
                                % (FAKE_ENV["POWERBI_TENANT_ID"], FAKE_ENV["POWERBI_CLIENT_ID"]), encoding="utf-8")
            found = api.read_env_file(env_file)
            self.assertEqual(found, {"POWERBI_TENANT_ID": FAKE_ENV["POWERBI_TENANT_ID"],
                                     "POWERBI_CLIENT_ID": FAKE_ENV["POWERBI_CLIENT_ID"]})
            project = mock.Mock(root=Path(folder))
            with mock.patch.dict(os.environ, {"POWERBI_CLIENT_SECRET": FAKE_SECRET}), \
                    self.assertRaises(api.MissingKeys) as raised:
                api.connect(project, transport=FakeTransport())        # the environment variable is not used
            self.assertIn("POWERBI_CLIENT_SECRET", str(raised.exception))

    def test_repr_hides_the_secret_and_the_token(self):
        client = self.client(FakeTransport())
        client.modified_workspaces(True, True)
        for text in (repr(client), repr(client._token), repr(client._transport.requests[0])):
            self.assertNotIn(FAKE_SECRET, text)
            self.assertNotIn(FAKE_TOKEN, text)

    def test_a_refused_sign_in_stops_with_its_own_message(self):
        fake = FakeTransport(script={"token": ["token_error_invalid_secret"]})
        with self.assertRaises(api.SignInFailed) as raised:
            self.client(fake).modified_workspaces(True, True)
        message = str(raised.exception)
        self.assertIn("sign-in failed", message)
        self.assertIn("invalid_client", message)
        self.assertIn("AADSTS7000215", message)
        self.assertIn("the client secret is wrong", message)
        self.assertIn(api.SETUP_DOC, message)
        self.assertNotIn(FAKE_SECRET, message)                      # planted in Microsoft's description
        self.assertNotIn("Invalid client secret provided", message)  # descriptions are never shown
        self.assertNotIn("Likely causes", message)                   # not the 403 message
        self.assertEqual(fake.names(), ["token"])                    # no Power BI call

    def test_power_bi_errors_show_status_code_and_request_id_only(self):
        fake = FakeTransport(script={"getInfo": ["error_403"]})
        with self.assertRaises(api.AccessRefused) as raised:
            self.scan_with(fake)
        message = str(raised.exception)
        self.assertIn("403 on getInfo, error code PowerBINotAuthorizedException, request ID "
                      "7c1e0d3a-0000-4c00-9000-000000000403", message)
        self.assertNotIn("exceptionCulprit", message)
        self.assertNotIn("Bearer", message)

    def test_scrub_hides_secrets_and_token_shaped_text(self):
        jwt = "eyJ" + "a" * 20 + "." + "b" * 20 + "." + "c" * 10
        self.assertEqual(api.scrub(f"x {FAKE_SECRET} y {jwt}", [FAKE_SECRET]), "x [hidden] y [hidden]")


class Token(Blocked):
    def test_one_sign_in_for_a_short_scan(self):
        fake = FakeTransport()
        self.scan_with(fake)
        self.assertEqual(fake.names().count("token"), 1)

    def test_the_token_is_renewed_before_it_expires(self):
        fake = FakeTransport(statuses=("scanStatus_running",) * 30 + ("scanStatus_succeeded",), token_lifetime=600)
        self.scan_with(fake, poll_seconds=60)
        self.assertGreaterEqual(fake.names().count("token"), 3)        # 600 s tokens, renewed 5 minutes early

    def test_a_401_gets_one_fresh_sign_in_then_stops(self):
        fake = FakeTransport(script={"modified": ["error_401", "ok"]})
        self.assertTrue(self.client(fake).modified_workspaces(True, True))
        self.assertEqual(fake.names(), ["token", "modified", "token", "modified"])
        fake = FakeTransport(script={"getInfo": ["error_401", "error_401"]})
        with self.assertRaises(api.AccessRefused) as raised:
            self.scan_with(fake)
        self.assertIn("401 twice", str(raised.exception))

    def test_a_401_from_sign_in_stops_before_power_bi(self):
        fake = FakeTransport(script={"token": ["error_401"]})
        with self.assertRaises(api.SignInFailed):
            self.scan_with(fake)
        self.assertNotIn("modified", fake.names())


class Retries(Blocked):
    def test_429_with_retry_after_waits_exactly_then_succeeds(self):
        fake = FakeTransport(script={"getInfo": ["error_429_retry_after"]})
        saved = self.scan_with(fake)
        self.assertTrue(saved["complete"])
        self.assertIn(47, self.clock.waits)
        self.assertTrue(any("Waiting 47 seconds, as its Retry-After says (try 2 of 5)" in n for n in self.notes))

    def test_429_without_retry_after_backs_off(self):
        fake = FakeTransport(script={"getInfo": ["error_429_no_retry_after"] * 3})
        self.assertTrue(self.scan_with(fake, poll_seconds=45)["complete"])
        self.assertEqual([w for w in self.clock.waits if w != 45][:3], [30, 60, 120])

    def test_429_asking_for_too_long_fails_the_batch(self):
        saved = self.scan_with(FakeTransport(script={"getInfo": ["error_429_retry_after_long"]}))
        self.assertFalse(saved["complete"])
        self.assertEqual(saved["batches"][0]["kind"], "throttled")
        self.assertIn("3600 seconds", saved["batches"][0]["reason"])

    def test_429_five_times_fails_the_batch(self):
        saved = self.scan_with(FakeTransport(script={"getInfo": ["error_429_retry_after"] * 5}))
        self.assertFalse(saved["complete"])
        self.assertEqual((saved["batches"][0]["kind"], saved["batches"][0]["tries"]), ("throttled", 5))

    def test_5xx_then_success(self):
        saved = self.scan_with(FakeTransport(script={"scanResult": ["error_503", "error_503"]}), poll_seconds=45)
        self.assertTrue(saved["complete"])
        self.assertEqual([w for w in self.clock.waits if w != 45], [10, 30])

    def test_5xx_exhausted_fails_the_batch_with_its_workspaces(self):
        saved = self.scan_with(FakeTransport(script={"getInfo": ["error_503"] * 4}))
        batch = saved["batches"][0]
        self.assertEqual((batch["status"], batch["kind"], batch["tries"]), ("failed", "server_error", 4))
        self.assertEqual(len(batch["workspace_ids"]), 4)
        self.assertEqual(saved["missing_workspaces"], 4)

    def test_timeouts_exhausted_fail_the_batch(self):
        saved = self.scan_with(FakeTransport(script={"scanStatus": ["timeout"] * 4}))
        self.assertEqual(saved["batches"][0]["kind"], "timeout")
        self.assertFalse(saved["complete"])

    def test_a_403_stops_the_whole_scan_with_the_likely_causes(self):
        with self.assertRaises(api.AccessRefused) as raised:
            self.scan_with(FakeTransport(script={"modified": ["error_403"]}))
        message = str(raised.exception)
        for cause in ("Service principals can access read-only admin APIs", "isn't a member of that security group",
                      "admin-consent-required Power BI permissions"):
            self.assertIn(cause, message)

    def test_a_listing_that_fails_stops_the_scan(self):
        with self.assertRaises(scan.ScanStopped) as raised:
            self.scan_with(FakeTransport(script={"modified": ["error_503"] * 4}))
        self.assertIn("couldn't list the workspaces", str(raised.exception))


class Limits(Blocked):
    def test_the_budget_never_goes_over_microsofts_caps(self):
        fake = FakeTransport(generated=2500, statuses=("scanStatus_running",) * 3 + ("scanStatus_succeeded",))
        client = self.client(fake)
        saved = scan.run_scan(client, ALL_ON, FILTERS_ON, clock=self.clock)
        self.assertTrue(saved["complete"])
        self.assertEqual(saved["counts"]["workspaces"], 2500)
        for name, cap in api.HOURLY_CAPS.items():
            self.assertLessEqual(client.budget.most_in_any_hour(name), api.BUDGET[name])
            self.assertLess(api.BUDGET[name], cap)
        self.assertLessEqual(fake.most_open, 16)

    def test_the_budget_waits_when_used_up_and_counts_recent_runs(self):
        prior = {"modified": [-600.0] * api.BUDGET["modified"]}         # 27 listings 10 minutes ago
        fake = FakeTransport()
        client = self.client(fake, prior_calls=prior, max_budget_wait=3600)
        client.modified_workspaces(True, True)
        self.assertIn(3000.0, [round(w) for w in self.clock.waits])
        with self.assertRaises(scan.ScanStopped):                      # too long to wait: the listing stops
            connect(FakeTransport(), clock=scan.SimulatedClock(), prior_calls=prior,
                    max_budget_wait=60).modified_workspaces(True, True)

    def test_prior_calls_come_from_recent_real_scans(self):
        import datetime as dt
        now = dt.datetime(2026, 12, 4, 12, 0, tzinfo=dt.timezone.utc)
        saved = [{"adapter": "powerbi_admin_api", "calls": {"at": {"getInfo": ["2026-12-04T11:30:00Z",
                                                                               "2026-12-04T10:30:00Z"]}}},
                 {"adapter": "fixture", "calls": {"at": {"getInfo": ["2026-12-04T11:59:00Z"]}}}]
        self.assertEqual(api.prior_calls_from(saved, now, 5000.0), {"getInfo": [5000.0 - 1800]})

    def test_at_most_16_scans_in_flight(self):
        fake = FakeTransport(generated=2500)
        self.scan_with(fake)
        self.assertEqual(fake.most_open, 16)

    def test_scans_in_flight_setting_is_respected(self):
        fake = FakeTransport(generated=250)
        saved = self.scan_with(fake, in_flight=2)
        self.assertEqual(fake.most_open, 2)
        self.assertEqual([b["workspaces"] for b in saved["batches"]], [100, 100, 50])

    def test_polls_every_poll_seconds(self):
        self.scan_with(FakeTransport(statuses=("scanStatus_notstarted",) * 3 + ("scanStatus_succeeded",)),
                       poll_seconds=45)
        self.assertEqual(set(self.clock.waits), {45})

    def test_the_result_is_read_right_after_succeeded(self):
        fake = FakeTransport()
        self.scan_with(fake)
        names = fake.names()
        self.assertEqual(names[names.index("scanStatus") + 1:], ["scanStatus", "scanResult"])

    def test_a_result_fetched_too_late_fails_the_batch(self):
        saved = self.scan_with(FakeTransport(script={"scanResult": ["error_404_result"]}))
        batch = saved["batches"][0]
        self.assertEqual(batch["kind"], "result_expired")
        self.assertIn("24 hours", batch["reason"])

    def test_an_unknown_status_polls_to_the_limit(self):
        saved = self.scan_with(FakeTransport(statuses=("scanStatus_mystery",)), deadline_seconds=600)
        self.assertEqual(saved["batches"][0]["kind"], "not_finished")
        self.assertIn("'Paused'", saved["batches"][0]["reason"])
        self.assertGreaterEqual(self.clock.elapsed, 600 - scan.POLL_SECONDS)

    def test_an_exact_failed_fails_that_batch_with_microsofts_code(self):
        saved = self.scan_with(FakeTransport(statuses=("scanStatus_notstarted", "scanStatus_failed")))
        batch = saved["batches"][0]
        self.assertEqual(batch["kind"], "failed_status")
        self.assertIn("error code ScanFailed", batch["reason"])

    def test_a_full_scan_matches_the_fixture(self):
        saved = self.scan_with(FakeTransport())
        self.assertTrue(saved["complete"])
        self.assertEqual(saved["counts"]["workspaces"], 4)
        self.assertEqual(saved["counts"], scan.run_scan(scan.FixtureScanner(FIXTURE), ALL_ON, FILTERS_ON)["counts"])
        self.assertEqual(saved["calls"]["counts"], {"getInfo": 1, "modified": 1, "scanResult": 1, "scanStatus": 2,
                                                     "token": 1})

    def test_the_uploaded_csvs_onedrive_path_comes_back_restricted_through_the_real_client(self):
        # The fake answers scanResult from the fixture tenant, so the C1c case reaches the real client's own path.
        saved = self.scan_with(FakeTransport())
        found = scan.text_identities(saved["result"], scan.identity_patterns())
        self.assertEqual(sorted(p for p, _ in found), ["datasourceInstances/connectionDetails/url",
                                                       "workspaces/datasets/tables/source/expression"])
        for path, text, level in scan.pieces(saved["result"], "confidential", scan.identity_patterns()):
            if "/personal/" in text:
                self.assertEqual(level, scan.RESTRICTED, path)

    def test_250_workspaces_make_three_batches(self):
        saved = self.scan_with(FakeTransport(generated=250))
        self.assertEqual([b["workspaces"] for b in saved["batches"]], [100, 100, 50])

    def test_one_batch_fails_while_the_others_succeed(self):
        fake = FakeTransport(generated=250, status_for_batch={2: ("scanStatus_failed",)})
        saved = self.scan_with(fake)
        self.assertEqual([b["status"] for b in saved["batches"]], [scan.SUCCEEDED, "failed", scan.SUCCEEDED])
        self.assertFalse(saved["complete"])
        self.assertEqual(saved["missing_workspaces"], 100)
        self.assertEqual(len(saved["batches"][1]["workspace_ids"]), 100)
        self.assertEqual(saved["counts"]["workspaces"], 150)
        self.assertFalse(scan.service_access(saved, "powerbi_admin_api").available)


class Command(ScanProject):
    """scan_service.py with the real adapter, end to end, over the fake transport."""

    def setUp(self):
        super().setUp()
        self.set_adapter("powerbi_admin_api")
        stack = contextlib.ExitStack()
        stack.enter_context(network_blocked())
        stack.enter_context(mock.patch.dict(os.environ, {ROOT_VARIABLE: str(self.project.root),
                                                         "COUNTERSIGN_OFFLINE": "1"}))
        self.addCleanup(stack.close)

    def run_main(self, *args: str, transport: FakeTransport | None = None) -> tuple[int, str, str]:
        import scan_service
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = scan_service.main(list(args), transport=transport, env=FAKE_ENV if transport else None,
                                     clock=scan.SimulatedClock())
        return code, out.getvalue(), err.getvalue()

    def test_no_secret_or_token_in_output_or_the_scan_file(self):
        fake = FakeTransport(script={"getInfo": ["error_429_retry_after", "error_503"], "scanStatus": ["error_401"]})
        code, out, err = self.run_main("--live", transport=fake)
        self.assertEqual(code, 0, out + err)
        saved_files = list(scan_store.scans_dir(self.project).glob("*.json"))
        self.assertEqual(len(saved_files), 1)
        for text in (out, err, saved_files[0].read_text(encoding="utf-8")):
            self.assertNotIn(FAKE_SECRET, text)
            self.assertNotIn(FAKE_TOKEN, text)
        self.assertIn("Calls this run:", out)

    def test_a_refused_sign_in_saves_nothing(self):
        code, out, err = self.run_main("--live", transport=FakeTransport(script={"token": ["token_error_invalid_secret"]}))
        self.assertEqual(code, 1)
        self.assertIn("sign-in failed", err)
        self.assertNotIn(FAKE_SECRET, out + err)
        self.assertFalse(scan_store.scans_dir(self.project).exists())

    def test_live_is_required(self):
        fake = FakeTransport()
        code, out, _ = self.run_main(transport=fake)
        self.assertEqual(code, 0)
        self.assertIn("only with --live", out)
        self.assertEqual(fake.requests, [])

    def test_the_dry_run_calls_nothing_and_shows_every_call(self):
        fake = FakeTransport()
        code, out, _ = self.run_main("--dry-run", transport=fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.requests, [])
        for piece in ("login.microsoftonline.com", "workspaces/modified", "workspaces/getInfo", "scanStatus",
                      "scanResult", ".env not read: offline mode is on", "every 30 seconds"):
            self.assertIn(piece, out)

    def test_if_configured_never_scans_a_real_tenant(self):
        fake = FakeTransport()
        code, out, _ = self.run_main("--if-configured", transport=fake)
        self.assertEqual(code, 0)
        self.assertIn("only by hand", out)
        self.assertEqual(fake.requests, [])

    def test_offline_mode_refuses_the_real_transport(self):
        code, _, err = self.run_main("--live")                    # no fake: the real transport, offline mode on
        self.assertEqual(code, 1)
        self.assertIn("Offline mode is on", err)
        self.assertFalse(scan_store.scans_dir(self.project).exists())


if __name__ == "__main__":
    unittest.main()
