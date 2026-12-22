"""Writing signed entries into the catalog, making signed new metrics, and undoing a write (Connectors C8d; docs/catalog_writes.md). No AI, no network
and no way to sign: apply_catalog.py hands in the one thing that reaches a catalog, a Target.

    plan_write(project, filters, include)   what the newest saved read and the signed entries say should change. No call
    plan_undo(project, backup_id, ...)      the values one write replaced, put back. No call
    run(plan, count, target)                writes a plan a person has read, metric by metric

    A Target has   check()                  the release, the bot and its rights, or a stop; may return a warning
                   read(metric)             the metric as it is now, in the shape a saved read has, or None when it is gone
                   write(metric, changes, undo)
                   named(name)              the metric with this technical name, in the same shape, or None
                   create(new)              makes one metric from a signed shell, once; the metric as the catalog answered it

What is written is only what a person signed, for a metric that still is what the diff showed. Each metric is read right before its
write and right after it, and is refused alone when anything moved: its version, its status or any governed field. A write is sent
once. When no answer comes, the metric is read back: written, not written, or not known. Anything unexpected stops the run; what
is done stays done, and is in the log.

A new metric gets the status the catalog chooses. When that status counts as accepted, the run says so as a problem: nobody approved
it (catalog_default.py). A create is never undone: Countersign deletes no metric.

A backup (git-ignored backups/catalog/) holds the previous values of the written fields and nothing else. The log
(governance/catalog_writes.jsonl, committed) holds IDs and hashes, and the status word a new metric was given. Nothing here sets a status, writes a name, an ID, a person or
what a model covers, or deletes a metric.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

from . import catalog_default, catalog_entries as ce, catalog_entry, catalog_shells, catalog_store, ledger, pbi_items, pbi_links, runtime
from . import scan_store
from .catalog_write_log import CHANGES, CREATED, LEFT_OUT, NOT_KNOWN, REFUSED, UNDONE, WRITTEN, value_sha
from .identity import Identity, acting
from .ledger_store import ledger_store
from .project import DEFAULT_ROOT, Project
from .settings import load_setting

BACKUP_ID = re.compile(r"\d{8}T\d{6}Z(?:-\d{3})?")
CHANGED_SINCE = "changed in the catalog since the diff was shown: read the catalog again"
NEVER_DELETED = ("it was created by this write. Countersign never deletes a metric. To retire it, set it to Deprecated in the catalog, "
                 "by hand")
NOT_WRITTEN, NOT_RIGHT = "not written", "written, but not as signed"
LEFT_OUT_WORDS = {"revoked": "revoked", "not_checked": "not checked", "changed": "changed in the catalog", "undone": "undone before",
                  "older_rubric": "signed under an older rubric", "fails_rules": "fails the rules", "not_yours": "someone else's",
                  "not_ours": "no longer what was written", "gone": "gone", "created": "made by this write",
                  "cant_create": "can't be created now", "same_name": "the same name"}


class WritesError(ValueError):
    """Nothing was written. The message never holds a value."""


class TargetRefused(Exception):
    """The catalog clearly refused a write, or it never left: nothing changed."""


class TargetUnknown(Exception):
    """A write was sent and no clear answer came."""


class TargetFailed(Exception):
    """A read failed."""


class TargetStopped(Exception):
    """The catalog can't be used at all: nothing answers, or the bot was refused. A write that ends in this never happened."""


class Target(Protocol):
    def check(self) -> str | None: ...
    def read(self, metric: str) -> dict | None: ...
    def write(self, metric: str, changes: list["FieldChange"], undo: bool) -> None: ...
    def named(self, name: str) -> dict | None: ...
    def create(self, new: "NewMetric") -> dict: ...


# ---------------------------------------------------------------- a plan

@dataclass(frozen=True)
class Reason:
    code: str                                         # for the log
    text: str


@dataclass(frozen=True)
class FieldChange:
    attribute: str
    field: str                                        # the catalog's own field, as signed
    before: str | None
    after: str | None                                 # None only in an undo: the field was empty before the write
    origin: str = ""


@dataclass
class MetricChange:
    metric: str                                       # the stable ID
    label: str
    display_id: str | None
    saved: dict                                       # the metric in the newest saved read
    changes: list[FieldChange]
    entry: str                                        # the signed fingerprint
    signed_on: str = ""


