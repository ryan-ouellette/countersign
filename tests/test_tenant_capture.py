"""The tenant capture (Connectors step C4b, commit 1): the client's new calls and their allow-list, two tokens, paging,
limits and retries per host, a failed call as a missing part, what is restricted and never saved, the store, and
scan_service.py --tenant. All through the made-up tenant and the fake transport, with the network blocked and a
simulated clock. No test here reaches Microsoft, and none reads a real .env."""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import unittest
from unittest import mock

from tests import support  # noqa: F401  (puts scripts/ on the path)
from tests.fake_powerbi import (FAKE_ENV, FAKE_FABRIC_TOKEN, FAKE_SECRET, FAKE_TOKEN, FakeTransport, connect,
                                network_blocked)
from tests.support import ScanProject

import powerbi_admin_api as api
from countersign_core import scan_shape, scan_store, settings_edit
from countersign_core import service_scan as scan
from countersign_core import tenant_capture as tc
from countersign_core.project import ROOT_VARIABLE
from countersign_core.settings import value_problems

ALL = {p: True for p in tc.PARTS}
PATTERNS = scan.identity_patterns({"home_share": r"(?i)\\\\files\.contoso\.example\\home\\[^\\\s]+"})
FABRIC = "https://api.fabric.microsoft.com"
PBI = "https://api.powerbi.com/v1.0/myorg/admin"
APP = "00000000-0000-4000-8000-000000001201"


def fixture_capture(**kwargs) -> dict:
    source = tc.FixtureTenant(support.ROOT / tc.FIXTURE_TENANT_DIR)
    options = {"max_pages": 50, "max_app_user_calls": 100, "patterns": PATTERNS, **kwargs}
    return tc.run_capture(source, options.pop("requested", ALL), **options)


