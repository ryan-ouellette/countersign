"""What the lineage view shows (lineage step L1, commit 4), as plain data: no HTML, no color and no position.

    build(report)          every page of the view, from a lineage run (lineage_rules.run): View
    committed(report, model, signed)   the one picture that may be committed (docs/lineage/fec_lineage.svg), top to bottom: Story.
                           Files on disk only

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
from .lineage_usage import MODEL_ONLY, NO_PAGE, NO_VISUALS, ON_DISK, Use, Usage
from .lineage_outside import Counted, count
from .lineage_readers import MAX_BUILDERS, PBI_TABLE, Possible

TABLES = (PBI_TABLE, SCAN_TABLE)
QUERY = "query on another model"
MODEL = "Power BI model"
CONSUMERS = ("report", "report page", "dashboard", "app", "catalog metric", "declared consumer")
WAREHOUSE_BUILT = ("warehouse view", "warehouse function", "warehouse synonym", "warehouse dynamic table")       # built from what they read, so never a source
SOURCES = ("declared source", "loaded file", "stage", "file", "web", "warehouse table", "dbt source", "dbt seed", "personal location")
FOLDED = ("loaded file", "stage", "exported file", "dbt source", "dbt model", "dbt snapshot", "warehouse table", *WAREHOUSE_BUILT)
DOWNSTREAM = ("measure", "calculated column", MODEL) + CONSUMERS          # never drawn as if data came from them
MAP_ORDER = (TRACED, DECLARED, PARTLY, BROKEN, NO_SOURCE, COULDNT)
STEPS, GAP = "steps", "gap"
SOLID, WAVY, DASHED = "solid", "wavy", "dashed"
GAPS = {BROKEN_END: "broken", TYPED: "none", UNKNOWN_END: "unknown"}         # how a branch ends -> the look of its gap box
MAX_PICTURES = 300                                       # of each kind in one file; what is left out is said
MAX_USERS = 8                                            # of one kind beside one table; the rest is one box with a count


@dataclass
class Box:
    key: str
    lines: list[str]                                     # its name; one per step, in order, when a chain is folded into one box
    sub: str
    look: str = "plain"                                  # plain, table, focus, used, risk, broken, none, unknown
    full: str = ""                                       # everything, for the tooltip
    status: str | None = None                            # a table's, one of STATUSES
    native: bool = False
    row: str | None = None                               # the page it opens
    kind: str = ""                                       # its node's, STEPS or GAP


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
    stay: set[str] = field(default_factory=set)          # boxes nothing leads to that still aren't a source
    order: list[str] = field(default_factory=list)       # the main column, top to bottom

    @property
    def fed(self) -> set[str]:
        return {b for _, b in self.lines}


@dataclass
class TableView:
    id: str
    row: Row
    traced_to: str
    detail: str
    query: str
    branches: list[list[tuple[str, str, str]]] = field(default_factory=list)      # (name, what it is, look), upstream first
    asked: list[tuple[str, list[tuple[str, str, str]]]] = field(default_factory=list)      # what built it? Where a branch stops comes first
    maybe: dict[str, str] = field(default_factory=dict)  # one of those names -> what could fill it: a note, never evidence
    picture: Picture | None = None
    good: int = 0                                        # branches that end well
    users: dict[str, int] = field(default_factory=dict)  # kind -> how many are known to use this table
    loose: list[str] = field(default_factory=list)       # what uses the model, with no word on which tables
    empty: dict[str, int] = field(default_factory=dict)  # kind -> reports and pages on the model that have no visuals yet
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
    built: list[Counted]                                 # tables built outside dbt, for each warehouse; none in one model's file
    scan: str                                            # which Service scan it was built from, or why there is none


@dataclass
class Measure:
    name: str
    metric: str = ""                                     # the catalog metric it is linked to
    signed: bool = False


@dataclass
class OnModel:
    name: str
    tables: set[str]                                     # what its pages use; every table when it has no visuals yet
    empty: bool


@dataclass
class Story:
    """One public model from its sources down to what uses it."""
    title: str
    summary: str
    boxes: dict[str, Box]
    lines: dict[tuple[str, str], str]
    at: dict[str, int]                                   # box -> its row, 0 at the top
    rows: list[str]                                      # each row's heading
    order: list[str]                                     # the tables, left to right
    measures: list[Measure]
    calculated: int
    feeds: set[str]                                      # the tables the measures use
    reports: list[OnModel]

    def lanes(self) -> list[list[str]]:
        """The boxes that lead to one table only, for each table."""
        into: dict[str, list[str]] = {}
        for a, b in self.lines:
            into.setdefault(b, []).append(a)
        behind = {}
        for t in self.order:
            behind[t], waiting = {t}, [t]
            while waiting:
                for a in into.get(waiting.pop(), ()):
                    if a not in behind[t]:
                        behind[t].add(a)
                        waiting.append(a)
        return [sorted(k for k in behind[t] if sum(k in other for other in behind.values()) == 1) for t in self.order]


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
    if kind.startswith("dbt ") or kind.startswith("warehouse "):
        relation = label.split(" in ", 1)[0]
        return relation.rsplit(".", 1)[-1] if kind in ("dbt model", "dbt seed", "dbt snapshot") else relation
    return label


def _gap(end: End, possible: Possible | None = None) -> tuple[str, str]:
    """A gap box's words. A possible builder is only ever a word here: never a box, never a line."""
    if end.state == TYPED:
        return "No source", end.reason
    if end.state == BROKEN_END and end.gap == "table" and possible is not None and possible.names:
        more = len(possible.names) - MAX_BUILDERS
        return "Origin unknown", (f"nothing recorded builds it. Possible builder: {', '.join(possible.names[:MAX_BUILDERS])}"
                                  + (f" and {more} more" if more > 0 else "") + " (code only)")
    if end.gap == "share":
        return "From a share", "another account fills it, and nobody declared it"
    if end.gap == "read":
        return "Couldn't be looked up", "the warehouse didn't give the answer"
    if end.state == BROKEN_END:
        return "Origin unknown", {"table": "nothing recorded builds it", "file": "nobody declared the file",
                                  "web": "nobody declared the address"}.get(end.gap, end.reason)
    return ("Not looked up", "no reader for that warehouse") if end.gap == "reader" else ("Couldn't be followed", end.reason)


