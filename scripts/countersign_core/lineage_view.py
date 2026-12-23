"""What the lineage view shows (lineage step L1, commit 4), as plain data: no HTML, no color and no position.

    build(report)          every page of the view, from a lineage run (lineage_rules.run): View
    committed(report, model)   the one picture that may be committed (docs/lineage/fec_lineage.svg): files on disk only

    View.models            the coverage list and the map of each model, the scanned models after the model files
    View.sources           the map from one source to every table that reads it
    View.consumers         the map from one report, app, dashboard, catalog metric or declared consumer back to its sources

A picture is boxes and lines. Solid lines are recorded or read from a query, wavy ones are declared in settings, and dashed ones
are gaps: every branch that ends badly, and every table typed into its model, gets a gap box, so a picture never looks more
complete than the status says. Every name here went through lineage_readers.safe; who draws it still escapes it.

Reads nothing itself: no file, no network, nothing from the AI side. A web front end can start from the same data.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import rules
from .lineage_graph import (BROKEN, BROKEN_END, BY_DECLARATION, COULDNT, DECLARED, NO_SOURCE, PARTLY, STATUSES, TRACED, TYPED,
                            UNKNOWN_END, End, Graph)
from .lineage_rules import LineageReport, Row
from .lineage_service import SCAN_TABLE
from .lineage_usage import MODEL_ONLY, NO_PAGE, ON_DISK, Use, Usage
from .lineage_readers import PBI_TABLE

TABLES = (PBI_TABLE, SCAN_TABLE)
QUERY = "query on another model"
MODEL = "Power BI model"
CONSUMERS = ("report", "report page", "dashboard", "app", "catalog metric", "declared consumer")
SOURCES = ("declared source", "loaded file", "file", "web", "warehouse table", "dbt source", "dbt seed", "personal location")
FOLDED = ("loaded file", "exported file", "dbt source", "dbt model", "dbt snapshot", "warehouse table")
SOLID, WAVY, DASHED = "solid", "wavy", "dashed"
GAPS = {BROKEN_END: "broken", TYPED: "none", UNKNOWN_END: "unknown"}         # how a branch ends -> the look of its gap box
MAX_PICTURES = 300                                       # of each kind in one file; what is left out is said
MAX_USERS = 8                                            # of one kind beside one table; the rest is one box with a count


@dataclass
class Box:
    key: str
    lines: list[str]                                     # its name; several when a chain is folded into one box
    sub: str
    look: str = "plain"                                  # plain, table, focus, used, risk, broken, none, unknown
    full: str = ""                                       # everything, for the tooltip
    status: str | None = None                            # a table's, one of STATUSES
    native: bool = False
    row: str | None = None                               # the page it opens


@dataclass
class Picture:
    title: str
    boxes: dict[str, Box] = field(default_factory=dict)
    lines: dict[tuple[str, str], str] = field(default_factory=dict)          # (from, to) -> SOLID, WAVY or DASHED
    zero: set[str] = field(default_factory=set)          # the boxes of the main column
    down: set[str] = field(default_factory=set)          # the boxes to its right
    heads: tuple[str, str, str] = ("Original source", "In between", "Model table")
    used_by: str = "Used by"
    aside: bool = False                                  # statuses in a column of their own, beside the tables


@dataclass
class TableView:
    id: str
    row: Row
    traced_to: str
    detail: str
    query: str
    branches: list[list[tuple[str, str, str]]] = field(default_factory=list)      # (name, what it is, look), upstream first
    asked: list[tuple[str, list[tuple[str, str, str]]]] = field(default_factory=list)      # what built it?
    picture: Picture | None = None
    good: int = 0                                        # branches that end well
    users: dict[str, int] = field(default_factory=dict)  # kind -> how many are known to use this table
    loose: list[str] = field(default_factory=list)       # what uses the model, with no word on which tables
    why: str = ""


@dataclass
class ModelView:
    id: str
    name: str
    scanned: bool
    tables: list[TableView]
    usage: Usage | None
    picture: Picture | None

    def count(self, status: str) -> int:
        return sum(1 for t in self.tables if t.row.lineage == status)

    @property
    def attention(self) -> int:
        return sum(1 for t in self.tables if t.row.status != rules.PASSED)

    @property
    def native(self) -> int:
        return sum(1 for t in self.tables if t.row.native)


@dataclass
class View:
    models: list[ModelView]
    sources: list[tuple[str, Picture]]                   # (what the list calls it, the picture)
    consumers: list[tuple[str, Picture]]
    left_out: list[str]                                  # what isn't in this file, and how to see it
    notes: list[str]
    checked_at: str
    scan: str                                            # which Service scan it was built from, or why there is none


# ---------------------------------------------------------------- small words

def plural(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"


def _listed(names: list[str], most: int = 2) -> str:
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


def _name(kind: str, label: str) -> str:
    """A node's short name. The box says what it is, and the tooltip has it all."""
    if kind == "personal location":
        return "Personal location"
    if kind in TABLES or kind == "report page":
        return label.rsplit(" / ", 1)[-1]
    if kind.startswith("dbt ") or kind == "warehouse table":
        relation = label.split(" in ", 1)[0]
        return relation.rsplit(".", 1)[-1] if kind in ("dbt model", "dbt seed", "dbt snapshot") else relation
    return label


