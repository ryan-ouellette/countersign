"""What uses a Power BI model (lineage step L1, commit 3), in three kinds of evidence that are never added together:

    built on it      measures, calculated columns, report pages, reports, dashboards, apps, models and catalog metrics, from the
                     model files, report files and the saved scan
    declared         what lineage.consumers says uses it, each with an owning team, as a data or a metadata consumer
    seen using it    counts from the activity log, for scanned models and their reports. Never people

    work_out(...)    {model key: Usage} for every model, and the same facts as nodes and edges in the graph

Each item built on a model also says what a bad table means for it:

    At risk            it is known to use a table that is broken, partly traced, couldn't be checked or in a personal location
    Possibly at risk   the model has such a table, but which tables this item uses isn't known
    No known risk      every table it uses is traced, declared or typed in. Never called safe

Seen use never creates a risk. What a list can't include is a line of its own ("not checked"), so an empty list never reads as
"nothing uses it". Names are shown the way lineage_readers.py shows them; a formula, a filter's value or a person never is.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from fnmatch import fnmatchcase
from typing import Any, Iterable

from . import lineage_service, metric_link, rules
from .lineage_graph import BY_DECLARATION, BY_QUERY, BY_RECORD, Graph, Node
from .lineage_service import Scanned, ScanModel, Seen
from .pbip_model import Model, resolve_folder
from .project import Project
from .report_files import COLUMN, Page, Report, read_report

AT_RISK, POSSIBLY, NO_RISK = "At risk", "Possibly at risk", "No known risk"
RISKS = (AT_RISK, POSSIBLY, NO_RISK)
ON_DISK, NO_PAGE, MODEL_ONLY = "a file on disk", "no page was read", "the scan doesn't say which table reads it"
NO_VISUALS, LINK_SIGNED = "it has no visuals", "the link is signed"


@dataclass
class Use:
    kind: str                                             # "measure", "report page", "report", "dashboard", ...
    name: str
    risk: str
    where: str = ""                                       # its workspace, or the report a page is in
    note: str = ""
    owner: str = ""                                       # declared consumers only

    def as_dict(self) -> dict[str, str]:
        return {k: v for k, v in vars(self).items() if v}

    def line(self) -> str:
        place = f" ({self.where})" if self.where else ""
        return f"{self.kind} {self.name}{place}: {self.risk.lower()}" + (f"; {self.note}" if self.note else "")


@dataclass
class Usage:
    model: str                                            # the name to show
    built: list[Use] = field(default_factory=list)
    declared: list[Use] = field(default_factory=list)
    not_listed: list[str] = field(default_factory=list)   # what the lists above can't include
    seen: Seen = field(default_factory=lambda: Seen("not checked: this model file isn't matched with a scanned model "
                                                    "(lineage.same_model)"))
    seen_only: int = 0                                    # reports the activity log names and the scan doesn't have
    seen_by_report: list[tuple[str, Seen]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def risks(self) -> dict[str, int]:
        return {r: sum(1 for u in self.built if u.risk == r) for r in RISKS}

    def as_dict(self) -> dict[str, Any]:
        """Without the seen counts: they move every day, so they sit outside the graph's content."""
        return {"model": self.model, "built_on_it": [u.as_dict() for u in self.built],
                "declared": [u.as_dict() for u in self.declared], "not_listed": self.not_listed, "notes": self.notes}

    def line(self) -> str:
        kinds: dict[str, int] = {}
        for u in self.built:
            kinds[u.kind] = kinds.get(u.kind, 0) + 1
        parts = ", ".join(f"{n} {k}{'s' if n != 1 else ''}" for k, n in kinds.items()) or "nothing found"
        r = self.risks()
        return (f"{self.model}: built on it: {parts}" + (f" ({r[AT_RISK]} at risk, {r[POSSIBLY]} possibly)" if self.built else "")
                + f". Declared: {len(self.declared)}")


@dataclass
class Tables:
    """One model's tables and which of them are bad, for telling what is at risk."""
    keys: dict[str, str]                                  # table name, lowercased -> its node
    names: dict[str, str]                                 # the same -> the name to show
    bad: set[str]                                         # lowercased names
    unread: bool = False                                  # some of its tables, or a model that feeds it, are in doubt

    def risk(self, used: Iterable[str] | None) -> tuple[str, str]:
        """(the risk, a note) for something that uses these tables; None when which ones isn't known."""
        if used is not None:
            hit = sorted({self.names.get(u.lower(), "") for u in used if u.lower() in self.bad})
            return (AT_RISK, "uses " + ", ".join(hit)) if hit else (NO_RISK, "")
        return (POSSIBLY, "") if self.bad or self.unread else (NO_RISK, "")


