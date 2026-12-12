"""The Power BI Service scan (Connectors steps C1a and C1b, R-073): read a tenant's metadata and work out what it holds.

Read only, and metadata only: workspaces, semantic models (tables, columns, measures, roles), reports,
dashboards, dataflows, data sources and lineage. Never data rows, never a write, never capacity.

    Scanner              what an adapter provides: modified_workspaces, request_scan, scan_status, scan_result
    FixtureScanner       the made-up tenant in fixtures/powerbi_service/ (no network at all)
    scanner_for(project) the fixture scanner, or None for "none" (scan_service.py builds the real client)
    run_scan(...)        list workspaces, then keep up to scans_in_flight batches of 100 scanning, poll each
                         every poll_seconds, read each result the moment it is Succeeded: one scan record
    work_out_parts(...)  which parts the scan has (present, partial or missing) and why (R-072)
    count(result)        every count shown anywhere, computed here by code (never by AI)
    classify(path)       restricted (people, RLS filters) or the organization's unclassified level (R-037)
    identity_patterns_for(project)  the built-in identity patterns plus the organization's (C1c)
    pieces(result, level, patterns) every text value with its level: restricted by where it sits, or by what it
                         contains when an identity pattern matches (the whole value). Worked out on read, so a
                         scan saved before C1c is classified by today's patterns
    text_identities(...) the values restricted only because a person is inside their text (counted apart from people)
    service_access(...)  the scan as a rules.AccessReport, so a rule that needs a missing part is not checked

The real Microsoft client is scripts/powerbi_admin_api.py (step C1b), another Scanner; it is the only module that
reaches the network. Nothing here imports a network library, the AI gateway or the MCP server, and nothing from a
scan is sent to AI.
"""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol

from .project import Project
from .rules import Access, AccessReport
from .settings import IDENTITY_PATTERNS_BUILT_IN, load_setting

ADAPTERS = ("none", "fixture", "powerbi_admin_api")
FIXTURE_DIR = Path("fixtures") / "powerbi_service" / "contoso"

THIS_RUN = "(this run)"                  # stands for the run's own ID until scan_store.save() gives it one (C2)
SCAN_FORMAT = 2                          # 2 from Connectors C2: kind, tenant_key, server_started_at. Format 1 scans
                                         # (before C2) are read as full scans with no tenant_key (scan_kind, tenant_of)
FIXTURE_TENANT = "contoso.example"       # what the fixture's tenant_key is made from
SINCE_NEWEST = dt.timedelta(minutes=30)  # Microsoft answers modifiedSince only 30 minutes to 30 days back
SINCE_OLDEST = dt.timedelta(days=30)
BATCH_SIZE = 100                         # Microsoft: 1 to 100 workspace IDs per getInfo call
# Defaults; scan_service.py passes the organization's service_scan.poll_seconds, batch_minutes, scans_in_flight.
DEADLINE_SECONDS = 30 * 60               # how long one batch may take before it counts as failed
POLL_SECONDS = 30.0                      # seconds between scan status calls (Microsoft: 30 to 60)
MAX_IN_FLIGHT = 16                       # Microsoft: at most 16 scans at once
SUCCEEDED = "Succeeded"                  # the only status that means done
FAILED = "Failed"                        # Microsoft says the scan failed: that batch fails at once (owner, C1b).
                                         # Any other status is not finished: polled to the time limit
POSSIBLE_CAUSES = ("Microsoft lists: never refreshed or republished, DirectQuery not used yet, over 1 GB in a "
                   "shared workspace")

# The organization's options (service_scan in organization.yml) and the query option each becomes.
OPTIONS = ("lineage", "datasource_details", "dataset_schema", "dataset_expressions", "artifact_users")
API_OPTIONS = {"lineage": "lineage", "datasource_details": "datasourceDetails", "dataset_schema": "datasetSchema",
               "dataset_expressions": "datasetExpressions", "artifact_users": "getArtifactUsers"}
WORKSPACE_FILTERS = ("exclude_personal_workspaces", "exclude_inactive_workspaces")

# The parts a scan can have, and the access each gives a rule (R-072).
PARTS = {
    "workspaces": Access.SERVICE_ADMIN_SCAN,
    "artifact_users": Access.SERVICE_SCAN_USERS,
    "dataset_schema": Access.SERVICE_SCAN_SCHEMA,
    "dataset_expressions": Access.SERVICE_SCAN_EXPRESSIONS,
    "lineage": Access.SERVICE_SCAN_LINEAGE,
    "datasource_details": Access.SERVICE_SCAN_DATASOURCES,
}
PRESENT, PARTIAL, MISSING = "present", "partial", "missing"
UNKNOWN_CAUSE = "cause unknown (possibly a tenant setting)"