def _gap(end: End) -> tuple[str, str]:
    if end.state == TYPED:
        return "No source", end.reason
    if end.state == BROKEN_END:
        return "Origin unknown", {"table": "nothing recorded builds it", "file": "nobody declared the file",
                                  "web": "nobody declared the address"}.get(end.gap, end.reason)
    return ("Not looked up", "no reader for that warehouse") if end.gap == "reader" else ("Couldn't be followed", end.reason)


# ---------------------------------------------------------------- pictures

class _Maker:
    def __init__(self, graph: Graph, rows: dict[str, Row], ids: dict[str, str]):
        self.g, self.rows, self.ids = graph, rows, ids
        self.up: dict[str, list[str]] = {}
        self.out: dict[str, list[str]] = {}
        self.evidence: dict[tuple[str, str], set[str]] = {}
        self.kinds: dict[tuple[str, str], set[str]] = {}
        for e in sorted(graph.edges):
            pair = (e.source, e.target)
            if pair not in self.evidence:
                self.up.setdefault(e.target, []).append(e.source)
                self.out.setdefault(e.source, []).append(e.target)
            self.evidence.setdefault(pair, set()).add(e.evidence)
            self.kinds.setdefault(pair, set()).add(e.kind)

    def shown(self, key: str) -> bool:
        """Desktop's own date tables have no row and are never drawn."""
        return self.g.nodes[key].kind not in TABLES or key in self.rows

    def box(self, key: str, look: str = "") -> Box:
        n = self.g.nodes[key]
        row = self.rows.get(key)
        look = look or ("table" if n.kind in TABLES else "broken" if n.kind == "personal location" else "plain")
        sub = "masked: it holds a name, or is on a local drive" if n.kind == "personal location" else \
            n.label.rsplit(" / ", 1)[0] if n.kind in TABLES or n.kind == "report page" else n.kind
        return Box(key, [_name(n.kind, n.label)], sub, look, f"{n.label} ({n.kind})", row.lineage if row else None, n.native,
                   self.ids.get(key))

    def add(self, p: Picture, key: str, look: str = "") -> None:
        if key not in p.boxes:
            p.boxes[key] = self.box(key, look)

    def line(self, p: Picture, a: str, b: str) -> None:
        p.lines[(a, b)] = WAVY if self.evidence[(a, b)] == {BY_DECLARATION} else SOLID

    def upstream(self, p: Picture, starts: list[str]) -> None:
        """Everything behind the starts, and a gap box wherever a branch ends badly."""
        waiting, seen = sorted(starts), set(starts)
        while waiting:
            here = waiting.pop()
            self.add(p, here)
            self.gaps(p, here)
            for s in self.up.get(here, ()):
                if self.g.nodes[here].kind == MODEL and not self.shown(s) or self.kinds[(s, here)] == {"the same model"}:
                    continue
                if self.g.nodes[s].kind == MODEL and self.g.nodes[here].kind == MODEL and not s.startswith("model:"):
                    continue                             # which of its tables is known better, or not at all
                self.add(p, s)
                self.line(p, s, here)
                if s not in seen:
                    seen.add(s)
                    waiting.append(s)

    def gaps(self, p: Picture, key: str) -> None:
        node = self.g.nodes[key]
        if node.kind == "personal location":             # it is its own gap box
            return
        for i, end in enumerate(node.ends):
            if end.state in GAPS:
                self.gap(p, key, end, f"gap:{i}:{key}")

    @staticmethod
    def gap(p: Picture, key: str, end: End, gap_key: str) -> None:
        name, sub = _gap(end)
        p.boxes[gap_key] = Box(gap_key, [name], sub, GAPS[end.state], end.reason)
        p.lines[(gap_key, key)] = DASHED

    def own_gaps(self, p: Picture, row: Row) -> None:
        """What the walk itself found (a loop, too many steps): no box says it yet."""
        drawn = {e for b in p.boxes if b in self.g.nodes for e in self.g.nodes[b].ends}
        for i, end in enumerate(e for e in row.ends if e.state in GAPS and e not in drawn):
            self.gap(p, row.key, end, f"gap:walk{i}:{row.key}")

    # ---- the pictures
    def model(self, name: str, rows: list[Row]) -> Picture:
        p = Picture(f"{name}: where each table comes from", aside=True)
        p.zero = {r.key for r in rows}
        self.upstream(p, sorted(p.zero))
        for r in rows:
            self.own_gaps(p, r)
            p.boxes[r.key].sub = ""
        return p

    def table(self, row: Row) -> Picture:
        p = Picture(f"{row.table}: every path back, and what uses it", zero={row.key},
                    heads=("Original source", "In between", "This table"))
        self.upstream(p, [row.key])
        self.own_gaps(p, row)
        p.boxes[row.key].look = "focus"
        self.users(p, [row.key])
        return p

    def users(self, p: Picture, tables: list[str], wanted=lambda key: True, cut: bool = True) -> None:
        """What is known to use these tables: formulas, pages and their reports, metrics, and tables that read them."""
        waiting, seen = sorted(tables), set(tables)
        found: list[tuple[str, str]] = []
        while waiting:
            here = waiting.pop(0)
            for t in self.out.get(here, ()):
                kind = self.g.nodes[t].kind
                if kind == MODEL or t in p.boxes and t not in p.down and t not in tables or not self.shown(t) or not wanted(t):
                    continue
                found.append((here, t))
                if t not in seen:
                    seen.add(t)
                    p.down.add(t)
                    if kind not in TABLES:
                        waiting.append(t)
        by_kind: dict[str, list[str]] = {}
        for k in sorted(p.down, key=lambda k: (self.g.nodes[k].label.lower(), k)):
            by_kind.setdefault(self.g.nodes[k].kind, []).append(k)
        instead: dict[str, str] = {}
        for kind, keys in by_kind.items():
            if cut and len(keys) > MAX_USERS:
                more = f"more:{kind}"
                rest = keys[MAX_USERS - 1:]
                p.boxes[more] = Box(more, [f"{len(rest)} more"], kind, "used", ", ".join(self.g.nodes[k].label for k in rest))
                instead.update({k: more for k in rest})
        bad = {t for t in tables if self.rows[t].status != rules.PASSED or self.rows[t].personal}
        at_risk = set(bad)
        for a, b in found:                               # nearest first
            if a in at_risk:
                at_risk.add(b)
        p.down = {instead.get(k, k) for k in p.down}
        for k in sorted(at_risk & set(instead)):
            p.boxes[instead[k]].look = "risk"
        for k in p.down:
            if k in self.g.nodes:
                self.add(p, k, "risk" if k in at_risk else "used")
        for a, b in found:
            a, b = instead.get(a, a), instead.get(b, b)
            if a != b:
                p.lines[(a, b)] = SOLID

    def known_users(self, key: str) -> set[str]:
        p = Picture("", {key: self.box(key)}, zero={key})
        self.users(p, [key], cut=False)
        return p.down

    def source(self, key: str) -> Picture | None:
        """From one source to every table that reads it, however far down."""
        p = Picture(f"What reads {_name(self.g.nodes[key].kind, self.g.nodes[key].label)}",
                    heads=("This source", "In between", "Tables that read it"))
        waiting, seen, reached = [key], {key}, False
        while waiting:
            here = waiting.pop()
            self.add(p, here, "focus" if here == key else "")
            for t in self.out.get(here, ()):
                kind = self.g.nodes[t].kind
                if kind in TABLES:
                    if not self.shown(t):
                        continue
                    reached = True
                elif kind == MODEL and not t.startswith("model:") or not (
                        kind in SOURCES or kind.startswith("dbt ") or kind in ("exported file", QUERY, MODEL)):
                    continue
                self.add(p, t)
                self.line(p, here, t)
                if t not in seen:
                    seen.add(t)
                    waiting.append(t)
        return p if reached else None

    def consumer(self, key: str) -> Picture:
        """From something that uses a model back to the sources. A report whose pages name their tables shows only those."""
        kind = self.g.nodes[key].kind
        p = Picture(f"What {self.g.nodes[key].label} is built on", zero={key}, heads=("Original source", "In between", f"This {kind}"))
        pages = [s for s in self.up.get(key, ()) if self.g.nodes[s].kind == "report page" and self.up.get(s)]
        self.add(p, key, "focus")
        if pages:
            for s in pages:
                self.add(p, s)
                self.line(p, s, key)
            self.upstream(p, pages)
        else:
            self.upstream(p, [key])
        for k in sorted(k for k in p.boxes if k in self.rows):
            self.own_gaps(p, self.rows[k])
        return p