class AllowList(unittest.TestCase):
    """Every new call is a GET in exactly one form; anything else is refused before the transport."""

    def allowed(self, name: str, url: str, continuation: str | None = None) -> None:
        method = api.ALLOWED_CALLS[name].method
        api.check_request(name, method, url, None, continuation=continuation)

    def refused(self, name: str, method: str, url: str, body: bytes | None = None, continuation: str | None = None):
        with self.assertRaises(api.NotAllowedCall):
            api.check_request(name, method, url, body, continuation=continuation)

    def test_each_new_call_is_allowed_in_its_exact_form(self):
        cases = {
            "tenantSettings": FABRIC + "/v1/admin/tenantsettings",
            "connections": FABRIC + "/v1/connections",
            "gateways": FABRIC + "/v1/gateways",
            "capacities": PBI + "/capacities",
            "pipelines": PBI + "/pipelines?$expand=users,stages&$top=1000&$skip=1000",
            "apps": PBI + "/apps?$top=1000",
            "appUsers": PBI + f"/apps/{APP}/users",
        }
        for name, url in cases.items():
            with self.subTest(name=name):
                self.allowed(name, url)

    def test_a_continuation_is_allowed_only_when_the_previous_page_gave_it(self):
        url = FABRIC + "/v1/connections?continuationToken=abc123%3D%3D"
        self.allowed("connections", url, continuation="abc123==")
        self.refused("connections", "GET", url)                                 # no previous page
        self.refused("connections", "GET", url, continuation="another==")       # not the one it gave
        self.refused("connections", "GET", FABRIC + "/v1/connections?continuationToken=" + "a" * 4097,
                     continuation="a" * 4097)
        self.refused("connections", "GET", FABRIC + "/v1/connections?continuationToken=a%20b", continuation="a b")

    def test_everything_else_is_refused(self):
        cases = {
            "a write on the Fabric host": ("tenantSettings", "POST", FABRIC + "/v1/admin/tenantsettings", b"{}"),
            "an update path": ("tenantSettings", "GET", FABRIC + "/v1/admin/tenantsettings/PublishToWeb/update", None),
            "another Fabric path": ("connections", "GET", FABRIC + "/v1/workspaces", None),
            "a Power BI path on the Fabric host": ("capacities", "GET", "https://api.fabric.microsoft.com/v1.0/myorg/admin/capacities", None),
            "apps without $top": ("apps", "GET", PBI + "/apps", None),
            "$top 0": ("apps", "GET", PBI + "/apps?$top=0", None),
            "$top 5001": ("pipelines", "GET", PBI + "/pipelines?$expand=users,stages&$top=5001", None),
            "another $expand": ("pipelines", "GET", PBI + "/pipelines?$expand=users,stages,artifacts&$top=10", None),
            "pipelines without $expand": ("pipelines", "GET", PBI + "/pipelines?$top=10", None),
            "$top not a number": ("apps", "GET", PBI + "/apps?$top=ten", None),
            "a $filter": ("pipelines", "GET", PBI + "/pipelines?$expand=users,stages&$top=10&$filter=x", None),
            "a query on capacities": ("capacities", "GET", PBI + "/capacities?$expand=tenantKey", None),
            "a repeated key": ("apps", "GET", PBI + "/apps?$top=1&$top=2", None),
            "an app ID that isn't a GUID": ("appUsers", "GET", PBI + "/apps/../groups/users", None),
            "a body on a GET": ("gateways", "GET", FABRIC + "/v1/gateways", b"{}"),
            "Microsoft Graph": ("connections", "GET", "https://graph.microsoft.example/v1.0/groups", None),
            "http": ("gateways", "GET", "http://api.fabric.microsoft.com/v1/gateways", None),
            "a call not on the list": ("groups", "GET", FABRIC + "/v1/groups", None),
        }
        for label, (name, method, url, body) in cases.items():
            with self.subTest(label=label):
                self.refused(name, method, url, body)

    def test_the_sign_in_form_may_ask_for_power_bi_or_fabric_only(self):
        url = "https://login.microsoftonline.com/11111111-2222-4333-8444-555555555555/oauth2/v2.0/token"
        for scope in (api.POWERBI_SCOPE, api.FABRIC_SCOPE):
            form = f"client_id=a&client_secret=b&grant_type=client_credentials&scope={scope}".encode()
            api.check_request("token", "POST", url, form)
        form = b"client_id=a&client_secret=b&grant_type=client_credentials&scope=https://graph.example/.default"
        self.refused("token", "POST", url, form)

    def test_the_reviewed_allow_list(self):
        api.self_check()
        self.assertEqual(sorted(c.method for c in api.ALLOWED_CALLS.values()), api.REVIEWED_METHODS)
        self.assertEqual(set(api.ALLOWED_HOSTS), {"login.microsoftonline.com", "api.powerbi.com",
                                                  "api.fabric.microsoft.com"})
        for name in api.FABRIC_CALLS:
            self.assertEqual((api.ALLOWED_CALLS[name].method, api.ALLOWED_CALLS[name].scope), ("GET", "fabric"))

    def test_the_self_check_refuses_any_change(self):
        import dataclasses
        original = api.ALLOWED_CALLS
        changes = {
            "a Fabric POST": {"tenantSettings": dataclasses.replace(original["tenantSettings"], method="POST")},
            "a token to another host": {"capacities": dataclasses.replace(original["capacities"], scope="fabric")},
            "a continuation on capacities": {"capacities": dataclasses.replace(
                original["capacities"], params=(("continuationToken", api.CONTINUATION),))},
            "a call with no token": {"apps": dataclasses.replace(original["apps"], scope=None)},
            "a new call": {"groups": api.Call("GET", api.FABRIC_HOST, "/v1/groups", scope="fabric")},
        }
        for label, change in changes.items():
            with self.subTest(label=label), mock.patch.object(api, "ALLOWED_CALLS", {**original, **change}), \
                    self.assertRaises(scan.ScanStopped):
                api.self_check()


class Blocked(unittest.TestCase):
    """The real client over the fake transport, the network blocked, offline mode on, a simulated clock."""

    def setUp(self):
        stack = contextlib.ExitStack()
        stack.enter_context(network_blocked())
        stack.enter_context(mock.patch.dict(os.environ, {"COUNTERSIGN_OFFLINE": "1"}))
        self.addCleanup(stack.close)
        self.clock = scan.SimulatedClock()
        self.notes: list[str] = []

    def capture(self, fake: FakeTransport, requested=None, **kwargs) -> dict:
        self.client = connect(fake, clock=self.clock, notes=self.notes)
        options = {"max_pages": 50, "max_app_user_calls": 100, "patterns": PATTERNS, **kwargs}
        return tc.run_capture(self.client, requested or ALL, notify=self.notes.append, **options)


