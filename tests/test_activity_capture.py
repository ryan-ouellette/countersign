"""The activity capture (lineage step L1, commit 1): the one new call and its exact text, paging, counting without people,
days that couldn't be read, overlapping captures, pruning, and scan_service.py --activity. All through the made-up log and
the fake transport, with the network blocked and a simulated clock. No test here reaches Microsoft or reads a real .env."""

from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import io
import json
import os
import re
import unittest
from unittest import mock

from tests import support  # noqa: F401  (puts scripts/ on the path)
from tests.fake_powerbi import (FAKE_ENV, FAKE_SECRET, FAKE_TOKEN, FIXTURE, RESPONSES, FakeTransport, connect,
                                network_blocked)
from tests.support import ScanProject

import powerbi_admin_api as api
from countersign_core import activity_capture as ac
from countersign_core import scan_shape, scan_store
from countersign_core import service_scan as scan
from countersign_core.project import ROOT_VARIABLE
from countersign_core.settings import value_problems

URL = "https://api.powerbi.com/v1.0/myorg/admin/activityevents"
NOW = dt.datetime(2026, 12, 29, 15, 0, tzinfo=dt.timezone.utc)       # handed in as the clock, never compared with it
TODAY = NOW.date()
PATTERNS = scan.identity_patterns()
LOG = json.loads((FIXTURE / "activity" / "activityevents.json").read_text(encoding="utf-8"))
REPORT, MODEL, APP = (f"00000000-0000-4000-8000-{n:012d}" for n in (301, 201, 1201))


def event(**fields) -> dict:
    return {"Activity": "ViewReport", "ReportId": REPORT, "DatasetId": MODEL, "UserId": "jordan@contoso.example", **fields}


def page(events: list, token: str | None = None) -> dict:
    return {"activityEventEntities": events, "continuationToken": token}


def capture(days: int = 3, transport: FakeTransport | None = None, max_calls: int = 100, now: dt.datetime = NOW,
            settle_hours: int = 2, **kwargs) -> dict:
    """A capture through the real client over the fake transport."""
    fake = transport or FakeTransport(server_time=now)
    with network_blocked():
        return ac.run_capture(connect(fake, **kwargs), days, max_calls=max_calls, settle_hours=settle_hours,
                              patterns=PATTERNS, started=now)


def by_day(saved: dict) -> dict[int, dict]:
    return {(TODAY - dt.date.fromisoformat(d["day"])).days: d for d in saved["days"]}


