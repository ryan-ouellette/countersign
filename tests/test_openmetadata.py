"""Reading a real OpenMetadata (Connectors C8b; docs/plans/catalog_openmetadata.md): the client's allow-list, the token,
retries and stops, the call plan (version, bot, rights, properties, lists), scan_catalog.py --read --live, the dry run,
--compare-fixture, the catalog-only R-061 line, the new settings and the Status screen. Every test talks to
tests/fake_openmetadata.py with the network blocked: no real call, ever."""

from __future__ import annotations

import contextlib
import copy
import datetime as dt
import io
import json
import os
import re
import unittest
from pathlib import Path
from unittest import mock

from tests.support import ROOT, ScanProject

import openmetadata_api as api
import scan_catalog
from countersign_core import catalog as C
from countersign_core import catalog_fixture as F
from countersign_core import catalog_openmetadata as OM
from countersign_core import catalog_rules as R
from countersign_core import catalog_store as S
from countersign_core import rules, scan_shape, settings_edit
from countersign_core.service_scan import SimulatedClock
from countersign_core.settings import SettingsError, load_setting, load_settings
from tests.fake_openmetadata import (BASE_URL, FAKE_ENV, FAKE_TOKEN, NOW, RESPONSES, FakeOpenMetadata, list_pages,
                                     make_token, network_blocked, without_ci)

URL = BASE_URL + "/api/v1"
LIST_QUERY = "fields={fields}&limit=100&include=non-deleted"
PEOPLE_TEXT = ("Jordan Sample", "Alex Example", "Taylor Placeholder", "Sales Analytics", "contoso.example",
               "9d0c0000-0000-4000-8000", "countersign-reader", "Countersign Reader", "Organization policy",
               "Token verification", "CatalogPrincipal")


def demo_block() -> dict:
    """The demo's catalog block from the working copy (the throwaway projects start from it)."""
    import yaml
    return yaml.safe_load((ROOT / "governance" / "organization.yml").read_text(encoding="utf-8"))["catalog"]


class AllowListTest(unittest.TestCase):

    def ok(self, name: str, query: str = "", continuation: str | None = None) -> None:
        api.check_request(name, "GET", URL + api.ALLOWED_CALLS[name].path[len("/api/v1"):] + (f"?{query}" if query else ""),
                          continuation)

    def refused(self, name: str, url: str, method: str = "GET", continuation: str | None = None) -> str:
        with self.assertRaises(api.NotAllowedCall) as raised:
            api.check_request(name, method, url, continuation)
        self.assertIn("Nothing was sent.", str(raised.exception))
        return str(raised.exception)

    def test_the_eight_calls_are_allowed_as_built(self):
        for name in ("version", "whoami"):
            self.ok(name)
        self.ok("permissions", "limit=1000")
        self.ok("metricType", "fields=customProperties")
        self.ok("modelType", "fields=customProperties")
        self.ok("metrics", LIST_QUERY.format(fields="owners,reviewers,domains,tags,extension"))
        self.ok("terms", LIST_QUERY.format(fields="owners,reviewers,tags"))
        self.ok("models", LIST_QUERY.format(fields="owners,extension,columns") + "&after=abc%3D", "abc=")
        self.assertEqual(api.build_url(BASE_URL, "metrics", {"fields": OM.METRIC_FIELDS, "limit": "100"}),
                         URL + "/metrics?fields=owners,reviewers,domains,tags,extension&limit=100")

    def test_everything_else_is_refused_and_nothing_is_sent(self):
        self.assertIn("not in ALLOWED_CALLS", self.refused("users", URL + "/users"))
        self.assertIn("not in ALLOWED_CALLS", self.refused("metrics", URL + "/metrics/3f2b6c1e-0000-4000-8000-0000000000a1"))
        self.assertIn("only GET", self.refused("metrics", URL + "/metrics", method="PUT"))
        self.assertIn("only http", self.refused("metrics", "https://localhost:8585/api/v1/metrics"))
        self.assertIn("host not allowed", self.refused("metrics", "http://catalog.contoso.example:8585/api/v1/metrics"))
        self.assertIn("host not allowed", self.refused("metrics", "http://user:pw@localhost:8585/api/v1/metrics"))
        self.assertIn("only port 8585", self.refused("metrics", "http://localhost:8080/api/v1/metrics"))
        self.assertIn("only port 8585", self.refused("metrics", "http://localhost/api/v1/metrics"))
        self.assertIn("after isn't the one the previous page gave",
                      self.refused("metrics", URL + "/metrics?after=other", continuation="mine"))
        self.assertIn("after can only be the after the previous page gave",
                      self.refused("metrics", URL + "/metrics?after=mine"))
        self.assertIn("fields must be exactly", self.refused("metrics", URL + "/metrics?fields=owners,usageSummary"))
        self.assertIn("query option 'q' is not allowed", self.refused("metrics", URL + "/metrics?q=x"))
        self.assertIn("repeated", self.refused("metrics", URL + "/metrics?limit=1&limit=2"))
        self.assertIn("limit must be a whole number", self.refused("metrics", URL + "/metrics?limit=5000"))
        self.assertIn("not in ALLOWED_CALLS", self.refused("version", URL + "/system/version#x"))
        self.assertIn("after", self.refused("version", URL + "/system/version?after=x"))

    def test_the_self_check_guards_the_allow_list(self):
        api.self_check()
        with mock.patch.dict(api.ALLOWED_CALLS, {"metrics": api.Call(api.API + "/metrics", method="POST")}):
            with self.assertRaises(OM.ReadStopped):
                api.self_check()
        with mock.patch.object(api, "ALLOWED_HOSTS", ("localhost", "127.0.0.1", "catalog.contoso.example")):
            with self.assertRaises(OM.ReadStopped):
                api.self_check()
        with mock.patch.dict(api.ALLOWED_CALLS, {"lineage": api.Call(api.API + "/lineage")}):
            with self.assertRaises(OM.ReadStopped):
                api.self_check()

    def test_the_real_transport_uses_no_proxy_follows_no_redirect_and_refuses_offline(self):
        import urllib.request
        with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://proxy.contoso.example:3128",
                                          "http_proxy": "http://proxy.contoso.example:3128"}):
            transport = api.UrllibTransport()
        self.assertFalse([h for h in transport._opener.handlers
                          if isinstance(h, urllib.request.ProxyHandler) and h.proxies])
        self.assertTrue(any(isinstance(h, api._NoRedirects) for h in transport._opener.handlers))
        request = api.Request("GET", URL + "/system/version", {}, 1)
        with network_blocked(), mock.patch.dict(os.environ, {"COUNTERSIGN_OFFLINE": "1"}):
            with self.assertRaises(api.Offline):
                transport.send(request)
        with network_blocked(), mock.patch.object(api.runtime, "offline", return_value=False):
            for url in ("https://localhost:8585/api/v1/system/version", "http://example.com:8585/api/v1/system/version",
                        "http://localhost:9000/api/v1/system/version"):
                with self.assertRaises(api.NotAllowedCall):
                    transport.send(api.Request("GET", url, {}, 1))
            with self.assertRaises(api.NotAllowedCall):
                transport.send(api.Request("POST", URL + "/metrics", {}, 1))

    def test_the_hosts_match_the_settings(self):
        from countersign_core import settings
        self.assertEqual(api.ALLOWED_HOSTS, settings.OPENMETADATA_HOSTS)
        self.assertEqual((api.ALLOWED_PORT, api.SCHEME), (settings.OPENMETADATA_PORT, settings.OPENMETADATA_SCHEME))