def fold(p: Picture) -> Picture:
    """Chains that never branch, drawn as one box that still names every step. The table's own page shows each step alone."""
    into: dict[str, list[str]] = {}
    out: dict[str, list[str]] = {}
    for a, b in p.lines:
        into.setdefault(b, []).append(a)
        out.setdefault(a, []).append(b)

    def joins(a: str, b: str) -> bool:
        return (len(out.get(a, ())) == 1 and len(into.get(b, ())) == 1 and p.lines[(a, b)] == SOLID
                and all(x in p.boxes and p.boxes[x].sub in FOLDED and p.boxes[x].look == "plain" for x in (a, b)))
    starts = [k for k in p.boxes if not (len(into.get(k, ())) == 1 and joins(into[k][0], k))]
    new = Picture(p.title, {}, {}, p.zero, p.down, p.heads, p.used_by, p.aside)
    last: dict[str, str] = {}                            # the end of a chain -> its box
    for k in starts:
        chain = [k]
        while len(out.get(chain[-1], ())) == 1 and joins(chain[-1], out[chain[-1]][0]):
            chain.append(out[chain[-1]][0])
        boxes = [p.boxes[c] for c in chain]
        subs = [b.sub for b in boxes]
        words = [f"{subs.count(s)} {s}s" if subs.count(s) > 1 else s for s in dict.fromkeys(subs)]
        new.boxes[k] = boxes[0] if len(boxes) == 1 else Box(k, [b.lines[0] for b in boxes], ", ".join(words), "plain",
                                                            " -> ".join(b.full for b in boxes))
        last[chain[-1]] = k
    for (a, b), look in p.lines.items():
        if a in last and b in new.boxes:
            new.lines[(last[a], b)] = look
    return new