class Client(Blocked):

    def test_each_call_carries_only_its_own_hosts_token(self):
        fake = FakeTransport()
        saved = self.capture(fake)
        self.assertTrue(saved["complete"], saved["parts"])
        for request in fake.requests:
            host = request.url.split("/")[2]
            auth = request.headers.get("Authorization")
            if host == "login.microsoftonline.com":
                self.assertIsNone(auth)
            elif host == api.FABRIC_HOST:
                self.assertEqual(auth, "Bearer " + FAKE_FABRIC_TOKEN)
            else:
                self.assertEqual((host, auth), ("api.powerbi.com", "Bearer " + FAKE_TOKEN))
        self.assertEqual(saved["sign_ins"], {"fabric": 1, "powerbi": 1})
        self.assertEqual(fake.names().count("token"), 2)

    def test_a_full_capture_reads_every_part(self):
        saved = self.capture(FakeTransport())
        self.assertEqual({p: i["state"] for p, i in saved["parts"].items()}, {p: tc.PRESENT for p in tc.PARTS})
        self.assertEqual(saved["counts"], fixture_capture()["counts"])
        self.assertEqual(saved["parts"]["connections"]["pages"], 2)
        self.assertEqual(set(saved["responses_seen"]), set(scan_shape.TENANT_CALLS))

    def test_the_power_bi_sign_in_refused_stops_everything(self):
        fake = FakeTransport(script={"token": ["token_error_invalid_secret"]})
        with self.assertRaises(api.SignInFailed):
            self.capture(fake)
        self.assertEqual(fake.names(), ["token"])

    def test_a_refused_fabric_sign_in_marks_only_the_fabric_parts_missing(self):
        fake = FakeTransport(script={"token:fabric": ["token_error_fabric_scope"]})
        saved = self.capture(fake)
        for part in tc.FABRIC_PARTS:
            self.assertEqual(saved["parts"][part]["state"], tc.MISSING)
            self.assertIn("Fabric sign-in was refused", saved["parts"][part]["reason"])
            self.assertIn("AADSTS500011", saved["parts"][part]["reason"])
        for part in ("capacities", "pipelines", "apps", "app_users"):
            self.assertEqual(saved["parts"][part]["state"], tc.PRESENT)
        self.assertFalse(saved["complete"])
        self.assertEqual(fake.names().count("token"), 2)          # Fabric asked once, never again this run
        self.assertNotIn("tenant_settings", saved["data"])

    def test_403_on_tenant_settings_is_a_missing_part_with_the_likely_causes(self):
        fake = FakeTransport(script={"tenantSettings": ["fabricError_403"]})
        saved = self.capture(fake)
        reason = saved["parts"]["tenant_settings"]["reason"]
        self.assertIn("403 on tenantSettings, error code InsufficientPrivileges", reason)
        self.assertIn("Service principals can call Fabric public APIs", reason)
        self.assertNotIn("tenant_settings", saved["data"])
        self.assertEqual(saved["parts"]["connections"]["state"], tc.PRESENT)
        self.assertFalse(saved["complete"])

    def test_403_on_a_power_bi_call_points_at_the_read_only_admin_setting(self):
        saved = self.capture(FakeTransport(script={"capacities": ["error_403"]}))
        self.assertIn("read-only admin APIs", saved["parts"]["capacities"]["reason"])
        self.assertEqual(saved["parts"]["pipelines"]["state"], tc.PRESENT)

    def test_fabric_429_with_retry_after_waits_as_asked(self):
        saved = self.capture(FakeTransport(script={"connections": ["fabricError_429_retry_after"]}))
        self.assertEqual(saved["parts"]["connections"]["state"], tc.PRESENT)
        self.assertIn(23, self.clock.waits)
        self.assertTrue(any("Fabric asked us to slow down (429 on connections)" in n for n in self.notes))

    def test_fabric_429_capacity_limit_backs_off(self):
        saved = self.capture(FakeTransport(script={"gateways": ["fabricError_429_capacity"]}))
        self.assertEqual(saved["parts"]["gateways"]["state"], tc.PRESENT)
        self.assertIn(api.THROTTLE_BACKOFF[0], self.clock.waits)

    def test_throttled_five_times_is_a_missing_part(self):
        saved = self.capture(FakeTransport(script={"tenantSettings": ["fabricError_429_retry_after"] * 5}))
        self.assertEqual(saved["parts"]["tenant_settings"]["state"], tc.MISSING)
        self.assertIn("throttled (429) 5 times", saved["parts"]["tenant_settings"]["reason"])

    def test_server_errors_then_a_missing_part(self):
        saved = self.capture(FakeTransport(script={"apps": ["fabricError_503"] * 4}))
        self.assertEqual(saved["parts"]["apps"]["state"], tc.MISSING)
        self.assertEqual(saved["parts"]["app_users"], {"state": tc.MISSING,
                                                       "reason": "needs the apps part, which is missing"})

    def test_an_answer_that_isnt_a_list_is_a_missing_part(self):
        saved = self.capture(FakeTransport(tenant_override={"capacities": [{"value": "not a list"}]}))
        self.assertEqual(saved["parts"]["capacities"]["state"], tc.MISSING)
        self.assertIn("isn't a list of items", saved["parts"]["capacities"]["reason"])

    def test_paging_stops_at_the_page_limit(self):
        fake = FakeTransport(endless=("connections",))
        saved = self.capture(fake, max_pages=3)
        self.assertEqual(saved["parts"]["connections"], {"state": tc.PARTIAL, "pages": 3,
                                                         "reason": "stopped after 3 pages (tenant_capture.max_pages)"})
        self.assertEqual(fake.names().count("connections"), 3)
        self.assertFalse(saved["complete"])

    def test_pipelines_and_apps_page_by_top_and_skip(self):
        many = [{"value": [{"id": f"00000000-0000-4000-8000-{n:012d}", "displayName": f"P{n}", "users": [],
                            "stages": []} for n in range(2500)]}]
        fake = FakeTransport(tenant_override={"pipelines": many})
        saved = self.capture(fake)
        self.assertEqual(saved["counts"]["pipelines"], 2500)
        queries = [r.url.split("?")[1] for r in fake.requests if fake.identify(r) == "pipelines"]
        self.assertEqual(len(queries), 3)
        self.assertNotIn("$skip", queries[0])
        self.assertIn("$skip=2000", queries[2])

    def test_a_full_last_page_asks_once_more(self):
        apps = [{"value": [{"id": f"00000000-0000-4000-8000-{n:012d}", "name": f"A{n}"} for n in range(1000)]}]
        fake = FakeTransport(tenant_override={"apps": apps})
        saved = self.capture(fake, requested={**ALL, "app_users": False})
        self.assertEqual(fake.names().count("apps"), 2)
        self.assertEqual(saved["counts"]["apps"], 1000)

    def test_app_users_one_app_failing_is_partial(self):
        apps = copy.deepcopy(FakeTransport().tenant["apps"])
        apps[0]["value"].append({"id": "00000000-0000-4000-8000-000000001299", "name": "Unknown App"})
        saved = self.capture(FakeTransport(tenant_override={"apps": apps}))
        self.assertEqual(saved["parts"]["app_users"]["state"], tc.PARTIAL)
        self.assertEqual(saved["parts"]["app_users"]["reason"], "users read for 2 of 3 apps (1 failed)")

    def test_the_app_user_call_limit(self):
        saved = self.capture(FakeTransport(), max_app_user_calls=1)
        self.assertEqual(saved["parts"]["app_users"]["reason"],
                         "users read for 1 of 2 apps (limit of 1 calls (tenant_capture.max_app_user_calls))")
        self.assertEqual(saved["parts"]["app_users"]["state"], tc.PARTIAL)

    def test_continuation_tokens_and_tokens_are_never_kept(self):
        saved = self.capture(FakeTransport())
        for word in ("fake-page-", FAKE_TOKEN, FAKE_FABRIC_TOKEN, FAKE_SECRET):
            self.assertNotIn(word, json.dumps(saved), word)
        for word in ("credentialDetails", "publicKey", "continuationToken", "continuationUri", "modulus"):
            self.assertNotIn(word, json.dumps(saved["data"]), word)        # shapes may name them; data never
        self.assertEqual(saved["removed"], {"credentialDetails": 4, "publicKey": 2})
        self.assertEqual(self.client._continuation, {})