class TokenTest(unittest.TestCase):

    def test_the_expiry_is_read_and_nothing_else_is_kept(self):
        expires, problem = api.jwt_expiry(FAKE_TOKEN)
        self.assertIsNone(problem)
        self.assertEqual(expires.date(), (NOW + dt.timedelta(days=30)).date())
        self.assertEqual(api.jwt_expiry(make_token(None)), (None, None))
        for bad in ("not-a-token", "a.b", "a.b.c.d", "eyJhbGciOi.!!!.c", "x.bm90IGpzb24.y"):
            expires, problem = api.jwt_expiry(bad)
            self.assertIsNone(expires)
            self.assertIsNotNone(problem, bad)
            self.assertNotIn(bad, problem)

    def test_env_gives_only_the_one_key(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".env"
            path.write_text(f'POWERBI_CLIENT_SECRET=x\nexport OPENMETADATA_JWT="{FAKE_TOKEN}"\n# c\n', encoding="utf-8")
            self.assertEqual(api.read_env_file(path), {api.ENV_KEY: FAKE_TOKEN})
            self.assertEqual(api.read_env_file(Path(tmp) / "none"), {})
        with mock.patch.dict(os.environ, {api.ENV_KEY: FAKE_TOKEN}):
            self.assertEqual(api.read_env_file(Path(tmp) / "none"), {})       # never the process environment

    def test_the_token_never_shows(self):
        client = api.OpenMetadataClient(BASE_URL, FAKE_TOKEN, FakeOpenMetadata(), max_calls=10)
        self.assertEqual(repr(client._token), "_Token(hidden)")
        self.assertNotIn(FAKE_TOKEN, repr(client))
        self.assertNotIn(FAKE_TOKEN, repr(api.Request("GET", URL, {"Authorization": "Bearer " + FAKE_TOKEN}, 1)))
        self.assertEqual(api.scrub(f"a {FAKE_TOKEN} b", (FAKE_TOKEN,)), "a [hidden] b")
        self.assertEqual(api.scrub(f"a {make_token(NOW)} b"), "a [hidden] b")      # anything token-shaped


class ConnectTest(ScanProject):

    def setUp(self):
        super().setUp()
        self.block = load_setting(self.project, "catalog")

    def test_offline_and_ci_refuse_before_env_is_read(self):
        (self.project.root / ".env").write_text(f"{api.ENV_KEY}={FAKE_TOKEN}\n", encoding="utf-8")
        for variable in ("CI", "TF_BUILD", "COUNTERSIGN_OFFLINE"):
            with network_blocked(), mock.patch.dict(os.environ, {variable: "1"}), \
                    mock.patch.object(api, "read_env_file", side_effect=AssertionError(".env was read")) as reader:
                with self.assertRaises(api.Offline) as raised:
                    api.connect(self.project, self.block)
                reader.assert_not_called()
                self.assertIn(".env was not read", str(raised.exception))
                self.assertIn("offline mode is on", api.token_status(self.project))

    def test_a_missing_bad_or_expired_token_stops_before_any_call(self):
        fake = FakeOpenMetadata()
        for env, words in (({}, "OPENMETADATA_JWT is missing or empty in .env"),
                           ({api.ENV_KEY: "bot-name"}, "isn't a JWT"),
                           ({api.ENV_KEY: make_token(NOW - dt.timedelta(days=1))}, "The bot's token expired on 2026-12-18")):
            with self.assertRaises(api.TokenProblem) as raised:
                api.connect(self.project, self.block, transport=fake, env=env, now=NOW)
            self.assertIn(words, str(raised.exception))
            self.assertNotIn("bot-name", str(raised.exception))
        self.assertEqual(fake.requests, [])

    def test_a_token_close_to_expiry_warns(self):
        said = []
        client = api.connect(self.project, self.block, transport=FakeOpenMetadata(),
                             env={api.ENV_KEY: make_token(NOW + dt.timedelta(days=3))}, now=NOW, notify=said.append)
        self.assertEqual(client.token_expires.date().isoformat(), "2026-12-22")
        self.assertIn("expires on 2026-12-22, in 3 days", said[0])
        self.assertIn("expires 2027-01-18, in 30 days", api.token_status(self.project, FAKE_ENV, NOW))
        self.assertIn("MISSING", api.token_status(self.project, {}, NOW))
        self.assertIn("EXPIRED", api.token_status(self.project, {api.ENV_KEY: make_token(NOW - dt.timedelta(days=2))}, NOW))

    def test_a_base_url_off_the_allow_list_is_refused(self):
        block = {**self.block, "openmetadata": {**self.block["openmetadata"], "base_url": "http://10.0.0.5:8585"}}
        with self.assertRaises(OM.ReadStopped):
            api.connect(self.project, block, transport=FakeOpenMetadata(), env=FAKE_ENV, now=NOW)


class ClientTest(unittest.TestCase):

    def client(self, fake: FakeOpenMetadata, max_calls: int = 300) -> api.OpenMetadataClient:
        self.clock = SimulatedClock()
        return api.OpenMetadataClient(BASE_URL, FAKE_TOKEN, fake, max_calls=max_calls, clock=self.clock)

    def test_the_token_goes_only_in_the_header_built_by_send(self):
        fake = FakeOpenMetadata()
        with network_blocked():
            self.assertEqual(self.client(fake).get("version")["version"], "2.1.2")
        self.assertEqual(fake.tokens_seen, {FAKE_TOKEN})
        self.assertNotIn(FAKE_TOKEN, fake.requests[0].url)

    def test_timeouts_and_server_errors_are_retried_then_the_part_fails(self):
        fake = FakeOpenMetadata({"version": ["timeout", "error_500"]})
        with network_blocked():
            self.assertEqual(self.client(fake).get("version")["version"], "2.1.2")
        self.assertEqual(self.clock.waits, [2, 5])
        fake = FakeOpenMetadata({"terms": ["timeout", "timeout", "timeout"]})
        with network_blocked(), self.assertRaises(OM.PartFailed) as raised:
            self.client(fake).get("terms")
        self.assertEqual(raised.exception.why, "no answer after 3 tries (no answer (timeout))")

    def test_a_429_waits_for_retry_after_then_gives_up(self):
        fake = FakeOpenMetadata({"metrics": ["error_429", "ok"]})
        with network_blocked():
            self.client(fake).get("metrics")
        self.assertEqual(self.clock.waits, [2])
        fake = FakeOpenMetadata({"metrics": ["error_429"] * 3})
        with network_blocked(), self.assertRaises(OM.PartFailed) as raised:
            self.client(fake).get("metrics")
        self.assertIn("rate limited (429) 3 times", raised.exception.why)

    def test_stops_and_part_failures(self):
        with network_blocked():
            fake = FakeOpenMetadata({"version": ["refused"]})
            with self.assertRaises(api.NotAnswering) as raised:
                self.client(fake).get("version")
            self.assertEqual(len(fake.requests), 1)                             # never retried
            self.assertIn("isn't answering at http://127.0.0.1:8585 (connection refused)", str(raised.exception))
            with self.assertRaises(api.TokenProblem) as raised:
                self.client(FakeOpenMetadata({"version": ["error_401"]})).get("version")
            self.assertIn("refused the token (401)", str(raised.exception))
            self.assertNotIn("verification", str(raised.exception))             # OpenMetadata's message never shown
            for entry, words in (("error_403", "permission denied (403)"), ("error_404", "answered 404")):
                with self.assertRaises(OM.PartFailed) as raised:
                    self.client(FakeOpenMetadata({"terms": [entry]})).get("terms")
                self.assertIn(words, raised.exception.why)
                self.assertNotIn("CatalogPrincipal", raised.exception.why)

    def test_redirects_bodies_that_arent_json_and_the_budget(self):
        fake = FakeOpenMetadata()
        fake.send = lambda r: api.Response(302, {"Location": "http://elsewhere.example/"}, b"")
        with network_blocked(), self.assertRaises(OM.PartFailed) as raised:
            self.client(fake).get("version")
        self.assertIn("a redirect, which Countersign never follows", raised.exception.why)
        fake = FakeOpenMetadata()
        fake.send = lambda r: api.Response(200, {}, b"<html>")
        with network_blocked(), self.assertRaises(OM.PartFailed) as raised:
            self.client(fake).get("version")
        self.assertEqual(raised.exception.why, "the answer isn't JSON")
        client = self.client(FakeOpenMetadata(), max_calls=1)
        with network_blocked():
            client.get("version")
            with self.assertRaises(OM.PartFailed) as raised:
                client.get("whoami")
        self.assertIn("max_calls 1", raised.exception.why)

    def test_paging_follows_after_exactly_as_given(self):
        fake = FakeOpenMetadata()
        client = self.client(fake)
        query = {"fields": OM.METRIC_FIELDS, "limit": "100", "include": "non-deleted"}
        with network_blocked():
            first = client.get("metrics", query)
            with self.assertRaises(api.NotAllowedCall):
                client.get("metrics", {**query, "after": "made-up"})
            client.get("metrics", {**query, "after": first["paging"]["after"]})
            with self.assertRaises(api.NotAllowedCall):                       # the last page gave none
                client.get("metrics", {**query, "after": first["paging"]["after"]})
        self.assertEqual(len(fake.requests), 2)


class ReadTest(ScanProject):
    """catalog_openmetadata.read through the client and the fake."""

    def setUp(self):
        super().setUp()
        self.block = load_setting(self.project, "catalog")
        self.config = C.config_for(self.project)

    def read(self, fake: FakeOpenMetadata | None = None, block: dict | None = None):
        self.fake = fake or FakeOpenMetadata()
        client = api.connect(self.project, block or self.block, transport=self.fake, env=FAKE_ENV, now=NOW,
                             clock=SimulatedClock())
        with network_blocked():
            return OM.read(client, self.config, block or self.block, C.catalog_key_of("openmetadata", BASE_URL))

    def test_a_full_read_gives_the_same_catalog_as_the_fixture(self):
        read, info = self.read()
        self.assertEqual(self.fake.calls, ["version", "whoami", "permissions", "metricType", "modelType", "metrics",
                                           "metrics", "metrics", "terms", "models"])
        self.assertEqual({p: s["state"] for p, s in read.parts.items()},
                         {"metrics": "present", "terms": "present", "models": "present", "stamps": "present"})
        fixture = F.FixtureCatalog(self.project.root / F.FIXTURE_DIR, self.config).read()
        self.assertEqual(C.counts(read), C.counts(fixture))
        self.assertEqual((read.adapter, read.shape), ("openmetadata", "openmetadata"))
        self.assertEqual(info["version"], "2.1.2")
        self.assertEqual(info["bot"], {"is_bot": True, "is_admin": False})
        self.assertEqual(info["rights"], {"view_only": True, "beyond_view": {}})
        self.assertEqual(info["properties"]["metric"]["missing"], [])
        self.assertEqual(info["properties"]["model"], {"used": ["modelKey"], "missing": [], "others": 0,
                                                       "other_case": {}})
        self.assertEqual(info["warnings"], [])

    def test_another_patch_warns_and_another_minor_release_stops(self):
        _, info = self.read(FakeOpenMetadata(version="2.1.3"))
        self.assertIn("read with 2.1.3; the reader was checked against 2.1.2", info["warnings"][0])
        for version in ("2.2.0", "1.9.9", "next"):
            with self.assertRaises(OM.ReadStopped):
                self.read(FakeOpenMetadata(version=version))
            self.assertEqual(self.fake.calls, ["version"])

    def test_only_a_bots_token_that_isnt_an_admins_reads(self):
        for whoami in ("whoami_person", "whoami_admin"):
            with self.assertRaises(OM.ReadStopped) as raised:
                self.read(FakeOpenMetadata(whoami=whoami))
            self.assertIn("belongs to a person, not a bot (or to an admin)", str(raised.exception))
            self.assertEqual(self.fake.calls, ["version", "whoami"])
        with self.assertRaises(OM.ReadStopped) as raised:
            self.read(FakeOpenMetadata(bodies={"whoami": {"name": "x"}}))
        self.assertIn("doesn't say whether this token is a bot's", str(raised.exception))

    def test_rights_beyond_viewing_are_a_warning_naming_the_operations(self):
        _, info = self.read(FakeOpenMetadata(permissions="permissions_edit"))
        self.assertEqual(info["rights"], {"view_only": False, "beyond_view": {"EditOwners": 3}})
        self.assertIn("the bot may do more than view: EditOwners on 3 resource types", info["warnings"][0])
        _, info = self.read(FakeOpenMetadata({"permissions": ["error_403"]}))
        self.assertIsNone(info["rights"]["view_only"])
        self.assertEqual(OM.rights_of({"data": "x"})["view_only"], None)
        odd = OM.rights_of({"data": [{"permissions": [{"operation": "edit everything!", "access": "allow"}]}]})
        self.assertEqual(odd["beyond_view"], {"(an operation with an unexpected name)": 1})

    def test_a_refused_part_is_missing_and_the_others_read(self):
        read, _ = self.read(FakeOpenMetadata({"terms": ["error_403"]}))
        self.assertEqual(read.parts["terms"]["state"], "missing")
        self.assertIn("permission denied (403)", read.parts["terms"]["why"])
        self.assertEqual((read.parts["metrics"]["state"], read.parts["models"]["state"]), ("present", "present"))

    def test_a_failure_on_a_later_page_leaves_the_part_partial(self):
        read, _ = self.read(FakeOpenMetadata({"metrics": ["ok", "error_500", "error_500", "error_500"]}))
        self.assertEqual(read.parts["metrics"], {"state": "partial", "why": "OpenMetadata answered 500 after 3 tries"})
        self.assertEqual(len(read.metrics), 4)

    def test_the_page_limit_leaves_the_part_partial(self):
        block = {**self.block, "openmetadata": {**self.block["openmetadata"], "max_pages": 3}}
        read, _ = self.read(FakeOpenMetadata(endless=("models",)), block)
        self.assertEqual(read.parts["models"], {"state": "partial", "why": "stopped after 3 pages (catalog.openmetadata.max_pages)"})

    def test_a_property_the_catalog_doesnt_have_is_not_set_up_not_empty(self):
        body = json.loads(json.dumps(RESPONSES["metricType_200"]["body"]))
        body["customProperties"] = [p for p in body["customProperties"] if p["name"] != "denominator"]
        _, info = self.read(FakeOpenMetadata(bodies={"metricType": body}))
        self.assertEqual(info["properties"]["metric"]["missing"], ["denominator"])
        self.assertEqual(OM.missing_property_for({"openmetadata": info}, "extension.denominator"), "denominator")
        self.assertIsNone(OM.missing_property_for({"openmetadata": info}, "extension.numerator"))
        self.assertIsNone(OM.missing_property_for({"openmetadata": info}, "metricType"))

    def test_the_properties_the_settings_use(self):
        used = OM.properties_used(self.block)
        self.assertEqual(used["metric"], ["dataSource", "denominator", "exclusions", "metricId", "models", "notes",
                                          "numerator"])
        self.assertEqual(used["model"], ["modelKey"])
        self.assertEqual(OM.defined_properties({"name": "metric"}), set())
        self.assertIsNone(OM.defined_properties({"customProperties": "x"}))

    def test_one_catalog_key_for_both_local_names(self):
        self.assertEqual(C.catalog_key_of("openmetadata", "http://127.0.0.1:8585"),
                         C.catalog_key_of("openmetadata", "http://localhost:8585/"))
        self.assertNotEqual(C.catalog_key_of("openmetadata", "http://127.0.0.1:8585"),
                            C.catalog_key_of("fixture", "http://127.0.0.1:8585"))


class CommandTest(ScanProject):
    """scan_catalog.py with adapters.governance_catalog: openmetadata, against the fake."""

    def setUp(self):
        super().setUp()
        settings_edit.set_value(self.project.settings, "adapters.governance_catalog", "openmetadata")

    def run_cli(self, *argv: str, fake: FakeOpenMetadata | None = None, env=FAKE_ENV,
                ci: bool = False) -> tuple[int, str, str]:
        """scan_catalog.py against the fake, with CI and TF_BUILD removed (ci=True keeps CI=true, to prove it refuses)."""
        self.fake = fake or FakeOpenMetadata()
        out, err = io.StringIO(), io.StringIO()
        environment = mock.patch.dict(os.environ, {"CI": "true"}) if ci else without_ci()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), network_blocked(), environment:
            code = scan_catalog.main(list(argv), project=self.project, transport=self.fake, env=env,
                                     clock=SimulatedClock(), now=NOW)
        return code, out.getvalue(), err.getvalue()

    def saved_text(self) -> str:
        return "\n".join((self.project.root / S.CATALOG_DIR / f"{r}.json").read_text(encoding="utf-8")
                         for r in S.runs(self.project))

    def test_read_without_live_is_the_dry_run(self):
        for argv in (("--read",), ("--read", "--dry-run"), ("--read", "--live", "--dry-run")):
            code, out, _ = self.run_cli(*argv)
            self.assertEqual(code, 0)
            self.assertIn("Dry run, catalog read, adapter openmetadata (http://127.0.0.1:8585, read only): nothing "
                          "will be called.", out)
            self.assertIn(".env: OPENMETADATA_JWT set (a JWT; expires 2027-01-18, in 30 days)", out)
            self.assertIn("GET 127.0.0.1:8585/api/v1/dashboard/datamodels", out)
            self.assertIn("Budget: at most 300 calls.", out)
            self.assertEqual(self.fake.requests, [])
            self.assertNotIn(FAKE_TOKEN, out)
        self.assertEqual(S.runs(self.project), [])

    def test_a_live_read_is_saved_with_the_catalogs_own_lines(self):
        code, out, err = self.run_cli("--read", "--live")
        self.assertEqual(code, 0, err)
        self.assertIn("Catalog read: OpenMetadata 2.1.2 (http://127.0.0.1:8585), catalog ", out)
        self.assertIn("Bot: a bot, not an admin; rights: view only. Token expires 2027-01-18", out)
        self.assertIn("Custom properties on Metric: 7 of the 7 the settings use are defined", out)
        self.assertIn("Calls: 10 (version 1, whoami 1, permissions 1, metricType 1, modelType 1, metrics 3, terms 1, "
                      "models 1)", out)
        self.assertIn("nothing was written to the catalog", out)
        saved = S.latest_for(self.project, "openmetadata")
        self.assertTrue(saved["complete"])
        self.assertEqual(saved["openmetadata"]["token_expires"], "2027-01-18")
        self.assertEqual(saved["responses_seen"]["metrics"]["answers"], 3)
        self.assertEqual(saved["catalog_key"], C.catalog_key_for("demo", "openmetadata", "http://localhost:8585"))
        text = self.saved_text() + out + err
        self.assertNotIn(FAKE_TOKEN, text)
        for value in PEOPLE_TEXT:
            self.assertNotIn(value, text)
        fixture_fp = S.record_of(F.FixtureCatalog(self.project.root / F.FIXTURE_DIR, C.config_for(self.project)).read(),
                                 "x", "x", {})["read"]["metrics"]
        self.assertEqual(len(saved["read"]["metrics"]), len(fixture_fp))

    def test_responses_seen_stays_out_of_the_content_fingerprint(self):
        self.run_cli("--read", "--live")
        self.run_cli("--read", "--live", fake=FakeOpenMetadata(headers={"Server": "made-up"}))
        first, second = (S.load(self.project, r) for r in sorted(S.runs(self.project)))
        self.assertEqual(first["content_fingerprint"], second["content_fingerprint"])
        self.assertNotEqual(first["responses_seen"], second["responses_seen"])
        self.assertIn("Changed since the last read", S.summary_lines(second)[-2] + "".join(S.summary_lines(second)))

    def test_a_stop_saves_nothing_and_never_prints_the_token(self):
        planted = make_token(NOW)                                  # a JWT-shaped string inside a 401's message
        body = {"code": 401, "message": f"Token {planted} and {FAKE_TOKEN} refused"}
        fake = FakeOpenMetadata({"version": ["error_401"]})
        fake.send = lambda r, f=fake: api.Response(401, {}, json.dumps(body).encode()) if not f.requests.append(r) else None
        for fake_one, words in ((FakeOpenMetadata({"version": ["refused"]}), "isn't answering"),
                                (fake, "refused the token (401)"),
                                (FakeOpenMetadata(whoami="whoami_admin"), "not a bot (or to an admin)")):
            code, out, err = self.run_cli("--read", "--live", fake=fake_one)
            self.assertEqual(code, 1)
            self.assertIn(words, err)
            self.assertIn("Nothing was saved.", err)
            for text in (out, err):
                self.assertNotIn(planted, text)
                self.assertNotIn(FAKE_TOKEN, text)
        self.assertEqual(S.runs(self.project), [])

    def test_an_incomplete_read_is_saved_and_exits_1(self):
        code, out, _ = self.run_cli("--read", "--live", fake=FakeOpenMetadata({"terms": ["error_403"]}))
        self.assertEqual(code, 1)
        self.assertIn("terms missing (permission denied (403)", out)
        self.assertFalse(S.latest_for(self.project, "openmetadata")["complete"])

    def test_the_pipeline_never_reads_a_real_catalog(self):
        code, out, _ = self.run_cli("--read", "--if-configured")
        self.assertEqual(code, 0)
        self.assertIn("real catalog reads run only by hand", out)
        code, out, _ = self.run_cli("--read", "--live", "--if-configured")
        self.assertEqual((code, self.fake.requests), (0, []))
        code, _, err = self.run_cli("--read", "--live", ci=True)
        self.assertEqual(code, 1)
        self.assertIn("never read in CI", err)
        self.assertEqual(self.fake.requests, [])

    def test_live_is_for_openmetadata_only(self):
        settings_edit.set_value(self.project.settings, "adapters.governance_catalog", "fixture")
        code, _, err = self.run_cli("--read", "--live")
        self.assertEqual(code, 1)
        self.assertIn("needs no --live", err)

    def test_the_checks_run_on_a_live_read_and_arent_compared_with_the_fixture(self):
        self.run_cli("--read", "--live")
        code, out, _ = self.run_cli("--checks", "--expect-fixture")
        self.assertEqual(code, 0)
        self.assertIn("Catalog checks: openmetadata, read ", out)
        self.assertIn("[FAIL] catalog.model_shell  contoso-finance: the catalog's record lists 2 metrics", out)
        self.assertIn("Not compared with fixtures/catalog/contoso/expected_checks.json", out)

    def test_compare_fixture_prints_shapes_only(self):
        code, _, err = self.run_cli("--compare-fixture")
        self.assertEqual(code, 1)
        self.assertIn("No saved OpenMetadata read to compare", err)
        self.run_cli("--read", "--live")
        code, out, err = self.run_cli("--compare-fixture")
        self.assertEqual(code, 0, err)
        self.assertIn("Structure check: catalog read ", out)
        self.assertIn("metrics (real: present): answers real 3, fixture 3", out)
        self.assertIn("data/extension/metricId", out)
        self.assertIn("Types differ on 0 paths.", out)
        paths = [line for line in out.splitlines() if line.strip().startswith("Paths:")]
        self.assertEqual(len(paths), 9)                     # the eight calls, then the recorded error answers
        self.assertTrue(all("0 real only, 0 fixture only" in line for line in paths[:8]), paths)
        self.assertIn("0 in both, 0 real only, 2 fixture only", paths[8])        # code and message
        for value in (*PEOPLE_TEXT, "MET-0101", "net_revenue", "Net revenue", "Approved", "2.1.2 expected", FAKE_TOKEN):
            self.assertNotIn(value, out.split("\n", 1)[1])

    def test_status_screen_shows_the_bot_and_the_token_expiry(self):
        from countersign_core.status import _catalog
        self.run_cli("--read", "--live")
        section = _catalog(self.project, NOW)
        joined = "\n".join(section.lines)
        self.assertIn("Bot: a bot, not an admin; rights: view only.", joined)
        self.assertIn("Token expires 2027-01-18", joined)
        self.assertNotIn(FAKE_TOKEN, joined)