# ---------------------------------------------------------------- pictures

class _Maker:
    def __init__(self, graph: Graph, rows: dict[str, Row], ids: dict[str, str], usage: dict[str, Usage] | None = None,
                 possible: dict[str, Possible] | None = None):
        self.g, self.rows, self.ids, self.possible = graph, rows, ids, possible or {}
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
        self.empty: set[str] = set()                     # report pages with no visuals yet
        for model, used in (usage or {}).items():
            names = {f"{u.where} / {u.name}" for u in used.built if u.kind == "report page" and u.note == NO_VISUALS}
            self.empty |= {s for r in self.out.get(model, ()) if graph.nodes[r].kind == "report" for s in self.up.get(r, ())
                           if graph.nodes[s].kind == "report page" and graph.nodes[s].label in names}

    def shown(self, key: str) -> bool:
        """Desktop's own date tables have no row and are never drawn."""
        return self.g.nodes[key].kind not in TABLES or key in self.rows

    def box(self, key: str, look: str = "") -> Box:
        n = self.g.nodes[key]
        row = self.rows.get(key)
        look = look or ("table" if n.kind in TABLES else "broken" if n.kind == "personal location" else "plain")
        sub = "masked: it holds a name, or is on a local drive" if n.kind == "personal location" else \
            n.label.rsplit(" / ", 1)[0] if n.kind in TABLES or n.kind == "report page" else n.kind
        if key in self.empty:
            sub += ", no visuals yet"
        return Box(key, [_name(n.kind, n.label)], sub, look, f"{n.label} ({n.kind})", row.lineage if row else None, n.native,
                   self.ids.get(key), n.kind)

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

    def gap(self, p: Picture, key: str, end: End, gap_key: str) -> None:
        name, sub = _gap(end, self.possible.get(key))
        p.boxes[gap_key] = Box(gap_key, [name], sub, GAPS[end.state], end.reason, kind=GAP)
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
        p.order = [r.key for r in sorted(rows, key=lambda r: (MAP_ORDER.index(r.lineage), r.table.lower(), r.key))]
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
        self.no_visuals(p, row.key)
        return p

    def empty_on(self, table: str) -> dict[str, list[str]]:
        """Reports on this table's model with pages that have no visuals yet: they use the model, and no table so far."""
        found = {r: [s for s in self.up.get(r, ()) if s in self.empty] for m in self.out.get(table, ())
                 if self.g.nodes[m].kind == MODEL for r in self.out.get(m, ()) if self.g.nodes[r].kind == "report"}
        return {r: pages for r, pages in found.items() if pages}

    def no_visuals(self, p: Picture, table: str) -> None:
        for report, pages in self.empty_on(table).items():
            page = pages[0]
            box = self.box(page, "used")
            if len(pages) > 1:
                page = f"more:empty:{report}"
                box = Box(page, [plural(len(pages), "page")], box.sub, "used", ", ".join(self.g.nodes[s].label for s in pages),
                          kind="report page")
            p.boxes[page] = box
            self.add(p, report, "used")
            p.down |= {page, report}
            p.lines[(table, page)] = p.lines[(page, report)] = SOLID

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
                p.boxes[more] = Box(more, [f"{len(rest)} more"], kind, "used", ", ".join(self.g.nodes[k].label for k in rest),
                                    kind=kind)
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
                        kind in SOURCES or kind in FOLDED or kind.startswith("dbt ") or kind in (QUERY, MODEL)):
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
        pages = [s for s in self.up.get(key, ()) if self.g.nodes[s].kind == "report page"]
        known = [s for s in pages if self.up.get(s)]
        self.add(p, key, "focus")
        for s in pages:
            self.add(p, s)
            self.line(p, s, key)
        if known:
            self.upstream(p, known)
        else:
            self.upstream(p, [key])
            for m in [s for s in self.up.get(key, ()) if self.g.nodes[s].kind == MODEL] if pages else []:
                p.lines.pop((m, key), None)              # through its pages
                p.lines.update({(m, s): SOLID for s in pages})
        for k in sorted(k for k in p.boxes if k in self.rows):
            self.own_gaps(p, self.rows[k])
        for k in sorted(k for k in p.boxes if p.boxes[k].kind in DOWNSTREAM and k not in p.fed):
            if k in self.empty:
                p.stay.add(k)
                continue
            why = {MODEL: "its tables couldn't be read", "measure": "its formula names no table, or couldn't be read",
                   "calculated column": "its formula names no table, or couldn't be read"}.get(
                       p.boxes[k].kind, "which tables it uses isn't known")
            p.boxes[f"gap:use:{k}"] = Box(f"gap:use:{k}", ["No table found"], why, "unknown", why, kind=GAP)
            p.lines[(f"gap:use:{k}", k)] = DASHED
        return p