class Budget(unittest.TestCase):

    def test_fabric_budgets_are_per_minute_and_shared(self):
        clock = scan.SimulatedClock()
        budget = api.CallBudget(clock, {"tenantSettings": [-10.0] * api.BUDGET["tenantSettings"]})
        self.assertGreater(budget.wait_for("tenantSettings"), 0)
        self.assertLessEqual(budget.wait_for("tenantSettings"), 60)
        clock.sleep(60)
        self.assertEqual(budget.wait_for("tenantSettings"), 0)
        shared = api.CallBudget(clock, {api.FABRIC_PLATFORM: [clock.now() - 1] * api.BUDGET[api.FABRIC_PLATFORM]})
        self.assertGreater(shared.wait_for("gateways"), 0)           # Fabric's shared quota is used up
        self.assertEqual(shared.wait_for("capacities"), 0)           # a Power BI call isn't on it

    def test_every_budget_is_under_microsofts_cap(self):
        for name, (cap, window) in api.TENANT_CAPS.items():
            self.assertLess(api.BUDGET[name], cap)
            self.assertEqual(api.CallBudget.window(name), window)
        self.assertEqual(api.TENANT_CAPS["tenantSettings"], (25, 60))
        self.assertEqual(api.TENANT_CAPS["capacities"], (200, 3600))

    def test_saved_fabric_calls_count_against_fabrics_quota_too(self):
        import datetime as dt
        now = dt.datetime(2026, 12, 18, 20, 0, tzinfo=dt.timezone.utc)
        saved = [{"adapter": "powerbi_admin_api", "calls": {"at": {"connections": ["2026-12-18T19:59:30Z"],
                                                                   "apps": ["2026-12-18T19:30:00Z"]}}}]
        prior = api.prior_calls_from(saved, now, 1000.0)
        self.assertEqual(prior, {"connections": [970.0], api.FABRIC_PLATFORM: [970.0], "apps": [-800.0]})