class RealShapeTest(ScanProject):
    """What the owner's OpenMetadata 2.1.2 showed on 2026-12-21 (C8b commit 2)."""

    def setUp(self):
        super().setUp()
        settings_edit.set_value(self.project.settings, "adapters.governance_catalog", "openmetadata")
        self.block = load_setting(self.project, "catalog")

    run_cli = CommandTest.run_cli
    saved_text = CommandTest.saved_text

    def test_a_rule_is_never_read_whether_text_or_an_object(self):
        def answer(rule):
            return {"data": [{"resource": "metric", "permissions": [
                {"operation": "ViewAll", "access": "allow", "rule": rule, "policy": "EditAll", "role": "Admin"},
                {"operation": "EditAll", "access": "notAllow", "rule": rule}]}]}
        for rule in ("EditAll allow", {"name": "EditAll", "description": "allow", "operations": ["EditAll"],
                                       "access": "allow", "operation": "EditAll"}, None):
            self.assertEqual(OM.rights_of(answer(rule)), {"view_only": True, "beyond_view": {}})
        for name in ("permissions_200", "permissions_edit"):               # the recorded answers: rule objects, no paging
            body = RESPONSES[name]["body"]
            self.assertNotIn("paging", body)
            self.assertIsInstance(body["data"][0]["permissions"][0]["rule"], dict)

    def test_the_bot_check_never_looks_at_roles(self):
        body = RESPONSES["whoami_200"]["body"]
        self.assertNotIn("roles", body)
        roles = [{"id": "x", "type": "role", "name": "Admin", "displayName": "Admin"}]
        self.assertEqual(OM.bot_check({**body, "roles": roles}), {"is_bot": True, "is_admin": False})
        with self.assertRaises(OM.ReadStopped):
            OM.bot_check({**body, "isAdmin": True, "roles": []})

    def test_nothing_from_a_change_description_is_kept(self):
        planted = ("Plantedchange Person", "planted.change@contoso.example", "plantedchangename")
        text = json.dumps([{"type": "user", "displayName": planted[0], "email": planted[1]}])
        change = {"fieldsAdded": [{"name": planted[2], "newValue": text}],
                  "fieldsUpdated": [{"name": "owners", "oldValue": text, "newValue": text}],
                  "fieldsDeleted": [{"name": "owners", "oldValue": text}], "previousVersion": 0.1,
                  "madeUpSummary": {"owners": {"madeUpBy": planted[0]}}}
        lists = {part: copy.deepcopy(list_pages(part)) for part in ("metrics", "terms", "models")}
        for pages in lists.values():
            for page in pages:
                for item in page["data"]:
                    item["changeDescription"] = item["incrementalChangeDescription"] = change
        bodies = {"whoami": {**RESPONSES["whoami_200"]["body"], "changeDescription": change},
                  "metricType": {**RESPONSES["metricType_200"]["body"], "changeDescription": change}}
        code, out, err = self.run_cli("--read", "--live", fake=FakeOpenMetadata(lists=lists, bodies=bodies))
        self.assertEqual(code, 0, err)
        text = out + err + self.saved_text() + self.run_cli("--compare-fixture")[1]
        for value in planted:
            self.assertNotIn(value, text)
        self.assertIn("0 unknown fields left out", out)               # known, and dropped on purpose
        self.assertNotIn("changeDescription", json.dumps(S.latest_for(self.project, "openmetadata")["read"]))

    def test_tags_are_counted_by_source_and_never_named(self):
        pages = copy.deepcopy(list_pages("metrics"))
        pages[0]["data"][2]["tags"] = [{"tagFQN": "Planted.Tag", "source": "PlantedSource"}, {"source": "Classification"},
                                       "not a tag"]
        _, out, _ = self.run_cli("--read", "--live", fake=FakeOpenMetadata(lists={"metrics": pages}))
        self.assertIn("Metric tags: 4 on 3 metrics (Classification 2, Glossary 1, other 1)", out)
        saved = S.latest_for(self.project, "openmetadata")
        self.assertEqual(saved["metric_tags"], {"tags": 4, "metrics": 3,
                                                "by_source": {"Classification": 2, "Glossary": 1, "other": 1}})
        for word in ("Planted", "Reporting.Weekly"):
            self.assertNotIn(word, out + self.saved_text())
        self.assertEqual(C.tag_counts([{"tags": "x"}, {"tags": None}, {}]), {"tags": 0, "metrics": 0, "by_source": {}})

    def test_the_tag_line_is_left_out_when_the_read_doesnt_say(self):
        self.run_cli("--read", "--live")
        saved = S.latest_for(self.project, "openmetadata")
        self.assertTrue(any("Metric tags: 2 on 2 metrics (Classification 1, Glossary 1)" in x for x in S.summary_lines(saved)))
        saved.pop("metric_tags")                                       # a read saved before commit 2
        self.assertFalse(any("Metric tags" in x for x in S.summary_lines(saved)))
        block = {**self.block, **F.collibra_settings(ROOT)}
        config = C.config_from({**block, "fixture_shape": "collibra"}, "fixture", C.identity_patterns_for(self.project))
        self.assertIsNone(F.FixtureCatalog(ROOT / F.FIXTURE_DIR, config).read().metric_tags)

    def renamed(self, call: str, name: str, to: str | None) -> dict:
        """The type answer with one property under another name, or without it."""
        body = copy.deepcopy(RESPONSES[f"{call}_200"]["body"])
        body["customProperties"] = [{**p, "name": to if p["name"] == name else p["name"]}
                                    for p in body["customProperties"] if to or p["name"] != name]
        return {call: body}

    def without(self, part: str, name: str) -> dict:
        pages = copy.deepcopy(list_pages(part))
        for page in pages:
            for item in page["data"]:
                item["extension"].pop(name, None)
        return {part: pages}

    def test_a_property_in_another_case_is_said_so(self):
        _, out, _ = self.run_cli("--read", "--live", fake=FakeOpenMetadata(
            bodies={**self.renamed("metricType", "dataSource", "datasource"), **self.renamed("modelType", "modelKey", "modelkey")},
            lists={**self.without("metrics", "dataSource"), **self.without("models", "modelKey")}))
        self.assertIn('dataSource: not defined (a property "datasource" exists: names are case-sensitive)', out)
        self.assertIn('modelKey: not defined (a property "modelkey" exists: names are case-sensitive)', out)
        _, out, _ = self.run_cli("--checks")
        self.assertIn('data_source (the catalog has no dataSource custom property on metrics; a property "datasource" exists: '
                      "names are case-sensitive)", out)

    def test_only_a_near_match_is_ever_named(self):
        self.assertEqual(OM.other_case(["dataSource", "notes"], {"DATASOURCE", "datasource", "secretThing", "notes"}),
                         {"dataSource": ["DATASOURCE", "datasource"]})
        body = self.renamed("metricType", "dataSource", "secretThing")
        _, out, _ = self.run_cli("--read", "--live", fake=FakeOpenMetadata(bodies=body))
        self.assertIn("missing: dataSource", out)
        self.assertNotIn("not defined (", out)
        self.assertNotIn("secretThing", out + self.saved_text())

    def test_a_missing_coverage_property_is_not_checked_never_nothing_to_check(self):
        for part, call, name, label in (("metrics", "metricType", "models", "metrics"),
                                        ("models", "modelType", "modelKey", "model records")):
            for to in (None, name.upper()):
                self.run_cli("--read", "--live", fake=FakeOpenMetadata(bodies=self.renamed(call, name, to),
                                                                      lists=self.without(part, name)))
                saved = S.latest_for(self.project, "openmetadata")
                gap = OM.coverage_gap(saved, self.block)
                self.assertTrue(gap.startswith(f"the catalog has no {name} custom property on {label}"), gap)
                self.assertEqual("names are case-sensitive" in gap, to is not None)
                self.check_coverage(saved, gap)

    def test_types_that_cant_be_read_and_no_coverage_is_not_checked(self):
        self.run_cli("--read", "--live", fake=FakeOpenMetadata({"metricType": ["error_403"]}, lists=self.without("metrics", "models")))
        saved = S.latest_for(self.project, "openmetadata")
        gap = OM.coverage_gap(saved, self.block)
        self.assertIn("couldn't be worked out", gap)
        self.check_coverage(saved, gap)
        self.run_cli("--read", "--live", fake=FakeOpenMetadata({"metricType": ["error_403"]}))   # covered, so it is there
        self.assertIsNone(OM.coverage_gap(S.latest_for(self.project, "openmetadata"), self.block))

    def check_coverage(self, saved: dict, gap: str) -> None:
        finance = next(m for m in saved["read"]["models"] if m["name"] == "Contoso Finance")
        shell = R._model_shell(finance, "k", "model k", self.block, saved, self.block["checks"])
        self.assertEqual((shell.status, shell.reasons), (rules.NOT_CHECKED, [f"no metric table, and {gap}"]))
        _, out, _ = self.run_cli("--checks")
        sales = out.split("Model contoso-sales", 1)[1].split("Model ", 1)[0]
        for rule_id in (R.UNLINKED, R.UNKNOWN, R.TWO):
            self.assertIn(f"[NOT CHECKED] {rule_id}  contoso-sales: {gap}", sales)
        others = [line for line in sales.splitlines() if R.LINK_ENDING not in line]       # no metric is signed, so no ending
        self.assertNotIn("nothing to check", "\n".join(others))

    def test_a_defined_property_nobody_filled_in_is_still_nothing_to_check(self):
        self.run_cli("--read", "--live", fake=FakeOpenMetadata(lists=self.without("metrics", "models")))
        saved = S.latest_for(self.project, "openmetadata")
        self.assertIsNone(OM.coverage_gap(saved, self.block))
        self.assertIsNone(OM.coverage_gap({"counts": {}}, self.block))        # the made-up catalog: no properties record
        for saved in (None, {}, {"openmetadata": None}, {"openmetadata": "x"}, {"openmetadata": {"properties": None}}):
            self.assertIsNone(OM.coverage_gap(saved, self.block))              # no openmetadata part: never a crash
            self.assertEqual(OM.case_words(saved, "metric", "dataSource"), "")
        broken = {"openmetadata": {"properties": {"metric": None, "model": "x"}}}  # a live read whose types weren't read
        self.assertIn("couldn't be worked out", OM.coverage_gap(broken, self.block))
        self.assertEqual(OM.case_words(broken, "metric", "dataSource"), "")

    def test_a_column_with_an_empty_list_of_children_is_not_a_table(self):
        w = C._Withheld(C.identity_patterns_for(self.project))
        leaf = {"name": "Amount", "dataType": "DECIMAL", "children": []}
        self.assertIsNone(C._om_tables([leaf], w))
        self.assertEqual(C._om_tables([leaf, {"name": "Ledger", "displayName": "The ledger", "children": [leaf]}], w),
                         {"The ledger": ["Amount"]})