@dataclass
class NewMetric:
    """A signed shell: a metric to make."""
    shell: str                                        # its item ID
    label: str
    fields: dict[str, dict]                           # attribute -> {"field", "value", "from"}, as signed
    entry: str                                        # the signed fingerprint
    signed_on: str = ""
    turned_down: tuple[str, ...] = ()                 # the near matches, as people read them

    @property
    def name(self) -> str:
        return self.fields["name"]["value"]

    def value(self, attribute: str) -> str:
        return self.fields[attribute]["value"]


@dataclass(frozen=True)
class LeftOut:
    label: str
    metric: str                                       # the stable ID, or a shell's item ID
    reason: Reason


@dataclass(frozen=True)
class Filters:
    items: tuple[str, ...] = ()                       # metrics, by any of their IDs
    limit: int | None = None


@dataclass
class Plan:
    project: Project
    event: str                                        # WRITTEN or UNDONE
    adapter: str
    catalog: pbi_links.Catalog
    state: ce.State
    catalog_name: str | None = None
    run_by: str | None = None
    problems: list[Reason] = field(default_factory=list)         # stop everything, the dry run included
    write_problems: list[Reason] = field(default_factory=list)   # stop a real write; a dry run only shows them
    metrics: list[MetricChange] = field(default_factory=list)
    creates: list[NewMetric] = field(default_factory=list)
    left_out: list[LeftOut] = field(default_factory=list)
    already: int = 0                                  # signed fields the catalog holds
    over_limit: int = 0
    ledger_head: str | None = None
    undoes: str | None = None
    again: Callable[[], "Plan"] | None = None         # makes the same plan from what is there now

    @property
    def stops(self) -> list[Reason]:
        return self.problems + self.write_problems

    @property
    def total(self) -> int:
        """What the person types: the metrics changed and the metrics made."""
        return len(self.metrics) + len(self.creates)

    @property
    def fields(self) -> int:
        return sum(len(m.changes) for m in self.metrics)

    @property
    def undo(self) -> bool:
        return self.event == UNDONE

    def safe(self, text: str | None) -> str:
        """A value for the person to read, or a note when a person is inside it."""
        return ce._safe(self.state, text)


def _temporary(project: Project) -> bool:
    root, temp = project.root.resolve(), Path(tempfile.gettempdir()).resolve()
    return root != DEFAULT_ROOT.resolve() and temp in root.parents


def _start(project: Project, event: str, identity: Identity | None, now: dt.datetime | None) -> Plan:
    """The plan with everything that stops it, worked out from settings, the ledger, the log and the newest saved read."""
    adapter = load_setting(project, "adapters.governance_catalog")
    head = ledger_store(project).head()
    state = ce.load(project, now)
    plan = Plan(project, event, adapter, state.catalog, state, state.block["id"], ledger_head=head)
    catalog = state.catalog
    if state.log_problem:
        plan.problems.append(Reason("write_log", f"not checked: {state.log_problem}"))
    if catalog.problem:
        plan.problems.append(Reason("read", f"not checked: {catalog.problem}"))
    elif not catalog.complete:
        plan.problems.append(Reason("read_partial", f"not checked: catalog read {catalog.run_id} is incomplete: read it again"))
    if state.models.problem:
        plan.problems.append(Reason("models", f"not checked: {state.models.problem}"))
    stops = plan.write_problems
    if not catalog.problem:
        if catalog.level != ce.SIGNABLE_LEVEL:
            stops.append(Reason("not_public", f"the catalog's level is {catalog.level}: only a public catalog can be written for now"))
        if catalog.stand_in and not pbi_links.stand_in_accepted(project):
            stops.append(Reason("made_up", "the newest read is the made-up catalog, so there is nothing real to write to"))
    if adapter != "openmetadata" and not pbi_links.stand_in_accepted(project):
        stops.append(Reason("adapter", f"adapter {adapter} can't be written to: only openmetadata can"))
    if not state.block["writeback"]["enabled"]:
        stops.append(Reason("off", "catalog.writeback.enabled is false (organization.yml)"))
    if runtime.in_ci() and not _temporary(project):
        stops.append(Reason("ci", "writes never run in CI"))
    store = ledger_store(project)
    broken = ledger.verify_chain(store) + ledger.verify_entries(store)
    if broken:
        plan.problems.append(Reason("ledger", f"the sign-off ledger has problems: {broken[0]}"))
    who = acting(project, identity=identity)
    stops += [Reason("identity", p) for p in who.problems]
    if who.ok:
        plan.run_by = who.signer.id
    return plan


