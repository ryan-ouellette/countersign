"""Writing to OpenMetadata (Connectors C8d, commit 1; docs/plans/catalog_writes.md section 2): the write client's allow-list,
what a body may hold, the token, the bot's rights, and what each kind of answer means. Every test talks to
tests/fake_openmetadata.RememberingOpenMetadata with the network blocked: no real call, ever."""

from __future__ import annotations

import copy
import datetime as dt
import json
import os
import socket
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from tests.support import ROOT, ScanProject

import openmetadata_api as reader
import openmetadata_write_api as api
from countersign_core import catalog as C
from countersign_core.catalog_openmetadata import PartFailed, ReadStopped
from countersign_core.service_scan import SimulatedClock
from tests.fake_openmetadata import (BASE_URL, FAKE_TOKEN, NEW_ID, NOW, WRITER_ENV, WRITER_TOKEN, RememberingOpenMetadata,
                                     make_token, network_blocked, permissions)
from tests.test_openmetadata import demo_block

URL = BASE_URL + "/api/v1"
ONE = "3f2b6c1e-0000-4000-8000-0000000000a6"                 # MET-0106 Return rate: its denominator is empty
FIELDS = "?fields=owners,reviewers,domains,tags,extension"
PATHS = {"description": "/description", "exclusion_rules": "/extension/exclusions", "numerator": "/extension/numerator",
         "denominator": "/extension/denominator", "data_source": "/extension/dataSource"}
SHELL = {"name": "late_order_share", "displayName": "Late order share", "description": "Share of orders shipped late.",
         "metricType": "RATIO", "unitOfMeasurement": "PERCENTAGE",
         "metricExpression": {"language": "External", "code": "DIVIDE([Late], [Orders])"}}
SECRETS = (WRITER_TOKEN, FAKE_TOKEN, "Jordan Sample", "Planted text")


def add(path: str = "/extension/denominator", value: object = "orders_shipped") -> dict:
    return {"op": "add", "path": path, "value": value}


def client_for(fake, ready: bool = True, **more) -> api.WriteClient:
    client = api.WriteClient(BASE_URL, WRITER_TOKEN, fake, paths=PATHS, version="2.1.2", max_calls=more.pop("max_calls", 300),
                             clock=SimulatedClock(), **more)
    if ready:
        client.preflight()
    return client