class ModelShellTest(ScanProject):
    """The catalog-only R-061 line (catalog.model_shell), on records with no model on disk."""

    def record(self, tables=None, metrics=("m1",), flag=None, withheld=None) -> dict:
        return {"model_key": "contoso-finance", "name": "Contoso Finance", "tables": tables, "metrics": list(metrics),
                "metric_table": flag, "withheld": withheld or {}}

    def shell(self, record: dict, **block_changes) -> R.Finding:
        block = {**load_setting(self.project, "catalog"), **block_changes}
        saved = {"parts": {"metrics": {"state": "present"}}}
        switches = {**block["checks"], **block_changes.get("switches", {})}
        return R._model_shell(record, "contoso-finance", "model contoso-finance", block, saved, switches)

    def test_the_four_cases(self):
        f = self.shell(self.record({"Metrics": ["METRIC_ID", "Name"], "Ledger": ["Amount"]}))
        self.assertEqual((f.status, f.notes), (rules.PASSED, ["from the catalog's record: table Metrics, column METRIC_ID"]))
        f = self.shell(self.record({"Ledger": ["Amount"]}))
        self.assertEqual(f.status, rules.FAILED)
        self.assertIn("lists 1 metric but no table with a METRIC_ID column", f.reasons[0])
        f = self.shell(self.record({"Ledger": ["Amount"]}, metrics=()))
        self.assertEqual((f.status, f.notes), (R.NOTHING, [R.NO_METRICS_NOTE]))
        self.assertEqual(f.notes, ["no metric table and no metrics linked: needs one only if the model has business metrics"])
        f = self.shell(self.record(None))
        self.assertEqual((f.status, f.reasons), (rules.NOT_CHECKED, ["the catalog's record lists none of the model's tables"]))

    def test_the_switch_the_column_the_name_and_the_metrics_part(self):
        tables = {"Lookup": ["metric_id"]}
        self.assertEqual(self.shell(self.record(tables), switches={"metric_table": False}).status, rules.NOT_CHECKED)
        self.assertEqual(self.shell(self.record(tables), metric_table={"name": None, "id_column": None}).reasons,
                         ["catalog.metric_table.id_column isn't set"])
        self.assertEqual(self.shell(self.record(tables)).status, rules.PASSED)              # the column, any case
        f = self.shell(self.record(tables), metric_table={"name": "Metrics", "id_column": "METRIC_ID"})
        self.assertIn("no table named Metrics with a METRIC_ID column", f.reasons[0])
        block = load_setting(self.project, "catalog")
        f = R._model_shell(self.record({"Ledger": ["Amount"]}), "k", "model k", block, {"parts": {}}, block["checks"])
        self.assertEqual(f.status, rules.NOT_CHECKED)
        self.assertIn("part metrics is missing", f.reasons[0])
        f = self.shell(self.record({"Ledger": ["Amount"]}, withheld={"tables": "a person is inside it (email)"}))
        self.assertEqual(f.status, rules.NOT_CHECKED)

    def test_from_a_property(self):
        source = {"from": "property", "property": "extension.hasMetricTable"}
        self.assertEqual(self.shell(self.record(flag=True), model_metric_table=source).status, rules.PASSED)
        self.assertEqual(self.shell(self.record(flag=False), model_metric_table=source).status, rules.FAILED)
        self.assertEqual(self.shell(self.record(flag=False, metrics=()), model_metric_table=source).status, R.NOTHING)
        f = self.shell(self.record(flag=None), model_metric_table=source)
        self.assertEqual(f.reasons, ["the catalog's record has no true or false extension.hasMetricTable"])

    def test_the_parser_reads_tables_and_a_property(self):
        block = load_setting(self.project, "catalog")
        page = json.loads(json.dumps(list_pages("models")[0]))
        finance = page["data"][1]
        finance["columns"].append({"name": "Loose column", "dataType": "STRING"})
        finance["columns"].append({"name": "Owner jordan@contoso.example", "children": [{"name": "x"}]})
        finance["extension"]["hasMetricTable"] = ["true"]
        block["model_metric_table"] = {"from": "property", "property": "extension.hasMetricTable"}
        config = C.config_from(block, "fixture", C.identity_patterns_for(self.project))
        read = C.parse_openmetadata({"metrics": list_pages("metrics"), "terms": list_pages("terms"), "models": [page]},
                                    config, "k")
        record = next(r for r in read.models if r.model_key == "contoso-finance")
        self.assertEqual(record.tables, {"Ledger": ["Account", "Amount", "Posting Date"]})
        self.assertIn("tables", record.withheld)
        self.assertIs(record.metric_table, True)
        self.assertNotIn("jordan@", json.dumps(read.as_dict()))

    def test_a_status_from_a_property(self):
        block = load_setting(self.project, "catalog")
        block["status"] = {"from": "property", "property": "extension.governanceStatus"}
        pages = json.loads(json.dumps(list_pages("metrics")))
        for item in pages[0]["data"]:
            item["extension"]["governanceStatus"] = ["In Review"]
        config = C.config_from(block, "fixture", C.identity_patterns_for(self.project))
        read = C.parse_openmetadata({"metrics": pages, "terms": list_pages("terms"), "models": list_pages("models")},
                                    config, "k")
        self.assertEqual([m.status for m in read.metrics[:4]], ["In Review"] * 4)
        self.assertEqual([m.status for m in read.metrics[4:]], [None] * 8)


