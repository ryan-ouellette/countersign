"""Changed-only Power BI Service scans (Connectors C2, commit 3): which runs build on which, the merge, moved items,
stale workspaces, every fallback to a full scan, the lock and the command. No network: the fixture, a small made-up
tenant in this file, and the fake transport for the real client."""

from __future__ import annotations

import contextlib
import copy
import datetime as dt
import io
import json
import os
import time
import unittest
from unittest import mock

from tests import support  # noqa: F401  (puts scripts/ on the path)
from tests.fake_powerbi import FAKE_ENV, FakeTransport, network_blocked
from tests.support import ROOT, ScanProject

from countersign_core import scan_changed as sc
from countersign_core import scan_store
from countersign_core import service_scan as scan
from countersign_core.project import ROOT_VARIABLE

ALL_ON = {o: True for o in scan.OPTIONS}
FILTERS_ON = {f: True for f in scan.WORKSPACE_FILTERS}
T0 = dt.datetime(2026, 12, 14, 10, 0, 0, tzinfo=dt.timezone.utc)
FIXTURE = ROOT / scan.FIXTURE_DIR
SALES, FINANCE, MARKETING = (f"00000000-0000-4000-8000-00000000010{i}" for i in (1, 2, 3))


def minutes(n: float) -> dt.timedelta:
    return dt.timedelta(minutes=n)


def named(snapshot: dict, run_id: str) -> dict:
    """What scan_store.save does to a record, without a project: give it its run ID."""
    out = copy.deepcopy(snapshot)
    out["run_id"] = run_id
    scan_store._name_this_run(out, run_id)
    return out


# ---------------------------------------------------------------- a small made-up tenant that can change

def workspace(wid: str, *datasets: str, reports: tuple[str, ...] = (), source: str | None = None) -> dict:
    usage = [{"datasourceInstanceId": source}] if source else []
    return {"id": wid, "name": f"Workspace {wid[-3:]}", "type": "Workspace", "state": "Active",
            "users": [{"displayName": "Avery Example", "principalType": "User", "groupUserAccessRight": "Admin"}],
            "datasets": [{"id": d, "name": f"Model {d}", "configuredBy": "avery.example", "tables": [],
                          "datasourceUsages": usage} for d in datasets],
            "reports": [{"id": r, "name": f"Report {r}"} for r in reports]}


class Tenant:
    """A stand-in tenant: change it between runs. Answers like the fixture (modifiedSince window, Microsoft's time)."""
    name, stand_in = "fixture", True

    def __init__(self, now: dt.datetime):
        self.time = now
        self.workspaces: dict[str, dict] = {}
        self.changed_at: dict[str, dt.datetime] = {}
        self.sources: list[dict] = []
        self.extra_parts: dict = {}
        self.fail: set[str] = set()               # workspaces whose batch fails
        self.server_started_at: str | None = None
        self.calls: list[tuple] = []

    # ---- changing it
    def put(self, w: dict) -> None:
        self.workspaces[w["id"]] = w
        self.changed_at[w["id"]] = self.time

    def remove(self, wid: str) -> None:
        self.workspaces.pop(wid)

    def scanner(self) -> "Tenant":
        """A fresh run against this tenant (a new sign-in)."""
        self.server_started_at = None
        self.calls = []
        return self

    # ---- the Scanner interface
    def tenant_key(self) -> str:
        return scan.tenant_key_of("tenant.example")

    def server_now(self) -> dt.datetime:
        return self.time

    def modified_workspaces(self, exclude_personal, exclude_inactive, since=None):
        if self.server_started_at is None:
            self.server_started_at = scan.iso(self.time)
        self.calls.append(("modified", since))
        if since is None:
            return list(self.workspaces)
        if not self.time - scan.SINCE_OLDEST <= since <= self.time - scan.SINCE_NEWEST:
            raise scan.ScanStopped("outside the window")
        return [i for i in self.workspaces if self.changed_at[i] > since]

    def request_scan(self, ids, options):
        self.calls.append(("getInfo", list(ids)))
        if self.fail & set(ids):
            raise scan.ScanError("the batch failed", "server_error")
        return json.dumps(ids)

    def scan_status(self, scan_id):
        return scan.SUCCEEDED

    def scan_result(self, scan_id):
        ids = json.loads(scan_id)
        found = [copy.deepcopy(self.workspaces[i]) for i in ids if i in self.workspaces]
        used = {u["datasourceInstanceId"] for w in found for d in w["datasets"] for u in d["datasourceUsages"]}
        return {"workspaces": found, "datasourceInstances": [copy.deepcopy(s) for s in self.sources
                                                             if s["datasourceId"] in used],
                **copy.deepcopy(self.extra_parts)}

    def scanned(self) -> list[str]:
        return [i for name, ids in self.calls if name == "getInfo" for i in ids]