class AllowListTest(unittest.TestCase):

    def check(self, name, method, url, body=None, undo=False):
        api.check_request(name, method, url, None if body is None else json.dumps(body).encode(), PATHS, undo)

    def refused(self, *args, **kw) -> str:
        with self.assertRaises(api.NotAllowedCall) as raised:
            self.check(*args, **kw)
        self.assertIn("Nothing was sent.", str(raised.exception))
        return str(raised.exception)

    def test_the_seven_calls_are_allowed_as_built(self):
        self.check("version", "GET", URL + "/system/version")
        self.check("whoami", "GET", URL + "/users/loggedInUser")
        self.check("permissions", "GET", URL + "/permissions?limit=1000")
        self.check("metricById", "GET", api.build_url(BASE_URL, "metricById", ONE))
        self.check("metricByName", "GET", api.build_url(BASE_URL, "metricByName", "return_rate"))
        self.check("createMetric", "POST", URL + "/metrics", SHELL)
        self.check("patchMetric", "PATCH", f"{URL}/metrics/{ONE}", [add()])
        self.assertEqual(api.build_url(BASE_URL, "metricById", ONE), f"{URL}/metrics/{ONE}{FIELDS}")

    def test_everything_else_is_refused(self):
        by_id = f"{URL}/metrics/{ONE}"
        for name, method, url, body in (
                ("metrics", "GET", URL + "/metrics", None), ("deleteMetric", "DELETE", by_id, None),
                ("patchMetric", "DELETE", by_id, None), ("createMetric", "PUT", URL + "/metrics", SHELL),
                ("patchMetric", "PUT", by_id, [add()]), ("version", "POST", URL + "/system/version", SHELL),
                ("createMetric", "POST", URL + "/metrics/bulk", SHELL), ("createMetric", "POST", URL + "/metrics?x=1", SHELL),
                ("patchMetric", "PATCH", URL + "/metrics/name/return_rate", [add()]),
                ("patchMetric", "PATCH", by_id + "/vote", [add()]), ("patchMetric", "PATCH", by_id + "/../x", [add()]),
                ("patchMetric", "PATCH", by_id + "#x", [add()]), ("patchMetric", "PATCH", by_id.upper(), [add()]),
                ("metricById", "GET", by_id, None), ("metricById", "GET", by_id + "?fields=owners", None),
                ("metricById", "GET", by_id + FIELDS + "&include=all", None),
                ("metricByName", "GET", URL + "/metrics/name/a%2Fb" + FIELDS, None),
                ("createMetric", "POST", "https://localhost:8585/api/v1/metrics", SHELL),
                ("createMetric", "POST", "http://catalog.contoso.example:8585/api/v1/metrics", SHELL),
                ("createMetric", "POST", "http://user:pw@localhost:8585/api/v1/metrics", SHELL),
                ("createMetric", "POST", "http://localhost:8080/api/v1/metrics", SHELL),
                ("createMetric", "POST", "http://localhost:x/api/v1/metrics", SHELL),
                ("createMetric", "POST", URL + "/metrics", None), ("version", "GET", URL + "/system/version", {})):
            with self.subTest(name=name, method=method, url=url):
                self.refused(name, method, url, body)

    def test_a_refusal_never_repeats_a_name_from_the_address(self):
        self.assertNotIn("planted", self.refused("metricByName", "GET", URL + "/metrics/name/Planted" + FIELDS).lower())

    def test_the_self_check_guards_the_allow_list(self):
        api.self_check()
        for change in ({"deleteMetric": api.Call("DELETE", api.API + "/metrics/{id}")},
                       {"createMetric": api.Call("PUT", api.API + "/metrics", content_type=api.JSON)},
                       {"metricById": api.Call("GET", api.API + "/metrics/{id}", (("fields", "votes"),))}):
            with mock.patch.dict(api.ALLOWED_CALLS, change), self.assertRaises(ReadStopped):
                api.self_check()
        with mock.patch.object(api, "ALLOWED_HOSTS", ("localhost", "127.0.0.1", "catalog.contoso.example")), \
                self.assertRaises(ReadStopped):
            api.self_check()

    def test_the_read_client_still_only_reads(self):
        reader.self_check()
        self.assertEqual({c.method for c in reader.ALLOWED_CALLS.values()}, {"GET"})
        self.assertFalse(set(api.WRITES) & set(reader.ALLOWED_CALLS))