def fold(p: Picture) -> Picture:
    """Chains that never branch, drawn as one box that names every step in order. The coverage list shows each step alone."""
    into: dict[str, list[str]] = {}
    out: dict[str, list[str]] = {}
    for a, b in p.lines:
        into.setdefault(b, []).append(a)
        out.setdefault(a, []).append(b)

    def joins(a: str, b: str) -> bool:
        return (len(out.get(a, ())) == 1 and len(into.get(b, ())) == 1 and p.lines[(a, b)] == SOLID
                and all(x in p.boxes and p.boxes[x].sub in FOLDED and p.boxes[x].look == "plain" for x in (a, b)))
    starts = [k for k in p.boxes if not (len(into.get(k, ())) == 1 and joins(into[k][0], k))]
    new = Picture(p.title, {}, {}, p.zero, p.down, p.heads, p.used_by, p.aside, p.stay, p.order)
    last: dict[str, str] = {}                            # the end of a chain -> its box
    for k in starts:
        chain = [k]
        while len(out.get(chain[-1], ())) == 1 and joins(chain[-1], out[chain[-1]][0]):
            chain.append(out[chain[-1]][0])
        boxes = [p.boxes[c] for c in chain]
        subs = [b.sub for b in boxes]
        words = [f"{subs.count(s)} {s}s" if subs.count(s) > 1 else s for s in dict.fromkeys(subs)]
        new.boxes[k] = boxes[0] if len(boxes) == 1 else Box(k, [b.lines[0] for b in boxes], ", ".join(words), "plain",
                                                            " -> ".join(b.full for b in boxes), kind=STEPS)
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
                     [[(b.lines[0], b.sub or "Power BI table", b.look) for b in w] for w in ways], picture=fold(p), good=len(ways) - len(bad))
    stops = [w[1] if len(w) > 1 else w[0] for w in bad]
    found = [b for w in ways if w not in bad for b in [next((b for b in w if b.key in looked), None)] if b is not None]
    for at in {b.key: b for b in stops + found if b.key in looked}.values():
        name = at.lines[0] if at.lines[0] not in [n for n, _ in view.asked] else maker.g.nodes[at.key].label
        view.asked.append((name, looked[at.key]))
        if at.key in maker.possible:
            view.maybe[name] = maker.possible[at.key].line
    exact = maker.known_users(row.key)
    for k in sorted(exact, key=lambda k: (maker.g.nodes[k].kind, k)):
        kind = maker.g.nodes[k].kind
        if kind == QUERY:                                # only a step on the way to the other model's table
            continue
        kind = "table" if kind in TABLES else kind
        view.users[kind] = view.users.get(kind, 0) + 1
    for report, pages in maker.empty_on(row.key).items():
        view.empty["report page"] = view.empty.get("report page", 0) + len(pages)
        if report not in exact:
            view.empty["report"] = view.empty.get("report", 0) + 1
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
    maker = _Maker(graph, {r.key: r for r, _ in every if r.key}, ids, report.usage, report.built.builder.possible if looked else None)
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

    def written(key: str) -> bool:
        """A warehouse table filled from other tables is a step on the way, not a source."""
        return graph.nodes[key].kind == "warehouse table" and any(
            graph.nodes[s].kind.startswith(("warehouse ", "dbt ")) for s in graph.upstream(key))

    def pictures(kinds: tuple[str, ...], draw, what: str) -> list[tuple[str, Picture]]:
        keys = sorted((k for k, n in graph.nodes.items() if n.kind in kinds and not written(k)), key=lambda k: (graph.nodes[k].label.lower(), k))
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
    return View(models, sources, consumers, left_out, list(report.notes), report.checked_at,
                [] if only or report.built is None else count(report.built, report.scanned), scan)