W1, W2, W3, W4 = (f"00000000-0000-4000-8000-00000000020{i}" for i in (1, 2, 3, 4))


def small_tenant() -> Tenant:
    """Three workspaces last changed a day before the full scan at T0."""
    t = Tenant(T0 - dt.timedelta(days=1))
    t.sources = [{"datasourceId": s, "datasourceType": "Sql", "connectionDetails": {"server": f"{s}.example"}}
                 for s in ("src-a", "src-b", "src-shared", "src-unused")]
    t.put(workspace(W1, "d1", reports=("r1",), source="src-a"))
    t.put(workspace(W2, "d2", source="src-shared"))
    t.put(workspace(W3, "d3", source="src-shared"))
    t.time = T0
    return t


def full(t: Tenant, run_id: str = "R1") -> dict:
    return named(scan.run_scan(t.scanner(), ALL_ON, FILTERS_ON), run_id)


def changed(t: Tenant, base: dict, run_id: str, every: int = 24):
    out = sc.run_changed(t.scanner(), base, ALL_ON, FILTERS_ON, full_every_hours=every)
    return out if isinstance(out, sc.Decision) else named(out, run_id)


def ids_of(snapshot: dict) -> list[str]:
    return [w["id"] for w in snapshot["result"]["workspaces"]]


# ---------------------------------------------------------------- the fixture timeline

class FixtureTimeline(unittest.TestCase):

    def fixture(self, at: dt.datetime) -> scan.FixtureScanner:
        return scan.FixtureScanner(FIXTURE, now=lambda: at)

    def test_a_changed_run_scans_only_what_changed_and_matches_a_full_scan(self):
        base = named(scan.run_scan(self.fixture(T0), ALL_ON, FILTERS_ON), "R1")
        fx = self.fixture(T0 + dt.timedelta(hours=2))
        snap = named(sc.run_changed(fx, base, ALL_ON, FILTERS_ON, full_every_hours=24), "R2")
        self.assertEqual((snap["kind"], snap["built_from"], snap["full_scan_run"]), ("changed", "R1", "R1"))
        self.assertEqual(snap["modified_since"], "2026-12-14T09:30:00Z")        # base's start less 30 minutes
        self.assertEqual([c[1][0] for c in fx.calls if c[0] == "getInfo"], [[FINANCE]])
        again = scan.run_scan(self.fixture(T0 + dt.timedelta(hours=2)), ALL_ON, FILTERS_ON)
        self.assertEqual(snap["counts"], again["counts"])
        self.assertEqual(scan.content_fingerprint(snap), scan.content_fingerprint(again))
        self.assertTrue(snap["complete"])
        self.assertEqual(snap["freshness"][FINANCE]["scanned_in"], "R2")
        self.assertEqual(snap["freshness"][SALES], {"scanned_in": "R1", "scanned_at": "2026-12-14T10:00:00Z",
                                                    "stale": False})

    def test_nothing_to_do_yet_makes_no_call(self):
        base = named(scan.run_scan(self.fixture(T0), ALL_ON, FILTERS_ON), "R1")
        fx = self.fixture(T0 + minutes(29))
        out = sc.run_changed(fx, base, ALL_ON, FILTERS_ON, full_every_hours=24)
        self.assertIsInstance(out, sc.Decision)
        self.assertEqual(out.kind, sc.WAIT)
        self.assertIn("Nothing to do yet", out.reason)
        self.assertIn("10:30 UTC", out.reason)
        self.assertEqual(fx.calls, [])


# ---------------------------------------------------------------- the merge