def tables_of(rows: list, keys: dict[str, str], names: dict[str, str]) -> Tables:
    """rows: the model's lineage rows. keys and names: its tables', by lowercased name."""
    by_key = {r.key: r for r in rows if r.key}
    bad = {n for n, key in keys.items() if key in by_key
           and (by_key[key].status != rules.PASSED or by_key[key].personal)}
    return Tables(keys, names, bad, any(r.key is None for r in rows))


# ---------------------------------------------------------------- the graph's downstream part

class _Down:
    def __init__(self, graph: Graph):
        self.g = graph

    def item(self, key: str, kind: str, label: str) -> str:
        return self.g.add(Node(key, kind, label))

    def link(self, source: str, target: str, kind: str = "used by", evidence: str = BY_RECORD, reader: str = "scan") -> None:
        self.g.link(source, target, kind, evidence, reader)


def _model_node(down: _Down, key: str, label: str, tables: Tables | None) -> None:
    down.item(key, "Power BI model", label)
    for t in sorted((tables.keys if tables else {}).values()):
        down.link(t, key, "part of", BY_QUERY, "model")


# ---------------------------------------------------------------- formulas and report pages

def _formulas(builder, down: _Down, model: Any, tables: Tables, usage: Usage, keys: dict[tuple[str, str, str], str],
              automatic: Iterable[str] = ()) -> None:
    """Measures and calculated columns. model: a model on disk or a scanned one. keys: (kind, table, name) -> node.
    automatic: Desktop's own date tables, whose columns aren't listed."""
    calculated = [c for c in model.columns if c.calculated and c.table not in automatic]
    unread = 0
    for kind, items in (("measure", model.measures), ("calculated column", calculated)):
        for x in sorted(items, key=lambda x: (x.table.lower(), x.name.lower())):
            if not x.expression:
                used, why = set(), "its formula isn't there to read"
            else:
                used, why = builder.tables_used(model, [x.expression], every_name=True)
            if kind == "calculated column":
                used = used | {x.table}                   # it is worked out row by row on its own table
            risk, note = tables.risk(used)
            if why and risk != AT_RISK:
                risk, note = tables.risk(None)[0], f"couldn't check: {why}"
            unread += bool(why)
            usage.built.append(Use(kind, builder.safe(x.name), risk, note=note))
            key = down.item(keys[(kind, x.table.lower(), x.name.lower())], kind, builder.safe(x.name))
            for u in sorted(used):
                if u.lower() in tables.keys:
                    down.link(tables.keys[u.lower()], key, "used by", BY_QUERY, "formula")
    if unread:
        usage.not_listed.append(f"Formulas that couldn't be followed: {unread}")


def _page_tables(builder, model: Model, page: Page) -> tuple[set[str], str | None]:
    """The model's tables a page uses, through its fields; and why some couldn't be worked out."""
    tables = {t.name.lower(): t.name for t in model.tables}
    columns = {(c.table.lower(), c.name.lower()): c for c in model.columns}
    measures = {(m.table.lower(), m.name.lower()): m for m in model.measures}
    used: set[str] = set()
    why = page.problems[0] if page.problems else None
    formulas: list[str] = []
    for f in sorted(page.fields):
        measure, column = measures.get((f.table.lower(), f.name.lower())), columns.get((f.table.lower(), f.name.lower()))
        if f.kind != COLUMN and measure is not None:
            formulas.append(measure.expression or "")
        elif f.kind == COLUMN and f.table.lower() in tables and (column is not None or not f.name):
            used.add(tables[f.table.lower()])
            if column is not None and column.calculated:
                formulas.append(column.expression or "")
        else:
            why = why or "it names a field the model doesn't have"
    for text in formulas:
        more, problem = builder.tables_used(model, [text], every_name=True) if text else (set(), "a formula isn't there to read")
        used |= more
        why = why or problem
    return used, why