class Classification(unittest.TestCase):

    def setUp(self):
        self.saved = fixture_capture()
        self.pieces = tc.pieces(self.saved["data"], "confidential", PATTERNS)

    def level_of(self, text: str) -> set[str]:
        return {level for _, t, level, _ in self.pieces if t == text}

    def test_people_and_groups_are_restricted_where_they_sit(self):
        for text in ("Finance Team", "00000000-0000-4000-8000-000000000301", "capacity.admin1@contoso.example",
                     "sales.lead@contoso.example", "00000000-0000-4000-8000-000000000306", "Riley Example",
                     "riley@contoso.example", "partner_fabrikam.example#EXT#@contoso.example"):
            with self.subTest(text=text):
                self.assertEqual(self.level_of(text), {scan.RESTRICTED})

    def test_setting_values_are_restricted_unless_boolean_or_integer(self):
        for text in ("https://wiki.contoso.example/certification", "Ask the data team: data-help@contoso.example",
                     "data-help@contoso.example", "https://help.contoso.example/powerbi", "#004578"):
            with self.subTest(text=text):
                self.assertEqual(self.level_of(text), {scan.RESTRICTED})
        self.assertEqual(self.level_of("150000"), {"confidential"})
        self.assertEqual(self.level_of("false"), {"confidential"})

    def test_app_users_show_only_their_type_and_access(self):
        user_pieces = [(p, level) for p, _, level, _ in self.pieces if p.startswith("app_users/")]
        for path, level in user_pieces:
            with self.subTest(path=path):
                shown = path.split("/")[-1] in tc.APP_USER_SHOWN
                self.assertEqual(level, "confidential" if shown else scan.RESTRICTED)

    def test_a_person_inside_a_connection_path_restricts_the_whole_value(self):
        found = [(p, names) for p, t, level, names in self.pieces if "jordan_contoso_example" in t]
        self.assertEqual(found, [("connections/connectionDetails/path", ("onedrive_personal",))])
        self.assertEqual(self.saved["counts"]["people_in_text"], 1)

    def test_an_organizations_pattern_and_an_unknown_part(self):
        data = {"connections": [{"displayName": "Home files", "connectionDetails": {
            "type": "File", "path": "\\\\files.contoso.example\\home\\planted.user"}}],
            "somethingNew": [{"name": "Anything"}]}
        levels = {t: level for _, t, level, _ in tc.pieces(data, "confidential", PATTERNS)}
        self.assertEqual(levels["\\\\files.contoso.example\\home\\planted.user"], scan.RESTRICTED)
        self.assertEqual(levels["Anything"], scan.RESTRICTED)
        self.assertEqual(levels["Home files"], "confidential")

    def test_capacity_and_app_user_lists_are_restricted_whole(self):
        """Seen on the trial tenant (2026-12-13), undocumented and empty there: whatever they hold is restricted."""
        data = {"capacities": [{"displayName": "Cap", "users": ["someone@contoso.example", {"name": "Planted"}]}],
                "apps": [{"name": "App", "users": [{"displayName": "Planted Person", "userType": "Member"}]}]}
        levels = {(p, t): level for p, t, level, _ in tc.pieces(data, "confidential", PATTERNS)}
        for key in (("capacities/users", "someone@contoso.example"), ("capacities/users/name", "Planted"),
                    ("apps/users/displayName", "Planted Person"), ("apps/users/userType", "Member")):
            with self.subTest(key=key):
                self.assertEqual(levels[key], scan.RESTRICTED)
        self.assertEqual(levels[("capacities/displayName", "Cap")], "confidential")

    def test_counts_are_worked_out_by_code(self):
        self.assertEqual(self.saved["counts"], {
            "tenant_settings": 9, "connections": 4, "gateways": 2, "capacities": 2, "pipelines": 2, "apps": 2,
            "app_users": 4, "apps_with_users_read": 2, "people": 7, "groups": 7, "people_in_text": 1})

    def test_never_saved_fields_are_gone(self):
        text = json.dumps(self.saved["data"])
        for word in ("credentialDetails", "PlantedCredential", "publicKey", "modulus", "continuationToken",
                     "@odata.context", "$metadata"):           # only value's items are kept from an answer
            self.assertNotIn(word, text)
        self.assertEqual(self.saved["removed"], {"credentialDetails": 4, "publicKey": 2})

    def test_the_same_capture_twice_has_the_same_fingerprint(self):
        self.assertEqual(tc.content_fingerprint(fixture_capture()), tc.content_fingerprint(self.saved))


