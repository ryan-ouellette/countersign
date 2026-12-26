"""What a warehouse says about its own tables (lineage step L2, R-051), in one common form whatever the platform.

    WarehouseRead      one read of one warehouse: what exists, what each view reads, what wrote or loaded each table (Snowflake),
                       and which procedures could change one (SQL Server)
    find(...)          what an object is: known, not listed, or not known with why
    reads_of(...)      the objects a view, function or synonym is built from, each with its problem when it can't be followed
    filled_by(name)    Snowflake: every write and load of a table in the history that was read, or why that isn't known
    possible_builders(...)   procedures whose code changes a table. A note for a person, never evidence that one ran
    procedures_line()  "read 340 of 340 procedures", so that a partial read is visible at a glance
    how, mark()        where the answers came from: made up, or exported by the warehouse's own admin. Shown wherever they are used
    recorded(project, entry)   made-up answers in a folder named in settings, read as a warehouse's own would be

Every answer can be "not known". A part that is missing, refused or cut off by the row limit makes everything that depends on it
not known: a partial answer never traces a table, and never breaks one. "Not listed" isn't "doesn't exist": a warehouse hides
what the account has no permission on.

Names, kinds and counts only (R-100): never a query's text, a view's or procedure's code, an error message or a row. No network and
nothing from the AI side.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from .warehouse_sql import BUILDERS, DATABASES, DEPENDENCIES, LOADS, OBJECTS, SYNONYMS, WRITES

PRESENT, PARTIAL, MISSING = "present", "partial", "missing"
TABLE, VIEW, FUNCTION, PROCEDURE, SYNONYM = "table", "view", "function", "procedure", "synonym"
DYNAMIC, EXTERNAL, OTHER = "dynamic table", "external table", "object of a kind Countersign doesn't know"
BUILT_FROM = (VIEW, FUNCTION, SYNONYM, DYNAMIC)      # kinds whose sources the warehouse records
COUNTED = (TABLE, VIEW, DYNAMIC, EXTERNAL)                              # what "how many tables" means
READER_NAMES = {"sqlserver": "SQL Server", "snowflake": "Snowflake"}
PARTS = {"sqlserver": (OBJECTS, DEPENDENCIES, SYNONYMS, BUILDERS), "snowflake": (OBJECTS, DATABASES, DEPENDENCIES, WRITES, LOADS)}
SHARE, OWN, PERSONAL_DATABASE = "share", "own", "personal"       # where a Snowflake database comes from
HISTORY_LAG = dt.timedelta(hours=3)                  # how late Snowflake's history can be
LOAD_LAG = dt.timedelta(days=2)                      # and a load of a small table
READ_AGAIN = "run python scripts/scan_warehouse.py --read"
EXPORT_AGAIN = "ask its admin for an export (python scripts/scan_warehouse.py --export-sql prints what to run), then run it with --import"
MADE_UP, EXPORTED = "made up", "exported"             # how a read was made. A live one comes later


@dataclass(frozen=True, order=True)
class Name:
    """One object. Names keep the spelling the warehouse gave."""
    database: str
    schema: str
    name: str

    @property
    def low(self) -> tuple[str, str, str]:
        return self.database.lower(), self.schema.lower(), self.name.lower()


@dataclass(frozen=True)
class Source:
    """One thing a view, function or synonym reads. problem: why it can't be followed, safe to show."""
    database: str | None
    schema: str | None
    name: str
    server: str | None = None                        # a linked server's name
    problem: str | None = None
    personal: bool = False                           # in a person's own database: its name is never kept


@dataclass(frozen=True)
class Found:
    kind: str | None = None                          # one of the kinds above; None when it isn't known
    name: Name | None = None
    why: str | None = None                           # why it isn't known, safe to show


@dataclass(frozen=True)
class Part:
    state: str
    why: str | None = None


@dataclass(frozen=True)
class Stage:
    """Where files were loaded from. A user's own stage, or one with a person inside it, has no name here at all."""
    label: str = ""                                  # schema.stage, or an outside address's scheme and host
    key: str = ""                                    # tells two apart: for an outside address, with a hash of its path
    personal: bool = False
    of_table: bool = False                           # a table's own stage: nothing says who puts files there


