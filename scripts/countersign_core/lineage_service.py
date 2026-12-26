"""The scanned side of lineage (lineage step L1, commit 3): the semantic models in a saved Power BI Service scan, each table
traced back like a table on disk, and which reports, dashboards, apps, models and dataflows the scan ties to each model.

    read(project, builder, now, run_id)     Scanned: the scan's models, their tables added to the graph, and its items

Reads saved files only: the scan (scan_store), the tenant capture's app list (tenant_capture) and the activity capture's daily
counts (activity_capture), all of the configured adapter and one tenant. No network. Whatever a scan can't say is a reason,
never an empty list: no scan, an old one, a stale workspace, a model Microsoft couldn't read.

A model is known by its ID. Nothing is joined by name except a query that itself names another model by workspace and name. A
personal workspace's name is a person's name, so it is never shown, and reports in one are only counted. No person field of a
scan, a capture or a log is read here.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any

from . import activity_capture, m_source, scan_store, service_scan, tenant_capture
from .fingerprint import fingerprint
from .lineage_graph import BY_QUERY, UNKNOWN_END, End, Node
from .project import Project
from .rules import Access
from .service_rules import MISSING, NO_MODEL, OUTSIDE, Context, app_copies, gate, load_rulebook, report_link
from .settings import load_setting
from .source_key import SourceRef

SCAN_TABLE = "scanned table"
PERSONAL_WORKSPACE = "(a personal workspace)"
USE_DAYS = 30


@dataclass
class Formula:
    """A measure or calculated column, as lineage_readers.tables_used reads one."""
    table: str
    name: str
    expression: str | None
    calculated: bool = True


@dataclass
class ScanTable:
    name: str
    key: str


@dataclass
class ScanModel:
    id: str
    key: str                                              # svc:model:<ID>
    name: str                                             # safe to show
    raw_name: str
    workspace: str                                        # safe to show
    raw_workspace: str                                    # "" for a personal workspace
    problem: str | None = None                            # none of its tables could be followed, and why
    tables: list[ScanTable] = field(default_factory=list)
    measures: list[Formula] = field(default_factory=list)
    columns: list[Formula] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    feeds: set[str] = field(default_factory=set)          # keys of the models that read this one

    @property
    def label(self) -> str:
        return f"{self.workspace} / {self.name}"


@dataclass
class ScanReport:
    id: str
    name: str
    workspace: str
    workspace_id: str
    model: str | None                                     # the model's ID, when the scan gives one
    state: str                                            # service_rules.report_link's word
    copies: list[tuple[str, str | None]] = field(default_factory=list)        # app copies: (report ID, app ID)
    by_name: int = 0                                      # of those, matched by name: Microsoft gave no link
    personal: bool = False


@dataclass
class ScanItem:
    """A dashboard, dataflow or app, and what it is built on."""
    id: str
    name: str
    workspace: str
    models: set[str] = field(default_factory=set)
    unknown: int = 0                                      # tiles whose model the scan doesn't give


@dataclass
class Scanned:
    adapter: str
    problem: str | None = None                            # nothing from the Service can be said
    run_id: str | None = None
    stand_in: bool = False
    models: list[ScanModel] = field(default_factory=list)
    reports: list[ScanReport] = field(default_factory=list)
    dashboards: list[ScanItem] = field(default_factory=list)
    apps: list[ScanItem] = field(default_factory=list)
    copies_unclear: int = 0                               # app reports whose original can't be told
    app_problem: str | None = None
    unseen: list[str] = field(default_factory=list)       # what the lists can't include, each a not-checked line
    days: dict[str, dict] = field(default_factory=dict)   # day -> its best activity record, within the last USE_DAYS
    wanted_days: int = USE_DAYS
    use_problem: str | None = None
    as_of: str | None = None

    def model(self, model_id: str | None) -> ScanModel | None:
        return next((m for m in self.models if m.id == model_id), None)


def _low(value: Any) -> str:
    return str(value).strip().lower() if isinstance(value, str) else ""


def _dicts(value: Any) -> list[dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _time(value: Any) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def _find(project: Project, adapter: str, run_id: str | None, now: dt.datetime,
          hours: int) -> tuple[dict | None, str | None, dt.datetime]:
    """(the scan, why it can't be used, the time it is judged at)."""
    if run_id:
        saved = scan_store.load(project, run_id)
        return saved, gate(saved, saved.get("adapter")), _time(saved.get("started_at")) or now
    try:
        saved = scan_store.latest_for(project, adapter) if adapter != "none" else None
    except scan_store.ScanStoreError as e:
        return None, str(e), now
    problem = gate(saved, adapter)
    if problem or saved is None:
        return saved, problem, now
    started = _time(saved.get("server_started_at")) or _time(saved.get("started_at"))
    if started is None or now - started >= dt.timedelta(hours=hours):
        return saved, f"the newest Service scan is older than service_scan.full_scan_every_hours ({hours}): run a new scan", now
    return saved, None, now


def read(project: Project, builder, now: dt.datetime, run_id: str | None = None) -> Scanned:
    """Raises SettingsError on a broken setting, and ScanStoreError when a named run can't be read."""
    adapter = load_setting(project, "adapters.service_scanner")
    book = load_rulebook(project)
    saved, problem, at = _find(project, adapter, run_id, now, book.full_scan_every_hours)
    if saved is not None:
        adapter = saved.get("adapter") or adapter
    out = Scanned(adapter, problem, (saved or {}).get("run_id"), bool((saved or {}).get("stand_in")))
    if problem or saved is None:
        return out
    out.as_of = saved.get("server_started_at") or saved.get("started_at")
    ctx = Context(saved, book, at)
    workspaces = _dicts((saved.get("result") or {}).get("workspaces"))
    _Scan(builder, ctx, out).read(workspaces)
    builder.settle()
    if load_setting(project, "service_scan.exclude_personal_workspaces"):
        out.unseen.append("Personal workspaces: not scanned (service_scan.exclude_personal_workspaces is on)")
    stale = sum(1 for w in workspaces if ctx._stale_reason(w.get("id")))
    if stale:
        out.unseen.append(f"Stale workspaces: {stale}, whose rescan failed, so what they hold may have changed")
    _apps(project, out, saved.get("tenant_key"), builder, at, run_id is not None)
    _use(project, out, saved.get("tenant_key"), at)
    return out


class _Scan:
    def __init__(self, builder, ctx: Context, out: Scanned):
        self.b, self.ctx, self.out = builder, ctx, out
        self.raw: dict[str, tuple[dict, dict]] = {}       # model ID -> (its record, its workspace)

    def workspace_name(self, w: dict) -> str:
        if w.get("type") == service_scan.PERSONAL_WORKSPACE:
            return PERSONAL_WORKSPACE
        return self.b.safe(str(w.get("name") or "(no name)"))

    def read(self, workspaces: list[dict]) -> None:
        for w in workspaces:
            for d in _dicts(w.get("datasets")):
                if _low(d.get("id")):
                    self.raw[_low(d["id"])] = (d, w)
        for model_id, (d, w) in sorted(self.raw.items()):
            personal = w.get("type") == service_scan.PERSONAL_WORKSPACE
            self.out.models.append(ScanModel(model_id, f"svc:model:{model_id}", self.b.safe(str(d.get("name") or "(no name)")),
                                             str(d.get("name") or ""), self.workspace_name(w),
                                             "" if personal else str(w.get("name") or "")))
        for m in self.out.models:                         # every table's key first: a query may name another model's table
            self._tables(m, *self.raw[m.id])
        for m in self.out.models:
            if m.problem is None:
                self._trace(m, self.raw[m.id][0])
        self._upstream(workspaces)
        self._reports(workspaces)
        self._dashboards(workspaces)

    # ---- models and their tables
    def _tables(self, m: ScanModel, d: dict, w: dict) -> None:
        access, _ = self.ctx.access(w, d)
        tables = _dicts(d.get("tables"))
        if not access.has(Access.SERVICE_SCAN_SCHEMA):
            m.problem = access.why_missing(Access.SERVICE_SCAN_SCHEMA)
        elif not tables:
            m.problem = "the scan lists no tables for this model"
        elif not access.has(Access.SERVICE_SCAN_EXPRESSIONS) and not any(t.get("source") for t in tables):
            m.problem = access.why_missing(Access.SERVICE_SCAN_EXPRESSIONS)
        if m.problem:
            m.problem = self.b.safe(m.problem)
            return
        hidden = 0
        for t in sorted(tables, key=lambda t: str(t.get("name") or "")):
            name = str(t.get("name") or "")
            if self.b.patterns.found_in(name):
                hidden += 1
            shown = f"(name not shown {hidden})" if self.b.patterns.found_in(name) else name
            m.tables.append(ScanTable(name, f"svc:table:{m.id}:{shown}"))
            m.measures += [Formula(name, str(x.get("name") or ""), x.get("expression")) for x in _dicts(t.get("measures"))]
            m.columns += [Formula(name, str(x.get("name") or ""), x.get("expression"), bool(x.get("expression")))
                          for x in _dicts(t.get("columns"))]

    def _trace(self, m: ScanModel, d: dict) -> None:
        queries, params = {}, {}
        for e in _dicts(d.get("expressions")):
            name, text = str(e.get("name") or ""), str(e.get("expression") or "")
            value = m_source.parameter_value(text)
            if value is not None:
                params[name] = value
            queries[name] = text
        texts: dict[str, list[str]] = {}
        for t in _dicts(d.get("tables")):
            texts.setdefault(str(t.get("name") or ""), []).extend(
                s["expression"] for s in _dicts(t.get("source")) if isinstance(s.get("expression"), str))
        g = self.b.graph
        for t in m.tables:
            origins = [o for text in texts[t.name] for o in m_source.sources_of(text, queries, params, self.b.max_depth)]
            g.add(Node(t.key, SCAN_TABLE, f"{m.label} / {self.b.safe(t.name)}", fingerprint=fingerprint(texts[t.name]),
                       native=any(o.native for o in origins),
                       personal=any(self.b.patterns.found_in(text) for text in texts[t.name])))
            if not origins:
                g.end(t.key, End(UNKNOWN_END, "the scan gives no query for this table"))
            for o in origins:
                node, end = self.b.origin(o, t.key, self._other_model)
                if node is not None:
                    g.link(node, t.key, "reads", BY_QUERY, "scan")
                if end is not None:
                    g.end(t.key, end)

    def _other_model(self, o: m_source.Origin, ref: SourceRef) -> tuple[str | None, End | None]:
        """A query on another model in the Service: found by the workspace and the name the query gives, in this scan."""
        name = self.b.safe(o.database or "(not named)")
        workspace = (o.server or "").rstrip("/").rpartition("/")[2].replace("%20", " ").lower()
        found = [m for m in self.out.models if o.database and m.raw_name.lower() == o.database.lower()
                 and m.raw_workspace.lower() == workspace and workspace]
        if len(found) != 1:
            entry = self.b.declared_for(ref)
            if not found and entry is not None:
                key = self.b.graph.add(Node(f"model:{self.b._hash(ref.key)}", "Power BI model", name,
                                            source=self.b.source_label(ref, o.type)))
                self.b.declare(entry, key)
                return key, None
            return None, End(UNKNOWN_END, f"it reads the model {name}, which " + (
                "more than one scanned model could be" if found else "isn't in the scan"), "model")
        other = found[0]
        if o.reason or other.problem:
            return None, End(UNKNOWN_END, f"it reads the model {name}: {self.b.safe(o.reason or other.problem)}")
        used, why = ({o.name}, None) if o.name else self.b.tables_used(other, [o.dax or ""])
        tables = {t.name.lower(): t for t in other.tables}
        if why or not used or any(u.lower() not in tables for u in used):
            return None, End(UNKNOWN_END, f"it reads the model {name}, but which of its tables couldn't be worked out")
        key = self.b.graph.add(Node(f"query:{other.key}:{self.b._hash(o.name or o.dax or '')}", "query on another model",
                                    f"the model {name}", source=self.b.source_label(ref, o.type)))
        for u in sorted(used):
            self.b.graph.link(tables[u.lower()].key, key, "reads", BY_QUERY, "scan")
        return key, None

    def _upstream(self, workspaces: list[dict]) -> None:
        flows = {_low(f.get("objectId") or f.get("id")): self.b.safe(str(f.get("name") or "(no name)"))
                 for w in workspaces for f in _dicts(w.get("dataflows"))}
        for m in self.out.models:
            d = self.raw[m.id][0]
            for u in _dicts(d.get("upstreamDataflows")):
                name = flows.get(_low(u.get("targetDataflowId")), "(not in the scan)")
                m.notes.append(f"it reads the dataflow {name}; the scan doesn't say which table does")
            for u in _dicts(d.get("upstreamDatasets")):
                other = self.out.model(_low(u.get("targetDatasetId")))
                m.notes.append(f"it reads the model {other.name if other else '(not in the scan)'}; the scan doesn't say which "
                               "table does")
                if other:
                    other.feeds.add(m.key)

    # ---- reports and dashboards
    def _reports(self, workspaces: list[dict]) -> None:
        ids = {_low(w.get("id")) for w in workspaces}
        personal = untold = 0
        for w in workspaces:
            listed = [r if isinstance(r, dict) else {} for r in w.get("reports") or []]
            copies, unclear = app_copies(w)
            untold += len(unclear)
            mine: dict[int, ScanReport] = {}
            for i, r in enumerate(listed):
                if i in copies:
                    continue
                state, _, _ = report_link(r, w, self.raw, ids, self.ctx)
                own = w.get("type") == service_scan.PERSONAL_WORKSPACE
                personal += own
                report = ScanReport(_low(r.get("id")), self.b.safe(str(r.get("name") or "(no name)")), self.workspace_name(w),
                                    _low(w.get("id")), _low(r.get("datasetId")) or None, state, personal=own)
                mine[i] = report
                self.out.reports.append(report)
            for i, copy in copies.items():
                mine[copy.original].copies.append((_low(listed[i].get("id")), _low(listed[i].get("appId")) or None))
                mine[copy.original].by_name += copy.by_name
        self.out.reports.sort(key=lambda r: (r.workspace.lower(), r.name.lower(), r.id))
        for state, words in ((OUTSIDE, "Reports whose model isn't in the scan"), (MISSING, "Reports whose model is missing from its "
                             "workspace in the scan"), (NO_MODEL, "Reports whose model the scan doesn't give (paginated reports)")):
            found = [r for r in self.out.reports if r.state == state]
            if found:
                self.out.unseen.append(f"{words}: {len(found)} ({_some([r.name for r in found if not r.personal])})")
        self.out.copies_unclear = untold
        if untold:
            self.out.unseen.append(f"App reports whose original can't be told, so each counts as a report of its own: {untold}")
        if personal:
            self.out.unseen.append(f"Reports in personal workspaces: {personal}, counted here and not named")

    def _dashboards(self, workspaces: list[dict]) -> None:
        by_report = {r.id: r.model for r in self.out.reports}
        by_report |= {copy: r.model for r in self.out.reports for copy, _ in r.copies}
        for w in workspaces:
            if w.get("type") == service_scan.PERSONAL_WORKSPACE:
                continue
            for d in _dicts(w.get("dashboards")):
                item = ScanItem(_low(d.get("id")), self.b.safe(str(d.get("displayName") or d.get("name") or "(no name)")),
                                self.workspace_name(w))
                for tile in _dicts(d.get("tiles")):
                    model = _low(tile.get("datasetId")) or by_report.get(_low(tile.get("reportId")))
                    if model:
                        item.models.add(model)
                    else:
                        item.unknown += 1
                self.out.dashboards.append(item)
        self.out.dashboards.sort(key=lambda d: (d.workspace.lower(), d.name.lower(), d.id))
        unknown = sum(d.unknown for d in self.out.dashboards)
        if unknown:
            self.out.unseen.append(f"Dashboard tiles whose model the scan doesn't give: {unknown}")


def _some(names: list[str], most: int = 5) -> str:
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "") if names else "not named"