class BodyTest(unittest.TestCase):

    def create_refused(self, **change) -> str:
        body = {k: v for k, v in {**SHELL, **change}.items() if v is not ...}
        with self.assertRaises(api.NotAllowedCall) as raised:
            api.check_create(body)
        return str(raised.exception)

    def patch_refused(self, *changes, undo=False) -> str:
        with self.assertRaises(api.NotAllowedCall) as raised:
            api.check_patch(list(changes), PATHS, undo)
        return str(raised.exception)

    def test_a_new_metric_holds_only_the_six_approved_parts(self):
        api.check_create(SHELL)
        api.check_create({k: SHELL[k] for k in api.CREATE_NEEDS})
        for key in ("entityStatus", "status", "owners", "reviewers", "domains", "tags", "extension", "experts", "provider",
                    "lifeCycle", "relatedMetrics", "id"):
            self.assertIn(f"{key} may not be sent", self.create_refused(**{key: "Approved"}))

    def test_a_new_metrics_values_are_checked_and_never_repeated(self):
        for change, why in (({"name": ...}, "name isn't text"), ({"description": "  "}, "description is empty"),
                            ({"displayName": 7}, "displayName isn't text"), ({"name": "Planted Name"}, "small letters"),
                            ({"description": "x" * 10_001}, "longer than"), ({"metricType": "Planted"}, "metricType isn't"),
                            ({"unitOfMeasurement": "EUROS"}, "unitOfMeasurement isn't"),
                            ({"metricExpression": {"code": "x"}}, "exactly language and code"),
                            ({"metricExpression": {"language": "DAX", "code": "x"}}, "language isn't"),
                            ({"metricExpression": {"language": "SQL", "code": ""}}, "code isn't")):
            with self.subTest(why=why):
                message = self.create_refused(**change)
                self.assertIn(why, message)
                self.assertNotIn("planted", message.lower())
        with self.assertRaises(api.NotAllowedCall):
            api.check_create([SHELL])

    def test_the_words_are_the_ones_the_settings_and_the_fixture_use(self):
        metrics = RememberingOpenMetadata().metrics.values()
        self.assertLessEqual({m["metricType"] for m in metrics if m.get("metricType")}, set(api.METRIC_TYPES))
        self.assertLessEqual({m["unitOfMeasurement"] for m in metrics if m.get("unitOfMeasurement")}, set(api.UNITS))

    def test_a_patch_changes_only_the_five_fields(self):
        for path in PATHS.values():
            api.check_patch([add(path)], PATHS)
        api.check_patch([{"op": "test", "path": "/description", "value": "Old."},
                         {"op": "replace", "path": "/description", "value": "New."}, add()], PATHS)
        for path in ("/entityStatus", "/owners", "/owners/0", "/reviewers", "/domains", "/tags", "/extension", "/extension/",
                     "/extension/metricId", "/extension/models", "/displayName", "/name", "/metricType", "/unitOfMeasurement",
                     "/metricExpression", "/metricExpression/code", "/", "", "description", "/description/", None, 3):
            with self.subTest(path=path):
                self.assertIn("a path Countersign may not write", self.patch_refused(add(path)))

    def test_only_simple_operations_in_a_clear_order(self):
        test = {"op": "test", "path": "/description", "value": "Old."}
        change = {"op": "replace", "path": "/description", "value": "New."}
        for changes, why in (
                ((), "nothing to change"), (({"op": "move", "from": "/owners", "path": "/description"},), "other than"),
                (({"op": "copy", "from": "/owners", "path": "/description"},), "other than"), (("x",), "other than"),
                (({**change, "from": "/owners"},), "parts it may not have"), (({"op": "add", "path": "/description"},), "parts"),
                ((change, test), "before the changes"), ((test,), "without its change"), ((test, add()), "without its change"),
                ((change, change), "named twice"), ((test, test, change), "named twice"),
                ((add(value=["planted"]),), "isn't text"), ((add(value=" "),), "is empty")):
            with self.subTest(why=why):
                message = self.patch_refused(*changes)
                self.assertIn(why, message)
                self.assertNotIn("planted", message)

    def test_a_value_is_removed_only_in_an_undo(self):
        remove = {"op": "remove", "path": "/extension/denominator"}
        self.assertIn("only for an undo", self.patch_refused(remove))
        api.check_patch([{"op": "test", "path": "/extension/denominator", "value": "orders"}, remove], PATHS, undo=True)
        self.assertIn("may not write", self.patch_refused({"op": "remove", "path": "/extension"}, undo=True))
        self.assertIn("may not have", self.patch_refused({**remove, "value": "x"}, undo=True))

    def test_the_settings_give_the_paths_and_cant_widen_them(self):
        self.assertEqual(api.writable_paths(demo_block()), PATHS)
        for attribute, field in (("exclusion_rules", "extension.metricId"), ("exclusion_rules", "extension.models"),
                                 ("numerator", "extension.METRICID"), ("numerator", "entityStatus"), ("numerator", "owners"),
                                 ("numerator", "extension"), ("numerator", "extension.a/b"), ("numerator", "extension.a.b"),
                                 ("numerator", "extension.owners"), ("data_source", "displayName"),
                                 ("description", "extension.text"), ("numerator", "extension.denominator")):
            block = copy.deepcopy(demo_block())
            block["attribute_map"][attribute]["name"] = field
            with self.subTest(attribute=attribute, field=field), self.assertRaises(ReadStopped) as raised:
                api.writable_paths(block)
            self.assertIn("Nothing was sent.", str(raised.exception))

    def test_a_property_the_settings_use_for_something_else_is_never_a_path(self):
        for place, key in (("status", "property"), (None, "certified_attribute")):
            block = copy.deepcopy(demo_block())
            (block[place] if place else block)[key] = "extension.governance"
            block["attribute_map"]["numerator"]["name"] = "extension.governance"
            with self.assertRaises(ReadStopped):
                api.writable_paths(block)

    def test_an_attribute_the_map_leaves_out_isnt_writable(self):
        block = copy.deepcopy(demo_block())
        del block["attribute_map"]["numerator"]
        self.assertNotIn("numerator", api.writable_paths(block))