# ---------------------------------------------------------------- the picture that may be committed

SOURCE, LOADED, RAW, STAGING, BETWEEN, MART, EXPORT, TABLE = range(8)


def _stages(p: Picture) -> dict[str, int]:
    """Which step of the way each box is, from its kind and what reads it. Never from its name."""
    out: dict[str, list[str]] = {}
    into: dict[str, list[str]] = {}
    for a, b in p.lines:
        out.setdefault(a, []).append(b)
        into.setdefault(b, []).append(a)

    def kind(k: str) -> str:
        return p.boxes[k].kind
    stage = {}
    for k in p.boxes:
        if kind(k) == "dbt model":
            read_by_dbt = all(kind(t) in ("dbt model", "dbt snapshot") for t in out.get(k, ("",)) if t) and out.get(k)
            reads_dbt = any(kind(s) in ("dbt model", "dbt snapshot") for s in into.get(k, ()))
            stage[k] = MART if not read_by_dbt else BETWEEN if reads_dbt else STAGING
        else:
            stage[k] = TABLE if k in p.zero else {"loaded file": LOADED, "stage": LOADED, "dbt source": RAW, "warehouse table": RAW, "dbt snapshot": BETWEEN,
                                                  "dbt seed": BETWEEN, **dict.fromkeys(WAREHOUSE_BUILT, BETWEEN), "exported file": EXPORT, QUERY: EXPORT, MODEL: EXPORT, PBI_TABLE: EXPORT,
                                                  }.get(kind(k), SOURCE)
    for k in p.boxes:                                    # a seed joins just above what reads it
        if kind(k) == "dbt seed" and any(stage[t] <= BETWEEN for t in out.get(k, ())):
            stage[k] = RAW
    return stage