def _report_pages(builder, down: _Down, report: Report, model: Model, tables: Tables, usage: Usage, key: str) -> None:
    name = builder.safe(report.name)
    down.item(key, "report", name)
    down.link(f"pbi:{model.key}", key, "used by", BY_RECORD, "report files")
    risks: list[str] = []
    for page in report.pages:
        label = builder.safe(page.label)
        used, why = _page_tables(builder, model, page)
        risk, note = tables.risk(used)
        if why and risk != AT_RISK:
            risk, note = tables.risk(None)[0], f"couldn't check: {why}"
        if not page.visuals:
            note = "; ".join(n for n in (note, NO_VISUALS) if n)
        risks.append(risk)
        usage.built.append(Use("report page", label, risk, name, note))
        page_id = builder._hash(page.name) if builder.patterns.found_in(page.name) else page.name
        page_key = down.item(f"{key}:page:{page_id}", "report page", f"{name} / {label}")
        for u in sorted(used):
            down.link(tables.keys[u.lower()], page_key, "used by", BY_QUERY, "report files")
        down.link(page_key, key, "part of", BY_RECORD, "report files")
    if report.problem:
        risks.append(tables.risk(None)[0])
        usage.not_listed.append(f"Fields of the report {name}: {report.problem}")
    worst = next((r for r in RISKS if r in risks), NO_RISK)
    usage.built.append(Use("report", name, worst, ON_DISK, "" if report.pages else NO_PAGE))


# ---------------------------------------------------------------- what is linked to catalog metrics

def _metrics(builder, down: _Down, model: Model, usage: Usage, links: metric_link.Facts, keys: dict) -> None:
    signed = {f.measure: f for f in links.links if f.measure}
    broken = 0
    risk_of = {u.name: u.risk for u in usage.built if u.kind == "measure"}
    for m in sorted(model.measures, key=lambda m: m.key):
        if m.link_problem:
            broken += 1
        link = m.metric_link
        if not link or link["classification"] != metric_link.BUSINESS:
            continue
        name = builder.safe(link["id"] or "(no ID)")
        if links.problem:
            state = "whether the link is signed: not checked"
        else:
            fact = signed.get(m.key)
            state = LINK_SIGNED if fact is not None and fact.metric and fact.result == rules.PASSED else \
                "the link isn't signed, so it counts for nothing yet"
        usage.built.append(Use("catalog metric", name, risk_of.get(builder.safe(m.name), POSSIBLY),
                               note=f"through {builder.safe(m.name)}; {state}"))
        key = down.item(f"catalog:{link['catalog']}:{builder._hash(link['metric'])}", "catalog metric", name)
        down.link(keys[("measure", m.table.lower(), m.name.lower())], key, "linked to", BY_RECORD, "metric links")
    if broken:
        usage.not_listed.append(f"Metric links that can't be read: {broken}")


def _copilot(model: Model, usage: Usage) -> None:
    c = model.copilot
    if c.instructions_chars is not None:
        usage.notes.append("it has AI instructions")
    if c.verified_answers:
        usage.not_listed.append(f"Verified answers: {c.verified_answers}, whose fields aren't read")
    if c.problems:
        usage.not_listed.append("Copilot files: some couldn't be read")


# ---------------------------------------------------------------- the Service side

def _scan_uses(down: _Down, scanned: Scanned, m: ScanModel, tables: Tables, usage: Usage) -> None:
    """Every report, dashboard, app and model the scan ties to this model, across all workspaces. None says which tables it
    uses, so each is at most "possibly at risk"."""
    risk, _ = tables.risk(None)

    def add(kind: str, name: str, where: str, key: str, note: str = "") -> None:
        usage.built.append(Use(kind, name, risk, where, note))
        down.item(key, kind, f"{where} / {name}" if where else name)
        down.link(m.key, key)
    for r in scanned.reports:
        if r.model != m.id or r.personal:
            continue
        notes = ["another workspace"] if r.workspace != m.workspace else []
        if r.copies:
            notes.append(f"{len(r.copies)} app cop{'y' if len(r.copies) == 1 else 'ies'}"
                         + (f" ({r.by_name} matched by name)" if r.by_name else ""))
        add("report", r.name, r.workspace, f"svc:report:{r.id}", ", ".join(notes))
    for d in scanned.dashboards:
        if m.id in d.models:
            add("dashboard", d.name, d.workspace, f"svc:dashboard:{d.id}")
    for a in scanned.apps:
        if m.id in a.models:
            add("app", a.name, "", f"svc:app:{a.id}")
    for other in scanned.models:
        if other.key in m.feeds and not any(u.kind == "model" and u.name == other.label for u in usage.built):
            add("model", other.label, "", other.key, MODEL_ONLY)