class ConnectTest(ScanProject):

    def connect(self, env=WRITER_ENV, block=None, **more):
        self.said: list[str] = []
        return api.connect(self.project, block or demo_block(), transport=RememberingOpenMetadata(), env=env, now=NOW,
                           notify=self.said.append, **more)

    def stopped(self, **kw) -> str:
        with self.assertRaises(ReadStopped) as raised:
            self.connect(**kw)
        for secret in SECRETS:
            self.assertNotIn(secret, str(raised.exception))
        return str(raised.exception)

    def test_offline_and_ci_refuse_before_env_is_read(self):
        for variable in ("CI", "TF_BUILD", "COUNTERSIGN_OFFLINE"):
            with mock.patch.dict(os.environ, {variable: "1"}), network_blocked(), \
                    mock.patch.object(api, "read_env_file", side_effect=AssertionError(".env was read")), \
                    self.assertRaises(api.Offline) as raised:
                api.connect(self.project, demo_block())
            self.assertIn(".env was not read", str(raised.exception))

    def test_the_token_comes_from_its_own_key(self):
        self.assertEqual(self.connect().secrets(), (WRITER_TOKEN,))
        self.assertIn("missing or empty", self.stopped(env={reader.ENV_KEY: FAKE_TOKEN}))
        self.assertIn("The read bot never writes", self.stopped(env={api.ENV_KEY: FAKE_TOKEN, reader.ENV_KEY: FAKE_TOKEN}))
        self.assertIn("isn't a JWT", self.stopped(env={api.ENV_KEY: "nonsense"}))
        self.assertIn("expired on", self.stopped(env={api.ENV_KEY: make_token(NOW - dt.timedelta(days=1), "writer")}))

    def test_env_gives_only_the_two_keys_and_the_reader_only_its_own(self):
        path = Path(self.project.root) / ".env"
        path.write_text(f"GEMINI_API_KEY=x\n{reader.ENV_KEY}={FAKE_TOKEN}\nexport {api.ENV_KEY}='{WRITER_TOKEN}'\n",
                        encoding="utf-8")
        self.assertEqual(reader.read_env_file(path), {reader.ENV_KEY: FAKE_TOKEN})
        self.assertEqual(reader.read_env_file(path, (api.ENV_KEY, reader.ENV_KEY)), WRITER_ENV)

    def test_the_expiry_is_said(self):
        self.connect()
        self.assertIn("expires on", self.said[0])
        self.connect(env={api.ENV_KEY: make_token(subject="writer")})
        self.assertIn("never expires", self.said[0])

    def test_an_address_or_a_map_off_the_list_stops(self):
        block = copy.deepcopy(demo_block())
        block["openmetadata"]["base_url"] = "http://catalog.contoso.example:8585"
        self.assertIn("base_url", self.stopped(block=block))
        block = copy.deepcopy(demo_block())
        block["attribute_map"]["numerator"]["name"] = "owners"
        self.assertIn("never writes", self.stopped(block=block))