class TheCall(unittest.TestCase):
    """Only the approved text is ever sent, compared character for character."""

    def refused(self, query: str, *, now=NOW, continuation=None, method="GET", body=None, url=URL) -> str:
        with self.assertRaises(api.NotAllowedCall) as caught:
            api.check_request(api.ACTIVITY_CALL, method, url + query, body, now=now, continuation=continuation)
        return str(caught.exception)

    def test_the_first_page_is_exactly_as_approved(self):
        query = api.activity_day_query(dt.date(2026, 12, 29))
        self.assertEqual(query, "startDateTime='2026-12-29T00:00:00.000Z'&endDateTime='2026-12-29T23:59:59.999Z'")
        api.check_request(api.ACTIVITY_CALL, "GET", api.build_url(api.ACTIVITY_CALL, query=query), None, now=NOW)

    def test_the_window_is_today_and_the_27_days_before(self):
        for back in (0, 27):
            api.check_request(api.ACTIVITY_CALL, "GET", f"{URL}?{api.activity_day_query(TODAY - dt.timedelta(days=back))}",
                              None, now=NOW)
        for back, why in ((28, "28 days"), (-1, "after today")):
            self.assertIn(why, self.refused("?" + api.activity_day_query(TODAY - dt.timedelta(days=back))))
        self.assertIn("isn't known", self.refused("?" + api.activity_day_query(TODAY), now=None))

    def test_anything_else_is_refused(self):
        day = api.activity_day_query(TODAY)
        other = "startDateTime='2026-12-28T00:00:00.000Z'&endDateTime='2026-12-29T23:59:59.999Z'"
        for label, query in {
                "no query": "", "two days": "?" + other, "no quotes": "?" + day.replace("'", ""),
                "encoded quotes": "?" + day.replace("'", "%27"), "a filter": f"?{day}&$filter=Activity eq 'ViewReport'",
                "a filter first": f"?$filter=UserId&{day}", "part of a day": "?" + day.replace("T00:00", "T07:00"),
                "not a date": "?" + day.replace("2026-12-29", "2026-13-45"), "only a start": "?" + day.split("&")[0],
                "a newline after": f"?{day}\n", "a fragment": f"?{day}#x"}.items():
            with self.subTest(label=label):
                self.refused(query)
        self.refused("?" + day, method="POST")
        self.refused("?" + day, body=b"{}")
        self.refused("?" + day, url=URL + "/x")
        self.refused("?" + day, url=URL.replace("api.powerbi.com", "api.powerbi.example"))

    def test_a_token_goes_back_unchanged_in_quotes_or_not_at_all(self):
        token = "%2BRID%3Aabc%3D%3D%23RT%3A1"
        api.check_request(api.ACTIVITY_CALL, "GET", f"{URL}?continuationToken='{token}'", None, now=NOW, continuation=token)
        decoded = "+RID:abc==#RT:1"
        for label, (query, given) in {
                "no page gave one": (token, None), "another token": ("other", token), "decoded": (decoded, token),
                "encoded again": (token.replace("%", "%25"), token), "with a filter": (f"{token}'&$filter='x", token),
                "a quote inside": ("a'b", "a'b"), "a space inside": ("a b", "a b")}.items():
            with self.subTest(label=label):
                self.refused(f"?continuationToken='{query}'", continuation=given)
        self.refused(f"?continuationToken={token}", continuation=token)

    def test_a_refusal_never_repeats_the_query(self):
        self.assertNotIn("planted", self.refused("?continuationToken='planted'", continuation="other"))

    def test_the_self_check_refuses_a_changed_call(self):
        api.self_check()
        original = api.ALLOWED_CALLS
        call = original[api.ACTIVITY_CALL]
        for label, change in {
                "a filter option": {api.ACTIVITY_CALL: dataclasses.replace(call, query=("$filter",))},
                "another path": {api.ACTIVITY_CALL: dataclasses.replace(call, path="/v1.0/myorg/admin/groups")},
                "raw text on another call": {"apps": dataclasses.replace(original["apps"], activity=True)}}.items():
            with self.subTest(label=label), mock.patch.object(api, "ALLOWED_CALLS", {**original, **change}), \
                    self.assertRaises(scan.ScanStopped):
                api.self_check()

    def test_the_budget_is_under_microsofts_cap_and_counts_earlier_captures(self):
        self.assertEqual((api.ACTIVITY_CAPS[api.ACTIVITY_CALL], api.BUDGET[api.ACTIVITY_CALL]), (200, 180))
        saved = capture()
        moment = dt.datetime.strptime(saved["calls"]["at"][api.ACTIVITY_CALL][0], "%Y-%m-%dT%H:%M:%SZ")
        prior = api.prior_calls_from([saved], moment.replace(tzinfo=dt.timezone.utc) + dt.timedelta(minutes=5), 0.0)
        self.assertEqual(len(prior[api.ACTIVITY_CALL]), saved["calls"]["counts"][api.ACTIVITY_CALL])