def _find(plan: Plan, wanted: tuple[str, ...]) -> set[str]:
    found = set()
    for name in wanted:
        if catalog_entry.is_shell(name) or pbi_items.is_pbi(name):     # a new metric has no ID yet: it is named by its measure
            shell = catalog_shells.shell_of(plan.state, name)
            if shell is None:
                raise WritesError("no measure like this has a signed shell")
            found.add(shell)
            continue
        try:
            found.add(ce.find_metric(plan.state, name))
        except ce.EntryError as e:
            raise WritesError(str(e)) from None
    return found


def _why_not(plan: Plan, s: ce.EntryStatus, version: int, included: bool) -> Reason | None:
    """Why a signed entry may not be written; None when it can be, or has nothing to write."""
    if s.status == ledger.REVOKED:
        return Reason("revoked", "its signature was revoked")
    if s.status == ce.NOT_CHECKED:
        return Reason("not_checked", f"not checked: {s.reason}")
    if s.status == ce.IN_CATALOG:
        return None
    if plan.run_by is not None and not ce.may_act(plan.state, s, plan.run_by):
        return Reason("not_yours", "you didn't sign it and don't own its Power BI model")
    if int(s.entry.get("rubric_version") or 0) < version:
        return Reason("older_rubric", f"signed under rubric version {s.entry.get('rubric_version')}; the rubric is at {version}: "
                                      "sign it again")
    wrong = [p for f in s.fields for p in ce.value_problems(plan.state, f.attribute, f.value)]
    if wrong:
        return Reason("fails_rules", "; ".join(wrong))
    if included:
        return None
    changed, undone = s.named(ce.CHANGED_IN_CATALOG), s.named(ce.TAKEN_OUT)
    if changed:
        return Reason("changed", f"{', '.join(changed)}: someone changed it in the catalog after Countersign wrote it. Never "
                                 "overwritten: sign the new text, or put the signed one back with --include")
    if undone:
        return Reason("undone", f"{', '.join(undone)}: written before and undone since: add it back with --include")
    return None


def plan_write(project: Project, filters: Filters = Filters(), include: tuple[str, ...] = (), *, identity: Identity | None = None,
               now: dt.datetime | None = None) -> Plan:
    """What signed entries would change. identity and now: tests only."""
    plan = _start(project, WRITTEN, identity, now)
    plan.again = lambda: plan_write(project, filters, include, identity=identity, now=now)
    if plan.problems:
        return plan
    only, included, version = _find(plan, filters.items), _find(plan, include), ce.rubric_now(project)
    used = set()
    for s in ce.statuses(plan.state):
        if only and s.metric not in only:
            continue
        why = _why_not(plan, s, version, s.metric in included)
        if why is not None:
            if not (s.status == ledger.REVOKED and not only):          # a withdrawn entry has nothing to do with this run
                plan.left_out.append(LeftOut(s.label, s.metric, why))
            continue
        plan.already += len(s.named(ce.IN_CATALOG))
        if s.status == ce.IN_CATALOG:
            continue
        if filters.limit is not None and plan.total >= filters.limit:
            plan.over_limit += 1
            continue
        if s.named(ce.CHANGED_IN_CATALOG) or s.named(ce.TAKEN_OUT):
            used.add(s.metric)
        saved = plan.catalog.metrics[s.metric]
        plan.metrics.append(MetricChange(
            s.metric, s.label, saved.get("display_id"), saved,
            [FieldChange(f.attribute, s.definition["fields"][f.attribute]["field"], f.current, f.value, f.origin)
             for f in s.fields if f.state != ce.IN_CATALOG], s.entry["fingerprint"], str(s.entry.get("signed_on") or "")))
    _plan_creates(plan, filters, only, version)
    for uid in included - used:
        raise WritesError(f"{plan.catalog.label(uid)} can't be added back: nothing signed for it was changed or undone in the catalog")
    return plan


