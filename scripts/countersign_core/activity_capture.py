"""The activity capture (lineage step L1, commit 1): how often each Power BI item was used, from Microsoft's activity log.
Counts only. Read only, saved in the git-ignored scans/activity/, never in the ledger, never sent to AI.

Every event in the log names a person. So each page is counted in memory and dropped: only the fields in READ_FIELDS are
ever looked at, and none of them is a person. A field Microsoft adds later is never read, so it can't be saved.

    FixtureActivity        the made-up log in fixtures/powerbi_service/contoso/activity/ (no network)
    count_events(...)      one page into a day's counts: by item, model, app and activity name
    run_capture(...)       sign in, then read whole UTC days, oldest first. A day that couldn't be read is "missing" with
                           its reason, a day cut short is "partial"; neither ever counts as complete or as zero
    save, runs, load       scans/activity/RUN_ID.json (scan_store.save_capture)
    best_days(...)         each day once, from its best capture (complete before partial, then newest), so overlapping
                           captures never count twice
    prune(...)             a capture goes when no day in the last keep_days needs it
    summary_lines(saved)   what scan_service.py --activity prints; activity_names_lines for --activity-names

A day is "settled" activity_capture.settle_hours after it ends: until then Microsoft can still add events. Each capture
saves the hours it was judged by. The real client is
scripts/powerbi_admin_api.py; scan_service.py builds it. Nothing here imports a network library, the AI gateway or the
MCP server.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from . import scan_store
from .project import Project
from .service_scan import FIXTURE_DIR, FIXTURE_TENANT, IdentityPatterns, Refused, ScanError, iso, tenant_key_of, utc_now

CAPTURE_FORMAT = 1
ACTIVITY_DIR = scan_store.ACTIVITY_DIR
FIXTURE_ACTIVITY_FILE = FIXTURE_DIR / "activity" / "activityevents.json"
PRESENT, PARTIAL, MISSING = "present", "partial", "missing"
MAX_DAYS = 28                                 # Microsoft's window: today and the 27 days before it
UNSAVED_SETTLE_HOURS = 24                     # what a capture saved before settle_hours was a setting was judged by
KEEP_RECENT = dt.timedelta(hours=2)           # a capture this new is never pruned: the hourly call budget reads its calls
CALL_NAME = "activityEvents"

# The only fields of an event that are ever read. None names a person, an address, a browser or an item.
READ_FIELDS = ("Activity", "Operation", "ReportId", "AppReportId", "DashboardId", "DatasetId", "AppId", "ArtifactId",
               "ArtifactKind")
ARTIFACT_KINDS = {"report": "report", "dashboard": "dashboard", "dataset": "model", "semanticmodel": "model",
                  "model": "model", "app": "app"}
ACTIVITY_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]{0,79}\Z")
ITEM_ID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\Z")
NO_ITEM, BAD_NAME, BAD_ID = "no item", "name not usable", "ID not usable"
LEFT_OUT = (NO_ITEM, BAD_NAME, BAD_ID)

# What each activity means as use (docs/plans/lineage.md, 2.4). Names from Microsoft's operation list, read 2026-12-23 and
# 2026-12-24, GetCapacitiesAsAdmin apart: it isn't on the list, but it is the name of the call the tenant capture makes. A
# name the list doesn't explain stays "not mapped".
NOT_MAPPED = "not mapped"
USE_KINDS = {
    "viewed": ("ViewReport", "ViewDashboard", "ViewTile"),
    "exported or printed": ("ExportReport", "ExportArtifact", "ExportArtifactDownload", "ExportTile", "PrintReport",
                            "PrintDashboard", "DownloadReport"),
    "Excel": ("AnalyzeInExcel", "AnalyzeInExcelReport", "AnalyzeInExcelDataset"),
    "outside tool": ("AnalyzedByExternalApplication", "ConnectFromExternalApplication"),
    "subscription": ("CreateEmailSubscription", "RunEmailSubscription"),
    "shared (access, not use)": ("ShareReport", "ShareDashboard", "ShareDataset"),
    "app (access, not use)": ("InstallApp",),
    "Copilot": ("CopilotInteraction",),
    "admin read (not use)": ("GetWorkspacesInfoAPI", "GetWorkspacesInfoResult", "ExportActivityEvents",
                             "GetAppsAsAdmin", "GetAppUsersAsAdmin", "GetAlmPipelinesAsAdmin", "GetCapacitiesAsAdmin",
                             "GetModifiedWorkspacesAPI", "GetTenantSettingsViaAdminApi"),
    "looked up (not use)": ("DeterminePrincipalCanShareDatasource", "GetAllGatewayClusterDatasources",
                            "GetCloudSupportedDatasources", "GetDatasourceDetailsWithCredentialsAsync",
                            "GetFolderFirewallRules", "GetGatewayClusters", "GetGatewayRegions", "GetPowerBIDataModel",
                            "GetPowerBIDataModelDiagramLayouts", "GetSnapshots"),
    "made or changed (not use)": (
        "AddUsersToGatewayClusterDatasource", "ApplyChangeToPowerBIModel", "AssignWorkspaceToAlmPipeline",
        "BindMonikersToDatasources", "ChangeCapacityState", "CopyReport", "CreateAlmPipeline", "CreateApp",
        "CreateCloudDatasource", "CreateCloudDatasourceFromKindPath", "CreateDataset", "CreateFolder", "CreateReport",
        "DeleteAlmPipeline", "DeleteDataset", "DeleteFolder", "DeleteGatewayClusterDatasource", "DeleteReport",
        "EditDatasetProperties", "EditReport", "Import", "MigrateWorkspaceIntoCapacity", "OptInForPPUTrial",
        "OptInForProTrial", "RefreshDataset", "RenameReport", "UnassignWorkspaceFromAlmPipeline", "UnpublishApp",
        "UpdateApp", "UpdateDataset", "UpdateDiscoverableModelSettings", "UpdateFolder", "UpdateFolderAccess",
        "UpdatedAdminFeatureSwitch"),
}
KIND_OF = {name.lower(): kind for kind, names in USE_KINDS.items() for name in names}


def kind_of(activity: str) -> str:
    """The kind of use an activity name stands for, or "not mapped". Microsoft's own samples differ in case."""
    return KIND_OF.get(activity.lower(), NOT_MAPPED)