class SettingsTest(ScanProject):

    def problems(self) -> list[str]:
        with self.assertRaises(SettingsError) as raised:
            load_settings(self.project)
        return raised.exception.problems

    def set(self, key, value):
        settings_edit.set_value(self.project.settings, key, value)

    def test_the_demo_blocks(self):
        s = load_settings(self.project)
        self.assertEqual(s.get("catalog.openmetadata"),
                         {"base_url": "http://127.0.0.1:8585", "version": "2.1.2", "max_pages": 50, "max_calls": 300})
        self.assertEqual(s.get("catalog.status"), {"from": "native", "property": None})
        self.assertEqual(s.get("catalog.model_metric_table"), {"from": "columns", "property": None})

    def test_only_this_machines_openmetadata_may_be_named(self):
        for url, words in (("https://127.0.0.1:8585", "must start with http://"),
                           ("http://catalog.contoso.example:8585", "must name localhost or 127.0.0.1"),
                           ("http://localhost:8080", "must give port 8585"),
                           ("http://localhost", "must give port 8585"),
                           ("http://localhost:8585/api", "must end after the port"),
                           ("http://me:pw@localhost:8585", "must name localhost or 127.0.0.1")):
            self.set("catalog.openmetadata.base_url", url)
            self.assertIn(f"catalog.openmetadata.base_url: {words}", " | ".join(self.problems()))
        self.set("catalog.openmetadata.base_url", "http://localhost:8585")
        load_settings(self.project)

    def test_the_other_new_settings(self):
        self.set("catalog.openmetadata.version", 2.1)
        self.set("catalog.openmetadata.max_pages", 0)
        self.set("catalog.status.from", "property")
        self.set("catalog.model_metric_table.from", "lineage")
        problems = self.problems()
        self.assertTrue(any(p.startswith('catalog.openmetadata.version: must be a release number in quotes, such as '
                                         '"2.1.2"') for p in problems))
        self.assertTrue(any(p.startswith("catalog.openmetadata.max_pages: must be a whole number from 1 to 500") for p in problems))
        self.assertIn("catalog.status.property: must name the property when catalog.status.from is property", problems)
        self.assertTrue(any(p.startswith("catalog.model_metric_table.from: must be one of columns, property") for p in problems))

    def test_the_template_has_the_blocks(self):
        import yaml
        block = yaml.safe_load((ROOT / "governance" / "templates" / "organization.yml").read_text(encoding="utf-8"))["catalog"]
        self.assertEqual(block["openmetadata"]["base_url"], "http://127.0.0.1:8585")
        self.assertEqual((block["status"]["from"], block["model_metric_table"]["from"]), ("native", "columns"))