# People's identities (R-037, principle 4): restricted wherever they appear, so they can never reach AI (no
# ceiling may be restricted). Everything inside a users or members list, plus these keys anywhere.
PERSON_LISTS = frozenset({"users", "members"})
PERSON_KEYS = frozenset({"displayName", "emailAddress", "identifier", "graphId", "memberName", "memberId",
                         "configuredBy", "configuredById", "createdBy", "createdById", "modifiedBy", "modifiedById",
                         "certifiedBy"})
# RLS filters often hold people's addresses (R-077 exists for that), so their text is restricted too.
RESTRICTED_TEXT_KEYS = frozenset({"filterExpression"})
RESTRICTED = "restricted"
LINEAGE_KEYS = ("upstreamDataflows", "upstreamDatasets", "upstreamDatamarts", "datasourceUsages",
                "misconfiguredDatasourceUsages")
ITEM_LISTS = ("datasets", "reports", "dashboards", "dataflows", "datamarts")
# The top-level parts of a scan result Countersign knows (C2). Anything else Microsoft returns is kept in the saved scan
# but restricted as a whole, for every audience: what it holds hasn't been looked at, so it may hold people.
KNOWN_PARTS = ("workspaces", "datasourceInstances", "misconfiguredDatasourceInstances")


class ScanError(Exception):
    """One batch could not be scanned. The run goes on and is saved as incomplete. kind says what happened
    (throttled, server_error, timeout, result_expired, budget, refused, failed_status), tries how often it was tried."""

    def __init__(self, message: str, kind: str = "refused", tries: int = 1):
        super().__init__(message)
        self.kind, self.tries = kind, tries


class ScanStopped(Exception):
    """The whole scan must stop (for example sign-in refused). Nothing is saved."""


class Refused(ScanStopped):
    """Microsoft refused a sign-in or a call (C4b). A scan stops, as for any ScanStopped; a tenant capture marks only
    the part it was reading missing, with the reason, and goes on with the others."""


class Scanner(Protocol):
    name: str
    stand_in: bool

    def modified_workspaces(self, exclude_personal: bool, exclude_inactive: bool,
                            since: dt.datetime | None = None) -> list[str]: ...
    def request_scan(self, workspace_ids: list[str], options: dict[str, bool]) -> str: ...
    def scan_status(self, scan_id: str) -> str: ...
    def scan_result(self, scan_id: str) -> dict: ...


# ---------------------------------------------------------------- the fixture tenant