class Paging(unittest.TestCase):

    def test_every_page_is_read_and_an_empty_one_is_not_the_end(self):
        fake = FakeTransport(server_time=NOW)
        saved = capture(transport=fake)
        self.assertTrue(saved["complete"])
        days = by_day(saved)
        self.assertEqual({back: (d["pages"], d["events"]) for back, d in days.items()}, {0: (1, 1), 1: (2, 12), 2: (2, 6)})
        sent = [r.url for r in fake.requests if "activityevents" in r.url]
        self.assertEqual(len(sent), 5)
        for token in (p["continuationToken"] for p in LOG["answers"] if p["continuationToken"]):
            self.assertIn(f"{URL}?continuationToken='{token}'", sent)

    def test_days_are_read_oldest_first(self):
        fake = FakeTransport(server_time=NOW)
        saved = capture(28, fake)
        self.assertEqual([d["day"] for d in saved["days"]],
                         [(TODAY - dt.timedelta(days=b)).isoformat() for b in range(27, -1, -1)])
        self.assertTrue(saved["complete"])

    def test_a_token_that_repeats_or_cannot_be_sent_stops_the_day_as_partial(self):
        for label, token in {"repeats": "same", "not usable": "a'b", "not text": 7}.items():
            with self.subTest(label=label):
                pages = [page([event()], token), page([event()], token), page([event()], token)]
                day = by_day(capture(transport=FakeTransport(server_time=NOW, activity={0: pages})))[0]
                self.assertEqual((day["state"], day["complete"]), ("partial", False))
                self.assertNotIn("a'b", json.dumps(day))

    def test_an_answer_without_a_list_of_events_is_missing_not_empty(self):
        day = by_day(capture(transport=FakeTransport(server_time=NOW, activity={0: [{"value": []}]})))[0]
        self.assertEqual(day["state"], "missing")
        self.assertNotIn("events", day)


class Counting(unittest.TestCase):

    def count(self, *events) -> ac.DayCount:
        day = ac.DayCount()
        ac.count_events(day, events, PATTERNS)
        return day

    def test_the_made_up_log_gives_these_counts(self):
        day = by_day(capture())[1]
        rows = {(r["kind"], r["item"][-4:], (r["model"] or "")[-4:], (r["app"] or "")[-4:], r["activity"]): r["n"]
                for r in day["counts"]}
        self.assertEqual(rows, {
            ("report", "0301", "0201", "", "ViewReport"): 3, ("report", "0301", "0201", "1201", "ViewReport"): 1,
            ("report", "0301", "0201", "", "ShareReport"): 1, ("report", "0303", "0203", "", "ViewReport"): 1,
            ("report", "0303", "0203", "", "ExportReport"): 1, ("report", "0306", "0203", "", "CreateEmailSubscription"): 1,
            ("model", "0203", "0203", "", "AnalyzeInExcelDataset"): 1, ("dashboard", "0401", "", "", "ViewDashboard"): 1})
        self.assertEqual(day["left_out"], {"no item": 2, "name not usable": 0, "ID not usable": 0})
        self.assertEqual(sum(rows.values()) + 2, day["events"])

    def test_the_fixture_source_counts_the_same_as_the_real_client(self):
        source = ac.FixtureActivity(FIXTURE / "activity" / "activityevents.json", now=lambda: NOW)
        self.assertEqual(ac.run_capture(source, 5, max_calls=100, settle_hours=2, patterns=PATTERNS, started=NOW)["days"],
                         capture(5)["days"])

    def test_an_artifact_id_stands_for_its_kind_and_an_app_copy_only_when_alone(self):
        day = self.count({"Activity": "ExportArtifact", "ArtifactId": REPORT.upper(), "ArtifactKind": "Report"},
                         {"Activity": "ExportArtifact", "ArtifactId": MODEL, "ArtifactKind": "Semantic Model"},
                         {"Activity": "ExportArtifact", "ArtifactId": MODEL, "ArtifactKind": "Notebook"},
                         {"Activity": "ViewReport", "AppReportId": REPORT},
                         {"Activity": "ViewReport", "AppReportId": MODEL, "ReportId": REPORT})
        self.assertEqual(sorted((k[0], k[1]) for k in day.items),
                         [("model", MODEL), ("report", REPORT), ("report", REPORT)])
        self.assertEqual(day.items[("report", REPORT, None, None, "ViewReport")], 2)
        self.assertEqual(day.left_out[ac.NO_ITEM], 1)

    def test_what_cannot_be_used_is_counted_and_never_kept(self):
        day = self.count(event(Activity="jordan@contoso.example"), event(Activity="View Report"), event(Activity=None),
                         event(Activity="V" * 81), "not an event", event(ReportId="Jordan's report", DatasetId=None))
        self.assertEqual(day.left_out, {"no item": 0, "name not usable": 5, "ID not usable": 1})
        self.assertNotIn("ordan", repr(vars(day)))
        self.assertEqual(day.events, 6)

    def test_operation_is_used_when_activity_is_missing(self):
        self.assertEqual(self.count({"Operation": "ViewReport", "ReportId": REPORT}).activities, {"ViewReport": 1})

    def test_kinds_of_use(self):
        self.assertEqual(ac.kind_of("viewreport"), "viewed")
        self.assertEqual(ac.kind_of("MadeUpActivity"), ac.NOT_MAPPED)
        for name, kind in (("GetCapacitiesAsAdmin", "admin read (not use)"), ("GetSnapshots", "looked up (not use)"),
                           ("DeleteReport", "made or changed (not use)")):
            self.assertEqual(ac.kind_of(name), kind)
        for unexplained in ("GenerateScreenshot", "GetRefreshExecutionMetricsForSemanticModel", "SaveNewVersionForPowerBIModel"):
            self.assertEqual(ac.kind_of(unexplained), ac.NOT_MAPPED, "Microsoft's list doesn't explain it")
        names = [n.lower() for names in ac.USE_KINDS.values() for n in names]
        self.assertEqual(len(names), len(set(names)))