class Merge(unittest.TestCase):

    def setUp(self):
        self.t = small_tenant()
        self.base = full(self.t)

    def later(self, hours: float = 2) -> None:
        self.t.time += dt.timedelta(hours=hours)

    def test_untouched_workspaces_are_kept_exactly(self):
        self.later(1)
        self.t.put(workspace(W1, "d1", "d1b", reports=("r1",), source="src-a"))
        self.later(1)
        snap = changed(self.t, self.base, "R2")
        self.assertEqual(self.t.scanned(), [W1])
        before = {w["id"]: w for w in self.base["result"]["workspaces"]}
        after = {w["id"]: w for w in snap["result"]["workspaces"]}
        self.assertEqual(after[W2], before[W2])
        self.assertEqual(after[W3], before[W3])
        self.assertEqual([d["id"] for d in after[W1]["datasets"]], ["d1", "d1b"])   # replaced whole
        self.assertEqual(ids_of(snap), [W1, W2, W3])                                  # the base's order

    def test_nothing_changed_means_no_scan_and_the_same_content(self):
        self.later()
        snap = changed(self.t, self.base, "R2")
        self.assertEqual(self.t.scanned(), [])
        self.assertTrue(snap["complete"])
        self.assertEqual(scan.content_fingerprint(snap), scan.content_fingerprint(self.base))
        self.assertEqual(snap["changes"]["rescanned"], 0)
        self.assertEqual(snap["changes"]["kept"], 3)

    def test_a_new_workspace_is_scanned_even_if_not_reported_changed(self):
        self.t.put(workspace(W4, "d4"))
        self.t.changed_at[W4] = T0 - dt.timedelta(days=60)          # Microsoft didn't list it as changed
        self.later()
        snap = changed(self.t, self.base, "R2")
        self.assertEqual(self.t.scanned(), [W4])
        self.assertEqual(ids_of(snap), [W1, W2, W3, W4])
        self.assertEqual(snap["changes"]["new"], 1)
        self.assertEqual(snap["freshness"][W4]["scanned_in"], "R2")

    def test_a_removed_workspace_is_dropped_with_the_data_sources_only_it_used(self):
        self.t.remove(W1)
        self.t.remove(W2)
        self.later()
        snap = changed(self.t, self.base, "R2")
        self.assertEqual(ids_of(snap), [W3])
        self.assertNotIn(W1, snap["freshness"])
        sources = [d["datasourceId"] for d in snap["result"]["datasourceInstances"]]
        self.assertNotIn("src-a", sources)               # only the dropped workspace used it
        self.assertIn("src-shared", sources)             # still used by W3
        self.assertEqual(snap["changes"]["dropped_ids"], [W1, W2])
        self.assertEqual(snap["counts"]["workspaces"], 1)

    def test_data_sources_never_referenced_stay(self):
        base = copy.deepcopy(self.base)
        base["result"]["datasourceInstances"].append({"datasourceId": "src-unused", "datasourceType": "Sql"})
        self.t.remove(W1)
        self.later()
        snap = changed(self.t, base, "R2")
        self.assertIn("src-unused", [d["datasourceId"] for d in snap["result"]["datasourceInstances"]])

    def test_a_workspace_that_changes_twice(self):
        self.later(1)
        self.t.put(workspace(W2, "d2", "d2b", source="src-shared"))
        self.later(1)
        r2 = changed(self.t, self.base, "R2")
        self.later(1)
        self.t.put(workspace(W2, "d2c", source="src-b"))
        self.later(1)
        r3 = changed(self.t, r2, "R3")
        self.assertEqual(self.t.scanned(), [W2])
        w2 = next(w for w in r3["result"]["workspaces"] if w["id"] == W2)
        self.assertEqual([d["id"] for d in w2["datasets"]], ["d2c"])
        self.assertEqual((r3["built_from"], r3["full_scan_run"]), ("R2", "R1"))
        self.assertEqual(r3["freshness"][W2]["scanned_in"], "R3")
        self.assertEqual(r3["freshness"][W1]["scanned_in"], "R1")
        self.assertIn("src-b", [d["datasourceId"] for d in r3["result"]["datasourceInstances"]])
        self.assertIn("src-shared", [d["datasourceId"] for d in r3["result"]["datasourceInstances"]])

    def test_two_runs_in_one_hour(self):
        self.later(2)
        r2 = changed(self.t, self.base, "R2")
        self.t.time += minutes(20)
        wait = changed(self.t, r2, "R3")
        self.assertIsInstance(wait, sc.Decision)
        self.assertEqual(self.t.calls, [])
        self.t.time += minutes(20)
        r3 = changed(self.t, r2, "R3")
        self.assertEqual(r3["modified_since"], scan.iso(T0 + dt.timedelta(hours=2) - minutes(30)))

    def test_people_stay_restricted_in_a_merged_snapshot(self):
        self.later(1)
        self.t.put(workspace(W1, "d1", reports=("r1",), source="src-a"))
        self.later(1)
        snap = changed(self.t, self.base, "R2")
        patterns = scan.identity_patterns()
        for audience in ("public", "internal", "confidential"):
            levels = {p: lvl for p, _, lvl in scan.pieces(snap["result"], audience, patterns)
                      if p.endswith(("users/displayName", "configuredBy"))}
            self.assertTrue(levels)
            self.assertEqual(set(levels.values()), {scan.RESTRICTED})


