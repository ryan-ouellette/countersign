"""Which warehouse tables are built by something we can see, and which ones nobody can explain (lineage step L2, commit 3; R-101).

    count(built, scanned)    one Counted for each warehouse in settings, in their order

Every table and view the warehouse lists is counted once, by the first of these that fits:

    From a share       its database comes from another account. First, because nothing in it can be this organization's own work, and
                       what fills it can't be seen
    Built by dbt       a dbt model, seed or snapshot
    Other SQL          a view, a dynamic table, or a table the warehouse's history shows was written from something
    Files              a load record, or a load from a stage
    Nothing recorded   we looked, and nothing says what fills it. How many are declared, and how many have a possible builder, is said beside it
    Not checked        an answer it needs is missing. Never part of "nothing recorded"

A warehouse with no reader, or whose read can't be used, has no list of its own: only the tables dbt and the load records name are
counted, and that is said.

Counted.lines() is what a person reads on their own computer. With names=False it holds numbers, dates and fixed words only: no name of a
warehouse, database, table or procedure, and no reason's own text, so it can be passed on (scan_warehouse.py --counts).

Reads nothing itself: it works on what lineage_readers built. No network, nothing from the AI side, nothing to the ledger.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from .lineage_graph import Graph
from .lineage_readers import Built, Warehouse, _Builder
from .lineage_service import Scanned
from .warehouse import (BUILT_FROM, COUNTED, EXTERNAL, PARTS, PRESENT, READER_NAMES, SHARE, TABLE, Name)
from .warehouse_sql import BUILDERS, DATABASES, DEPENDENCIES, LOADS, OBJECTS, SYNONYMS, WRITES

FROM_SHARE, BY_DBT, OTHER_SQL, FILES, NOTHING, UNCHECKED = "share", "dbt", "sql", "files", "nothing", "not checked"
KINDS = (BY_DBT, OTHER_SQL, FILES, FROM_SHARE, NOTHING, UNCHECKED)
MAX_NAMED = 10                                       # tables with nothing recorded named for one warehouse; the rest is a count
PART_WORDS = {OBJECTS: "list of objects", DATABASES: "kinds of database", DEPENDENCIES: "what views read", SYNONYMS: "synonyms",
              WRITES: "history of writes", LOADS: "history of loads", BUILDERS: "possible builders"}


@dataclass(frozen=True)
class Unexplained:
    """One table that nothing recorded fills."""
    label: str                                       # safe to show
    why: str = ""
    declared: bool = False
    possible: bool = False
    used: bool = False                               # a Power BI table reaches it


@dataclass
class Counted:
    number: int                                      # its place in settings, for when it can't be named
    label: str
    reader: str                                      # a key of READER_NAMES, or none
    when: str = ""                                   # where the answers came from, and how recent they are
    caution: str = ""                                # what Countersign can't vouch for, when an admin exported them
    known_only: bool = False                         # no list from the warehouse: only what dbt and the load records name
    problem: str | None = None                       # why its read can't be used
    kinds: Counter = field(default_factory=Counter)
    unexplained: list[Unexplained] = field(default_factory=list)
    has_dbt: bool = False
    dbt_problem: str | None = None
    load_problem: str | None = None
    procedures: str = ""                             # SQL Server: how many procedures were read
    unlisted: tuple[int, int] = (0, 0)               # (databases whose list isn't there in full, databases asked for)
    parts: Counter = field(default_factory=Counter)  # part -> databases it wasn't read in full for
    used_is_least: bool = False                      # a model or the scan couldn't be read, so more could use them

    @property
    def total(self) -> int:
        return sum(self.kinds.values())

    @property
    def used(self) -> int:
        return sum(u.used for u in self.unexplained)

    def title(self, names: bool = True) -> str:
        what = READER_NAMES.get(self.reader, "no reader") + (f", {self.when}" if self.when else "")
        many = f"{self.total} table{'' if self.total == 1 else 's'} and view{'' if self.total == 1 else 's'}"
        return (f"{self.label if names else f'Warehouse {self.number}'} ({what}): " + (f"{many} known from dbt and load records only" if self.known_only else many))

    def dbt_line(self, names: bool = True) -> str:
        if self.dbt_problem:
            return "Built by dbt: not checked" + (f" ({self.dbt_problem})" if names else ": no usable dbt manifest")
        return f"Built by dbt {self.kinds[BY_DBT]}" + ("" if self.has_dbt else " (no dbt manifest in settings)")

    def outside_line(self) -> str:
        if self.known_only:
            return f"Built outside dbt: files {self.kinds[FILES]}. Other recorded SQL and shares: not checked"
        return (f"Built outside dbt: other recorded SQL {self.kinds[OTHER_SQL]}, files {self.kinds[FILES]}"
                + (f", shares {self.kinds[FROM_SHARE]}" if self.reader == "snowflake" else ""))

    def nothing_line(self, names: bool = True) -> str:
        if self.known_only:
            return "Nothing recorded: not checked"
        n = self.kinds[NOTHING]
        also = [f"{count} {words}" for count, words in ((sum(u.declared for u in self.unexplained), "declared"),
                (sum(u.possible for u in self.unexplained), "with a possible builder")) if count]
        line = f"Nothing recorded {n}" + (f" ({', '.join(also)})" if also else "")
        if names and n:
            line += ": " + ", ".join(u.label + (f" ({u.why})" if u.why else "") for u in self.unexplained[:MAX_NAMED])
            line += f" and {n - MAX_NAMED} more" if n > MAX_NAMED else ""
        return line + (f". Used by Power BI: {'at least ' if self.used_is_least else ''}{self.used}" if n else "")

    def unchecked_line(self) -> str:
        n = self.kinds[UNCHECKED]
        if self.known_only:                          # there may be any number of tables that nothing here names
            return f"Not checked: {f'{n} of these, and ' if n else ''}whatever else is in it"
        return f"Not checked {n}"

    def short(self) -> str:
        """The counts in one line, with no table's name."""
        return ". ".join((self.dbt_line(False), self.outside_line(), self.nothing_line(False), *((f"Possible builders: {self.procedures}",) if
                          self.procedures else ()), self.unchecked_line(), *self.gaps(False)))

    def gaps(self, names: bool = True) -> list[str]:
        """What couldn't be asked, so that a small count is never taken for the whole."""
        out = []
        if self.problem:
            out.append("The warehouse's own answers can't be used" + (f": {self.problem}" if names else ""))
        if self.load_problem:
            out.append("Load records: not checked" + (f" ({self.load_problem})" if names else ""))
        missing, asked = self.unlisted
        if missing:
            out.append(f"The list of objects wasn't read in full for {missing} of {asked} database{'' if asked == 1 else 's'}, so there may "
                       "be more tables")
        if self.parts:
            out.append("Not read in full: " + ", ".join(f"{PART_WORDS[p]} ({self.parts[p]} database{'' if self.parts[p] == 1 else 's'})"
                                                        for p in PART_WORDS if self.parts[p]))
        return out

    def lines(self, names: bool = True) -> list[str]:
        return [self.title(names), f"  {self.dbt_line(names)}. {self.outside_line()}", f"  {self.nothing_line(names)}",
                *([f"  Possible builders: {self.procedures}"] if self.procedures else []), f"  {self.unchecked_line()}",
                *(f"  {line}" for line in self.gaps(names)), *([f"  {self.caution}"] if self.caution else [])]