def _scan_seen(scanned: Scanned, m: ScanModel, usage: Usage) -> None:
    mine = {i for r in scanned.reports if r.model == m.id for i in (r.id, *(copy for copy, _ in r.copies))}
    usage.seen = lineage_service.seen(scanned, lambda c: c.get("model") == m.id or (c["kind"] == "model" and c["item"] == m.id)
                                      or (c["kind"] == "report" and c["item"] in mine))     # an export's event names no model
    if usage.seen.problem:
        return
    usage.seen_only = len(lineage_service.unlisted_reports(scanned).get(m.id, ()))
    for r in scanned.reports:
        if r.model == m.id and not r.personal:
            ids = {r.id} | {copy for copy, _ in r.copies}
            usage.seen_by_report.append((r.name, lineage_service.seen(
                scanned, lambda c, ids=ids: c["kind"] == "report" and c["item"] in ids)))


# ---------------------------------------------------------------- everything

def _consumers(down: _Down, block: dict, key: str, tables: Tables, usage: Usage) -> None:
    for c in block["consumers"]:
        if any(fnmatchcase(key.lower(), p.lower()) for p in c["models"]):
            usage.declared.append(Use(c["kind"], c["name"], tables.risk(None)[0], note=f"uses its {c['uses']}", owner=c["owner"]))
            node = down.item(f"consumer:{c['id']}", "declared consumer", c["name"])
            down.g.add(replace(down.g.nodes[node], owner=c["owner"]))
            down.link(key, node, "used by", BY_DECLARATION, "settings")


def _models_reading(graph: Graph, tables: dict[str, Tables], names: dict[str, str], out: dict[str, Usage]) -> None:
    """Models with a query on another model here, whose tables it reads are known. tables and names: by the model's key."""
    owner = {key: model for model, t in tables.items() for key in t.keys.values()}
    parents: dict[str, list[str]] = {}
    for e in graph.edges:
        parents.setdefault(e.target, []).append(e.source)
    for reader, mine in tables.items():
        read: dict[str, set[str]] = {}
        waiting, seen = list(mine.keys.values()), set()
        while waiting:
            here = waiting.pop()
            if here in seen:
                continue
            seen.add(here)
            if owner.get(here, reader) != reader:
                read.setdefault(owner[here], set()).add(here)       # a model further back is that model's own reader
                continue
            waiting += parents.get(here, [])
        for model, keys in sorted(read.items()):
            risk, note = tables[model].risk([n for n, key in tables[model].keys.items() if key in keys])
            out[model].built.append(Use("model", names[reader], risk, note=note))
            if not any(e.source == model and e.target == reader for e in graph.edges):
                graph.link(model, reader, "used by", BY_QUERY, "query")