class MovedItems(unittest.TestCase):

    def setUp(self):
        self.t = small_tenant()
        self.base = full(self.t)
        self.t.time += dt.timedelta(hours=1)
        self.t.put(workspace(W2, "d2", reports=("r1",), source="src-shared"))   # r1 moved from W1 to W2
        self.t.workspaces[W1]["reports"] = []                                       # W1 not reported as changed
        self.t.time += dt.timedelta(hours=1)

    def test_a_moved_item_gets_one_more_round(self):
        snap = changed(self.t, self.base, "R2")
        self.assertEqual(self.t.scanned(), [W2, W1])
        self.assertEqual(sc.moved_items(snap["result"]["workspaces"]), {})
        self.assertTrue(snap["complete"])
        self.assertEqual([b["batch"] for b in snap["batches"]], [1, 2])

    def test_a_moved_item_that_cant_be_resolved_is_stale(self):
        self.t.fail = {W1}
        snap = changed(self.t, self.base, "R2")
        self.assertTrue(snap["freshness"][W1]["stale"])
        self.assertFalse(snap["complete"])
        self.assertFalse(scan.service_access(snap, "fixture").available)


class Stale(unittest.TestCase):

    def setUp(self):
        self.t = small_tenant()
        self.base = full(self.t)
        self.t.time += dt.timedelta(hours=1)
        self.t.put(workspace(W2, "d2", "d2b", source="src-shared"))
        self.t.time += dt.timedelta(hours=1)
        self.t.fail = {W2}
        self.snap = changed(self.t, self.base, "R2")

    def test_a_failed_rescan_keeps_the_old_copy_marked_stale(self):
        old = next(w for w in self.base["result"]["workspaces"] if w["id"] == W2)
        kept = next(w for w in self.snap["result"]["workspaces"] if w["id"] == W2)
        self.assertEqual(kept, old)
        fresh = self.snap["freshness"][W2]
        self.assertEqual((fresh["stale"], fresh["scanned_in"]), (True, "R1"))
        self.assertIn("the batch failed", fresh["reason"])

    def test_stale_is_never_shown_as_fresh(self):
        self.assertFalse(self.snap["complete"])
        self.assertEqual(self.snap["parts"]["workspaces"]["status"], scan.PARTIAL)
        self.assertIn("stale", self.snap["parts"]["workspaces"]["reason"])
        self.assertEqual(scan.service_access(self.snap, "fixture").available, frozenset())
        self.assertTrue(sc.stale_lines(self.snap)[0].startswith("Stale: 1 workspace couldn't be rescanned"))

    def test_the_next_run_rescans_a_stale_workspace_even_if_unchanged(self):
        self.t.fail = set()
        self.t.time += dt.timedelta(hours=1)
        r3 = changed(self.t, self.snap, "R3")
        self.assertEqual(self.t.scanned(), [W2])
        self.assertFalse(r3["freshness"][W2]["stale"])
        self.assertTrue(r3["complete"])
        self.assertEqual(r3["changes"]["stale_before"], 1)

    def test_a_new_workspace_that_failed_is_missing(self):
        self.t.fail = {W4}
        self.t.put(workspace(W4, "d4"))
        self.t.time += dt.timedelta(hours=1)
        r3 = changed(self.t, self.snap, "R3")
        self.assertNotIn(W4, ids_of(r3))
        self.assertEqual(r3["missing_workspaces"], 1)
        self.assertFalse(r3["complete"])