class FixtureScanner:
    """Answers like Microsoft's scanner APIs, from a made-up tenant on disk. No network.

    Each batch is cut from scan_result.json, leaving out what the options or the tenant's settings
    (tenant_settings.json) say Power BI would leave out, so the parts code runs as it would for a real tenant.
    `statuses` is the sequence of scan states each batch reports before its last one repeats. "Changed since" (C2)
    comes from changes.json: when each workspace last changed, in minutes before `now()`, so the demo never ages out.
    """

    name = "fixture"
    stand_in = True

    def __init__(self, folder: Path, statuses: Iterable[str] = ("NotStarted", SUCCEEDED),
                 now: Callable[[], dt.datetime] | None = None):
        self.folder = folder
        self.now = now or utc_now
        self.tenant = json.loads((folder / "scan_result.json").read_text(encoding="utf-8"))
        self.modified = [w["id"] for w in json.loads((folder / "modified.json").read_text(encoding="utf-8"))]
        changes = folder / "changes.json"
        self.changed_minutes_ago: dict[str, float] = (
            json.loads(changes.read_text(encoding="utf-8")).get("changed_minutes_ago", {}) if changes.exists() else {})
        self.server_started_at: str | None = None
        self.settings = json.loads((folder / "tenant_settings.json").read_text(encoding="utf-8"))
        self.statuses = list(statuses)
        self.jobs: dict[str, dict] = {}
        self.calls: list[tuple[str, Any]] = []

    def call_record(self) -> dict:
        """How many calls of each kind this run made (the fixture answers them itself; no network)."""
        counts: dict[str, int] = {}
        for name, _ in self.calls:
            counts[name] = counts.get(name, 0) + 1
        return {"counts": counts}

    def _workspace(self, workspace_id: str) -> dict | None:
        return next((w for w in self.tenant["workspaces"] if w["id"] == workspace_id), None)

    def tenant_key(self) -> str:
        return tenant_key_of(FIXTURE_TENANT)

    def server_now(self) -> dt.datetime:
        """The fixture's "Microsoft's time" (C2)."""
        return self.now()

    def modified_workspaces(self, exclude_personal: bool, exclude_inactive: bool,
                            since: dt.datetime | None = None) -> list[str]:
        now = self.now()
        if self.server_started_at is None:
            self.server_started_at = iso(now)             # the fixture's "Microsoft's time"
        self.calls.append(("modified", (exclude_personal, exclude_inactive) + ((iso(since),) if since else ())))
        if since is not None and not (now - SINCE_OLDEST <= since <= now - SINCE_NEWEST):
            raise ScanStopped("couldn't ask which workspaces changed: like Microsoft, the fixture answers "
                              "modifiedSince only 30 minutes to 30 days back. Nothing was scanned.")
        found = []
        for workspace_id in self.modified:
            if since is not None:
                ago = self.changed_minutes_ago.get(workspace_id)
                if ago is None or now - dt.timedelta(minutes=float(ago)) <= since:
                    continue
            w = self._workspace(workspace_id) or {}
            if exclude_personal and w.get("type") == "PersonalGroup":
                continue
            if exclude_inactive and w.get("state", "Active") != "Active":
                continue
            found.append(workspace_id)
        return found

    def request_scan(self, workspace_ids: list[str], options: dict[str, bool]) -> str:
        if not 1 <= len(workspace_ids) <= BATCH_SIZE:
            raise ScanError(f"a batch must have 1 to {BATCH_SIZE} workspaces, not {len(workspace_ids)}")
        scan_id = f"fixture-scan-{len(self.jobs) + 1:04d}"
        self.calls.append(("getInfo", (list(workspace_ids), dict(options))))
        self.jobs[scan_id] = {"ids": list(workspace_ids), "options": dict(options), "polls": 0}
        return scan_id

    def scan_status(self, scan_id: str) -> str:
        job = self.jobs[scan_id]
        self.calls.append(("scanStatus", scan_id))
        status = self.statuses[min(job["polls"], len(self.statuses) - 1)]
        job["polls"] += 1
        return status

    def scan_result(self, scan_id: str) -> dict:
        job = self.jobs[scan_id]
        self.calls.append(("scanResult", scan_id))
        options = job["options"]
        workspaces = [copy.deepcopy(w) for i in job["ids"] if (w := self._workspace(i)) is not None]
        schema = options["dataset_schema"] and self.settings.get("detailed_metadata", False)
        expressions = schema and options["dataset_expressions"] and self.settings.get("dax_and_mashup_expressions", False)
        for w in workspaces:
            if not options["artifact_users"]:
                w.pop("users", None)
                for kind in ITEM_LISTS:
                    for item in w.get(kind, []):
                        item.pop("users", None)
            for d in w.get("datasets", []):
                if not schema:
                    d.pop("tables", None)
                    d.pop("roles", None)
                if not expressions:
                    d.pop("expressions", None)
                    for t in d.get("tables", []):
                        t.pop("source", None)
                        for m in t.get("measures", []):
                            m.pop("expression", None)
                    for r in d.get("roles", []):
                        for p in r.get("tablePermissions", []):
                            p.pop("filterExpression", None)
            if not options["lineage"]:
                for kind in ITEM_LISTS:
                    for item in w.get(kind, []):
                        for key in LINEAGE_KEYS:
                            item.pop(key, None)
        result: dict = {"workspaces": workspaces}
        if options["datasource_details"]:
            used = {u["datasourceInstanceId"] for w in workspaces for kind in ITEM_LISTS for item in w.get(kind, [])
                    for u in item.get("datasourceUsages", [])} if options["lineage"] else None
            result["datasourceInstances"] = [copy.deepcopy(d) for d in self.tenant.get("datasourceInstances", [])
                                             if used is None or d.get("datasourceId") in used]
            result["misconfiguredDatasourceInstances"] = copy.deepcopy(
                self.tenant.get("misconfiguredDatasourceInstances", []))
        return result


def scanner_for(project: Project, adapter: str | None = None) -> FixtureScanner | None:
    """The scanner adapters.service_scanner names: None for "none". A missing or unknown value raises
    SettingsError (from load_setting); nothing falls back."""
    adapter = adapter or load_setting(project, "adapters.service_scanner")
    if adapter == "none":
        return None
    if adapter == "fixture":
        return FixtureScanner(project.root / FIXTURE_DIR)
    # The real client lives outside the core (it is the one module allowed on the network): scan_service.py builds
    # it with powerbi_admin_api.connect(), only with --live.
    raise ValueError(f"adapters.service_scanner: {adapter} is built by scan_service.py (powerbi_admin_api.connect)")


# ---------------------------------------------------------------- running a scan

def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def tenant_key_of(tenant: str) -> str:
    """The first 12 hex characters of a SHA-256 of a tenant ID (or the fixture's name): which tenant a scan is of,
    without saying which (C2). Saved in the git-ignored scan, never printed."""
    return hashlib.sha256(tenant.strip().lower().encode("utf-8")).hexdigest()[:12]


def scan_kind(saved: dict) -> str:
    """full or changed. A format 1 scan (before C2) is a full scan."""
    return "changed" if saved.get("kind") == "changed" else "full"


def tenant_of(saved: dict) -> str | None:
    """The scan's tenant_key, or None for a format 1 scan (which can't be built on)."""
    key = saved.get("tenant_key")
    return key if isinstance(key, str) and re.fullmatch(r"[0-9a-f]{12}", key) else None


def iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Clock:
    """Time for polling; tests replace it so no test ever sleeps."""
    now: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep


class SimulatedClock(Clock):
    """Time that moves only when someone waits: the fixture's polling takes no real time, and tests use it to
    run a 30-minute deadline in an instant."""

    def __init__(self) -> None:
        self.elapsed = 0.0
        self.waits: list[float] = []
        super().__init__(now=lambda: self.elapsed, sleep=self._sleep)

    def _sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.elapsed += seconds


def batches(ids: list[str], size: int = BATCH_SIZE) -> list[list[str]]:
    return [ids[i:i + size] for i in range(0, len(ids), size)]


def _merge(into: dict, result: dict) -> None:
    into["workspaces"].extend(result.get("workspaces") or [])
    for key in ("datasourceInstances", "misconfiguredDatasourceInstances"):
        if key not in result:
            continue
        have = into.setdefault(key, [])
        seen = {d.get("datasourceId") for d in have}
        have.extend(d for d in result[key] if d.get("datasourceId") not in seen)
    # A top-level part Countersign doesn't know yet is kept, never dropped, so a changed-only run can see it can't
    # merge it (scan_changed.merge: the snapshot is incomplete and the next run is full). Lists of each batch add up.
    for key, value in result.items():
        if key in ("workspaces", "datasourceInstances", "misconfiguredDatasourceInstances"):
            continue
        if isinstance(value, list) and isinstance(into.get(key), list):
            into[key].extend(value)
        elif key not in into:
            into[key] = copy.deepcopy(value)


def run_scan(scanner, options: dict[str, bool], filters: dict[str, bool], *, clock: Clock | None = None,
             deadline_seconds: float = DEADLINE_SECONDS, poll_seconds: float = POLL_SECONDS,
             in_flight: int = MAX_IN_FLIGHT, unclassified_as: str = "confidential",
             started: dt.datetime | None = None, notify: Callable[[str], None] | None = None,
             identity_pattern_names: Iterable[str] = tuple(IDENTITY_PATTERNS_BUILT_IN),
             ids: list[str] | None = None, first_batch: int = 1) -> dict:
    """One full scan: every workspace (after the filters), in batches of up to 100. With `ids`, only those workspaces
    and no list call (a changed-only run, countersign_core/scan_changed.py, scans what changed this way and merges it);
    `first_batch` numbers its batches after earlier ones.

    One thread keeps up to `in_flight` batches scanning (Microsoft: 16 at most; wait for a scan to finish before
    starting another), polls each every `poll_seconds`, and reads each result the moment its status is Succeeded
    (results are kept for 24 hours only). An exact Failed fails that batch at once; any other status that isn't
    Succeeded is polled until `deadline_seconds`, then the batch fails. A failed batch is recorded with its
    workspaces and makes the scan incomplete; the other batches carry on, and nothing unfinished ever looks like
    success. ScanStopped (sign-in refused, 403) propagates: nothing is saved."""
    clock = clock or (SimulatedClock() if scanner.stand_in else Clock())   # a stand-in never really waits
    say = notify or (lambda _message: None)
    started = started or utc_now()
    in_flight = max(1, min(int(in_flight), MAX_IN_FLIGHT))
    listed = ids is None
    if listed:
        ids = scanner.modified_workspaces(filters["exclude_personal_workspaces"], filters["exclude_inactive_workspaces"])
    ids = list(dict.fromkeys(ids))
    groups = batches(ids)
    records: list[dict] = [{"batch": i + first_batch, "workspaces": len(g), "status": "failed"}
                           for i, g in enumerate(groups)]
    results: dict[int, dict] = {}
    pending = list(range(len(groups)))
    running: dict[int, list] = {}            # batch index -> [scan_id, started (clock), next poll (clock)]
    if groups:
        say(f"{'Listed' if listed else 'Scanning'} {len(ids)} workspaces. {len(groups)} "
            f"batch{'' if len(groups) == 1 else 'es'}, "
            f"up to {in_flight} at a time.")

    def fail(i: int, reason: str, kind: str, tries: int = 1) -> None:
        records[i].update({"status": "failed", "kind": kind, "reason": reason, "workspace_ids": list(groups[i])})
        if tries > 1:
            records[i]["tries"] = tries
        running.pop(i, None)
        say(f"Batch {i + first_batch} failed: {reason}")

    while pending or running:
        while pending and len(running) < in_flight:
            i = pending.pop(0)
            try:
                scan_id = scanner.request_scan(groups[i], options)
            except ScanError as e:
                fail(i, str(e), e.kind, e.tries)
                continue
            now = clock.now()
            running[i] = [scan_id, now, now + poll_seconds]
        if not running:
            continue
        i = min(running, key=lambda k: (running[k][2], k))
        scan_id, begun, due = running[i]
        if due > clock.now():
            clock.sleep(due - clock.now())
        try:
            status = scanner.scan_status(scan_id)
            if status == SUCCEEDED:
                results[i] = scanner.scan_result(scan_id)          # straight away: results expire after 24 hours
                records[i]["status"] = SUCCEEDED
                running.pop(i)
            elif status == FAILED:
                code = getattr(scanner, "scan_error", lambda _id: None)(scan_id)
                fail(i, f"Power BI reported the scan {FAILED}" + (f" (error code {code})" if code else ""),
                     "failed_status")
            elif clock.now() - begun + poll_seconds > deadline_seconds:
                fail(i, f"scan status was still {status!r} after {int(deadline_seconds)} seconds; only {SUCCEEDED} "
                        "counts as finished", "not_finished")
            else:
                running[i][2] = clock.now() + poll_seconds
        except ScanError as e:
            fail(i, str(e), e.kind, e.tries)

    merged: dict = {"workspaces": []}
    for i in sorted(results):                 # batch order, so the same tenant always gives the same record
        _merge(merged, results[i])
    for r in records:
        if r["status"] == SUCCEEDED:
            r.pop("kind", None)
    complete = all(r["status"] == SUCCEEDED for r in records)
    parts = work_out_parts(merged, options, records)
    record_calls = getattr(scanner, "call_record", None)
    record_responses = getattr(scanner, "responses_seen", None)     # the real client only (Connectors C2)
    extra = {"responses_seen": record_responses()} if record_responses else {}
    key_of = getattr(scanner, "tenant_key", None)
    server_started = getattr(scanner, "server_started_at", None)
    scanned_at = server_started or iso(started)
    return {
        "scan_format": SCAN_FORMAT,
        "adapter": scanner.name,
        "stand_in": bool(scanner.stand_in),
        "kind": "full",
        "kind_reason": None,
        "tenant_key": key_of() if key_of else None,
        "started_at": iso(started),
        "server_started_at": server_started,             # Microsoft's time; None if unknown
        "finished_at": iso(utc_now()),
        "built_from": None,                              # changed-only runs: the snapshot they were merged into
        "full_scan_run": THIS_RUN,                       # the last full scan in the chain, and when it started
        "full_scan_started_at": scanned_at,
        "modified_since": None,
        "changes": None,
        # Per workspace: which run last scanned it, when, and whether that copy is stale (C2). Rules read this.
        "freshness": {w.get("id"): {"scanned_in": THIS_RUN, "scanned_at": scanned_at, "stale": False}
                      for w in merged["workspaces"]},
        "options": {**{k: bool(options[k]) for k in OPTIONS}, **{k: bool(filters[k]) for k in WORKSPACE_FILTERS}},
        "complete": complete,
        "missing_workspaces": sum(r["workspaces"] for r in records if r["status"] != SUCCEEDED),
        "calls": record_calls() if record_calls else {},
        "batches": records,
        "parts": parts,
        "counts": count(merged),
        # A description only: readers classify every value again with today's patterns (pieces), never from this note.
        "sensitivity": {"default": unclassified_as, RESTRICTED: sorted(PERSON_LISTS | PERSON_KEYS | RESTRICTED_TEXT_KEYS),
                        "identity_patterns": list(identity_pattern_names),
                        "note": "people's identities, personal workspace names, RLS filter text and any value with a "
                                "person inside its text (an identity pattern matches) are restricted and never sent "
                                "to AI; everything else counts as the organization's unclassified level"},
        "result": merged,
        **extra,
    }