# ---------------------------------------------------------------- counting one page

class DayCount:
    """One day's counts, built up page by page. Holds IDs, activity names and numbers, never an event."""

    def __init__(self) -> None:
        self.pages = self.events = 0
        self.items: dict[tuple, int] = {}
        self.activities: dict[str, int] = {}
        self.left_out = {reason: 0 for reason in LEFT_OUT}


def _read(event: Any) -> dict[str, str]:
    """The text values of READ_FIELDS in one event; everything else is never looked at."""
    if not isinstance(event, dict):
        return {}
    return {name: event[name].strip() for name in READ_FIELDS if isinstance(event.get(name), str) and event[name].strip()}


def count_events(day: DayCount, events: Iterable[Any], patterns: IdentityPatterns) -> None:
    """Count one page of events. An activity name is kept only if it is a plain word no identity pattern matches; an ID
    only if it is a GUID. What can't be used is counted by reason, never shown."""
    day.pages += 1
    for event in events:
        day.events += 1
        read = _read(event)
        activity = read.get("Activity") or read.get("Operation") or ""
        if not ACTIVITY_NAME.match(activity) or patterns.found_in(activity):
            day.left_out[BAD_NAME] += 1
            continue
        day.activities[activity] = day.activities.get(activity, 0) + 1
        ids: dict[str, str] = {}
        bad = False

        def take(kind: str, field: str) -> None:
            nonlocal bad
            value = read.get(field)
            if value is None or kind in ids:
                return
            if ITEM_ID.match(value):
                ids[kind] = value.lower()
            else:
                bad = True

        take("report", "ReportId")
        take("report", "AppReportId")                 # an app's copy, only when the report itself isn't named
        take("dashboard", "DashboardId")
        take("model", "DatasetId")
        take("app", "AppId")
        artifact = ARTIFACT_KINDS.get(re.sub(r"[^a-z]", "", read.get("ArtifactKind", "").lower()))
        if artifact:
            take(artifact, "ArtifactId")
        kind = next((k for k in ("report", "dashboard", "model", "app") if k in ids), None)
        if kind is None:
            day.left_out[BAD_ID if bad else NO_ITEM] += 1
            continue
        key = (kind, ids[kind], ids.get("model"), ids.get("app"), activity)
        day.items[key] = day.items.get(key, 0) + 1


