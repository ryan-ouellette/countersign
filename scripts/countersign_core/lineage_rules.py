"""model.table.lineage (R-051, lineage step L1): each Power BI table traced back to where its data comes from, or flagged.

    run(project)       build the graph (lineage_readers.build, lineage_service.read) and one row for every table of the model
                       files and of the scanned models, and what uses each model (lineage_usage.work_out): LineageReport
    count_lines(...)   a saved scan's lineage in numbers and fixed words only (scan_lineage.py --scan-counts)

    Traced             passed        every branch ends at a file a record or a dbt seed names
    Declared source    passed        every branch ends well, and at least one at a source the organization declared
    Partly traced      failed        at least one branch ends well and at least one doesn't
    Broken chain       failed        Countersign looked, and nothing builds or declares what it reached
    No source          passed        typed in or calculated, as a note (failed when model_checks.lineage.no_source is fail)
    Couldn't check     not checked   a query it can't read, no reader for that warehouse, a loop, too many steps

A table that comes from a personal location fails whatever its status, unless model_checks.lineage.personal_storage is note.
Not checked never counts as passed. Rows name tables, warehouses by their label, files by name and roles or teams: never a
person, a path, a server or a formula. The to-do cards are text: nothing here signs, accepts or changes anything.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Any

from . import catalog_store, lineage_service, metric_link, rules
from .fingerprint import fingerprint
from .lineage_graph import (BROKEN, BROKEN_END, COULDNT, DECLARED, NO_SOURCE, PARTLY, STATUSES, TRACED, TYPED, UNKNOWN_END,
                            Reached, Trace, status_of, trace)
from .lineage_readers import MAX_BUILDERS, Built, Possible, build
from .pbip_model import resolve_folder
from .lineage_service import Scanned
from .lineage_usage import Usage, work_out
from .project import Project
from .settings import load_setting

RULE = "model.table.lineage"
REQUIREMENT = "R-051"
WHOLE_MODEL = "(the whole model)"
UNREAD_FILES = "(tables in files that weren't read)"
NO_OWNER = "No owner set"
IN_CATALOG = "An owner is set in the catalog (not named here)"
FORMAT = 4


@dataclass
class Row:
    model: str                          # the name to show
    model_key: str
    table: str
    key: str | None                     # its node; None when the model couldn't be read
    lineage: str                        # one of STATUSES
    status: str                         # rules.PASSED, FAILED or NOT_CHECKED
    reasons: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)      # the organization's words for where it comes from
    owner: str = NO_OWNER
    native: bool = False
    personal: bool = False
    todo: list[str] = field(default_factory=list)
    ends: tuple = ()                    # how its branches end (End), for the counts
    builders: list[str] = field(default_factory=list)     # what could fill a table nothing builds: notes, never evidence
    remarks: list[str] = field(default_factory=list)      # what the warehouse says beside the branches (dbt and the warehouse differ)

    @property
    def subject(self) -> str:
        return f"{self.model} / {self.table}"

    def as_dict(self) -> dict[str, Any]:
        return {"rule": RULE, "subject": self.subject, "lineage": self.lineage, "status": self.status,
                "reasons": self.reasons, "notes": self.notes, "sources": self.sources, "owner": self.owner,
                "native": self.native, "personal": self.personal, "possible_builders": self.builders, "remarks": self.remarks}

    def line(self) -> str:
        shown = {rules.PASSED: "OK", rules.FAILED: "FAIL", rules.NOT_CHECKED: "NOT CHECKED"}[self.status]
        return f"[{shown}] {RULE}  {self.subject}: {self.lineage.lower()}: " + "; ".join(self.reasons or self.notes)


@dataclass
class LineageReport:
    adapter: str
    problem: str | None
    rows: list[Row]
    models: list[tuple[str, int]]       # (name, automatic date tables left out)
    notes: list[str]
    built: Built | None
    checked_at: str
    scanned: Scanned | None = None
    scan_rows: list[Row] = field(default_factory=list)            # the scanned models' tables, counted apart
    usage: dict[str, Usage] = field(default_factory=dict)         # pbi:<model> or svc:model:<ID> -> what uses it

    @staticmethod
    def counts(rows: list[Row]) -> dict[str, int]:
        return {s: sum(1 for r in rows if r.status == s) for s in (rules.PASSED, rules.FAILED, rules.NOT_CHECKED)}

    def content(self) -> dict[str, Any]:
        """Everything but times: the same inputs give the same bytes, whatever order they were read in."""
        graph = self.built.graph.as_dict() if self.built else {"nodes": [], "edges": []}
        return {"problem": self.problem, **graph, "rows": [r.as_dict() for r in sorted(self.rows, key=lambda r: r.subject)],
                "notes": self.notes,
                "scan": {"problem": self.scanned.problem if self.scanned else None,
                         "stand_in": bool(self.scanned and self.scanned.stand_in),
                         "rows": [{**r.as_dict(), "model_key": r.model_key}
                                  for r in sorted(self.scan_rows, key=lambda r: (r.subject, r.model_key))],
                         "not_listed": self.scanned.unseen if self.scanned else []},
                "used_by": {k: self.usage[k].as_dict() for k in sorted(self.usage)}}

    def as_dict(self) -> dict[str, Any]:
        content = self.content()
        return {"lineage_format": FORMAT, "content_fingerprint": fingerprint(content), "content": content,
                "inputs": {"built_at": self.checked_at, "adapter": self.adapter,
                           "dbt_manifests": self.built.inputs if self.built else {},
                           "warehouse_reads": self.built.reads if self.built else {},
                           "service_scan": self.scanned.run_id if self.scanned else None,
                           "seen": {k: vars(u.seen) for k, u in sorted(self.usage.items())}}}

    def rollup_line(self, scan: bool = False) -> str:
        c = self.counts(self.scan_rows if scan else self.rows)
        return (f"{REQUIREMENT}{', scanned models' if scan else ''}: {c['passed']} passed, {c['failed']} failed, "
                f"{c['not checked']} not checked. Not checked never counts as passing.")


# ---------------------------------------------------------------- owners

def _roles(project: Project) -> dict[str, str]:
    """Signer ID -> signing role. Only the role is ever used: an ID names a person."""
    from .identity import IdentityError, identity_source
    try:
        return {sid: s.role for sid, s in identity_source(project).people().items() if s.role}
    except (IdentityError, OSError, ValueError):
        return {}


@dataclass
class ModelOwners:
    """The steps after lineage.owners, worked out once per model."""
    teams: str | None = None            # the workspace's owning teams (service_rules.owning_teams)
    role: str | None = None             # the signing role of the model's owner
    in_catalog: bool = False            # the catalog holds an owner for the model's metrics; only a hash of who


def _workspace_teams(owning_teams: list[dict], workspace: str, unsafe) -> str | None:
    """The owning teams of a workspace, as settings write them. One with a person inside it is never shown."""
    name = workspace.strip().lower()
    found = {str(g).strip() for team in owning_teams for g in team["groups"]
             if name and any(fnmatchcase(name, str(p).strip().lower()) for p in team["workspaces"])}
    return ", ".join(sorted(g for g in found if g and not unsafe(g))) or None


def _catalog_owners(project: Project, now: dt.datetime) -> tuple[set[str], str | None]:
    """(keys of the models whose metrics have an owner in the newest catalog read, why the catalog couldn't be asked). The read
    holds people only as hashes, so nobody can be named from here."""
    adapter = load_setting(project, "adapters.governance_catalog")
    if adapter == "none":
        return set(), None
    try:
        saved = catalog_store.latest_for(project, adapter)
    except catalog_store.scan_store.ScanStoreError:
        return set(), "the newest catalog read can't be read"
    stale = catalog_store.freshness(saved, int(load_setting(project, "catalog.max_age_hours")), now)
    if stale or saved is None:
        return set(), (stale or "").removeprefix("not checked: ")
    read = saved.get("read") or {}
    owned = {uid for m in read.get("metrics") or [] if (m.get("attributes") or {}).get("business_owner")
             for uid in m.get("models") or []}
    return {str(r["model_key"]).lower() for r in read.get("models") or [] if r.get("model_key") and r.get("uid") in owned}, None


def owner_of(key: str, traced: Trace, owners: list[dict], model: ModelOwners) -> str:
    """Who to ask: the declared source's team, then lineage.owners (first match), the workspace's owning teams, the role of the
    model's owner, and last that the catalog holds an owner."""
    teams = sorted({n.owner for n in traced.declared if n.owner})
    if teams:
        return ", ".join(teams)
    for entry in owners:
        wanted = entry["match"].lower()
        if fnmatchcase(key.lower(), wanted) or key.lower().startswith(wanted.rstrip(":") + ":"):
            return entry["owner"]
    return model.teams or model.role or (IN_CATALOG if model.in_catalog else NO_OWNER)


# ---------------------------------------------------------------- what to do about a gap (text only)

EXCEPTION = "Accept as an exception: not built yet. Signing exceptions comes in a later step"


def cards(ends: tuple[Reached, ...], owner: str, possible: dict[str, Possible]) -> list[str]:
    out: list[str] = []
    for r in ends:
        if r.end.state not in (BROKEN_END, UNKNOWN_END):
            continue
        gap, name = r.end.gap, r.node.label
        maybe = possible.get(r.node.key)
        if maybe is not None and maybe.names:
            out.append(f"Ask whether {' or '.join(maybe.names[:MAX_BUILDERS])} fills {name}. If so, declare it under "
                       "lineage.declared_sources")
        if gap == "table":
            out += [f"Add the missing link: nothing builds {name}. A dbt model, or a load record that names it, closes the gap",
                    "Explain how it's loaded: add it under lineage.declared_sources in governance/organization.yml:\n"
                    "    - id: <short-name>\n      label: <what people call it>\n      kind: <for example nightly load>\n"
                    "      owner: <a team or role>\n      matches: [{warehouse: <its name>, schema: <schema>, table: <table>}]"]
        elif gap in ("file", "web"):
            address = f"{{host: {name}}}" if gap == "web" else "{path: '<the share or folder>*'}"
            out.append(f"Say what it is: add {name} under lineage.declared_sources in governance/organization.yml:\n"
                       "    - id: <short-name>\n      label: <what people call it>\n      kind: <for example shared file>\n"
                       f"      owner: <a team or role>\n      matches: [{address}]")
        elif gap == "personal":
            out.append("Move it: a personal location can't be declared. Put the file on a shared location and point the table "
                       "there")
        elif gap == "reader":
            out.append(f"Connect the warehouse: add it to lineage.warehouses with its dbt manifest or load records, or declare "
                       f"{name} as a source")
        elif gap == "read":
            out.append(f"Look again at {name}: read its warehouse again (python scripts/scan_warehouse.py --read), or ask its admin for a "
                       "new export (--export-sql prints what to run). If a part was refused, its admin can check the grants: --setup-sql")
        elif gap == "share":
            out.append(f"Say what the share is: add {name} under lineage.declared_sources in governance/organization.yml:\n"
                       "    - id: <short-name>\n      label: <what people call it>\n      kind: share from another company\n"
                       "      owner: <a team or role>\n      matches: [{warehouse: <its name>, database: <the shared database>}]")
        elif gap == "model":
            out.append("Add the other model's folder to model_source.folders or lineage.extra_folders, so it can be followed")
    if any(r.end.state == BROKEN_END for r in ends):
        out.append(EXCEPTION)
    if out and owner == NO_OWNER:
        out.append("Set an owner: add a line under lineage.owners, so someone is asked")
    return list(dict.fromkeys(out))


# ---------------------------------------------------------------- the rows

def _result(lineage: str, personal: bool, checks: dict) -> str:
    if personal and checks["personal_storage"] == "fail":
        return rules.FAILED
    if lineage == NO_SOURCE:
        return rules.FAILED if checks["no_source"] == "fail" else rules.PASSED
    return {TRACED: rules.PASSED, DECLARED: rules.PASSED, PARTLY: rules.FAILED, BROKEN: rules.FAILED,
            COULDNT: rules.NOT_CHECKED}[lineage]


def _row(built: Built, model: str, model_key: str, table: str, key: str, block: dict, checks: dict,
         owners: ModelOwners) -> Row:
    traced = trace(built.graph, key, block["max_hops"])
    ends = [r.end for r in traced.ends]
    lineage = status_of(ends, checks["no_source"] == "note")
    node = built.graph.nodes[key]
    status = _result(lineage, traced.personal, checks)
    bad = [e.reason for e in ends if e.state in (BROKEN_END, UNKNOWN_END)]
    good = [e.reason for e in ends if e.state not in (BROKEN_END, UNKNOWN_END)]
    if lineage in (PARTLY, NO_SOURCE) and status == rules.FAILED:
        bad += [e.reason for e in ends if e.state == TYPED]
    if status == rules.FAILED and not bad:
        bad = ["a personal location isn't a governed source"]
    owner = owner_of(key, traced, block["owners"], owners)
    behind = _behind(built, key)
    above = {n.source for n in behind if n.source}
    row = Row(model, model_key, table, key, lineage, status, list(dict.fromkeys(bad)),
              list(dict.fromkeys(g for g in good if g not in bad)), sorted(above), owner, node.native, traced.personal)
    possible = built.builder.possible
    row.builders = list(dict.fromkeys(possible[r.node.key].line for r in traced.ends if r.end.state == BROKEN_END
                                      and r.node.key in possible))
    row.remarks = [line for n in behind for line in built.builder.remarks.get(n.key, ())]
    row.todo = cards(traced.ends, owner, possible)
    row.ends = tuple(ends)
    if owner == NO_OWNER and lineage != NO_SOURCE and not row.todo:
        row.todo = ["Set an owner: add a line under lineage.owners, so someone is asked"]
    return row


def _behind(built: Built, key: str) -> list:
    """Every node behind a table."""
    seen, waiting = {key}, [key]
    while waiting:
        for up in built.graph.upstream(waiting.pop()):
            if up not in seen:
                seen.add(up)
                waiting.append(up)
    return [built.graph.nodes[k] for k in sorted(seen)]


def run(project: Project, now: dt.datetime | None = None, where: str | None = None, scan_run: str | None = None,
        links: metric_link.Facts = metric_link.NOT_LOOKED_UP) -> LineageReport:
    """Build the graph and judge every table. where: only that model's rows (the graph is always whole). scan_run: a named scan,
    judged as of its own time. links: which metric links are signed (pbi_links.facts), looked up by the caller, because nothing
    here reads the ledger. Raises SettingsError on a broken setting, ScanStoreError when a named scan can't be read."""
    now = now or dt.datetime.now(dt.timezone.utc)
    at = now.isoformat(timespec="seconds")
    block, checks = load_setting(project, "lineage"), load_setting(project, "model_checks.lineage")
    built = build(project, now)
    if built.builder is None:
        return LineageReport(built.adapter, built.problem, [], [], [], None, at)
    scanned = lineage_service.read(project, built.builder, now, scan_run)
    if built.problem and not scanned.models:
        return LineageReport(built.adapter, built.problem, [], [], [], None, at, scanned)
    owning_teams = load_setting(project, "service_rules.owning_teams")
    unsafe = lambda text: bool(built.builder.patterns.found_in(text))      # noqa: E731
    same = {resolve_folder(project, e["folder"]).resolve(): e["model_id"].lower() for e in block["same_model"]}
    in_catalog, catalog_problem = _catalog_owners(project, now)
    roles = _roles(project) if any(e.get("owner") for e in built.entries.values()) else {}
    rows, shown, everything = [], [], []
    wanted = where.lower().removesuffix(".semanticmodel") if where else None
    for name, model in built.models:
        rows = []
        everything.append((model.folder.name.lower().removesuffix(".semanticmodel"), rows,
                           (name, sum(1 for t in model.tables if t.automatic))))
        if model.key in built.problems:
            rows.append(Row(name, model.key, WHOLE_MODEL, None, COULDNT, rules.NOT_CHECKED, [built.problems[model.key]]))
            continue
        twin = scanned.model(same.get(model.folder.resolve()))
        owners = ModelOwners(_workspace_teams(owning_teams, twin.raw_workspace, unsafe) if twin else None,
                             roles.get(built.entries[model.key].get("owner") or ""), model.key in in_catalog)
        for t in model.tables:
            if not t.automatic:
                key = built.keys[(model.key, t.name)]
                label = built.graph.nodes[key].label.split(" / ", 1)[1]
                rows.append(_row(built, name, model.key, label, key, block, checks, owners))
        if model.not_checked:
            rows.append(Row(name, model.key, UNREAD_FILES, None, COULDNT, rules.NOT_CHECKED,
                            [f"{len(model.not_checked)} of the model's files couldn't be read, so a table may be missing here "
                             "(python scripts/scan_model.py --read says which)"]))
    scan_rows = []
    for m in scanned.models:
        if m.problem:
            scan_rows.append(Row(m.label, m.key, WHOLE_MODEL, None, COULDNT, rules.NOT_CHECKED, [m.problem]))
            continue
        owners = ModelOwners(_workspace_teams(owning_teams, m.raw_workspace, unsafe))
        for t in m.tables:
            row = _row(built, m.label, m.key, built.builder.safe(t.name), t.key, block, checks, owners)
            row.notes += m.notes
            scan_rows.append(row)
    all_rows = [r for _, mine, _ in everything for r in mine]
    max_bytes = int(load_setting(project, "model_source.max_file_kb")) * 1024
    usage, notes = work_out(project, built, scanned, all_rows, scan_rows, block, max_bytes, links)
    if catalog_problem and any(r.owner == NO_OWNER for r in all_rows):
        notes.append(f"Whether the catalog holds an owner: not checked ({catalog_problem})")
    if built.problem:
        notes.append(f"Model files: {built.problem}")
    if wanted:
        everything = [e for e in everything if e[0] == wanted]
        scan_rows = [r for r in scan_rows if _named(scanned.model(r.model_key.rpartition(":")[2]), wanted)]
        keep = {r.model_key for r in scan_rows} | {f"pbi:{m.key}" for n, m in built.models
                                                   if m.folder.name.lower().removesuffix(".semanticmodel") == wanted}
        usage = {k: u for k, u in usage.items() if k in keep}
    return LineageReport(built.adapter, None, [r for _, mine, _ in everything for r in mine], [e[2] for e in everything],
                         built.notes + sorted(notes), built, at, scanned, scan_rows, usage)


def _named(model, wanted: str) -> bool:
    return model is not None and wanted in (model.raw_name.lower(), model.label.lower(), model.id)


# ---------------------------------------------------------------- numbers only, for a scan of a real tenant

# A reason's beginning or a word inside it -> the fixed words that stand for it. Never any part of the reason itself.
_REASON_WORDS = (("before the history", "a table older than the history"), ("2 days before", "a table that just changed"),
                 ("line of the history", "a history that names no table"), ("lines of the history", "a history that names no table"),
                 ("uses a ", "a function or procedure"), ("a kind Countersign", "a kind of object nobody knows"),
                 ("own stage", "a table's own stage"), ("when it was made", "a table with no dates"), ("unknown function", "unknown function"), ("no reader for that warehouse", "no reader for the warehouse"),
                 ("couldn't find", "a view's source that can't be pinned down"), ("how it is run", "a view's source that can't be pinned "
                 "down"), ("names an object without", "a view's source that can't be pinned down"), ("records nothing this", "a view with "
                 "nothing recorded"), ("isn't recorded", "a procedure"), ("in a loop", "a loop"), ("queries deep", "too many steps"), ("steps back", "too many steps"),
                 ("without its schema", "a table named without its schema"), ("reads the model", "another model"),
                 ("another model", "another model"), ("SQL", "SQL that can't be read"), ("EXEC", "SQL that can't be read"),
                 ("built from parts", "an address or name built from parts"), ("names no table", "a database with no table named"),
                 ("gives no query", "no query in the scan"), ("isn't a query", "a name that is no query"),
                 ("no known source function", "no known source function"))
_GAP_WORDS = {"reader": "no reader for the warehouse", "read": "an answer a warehouse didn't give", "model": "another model",
              "share": "a share nobody declared"}
_BROKEN_WORDS = {"table": "a warehouse table nothing builds", "file": "a file nobody declared", "web": "a web address nobody "
                 "declared", "personal": "a personal location"}


def _tally(words: list[str]) -> str:
    counted = {w: words.count(w) for w in words}
    return ", ".join(f"{w} {n}" for w, n in sorted(counted.items(), key=lambda kv: (-kv[1], kv[0]))) or "none"


def count_lines(report: LineageReport) -> list[str]:
    """One scan's lineage as numbers and the fixed words above: never a name, an ID, an address or a reason's own text."""
    s = report.scanned
    if s is None or s.problem:
        return ["Not checked: no saved scan that can be used" if s is None or s.run_id is None else
                "Not checked: the scan is incomplete or too old. Name it by its run ID to judge it as of its own time"]
    whole = [r for r in report.scan_rows if r.key is None]
    tables = [r for r in report.scan_rows if r.key is not None]
    unknown, broken = [], []
    for r in tables:
        for e in r.ends:
            if e.state == UNKNOWN_END:
                unknown.append(_GAP_WORDS.get(e.gap) or next((w for part, w in _REASON_WORDS if part in e.reason), "another reason"))
            elif e.state == BROKEN_END:
                broken.append(_BROKEN_WORDS.get(e.gap, "another reason"))
    by = {st: sum(1 for r in tables if r.lineage == st) for st in STATUSES}
    states = [r.state for r in s.reports]
    models = {m.id: m for m in s.models}
    elsewhere = sum(1 for r in s.reports if r.model in models and models[r.model].workspace != r.workspace)
    lines = ["Lineage counts for a saved scan (numbers only)",
             f"  Models {len(s.models)}, of which {len(whole)} with no tables to follow. Tables {len(tables)}: "
             + ", ".join(f"{n} {st.lower()}" for st, n in by.items()),
             f"  Personal locations {sum(r.personal for r in tables)}. Built on native SQL {sum(r.native for r in tables)}",
             f"  Branches that couldn't be checked, by reason: {_tally(unknown)}",
             f"  Broken branches, by reason: {_tally(broken)}",
             f"  Reports {len(s.reports)}: on a model in the scan {states.count('found') + states.count('stale')}, model not in the "
             f"scan {states.count('outside') + states.count('missing')}, no model given {states.count('no model')}. App copies "
             f"{sum(len(r.copies) for r in s.reports)} ({sum(r.by_name for r in s.reports)} matched by name, {s.copies_unclear} "
             f"unclear and counted as reports). In another workspace than their model {elsewhere}",
             f"  Dashboards {len(s.dashboards)}, tiles with no model given {sum(d.unknown for d in s.dashboards)}. Apps with a copy "
             f"in the scan {len(s.apps)}"]
    formulas = [u for x in report.usage.values() for u in x.built if u.kind in ("measure", "calculated column")]
    lines.append(f"  Measures and calculated columns {len(formulas)}, of which "
                 f"{sum('check:' in u.note for u in formulas)} couldn't be followed")
    if s.use_problem:
        lines.append("  Use: not captured")
    else:
        full = lineage_service.seen(s, lambda c: True)
        gone = set().union(*lineage_service.unlisted_reports(s).values())
        lines.append(f"  Use: {full.complete} days captured, {full.partial} partly, {full.missing} missing. "
                     + ", ".join(f"{k} {n}" for k, n in full.counts.items()) + f", not mapped {sum(full.unmapped.values())}. Known and "
                     f"not use: {sum(full.access.values()) + sum(full.aside.values())}. Reports seen but not in the scan "
                     f"{len(gone)}, of which {len(gone & lineage_service.deleted_reports(s))} have a delete event")
    return lines


def model_line(name: str, automatic: int, rows: list[Row], key: str | None = None) -> str:
    """key: the scanned model's, because two scanned models can have one name."""
    mine = [r for r in rows if (r.model == name if key is None else r.model_key == key)]
    parts = [f"{n} {s.lower()}" for s in STATUSES if (n := sum(1 for r in mine if r.lineage == s))]
    line = f"{name}: {len(mine)} table{'s' if len(mine) != 1 else ''}: {', '.join(parts) or 'none'}"
    if automatic:
        line += f". {automatic} automatic date table{'s' if automatic != 1 else ''} left out"
    native = sum(1 for r in mine if r.native)
    if native:
        line += f". {native} built on native SQL"
    personal = sum(1 for r in mine if r.personal)
    if personal:
        line += f". {personal} from a personal location"
    return line


# ---------------------------------------------------------------- the made-up models' expected rows

def compare_expected(rows: list[Row], expected: list[dict[str, Any]], leave_out: tuple[str, ...] = ()) -> list[str]:
    """Differences for the models the expected rows name; other models are left alone. leave_out: fields not compared. Empty
    when they match exactly."""
    models = {w["subject"].rsplit(" / ", 1)[0] for w in expected}
    got = {r.subject: r.as_dict() for r in rows if r.model in models}
    want = {w["subject"]: w for w in expected}
    out = []
    for subject in sorted(set(got) | set(want)):
        if subject not in got:
            out.append(f"missing: {subject} (expected {want[subject]['lineage']})")
        elif subject not in want:
            out.append(f"unexpected: {subject} ({got[subject]['lineage']})")
        else:
            out += [f"{subject}: {k} {got[subject].get(k)!r}, expected {v!r}" for k, v in want[subject].items()
                    if k not in leave_out and got[subject].get(k) != v]
    return out


def compare_usage(usage: dict[str, Usage], expected: dict[str, dict[str, Any]]) -> list[str]:
    """Differences in what is built on, declared for and not listed for each model the expected results name."""
    out = []
    for key, want in expected.items():
        got = usage[key].as_dict() if key in usage else None
        if got is None:
            out.append(f"missing: what uses {want['model']}")
            continue
        for part, wanted in want.items():
            if part == "model":
                continue
            as_text = [[str(sorted(x.items())) if isinstance(x, dict) else x for x in side] for side in (got[part], wanted)]
            out += [f"{want['model']}: {part}: not expected: {x}" for x in as_text[0] if x not in as_text[1]]
            out += [f"{want['model']}: {part}: expected and missing: {x}" for x in as_text[1] if x not in as_text[0]]
    return out