# ---------------------------------------------------------------- parts (R-072)

def _datasets(result: dict) -> list[dict]:
    return [d for w in result.get("workspaces") or [] for d in w.get("datasets") or []]


def _names(items: list[dict], limit: int = 5) -> str:
    names = [str(i.get("name") or i.get("id") or "?") for i in items]
    more = f" and {len(names) - limit} more" if len(names) > limit else ""
    return ", ".join(names[:limit]) + more


MAX_LISTED_MODELS = 50


def _schema_causes(errors: list[dict], silent: list[dict]) -> list[dict]:
    """Why each semantic model came back without tables: Microsoft's own words where it gives a
    schemaRetrievalError, otherwise "unknown" with the causes Microsoft documents. Capped at 50 models."""
    out = [{"id": d.get("id"), "name": d.get("name"),
            "cause": f"Microsoft says: schemaRetrievalError {str(d.get('schemaRetrievalError'))[:300]!r}"}
           for d in errors]
    out += [{"id": d.get("id"), "name": d.get("name"), "cause": f"{UNKNOWN_CAUSE}. {POSSIBLE_CAUSES}"} for d in silent]
    if len(out) > MAX_LISTED_MODELS:
        more = len(out) - MAX_LISTED_MODELS
        out = out[:MAX_LISTED_MODELS] + [{"id": None, "name": None, "cause": f"and {more} more"}]
    return out


def _not_requested(option: str) -> dict:
    return {"status": MISSING, "reason": f"not requested (service_scan.{option} is false, or turned off for this run)"}