class DaysThatFail(unittest.TestCase):

    def test_a_day_settles_settle_hours_after_it_ends(self):
        ends = dt.datetime(2026, 12, 28, tzinfo=dt.timezone.utc)
        for hours in (1, 2, 24, 48):
            at = ends + dt.timedelta(hours=hours)
            self.assertFalse(ac.is_settled(dt.date(2026, 12, 27), at - dt.timedelta(seconds=1), hours))
            self.assertTrue(ac.is_settled(dt.date(2026, 12, 27), at, hours))
        for hours, settled in ((2, {0: False, 1: True, 2: True}), (24, {0: False, 1: False, 2: True}),
                               (48, {0: False, 1: False, 2: False})):
            saved = capture(settle_hours=hours)
            self.assertEqual({b: d["settled"] for b, d in by_day(saved).items()}, settled)
            self.assertEqual(saved["requested"]["settle_hours"], hours)

    def test_the_output_says_what_settled_means_from_the_saved_capture(self):
        self.assertIn("(2 settled, 1 not settled: Microsoft can still add events; settled: days ending more than 2 hours ago)",
                      "\n".join(ac.summary_lines(capture())))
        self.assertIn("more than 1 hour ago)", "\n".join(ac.summary_lines(capture(settle_hours=1))))
        older = capture(settle_hours=24)
        del older["requested"]["settle_hours"]                # saved before the setting existed: 24 hours then
        self.assertIn("more than 24 hours ago)", "\n".join(ac.summary_lines(older)))

    def test_the_default_days_always_include_a_settled_one(self):
        for hour in (0, 12, 23):
            now = NOW.replace(hour=hour)
            self.assertTrue(any(ac.is_settled(d, now, 24) for d in ac.days_to_read(now, 3)))
            self.assertFalse(any(ac.is_settled(d, now, 24) for d in ac.days_to_read(now, 2)))

    def test_one_failed_day_is_missing_with_no_numbers_and_the_others_carry_on(self):
        saved = capture(transport=FakeTransport(server_time=NOW, script={api.ACTIVITY_CALL: ["error_503"] * 4}))
        days = by_day(saved)
        self.assertEqual((days[2]["state"], days[1]["state"], days[0]["state"]), ("missing", "present", "present"))
        self.assertFalse({"events", "counts", "activities", "pages"} & set(days[2]))
        self.assertFalse(saved["complete"])

    def test_a_day_that_fails_on_its_second_page_is_partial(self):
        saved = capture(transport=FakeTransport(server_time=NOW, script={api.ACTIVITY_CALL: ["ok"] + ["error_503"] * 4}))
        day = by_day(saved)[2]
        self.assertEqual((day["state"], day["complete"], day["pages"]), ("partial", False, 1))

    def test_the_limit_of_calls_cuts_a_day_short_and_leaves_the_rest_missing(self):
        days = by_day(capture(max_calls=3))
        self.assertEqual([days[b]["state"] for b in (2, 1, 0)], ["present", "partial", "missing"])
        self.assertIn("activity_capture.max_calls", days[1]["reason"])

    def test_throttling_stops_asking(self):
        fake = FakeTransport(server_time=NOW, script={api.ACTIVITY_CALL: ["ok", "ok"] + ["error_429_no_retry_after"] * 5})
        days = by_day(capture(transport=fake))
        self.assertEqual([days[b]["state"] for b in (2, 1, 0)], ["present", "missing", "missing"])
        self.assertEqual(fake.names().count(api.ACTIVITY_CALL), 7)

    def test_a_refusal_before_any_day_stops_everything(self):
        for script in ({api.ACTIVITY_CALL: ["error_403"]}, {"token": ["token_error_invalid_secret"]}):
            with self.subTest(script=script), self.assertRaises(scan.Refused):
                capture(transport=FakeTransport(server_time=NOW, script=script))

    def test_a_refusal_later_keeps_what_was_read(self):
        days = by_day(capture(transport=FakeTransport(server_time=NOW, script={api.ACTIVITY_CALL: ["ok", "ok", "error_403"]})))
        self.assertEqual([days[b]["state"] for b in (2, 1, 0)], ["present", "missing", "missing"])

    def test_without_microsofts_time_nothing_is_asked(self):
        fake = FakeTransport(server_time=NOW, date_header=False)
        with self.assertRaises(scan.Refused):
            capture(transport=fake)
        self.assertNotIn(api.ACTIVITY_CALL, fake.names())