# ---------------------------------------------------------------- one table's words

def _branches(p: Picture, key: str) -> list[list[Box]]:
    """The shortest way from each place a branch starts down to the table, upstream first."""
    into: dict[str, list[str]] = {}
    for a, b in sorted(p.lines):
        if b not in p.down:
            into.setdefault(b, []).append(a)
    after, queue = {key: ""}, [key]
    for here in queue:
        for a in into.get(here, ()):
            if a not in after:
                after[a] = here
                queue.append(a)
    ways = []
    for start in sorted((k for k in queue if not into.get(k)), key=lambda k: (p.boxes[k].lines[0].lower(), k)):
        way = [start]
        while after[way[-1]]:
            way.append(after[way[-1]])
        ways.append([p.boxes[k] for k in way])
    return [] if ways == [[p.boxes[key]]] else ways


def _users_words(users: dict[str, int]) -> str:
    parts = [plural(n, kind) for kind, n in users.items()]
    return " and ".join([", ".join(parts[:-1]), parts[-1]] if len(parts) > 1 else parts)


def _table(maker: _Maker, table_id: str, row: Row, usage: Usage | None, looked: dict) -> TableView:
    reason = (row.reasons or row.notes or [""])[0]
    if row.key is None:
        return TableView(table_id, row, "Couldn't be read", reason, "Not known",
                         why="Nothing can be said about these tables until the model can be read.")
    p = maker.table(row)
    ways = _branches(p, row.key)
    bad = [w for w in ways if w[0].look in ("broken", "unknown")]
    starts = [w[0].lines[0] for w in ways if w[0].look not in GAPS.values()]
    traced = {TRACED: _listed(starts), DECLARED: _listed(starts), NO_SOURCE: "No source", COULDNT: "Couldn't be followed",
              PARTLY: f"{len(ways) - len(bad)} of {len(ways)} branches",
              BROKEN: "Personal location, masked" if row.personal else
              "Stops at " + _listed(list(dict.fromkeys(w[1].lines[0] for w in bad if len(w) > 1)) or ["the table itself"])}
    readers = {e.reader for e in maker.g.edges if e.target == row.key}
    typed = bool(row.ends) and all(e.state == TYPED for e in row.ends)
    view = TableView(table_id, row, traced[row.lineage], reason,
                     "Native SQL" if row.native else "Typed in or generated" if typed else
                     "Formula (DAX)" if readers == {"formula"} else "Power Query",
                     [[(b.lines[0], b.sub or "Power BI table", b.look) for b in w] for w in ways], picture=p, good=len(ways) - len(bad))
    for w in bad:
        at = w[1] if len(w) > 1 else w[0]
        if at.key in looked and at.lines[0] not in [name for name, _ in view.asked]:
            view.asked.append((at.lines[0], looked[at.key]))
    exact = maker.known_users(row.key)
    for k in sorted(exact, key=lambda k: (maker.g.nodes[k].kind, k)):
        kind = maker.g.nodes[k].kind
        if kind == QUERY:                                # only a step on the way to the other model's table
            continue
        kind = "table" if kind in TABLES else kind
        view.users[kind] = view.users.get(kind, 0) + 1
    labels = {maker.g.nodes[k].label for k in exact}
    for u in usage.built if usage is not None else []:
        if _tables_unknown(u) and u.name not in labels and f"{u.where} / {u.name}" not in labels:
            view.loose.append(f"{u.kind} {u.name}" + (f" ({u.where})" if u.where else ""))
    view.why = _why(row, view)
    return view