class Parts(unittest.TestCase):

    def test_a_part_not_requested_is_missing_with_that_reason_and_the_rest_complete(self):
        saved = fixture_capture(requested={**ALL, "gateways": False})
        self.assertEqual(saved["parts"]["gateways"], {"state": tc.MISSING,
                                                      "reason": "not requested (tenant_capture.gateways is false)"})
        self.assertTrue(saved["complete"])
        self.assertNotIn("gateways", saved["data"])
        self.assertNotIn("gateways", saved["counts"])                   # never 0, which reads as "none found"
        self.assertIn("gateways not captured", tc.counts_line(saved["counts"], saved["parts"]))

    def test_app_users_need_the_apps_part(self):
        saved = fixture_capture(requested={**ALL, "apps": False})
        self.assertEqual(saved["parts"]["app_users"]["reason"], "needs the apps part, which is missing")
        self.assertFalse(saved["complete"])

    def test_the_fixture_reads_pages_like_microsoft(self):
        saved = fixture_capture(max_pages=1)
        self.assertEqual(saved["parts"]["connections"]["state"], tc.PARTIAL)
        self.assertEqual(saved["counts"]["connections"], 2)

    def test_the_settings_rule_needs_apps_for_app_users(self):
        from countersign_core.settings import BLOCK_RULES
        block = {**{p: True for p in tc.PARTS}, "apps": False}
        problems = BLOCK_RULES["tenant_capture"]("tenant_capture", block, None)
        self.assertTrue(any("needs tenant_capture.apps" in p for p in problems), problems)
        self.assertFalse(BLOCK_RULES["tenant_capture"]("tenant_capture", {**block, "app_users": False}, None))
        self.assertTrue(value_problems("tenant_capture.max_pages", 0))
        self.assertTrue(value_problems("tenant_capture.max_pages", 501))
        self.assertFalse(value_problems("tenant_capture.max_app_user_calls", 0))
        self.assertTrue(value_problems("tenant_capture.max_age_hours", 721))