class Store(ScanProject):

    def save(self, at: dt.datetime, days: int = 3, adapter: str = "powerbi_admin_api", tenant: str = "a1b2c3d4e5f6",
             **changes) -> str:
        source = ac.FixtureActivity(FIXTURE / "activity" / "activityevents.json", now=lambda: at)
        record = ac.run_capture(source, days, max_calls=changes.pop("max_calls", 100), settle_hours=2, patterns=PATTERNS,
                                started=at)
        record.update(adapter=adapter, tenant_key=tenant, **changes)
        ac.save(self.project, record)
        return record["run_id"]

    def best(self, now: dt.datetime, keep_days: int = 90) -> dict:
        return ac.best_days(self.project, "powerbi_admin_api", "a1b2c3d4e5f6", keep_days, now)

    def test_overlapping_captures_count_each_day_once_from_the_newest(self):
        self.save(NOW, 28)
        second = self.save(NOW + dt.timedelta(days=1), 28)
        found = self.best(NOW + dt.timedelta(days=1))
        self.assertEqual(len(found), 29)
        self.assertEqual(sum(1 for run_id, _ in found.values() if run_id == second), 28)

    def test_a_complete_day_wins_over_a_newer_partial_one(self):
        first = self.save(NOW)
        self.save(NOW + dt.timedelta(hours=1), max_calls=3)               # yesterday cut short, today not read
        found = self.best(NOW)
        self.assertEqual(found[(TODAY - dt.timedelta(days=1)).isoformat()][0], first)
        self.assertEqual(found[TODAY.isoformat()][0], first)

    def test_a_missing_day_is_absent_never_zero(self):
        self.save(NOW, max_calls=3)
        self.assertNotIn(TODAY.isoformat(), self.best(NOW))

    def test_another_tenant_or_adapter_is_never_mixed_in(self):
        self.save(NOW, tenant="ffffffffffff")
        self.save(NOW, adapter="fixture")
        self.assertEqual(self.best(NOW), {})

    def test_pruning_drops_what_no_day_needs(self):
        first, other = self.save(NOW), self.save(NOW, tenant="ffffffffffff")
        second = self.save(NOW + dt.timedelta(minutes=5))
        self.assertEqual(ac.prune(self.project, 90, NOW + dt.timedelta(minutes=10)), [])     # the call budget needs it
        self.assertEqual(ac.prune(self.project, 90, NOW + dt.timedelta(hours=3)), [first])
        self.assertEqual(set(ac.runs(self.project)), {second, other})
        self.assertEqual(set(ac.prune(self.project, 90, NOW + dt.timedelta(days=100))), {second, other})

    def test_days_older_than_keep_days_are_not_returned(self):
        self.save(NOW, 28)
        self.assertEqual(len(self.best(NOW, keep_days=10)), 10)