def _tables_unknown(u: Use) -> bool:
    """It uses the model, and nothing says which tables: a scan never does, and a formula or page may be unreadable."""
    if u.kind in ("report", "dashboard", "app") and u.where != ON_DISK:
        return True
    return u.note.startswith("couldn't check:") or u.note in (NO_PAGE, MODEL_ONLY)


def _why(row: Row, view: TableView) -> str:
    n = len(view.loose)
    unread = f" {n} more use{'s' if n == 1 else ''} the model, but which tables isn't known." if n else ""
    used = _users_words(view.users)
    if row.status == rules.PASSED and not row.personal:
        return (f"{used} {'uses' if sum(view.users.values()) == 1 else 'use'} it. No known risk from this table."
                if used else "Nothing found uses it directly.") + unread
    trouble = {PARTLY: "part of its data can't be traced", BROKEN: "nobody can say where its data comes from",
               COULDNT: "where its data comes from couldn't be checked"}.get(row.lineage, "its data comes from a personal location")
    if row.personal:
        trouble = "its data comes from a personal location"
    return (f"{used} {'is' if sum(view.users.values()) == 1 else 'are'} at risk: {trouble}." if used else
            f"Nothing found uses it directly, but {trouble}.") + unread


# ---------------------------------------------------------------- everything