# ---------------------------------------------------------------- every fallback to a full scan

class Fallbacks(unittest.TestCase):

    def setUp(self):
        self.t = small_tenant()
        self.base = full(self.t)
        self.t.time += dt.timedelta(hours=2)

    def assert_full(self, snap, words: str):
        self.assertEqual(snap["kind"], "full", snap.get("kind_reason"))
        self.assertIn(words, snap["kind_reason"])
        self.assertEqual(snap["full_scan_run"], snap["run_id"])
        self.assertEqual([c for c in self.t.calls if c[0] == "modified"], [("modified", None)])   # one list call
        self.assertEqual(sorted(self.t.scanned()), sorted(self.t.workspaces))

    def test_no_base(self):
        self.assert_full(changed(self.t, None, "R2"), "No earlier scan")

    def test_find_base_skips_format_1_other_tenants_and_other_adapters(self):
        key = self.t.tenant_key()
        old = {**self.base, "scan_format": 1, "tenant_key": None}
        other = {**self.base, "tenant_key": "0" * 12}
        real = {**self.base, "adapter": "powerbi_admin_api"}
        self.assertIsNone(sc.find_base([old, other, real], "fixture", key))
        self.assertIs(sc.find_base([old, other, real, self.base], "fixture", key), self.base)
        self.assertIn("another tenant", sc.unusable_because(other, "fixture", key))
        self.assertIn("before changed-only", sc.unusable_because(old, "fixture", key))

    def test_due(self):
        self.t.time = T0 + dt.timedelta(hours=24)
        self.assert_full(changed(self.t, self.base, "R2", every=24), "A full scan is due")

    def test_due_counts_from_the_last_full_scan_not_the_last_run(self):
        r2 = changed(self.t, self.base, "R2", every=3)
        self.assertEqual(r2["kind"], "changed")
        self.t.time += dt.timedelta(hours=1)                         # 3 hours after R1, 1 after R2
        self.assert_full(changed(self.t, r2, "R3", every=3), "A full scan is due")

    def test_too_old(self):
        self.t.time = T0 + dt.timedelta(days=29, hours=23)
        self.assert_full(changed(self.t, self.base, "R2", every=720), "days old")

    def test_just_inside_the_window_is_still_changed(self):
        self.t.time = T0 + dt.timedelta(days=29, hours=22)
        self.assertEqual(changed(self.t, self.base, "R2", every=720)["kind"], "changed")
        self.assertEqual(sc.TOO_OLD, dt.timedelta(days=29, hours=23))

    def test_options_differ(self):
        out = named(sc.run_changed(self.t.scanner(), self.base, {**ALL_ON, "artifact_users": False}, FILTERS_ON,
                                   full_every_hours=24), "R2")
        self.assertEqual(out["kind"], "full")
        self.assertIn("options or workspace filters changed", out["kind_reason"])

    def test_no_microsofts_time(self):
        local = self.t.time
        with mock.patch.object(Tenant, "server_now", lambda self: None):
            snap = sc.run_changed(self.t.scanner(), self.base, ALL_ON, FILTERS_ON, full_every_hours=24,
                                  local_now=lambda: local)
        self.assert_full(named(snap, "R2"), "no readable Date")

    def test_an_unknown_top_level_part_makes_the_next_run_full(self):
        self.t.extra_parts = {"somethingNew": []}
        self.t.put(workspace(W1, "d1", reports=("r1",), source="src-a"))
        self.t.time += dt.timedelta(hours=1)
        r2 = changed(self.t, self.base, "R2")
        self.assertFalse(r2["complete"])
        self.assertIn("somethingNew", r2["needs_full"])
        self.t.extra_parts = {}
        self.t.time += dt.timedelta(hours=1)
        self.assert_full(changed(self.t, r2, "R3"), "asked for a full scan next")