# ---------------------------------------------------------------- counting

def _reached(built: Built, scanned: Scanned | None) -> set[str]:
    """Every node behind a Power BI table, of a model file or a scanned model."""
    graph: Graph = built.graph
    waiting = [*built.keys.values(), *(t.key for m in (scanned.models if scanned else ()) for t in m.tables)]
    seen = {k for k in waiting if k in graph.nodes}
    waiting = list(seen)
    while waiting:
        for up in graph.upstream(waiting.pop()):
            if up not in seen:
                seen.add(up)
                waiting.append(up)
    return seen


def _builds(wh: Warehouse, ids: list[str]) -> bool:
    return any(wh.nodes[uid].get("resource_type") != "source" for uid in ids)


def _one(b: _Builder, wh: Warehouse, at: Name) -> tuple[str, str]:
    """(which line one listed table or view belongs to, what else to say when nothing is recorded)."""
    read, ids = wh.read, b.dbt_ids(wh, at)
    kind = read.find(at.database, at.schema, at.name).kind
    if kind is None:                                 # the list it is on wasn't read in full
        return UNCHECKED, ""
    if read.origin(at.database) == SHARE:
        return FROM_SHARE, ""
    if wh.dbt_problem or (ids and len(read.spellings(at.database, at.schema, at.name)) > 1):       # whether dbt builds it isn't known
        return UNCHECKED, ""
    if _builds(wh, ids):
        return BY_DBT, ""
    recorded = at.database.lower() == wh.databases[0].lower() and (at.schema.lower(), at.name.lower()) in wh.loads
    if kind in BUILT_FROM:
        return OTHER_SQL, ""
    lines, problems = read.filled_by(at) if read.reader == "snowflake" and kind == TABLE else ([], [])
    if any(w.source is not None and not read.itself(w.source, at) for w in lines):
        return OTHER_SQL, ""
    if recorded or any(w.stage is not None for w in lines):
        return FILES, ""
    if problems or wh.load_problem or kind == EXTERNAL:                  # what an external table returns isn't recorded
        return UNCHECKED, ""
    if read.reader != "snowflake":
        return NOTHING, ""
    if read.unexplained(at, bool(lines)):
        return UNCHECKED, ""
    return NOTHING, "written, and nothing says from where" if lines else "nothing wrote or loaded it"