def _rows(p: Picture) -> tuple[dict[str, int], list[str]]:
    """(the row of every box, each row's heading). Every line runs down, except one that closes a loop."""
    place = {k: (s, 0) for k, s in _stages(p).items()}
    left = {k: 0 for k in p.boxes}
    for _, b in p.lines:
        left[b] += 1
    ready = sorted(k for k, n in left.items() if not n)
    for here in ready:
        for a, b in sorted(p.lines):
            if a == here:
                if place[b] <= place[a]:
                    place[b] = (place[a][0], place[a][1] + 1)
                left[b] -= 1
                if not left[b]:
                    ready.append(b)
    levels = sorted(set(place.values()))
    names = []
    for level in levels:
        boxes = [p.boxes[k] for k in p.boxes if place[k] == level]
        kinds = {b.kind for b in boxes}
        names.append({SOURCE: "Original source", LOADED: "Loaded file", RAW: "Raw table", STAGING: "Staging",
                      BETWEEN: "Seed" if kinds == {"dbt seed"} else "Intermediate and seeds" if "dbt seed" in kinds else "Intermediate",
                      MART: "Mart", EXPORT: "Parquet export" if all(b.lines[0].lower().endswith(".parquet") for b in boxes) else "Read through",
                      TABLE: "Power BI table"}[level[0]])
    return {k: levels.index(v) for k, v in place.items()}, names


def committed(report: LineageReport, model_key: str, signed: set[str] = frozenset()) -> Story | None:
    """One model from its sources to its measures, their catalog metrics and its reports on disk. Nothing comes from a scan, a catalog
    read or the settings' list of consumers: a metric's ID is the one written in the model file. signed: the measures whose link a
    person signed. Whether the model is public is the caller's to check first."""
    rows = [r for r in report.rows if r.model_key == model_key]
    if not rows or any(r.key is None for r in rows):
        return None
    maker = _Maker(report.built.graph, {r.key: r for r in report.rows if r.key}, {}, report.usage)
    g, name, model = maker.g, rows[0].model, f"pbi:{model_key}"
    p = maker.model(name, rows)
    at, headings = _rows(p)
    mine = [k for k, n in g.nodes.items() if k.startswith(model + ":")]
    measures = []
    for k in (k for k in mine if g.nodes[k].kind == "measure"):
        linked = [g.nodes[t].label for t in maker.out.get(k, ()) if g.nodes[t].kind == "catalog metric"]
        measures.append(Measure(g.nodes[k].label, linked[0] if linked else "", bool(linked) and k in signed))
    measures.sort(key=lambda m: (not m.metric, m.metric, m.name.lower()))
    used = {k for k in mine if g.nodes[k].kind in ("measure", "calculated column")}
    reports = []
    for r in sorted(r for r in maker.out.get(model, ()) if r.startswith("pbir:")):
        pages = [s for s in maker.up.get(r, ()) if g.nodes[s].kind == "report page"]
        empty = bool(pages) and set(pages) <= maker.empty
        reports.append(OnModel(g.nodes[r].label, set(p.zero) if empty else {t for s in pages for t in maker.up.get(s, ()) if t in p.zero}, empty))
    origins = sorted({b.lines[0] for k, b in p.boxes.items() if k not in p.fed and b.kind not in (GAP, "dbt seed", PBI_TABLE)})
    metrics = len({m.metric for m in measures if m.metric})
    traced = sum(r.lineage == TRACED for r in rows)
    return Story(f"{name}: from {_listed(origins) or 'its sources'} to Power BI" + (" and its catalog metrics" if metrics else ""),
                 " \u00b7 ".join([f"{traced} of {plural(len(rows), 'table')} traced", plural(len(measures), "measure")]
                                 + ([plural(metrics, "catalog metric")] if metrics else [])),
                 p.boxes, p.lines, at, headings, p.order, measures, sum(g.nodes[k].kind == "calculated column" for k in used),
                 {t for k in used for t in maker.up.get(k, ()) if t in p.zero}, reports)