def _plan_creates(plan: Plan, filters: Filters, only: set[str], version: int) -> None:
    """The signed shells that have no metric yet, each worked out again from its measure."""
    for s in catalog_shells.statuses(plan.state):
        named = s.item in only
        if (only and not named) or (not named and s.status in (ledger.REVOKED, catalog_shells.CREATED)):
            continue
        why = _why_not_create(plan, s, version)
        if why is None and s.definition["fields"]["name"]["value"] in {n.name for n in plan.creates}:
            why = Reason("same_name", "another new metric in this run has the same name")
        if why is not None:
            plan.left_out.append(LeftOut(s.label, s.item, why))
        elif filters.limit is not None and plan.total >= filters.limit:
            plan.over_limit += 1
        else:
            plan.creates.append(NewMetric(
                s.item, s.label.removeprefix("new metric "), dict(s.definition["fields"]), s.entry["fingerprint"],
                str(s.entry.get("signed_on") or ""), tuple(plan.catalog.label(u) for u in s.definition["turned_down"])))


def _why_not_create(plan: Plan, s: catalog_shells.ShellStatus, version: int) -> Reason | None:
    if s.status == ledger.REVOKED:
        return Reason("revoked", "its signature was revoked")
    if s.status == catalog_shells.CREATED:
        return Reason("created", f"it was created already: {s.reason}")
    if s.status == catalog_shells.NOT_CHECKED:
        return Reason("not_checked", f"not checked: {s.reason}")
    if plan.run_by is not None and not catalog_shells.may_act(plan.state, s, plan.run_by):
        return Reason("not_yours", "you didn't sign it and don't own its Power BI model")
    if int(s.entry.get("rubric_version") or 0) < version:
        return Reason("older_rubric", f"signed under rubric version {s.entry.get('rubric_version')}; the rubric is at {version}: "
                                      "sign it again")
    ready = catalog_shells.writable(plan.state, s)
    if ready.not_checked:
        return Reason("not_checked", f"not checked: {'; '.join(ready.not_checked)}")
    return Reason("cant_create", "; ".join(ready.problems)) if ready.problems or ready.item is None else None


# ---------------------------------------------------------------- backups, and planning an undo

def _backup_files(project: Project) -> list[Path]:
    folder = project.catalog_backups_dir
    return sorted(p for p in folder.glob("*.json") if BACKUP_ID.fullmatch(p.stem)) if folder.is_dir() else []


def _read_backup(path: Path) -> dict:
    damaged = WritesError(f"not checked: the backup {path.stem} is damaged, so it can't be used")
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
        if data["backup_id"] != path.stem or data["made_for"] not in (WRITTEN, UNDONE) or not isinstance(data["catalog"], str):
            raise damaged
        for item in data["items"]:
            if "shell" in item:                                        # a metric made by the run: nothing to put back
                if set(item) != {"shell"} or not isinstance(item["shell"], str):
                    raise damaged
                continue
            if not isinstance(item["metric"], str) or not item["before"] or not all(
                    a in catalog_entry.FIELDS and (v is None or isinstance(v, str)) for a, v in item["before"].items()):
                raise damaged
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise damaged from None
    return data


@dataclass(frozen=True)
class BackupInfo:
    backup_id: str
    line: str


def backups(project: Project) -> list[BackupInfo]:
    """What can be undone, newest first."""
    found = []
    for path in reversed(_backup_files(project)):
        try:
            data = _read_backup(path)
            what = "a write" if data["made_for"] == WRITTEN else f"the undo of {data.get('undoes')}"
            new = sum(1 for i in data["items"] if "shell" in i)
            line = (f"before {what} by {data.get('run_by')}: {len(data['items']) - new} metric(s), "
                    f"{sum(len(i.get('before') or {}) for i in data['items'])} field(s)"
                    + (f"; and {new} new metric(s), which can't be undone" if new else ""))
        except WritesError as e:
            line = str(e)
        found.append(BackupInfo(path.stem, line))
    return found


