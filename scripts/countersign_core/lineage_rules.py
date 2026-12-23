"""model.table.lineage (R-051, lineage step L1): each Power BI table traced back to where its data comes from, or flagged.

    run(project)       build the graph (lineage_readers.build) and one row for every table: LineageReport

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

from . import rules
from .fingerprint import fingerprint
from .lineage_graph import (BROKEN, BROKEN_END, COULDNT, DECLARED, NO_SOURCE, PARTLY, STATUSES, TRACED, TYPED, UNKNOWN_END,
                            Reached, Trace, status_of, trace)
from .lineage_readers import Built, build
from .project import Project
from .settings import load_setting

RULE = "model.table.lineage"
REQUIREMENT = "R-051"
WHOLE_MODEL = "(the whole model)"
UNREAD_FILES = "(tables in files that weren't read)"
NO_OWNER = "No owner set"
FORMAT = 1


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

    @property
    def subject(self) -> str:
        return f"{self.model} / {self.table}"

    def as_dict(self) -> dict[str, Any]:
        return {"rule": RULE, "subject": self.subject, "lineage": self.lineage, "status": self.status,
                "reasons": self.reasons, "notes": self.notes, "sources": self.sources, "owner": self.owner,
                "native": self.native, "personal": self.personal}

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

    def counts(self) -> dict[str, int]:
        return {s: sum(1 for r in self.rows if r.status == s) for s in (rules.PASSED, rules.FAILED, rules.NOT_CHECKED)}

    def content(self) -> dict[str, Any]:
        """Everything but times: the same inputs give the same bytes, whatever order they were read in."""
        graph = self.built.graph.as_dict() if self.built else {"nodes": [], "edges": []}
        return {"problem": self.problem, **graph, "rows": [r.as_dict() for r in sorted(self.rows, key=lambda r: r.subject)],
                "notes": self.notes}

    def as_dict(self) -> dict[str, Any]:
        content = self.content()
        return {"lineage_format": FORMAT, "content_fingerprint": fingerprint(content), "content": content,
                "inputs": {"built_at": self.checked_at, "adapter": self.adapter,
                           "dbt_manifests": self.built.inputs if self.built else {}}}

    def rollup_line(self) -> str:
        c = self.counts()
        return (f"{REQUIREMENT}: {c['passed']} passed, {c['failed']} failed, {c['not checked']} not checked. Not checked never "
                "counts as passing.")


# ---------------------------------------------------------------- owners

def _roles(project: Project) -> dict[str, str]:
    """Signer ID -> signing role. Only the role is ever used: an ID names a person."""
    from .identity import IdentityError, identity_source
    try:
        return {sid: s.role for sid, s in identity_source(project).people().items() if s.role}
    except (IdentityError, OSError, ValueError):
        return {}


def owner_of(key: str, traced: Trace, owners: list[dict], model_owner_role: str | None) -> str:
    """Who to ask: the declared source's team, then lineage.owners (first match), then the role of the model's owner."""
    teams = sorted({n.owner for n in traced.declared if n.owner})
    if teams:
        return ", ".join(teams)
    for entry in owners:
        wanted = entry["match"].lower()
        if fnmatchcase(key.lower(), wanted) or key.lower().startswith(wanted.rstrip(":") + ":"):
            return entry["owner"]
    return model_owner_role or NO_OWNER


# ---------------------------------------------------------------- what to do about a gap (text only)

EXCEPTION = "Accept as an exception: not built yet. Signing exceptions comes in a later step"


def cards(ends: tuple[Reached, ...], owner: str) -> list[str]:
    out: list[str] = []
    for r in ends:
        if r.end.state not in (BROKEN_END, UNKNOWN_END):
            continue
        gap, name = r.end.gap, r.node.label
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
         role: str | None) -> Row:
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
    owner = owner_of(key, traced, block["owners"], role)
    above = {n.source for n in _behind(built, key) if n.source}
    row = Row(model, model_key, table, key, lineage, status, list(dict.fromkeys(bad)),
              list(dict.fromkeys(g for g in good if g not in bad)), sorted(above), owner, node.native, traced.personal)
    row.todo = cards(traced.ends, owner)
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


def run(project: Project, now: dt.datetime | None = None, where: str | None = None) -> LineageReport:
    """Build the graph and judge every table. where: only that model's rows (the graph is always whole). Raises SettingsError
    on a broken setting."""
    at = (now or dt.datetime.now(dt.timezone.utc)).isoformat(timespec="seconds")
    block, checks = load_setting(project, "lineage"), load_setting(project, "model_checks.lineage")
    built = build(project)
    if built.problem:
        return LineageReport(built.adapter, built.problem, [], [], [], None, at)
    roles = _roles(project) if any(e.get("owner") for e in built.entries.values()) else {}
    rows, shown = [], []
    wanted = where.lower().removesuffix(".semanticmodel") if where else None
    for name, model in built.models:
        if wanted and model.folder.name.lower().removesuffix(".semanticmodel") != wanted:
            continue
        automatic = [t for t in model.tables if t.automatic]
        shown.append((name, len(automatic)))
        if model.key in built.problems:
            rows.append(Row(name, model.key, WHOLE_MODEL, None, COULDNT, rules.NOT_CHECKED, [built.problems[model.key]]))
            continue
        role = roles.get(built.entries[model.key].get("owner") or "")
        for t in model.tables:
            if not t.automatic:
                key = built.keys[(model.key, t.name)]
                label = built.graph.nodes[key].label.split(" / ", 1)[1]
                rows.append(_row(built, name, model.key, label, key, block, checks, role))
        if model.not_checked:
            rows.append(Row(name, model.key, UNREAD_FILES, None, COULDNT, rules.NOT_CHECKED,
                            [f"{len(model.not_checked)} of the model's files couldn't be read, so a table may be missing here "
                             "(python scripts/scan_model.py --read says which)"]))
    return LineageReport(built.adapter, None, rows, shown, built.notes, built, at)


def model_line(name: str, automatic: int, rows: list[Row]) -> str:
    mine = [r for r in rows if r.model == name]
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

def compare_expected(rows: list[Row], expected: list[dict[str, Any]]) -> list[str]:
    """Differences for the models the expected rows name; other models are left alone. Empty when they match exactly."""
    models = {w["subject"].split(" / ", 1)[0] for w in expected}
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
                    if got[subject].get(k) != v]
    return out