def work_out_parts(result: dict, options: dict[str, bool], records: list[dict]) -> dict[str, dict]:
    """Which parts the scan has, worked out from what came back. When a part is missing and the cause isn't
    certain, the reason says so rather than naming a tenant setting (the owner's answer, small change 3)."""
    workspaces = result.get("workspaces") or []
    datasets = _datasets(result)
    parts: dict[str, dict] = {}

    failed = [r for r in records if r["status"] != SUCCEEDED]
    if failed:
        parts["workspaces"] = {"status": PARTIAL, "reason": f"{len(failed)} of {len(records)} batches didn't finish; "
                                                            "the scan is incomplete"}
    else:
        parts["workspaces"] = {"status": PRESENT}

    if not options["artifact_users"]:
        parts["artifact_users"] = _not_requested("artifact_users")
    else:
        without = [w for w in workspaces if "users" not in w]
        if workspaces and len(without) == len(workspaces):
            parts["artifact_users"] = {"status": MISSING, "reason": f"requested, but none of {len(workspaces)} "
                                       f"workspaces came back with a users list; {UNKNOWN_CAUSE}"}
        elif without:
            parts["artifact_users"] = {"status": PARTIAL, "reason": f"{len(without)} of {len(workspaces)} workspaces "
                                       f"came back without a users list ({_names(without)}); {UNKNOWN_CAUSE}"}
        else:
            parts["artifact_users"] = {"status": PRESENT, "sensitivity": RESTRICTED}

    schema_ok: list[dict] = []
    if not options["dataset_schema"]:
        parts["dataset_schema"] = _not_requested("dataset_schema")
    else:
        with_tables = [d for d in datasets if "tables" in d]
        errors = [d for d in datasets if d.get("schemaRetrievalError")]
        stale = [d for d in with_tables if d.get("schemaMayNotBeUpToDate")]
        silent = [d for d in datasets if "tables" not in d and not d.get("schemaRetrievalError")]
        schema_ok = [d for d in with_tables if not d.get("schemaMayNotBeUpToDate")]
        causes = _schema_causes(errors, silent)
        if datasets and not with_tables:
            why = f"requested, but none of {len(datasets)} semantic models came back with tables"
            parts["dataset_schema"] = {"status": MISSING, "reason": f"{why}; {UNKNOWN_CAUSE}" if silent else
                                       f"{why}: each reported a schema retrieval error ({_names(errors)})",
                                       "models": causes}
        elif errors or stale or silent:
            reasons = []
            if errors:
                reasons.append(f"schema retrieval error: {_names(errors)}")
            if stale:
                reasons.append(f"schema may not be up to date: {_names(stale)}")
            if silent:
                reasons.append(f"no tables, {UNKNOWN_CAUSE}: {_names(silent)}")
            parts["dataset_schema"] = {"status": PARTIAL, "reason": f"{len(datasets) - len(schema_ok)} of "
                                       f"{len(datasets)} semantic models: " + "; ".join(reasons)}
            if causes:
                parts["dataset_schema"]["models"] = causes
        else:
            parts["dataset_schema"] = {"status": PRESENT}

    if not options["dataset_expressions"]:
        parts["dataset_expressions"] = _not_requested("dataset_expressions")
    elif parts["dataset_schema"]["status"] == MISSING:
        parts["dataset_expressions"] = {"status": MISSING, "reason": "needs dataset_schema, which is missing"}
    else:
        described = [d for d in datasets if "tables" in d]

        def has_text(d: dict) -> bool:
            return any("source" in t or any("expression" in m for m in t.get("measures") or [])
                       for t in d.get("tables") or [])
        without = [d for d in described if not has_text(d)]
        if described and len(without) == len(described):
            parts["dataset_expressions"] = {"status": MISSING, "reason": f"requested, but none of {len(described)} "
                                            f"semantic models came back with DAX or Power Query text; {UNKNOWN_CAUSE}"}
        elif without:
            parts["dataset_expressions"] = {"status": PARTIAL, "reason": f"{len(without)} of {len(described)} semantic "
                                            f"models came back without DAX or Power Query text ({_names(without)}); "
                                            f"{UNKNOWN_CAUSE}"}
        else:
            parts["dataset_expressions"] = {"status": PRESENT, "sensitivity": "confidential; RLS filters restricted"}

    if not options["lineage"]:
        parts["lineage"] = _not_requested("lineage")
    elif datasets and not any(key in d for d in datasets for key in LINEAGE_KEYS):
        parts["lineage"] = {"status": MISSING, "reason": f"requested, but none of {len(datasets)} semantic models came "
                            f"back with lineage; {UNKNOWN_CAUSE}"}
    else:
        parts["lineage"] = {"status": PRESENT}

    if not options["datasource_details"]:
        parts["datasource_details"] = _not_requested("datasource_details")
    elif "datasourceInstances" not in result and any(d.get("datasourceUsages") for d in datasets):
        parts["datasource_details"] = {"status": MISSING, "reason": "requested, but no data source details came "
                                       f"back although semantic models use data sources; {UNKNOWN_CAUSE}"}
    else:
        parts["datasource_details"] = {"status": PRESENT, "sensitivity": "confidential"}
    return parts


# ---------------------------------------------------------------- counts and people