# ---------------------------------------------------------------- the fixture

class FixtureActivity:
    """Answers like Microsoft's activity events call, from a made-up log on disk. "answers" holds the pages, "days" says
    which pages answer the day that many days ago, so nothing in it goes out of date. No network."""

    name = "fixture"
    stand_in = True

    def __init__(self, file: Path, now: Callable[[], dt.datetime] = utc_now):
        data = json.loads(file.read_text(encoding="utf-8"))
        self.answers, self.days = data["answers"], data["days"]
        self._now = now
        self._started: dt.datetime | None = None
        self.calls = 0

    @property
    def server_started_at(self) -> str | None:
        return iso(self._started) if self._started else None

    def tenant_key(self) -> str:
        return tenant_key_of(FIXTURE_TENANT)

    def begin(self) -> None:
        self._started = self._now()

    def server_now(self) -> dt.datetime | None:
        return self._started

    def read_activity_day(self, day: dt.date, max_pages: int, on_page: Callable[[list], None]) -> str | None:
        pages = self.days.get(str((self._started.date() - day).days), [])
        if not pages:
            self.calls += 1
            on_page([])
            return None
        for number in pages[:max_pages]:
            self.calls += 1
            on_page(self.answers[number]["activityEventEntities"])
        return None if len(pages) <= max_pages else "stopped at the limit of calls (activity_capture.max_calls)"

    def call_record(self) -> dict:
        return {"counts": {CALL_NAME: self.calls}}


# ---------------------------------------------------------------- running a capture

def days_to_read(now: dt.datetime, days: int) -> list[dt.date]:
    """`days` whole UTC days ending today, oldest first (so none slips out of the window while waiting)."""
    if not 1 <= days <= MAX_DAYS:
        raise ValueError(f"days must be 1 to {MAX_DAYS}")
    today = now.astimezone(dt.timezone.utc).date()
    return [today - dt.timedelta(days=back) for back in range(days - 1, -1, -1)]


def is_settled(day: dt.date, now: dt.datetime, settle_hours: int) -> bool:
    ends = dt.datetime.combine(day + dt.timedelta(days=1), dt.time(), tzinfo=dt.timezone.utc)
    return now >= ends + dt.timedelta(hours=settle_hours)


def _day_record(day: dt.date, settled: bool, state: str, count: DayCount, reason: str | None) -> dict:
    record: dict[str, Any] = {"day": day.isoformat(), "state": state, "complete": state == PRESENT, "settled": settled}
    if reason:
        record["reason"] = reason
    if state == MISSING:                             # no numbers at all: nothing here may read as "no use"
        return record
    record.update(pages=count.pages, events=count.events,
                  counts=[{"kind": k, "item": i, "model": m, "app": a, "activity": name, "n": n}
                          for (k, i, m, a, name), n in sorted(count.items.items(),
                                                              key=lambda kv: tuple(str(x or "") for x in kv[0]))],
                  activities=dict(sorted(count.activities.items())),
                  left_out={reason_: n for reason_, n in count.left_out.items()})
    return record