def plan_undo(project: Project, backup_id: str, filters: Filters = Filters(), *, identity: Identity | None = None,
              now: dt.datetime | None = None) -> Plan:
    """The previous values of what one write or undo changed. A field that holds anything else by now is left as it is."""
    path = next((p for p in _backup_files(project) if p.stem == backup_id), None)
    if path is None:
        raise WritesError(f"there is no backup {backup_id}: apply_catalog.py --backups lists them")
    saved = _read_backup(path)
    plan = _start(project, UNDONE, identity, now)
    plan.again = lambda: plan_undo(project, backup_id, filters, identity=identity, now=now)
    plan.undoes = backup_id
    if not plan.problems and saved["catalog"] != plan.catalog.key:
        plan.problems.append(Reason("other_catalog", "this backup is of another catalog than the one read"))
    if plan.problems:
        return plan
    only = _find(plan, filters.items)
    wrote = {i.get("shell") or i["metric"]: (e, i) for e in plan.state.log if e.get("backup_id") == backup_id and e["event"] in CHANGES
             for i in e["items"]}
    finished = catalog_store._when(plan.catalog.saved.get("finished_at"))
    latest = ce.latest_entries(project)
    for item in saved["items"]:
        if "shell" in item:
            made = wrote.get(item["shell"], (None, {}))[1].get("metric")
            if item["shell"] in wrote and (not only or only & {item["shell"], made}):
                label = plan.catalog.label(made) if made in plan.catalog.metrics else item["shell"]
                plan.left_out.append(LeftOut(label, made or item["shell"], Reason("created", NEVER_DELETED)))
            continue
        uid = item["metric"]
        if (only and uid not in only) or uid not in wrote:
            continue                                                   # saved, and then never written
        event, logged = wrote[uid]
        label, metric = plan.catalog.label(uid), plan.catalog.metrics.get(uid)

        def leave(code: str, text: str) -> None:
            plan.left_out.append(LeftOut(label, uid, Reason(code, text)))

        if metric is None:
            leave("gone", "it isn't in the catalog any more")
            continue
        if dt.datetime.fromisoformat(event["at"]) >= finished:
            leave("not_checked", "not checked: it was written after the newest read: read the catalog again")
            continue
        signed = latest.get(catalog_entry.entry_id(plan.catalog.key, uid))
        if plan.run_by is not None and signed is not None and plan.run_by != signed.get("signer") \
                and plan.run_by not in {r.owner for r in plan.state.runs(uid)}:
            leave("not_yours", "you didn't sign it and don't own its Power BI model")
            continue
        moved = [a for a in item["before"] if value_sha(ce._current(metric, a)) != logged["fields"].get(a, [None, None])[1]
                 or a in (metric.get("withheld") or {})]
        if moved:
            leave("not_ours", f"{', '.join(moved)}: no longer what that write put there, so the metric is left as it is")
            continue
        unsettable = [a for a in item["before"] if not ce.signable(a, plan.state.block)]
        if unsettable:
            leave("not_checked", f"not checked: catalog.attribute_map no longer lets Countersign write {', '.join(unsettable)}")
            continue
        if filters.limit is not None and len(plan.metrics) >= filters.limit:
            plan.over_limit += 1
            continue
        plan.metrics.append(MetricChange(
            uid, label, metric.get("display_id"), metric,
            [FieldChange(a, plan.state.field_name(a), ce._current(metric, a), before, "the backup")
             for a, before in item["before"].items() if before != ce._current(metric, a)], logged.get("entry") or ""))
    plan.metrics = [m for m in plan.metrics if m.changes]
    return plan


# ---------------------------------------------------------------- writing

@dataclass
class Done:
    change: MetricChange | NewMetric
    result: str                                       # WRITTEN or UNDONE, REFUSED, NOT_KNOWN, NOT_WRITTEN or NOT_RIGHT
    why: str = ""
    versions: tuple[str | None, str | None] = (None, None)
    statuses: tuple[str | None, str | None] = (None, None)
    metric: str | None = None                         # a new metric's stable ID
    problem: str | None = None                        # the catalog calls it approved, and nobody approved it
    new_text: bool = False                            # it is accepted, and the text it holds now was never approved

    @property
    def made(self) -> bool:
        return isinstance(self.change, NewMetric)