class Command(ScanProject):

    def setUp(self):
        super().setUp()
        stack = contextlib.ExitStack()
        stack.enter_context(network_blocked())
        stack.enter_context(mock.patch.dict(os.environ, {ROOT_VARIABLE: str(self.project.root), "COUNTERSIGN_OFFLINE": "1"}))
        self.addCleanup(stack.close)

    def run_main(self, *args: str, transport: FakeTransport | None = None) -> tuple[int, str, str]:
        import scan_service
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = scan_service.main(["--activity", *args], transport=transport, env=FAKE_ENV if transport else None,
                                     clock=scan.SimulatedClock())
        return code, out.getvalue(), err.getvalue()

    def settled_line(self, days: int, hours: int) -> str:
        """The line the newest saved capture should print, worked out from its own start: right at any time of day."""
        saved = ac.load(self.project, ac.runs(self.project)[0])
        at = dt.datetime.fromisoformat(saved["server_started_at"].replace("Z", "+00:00"))
        settled = sum(ac.is_settled(d, at, hours) for d in ac.days_to_read(at, days))
        return (f"Days read: {days} of {days} ({settled} settled, {days - settled} not settled: Microsoft can still add "
                f"events; settled: days ending more than {hours} hours ago)")

    def test_the_settle_time_comes_from_the_settings(self):
        support.settings_edit.set_value(self.project.settings, "activity_capture.settle_hours", 36)
        code, out, err = self.run_main()
        self.assertEqual(code, 0, out + err)
        self.assertIn(self.settled_line(3, 36), out)

    def test_a_refused_settle_time_stops_before_anything_is_read(self):
        support.settings_edit.set_value(self.project.settings, "activity_capture.settle_hours", 49)
        code, out, err = self.run_main()
        self.assertEqual((code, ac.runs(self.project)), (1, []))
        self.assertIn("stopped before anything was read", err)
        self.assertIn("activity_capture.settle_hours", err)

    def test_the_fixture_capture(self):
        code, out, err = self.run_main("--if-configured")
        self.assertEqual(code, 0, out + err)
        self.assertIn(self.settled_line(3, 2), out)
        self.assertIn("Events: 19. Items used: 6. Kinds of activity: 12", out)
        self.assertEqual(len(ac.runs(self.project)), 1)

    def test_a_live_capture_over_the_fake(self):
        self.set_adapter("powerbi_admin_api")
        code, out, err = self.run_main("--live", "--days", "28", transport=FakeTransport())
        self.assertEqual(code, 0, out + err)
        self.assertIn(self.settled_line(28, 2), out)
        self.assertIn("Calls: activityEvents 30, sign-in 1", out)
        text = (scan_store.scans_dir(self.project, scan_store.ACTIVITY_DIR) / f"{ac.runs(self.project)[0]}.json").read_text("utf-8")
        for secret in (FAKE_SECRET, FAKE_TOKEN, "made-up-1-1", "contoso.example", "203.0.113", "Sales Overview"):
            self.assertNotIn(secret, text + out + err)
        code, names, _ = self.run_main("--activity-names")
        self.assertRegex(names, r"MadeUpActivity +1  not mapped")
        self.assertRegex(names, r"ViewReport +8  viewed")
        code, shape, _ = self.run_main("--compare-fixture")
        self.assertEqual(code, 0)
        self.assertIn("activityEventEntities/UserId", shape)
        self.assertNotIn("(unlisted key)", re.sub(r"shows as \(unlisted key\)", "", shape))
        self.assertNotIn("contoso.example", shape)
        self.assertNotIn("any Fabric call", shape)

    def test_without_live_it_only_lists_the_approved_call(self):
        self.set_adapter("powerbi_admin_api")
        for args in ((), ("--dry-run", "--live"), ("--dry-run", "--days", "28")):
            fake = FakeTransport()
            code, out, _ = self.run_main(*args, transport=fake)
            self.assertEqual((code, fake.requests, ac.runs(self.project)), (0, [], []))
            self.assertRegex(out, r"GET  https://api\.powerbi\.com/v1\.0/myorg/admin/activityevents\?startDateTime='\d{4}-\d\d-\d\d"
                                  r"T00:00:00\.000Z'&endDateTime='\d{4}-\d\d-\d\dT23:59:59\.999Z'")
            self.assertIn("?continuationToken='<exactly the token the previous page returned>'", out)

    def test_the_pipeline_never_reaches_a_tenant(self):
        self.set_adapter("powerbi_admin_api")
        fake = FakeTransport()
        code, out, _ = self.run_main("--if-configured", "--live", transport=fake)
        self.assertEqual((code, fake.requests), (0, []))
        self.assertIn("run only by hand", out)

    def test_an_incomplete_capture_is_saved_and_exits_1(self):
        self.set_adapter("powerbi_admin_api")
        code, out, _ = self.run_main("--live", transport=FakeTransport(script={api.ACTIVITY_CALL: ["error_503"] * 4}))
        self.assertEqual(code, 1)
        self.assertIn("INCOMPLETE", out)
        self.assertIn("never shown as zero use", out)
        self.assertEqual(len(ac.runs(self.project)), 1)

    def test_a_refusal_saves_nothing(self):
        self.set_adapter("powerbi_admin_api")
        code, _, err = self.run_main("--live", transport=FakeTransport(script={api.ACTIVITY_CALL: ["error_403"]}))
        self.assertEqual((code, ac.runs(self.project)), (1, []))
        self.assertIn("Nothing was saved", err)

    def test_options_that_do_not_belong_are_refused(self):
        for args in (("--tenant",), ("--rules",), ("--changed",), ("--days", "0"), ("--days", "29"), ("--no-users",)):
            with self.subTest(args=args):
                self.assertEqual(self.run_main(*args)[0], 1)
        import scan_service
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(scan_service.main(["--days", "3"]), 1)

    def test_list_show_and_adapter_none(self):
        self.assertIn("No saved activity captures", self.run_main("--list")[1])
        self.assertEqual(self.run_main("--activity-names")[0], 1)
        self.run_main()
        run_id = ac.runs(self.project)[0]
        self.assertIn(f"{run_id}  complete  3 of 3 days read", self.run_main("--list")[1])
        self.assertIn("Events: 19", self.run_main("--show", run_id[-6:])[1])
        self.set_adapter("none")
        self.assertEqual((self.run_main()[0], self.run_main("--if-configured")[0]), (1, 0))