def run_capture(source, days: int, *, max_calls: int, settle_hours: int, patterns: IdentityPatterns,
                started: dt.datetime | None = None, notify: Callable[[str], None] | None = None) -> dict:
    """One activity capture. A refused sign-in, or a refusal before any day was read, stops it and nothing is saved
    (Refused). After that, a failed day is missing or partial with its reason and the others carry on, except when
    Microsoft refuses access or the hourly limit is reached: then the days left are missing with that reason."""
    say = notify or (lambda _m: None)
    started = started or utc_now()
    source.begin()
    now = source.server_now()
    if now is None:
        raise Refused("Microsoft's sign-in answer had no readable Date, so the days can't be checked against Microsoft's "
                      "28-day window. No activity was read.")
    records: list[dict] = []
    calls_left, stopped = max_calls, None
    for day in days_to_read(now, days):
        settled, count = is_settled(day, now, settle_hours), DayCount()
        if stopped is None and calls_left <= 0:
            stopped = "not read: the limit of calls was reached (activity_capture.max_calls)"
        if stopped is not None:
            records.append(_day_record(day, settled, MISSING, count, stopped))
            continue
        reason = None
        try:
            reason = source.read_activity_day(day, calls_left, lambda events: count_events(count, events, patterns))
        except Refused as e:
            if not any(r["state"] != MISSING for r in records) and not count.pages:
                raise
            reason = getattr(e, "short", None) or "Microsoft refused the sign-in"
            stopped = f"not read: {reason}"
        except ScanError as e:
            reason = str(e)
            if e.kind in ("throttled", "budget"):
                stopped = f"not read: {reason}"
        calls_left -= max(count.pages, 1)
        state = PRESENT if reason is None else PARTIAL if count.pages else MISSING
        records.append(_day_record(day, settled, state, count, reason))
        if state != PRESENT:
            say(f"{day.isoformat()}: {state} ({reason})")
    calls = getattr(source, "call_record", None)
    shapes = getattr(source, "responses_seen", None)
    return {
        "capture_format": CAPTURE_FORMAT,
        "adapter": source.name,
        "stand_in": bool(source.stand_in),
        "tenant_key": source.tenant_key(),
        "started_at": iso(started),
        "server_started_at": getattr(source, "server_started_at", None),
        "finished_at": iso(utc_now()),
        "complete": all(r["complete"] for r in records),
        "requested": {"days": days, "max_calls": max_calls, "settle_hours": settle_hours},
        "days": records,
        "calls": calls() if calls else {},
        "privacy": "counts by day, item and activity name only. No event is saved: people, addresses, browsers and "
                   "names of items were never read from them",
        **({"responses_seen": shapes()} if shapes else {}),
    }


# ---------------------------------------------------------------- the store (scans/activity/, git-ignored)

def save(project: Project, record: dict, secrets: Iterable[str] = ()) -> Path:
    return scan_store.save_capture(project, record, ACTIVITY_DIR, secrets)


def runs(project: Project) -> list[str]:
    return scan_store.runs(project, ACTIVITY_DIR)


def load(project: Project, run_id: str) -> dict:
    return scan_store.load(project, run_id, ACTIVITY_DIR)


def _best(saved_newest_first: Iterable[tuple[str, dict]]) -> dict[tuple, dict[str, tuple[str, dict]]]:
    """{(adapter, tenant): {day: (run ID, day record)}}: complete before partial, then newest. Missing days are left
    out, so a reader sees "not captured", never zero."""
    best: dict[tuple, dict[str, tuple[str, dict]]] = {}
    for run_id, saved in saved_newest_first:
        chosen = best.setdefault(scan_store.group_of(run_id, saved), {})
        for record in saved.get("days") or []:
            if record.get("state") not in (PRESENT, PARTIAL):
                continue
            held = chosen.get(record["day"])
            if held is None or (record["state"] == PRESENT and held[1]["state"] == PARTIAL):
                chosen[record["day"]] = (run_id, record)
    return best


def _saved(project: Project) -> tuple[list[tuple[str, dict]], list[str]]:
    """Every saved capture that can be read, newest first, and the run IDs that can't."""
    read, unreadable = [], []
    for run_id in runs(project):
        try:
            read.append((run_id, load(project, run_id)))
        except scan_store.ScanStoreError:
            unreadable.append(run_id)
    return read, unreadable


def _oldest_kept(now: dt.datetime, keep_days: int) -> str:
    return (now.astimezone(dt.timezone.utc).date() - dt.timedelta(days=keep_days - 1)).isoformat()


def best_days(project: Project, adapter: str, tenant_key: str | None, keep_days: int,
              now: dt.datetime | None = None) -> dict[str, tuple[str, dict]]:
    """One tenant's days, each from its best capture, no older than keep_days: {day: (run ID, day record)}."""
    oldest = _oldest_kept(now or utc_now(), keep_days)
    found = _best(_saved(project)[0]).get((adapter, tenant_key), {})
    return {day: held for day, held in sorted(found.items()) if day >= oldest}