def people(result: dict) -> set[str]:
    """Distinct people (not groups or apps) found in identity fields, lowercased. Used for the count only."""
    found: set[str] = set()

    def add(value: Any) -> None:
        if isinstance(value, str) and value.strip():
            found.add(value.strip().lower())

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "users" and isinstance(value, list):
                    for u in value:
                        if isinstance(u, dict) and u.get("principalType", "User") == "User":
                            add(u.get("emailAddress") or u.get("identifier") or u.get("displayName"))
                elif key == "members" and isinstance(value, list):
                    for m in value:
                        if isinstance(m, dict) and str(m.get("memberType", "")).lower() == "user":
                            add(m.get("memberName") or m.get("memberId"))
                elif key in ("configuredBy", "createdBy", "modifiedBy", "certifiedBy"):
                    add(value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)
    walk(result)
    return found


def count(result: dict) -> dict[str, int]:
    workspaces = result.get("workspaces") or []
    datasets = _datasets(result)
    tables = [t for d in datasets for t in d.get("tables") or []]
    return {
        "workspaces": len(workspaces),
        "semantic_models": len(datasets),
        "tables": len(tables),
        "columns": sum(len(t.get("columns") or []) for t in tables),
        "measures": sum(len(t.get("measures") or []) for t in tables),
        "roles": sum(len(d.get("roles") or []) for d in datasets),
        "reports": sum(len(w.get("reports") or []) for w in workspaces),
        "dashboards": sum(len(w.get("dashboards") or []) for w in workspaces),
        "dataflows": sum(len(w.get("dataflows") or []) for w in workspaces),
        "data_sources": len(result.get("datasourceInstances") or []),
        "people": len(people(result)),
    }


# ---------------------------------------------------------------- classification (R-037)

def classify(path: tuple[str, ...], unclassified_as: str = "confidential") -> str:
    """The level of one value in a scan result, from its path of keys (list positions left out)."""
    if any(key in PERSON_LISTS for key in path[:-1]) or (path and path[-1] in PERSON_LISTS):
        return RESTRICTED
    if path and (path[-1] in PERSON_KEYS or path[-1] in RESTRICTED_TEXT_KEYS):
        return RESTRICTED
    return unclassified_as


@dataclass(frozen=True)
class IdentityPatterns:
    """Text that means a person is inside a value (R-037, C1c): the built-in patterns, always on, plus the
    organization's own (service_scan.identity_patterns)."""
    patterns: tuple[tuple[str, re.Pattern], ...]

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(name for name, _ in self.patterns)

    def found_in(self, text: str) -> tuple[str, ...]:
        """The names of the patterns that match anywhere in the text."""
        return tuple(name for name, pattern in self.patterns if pattern.search(text))


def identity_patterns(extra: dict[str, str] | None = None) -> IdentityPatterns:
    """The built-in patterns plus `extra` (already checked by the settings rule). A built-in name in `extra` can't
    replace a built-in pattern: the settings rule refuses it, and here the built-in one wins regardless."""
    chosen = dict(IDENTITY_PATTERNS_BUILT_IN)
    chosen.update({k: v for k, v in (extra or {}).items() if k not in IDENTITY_PATTERNS_BUILT_IN})
    return IdentityPatterns(tuple((name, re.compile(p)) for name, p in chosen.items()))


def identity_patterns_for(project: Project) -> IdentityPatterns:
    """The organization's patterns from organization.yml. A broken setting raises SettingsError: nothing falls back."""
    return identity_patterns(load_setting(project, "service_scan.identity_patterns"))


PERSONAL_WORKSPACE = "PersonalGroup"     # a person's own "My workspace": its name is the person's display name


def pieces(result: dict, unclassified_as: str, patterns: IdentityPatterns) -> list[tuple[str, str, str]]:
    """(path, text, level) for every text value in a scan result: what a later step would have to hand the
    gateway, each with the level it must carry. Restricted by where a value sits (people, RLS filters, a personal
    workspace's name, anything under a top-level part not in KNOWN_PARTS) or by what it contains (an identity pattern
    matches anywhere in it: the whole value)."""
    return [(path, text, level) for path, text, level, _ in _classified(result, unclassified_as, patterns)]


def _classified(result: dict, unclassified_as: str, patterns: IdentityPatterns):
    """(path, text, level, pattern names that matched) for every text value; the names only when the value was
    restricted by its content alone."""
    out: list[tuple[str, str, str, tuple[str, ...]]] = []

    def walk(node: Any, path: tuple[str, ...]) -> None:
        if path and path[0] not in KNOWN_PARTS:           # an unknown top-level part: restricted whatever it holds
            if isinstance(node, dict):
                for key, value in node.items():
                    walk(value, path + (str(key),))
            elif isinstance(node, list):
                for item in node:
                    walk(item, path)
            elif isinstance(node, str):
                out.append(("/".join(path), node, RESTRICTED, ()))
            return
        if isinstance(node, dict):
            personal = node.get("type") == PERSONAL_WORKSPACE
            for key, value in node.items():
                if personal and key == "name" and isinstance(value, str):
                    out.append(("/".join(path + ("name",)), value, RESTRICTED, ()))
                else:
                    walk(value, path + (str(key),))
        elif isinstance(node, list):
            for item in node:
                walk(item, path)
        elif isinstance(node, str):
            level = classify(path, unclassified_as)
            found: tuple[str, ...] = ()
            if level != RESTRICTED:
                found = patterns.found_in(node)
                if found:
                    level = RESTRICTED
            out.append(("/".join(path), node, level, found))
    walk(result, ())
    return out