class ShapeTest(unittest.TestCase):

    def test_the_vocabulary_holds_plain_field_names_only(self):
        vocabulary = OM.load_vocabulary()
        self.assertIn("metricId", vocabulary.fields)
        self.assertEqual(vocabulary.header("content-type"), "Content-Type")
        fixture_text = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "fixtures" / "catalog" / "contoso").rglob("*.json"))
        values = set(re.findall(r'": "([^"]+)"', fixture_text))
        self.assertFalse(vocabulary.fields & {v for v in values if " " in v or "@" in v})

    def test_responses_seen_keeps_no_value(self):
        seen = OM.ResponsesSeen(OM.load_vocabulary())
        body = {"data": [{"name": "planted-name-xyz", "extension": {"secretProperty": "planted-value-xyz"},
                          "owners": [{"type": "user", "name": "Jordan Sample"}]}], "paging": {"after": "planted-after"}}
        seen.add("metrics", 200, {"Content-Type": "application/json", "X-Planted-Header": "v"}, json.dumps(body).encode())
        seen.add("metrics", 403, {}, json.dumps({"code": 403, "message": "planted-message"}).encode())
        seen.add("version", 200, {}, b"not json")
        text = json.dumps(seen.record())
        for planted in ("planted-name-xyz", "planted-value-xyz", "secretProperty", "Jordan Sample", "planted-after",
                        "planted-message", "X-Planted-Header"):
            self.assertNotIn(planted, text)
        record = seen.record()
        self.assertEqual(record["metrics"]["statuses"], [200, 403])
        self.assertEqual(record["metrics"]["body"]["data/extension/(unlisted key)"]["unlisted"], 1)
        self.assertIn("(unlisted header)", record["metrics"]["headers"])
        self.assertIn(scan_shape.NOT_JSON, record["version"]["body"])


if __name__ == "__main__":
    unittest.main()