class Store(ScanProject):

    def test_a_capture_is_written_whole_to_scans_tenant(self):
        record = fixture_capture()
        path = tc.save(self.project, record)
        self.assertEqual(path.parent, scan_store.scans_dir(self.project, scan_store.TENANT_DIR))
        self.assertEqual([p.name for p in path.parent.iterdir()], [path.name])
        back = tc.load(self.project, record["run_id"])
        self.assertEqual(list(back)[:2], ["capture_format", "run_id"])
        self.assertEqual(tc.content_fingerprint(back), tc.content_fingerprint(record))
        self.assertEqual(scan_store.runs(self.project), [])                  # not a Service scan

    def test_refused_when_not_git_ignored_or_when_a_secret_is_in_it(self):
        with mock.patch.object(scan_store, "is_git_ignored", return_value=False), \
                self.assertRaises(scan_store.ScanStoreError):
            tc.save(self.project, fixture_capture())
        record = fixture_capture()
        record["data"]["connections"][0]["displayName"] = "leak " + FAKE_SECRET
        with self.assertRaises(scan_store.ScanStoreError) as raised:
            tc.save(self.project, record, secrets=[FAKE_SECRET])
        self.assertNotIn(FAKE_SECRET, str(raised.exception))
        self.assertEqual(tc.runs(self.project), [])

    def test_pruning_keeps_the_newest_of_each_adapter_and_tenant(self):
        import datetime as dt
        start = dt.datetime(2026, 12, 18, tzinfo=dt.timezone.utc)
        real = []
        for n in range(3):
            record = fixture_capture(started=start + dt.timedelta(minutes=n))
            record["adapter"], record["stand_in"], record["tenant_key"] = "powerbi_admin_api", False, "a1b2c3d4e5f6"
            tc.save(self.project, record)
            real.append(record["run_id"])
        for n in range(5):
            tc.save(self.project, fixture_capture(started=start + dt.timedelta(hours=1, minutes=n)))
        removed = tc.prune(self.project, 2)
        left = tc.runs(self.project)
        self.assertEqual(len(removed), 4)
        self.assertEqual(sum("-fixture-" in r for r in left), 2)
        self.assertEqual(sorted(r for r in left if "-powerbi_admin_api-" in r), sorted(real[1:]))