def text_identities(result: dict, patterns: IdentityPatterns) -> list[tuple[str, tuple[str, ...]]]:
    """(path, pattern names) for each value restricted only because a person is inside its text. Counted apart from
    people: matching a username in a path to an address is guesswork."""
    # The unclassified level doesn't change which values are restricted by content; any level below restricted works.
    return [(path, found) for path, _, _, found in _classified(result, "confidential", patterns) if found]


_SHOWN_KEY = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")


def shown_path(path: str) -> str:
    """A field path safe to print: Microsoft's field names, and "(key not shown)" for any key that isn't a plain word,
    so even an unexpected key can't carry a name."""
    return "/".join(k if _SHOWN_KEY.fullmatch(k) else "(key not shown)" for k in path.split("/"))


def text_identity_line(found: list[tuple[str, tuple[str, ...]]], limit: int = 5) -> str:
    """The summary line: how many values have a person inside their text, and up to `limit` field paths."""
    paths = list(dict.fromkeys(shown_path(p) for p, _ in found))
    where = ""
    if paths:
        more = f" and {len(paths) - limit} more" if len(paths) > limit else ""
        where = f" ({', '.join(paths[:limit])}{more})"
    return f"Values with a person inside text: {len(found)}, classified restricted{where}"


# ---------------------------------------------------------------- access for rules (R-072)

SERVICE_ACCESS = tuple(PARTS.values())


def service_access(scan: dict | None, adapter: str) -> AccessReport:
    """What the latest scan lets a Service rule read. No scan, an incomplete scan or adapter "none" gives no
    Service access at all; a part that is partial or missing is missing for rules, with its reason."""
    def nothing(reason: str) -> AccessReport:
        return AccessReport(frozenset(), {a: reason for a in SERVICE_ACCESS})

    if adapter == "none":
        return nothing("no Power BI Service scan is configured (adapters.service_scanner is none)")
    if scan is None:
        return nothing("no saved Power BI Service scan yet: run python scripts/scan_service.py")
    run = scan.get("run_id", "the latest scan")
    if scan.get("complete") is not True:
        return nothing(f"the latest Service scan ({run}) is incomplete: some workspaces weren't scanned")
    available, missing, notes = set(), {}, {}
    for part, access in PARTS.items():
        info = (scan.get("parts") or {}).get(part) or {"status": MISSING, "reason": "not recorded in the scan"}
        if info.get("status") == PRESENT:
            available.add(access)
        else:
            missing[access] = f"the Service scan's {part} part is {info.get('status')}: {info.get('reason', '')}"
    if scan.get("stand_in"):
        notes[Access.SERVICE_ADMIN_SCAN] = "stand-in: the made-up fixture tenant"
    return AccessReport(frozenset(available), missing, notes)



# ---------------------------------------------------------------- content fingerprint

# What a scan found, without when it ran or how: run ID, times, call counts and batch details are left out, so two
# scans of an unchanged tenant have the same fingerprint (the exposure report shows it instead of the run ID).
FINGERPRINT_KEYS = ("scan_format", "adapter", "stand_in", "complete", "missing_workspaces", "options", "parts",
                    "counts", "result")


def content_fingerprint(scan: dict) -> str:
    import hashlib
    content = {k: scan.get(k) for k in FINGERPRINT_KEYS}
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------- one-line summaries (command and Status screen)

def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def counts_line(counts: dict[str, int]) -> str:
    c = counts
    return (f"{_plural(c['workspaces'], 'workspace')}: {_plural(c['semantic_models'], 'semantic model')} "
            f"({_plural(c['tables'], 'table')}, {_plural(c['columns'], 'column')}, {_plural(c['measures'], 'measure')}, "
            f"{_plural(c['roles'], 'role')}), {_plural(c['reports'], 'report')}, {_plural(c['dashboards'], 'dashboard')}, "
            f"{_plural(c['dataflows'], 'dataflow')}, {_plural(c['data_sources'], 'data source')}")


def parts_lines(parts: dict[str, dict]) -> list[str]:
    missing = [f"{name} ({info.get('reason', '')})" for name, info in parts.items() if info.get("status") == MISSING]
    partial = [f"{name} ({info.get('reason', '')})" for name, info in parts.items() if info.get("status") == PARTIAL]
    return [f"Missing parts: {'; '.join(missing) if missing else 'none'}",
            f"Partial parts: {'; '.join(partial) if partial else 'none'}"]