class UnknownParts(unittest.TestCase):

    def test_an_unknown_top_level_part_is_kept_and_restricted_for_every_audience(self):
        t = small_tenant()
        t.extra_parts = {"somethingNew": [{"name": "Plain words", "inner": {"note": "More words"}}]}
        saved = full(t)
        self.assertIn("somethingNew", saved["result"])
        for level in ("public", "internal", "confidential"):
            found = [lvl for p, _, lvl in scan.pieces(saved["result"], level, scan.identity_patterns())
                     if p.startswith("somethingNew")]
            self.assertEqual(found, [scan.RESTRICTED, scan.RESTRICTED])

    def test_known_parts_are_what_the_merge_handles(self):
        self.assertEqual(sc.MERGED_PARTS, scan.KNOWN_PARTS)


# ---------------------------------------------------------------- the command, the lock and the real client

class Command(ScanProject):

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

    def test_changed_with_the_fixture(self):
        code, out, err = self.run_main("--changed")
        self.assertEqual(code, 0, err)
        self.assertIn("No earlier scan of this tenant", out)
        self.assertIn("Kind: Full scan", out)
        code, out, err = self.run_main("--changed")                  # straight after: nothing to do yet
        self.assertEqual(code, 0, err)
        self.assertIn("Nothing to do yet", out)
        self.assertEqual(len(scan_store.runs(self.project)), 1)

    def test_changed_refuses_turned_off_options(self):
        code, _, err = self.run_main("--changed", "--no-users")
        self.assertEqual(code, 1)
        self.assertIn("--changed can't be used with --no-users", err)
        self.assertFalse(scan_store.scans_dir(self.project).exists())

    def test_changed_dry_run_saves_nothing(self):
        code, out, _ = self.run_main("--changed", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("changed-only: nothing will be read or saved", out)
        self.assertIn("It would run a full scan: No earlier scan", out)
        self.assertNotIn("modifiedSince", out)
        self.assertFalse(scan_store.scans_dir(self.project).exists())

    def test_fixture_dry_run_lists_the_changed_since_question_or_says_nothing_would_be_asked(self):
        self.assertEqual(self.run_main()[0], 0)                       # a full fixture scan, started just now
        code, out, _ = self.run_main("--changed", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("Nothing would be asked: Nothing to do yet", out)
        self.assertNotIn("It would ask", out)
        later = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)
        with mock.patch.object(scan, "utc_now", return_value=later):
            code, out, _ = self.run_main("--changed", "--dry-run")
        self.assertEqual(code, 0)
        listing = out.split("It would ask, in order", 1)[1]
        self.assertIn("(today's list)", listing)
        self.assertIn("list changed workspaces  the same, plus modifiedSince=", listing)
        self.assertIn("only for workspaces changed, new or stale", listing)

    def test_real_dry_run_lists_modified_since_in_the_call_list(self):
        self.set_adapter("powerbi_admin_api")
        code, out, _ = self.run_main("--changed", "--dry-run", transport=FakeTransport())
        self.assertEqual(code, 0)
        self.assertIn("It would run a full scan: No earlier scan", out)    # full: no modifiedSince line
        self.assertNotIn("modifiedSince", out)
        start = dt.datetime.now(dt.timezone.utc).replace(microsecond=0) - dt.timedelta(hours=3)
        self.assertEqual(self.run_main("--live", transport=FakeTransport(server_time=start))[0], 0)
        fake = FakeTransport()
        code, out, _ = self.run_main("--changed", "--dry-run", transport=fake)
        self.assertEqual(code, 0)
        self.assertEqual(fake.requests, [])
        calls = out.split("Would call, in order:", 1)[1].split("Budget per hour", 1)[0]
        since = (start - dt.timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S.0000000Z")
        self.assertEqual(calls.count("workspaces/modified"), 2)
        self.assertIn(f"plus modifiedSince={since}", calls)
        self.assertIn("Base: ", out)
        self.assertNotIn("With --changed", out)
        with mock.patch.object(scan, "utc_now", return_value=start + dt.timedelta(minutes=10)):
            code, out, _ = self.run_main("--changed", "--dry-run", transport=FakeTransport())
        self.assertIn("No call would be made: Nothing to do yet", out)
        self.assertNotIn("Would call", out)

    def test_a_live_changed_run_uses_microsofts_time(self):
        self.set_adapter("powerbi_admin_api")
        start = dt.datetime.now(dt.timezone.utc).replace(microsecond=0) - dt.timedelta(hours=3)   # our clock is real
        code, out, err = self.run_main("--live", transport=FakeTransport(server_time=start))
        self.assertEqual(code, 0, out + err)
        fake = FakeTransport(server_time=start + dt.timedelta(hours=2), script={"modified": ["ok", "error_429_retry_after"]})
        code, out, err = self.run_main("--changed", "--live", transport=fake)
        self.assertEqual(code, 0, out + err)
        asked = [r.url for r in fake.requests if FakeTransport.identify(r) == "modified"]
        since = (start - dt.timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%S.0000000Z")
        self.assertTrue(any(f"modifiedSince={since}" in u for u in asked), asked)
        self.assertEqual(len(asked), 3)                               # the list, then the 429 and its retry
        saved = next(s for s in map(lambda r: scan_store.load(self.project, r), scan_store.runs(self.project))
                     if s["kind"] == "changed")                    # both runs started in the same second here
        self.assertEqual((saved["kind"], saved["server_started_at"]),
                         ("changed", scan.iso(start + dt.timedelta(hours=2))))
        self.assertEqual(saved["changes"]["rescanned_ids"], [FINANCE])
        self.assertIn("Changes: 3 workspaces listed, 1 changed", out)
        self.assertFalse((scan_store.scans_dir(self.project) / scan_store.LOCK_FILE).exists())

    def test_a_held_lock_stops_a_real_run_before_any_call(self):
        self.set_adapter("powerbi_admin_api")
        folder = scan_store.scans_dir(self.project)
        folder.mkdir(parents=True)
        (folder / scan_store.LOCK_FILE).write_text("running", encoding="utf-8")
        fake = FakeTransport(server_time=T0)
        code, _, err = self.run_main("--changed", "--live", transport=fake)
        self.assertEqual(code, 1)
        self.assertIn("another scan is running", err)
        self.assertEqual(fake.requests, [])

    def test_a_lock_left_by_a_crash_is_taken_over(self):
        folder = scan_store.scans_dir(self.project)
        folder.mkdir(parents=True)
        lock = folder / scan_store.LOCK_FILE
        lock.write_text("running", encoding="utf-8")
        old = time.time() - scan_store.LOCK_STALE_SECONDS - 60
        os.utime(lock, (old, old))
        with scan_store.run_lock(self.project):
            self.assertTrue(lock.exists())
        self.assertFalse(lock.exists())

    def test_the_lock_is_released_when_the_run_fails(self):
        with self.assertRaises(RuntimeError):
            with scan_store.run_lock(self.project):
                raise RuntimeError("boom")
        self.assertFalse((scan_store.scans_dir(self.project) / scan_store.LOCK_FILE).exists())

    def test_the_status_screen_shows_kind_changes_and_stale(self):
        from countersign_core.status import _service_scan
        t = small_tenant()
        base = full(t)
        t.time += dt.timedelta(hours=1)
        t.put(workspace(W2, "d2", "d2b", source="src-shared"))
        t.time += dt.timedelta(hours=1)
        t.fail = {W2}
        scan_store.save(self.project, sc.run_changed(t.scanner(), base, ALL_ON, FILTERS_ON, full_every_hours=24))
        section = _service_scan(self.project)
        self.assertTrue(section.kind_line.startswith("Changed-only, built from R1"))
        self.assertIn("1 changed", section.changes_line)
        self.assertEqual(len(section.stale_lines), 1)
        self.assertFalse(section.complete)
        self.assertIn("incomplete", section.headline)

    def test_a_full_scan_says_so(self):
        from countersign_core.status import _service_scan
        self.assertEqual(self.run_main()[0], 0)
        section = _service_scan(self.project)
        self.assertEqual((section.kind_line, section.changes_line, section.stale_lines), ("Full scan", None, []))


if __name__ == "__main__":
    unittest.main()