def prune(project: Project, keep_days: int, now: dt.datetime | None = None) -> list[str]:
    """Delete every capture that no day in the last keep_days needs: its days are all too old, or a better capture of the
    same tenant holds them. One started in the last 2 hours is kept (the call budget reads it), and so is one that
    can't be read. A capture goes whole, so an old day can stay until the rest of its capture is unneeded; best_days
    never returns it. Returns the run IDs deleted."""
    now = now or utc_now()
    oldest, read = _oldest_kept(now, keep_days), _saved(project)[0]
    needed = {run_id for days in _best(read).values() for day, (run_id, _) in days.items() if day >= oldest}
    removed = []
    for run_id, _ in read:
        at = dt.datetime.strptime(scan_store.RUN_ID.fullmatch(run_id).group("at"), "%Y%m%dT%H%M%SZ")
        if run_id not in needed and now - at.replace(tzinfo=dt.timezone.utc) > KEEP_RECENT:
            (scan_store.scans_dir(project, ACTIVITY_DIR) / f"{run_id}.json").unlink()
            removed.append(run_id)
    return removed


# ---------------------------------------------------------------- what is printed

def activity_totals(saved: Mapping) -> dict[str, int]:
    totals: dict[str, int] = {}
    for record in saved.get("days") or []:
        for name, n in (record.get("activities") or {}).items():
            totals[name] = totals.get(name, 0) + n
    return totals


def summary_lines(saved: Mapping) -> list[str]:
    """Counts, days and calls of a saved capture. Never an ID, a name of an item or a person."""
    days = saved.get("days") or []
    held = [d for d in days if d.get("state") in (PRESENT, PARTIAL)]
    settled = sum(1 for d in held if d.get("settled"))
    hours = (saved.get("requested") or {}).get("settle_hours", UNSAVED_SETTLE_HOURS)
    items = {(row["kind"], row["item"]) for d in held for row in d["counts"]}
    left_out = {reason: sum((d.get("left_out") or {}).get(reason, 0) for d in held) for reason in LEFT_OUT}
    lines = [f"Run {saved.get('run_id')}: {'complete' if saved.get('complete') is True else 'INCOMPLETE'} "
             f"({saved.get('started_at')} to {saved.get('finished_at')})"]
    if saved.get("stand_in"):
        lines.append("Stand-in: the made-up fixture tenant, not a real tenant")
    lines.append(f"Days read: {len(held)} of {len(days)} ({settled} settled, {len(held) - settled} not settled: Microsoft "
                 f"can still add events; settled: days ending more than {hours} hour{'' if hours == 1 else 's'} ago)")
    if held:
        lines.append(f"Events: {sum(d['events'] for d in held)}. Items used: {len(items)}. Kinds of activity: "
                     f"{len(activity_totals(saved))}")
        lines.append("Left out of the item counts: " + ", ".join(f"{reason} {n}" for reason, n in left_out.items()))
    else:
        lines.append("Events: not captured")
    for state in (PARTIAL, MISSING):
        by_reason: dict[str, list[str]] = {}
        for d in days:
            if d.get("state") == state:
                by_reason.setdefault(str(d.get("reason", "no reason recorded")), []).append(d["day"])
        for reason, which in by_reason.items():
            span = which[0] if len(which) == 1 else f"{len(which)} days between {which[0]} and {which[-1]}"
            lines.append(f"{state.capitalize()}: {span} ({reason})")
    lines.append("Never read or saved: people, addresses, browsers and names of items")
    calls = (saved.get("calls") or {}).get("counts") or {}
    if calls and saved.get("adapter") != "fixture":
        lines.append("Calls: " + ", ".join(f"{'sign-in' if k == 'token' else k} {v}" for k, v in calls.items())
                     + " (inside Microsoft's limit)")
    if saved.get("complete") is not True:
        lines.append("A missing or partial day is never shown as zero use. Run again to fill it: overlaps never count twice.")
    return lines


def activity_names_lines(saved: Mapping) -> list[str]:
    """Microsoft's activity names in a capture, with how often each came and the kind of use it counts as."""
    totals = activity_totals(saved)
    lines = [f"Run {saved.get('run_id')}: {len(totals)} kinds of activity (Microsoft's names and counts only)", ""]
    width = max((len(name) for name in totals), default=0)
    lines += [f"{name.ljust(width)}  {n:>7}  {kind_of(name)}" for name, n in sorted(totals.items())]
    return lines + ["", "No person, item name or ID was printed."]