class RightsTest(unittest.TestCase):

    def test_exactly_the_three_rights_and_viewing(self):
        self.assertIsNone(api.rights_problem(permissions()))
        self.assertIsNone(api.rights_problem(permissions()["data"]))
        self.assertIn("it lacks Create on metrics", api.rights_problem(permissions(("EditDescription", "EditCustomFields"))))
        self.assertIn("it lacks ViewAll", api.rights_problem(permissions(view=())))
        self.assertIn("it lacks", api.rights_problem(permissions(access="conditionalAllow")))

    def test_anything_more_stops_and_is_named(self):
        for extra in ("EditAll", "EditStatus", "EditOwners", "Delete", "All", "BulkCreate", "EditDisplayName"):
            for access in ("allow", "conditionalAllow"):
                answer = permissions()
                answer["data"][0]["permissions"].append({"operation": extra, "access": access})
                self.assertIn(f"{extra} on metrics", api.rights_problem(answer))
        self.assertIn("EditDescription on something other than metrics",
                      api.rights_problem(permissions(elsewhere=("EditDescription",))))
        self.assertNotIn("Planted", api.rights_problem(permissions((*api.RIGHTS, "Planted text"))))

    def test_rights_that_cant_be_read_are_a_problem(self):
        for answer in (None, {}, [], {"data": []}, {"data": ["x"]}, {"data": [{"resource": "metric"}]},
                       {"data": [{"permissions": []}]}, {"data": [{"resource": "metric", "permissions": ["x"]}]},
                       {"data": [{"resource": "metric", "permissions": [{"operation": "Create"}]}]}):
            self.assertEqual(api.rights_problem(answer), "its rights couldn't be read")

    def test_nothing_is_written_before_the_checks_pass(self):
        for fake in (RememberingOpenMetadata(), RememberingOpenMetadata(whoami="whoami_person"),
                     RememberingOpenMetadata(whoami="whoami_admin"), RememberingOpenMetadata(version="2.2.0"),
                     RememberingOpenMetadata({"permissions": [403]}), RememberingOpenMetadata(rights=permissions(("EditAll",)))):
            client = client_for(fake, ready=False)
            if fake.whoami != "whoami_200" or fake.version != "2.1.2" or fake.script or "allow" in {
                    p["access"] for p in fake.rights["data"][0]["permissions"] if p["operation"] == "EditAll"}:
                with self.assertRaises(ReadStopped) as raised:
                    client.preflight()
                self.assertNotIn("read-only bot", str(raised.exception))
            for write in (lambda: client.create(SHELL), lambda: client.patch(ONE, [add()])):
                with self.assertRaises(api.NotAllowedCall):
                    write()
            self.assertFalse(set(fake.calls) & set(api.WRITES))

    def test_a_check_that_fails_later_closes_the_door_again(self):
        fake = RememberingOpenMetadata()
        client = client_for(fake)
        fake.rights = permissions((*api.RIGHTS, "Delete"))
        with self.assertRaises(ReadStopped):
            client.preflight()
        with self.assertRaises(api.NotAllowedCall):
            client.create(SHELL)

    def test_another_patch_release_warns(self):
        self.assertIsNone(client_for(RememberingOpenMetadata(), ready=False).preflight())
        self.assertIn("2.1.3", client_for(RememberingOpenMetadata(version="2.1.3"), ready=False).preflight())