# ---------------------------------------------------------------- apps and use

def _apps(project: Project, out: Scanned, tenant: str | None, builder, now: dt.datetime, named: bool) -> None:
    """Apps, from their copies in the scan; their names and the ones with no copy from the tenant capture."""
    apps: dict[str, ScanItem] = {}
    for r in out.reports:
        for _, app in r.copies:
            if app:
                item = apps.setdefault(app, ScanItem(app, "(name not known: no tenant capture)", r.workspace))
                if r.model:
                    item.models.add(r.model)
    try:
        capture = tenant_capture.latest_for(project, out.adapter)
    except scan_store.ScanStoreError:
        capture = None
    part = ((capture or {}).get("parts") or {}).get("apps") or {}
    hours = int(load_setting(project, "tenant_capture.max_age_hours"))
    at = _time((capture or {}).get("started_at"))
    if capture is None or capture.get("tenant_key") != tenant:
        out.app_problem = "no tenant capture of this tenant, so only apps with a copy in the scan are listed"
    elif not named and (at is None or now - at >= dt.timedelta(hours=hours)):
        out.app_problem = "the tenant capture is older than tenant_capture.max_age_hours, so its apps aren't used"
    elif part.get("state") not in (tenant_capture.PRESENT, tenant_capture.PARTIAL):
        out.app_problem = "the tenant capture has no apps part"
    else:
        without = []
        for a in _dicts((capture.get("data") or {}).get("apps")):
            name = builder.safe(str(a.get("name") or "(no name)"))
            if _low(a.get("id")) in apps:
                apps[_low(a["id"])].name = name
            else:
                without.append(name)
        if without:
            out.unseen.append(f"Apps with no copy in the scan, so what they hold isn't known: {len(without)} ({_some(sorted(without))})")
        if part["state"] == tenant_capture.PARTIAL:
            out.app_problem = "the tenant capture's list of apps is partial"
    if out.app_problem:
        out.unseen.append(f"Apps: {out.app_problem}")
    out.apps = sorted(apps.values(), key=lambda a: (a.name.lower(), a.id))