class Settings(unittest.TestCase):

    def test_limits_and_the_same_block_in_the_demo_and_the_template(self):
        import yaml
        demo, template = (yaml.safe_load((support.ROOT / "governance" / f).read_text(encoding="utf-8"))["activity_capture"]
                          for f in ("organization.yml", "templates/organization.yml"))
        self.assertEqual(demo, template)
        self.assertEqual(demo, {"days": 3, "max_calls": 100, "settle_hours": 2, "keep_days": 90})
        for key, bad in (("days", 0), ("days", 29), ("max_calls", 181), ("keep_days", 401)):
            self.assertTrue(value_problems(f"activity_capture.{key}", bad))

    def test_settle_hours_is_a_whole_number_from_1_to_48(self):
        for good in (1, 2, 48):
            self.assertFalse(value_problems("activity_capture.settle_hours", good))
        for bad in (0, 49, -1, 2.5, "2", True, None):
            self.assertTrue(value_problems("activity_capture.settle_hours", bad), bad)

    def test_every_field_in_the_made_up_log_is_a_listed_word(self):
        words = scan_shape.load_vocabulary()
        shapes = scan_shape.shape(LOG["answers"], words)
        self.assertFalse([p for p in shapes if scan_shape.UNLISTED in p])
        self.assertEqual(RESPONSES["activityEvents_200"]["body_from"], "activity/activityevents.json")


if __name__ == "__main__":
    unittest.main()