class WriteTest(unittest.TestCase):

    def test_a_field_is_written_and_nothing_else_moves(self):
        fake = RememberingOpenMetadata()
        client, before = client_for(fake), copy.deepcopy(fake.metrics[ONE])
        answer = client.patch(ONE, [add()])
        self.assertEqual(answer["extension"]["denominator"], "orders_shipped")
        after = client.metric(ONE)
        before["extension"]["denominator"], before["version"] = "orders_shipped", after["version"]
        self.assertEqual(after, before)
        sent = fake.requests[-2]
        self.assertEqual((sent.method, sent.url), ("PATCH", f"{URL}/metrics/{ONE}"))
        self.assertEqual(sent.headers["Content-Type"], "application/json-patch+json")
        self.assertEqual(json.loads(sent.body), [add()])

    def test_a_new_metric_keeps_the_status_the_catalog_gives_it(self):
        for status in ("Unprocessed", "Approved", "Draft"):
            fake = RememberingOpenMetadata(new_status=status)
            client = client_for(fake)
            self.assertIsNone(client.metric_named(SHELL["name"]))
            self.assertEqual(client.create(SHELL)["entityStatus"], status)
            self.assertEqual(json.loads(fake.requests[-1].body), SHELL)
            self.assertEqual(client.metric_named(SHELL["name"])["id"], NEW_ID)

    def test_text_goes_as_it_is(self):
        fake = RememberingOpenMetadata()
        text = "Ventes nettes, en \u20ac \u2014 \"brut\" moins remises.\nDeuxi\u00e8me ligne."
        client_for(fake).patch(ONE, [add("/description", text)])
        self.assertEqual(fake.metrics[ONE]["description"], text)

    def test_the_guard_inside_the_patch(self):
        fake = RememberingOpenMetadata()
        client, before = client_for(fake), copy.deepcopy(fake.metrics[ONE])
        with self.assertRaises(api.WriteRefused):
            client.patch(ONE, [{"op": "test", "path": "/description", "value": "Something else."},
                               {"op": "replace", "path": "/description", "value": "New."}])
        self.assertEqual(fake.metrics[ONE], before)

    def test_a_clear_refusal_changes_nothing_and_isnt_repeated(self):
        for status in (302, 400, 403, 404, 409, 412, 418, 429):
            fake = RememberingOpenMetadata({"patchMetric": [status]})
            with self.subTest(status=status), self.assertRaises(api.WriteRefused) as raised:
                client_for(fake).patch(ONE, [add()])
            self.assertEqual(raised.exception.status, status)
            self.assertEqual(fake.calls.count("patchMetric"), 1)
            for secret in SECRETS:
                self.assertNotIn(secret, str(raised.exception))
        fake = RememberingOpenMetadata()
        with self.assertRaises(api.WriteRefused) as raised:
            client_for(fake).create({**SHELL, "name": fake.metrics[ONE]["name"]})
        self.assertEqual(raised.exception.status, 409)

    def test_no_clear_answer_is_unknown_and_never_sent_again(self):
        for step, happened in (("timeout", False), ("timeout_after", True), ("not_json", True), (500, False), (503, False),
                               (408, False)):
            fake = RememberingOpenMetadata({"patchMetric": [step]})
            client = client_for(fake)
            with self.subTest(step=step), self.assertRaises(api.WriteUnknown):
                client.patch(ONE, [add()])
            self.assertEqual(fake.calls.count("patchMetric"), 1)
            self.assertEqual(client.metric(ONE)["extension"].get("denominator") == "orders_shipped", happened)

    def test_a_create_that_timed_out_is_found_by_name(self):
        fake = RememberingOpenMetadata({"createMetric": ["timeout_after"]})
        client = client_for(fake)
        with self.assertRaises(api.WriteUnknown):
            client.create(SHELL)
        self.assertEqual(client.metric_named(SHELL["name"])["id"], NEW_ID)
        self.assertEqual(fake.calls.count("createMetric"), 1)

    def test_a_401_or_nobody_listening_stops(self):
        for step, kind in ((401, api.TokenProblem), ("refused", api.NotAnswering)):
            with self.assertRaises(kind) as raised:
                client_for(RememberingOpenMetadata({"patchMetric": [step]})).patch(ONE, [add()])
            self.assertNotIn(WRITER_TOKEN, str(raised.exception))

    def test_the_budget_stops_before_a_write_leaves(self):
        fake = RememberingOpenMetadata()
        client = client_for(fake, max_calls=3)
        with self.assertRaises(api.WriteRefused):
            client.patch(ONE, [add()])
        self.assertNotIn("patchMetric", fake.calls)

    def test_a_metric_id_off_the_form_never_leaves(self):
        fake = RememberingOpenMetadata()
        client = client_for(fake)
        for bad in ("", "x", ONE + "/vote", "../users", ONE.upper()):
            with self.assertRaises(api.NotAllowedCall):
                client.patch(bad, [add()])
        self.assertNotIn("patchMetric", fake.calls)