class Command(ScanProject):
    """scan_service.py --tenant end to end, with the fixture and with the real adapter over the fake transport."""

    def setUp(self):
        super().setUp()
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

    def test_the_fixture_capture_saves_and_prints_counts(self):
        code, out, err = self.run_main("--tenant")
        self.assertEqual(code, 0, out + err)
        self.assertIn("Captured: tenant settings 9, connections 4 (shared with the scanner only)", out)
        self.assertIn("People found: 7 (classified restricted; one person written as a graph ID, sign-in name or "
                      "address in several places is counted once). Groups found: 7.", out)
        self.assertIn("credential details removed from 4 connections", out)
        self.assertEqual(len(tc.runs(self.project)), 1)
        code, again, _ = self.run_main("--tenant")
        fingerprint = [line for line in out.splitlines() if line.startswith("Content fingerprint")]
        self.assertEqual(fingerprint, [line for line in again.splitlines() if line.startswith("Content fingerprint")])

    def test_a_fixture_dry_run_saves_nothing(self):
        code, out, _ = self.run_main("--tenant", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("nothing will be read or saved", out)
        self.assertEqual(tc.runs(self.project), [])

    def test_the_real_adapter_without_live_only_lists_the_calls(self):
        self.set_adapter("powerbi_admin_api")
        fake = FakeTransport()
        code, out, _ = self.run_main("--tenant", transport=fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.requests, [])
        self.assertIn("GET  api.fabric.microsoft.com/v1/admin/tenantsettings", out)
        self.assertIn("Nothing was captured", out)
        self.assertIn(".env not read: offline mode is on", out)

    def test_the_pipeline_never_reaches_a_real_tenant(self):
        self.set_adapter("powerbi_admin_api")
        fake = FakeTransport()
        code, out, _ = self.run_main("--tenant", "--if-configured", "--live", transport=fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.requests, [])
        self.assertIn("run only by hand", out)

    def test_a_live_capture_over_the_fake_keeps_no_secret_or_token(self):
        self.set_adapter("powerbi_admin_api")
        fake = FakeTransport(script={"connections": ["fabricError_429_retry_after"]})
        code, out, err = self.run_main("--tenant", "--live", transport=fake)
        self.assertEqual(code, 0, out + err)
        self.assertIn("Calls: sign-in 2 (Power BI 1, Fabric 1)", out)
        files = list(scan_store.scans_dir(self.project, scan_store.TENANT_DIR).glob("*.json"))
        self.assertEqual(len(files), 1)
        for text in (out, err, files[0].read_text(encoding="utf-8")):
            for secret in (FAKE_SECRET, FAKE_TOKEN, FAKE_FABRIC_TOKEN, "fake-page-"):
                self.assertNotIn(secret, text)

    def test_a_refused_part_saves_an_incomplete_capture_and_exits_1(self):
        self.set_adapter("powerbi_admin_api")
        code, out, err = self.run_main("--tenant", "--live", transport=FakeTransport(
            script={"tenantSettings": ["fabricError_403"]}))
        self.assertEqual(code, 1)
        self.assertIn("Missing parts: tenant settings (403 on tenantSettings", out)
        self.assertIn("INCOMPLETE", out)
        self.assertEqual(len(tc.runs(self.project)), 1)

    def test_offline_without_a_transport_refuses_before_env_is_read(self):
        self.set_adapter("powerbi_admin_api")
        (self.project.root / ".env").write_text("POWERBI_TENANT_ID=x\n", encoding="utf-8")
        with mock.patch.object(api, "read_env_file") as reader:
            code, out, err = self.run_main("--tenant", "--live")
        self.assertEqual(code, 1)
        self.assertIn(".env was not read", err)
        reader.assert_not_called()

    def test_scan_only_options_are_refused_with_tenant(self):
        for extra in (["--changed"], ["--rules"], ["--no-users"], ["--identities"]):
            with self.subTest(extra=extra):
                code, _, err = self.run_main("--tenant", *extra)
                self.assertEqual(code, 1)
                self.assertIn("can't be used with --tenant", err)
        code, _, err = self.run_main("--setting-names")
        self.assertEqual(code, 1)

    def test_adapter_none(self):
        self.set_adapter("none")
        self.assertEqual(self.run_main("--tenant")[0], 1)
        self.assertEqual(self.run_main("--tenant", "--if-configured")[0], 0)

    def test_list_show_and_the_setting_catalogue_print_no_state_group_or_value(self):
        self.run_main("--tenant")
        run_id = tc.runs(self.project)[0]
        code, listed, _ = self.run_main("--tenant", "--list")
        self.assertIn(f"{run_id}  complete  tenant settings 9", listed)
        code, shown, _ = self.run_main("--tenant", "--show", run_id)
        self.assertIn("Captured: tenant settings 9", shown)
        code, names, _ = self.run_main("--tenant", "--setting-names", run_id)
        self.assertEqual(code, 0)
        self.assertIn('ExportAndSharing  CertifyDatasets  "Certification"  [CertificationDocumentationUrl:Url]', names)
        for hidden in ("Finance Team", "00000000-0000-4000-8000-000000000301", "wiki.contoso.example", "150000",
                       "data-help", "true", "True"):
            self.assertNotIn(hidden, names, hidden)
        for text in (listed, shown):
            for hidden in ("Finance Team", "capacity.admin1", "jordan_contoso_example", "riley"):
                self.assertNotIn(hidden, text)

    def test_compare_fixture_prints_shapes_only(self):
        self.set_adapter("powerbi_admin_api")
        fake = FakeTransport()
        self.run_main("--tenant", "--live", transport=fake)
        code, out, err = self.run_main("--tenant", "--compare-fixture")
        self.assertEqual(code, 0, err)
        self.assertIn("Tenant settings (real: present):", out)
        self.assertIn("Paths:", out)
        self.assertIn("any Fabric call", out)
        for hidden in ("Finance Team", "capacity.admin1", "jordan_contoso_example", "PROD - Finance DW", "Contoso P1",
                       "sql01.contoso.example", "PublishToWeb", "data-help"):
            self.assertNotIn(hidden, out, hidden)

    def test_compare_fixture_with_no_real_capture(self):
        code, out, _ = self.run_main("--tenant", "--compare-fixture")
        self.assertEqual(code, 1)
        self.assertIn("No saved real-tenant capture", out)


class Template(unittest.TestCase):

    def test_the_template_and_the_demo_carry_the_same_tenant_capture_block(self):
        from countersign_core.settings import load_settings
        import yaml
        demo = yaml.safe_load((support.ROOT / "governance" / "organization.yml").read_text(encoding="utf-8"))
        template = yaml.safe_load((support.ROOT / "governance" / "templates" / "organization.yml")
                                  .read_text(encoding="utf-8"))
        self.assertEqual(demo["tenant_capture"], template["tenant_capture"])
        self.assertEqual(set(demo["tenant_capture"]), set(tc.PARTS) | {"max_pages", "max_app_user_calls", "keep_runs",
                                                                       "max_age_hours"})
        self.assertTrue(settings_edit)          # the module tests use to change a copy by meaning
        self.assertTrue(load_settings)


if __name__ == "__main__":
    unittest.main()