@dataclass
class Outcome:
    done: list[Done] = field(default_factory=list)
    backup_id: str | None = None
    warning: str | None = None
    stopped: str | None = None                        # why the run ended early
    not_reached: list[MetricChange | NewMetric] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def count(self, *results: str) -> int:
        return sum(1 for d in self.done if d.result in results)

    @property
    def ok(self) -> bool:
        return bool(self.done) and not self.stopped and not self.notes and all(
            d.result in (WRITTEN, UNDONE, CREATED) and not d.problem for d in self.done)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _log(plan: Plan, event: str, items: list[dict], at: dt.datetime, **fields: Any) -> None:
    """Add one line to the committed write log: IDs, hashes and codes, never a value or a name."""
    entry = {"at": at.isoformat(timespec="seconds"), "event": event, "catalog": plan.catalog.key, "run_by": plan.run_by,
             **{k: v for k, v in fields.items() if v is not None}, "items": items}
    with open(plan.project.catalog_writes_log, "ab") as f:
        f.write(json.dumps(entry, ensure_ascii=False).encode("utf-8") + b"\n")
        f.flush()
        os.fsync(f.fileno())


def _version(text: Any) -> float | str | None:
    try:
        return float(text)
    except (TypeError, ValueError):
        return text


def _ids(plan: Plan, m: MetricChange | NewMetric) -> dict[str, Any]:
    """The IDs only. An ID people see is left out when it doesn't look like one."""
    if isinstance(m, NewMetric):
        return {"shell": m.shell, "entry": m.entry}
    shown = m.display_id if m.display_id and re.fullmatch(r"[A-Za-z0-9._-]{1,40}", m.display_id) else None
    return {"metric": m.metric, "id": shown, "entry": m.entry}


def log_refusal(plan: Plan, clock: Callable[[], dt.datetime] = _now) -> None:
    """A real attempt that was stopped before any call. Without a catalog key there is nothing it could have changed."""
    if plan.catalog.key is not None:
        for reason in plan.stops:
            _log(plan, REFUSED, [_ids(plan, m) for m in (*plan.metrics, *plan.creates)], clock(), reason=reason.code, undoes=plan.undoes)


def _signature(plan: Plan) -> list[tuple]:
    return [(m.metric, m.entry, m.saved.get("version"), m.saved.get("status"), tuple(m.changes)) for m in plan.metrics] \
        + [(n.shell, n.entry) for n in plan.creates]


def moved_since(saved: Mapping[str, Any], now: Mapping[str, Any] | None, attributes: list[str]) -> str | None:
    """Why a metric isn't what the diff showed any more, naming fields only."""
    if now is None:
        return "it isn't in the catalog any more"
    withheld = [a for a in attributes if a in (now.get("withheld") or {})]
    if withheld:
        return f"{', '.join(withheld)}: a person is inside its text now"
    fields = catalog_store.changed_fields(_own(saved), _own(now))
    if "status" in fields or "meaning" in fields:
        return f"someone is working on it: its status {CHANGED_SINCE}"
    if fields:
        return f"{', '.join(fields)} {CHANGED_SINCE}"
    if saved.get("version") != now.get("version"):
        return f"its version {CHANGED_SINCE}"
    return None


def _own(metric: Mapping[str, Any]) -> dict:
    """A metric without what a read of one metric can't know: which terms and model records name it."""
    return {k: v for k, v in metric.items() if k not in ("models", "terms")}


def _new_backup(project: Project, at: dt.datetime) -> Path:
    stamp = at.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    existing = [p.stem for p in _backup_files(project)]
    if existing and existing[-1][:16] >= stamp:                        # always after the newest one
        stamp, number = existing[-1][:16], int(existing[-1][17:] or 1) + 1
        return project.catalog_backups_dir / f"{stamp}-{number:03d}.json"
    return project.catalog_backups_dir / f"{stamp}.json"


def _save_backup(plan: Plan, path: Path, metrics: list[MetricChange | NewMetric]) -> None:
    """The previous values of the fields about to be written, saved before each write and read back."""
    if not scan_store.is_git_ignored(plan.project, path):
        raise WritesError(f"{plan.project.rel(path)} is not git-ignored, so nothing was written: add backups/ to .gitignore")
    data = {"backup_id": path.stem, "catalog": plan.catalog.key, "made_for": plan.event, "undoes": plan.undoes, "run_by": plan.run_by,
            "items": [{"shell": m.shell} if isinstance(m, NewMetric) else
                      {"metric": m.metric, "before": {c.attribute: c.before for c in m.changes}} for m in metrics]}
    part = path.with_suffix(".part")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        part.write_bytes(json.dumps(data, indent=1, ensure_ascii=False).encode("utf-8"))
        os.replace(part, path)
    except OSError:
        raise WritesError("the backup couldn't be saved") from None
    if _read_backup(path) != data:
        raise WritesError("the backup didn't read back as it was written")