@dataclass(frozen=True)
class Write:
    """One line of the history: something wrote or loaded a table, this often, last at this time. No source and no stage: a query
    that read nothing it could name."""
    part: str                                        # WRITES or LOADS
    times: int
    last: str
    source: Source | None = None
    stage: Stage | None = None


def moment(text: Any) -> dt.datetime | None:
    """A time in an answer; None when it isn't one. Without a zone it is UTC."""
    try:
        at = dt.datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=dt.timezone.utc)).astimezone(dt.timezone.utc)


@dataclass
class WarehouseRead:
    reader: str
    databases: list[str]                             # as settings list them; the first is the main one
    read_at: str                                     # when its answers were true: of an export, its oldest file
    parts: dict[str, dict[str, Part]] = field(default_factory=dict)          # database -> part -> Part
    objects: dict[Name, str] = field(default_factory=dict)
    reads: dict[Name, list[Source]] = field(default_factory=dict)
    builders: dict[Name, list[Name]] = field(default_factory=dict)           # table -> procedures whose code changes it
    procedures: dict[str, tuple[int, int]] = field(default_factory=dict)     # database -> (listed, read in full)
    origins: dict[str, str] = field(default_factory=dict)                    # Snowflake: database, lowercased -> SHARE, OWN...
    filled: dict[Name, list[Write]] = field(default_factory=dict)            # Snowflake: table -> what wrote or loaded it
    dates: dict[Name, tuple[str, str]] = field(default_factory=dict)         # Snowflake: table -> (created, last altered)
    unplaced: int = 0                                                        # writes whose table couldn't be told
    history_days: int | None = None                                          # Snowflake: how far back the history goes
    how: str = MADE_UP
    newest: str = ""                                                         # of an export: its newest file
    _by_low: dict[tuple[str, str, str], list[Name]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self.index()

    def index(self) -> None:
        self._by_low.clear()
        for name in sorted(self.objects):
            self._by_low.setdefault(name.low, []).append(name)

    # ---- the questions
    def covers(self, database: str | None) -> bool:
        return database is not None and database.lower() in (d.lower() for d in self.databases)

    def part(self, database: str, part: str) -> Part:
        for name, parts in self.parts.items():
            if name.lower() == database.lower():
                return parts.get(part, Part(MISSING, "not asked for"))
        return Part(MISSING, "the answers don't hold that database")

    def _unusable(self, database: str, part: str, what: str) -> str | None:
        p = self.part(database, part)
        return None if p.state == PRESENT else f"{what} {'only partly read' if p.state == PARTIAL else 'not read'}: {p.why}"

    def spellings(self, database: str, schema: str, name: str) -> list[Name]:
        """The objects of that name, whatever the case."""
        return self._by_low.get((database.lower(), schema.lower(), name.lower()), [])

    def find(self, database: str, schema: str, name: str) -> Found:
        if not self.covers(database):
            return Found(why="its database isn't one this reader reads")
        problem = self._unusable(database, OBJECTS, "the list of objects was")
        if problem:
            return Found(why=problem)
        found = self.spellings(database, schema, name)
        exact = [n for n in found if (n.schema, n.name) == (schema, name)]
        if len(exact or found) == 1:
            one = (exact or found)[0]
            return Found(self.objects[one], one)
        return Found(why=f"{len(found)} objects have that name with different capital letters" if found else
                     "the warehouse doesn't list it: the account can't see it, or it isn't there")

    def reads_of(self, found: Found) -> tuple[list[Source], str | None, bool]:
        """(what a view, function or synonym reads, why that isn't known, whether the warehouse's answer was complete). Its reads of
        itself are left out."""
        assert found.name is not None and found.kind in BUILT_FROM
        part, what = (SYNONYMS, "synonyms were") if found.kind == SYNONYM else (DEPENDENCIES, "what views read was")
        problem = self._unusable(found.name.database, part, what)
        if problem:
            return [], problem, False
        listed = self.reads.get(found.name, [])
        if not listed:
            return [], f"the warehouse records nothing this {found.kind} reads", True
        return [s for s in listed if not self.itself(s, found.name)], None, True

    def itself(self, source: Source, name: Name) -> bool:
        """Whether a source is the object itself, as in a table that is added to. Snowflake keeps names that differ only in case apart."""
        at = Name(source.database or "", source.schema or "", source.name)
        return not (source.problem or source.server or source.personal) and (at == name if self.reader == "snowflake" else at.low == name.low)

    # ---- a Snowflake table's history
    def origin(self, database: str) -> str | None:
        """SHARE, OWN or PERSONAL_DATABASE; None when that isn't known."""
        return self.origins.get(database.lower()) if self.part(database, DATABASES).state == PRESENT else None

    @property
    def window(self) -> tuple[dt.datetime, dt.datetime] | None:
        """The history this read can speak for. Of files exported at different times, only what every one of them covers."""
        at, newest = moment(self.read_at), moment(self.newest or self.read_at)
        return None if at is None or newest is None or self.history_days is None else (
            newest - dt.timedelta(days=self.history_days), at - HISTORY_LAG)

    def mark(self) -> str:
        """Where the answers came from, and when they were true."""
        at = moment(self.read_at)
        when = f"{at:%Y-%m-%d %H:%M} UTC" if at else "a time that isn't known"
        return f"exported by an admin on {when}" if self.how == EXPORTED else f"made up, as of {when}"

    def caution(self) -> str:
        return ("The files passed Countersign's checks. Countersign didn't run the SQL itself, and can't tell whether a file was "
                "edited") if self.how == EXPORTED else ""

    def window_line(self) -> str:
        w = self.window
        return "how far the history goes isn't known" if w is None else f"history from {w[0]:%Y-%m-%d} to {w[1]:%Y-%m-%d %H:%M} UTC"

    def filled_by(self, name: Name) -> tuple[list[Write], list[str]]:
        """(what wrote or loaded a table, why the rest isn't known). A part that wasn't read in full gives nothing at all."""
        problems = [p for p in (self._unusable(name.database, WRITES, "the history of writes was"),
                                self._unusable(name.database, LOADS, "the history of loads was")) if p]
        there = [p for p in (WRITES, LOADS) if self.part(name.database, p).state == PRESENT]
        return [w for w in self.filled.get(name, []) if w.part in there], problems

    def unexplained(self, name: Name, written: bool) -> str | None:
        """Why a table with no source in the history can't be called broken; None when it can. written: something did write it,
        and named no source."""
        w, (created, altered) = self.window, map(moment, self.dates.get(name, ("", "")))
        if self.origin(name.database) != OWN:
            return self._unusable(name.database, DATABASES, "which databases are shares was") or \
                "the warehouse doesn't say what kind of database it is in"
        if self.unplaced:
            return f"{self.unplaced} line{'' if self.unplaced == 1 else 's'} of the history name{'s' if self.unplaced == 1 else ''} no " \
                   "table Countersign can read, and one could be this table's"
        if w is None or created is None or altered is None:
            return "the warehouse doesn't say when it was made or changed"
        if (created if written else altered) > w[1] + HISTORY_LAG - LOAD_LAG:
            return "it changed in the 2 days before the read, and a load can take that long to show"
        if not written and altered < w[0]:
            return f"it was last changed before the history Countersign read ({self.window_line()})"
        if not written and created < w[0]:
            return f"it was made before the history Countersign read, which shows nothing that filled it ({self.window_line()})"
        return None

    # ---- possible builders
    def possible_builders(self, name: Name) -> list[Name]:
        return self.builders.get(name, [])

    # ---- the numbers
    @property
    def procedures_read(self) -> tuple[int, int]:
        """(read in full, listed), over every database."""
        return sum(r for _, r in self.procedures.values()), sum(n for n, _ in self.procedures.values())

    def procedures_line(self) -> str:
        unknown = [d for d in self.databases if self.part(d, OBJECTS).state != PRESENT]
        if unknown:
            return "how many procedures there are isn't known: the list of objects wasn't read in full"
        done, listed = self.procedures_read
        if listed and self.how == EXPORTED:
            return f"not checked: an export doesn't include procedures, and it has {listed}"
        return "it has no procedures" if not listed else f"read {done} of {listed} procedure{'' if listed == 1 else 's'}"

    def problems(self) -> list[str]:
        """One line for each part that isn't there in full."""
        words = {OBJECTS: "the list of objects", DEPENDENCIES: "what views read", SYNONYMS: "synonyms", BUILDERS: "possible builders",
                 DATABASES: "which databases are shares", WRITES: "the history of writes", LOADS: "the history of loads"}
        out = []
        for d in self.databases:
            for part in PARTS[self.reader]:
                what = words[part]
                p = self.part(d, part)
                if p.state != PRESENT and part == BUILDERS:
                    out.append(f"{what}: {p.why}")
                elif p.state != PRESENT:
                    out.append(f"{what}: {'only partly read' if p.state == PARTIAL else 'not read'}: {p.why}")
        return sorted(set(out))

    @property
    def complete(self) -> bool:
        return all(self.part(d, p).state == PRESENT for d in self.databases for p in PARTS[self.reader])

    def counts(self) -> dict[str, int]:
        kinds = list(self.objects.values())
        done, listed = self.procedures_read
        if self.reader == "snowflake":
            lines = [w for found in self.filled.values() for w in found]
            return {**{k.replace(" ", "_") + "s": kinds.count(k) for k in (TABLE, VIEW, DYNAMIC, EXTERNAL)}, "others": kinds.count(OTHER),
                    "views_with_reads": len([n for n in self.reads if self.objects.get(n) in (VIEW, DYNAMIC)]),
                    "tables_written": len([n for n, found in self.filled.items() if any(w.part == WRITES for w in found)]),
                    "tables_loaded": len([n for n, found in self.filled.items() if any(w.stage for w in found)]),
                    "stages": len({w.stage for w in lines if w.stage}), "shares": list(self.origins.values()).count(SHARE)}
        return {**{k + "s": kinds.count(k) for k in (TABLE, VIEW, FUNCTION, SYNONYM)}, "procedures": listed, "procedures_read": done,
                "views_and_functions_with_reads": len([n for n in self.reads if self.objects.get(n) in (VIEW, FUNCTION)]),
                "tables_a_procedure_changes": len(self.builders)}

    # ---- the saved form
    def as_dict(self) -> dict[str, Any]:
        def triple(n: Name) -> list[str]:
            return [n.database, n.schema, n.name]
        def given(x: Any) -> dict[str, Any]:
            return {k: v for k, v in vars(x).items() if v not in (None, "", False)}
        history = {} if self.reader != "snowflake" else {
            "origins": dict(sorted(self.origins.items())), "dates": [[*triple(n), *d] for n, d in sorted(self.dates.items())],
            "filled": [{"table": triple(n), "writes": [{"part": w.part, "times": w.times, "last": w.last,
                                                        **({"source": given(w.source)} if w.source else {}),
                                                        **({"stage": given(w.stage)} if w.stage else {})} for w in found]}
                       for n, found in sorted(self.filled.items())],
            "unplaced": self.unplaced, "history_days": self.history_days}
        return {"reader": self.reader, "databases": self.databases, "read_at": self.read_at, "how": self.how, "newest": self.newest, **history,
                "parts": {d: {p: {"state": x.state, **({"why": x.why} if x.why else {})} for p, x in sorted(parts.items())}
                          for d, parts in sorted(self.parts.items())},
                "objects": [[*triple(n), k] for n, k in sorted(self.objects.items())],
                "reads": [{"object": triple(n), "sources": [given(s) for s in sources]}
                          for n, sources in sorted(self.reads.items())],
                "builders": [{"table": triple(n), "procedures": [triple(p) for p in found]}
                             for n, found in sorted(self.builders.items())],
                "procedures": {d: list(v) for d, v in sorted(self.procedures.items())}}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "WarehouseRead":
        """Raises KeyError, TypeError or ValueError when it isn't in the form as_dict() writes."""
        def source(s: Mapping[str, Any]) -> Source:
            return Source(s.get("database"), s.get("schema"), s["name"], s.get("server"), s.get("problem"), bool(s.get("personal")))
        if data["reader"] not in PARTS or data["how"] not in (MADE_UP, EXPORTED):
            raise ValueError
        history = {} if data["reader"] != "snowflake" else {
            "origins": dict(data["origins"]), "dates": {Name(d, s, n): (c, a) for d, s, n, c, a in data["dates"]},
            "filled": {Name(*f["table"]): [Write(w["part"], int(w["times"]), w["last"], source(w["source"]) if "source" in w else None,
                                                 Stage(**w["stage"]) if "stage" in w else None) for w in f["writes"]]
                       for f in data["filled"]},
            "unplaced": int(data["unplaced"]), "history_days": int(data["history_days"])}
        return cls(data["reader"], list(data["databases"]), str(data["read_at"]),
                   {d: {p: Part(x["state"], x.get("why")) for p, x in parts.items()} for d, parts in data["parts"].items()},
                   {Name(d, s, n): k for d, s, n, k in data["objects"]},
                   {Name(*r["object"]): [source(s) for s in r["sources"]] for r in data["reads"]},
                   {Name(*b["table"]): [Name(*p) for p in b["procedures"]] for b in data["builders"]},
                   {d: (int(v[0]), int(v[1])) for d, v in data["procedures"].items()}, how=data["how"], newest=str(data["newest"]),
                   **history)


# ---------------------------------------------------------------- names written as text

_PIECE = re.compile(r'\s*(?:\[((?:[^\]]|\]\])*)\]|"((?:[^"]|"")*)"|([^.\s\[\]"]+))\s*(\.|$)')


def split_name(text: str) -> list[str] | None:
    """server.db.schema.name as its pieces, quotes removed: a dot inside [ ] or " " doesn't split. An empty piece (db..name) is
    "". None when it isn't a name."""
    out, at = [], 0
    while True:
        if at < len(text) and text[at] == ".":
            out.append("")
            at += 1
            continue
        m = _PIECE.match(text, at)
        if not m or m.end() == at:
            return None
        bracket, quoted, plain, after = m.groups()
        out.append(bracket.replace("]]", "]") if bracket is not None else quoted.replace('""', '"') if quoted is not None else plain)
        at = m.end()
        if not after:
            return out if 1 <= len(out) <= 4 and out[-1] else None


# ---------------------------------------------------------------- the recorded answers

ANSWERS = "answers.json"


def recorded(entry: Mapping[str, Any], load: Callable[[str], Any], person: Callable[[str], Any]) -> WarehouseRead:
    """One warehouse's recorded answers (lineage.warehouses[].read.recorded), parsed as a real one's would be. load: opens one JSON
    file of the project (lineage_readers.read_record, the only place a record is opened). person: whether a text has a person inside
    it (the identity patterns), so that a stage named after one is never kept. Raises ValueError with why."""
    from . import warehouse_snowflake, warehouse_sqlserver
    settings = entry["read"]
    held = "account" if entry["reader"] == "snowflake" else "databases"
    data = load(f"{settings['recorded'].rstrip('/')}/{ANSWERS}")
    if not isinstance(data, dict) or data.get("reader") != entry["reader"] or not isinstance(data.get(held), dict) \
            or not isinstance(data.get("read_at"), str):
        raise ValueError(f"{settings['recorded']} doesn't hold recorded {READER_NAMES[entry['reader']]} answers")
    if entry["reader"] == "snowflake":
        return warehouse_snowflake.parse(data["account"], settings["databases"], data["read_at"], settings["max_rows"],
                                         settings["history_days"], person)
    return warehouse_sqlserver.parse(data["databases"], settings["databases"], data["read_at"], settings["max_rows"],
                                     settings["max_procedures"])
