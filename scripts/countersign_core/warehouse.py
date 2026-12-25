"""What a warehouse says about its own tables (lineage step L2, R-051), in one common form whatever the platform.

    WarehouseRead      one read of one warehouse: what exists, what each view reads, and which procedures could change a table
    find(...)          what an object is: known, not listed, or not known with why
    reads_of(...)      the objects a view, function or synonym is built from, each with its problem when it can't be followed
    possible_builders(...)   procedures whose code changes a table. A note for a person, never evidence that one ran
    procedures_line()  "read 340 of 340 procedures", so that a partial read is visible at a glance
    recorded(project, entry)   made-up answers in a folder named in settings, read as a warehouse's own would be

Every answer can be "not known". A part that is missing, refused or cut off by the row limit makes everything that depends on it
not known: a partial answer never traces a table, and never breaks one. "Not listed" isn't "doesn't exist": a warehouse hides
what the account has no permission on.

Names, kinds and counts only (R-100): never a query's text, a view's or procedure's code, an error message or a row. No network and
nothing from the AI side.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from .warehouse_sql import BUILDERS, DEPENDENCIES, OBJECTS, SYNONYMS

PRESENT, PARTIAL, MISSING = "present", "partial", "missing"
TABLE, VIEW, FUNCTION, PROCEDURE, SYNONYM = "table", "view", "function", "procedure", "synonym"
BUILT_FROM = (VIEW, FUNCTION, SYNONYM)               # kinds whose sources the warehouse records
COUNTED = (TABLE, VIEW)                              # what "how many tables" means
READER_NAMES = {"sqlserver": "SQL Server"}
READ_AGAIN = "run python scripts/scan_warehouse.py --read"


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


@dataclass(frozen=True)
class Found:
    kind: str | None = None                          # one of the kinds above; None when it isn't known
    name: Name | None = None
    why: str | None = None                           # why it isn't known, safe to show


@dataclass(frozen=True)
class Part:
    state: str
    why: str | None = None


@dataclass
class WarehouseRead:
    reader: str
    databases: list[str]                             # as settings list them; the first is the main one
    read_at: str                                     # when it was read
    parts: dict[str, dict[str, Part]] = field(default_factory=dict)          # database -> part -> Part
    objects: dict[Name, str] = field(default_factory=dict)
    reads: dict[Name, list[Source]] = field(default_factory=dict)
    builders: dict[Name, list[Name]] = field(default_factory=dict)           # table -> procedures whose code changes it
    procedures: dict[str, tuple[int, int]] = field(default_factory=dict)     # database -> (listed, read in full)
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
        return [s for s in listed if s.problem or s.server
                or Name(s.database or "", s.schema or "", s.name).low != found.name.low], None, True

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
        return "it has no procedures" if not listed else f"read {done} of {listed} procedure{'' if listed == 1 else 's'}"

    def problems(self) -> list[str]:
        """One line for each part that isn't there in full."""
        words = {OBJECTS: "the list of objects", DEPENDENCIES: "what views read", SYNONYMS: "synonyms", BUILDERS: "possible builders"}
        out = []
        for d in self.databases:
            for part, what in words.items():
                p = self.part(d, part)
                if p.state != PRESENT and part == BUILDERS:
                    out.append(f"{what}: {p.why}")
                elif p.state != PRESENT:
                    out.append(f"{what}: {'only partly read' if p.state == PARTIAL else 'not read'}: {p.why}")
        return sorted(set(out))

    @property
    def complete(self) -> bool:
        return all(self.part(d, p).state == PRESENT for d in self.databases for p in (OBJECTS, DEPENDENCIES, SYNONYMS, BUILDERS))

    def counts(self) -> dict[str, int]:
        kinds = list(self.objects.values())
        done, listed = self.procedures_read
        return {**{k + "s": kinds.count(k) for k in (TABLE, VIEW, FUNCTION, SYNONYM)}, "procedures": listed, "procedures_read": done,
                "views_and_functions_with_reads": len([n for n in self.reads if self.objects.get(n) in (VIEW, FUNCTION)]),
                "tables_a_procedure_changes": len(self.builders)}

    # ---- the saved form
    def as_dict(self) -> dict[str, Any]:
        def triple(n: Name) -> list[str]:
            return [n.database, n.schema, n.name]
        return {"reader": self.reader, "databases": self.databases, "read_at": self.read_at,
                "parts": {d: {p: {"state": x.state, **({"why": x.why} if x.why else {})} for p, x in sorted(parts.items())}
                          for d, parts in sorted(self.parts.items())},
                "objects": [[*triple(n), k] for n, k in sorted(self.objects.items())],
                "reads": [{"object": triple(n), "sources": [{k: v for k, v in vars(s).items() if v is not None} for s in sources]}
                          for n, sources in sorted(self.reads.items())],
                "builders": [{"table": triple(n), "procedures": [triple(p) for p in found]}
                             for n, found in sorted(self.builders.items())],
                "procedures": {d: list(v) for d, v in sorted(self.procedures.items())}}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "WarehouseRead":
        """Raises KeyError, TypeError or ValueError when it isn't in the form as_dict() writes."""
        return cls(data["reader"], list(data["databases"]), str(data["read_at"]),
                   {d: {p: Part(x["state"], x.get("why")) for p, x in parts.items()} for d, parts in data["parts"].items()},
                   {Name(d, s, n): k for d, s, n, k in data["objects"]},
                   {Name(*r["object"]): [Source(s.get("database"), s.get("schema"), s["name"], s.get("server"), s.get("problem"))
                                         for s in r["sources"]] for r in data["reads"]},
                   {Name(*b["table"]): [Name(*p) for p in b["procedures"]] for b in data["builders"]},
                   {d: (int(v[0]), int(v[1])) for d, v in data["procedures"].items()})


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


def recorded(entry: Mapping[str, Any], load: Callable[[str], Any]) -> WarehouseRead:
    """One warehouse's recorded answers (lineage.warehouses[].read.recorded), parsed as a real one's would be. load: opens one JSON
    file of the project (lineage_readers.read_record, the only place a record is opened). Raises ValueError with why."""
    from . import warehouse_sqlserver
    settings = entry["read"]
    data = load(f"{settings['recorded'].rstrip('/')}/{ANSWERS}")
    if not isinstance(data, dict) or data.get("reader") != entry["reader"] or not isinstance(data.get("databases"), dict) \
            or not isinstance(data.get("read_at"), str):
        raise ValueError(f"{settings['recorded']} doesn't hold recorded {READER_NAMES[entry['reader']]} answers")
    return warehouse_sqlserver.parse(data["databases"], settings["databases"], data["read_at"], settings["max_rows"],
                                     settings["max_procedures"])