def _use(project: Project, out: Scanned, tenant: str | None, now: dt.datetime) -> None:
    held = activity_capture.best_days(project, out.adapter, tenant, USE_DAYS, now)
    today = now.astimezone(dt.timezone.utc).date().isoformat()
    out.days = {day: record for day, (_, record) in held.items() if day <= today}
    if not out.days:
        out.use_problem = f"not captured: no activity capture has a day in the last {USE_DAYS} (scan_service.py --activity)"


@dataclass
class Seen:
    """How often something was used, from the activity log. Counts of events, never of people."""
    problem: str | None = None                            # not captured: no number at all
    until: str = ""
    complete: int = 0
    partial: int = 0
    missing: int = 0
    counts: dict[str, int] = field(default_factory=dict)          # kinds of use
    access: dict[str, int] = field(default_factory=dict)          # shared, app installed: access, not use
    aside: dict[str, int] = field(default_factory=dict)           # known activities that aren't use, by kind
    unmapped: dict[str, int] = field(default_factory=dict)        # activities nobody mapped, by name


USE_SHOWN = ("viewed", "exported or printed", "Excel", "outside tool", "subscription", "Copilot")


def seen(out: Scanned, wanted) -> Seen:
    """The use of whatever `wanted` (a test on one count's kind, item and model) picks."""
    if out.problem or out.use_problem:
        return Seen(out.use_problem or out.problem)
    states = [d["state"] for d in out.days.values()]
    result = Seen(None, max(out.days), states.count(activity_capture.PRESENT), states.count(activity_capture.PARTIAL),
                  out.wanted_days - len(states), {k: 0 for k in USE_SHOWN})
    for record in out.days.values():
        for c in record.get("counts") or []:
            if not wanted(c):
                continue
            kind = activity_capture.kind_of(c["activity"])
            if kind in result.counts:
                result.counts[kind] += c["n"]
            elif kind == activity_capture.NOT_MAPPED:
                result.unmapped[c["activity"]] = result.unmapped.get(c["activity"], 0) + c["n"]
            elif "access" in kind:
                result.access[kind] = result.access.get(kind, 0) + c["n"]
            else:
                result.aside[kind] = result.aside.get(kind, 0) + c["n"]
    return result


def unlisted_reports(out: Scanned) -> dict[str | None, set[str]]:
    """Reports the activity log names and the scan doesn't have: {model ID, or None when the log gives none: report IDs}."""
    known = {r.id for r in out.reports} | {copy for r in out.reports for copy, _ in r.copies}
    found: dict[str | None, set[str]] = {}
    for record in out.days.values():
        for c in record.get("counts") or []:
            if c["kind"] == "report" and c["item"] not in known:
                found.setdefault(c.get("model"), set()).add(c["item"])
    return found


def deleted_reports(out: Scanned) -> set[str]:
    """Reports the activity log says were deleted: why some it names aren't in the scan."""
    return {c["item"] for record in out.days.values() for c in record.get("counts") or []
            if c["kind"] == "report" and c["activity"].lower() == "deletereport"}