def _holds(metric: Mapping[str, Any], changes: list[FieldChange], which: str) -> bool:
    return all(ce._current(metric, c.attribute) == getattr(c, which) for c in changes)


def _one(plan: Plan, m: MetricChange, target: Target, done: Done, save: Callable[[], None]) -> dict | None:
    """Write one metric. Fills in `done`; returns the metric as it was read afterwards, or None."""
    now = target.read(m.metric)
    done.result = REFUSED
    why = moved_since(m.saved, now, [c.attribute for c in m.changes])
    if why:
        done.why = why
        return None
    done.versions = (now.get("version"), None)
    done.statuses = (now.get("status"), None)
    save()
    sure = True
    done.result = NOT_KNOWN                                            # until the catalog says otherwise
    try:
        target.write(m.metric, m.changes, plan.undo)
    except TargetRefused as e:
        done.result, done.why = NOT_WRITTEN, str(e)
        return None
    except TargetStopped:
        done.result = NOT_WRITTEN
        raise
    except TargetUnknown as e:
        sure, done.why = False, str(e)
    try:
        after = target.read(m.metric)
    except (TargetFailed, TargetStopped) as e:                         # the write itself was sent
        done.why = "; ".join(x for x in (done.why, f"it couldn't be read back ({e})") if x)
        return None
    if after is None:
        done.why = "it isn't in the catalog any more"
        return None
    done.versions, done.statuses = (done.versions[0], after.get("version")), (done.statuses[0], after.get("status"))
    if _holds(after, m.changes, "after"):
        done.result, done.why = plan.event, ""
        done.new_text = not plan.undo and after.get("meaning") == catalog_default.ACCEPTED
    elif not sure and _holds(after, m.changes, "before"):
        done.result = NOT_WRITTEN
    else:
        done.result = NOT_RIGHT if sure else NOT_KNOWN
        done.why = "the catalog holds something else than what was sent: look at it there"
    return after


def _make(plan: Plan, n: NewMetric, target: Target, done: Done, save: Callable[[], None]) -> dict | None:
    """Make one metric. Fills in `done`; returns the metric as it was read afterwards, or None. A create that got no answer is looked
    up by its name, which was free a moment before, and never sent again."""
    done.result = REFUSED
    if target.named(n.name) is not None:
        done.why = "the catalog has a metric with this name now: read the catalog again"
        return None
    save()
    done.result, sure, made = NOT_KNOWN, True, None
    try:
        made = target.create(n)
        done.metric, done.versions, done.statuses = made["uid"], (None, made.get("version")), (None, made.get("status"))
    except TargetRefused as e:
        done.result, done.why = NOT_WRITTEN, str(e)
        return None
    except TargetStopped:
        done.result = NOT_WRITTEN
        raise
    except TargetUnknown as e:
        sure, done.why = False, str(e)
    try:
        after = target.read(done.metric) if sure else target.named(n.name)
    except (TargetFailed, TargetStopped) as e:
        done.why = "; ".join(x for x in (done.why, f"it couldn't be read back ({e})") if x)
        after = None
    if after is None:
        done.why = done.why or "it couldn't be found again"
        if not sure:
            done.why += "; read the catalog again before anything else: it may still turn up there"
    else:
        done.metric, done.versions, done.statuses = after["uid"], (None, after.get("version")), (None, after.get("status"))
        right = all(ce._current(after, a) == f["value"] for a, f in n.fields.items())
        done.result = CREATED if right else NOT_RIGHT
        done.why = "" if right else "the catalog holds something else than what was sent: look at it there"
    done.problem = catalog_default.given_problem(done.statuses[1], plan.state.block["statuses"])
    return after