class ReadBackTest(unittest.TestCase):

    def test_reads_are_retried(self):
        client = client_for(RememberingOpenMetadata({"metricById": ["timeout", 503, "ok"]}))
        self.assertEqual(client.metric(ONE)["id"], ONE)
        client = client_for(RememberingOpenMetadata({"metricById": [429, "ok"]}))
        self.assertEqual(client.metric(ONE)["id"], ONE)

    def test_reads_that_fail(self):
        for steps in (["timeout"] * 3, [500] * 3, [429] * 3, [403], [400], ["not_json"]):
            with self.subTest(steps=steps), self.assertRaises(PartFailed):
                client_for(RememberingOpenMetadata({"metricById": steps})).metric(ONE)
        with self.assertRaises(api.TokenProblem):
            client_for(RememberingOpenMetadata({"metricById": [401]})).metric(ONE)
        with self.assertRaises(api.NotAnswering):
            client_for(RememberingOpenMetadata({"metricById": ["refused"]})).metric(ONE)

    def test_a_metric_that_is_gone_is_none_and_another_one_is_refused(self):
        fake = RememberingOpenMetadata()
        self.assertIsNone(client_for(fake).metric(NEW_ID))
        fake.metrics[NEW_ID] = {"id": ONE}
        with self.assertRaises(PartFailed):
            client_for(fake).metric(NEW_ID)


class TransportTest(unittest.TestCase):

    def test_no_proxy_no_redirect_and_offline_refuses(self):
        import urllib.request
        with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://proxy.contoso.example:3128"}):
            transport = api.UrllibWriteTransport()
        self.assertFalse([h for h in transport._opener.handlers if isinstance(h, urllib.request.ProxyHandler) and h.proxies])
        self.assertTrue(any(isinstance(h, api._NoRedirects) for h in transport._opener.handlers))
        with network_blocked(), mock.patch.dict(os.environ, {"COUNTERSIGN_OFFLINE": "1"}), self.assertRaises(api.Offline):
            transport.send(api.Request("PATCH", f"{URL}/metrics/{ONE}", {}, 1, b"[]"))
        with network_blocked(), mock.patch.object(api.runtime, "offline", return_value=False):
            for method, url in (("PUT", URL + "/metrics"), ("DELETE", URL + "/metrics"), ("POST", "https://localhost:8585/x"),
                                ("POST", "http://example.com:8585/x"), ("POST", "http://localhost:9000/x")):
                with self.assertRaises(api.NotAllowedCall):
                    transport.send(api.Request(method, url, {}, 1))

    def test_every_broken_connection_is_a_timeout_or_a_refusal(self):
        import http.client
        transport = api.UrllibWriteTransport()
        request = api.Request("POST", URL + "/metrics", {}, 1, b"{}")
        for error, kind in ((urllib.error.URLError(ConnectionRefusedError()), api.ConnectionRefused),
                            (ConnectionRefusedError(), api.ConnectionRefused), (urllib.error.URLError(OSError()), api.TransportTimeout),
                            (socket.timeout(), api.TransportTimeout), (ConnectionResetError(), api.TransportTimeout),
                            (http.client.IncompleteRead(b"x"), api.TransportTimeout),
                            (http.client.BadStatusLine("x"), api.TransportTimeout)):
            with self.subTest(error=type(error).__name__), mock.patch.object(api.runtime, "offline", return_value=False), \
                    mock.patch.object(transport._opener, "open", side_effect=error), self.assertRaises(kind) as raised:
                transport.send(request)
            self.assertIs(type(raised.exception), kind)

    def test_nothing_shows_the_token_or_a_body(self):
        request = api.Request("POST", URL + "/metrics", {"Authorization": "Bearer " + WRITER_TOKEN}, 1, b"Planted text")
        client = client_for(RememberingOpenMetadata())
        shown = f"{request!r} {client!r} {client._token!r}"
        for secret in SECRETS:
            self.assertNotIn(secret, shown)


class CapabilityTest(unittest.TestCase):

    def test_no_adapter_says_countersign_may_set_a_status(self):
        for capabilities in (C.NO_CATALOG, C.FIXTURE_CAPABILITIES, C.OPENMETADATA_CAPABILITIES):
            self.assertFalse(capabilities.status_writable)
            self.assertIn("Countersign never sets one", capabilities.cannot("status_writable", "demo"))

    def test_only_apply_catalog_loads_the_write_client(self):
        users = [p.name for p in (ROOT / "scripts").rglob("*.py") if "openmetadata_write_api" in p.read_text(encoding="utf-8")
                 and p.name not in ("openmetadata_write_api.py", "check_ai_safety.py")]
        self.assertEqual(users, ["apply_catalog.py"])


if __name__ == "__main__":
    unittest.main()