def work_out(project: Project, built, scanned: Scanned, rows: list, scan_rows: list, block: dict, max_bytes: int,
             links: metric_link.Facts) -> tuple[dict[str, Usage], list[str]]:
    """({pbi:<model> or svc:model:<ID>: its Usage}, notes about reports on disk that read no configured model)."""
    builder, down = built.builder, _Down(built.graph)
    out: dict[str, Usage] = {}
    notes: list[str] = []
    disk: dict[str, tuple[Model, Tables]] = {}
    same = {resolve_folder(project, e["folder"]).resolve(): e["model_id"].lower() for e in block["same_model"]}
    joined: dict[str, str] = {}                           # model key -> the scanned model's ID
    for name, model in built.models:
        if f"pbi:{model.key}" in out:             # two folders of one name: neither can be told apart
            continue
        usage = out[f"pbi:{model.key}"] = Usage(name)
        mine = [r for r in rows if r.model_key == model.key]
        if model.key in built.problems:
            usage.not_listed.append(f"What is built on it: {built.problems[model.key]}")
            _consumers(down, block, f"pbi:{model.key}", Tables({}, {}, set(), True), usage)
            continue
        real = [t for t in model.tables if (model.key, t.name) in built.keys]
        tables = tables_of(mine, {t.name.lower(): built.keys[(model.key, t.name)] for t in real},
                           {t.name.lower(): builder.safe(t.name) for t in real})
        disk[model.key] = (model, tables)
        _model_node(down, f"pbi:{model.key}", name, tables)
        shown = _node_keys(builder, model)
        _formulas(builder, down, model, tables, usage, shown, {t.name for t in model.tables if t.automatic})
        _metrics(builder, down, model, usage, links, shown)
        _copilot(model, usage)
        if model.folder.resolve() in same:
            joined[model.key] = same[model.folder.resolve()]

    by_folder = {model.folder.resolve(): model for model, _ in disk.values()}
    seen_names: dict[str, int] = {}
    for configured in block["report_folders"]:
        report = read_report(configured, resolve_folder(project, configured), max_bytes)
        name = builder.safe(report.name)
        base = "pbir:" + (builder._hash(report.name) if builder.patterns.found_in(report.name)
                          else "-".join(report.name.lower().split()))
        seen_names[base] = seen_names.get(base, 0) + 1
        key = base if seen_names[base] == 1 else f"{base}:{builder._hash(configured)}"
        model = by_folder.get(report.model_path) if report.model_path else None
        if model is None and report.model_id:
            model = next((disk[k][0] for k, model_id in joined.items() if model_id == report.model_id), None)
        if model is None:
            notes.append(f"Report {name}: " + (report.problem if report.problem and not (report.model_path or report.model_id) else
                                               "it reads a model that isn't one of the model folders in settings"))
            continue
        _report_pages(builder, down, report, model, disk[model.key][1], out[f"pbi:{model.key}"], key)

    scan_tables = {m.key: Tables({}, {}, set(), True) if m.problem else tables_of(
        [r for r in scan_rows if r.model_key == m.key], {t.name.lower(): t.key for t in m.tables},
        {t.name.lower(): builder.safe(t.name) for t in m.tables}) for m in scanned.models}
    waiting = [m for m in scanned.models if scan_tables[m.key].risk(None)[0] != NO_RISK]
    while waiting:                                        # a model fed by a doubtful one is doubtful, whatever it says itself
        for other in scanned.models:
            if other.key in waiting[0].feeds and scan_tables[other.key].risk(None)[0] == NO_RISK:
                scan_tables[other.key].unread = True
                waiting.append(other)
        waiting.pop(0)
    for m in scanned.models:
        out[m.key] = Usage(m.label)
    _models_reading(down.g, {**{f"pbi:{k}": t for k, (_, t) in disk.items()}, **scan_tables},
                    {**{f"pbi:{k}": out[f"pbi:{k}"].model for k in disk}, **{m.key: m.label for m in scanned.models}}, out)
    for m in scanned.models:
        usage, tables = out[m.key], scan_tables[m.key]
        _model_node(down, m.key, m.label, tables)
        if m.problem:
            usage.not_listed.append(f"Measures and calculated columns: {m.problem}")
        else:
            keys = {(kind, x.table.lower(), x.name.lower()):
                    f"svc:{kind.split()[-1]}:{m.id}:{builder._hash(x.table + '|' + x.name)}"
                    for kind, items in (("measure", m.measures), ("calculated column", m.columns)) for x in items}
            _formulas(builder, down, m, tables, usage, keys)
        _scan_uses(down, scanned, m, tables, usage)
        _scan_seen(scanned, m, usage)
        usage.notes += m.notes
        _consumers(down, block, m.key, tables, usage)

    scan_names = {}
    for m in scanned.models:
        scan_names.setdefault("-".join(m.raw_name.lower().split()), []).append(m)
    for model_key, (model, tables) in disk.items():
        usage = out[f"pbi:{model_key}"]
        twin = scanned.model(joined.get(model_key))
        if twin is not None:
            _scan_uses(down, scanned, twin, tables, usage)
            _scan_seen(scanned, twin, usage)
            down.link(f"pbi:{model_key}", twin.key, "the same model", BY_DECLARATION, "settings")
        elif model_key in joined:
            usage.not_listed.append("Reports in the Service: the model named in lineage.same_model isn't in the scan")
        elif scanned.problem:
            usage.not_listed.append(f"Reports in the Service: {scanned.problem}")
        else:
            usage.not_listed.append("Reports in the Service: this model file isn't matched with a scanned model "
                                    "(lineage.same_model)")
            if model_key in scan_names:
                usage.notes.append("a scanned model has the same name; whether it is the same model isn't confirmed")
        _consumers(down, block, f"pbi:{model_key}", tables, usage)
    return out, notes


def _node_keys(builder, model: Model) -> dict[tuple[str, str, str], str]:
    """Each measure's and calculated column's node: its own item key, or a hash in its place when a person is inside it."""
    return {(kind, x.table.lower(), x.name.lower()):
            f"pbi:{model.key}:{builder._hash(x.key)}" if builder.patterns.found_in(x.key) else x.key
            for kind, items in (("measure", model.measures), ("calculated column", model.columns)) for x in items}