def _listed(b: _Builder, wh: Warehouse, out: Counted, reached: set[str]) -> None:
    read = wh.read
    for at in sorted(n for n, kind in read.objects.items() if kind in COUNTED and read.covers(n.database)):
        line, why = _one(b, wh, at)
        out.kinds[line] += 1
        if line == NOTHING:
            declared = b.declared_for(b.ref_in(wh, at.database), warehouse=wh.name, database=at.database, schema=at.schema, table=at.name)
            key = b.node_key(wh, at)
            by_address = any(b.graph.nodes[up].kind == "declared source" for up in b.graph.upstream(key)) if key in b.graph.nodes else False
            out.unexplained.append(Unexplained(b.shown_name(wh, at.database, at.schema, at.name), why, declared is not None or by_address,
                                               bool(read.possible_builders(at)), key in reached))
    out.unexplained.sort(key=lambda u: (not u.used, u.label.lower(), u.label))       # what Power BI uses first: where to start
    out.when, out.caution = read.mark() + (f", {read.window_line()}" if read.reader == "snowflake" else ""), read.caution()
    out.procedures = read.procedures_line() if read.reader == "sqlserver" else ""
    out.unlisted = (sum(read.part(d, OBJECTS).state != PRESENT for d in read.databases), len(read.databases))
    out.parts = Counter(p for d in read.databases for p in PARTS[read.reader] if read.part(d, p).state != PRESENT)


def _known(wh: Warehouse, out: Counted) -> None:
    """Without the warehouse's own list: what dbt and the load records name, each once."""
    out.known_only = True
    for at in sorted(set(wh.relations) | set(wh.loads)):
        out.kinds[BY_DBT if _builds(wh, wh.relations.get(at, [])) else FILES if at in wh.loads else UNCHECKED] += 1


def count(built: Built, scanned: Scanned | None = None) -> list[Counted]:
    b = built.builder
    if b is None:                                    # lineage is switched off
        return []
    reached = _reached(built, scanned)
    least = bool(built.problems or built.problem) or scanned is None or bool(scanned.problem) or any(m.problem for m in scanned.models)
    out = []
    for i, wh in enumerate(b.warehouses, 1):
        one = Counted(i, wh.label, wh.reader, problem=wh.read_problem, has_dbt=wh.has_dbt, dbt_problem=wh.dbt_problem,
                      load_problem=wh.load_problem, used_is_least=least)
        if wh.read is not None:
            _listed(b, wh, one, reached)
        else:
            _known(wh, one)
        out.append(one)
    return out