def named(row: Row, only: str) -> bool:
    wanted = only.lower().removesuffix(".semanticmodel")
    return wanted in (row.model.lower(), row.model_key.lower(), row.model.lower().rsplit(" / ", 1)[-1])


def build(report: LineageReport, only: str | None = None) -> View:
    """only: the pages of that one model. The report must hold every model, so a chain through another one is still whole."""
    graph = report.built.graph if report.built else Graph()
    looked = report.built.builder.looked if report.built and report.built.builder else {}
    every = [(r, False) for r in report.rows] + [(r, True) for r in report.scan_rows]
    ids = {r.key: f"t{i}" for i, (r, _) in enumerate(every) if r.key}
    maker = _Maker(graph, {r.key: r for r, _ in every if r.key}, ids)
    groups: dict[tuple[bool, str, str], list[tuple[str, Row]]] = {}
    for i, (r, scanned) in enumerate(every):
        if only and not named(r, only):
            continue
        groups.setdefault((scanned, r.model_key, r.model), []).append((f"t{i}", r))
    left_out: list[str] = [f"Only the pages of {only} are in this file"] if only else []
    mine = {r.key for r, _ in every if r.key and (not only or named(r, only))}
    models, drawn = [], 0
    for n, ((scanned, key, name), rows) in enumerate(groups.items()):
        usage = report.usage.get(key if scanned else f"pbi:{key}")
        tables = [_table(maker, i, r, usage, looked) for i, r in rows]
        for t in tables:
            if t.picture is not None:
                drawn += 1
                if drawn > MAX_PICTURES:
                    t.picture = None
        followed = [r for _, r in rows if r.key]
        models.append(ModelView(f"m{n}", name, scanned, tables, usage, fold(maker.model(name, followed)) if followed else None))
    if drawn > MAX_PICTURES:
        left_out.append(f"Pictures of {drawn - MAX_PICTURES} tables: only the first {MAX_PICTURES} are in this file. Their words are "
                        "all here. For one model's: --view --where MODEL")

    def pictures(kinds: tuple[str, ...], draw, what: str) -> list[tuple[str, Picture]]:
        keys = sorted((k for k, n in graph.nodes.items() if n.kind in kinds), key=lambda k: (graph.nodes[k].label.lower(), k))
        found = []
        for k in keys:
            p = draw(k)
            if p is not None and any(b in mine for b in p.boxes):
                n = graph.nodes[k]
                label = "A personal location, masked" if n.kind == "personal location" else n.label
                found.append((f"{label} ({n.kind})", fold(p)))
        if len(found) > MAX_PICTURES:
            left_out.append(f"{len(found) - MAX_PICTURES} {what}: only the first {MAX_PICTURES} are in this file")
        return found[:MAX_PICTURES]
    sources = pictures(SOURCES, maker.source, "sources")
    consumers = pictures(CONSUMERS, maker.consumer, "consumers")
    s = report.scanned
    scan = "no Service scan was looked for" if s is None else f"Service models: not checked: {s.problem}" if s.problem else \
 f"Service scan of {str(s.as_of)[:16].replace('T', ' ')} UTC" + (" (made up)" if s.stand_in else "")
    return View(models, sources, consumers, left_out, list(report.notes), report.checked_at, scan)


def committed(report: LineageReport, model_key: str) -> Picture | None:
    """One model from its sources to its measures and report pages, from files on disk only: nothing from a scan, the catalog or
    settings' list of consumers. Whether the model is public is the caller's to check first."""
    rows = [r for r in report.rows if r.model_key == model_key]
    if not rows or any(r.key is None for r in rows):
        return None
    maker = _Maker(report.built.graph, {r.key: r for r in report.rows if r.key}, {})
    p = maker.model(rows[0].model, rows)
    p.aside = False
    maker.users(p, sorted(p.zero), wanted=lambda key: key.startswith((f"pbi:{model_key}:", "pbir:")))
    for r in rows:
        p.boxes[r.key].sub = ""
    p.title = f"{rows[0].model}: from the original source to what uses each table"
    return fold(p)