def run(plan: Plan, count: int, target: Target, clock: Callable[[], dt.datetime] = _now) -> Outcome:
    """Write a plan a person has read. count: the number of metrics they typed. Everything is worked out again first."""
    if plan.stops:
        raise WritesError("; ".join(r.text for r in plan.stops))
    if not plan.total or isinstance(count, bool) or count != plan.total:
        raise WritesError("that isn't the number of metrics")
    now = plan.again()
    if now.ledger_head != plan.ledger_head:
        now.write_problems.append(Reason("ledger_changed", "the ledger changed since the diff was shown: run this again"))
    elif not now.stops and _signature(now) != _signature(plan):
        now.write_problems.append(Reason("changed", "the entries, the settings or the saved read changed since the diff was shown: run "
                                                    "this again"))
    if now.stops:
        log_refusal(now, clock)
        raise WritesError("; ".join(r.text for r in now.stops))

    result = Outcome(warning=target.check())
    path, saved, log_name = _new_backup(plan.project, clock()), [], plan.project.rel(plan.project.catalog_writes_log)
    waiting: list[MetricChange | NewMetric] = [*plan.metrics, *plan.creates]
    while waiting:
        m = waiting.pop(0)
        done = Done(m, REFUSED)
        after, logged = None, True

        def save() -> None:
            _save_backup(plan, path, [*saved, m])
            saved.append(m)
            result.backup_id = path.stem

        try:
            after = (_make if isinstance(m, NewMetric) else _one)(plan, m, target, done, save)
        except TargetFailed as e:
            done.result, done.why = NOT_WRITTEN, f"it couldn't be read ({e})"
        except (WritesError, TargetStopped) as e:
            done.result, done.why = NOT_WRITTEN, str(e)
        except Exception as e:                                         # log what is known, whatever went wrong
            done.result = NOT_KNOWN if done.result == NOT_KNOWN else NOT_WRITTEN
            done.why = done.why or f"stopped ({e.__class__.__name__})"
        result.done.append(done)
        try:
            _log_done(plan, done, after, clock(), result.backup_id if m in saved else None)
        except OSError:
            logged = False
            result.notes.append(f"{m.label}: {done.result}, but {log_name} couldn't be added to, so this isn't logged")
        if done.result in (NOT_WRITTEN, NOT_KNOWN, NOT_RIGHT) or not logged:
            result.stopped = done.why or "the write log can't be added to"
            break
    result.not_reached = waiting
    if plan.left_out and logged:
        _log(plan, LEFT_OUT, [{"shell" if catalog_entry.is_shell(o.metric) else "metric": o.metric, "reason": o.reason.code}
                              for o in plan.left_out], clock(), undoes=plan.undoes)
    _prune(plan.project)
    return result


def _log_done(plan: Plan, done: Done, after: dict | None, at: dt.datetime, backup_id: str | None) -> None:
    m = done.change
    item = _ids(plan, m)
    if done.result in (REFUSED, NOT_WRITTEN):                          # nothing changed in the catalog
        _log(plan, REFUSED, [item], at, reason="moved" if done.result == REFUSED else "not_written", undoes=plan.undoes)
        return
    item["version"] = [_version(v) for v in done.versions]
    if isinstance(m, NewMetric):
        word = done.statuses[1]
        item["status"] = word if isinstance(word, str) and re.fullmatch(r"[A-Za-z][A-Za-z _-]{0,39}", word) else None
        item["name"] = value_sha(m.name)
        item["fields"] = {a: [None, value_sha(ce._current(after, a) if after is not None else f["value"])]
                          for a, f in m.fields.items() if a != "name"}
        if done.metric is not None:
            item["metric"] = done.metric
        _log(plan, NOT_KNOWN if done.result == NOT_KNOWN else CREATED, [item], at, backup_id=backup_id)
        return
    held = {c.attribute: ce._current(after, c.attribute) if after is not None else c.after for c in m.changes}
    item["fields"] = {c.attribute: [value_sha(c.before), value_sha(held[c.attribute])] for c in m.changes}
    _log(plan, plan.event if done.result == NOT_RIGHT else done.result, [item], at, backup_id=backup_id, undoes=plan.undoes)


def _prune(project: Project) -> None:
    for path in _backup_files(project)[:-int(load_setting(project, "catalog.writeback.keep_backups"))]:
        try:
            path.unlink()
        except OSError:
            pass
