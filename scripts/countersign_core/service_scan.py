"""The Power BI Service scan (Connectors step C1a, R-073): read a tenant's metadata and work out what it holds.

Read only, and metadata only: workspaces, semantic models (tables, columns, measures, roles), reports,
dashboards, dataflows, data sources and lineage. Never data rows, never a write, never capacity.

    Scanner              what an adapter provides: modified_workspaces, request_scan, scan_status, scan_result
    FixtureScanner       the made-up tenant in fixtures/powerbi_service/ (no network at all)
    scanner_for(project) the scanner adapters.service_scanner names; None for "none"
    run_scan(...)        list workspaces, scan them in batches of 100, wait for each, merge: one scan record
    work_out_parts(...)  which parts the scan has (present, partial or missing) and why (R-072)
    count(result)        every count shown anywhere, computed here by code (never by AI)
    classify(path)       restricted (people, RLS filters) or the organization's unclassified level (R-037)
    service_access(...)  the scan as a rules.AccessReport, so a rule that needs a missing part is not checked

The real Microsoft client (powerbi_admin_api, step C1b) plugs in as another Scanner. Nothing here imports a
network library, the AI gateway or the MCP server, and nothing from a scan is sent to AI in this step.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol

from .project import Project
from .rules import Access, AccessReport
from .settings import load_setting

ADAPTERS = ("none", "fixture")           # built in C1a; powerbi_admin_api comes in C1b
FIXTURE_DIR = Path("fixtures") / "powerbi_service" / "contoso"

BATCH_SIZE = 100                         # Microsoft: 1 to 100 workspace IDs per getInfo call
DEADLINE_SECONDS = 15 * 60               # how long one batch may take before it counts as failed
POLL_FIRST, POLL_MAX = 5.0, 30.0         # seconds between scan status calls: 5, 10, 20, 30, 30, ...
SUCCEEDED = "Succeeded"                  # the only status that means done; anything else is not finished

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


class ScanError(Exception):
    """One batch could not be scanned. The run goes on and is saved as incomplete."""


class ScanStopped(Exception):
    """The whole scan must stop (for example sign-in refused). Nothing is saved."""


class Scanner(Protocol):
    name: str
    stand_in: bool

    def modified_workspaces(self, exclude_personal: bool, exclude_inactive: bool) -> list[str]: ...
    def request_scan(self, workspace_ids: list[str], options: dict[str, bool]) -> str: ...
    def scan_status(self, scan_id: str) -> str: ...
    def scan_result(self, scan_id: str) -> dict: ...


# ---------------------------------------------------------------- the fixture tenant

class FixtureScanner:
    """Answers like Microsoft's scanner APIs, from a made-up tenant on disk. No network.

    Each batch is cut from scan_result.json, leaving out what the options or the tenant's settings
    (tenant_settings.json) say Power BI would leave out, so the parts code runs as it would for a real tenant.
    `statuses` is the sequence of scan states each batch reports before its last one repeats.
    """

    name = "fixture"
    stand_in = True

    def __init__(self, folder: Path, statuses: Iterable[str] = ("NotStarted", SUCCEEDED)):
        self.folder = folder
        self.tenant = json.loads((folder / "scan_result.json").read_text(encoding="utf-8"))
        self.modified = [w["id"] for w in json.loads((folder / "modified.json").read_text(encoding="utf-8"))]
        self.settings = json.loads((folder / "tenant_settings.json").read_text(encoding="utf-8"))
        self.statuses = list(statuses)
        self.jobs: dict[str, dict] = {}
        self.calls: list[tuple[str, Any]] = []

    def _workspace(self, workspace_id: str) -> dict | None:
        return next((w for w in self.tenant["workspaces"] if w["id"] == workspace_id), None)

    def modified_workspaces(self, exclude_personal: bool, exclude_inactive: bool) -> list[str]:
        self.calls.append(("modified", (exclude_personal, exclude_inactive)))
        found = []
        for workspace_id in self.modified:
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
    raise ValueError(f"adapters.service_scanner: {adapter} isn't built yet")    # settings already refuse it


# ---------------------------------------------------------------- running a scan

def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Clock:
    """Time for polling; tests replace it so no test ever sleeps."""
    now: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep


class SimulatedClock(Clock):
    """Time that moves only when someone waits: the fixture's polling takes no real time, and tests use it to
    run a 15-minute deadline in an instant."""

    def __init__(self) -> None:
        self.elapsed = 0.0
        self.waits: list[float] = []
        super().__init__(now=lambda: self.elapsed, sleep=self._sleep)

    def _sleep(self, seconds: float) -> None:
        self.waits.append(seconds)
        self.elapsed += seconds


def batches(ids: list[str], size: int = BATCH_SIZE) -> list[list[str]]:
    return [ids[i:i + size] for i in range(0, len(ids), size)]


def _wait(scanner, scan_id: str, clock: Clock, deadline_seconds: float) -> str | None:
    """Poll until Succeeded. Any other status is not finished. Returns None when done, else the last status seen
    when the time ran out."""
    started, interval, status = clock.now(), POLL_FIRST, None
    while True:
        status = scanner.scan_status(scan_id)
        if status == SUCCEEDED:
            return None
        if clock.now() - started + interval > deadline_seconds:
            return status
        clock.sleep(interval)
        interval = min(interval * 2, POLL_MAX)


def _merge(into: dict, result: dict) -> None:
    into["workspaces"].extend(result.get("workspaces") or [])
    for key in ("datasourceInstances", "misconfiguredDatasourceInstances"):
        if key not in result:
            continue
        have = into.setdefault(key, [])
        seen = {d.get("datasourceId") for d in have}
        have.extend(d for d in result[key] if d.get("datasourceId") not in seen)


def run_scan(scanner, options: dict[str, bool], filters: dict[str, bool], *, clock: Clock | None = None,
             deadline_seconds: float = DEADLINE_SECONDS, unclassified_as: str = "confidential",
             started: dt.datetime | None = None) -> dict:
    """One full scan: every workspace (after the filters), in batches. A failed or unfinished batch is recorded
    and makes the scan incomplete; it never looks like success. ScanStopped (sign-in refused) propagates."""
    clock = clock or (SimulatedClock() if scanner.stand_in else Clock())   # a stand-in never really waits
    started = started or utc_now()
    ids = scanner.modified_workspaces(filters["exclude_personal_workspaces"], filters["exclude_inactive_workspaces"])
    merged: dict = {"workspaces": []}
    records = []
    for batch in batches(ids):
        record: dict = {"workspaces": len(batch), "status": "failed"}
        try:
            scan_id = scanner.request_scan(batch, options)
            unfinished = _wait(scanner, scan_id, clock, deadline_seconds)
            if unfinished is not None:
                record["reason"] = (f"scan status was still {unfinished!r} after {int(deadline_seconds)} seconds; "
                                    f"only {SUCCEEDED} counts as finished")
            else:
                _merge(merged, scanner.scan_result(scan_id))
                record["status"] = SUCCEEDED
        except ScanError as e:
            record["reason"] = str(e)
        if record["status"] != SUCCEEDED:
            record["workspace_ids"] = list(batch)
        records.append(record)
    complete = all(r["status"] == SUCCEEDED for r in records)
    parts = work_out_parts(merged, options, records)
    return {
        "scan_format": 1,
        "adapter": scanner.name,
        "stand_in": bool(scanner.stand_in),
        "started_at": iso(started),
        "finished_at": iso(utc_now()),
        "options": {**{k: bool(options[k]) for k in OPTIONS}, **{k: bool(filters[k]) for k in WORKSPACE_FILTERS}},
        "complete": complete,
        "batches": records,
        "parts": parts,
        "counts": count(merged),
        "sensitivity": {"default": unclassified_as, RESTRICTED: sorted(PERSON_LISTS | PERSON_KEYS | RESTRICTED_TEXT_KEYS),
                        "note": "people's identities and RLS filter text are restricted and never sent to AI; "
                                "everything else counts as the organization's unclassified level"},
        "result": merged,
    }


# ---------------------------------------------------------------- parts (R-072)

def _datasets(result: dict) -> list[dict]:
    return [d for w in result.get("workspaces") or [] for d in w.get("datasets") or []]


def _names(items: list[dict], limit: int = 5) -> str:
    names = [str(i.get("name") or i.get("id") or "?") for i in items]
    more = f" and {len(names) - limit} more" if len(names) > limit else ""
    return ", ".join(names[:limit]) + more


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
        if datasets and not with_tables:
            why = f"requested, but none of {len(datasets)} semantic models came back with tables"
            parts["dataset_schema"] = {"status": MISSING, "reason": f"{why}; {UNKNOWN_CAUSE}" if silent else
                                       f"{why}: each reported a schema retrieval error ({_names(errors)})"}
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


def pieces(result: dict, unclassified_as: str = "confidential") -> list[tuple[str, str, str]]:
    """(path, text, level) for every text value in a scan result: what a later step would have to hand the
    gateway, each with the level it must carry."""
    out: list[tuple[str, str, str]] = []

    def walk(node: Any, path: tuple[str, ...]) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                walk(value, path + (str(key),))
        elif isinstance(node, list):
            for item in node:
                walk(item, path)
        elif isinstance(node, str):
            out.append(("/".join(path), node, classify(path, unclassified_as)))
    walk(result, ())
    return out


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
