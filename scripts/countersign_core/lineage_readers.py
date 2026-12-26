"""What lineage is read from (lineage step L1, R-051), and how one thing is matched with the next.

    build(project)     the graph of every configured model's tables, back to their sources: Built

The readers, all of files on disk:

    query              each Power BI table's own query: every source of it (m_source.sources_of), and a calculated table's
                       formula, for the tables it uses
    dbt                a warehouse's dbt manifest: which model, seed or source a table is, and what each is built from
    load records       JSON Lines files that say which file was loaded into which table; field names come from settings
    export records     which mart an exported file holds (scripts/export_marts.py writes data/export_record.json)
    a warehouse read   what a warehouse says about its own objects (L2, warehouse.py): recorded answers, or the newest saved read.
                       What a view reads is followed, and with Snowflake what wrote or loaded a table. A SQL Server procedure that
                       could change a table is only ever a note

Matching goes by the configured warehouse (type, server and database, as in source_key.py), then schema and name, ignoring
case. One match links; none is a broken chain; two or more can't be told. The database name dbt gives a table isn't used: it
differs from machine to machine. A dbt model that only has the same name is never a match (that stays a hint in the model
checks). Everything about an organization (warehouses, records, labels, owners, declared sources) comes from the lineage
block of organization.yml.

A personal location (a person inside the address, or a local drive) is never named, hashed, labelled or declared. An address
is never shown: only a warehouse's label, a schema and table, a file's name, or a web address's host.

With a warehouse reader, a declared source counts only for something the warehouse says is a table (or a view it can't pin down): when
the warehouse couldn't be read, nobody knows whether a view with a broken source sits there, so the table is "couldn't check".

dbt says what should build a table; the warehouse says what did. What the warehouse shows can add a branch to a dbt item (settle), and
never takes one away.

Reads only the JSON files named in settings, through read_record, and saved warehouse reads, through their store. No data file, no network, nothing from the AI side.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from . import m_source
from .dbt_state import dbt_access
from .fingerprint import fingerprint, sha256_text
from .lineage_graph import (BROKEN_END, BY_DECLARATION, BY_QUERY, BY_RECORD, DECLARED_END, RECORDED, TYPED, UNKNOWN_END, End,
                            Graph, Node)
from .pbip_model import CALC_GROUP, CALCULATED_TABLE, Model, Table, model_key, models_from_settings, read_model, resolve_folder
from .project import Project
from .rules import Access
from .service_rules import DaxUnreadable, dax_tokens
from .settings import lineage_pattern, load_setting
from .source_key import SourceRef, matches, source_of
from . import warehouse, warehouse_store
from .warehouse import (BUILT_FROM, DYNAMIC, EXTERNAL, OWN, PERSONAL_DATABASE, READER_NAMES, SHARE, TABLE, Found, Name, Source, Stage,
                        WarehouseRead, moment)
from .warehouse_sql import LOADS, OBJECTS, WRITES

MAX_RECORD_BYTES = 200 * 1024 * 1024                 # a big dbt project's manifest is tens of megabytes
PBI_TABLE = "Power BI table"
DBT_KINDS = {"model": "dbt model", "seed": "dbt seed", "snapshot": "dbt snapshot", "source": "dbt source"}
NAME_HIDDEN = "(name not shown: a person is inside it)"
PERSONAL = "a personal location (not shown: it holds a person's name, or is on a local drive)"
MAX_SHOWN = 120


PLATFORMS = {"sqlserver": "Sql", "snowflake": "Snowflake"}          # a reader -> the source type Power BI gives that platform
MAX_BUILDERS = 3                                     # possible builders named beside one table


class RecordProblem(Exception):
    pass


@dataclass(frozen=True)
class Possible:
    """What could fill a table nothing builds: procedures whose code changes it. A note, never part of the graph."""
    line: str
    names: tuple[str, ...] = ()


def read_record(project: Project, rel: str) -> bytes:
    """One record file named in settings: JSON or JSON Lines, inside the project folder, never through a link out."""
    root = project.root.resolve()
    path = (project.root / rel).resolve()
    if not path.is_relative_to(root) or path.suffix.lower() not in (".json", ".jsonl"):
        raise RecordProblem(f"{rel} isn't a JSON file inside the project folder")
    if not path.is_file():
        raise RecordProblem(f"{rel} doesn't exist")
    if path.stat().st_size > MAX_RECORD_BYTES:
        raise RecordProblem(f"{rel} is too big to read")
    try:
        return path.read_bytes()
    except OSError:
        raise RecordProblem(f"{rel} can't be read") from None


def read_json(project: Project, rel: str) -> Any:
    try:
        return json.loads(read_record(project, rel).decode("utf-8-sig"))
    except ValueError:
        raise RecordProblem(f"{rel} isn't valid JSON") from None


def _relation(text: str) -> tuple[str, str] | None:
    """raw.orders, SalesDW.dbo.Orders or "raw"."orders" -> (schema, table); None without a schema."""
    parts = [p.strip().strip('"`[]') for p in text.split(".")]
    return (parts[-2], parts[-1]) if len(parts) >= 2 and parts[-2] and parts[-1] else None


def _low(pair: tuple[str, str]) -> tuple[str, str]:
    return pair[0].lower(), pair[1].lower()


# ---------------------------------------------------------------- one warehouse, as its records describe it

@dataclass
class Warehouse:
    name: str
    label: str
    sources: list[dict]
    nodes: dict[str, dict] = field(default_factory=dict)                 # dbt: unique ID -> node (sources too)
    relations: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    loads: dict[tuple[str, str], tuple[str, str]] = field(default_factory=dict)      # (schema, table) -> (when, file)
    exports: list[tuple[str, tuple[str, str]]] = field(default_factory=list)         # (end of the path, (schema, mart))
    dbt_problem: str | None = None
    load_problem: str | None = None
    export_problem: str | None = None
    has_records: bool = False                                            # a manifest or a load record is configured
    has_dbt: bool = False
    has_loads: bool = False
    notes: list[str] = field(default_factory=list)
    inputs: dict[str, str] = field(default_factory=dict)                 # times only: never part of the graph
    reader: str = "none"
    databases: list[str] = field(default_factory=list)                   # what the reader reads, the main one first; [] without one
    read: WarehouseRead | None = None
    read_problem: str | None = None                                      # why the reader's answers can't be used at all


def _when(value: Any) -> str:
    """A record's time in one comparable form; "" when it has none that can be read (then the oldest)."""
    try:
        at = dt.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        return ""
    return (at if at.tzinfo else at.replace(tzinfo=dt.timezone.utc)).astimezone(dt.timezone.utc).isoformat()


def _read_dbt(project: Project, wh: Warehouse, rel: str) -> None:
    if (project.root / rel).resolve() == project.manifest.resolve():
        access = dbt_access(project)                                     # refuses stand-ins, as everywhere else
        manifest = access.manifest
        if manifest is None:
            wh.dbt_problem = access.access.why_missing(Access.MANIFEST)
            return
    else:
        try:
            manifest = read_json(project, rel)
        except RecordProblem as e:
            wh.dbt_problem = f"no usable dbt manifest: {e}. Run dbt parse"
            return
    if not isinstance(manifest, dict) or not isinstance(manifest.get("nodes"), dict):
        wh.dbt_problem = f"{rel} isn't a dbt manifest. Run dbt parse"
        return
    built = (manifest.get("metadata") or {}).get("generated_at") if isinstance(manifest.get("metadata"), dict) else None
    if built:
        wh.inputs[rel] = str(built)
    for uid, node in {**manifest["nodes"], **(manifest.get("sources") or {})}.items():
        if not isinstance(node, dict) or node.get("resource_type") not in DBT_KINDS:
            continue
        wh.nodes[uid] = node
        name = node.get("identifier") or node.get("alias") or node.get("name")
        ephemeral = (node.get("config") or {}).get("materialized") == "ephemeral"      # no table of its own
        if node.get("schema") and name and not ephemeral:
            wh.relations.setdefault(_low((str(node["schema"]), str(name))), []).append(uid)


def _read_loads(project: Project, wh: Warehouse, entry: dict) -> None:
    fields, table_from = entry["fields"], entry.get("table_from") or {}
    try:
        text = read_record(project, entry["file"]).decode("utf-8-sig")
        lines = [json.loads(line) for line in text.splitlines() if line.strip()]
        if not all(isinstance(line, dict) for line in lines):
            raise ValueError
    except RecordProblem as e:
        wh.load_problem = f"load records: {e}"
        return
    except ValueError:
        wh.load_problem = f"load records: {entry['file']} has a line that isn't JSON"
        return
    unnamed = 0
    for line in lines:
        named = line.get(fields["table"])
        if not isinstance(named, str) or not named.strip():
            named = next((values[str(line.get(name))] for name, values in table_from.items() if str(line.get(name)) in values),
                         None)
        table = _relation(named) if named else None
        file = line.get(fields["file"])
        if table is None or not isinstance(file, str) or not file.strip():
            unnamed += 1
            continue
        record = (_when(line.get(fields["at"])) if fields.get("at") else "", file.strip())
        wh.loads[_low(table)] = max(record, wh.loads.get(_low(table), ("", "")))        # the newest, in any order
    if unnamed:
        wh.notes.append(f"{wh.label}: {unnamed} of {len(lines)} load records name{'s' if unnamed == 1 else ''} no table "
                        f"or no file, and {'was' if unnamed == 1 else 'were'} left out")


def _read_exports(project: Project, wh: Warehouse, rel: str) -> None:
    try:
        data = read_json(project, rel)
        rows = data["exports"]
        for row in rows:
            file = row["file"].replace("\\", "/").strip("/").lower()
            if "/" not in file:                                          # a bare name would match any folder
                raise ValueError
            wh.exports.append((file, (row["schema"], row["mart"])))
    except RecordProblem as e:
        wh.export_problem = f"export record: {e}"
    except (KeyError, TypeError, ValueError, AttributeError):
        wh.export_problem = f"export record: {rel} isn't in the form export_marts.py writes"


def _read_itself(project: Project, wh: Warehouse, entry: dict, now: dt.datetime | None, patterns) -> None:
    settings = entry["read"]
    wh.reader, wh.databases = entry["reader"], list(settings["databases"])
    if settings["from"] == "recorded":                                   # made-up answers, judged as of their own time
        try:
            wh.read = warehouse.recorded(entry, lambda rel: read_json(project, rel), patterns.found_in)
        except (RecordProblem, ValueError) as e:
            wh.read_problem = str(e)
    else:
        try:
            saved = warehouse_store.latest_for(project, wh.reader, wh.name)
        except warehouse_store.scan_store.ScanStoreError:
            wh.read_problem = f"its newest read can't be opened: {warehouse.EXPORT_AGAIN}"
        else:
            wh.read, wh.read_problem = warehouse_store.usable(saved, settings["max_age_hours"], wh.databases, now)
    if wh.read is None:
        wh.notes.append(f"{wh.label}: not read: {wh.read_problem}")
        return
    for problem in wh.read.problems():
        wh.notes.append(f"{wh.label}: {problem}")


def read_warehouse(project: Project, entry: dict, patterns, now: dt.datetime | None = None) -> Warehouse:
    wh = Warehouse(entry["name"], entry["label"], [lineage_pattern(s) for s in entry["sources"]])
    wh.has_dbt, wh.has_loads = bool(entry["dbt_manifest"]), bool(entry["load_records"])
    wh.has_records = wh.has_dbt or wh.has_loads
    if entry["dbt_manifest"]:
        _read_dbt(project, wh, entry["dbt_manifest"])
    for record in entry["load_records"]:
        _read_loads(project, wh, record)
    for rel in entry["export_records"]:
        _read_exports(project, wh, rel)
    if entry["reader"] != "none":
        _read_itself(project, wh, entry, now, patterns)
    return wh


# ---------------------------------------------------------------- the graph

@dataclass
class Built:
    graph: Graph
    models: list[tuple[str, Model]]                      # (name to show, the model), in the settings' order
    entries: dict[str, dict]                             # model key -> its model_source entry, for the owner
    problems: dict[str, str]                             # model key -> why none of its tables could be followed
    notes: list[str]
    inputs: dict[str, str]
    adapter: str
    problem: str | None = None                           # nothing could be read at all
    keys: dict[tuple[str, str], str] = field(default_factory=dict)       # (model key, table name) -> its node
    builder: "_Builder | None" = None                    # for the scanned models; None when lineage is switched off
    reads: dict[str, str] = field(default_factory=dict)  # warehouse -> when it was read


class _Builder:
    def __init__(self, project: Project, block: dict, patterns, models: list[Model], max_depth: int,
                 now: dt.datetime | None = None):
        self.block, self.patterns, self.models, self.max_depth = block, patterns, models, max_depth
        self.graph = Graph()
        self.warehouses = [read_warehouse(project, w, patterns, now) for w in block["warehouses"]]
        self.declared = [{**d, "matches": [lineage_pattern(m) for m in d["matches"]]} for d in block["declared_sources"]]
        self.labels = [{**lineage_pattern({k: v for k, v in e.items() if k not in ("label", "type")}), "label": e["label"],
                        **({"type": e["type"]} if "type" in e else {})} for e in block["labels"]]
        seen: dict[str, int] = {}
        for wh in self.warehouses:
            for uid in wh.nodes:
                seen[uid] = seen.get(uid, 0) + 1
        self.shared_ids = {uid for uid, n in seen.items() if n > 1}      # the same dbt ID in two warehouses
        self.by_key: dict[str, list[Model]] = {}
        for m in models:
            self.by_key.setdefault(m.key, []).append(m)
        hidden = sorted({t.key for m in models for t in m.tables if patterns.found_in(t.key)})
        self.hidden_keys = {key: f"pbi:(name not shown {i})" for i, key in enumerate(hidden, 1)}
        hidden = sorted({uid for wh in self.warehouses for uid in wh.nodes if patterns.found_in(uid)})
        self.hidden_ids = {uid: f"(name not shown {i})" for i, uid in enumerate(hidden, 1)}
        self.looked: dict[str, list[tuple[str, str, str]]] = {}          # a warehouse table -> what_built's answers
        self.possible: dict[str, Possible] = {}                          # a table nothing builds -> what could fill it
        self._followed: set[tuple[str, str]] = set()
        self._waiting: list[tuple[Warehouse, str, Source, str]] = []     # what a view or a write reads, still to be followed
        self.remarks: dict[str, list[str]] = {}                          # a node -> what the warehouse says beside its branches
        self._dbt_built: dict[str, tuple[Warehouse, str]] = {}           # dbt items to compare with what the warehouse says
        self._compared: set[str] = set()

    def table_key(self, t: Table) -> str:
        """The table's own key; a number in its place when a person is inside its name."""
        return self.hidden_keys.get(t.key, t.key)

    # ---- what may be shown
    def safe(self, text: str) -> str:
        if self.patterns.found_in(text):
            return NAME_HIDDEN
        line = " ".join(text.split())
        return line if len(line) <= MAX_SHOWN else line[:MAX_SHOWN - 3] + "..."

    def source_label(self, ref: SourceRef, raw_type: str) -> str:
        """The organization's word for a source: the first line of lineage.labels that matches, or the raw type."""
        for entry in self.labels:
            types = entry.get("type")
            if types is not None and ref.type not in [t.lower() for t in ([types] if isinstance(types, str) else types)]:
                continue
            if matches(ref, {k: v for k, v in entry.items() if k not in ("label", "type")}):
                return entry["label"]
        return self.safe(raw_type) or "unknown"

    # ---- declared sources
    def declared_for(self, ref: SourceRef | None = None, **also: str | None) -> dict | None:
        """The first declared source that matches. Never asked about a personal location."""
        have = {**({f: ref.value(f) for f in ("type", "server", "database", "host", "path")} if ref else {}),
                **{k: v.lower() if v else None for k, v in also.items()}}
        from fnmatch import fnmatchcase
        for entry in self.declared:
            for wanted in entry["matches"]:
                if all(have.get(k) is not None and fnmatchcase(have[k], str(v).lower()) for k, v in wanted.items()):
                    return entry
        return None

    def declare(self, entry: dict, target: str) -> None:
        key = self.graph.add(Node(f"declared:{entry['id']}", "declared source", entry["label"],
                                  (End(DECLARED_END, f"declared in settings as {entry['label']} ({entry['kind']})"),),
                                  fingerprint({k: entry[k] for k in ("id", "label", "kind", "matches")}),
                                  owner=entry["owner"]))
        self.graph.link(key, target, "declares", BY_DECLARATION, "settings")

    # ---- a warehouse table
    def relation(self, wh: Warehouse, schema: str, name: str, ref: SourceRef | None = None,
                 source: str | None = None, database: str | None = None) -> str:
        """The node for one warehouse table, with everything behind it. database: only used with a reader."""
        key = self._relation(wh, schema, name, ref, source, database)
        self._drain()
        return key

    def _dbt_ids(self, wh: Warehouse, database: str, schema: str, name: str) -> list[str]:
        """The dbt items that build this table. With a reader, the database tells two of the same schema and name apart, and an
        item of one database is never taken for a table of another."""
        found = sorted(wh.relations.get(_low((schema, name)), ()))
        if not wh.databases:
            return found
        at = {uid: str(wh.nodes[uid].get("database") or "").lower() for uid in found}
        exact = [uid for uid in found if at[uid] == database.lower()]
        if len(exact) == 1 or database.lower() != wh.databases[0].lower():
            return exact
        return [uid for uid in found if at[uid] not in {d.lower() for d in wh.databases[1:]}]

    @staticmethod
    def _elsewhere(wh: Warehouse, database: str) -> str:
        """The database's name when it isn't the main one."""
        return database if database and database.lower() != wh.databases[0].lower() else ""

    def shown_name(self, wh: Warehouse, database: str, schema: str, name: str) -> str:
        elsewhere = self._elsewhere(wh, database)
        return self.safe(f"{elsewhere}.{schema}.{name}" if elsewhere else f"{schema}.{name}")

    def _parts(self, wh: Warehouse, database: str, schema: str, name: str) -> list[str]:
        parts = [schema, name] if wh.read and len(wh.read.spellings(database, schema, name)) > 1 else [schema.lower(), name.lower()]
        elsewhere = self._elsewhere(wh, database)
        return [elsewhere.lower(), *parts] if elsewhere else parts

    def node_key(self, wh: Warehouse, at: Name) -> str:
        """The node one table of a warehouse has, or would have if something reached it."""
        found = self.dbt_ids(wh, at)
        return self._dbt_key(wh, found[0]) if len(found) == 1 else f"wh:{wh.name}:{'.'.join(self._parts(wh, at.database, at.schema, at.name))}"

    def dbt_ids(self, wh: Warehouse, at: Name) -> list[str]:
        return self._dbt_ids(wh, at.database, at.schema, at.name)

    def ref_in(self, wh: Warehouse, database: str) -> SourceRef | None:
        return self._ref_in(wh, database) if wh.databases else None

    def _dbt_key(self, wh: Warehouse, uid: str) -> str:
        shown = self.hidden_ids.get(uid, uid)
        return f"dbt:{shown}@{wh.name}" if uid in self.shared_ids else f"dbt:{shown}"

    def _relation(self, wh: Warehouse, schema: str, name: str, ref: SourceRef | None, source: str | None,
                  database: str | None) -> str:
        database = (database or wh.databases[0]) if wh.databases else ""
        found = self._dbt_ids(wh, database, schema, name)
        if len(found) == 1:
            return self.dbt(wh, found[0], source)
        shown = f"{self.shown_name(wh, database, schema, name)} in {wh.label}"
        kind = self._found(wh, database, schema, name).kind if wh.databases else None
        parts = self._parts(wh, database, schema, name)
        key = f"wh:{wh.name}:{'.'.join(parts)}"
        node = Node(key, f"warehouse {kind}" if kind in BUILT_FROM else "warehouse table", shown,
                    fingerprint=fingerprint([wh.name, *parts]), source=source)
        if len(found) > 1:
            names = ", ".join(self.safe(uid) for uid in found)
            return self.graph.add(replace(node, ends=(End(UNKNOWN_END, f"reached {shown}; {len(found)} dbt items build a "
                                                                      f"table of that name: {names}"),)))
        self.graph.add(node)
        self._loaded(wh, key, schema, name, shown, ref, "no dbt model or load record builds it", database)
        return key

    def _loaded(self, wh: Warehouse, key: str, schema: str, name: str, shown: str, ref: SourceRef | None, why: str,
                database: str) -> None:
        """What fills a table no dbt model builds: a load record, a declared source, or nothing."""
        record = wh.loads.get(_low((schema, name)))
        if wh.databases:
            if database.lower() != wh.databases[0].lower():              # a load record names no database: only the main one's
                record = None
            self._from_warehouse(wh, key, Name(database, schema, name), shown, ref, record)
            return
        self.looked[key] = self._what_built(wh, record is not None, self.graph.nodes[key].kind == DBT_KINDS["source"])
        if record is not None:
            self.graph.link(self._loaded_file(wh, record[1], schema, name), key, "loads", BY_RECORD, "load records")
            return
        entry = self.declared_for(ref, warehouse=wh.name, schema=schema, table=name)
        if entry is not None:
            self.declare(entry, key)
        elif not wh.has_records:
            self.graph.end(key, End(UNKNOWN_END, f"reached {shown}; no reader for that warehouse", "reader"))
        elif wh.dbt_problem or wh.load_problem:
            self.graph.end(key, End(UNKNOWN_END, f"reached {shown}; "
                                                 + "; ".join(p for p in (wh.dbt_problem, wh.load_problem) if p)))
        else:
            self.graph.end(key, End(BROKEN_END, f"reached {shown}; {why}", "table"))

    # ---- what the warehouse itself says (L2)
    @staticmethod
    def _found(wh: Warehouse, database: str, schema: str, name: str) -> Found:
        return wh.read.find(database, schema, name) if wh.read is not None else Found(why=wh.read_problem)

    def _ref_in(self, wh: Warehouse, database: str) -> SourceRef | None:
        """The warehouse's own address for one of its databases, as Power BI would give it: the same whoever asks. None when
        settings give only a pattern."""
        for s in wh.sources:
            server = s.get("server")
            if server and not set(server) & set("*?["):
                ref = source_of({"datasourceType": PLATFORMS[wh.reader], "connectionDetails": {"server": server, "database": database}},
                                self.patterns)
                return None if ref.restricted else ref
        return None

    def _from_warehouse(self, wh: Warehouse, key: str, at: Name, shown: str, ref: SourceRef | None,
                        record: tuple[str, str] | None) -> None:
        """What fills a table or view, with a reader: a load record, what the warehouse says a view reads, a declared source, or
        nothing. An answer that is old, missing, refused or cut off is never more than couldn't check."""
        ref = self._ref_in(wh, at.database) or ref
        if (key, ref.key if ref else "") in self._followed:
            return
        self._followed.add((key, ref.key if ref else ""))
        found = self._found(wh, at.database, at.schema, at.name)
        dbt_source = self.graph.nodes[key].kind == DBT_KINDS["source"]
        self.looked[key] = self._what_built(wh, record is not None, dbt_source, found, at)
        if record is not None:
            self.graph.link(self._loaded_file(wh, record[1], at.schema, at.name), key, "loads", BY_RECORD, "load records")
        entry = self.declared_for(ref, warehouse=wh.name, database=at.database, schema=at.schema, table=at.name)
        origin = wh.read.origin(at.database) if wh.read is not None else None
        if origin == PERSONAL_DATABASE:
            self.graph.link(self._personal(key), key, "reads", BY_RECORD, READER_NAMES[wh.reader])
        elif origin == SHARE:                                            # whatever it holds, what fills it is out of sight
            if entry is not None:
                self.declare(entry, key)
            else:
                self.graph.end(key, End(UNKNOWN_END, f"reached {shown}; it is shared from another account, which can't be seen, and "
                                                     "nobody declared it", "share"))
        elif found.kind in BUILT_FROM:
            sources, why, looked = wh.read.reads_of(found)
            self._follow(wh, key, [s for s in sources if not s.problem], "reads")
            problems = [why] if why else sorted({s.problem for s in sources if s.problem})
            if problems and looked and entry is not None:                # nobody can pin it down, and somebody answers for it
                self.declare(entry, key)
                return
            for problem in problems:
                self.graph.end(key, End(UNKNOWN_END, f"reached {shown}, a {found.kind}; {problem}", "" if looked else "read"))
        elif found.kind == TABLE and wh.reader == "snowflake":
            self._from_history(wh, key, found.name, shown, entry, record is not None, dbt_source)
        elif record is not None:
            return                                                       # the load record is evidence on its own
        elif found.kind is None:
            self.graph.end(key, End(UNKNOWN_END, f"reached {shown}; {found.why}", "read"))
        elif found.kind == EXTERNAL and entry is not None:
            self.declare(entry, key)
        elif found.kind != TABLE:
            self.graph.end(key, End(UNKNOWN_END, f"reached {shown}; it's a{'n' if found.kind[0] in 'aeiou' else ''} {found.kind}, and what "
                                                 "one returns isn't recorded"))
        elif entry is not None:
            self.declare(entry, key)
        elif wh.dbt_problem or wh.load_problem:
            self.graph.end(key, End(UNKNOWN_END, f"reached {shown}; "
                                                 + "; ".join(p for p in (wh.dbt_problem, wh.load_problem) if p)))
        else:
            looked_in = [w for w, there in (("dbt model", wh.has_dbt and not dbt_source), ("load record", wh.has_loads)) if there] + ["view"]
            nothing = ", ".join(looked_in[:-1]) + (" or " if looked_in[:-1] else "") + looked_in[-1]
            self.possible[key] = self._possible(wh, found.name)
            self.graph.end(key, End(BROKEN_END, f"reached {shown}; {'dbt reads it as a source, and ' if dbt_source else ''}no {nothing} "
                                                f"builds it, and {READER_NAMES[wh.reader]} doesn't record what fills a table", "table"))

    def _follow(self, wh: Warehouse, key: str, sources: list[Source], kind: str) -> None:
        for s in sources:
            if s.personal:
                self.graph.link(self._personal(key), key, kind, BY_RECORD, READER_NAMES[wh.reader])
            else:
                self._waiting.append((wh, key, s, kind))

    def _from_history(self, wh: Warehouse, key: str, table: Name, shown: str, entry: dict | None, recorded: bool,
                      dbt_source: bool) -> None:
        """What filled a Snowflake table, by the account's own history: other tables, a stage, or nothing it can name. Only a
        history that was read in full, and that reaches far enough back, can call a table broken."""
        read = wh.read
        lines, problems = read.filled_by(table)
        sources = list(dict.fromkeys(w.source for w in lines if w.source and not read.itself(w.source, table)))
        stages = sorted({w.stage for w in lines if w.stage}, key=str)
        if sources or stages:
            self._follow(wh, key, [s for s in sources if not s.problem], "writes")
            for problem in sorted({s.problem for s in sources if s.problem}):
                self.graph.end(key, End(UNKNOWN_END, f"reached {shown}; {problem}"))
            for stage in stages:
                self.graph.link(self._stage(wh, key, stage), key, "loads", BY_RECORD, READER_NAMES[wh.reader])
            nameless = sum(w.times for w in lines if w.source is None and w.stage is None)
            if nameless:
                self.remark(key, f"{shown} was also written {nameless} time{'' if nameless == 1 else 's'}, and nothing says from where")
            if problems:
                self.remark(key, f"What else filled {shown} isn't known: {'; '.join(problems)}")
        elif recorded:
            return
        elif problems:
            self.graph.end(key, End(UNKNOWN_END, f"reached {shown}; {'; '.join(problems)}", "read"))
        elif entry is not None:
            self.declare(entry, key)
        elif wh.dbt_problem or wh.load_problem:
            self.graph.end(key, End(UNKNOWN_END, f"reached {shown}; "
                                                 + "; ".join(p for p in (wh.dbt_problem, wh.load_problem) if p)))
        else:
            why = read.unexplained(table, bool(lines))
            times = sum(w.times for w in lines)
            if why:
                self.graph.end(key, End(UNKNOWN_END, f"reached {shown}; {why}", "read" if read.origin(table.database) is None else ""))
            else:
                said = f"it was written {times} time{'' if times == 1 else 's'}, and nothing says from where" if lines else \
                    "nothing wrote or loaded it"
                self.graph.end(key, End(BROKEN_END, f"reached {shown}; {'dbt reads it as a source, and ' if dbt_source else ''}{said} "
                                                    f"({read.window_line()})", "table"))

    def _stage(self, wh: Warehouse, key: str, stage: Stage) -> str:
        """Where files were loaded from. A named stage or an outside address is where the trail ends well."""
        if stage.personal or self.patterns.found_in(stage.label):
            return self._personal(key)
        label = self.safe(stage.label)
        entry = self.declared_for(None, warehouse=wh.name, stage=stage.label)
        end = () if stage.of_table and entry is not None else (
            End(UNKNOWN_END, f"loaded from {label}, a table's own stage, and nothing says who puts files there"),) if stage.of_table else (
            End(RECORDED, f"Snowflake recorded a load from the stage {label}"),)
        node = self.graph.add(Node(f"stage:{wh.name}:{stage.key}", "stage", f"{label} in {wh.label}", end,
                                   fingerprint(["stage", wh.name, stage.key])))
        if entry is not None:
            self.declare(entry, node)                                    # shown behind the stage; the load is the evidence
        return node

    def remark(self, key: str, line: str) -> None:
        if line not in self.remarks.setdefault(key, []):
            self.remarks[key].append(line)

    # ---- dbt beside the warehouse
    def settle(self) -> None:
        """Compare each dbt item with what the warehouse says built it, once the whole graph is there. A source that isn't anywhere
        behind the dbt item is a branch of its own. Nothing is ever taken away. Called again after more tables were added."""
        found: list[tuple[str, str | None, End | None, str, str]] = []
        while left := sorted(set(self._dbt_built) - self._compared):
            for key in left:
                self._compared.add(key)
                found += self._outside_dbt(key, *self._dbt_built[key])
        behind = {key: self._behind(key) for key in {f[0] for f in found}}
        for key, above, end, kind, line in found:                        # judged before any of them is added, so order can't matter
            if above is not None and above not in behind[key]:
                self.graph.link(above, key, kind, BY_RECORD, READER_NAMES[self._dbt_built[key][0].reader])
                self.remark(key, line)
            elif end is not None:
                self.graph.end(key, end)
                self.remark(key, line)

    def _behind(self, key: str) -> set[str]:
        seen, waiting = {key}, [key]
        while waiting:
            for up in self.graph.upstream(waiting.pop()):
                if up not in seen:
                    seen.add(up)
                    waiting.append(up)
        return seen

    def _names(self, wh: Warehouse, uid: str) -> set[tuple[str, str, str]]:
        """One dbt item's table, with the database the manifest gives and the one it is taken for."""
        node = wh.nodes[uid]
        schema, name = str(node.get("schema") or ""), str(node.get("identifier") or node.get("alias") or node.get("name"))
        return {Name(d, schema, name).low for d in (str(node.get("database") or ""), self._database_of(wh, node))}

    def _outside_dbt(self, key: str, wh: Warehouse, uid: str) -> list[tuple[str, str | None, End | None, str, str]]:
        """(dbt item, a source the warehouse shows, or how that branch ends, the edge's kind, what to say) for each source the manifest
        doesn't have behind it."""
        read, node, shown = wh.read, wh.nodes[uid], self.graph.nodes[key].label
        at = Name(self._database_of(wh, node), str(node.get("schema") or ""), str(node.get("alias") or node.get("name")))
        found = read.find(at.database, at.schema, at.name)
        if found.kind is None:
            if read.part(at.database, OBJECTS).state == warehouse.PRESENT and not read.spellings(at.database, at.schema, at.name):
                self.remark(key, f"The warehouse doesn't list {shown}: the manifest may be from another environment, or it hasn't been built")
            return []
        lines = []
        if found.kind in BUILT_FROM:
            sources, why, _ = read.reads_of(found)
            lines = [(s, None, "reads", "") for s in sources] if why is None else []
        elif found.kind == TABLE and read.reader == "snowflake":
            lines = [(w.source, w.stage, "loads" if w.stage else "writes", w) for w in read.filled_by(found.name)[0]
                     if (w.source and not read.itself(w.source, found.name)) or (w.stage and node["resource_type"] != "seed")]
        known, waiting, ancestors = set(), [uid], {uid}
        while waiting:
            for up in (wh.nodes[waiting.pop()].get("depends_on") or {}).get("nodes") or []:
                if up in wh.nodes and up not in ancestors:
                    ancestors.add(up)
                    waiting.append(up)
                    known |= self._names(wh, up)
        out = []
        for source, stage, kind, w in lines:
            if source is not None and source.problem:
                self.remark(key, f"Beside dbt, {shown}: {source.problem}")
                continue
            if source is not None and Name(source.database or "", source.schema or "", source.name).low in known:
                continue
            if stage is not None:
                above, end = self._stage(wh, key, stage), None
            elif source.personal:
                above, end = self._personal(key), None
            else:
                above, end = self._resolve(wh, source, key)
                self._drain()
            if above == key:
                continue
            last = moment(w.last) if w else None
            often = f" ({w.times} time{'' if w.times == 1 else 's'}{f', the last on {last:%Y-%m-%d}' if last else ''})" if w else ""
            name = self.graph.nodes[above].label if above is not None else self.safe(f"{source.schema}.{source.name}")
            out.append((key, above, end, kind, f"{shown} is also {'loaded' if stage else 'filled'} outside dbt, from {name}{often}"))
        if found.kind == TABLE and read.reader == "snowflake" and read.part(at.database, WRITES).state == warehouse.PRESENT:
            seen = {Name(s.database or "", s.schema or "", s.name).low for s, *_ in lines if s is not None}
            for up in sorted(set((node.get("depends_on") or {}).get("nodes") or [])):
                if up in wh.nodes and (wh.nodes[up].get("config") or {}).get("materialized") != "ephemeral" \
                        and not self._names(wh, up) & seen and self._listed_table(wh, up):
                    self.remark(key, f"dbt builds {shown} from {self.safe(self._shown_name(wh, up))}, which wasn't seen in the "
                                     f"{read.window_line()}")
        return out

    def _listed_table(self, wh: Warehouse, uid: str) -> bool:
        """Whether the warehouse lists a dbt item as a table. Snowflake's history names the tables under a view, not always the view."""
        return any(wh.read.find(*name).kind == TABLE for name in self._names(wh, uid) if wh.read.covers(name[0]))

    @staticmethod
    def _shown_name(wh: Warehouse, uid: str) -> str:
        node = wh.nodes[uid]
        return f"{node.get('schema')}.{node.get('identifier') or node.get('alias') or node.get('name')}"

    # ---- possible builders
    def _possible(self, wh: Warehouse, table: Name) -> Possible:
        """The procedures whose code changes a table, and how many were read, so a partial read is visible at a glance."""
        read = wh.read.procedures_line()
        done, listed = wh.read.procedures_read
        more = ", so there may be others" if done < listed else ""
        names = [self.safe(("" if p.database.lower() == wh.databases[0].lower() else p.database + ".") + f"{p.schema}.{p.name}")
                 for p in wh.read.possible_builders(table)]
        if not names:
            return Possible(f"Possible builder: none found ({read}{more})")
        some = ", ".join(names[:MAX_BUILDERS]) + (f" and {len(names) - MAX_BUILDERS} more" if len(names) > MAX_BUILDERS else "")
        one = len(names) == 1
        return Possible(f"Possible builder{'' if one else 's'}: the procedure{'' if one else 's'} {some} {'has' if one else 'have'} code "
                        f"that changes it. Nothing shows that {'it' if one else 'any of them'} ran ({read}{more})", tuple(names))

    def _drain(self) -> None:
        """Follow what the views and writes read, one at a time, so a long chain can't run out of stack."""
        while self._waiting:
            wh, key, s, kind = self._waiting.pop()
            above, end = self._resolve(wh, s, key)
            if above is not None and above != key:
                self.graph.link(above, key, kind, BY_RECORD, READER_NAMES[wh.reader])
            if end is not None:
                self.graph.end(key, end)

    def _resolve(self, wh: Warehouse, s: Source, key: str = "") -> tuple[str | None, End | None]:
        """The node of something a warehouse names, wherever it is, or how that branch ends. key: what reads it."""
        if s.server is None and wh.read.covers(s.database):
            return self._relation(wh, s.schema, s.name, None, None, s.database), None
        own = self._ref_in(wh, s.database or "")
        server = s.server or (own.server if own else None)
        ref = source_of({"datasourceType": PLATFORMS[wh.reader], "connectionDetails": {
            k: v for k, v in (("server", server), ("database", s.database)) if v}}, self.patterns)
        if ref.restricted:
            return self._personal(key), None
        if server is None:
            return None, End(UNKNOWN_END, f"it reads {self.safe(f'{s.schema}.{s.name}')} in another database, and settings "
                                          "give no exact server for this warehouse")
        return self._by_address(ref, PLATFORMS[wh.reader], s.schema, s.name, s.database)

    def _what_built(self, wh: Warehouse | None, loaded: bool = False, dbt_source: bool = False, found: Found | None = None,
                    at: Name | None = None) -> list[tuple[str, str, str]]:
        """(question, Yes, No or Not checked, why) about one warehouse table no dbt model builds. No is said only where
        Countersign looked. found, at: what the warehouse's reader says it is, and its name; without a reader, only what the records say.
        An answer that comes from an admin's export says so."""
        def asked(question: str, there: bool, problem: str | None, what: str, no: str) -> tuple[str, str, str]:
            return (question, "No", no) if there and not problem else (question, "Not checked", problem or f"no {what} in settings")
        dbt = asked("Built by a dbt model?", bool(wh and wh.has_dbt), wh.dbt_problem if wh else None, "dbt manifest",
                    "dbt only reads it, as a source" if dbt_source else "no match in the dbt manifest")
        load = ("Loaded from files?", "Yes", "a load record names it") if loaded else \
            asked("Loaded from files?", bool(wh and wh.has_loads), wh.load_problem if wh else None, "load records", "no load record names it")
        view, written, share = "A view?", "Written by recorded SQL?", "From a share?"
        if found is None or found.kind is None:
            why = (found.why or "") if found is not None else "no reader for the warehouse itself"
            if wh is not None and wh.reader == "snowflake" and load[1] != "Yes":       # its history could hold a load too
                load = (load[0], "Not checked", why)
            out = [dbt, (view, "Not checked", why), (written, "Not checked", why), load]
            return out + ([(share, *self._shared(wh, at))] if at is not None and wh.reader == "snowflake" else [])
        seen = (view, "Yes", "the warehouse lists it as a view") if found.kind == warehouse.VIEW else \
            (view, "No", f"the warehouse lists it as a{'n' if found.kind[0] in 'aeiou' else ''} {found.kind}")
        if found.kind == DYNAMIC:
            wrote = ("Yes", "a dynamic table is kept up to date by its own query")
        elif found.kind in BUILT_FROM:
            wrote = ("No", f"a {found.kind} holds no rows of its own")
        elif wh.reader != "snowflake":
            wrote = ("Not checked", f"{READER_NAMES[wh.reader]} doesn't record it")
        elif found.kind != TABLE or wh.read.origin(at.database) == SHARE:
            wrote = ("Not checked", f"it's {'in a share' if found.kind == TABLE else 'no plain table'}, so this account's history doesn't show it")
            load = load if load[1] == "Yes" else (load[0], *wrote)
        else:
            recorded = load
            wrote, load = self._in_history(wh, found.name, load)
            load = self._marked(wh, load) if load != recorded else load
        return [dbt, self._marked(wh, seen), self._marked(wh, (written, *wrote)), load] + (
            [self._marked(wh, (share, *self._shared(wh, at)))] if wh.reader == "snowflake" else [])

    @staticmethod
    def _marked(wh: Warehouse, answer: tuple[str, str, str]) -> tuple[str, str, str]:
        question, said, why = answer
        if said == "Not checked" or wh.read.how != warehouse.EXPORTED:
            return answer
        return question, said, f"{why} (from an admin's export, {wh.read.read_at[:10]})"

    @staticmethod
    def _shared(wh: Warehouse, at: Name) -> tuple[str, str]:
        origin = wh.read.origin(at.database) if wh.read is not None else None
        return ("Yes", "its database comes from another account") if origin == SHARE else \
            ("No", "its database is this account's own") if origin == OWN else \
            ("No", "its database is one person's own") if origin == PERSONAL_DATABASE else \
            ("Not checked", "the warehouse didn't say what kind of database it is in")

    def _in_history(self, wh: Warehouse, table: Name, load: tuple[str, str, str]) -> tuple[tuple[str, str], tuple[str, str, str]]:
        """(whether recorded SQL wrote a Snowflake table, whether files were loaded into it), each with why."""
        read, window = wh.read, wh.read.window_line()
        lines, _ = read.filled_by(table)
        problems = {p: read.part(table.database, p) for p in (WRITES, LOADS)}
        missing = {p: f"the history of {'writes' if p == WRITES else 'loads'} wasn't read in full: {x.why}"
                   for p, x in problems.items() if x.state != warehouse.PRESENT}
        unplaced = "some lines of the history name no table Countersign can read" if read.unplaced else None
        sources = [w for w in lines if w.source is not None and not read.itself(w.source, table)]
        nameless = sum(w.times for w in lines if w.source is None and w.stage is None)
        why = missing.get(WRITES) or unplaced
        wrote = ("Yes", f"from other tables, {window}") if sources else \
            ("Yes", f"{nameless} time{'' if nameless == 1 else 's'}, and nothing says from where") if nameless else \
            ("Not checked", why) if why else ("No", window)
        stages = sorted({"a personal location" if w.stage.personal or self.patterns.found_in(w.stage.label) else self.safe(w.stage.label)
                         for w in lines if w.stage is not None})
        question, answer, said = load
        why = missing.get(LOADS) or missing.get(WRITES) or unplaced or wh.load_problem
        if stages:
            more = f" and {len(stages) - MAX_BUILDERS} more" if len(stages) > MAX_BUILDERS else ""
            load = (question, "Yes", f"stage {', '.join(stages[:MAX_BUILDERS])}{more}")
        elif answer != "Yes":
            load = (question, "Not checked", why) if why else (question, "No", window)
        return wrote, load

    def _loaded_file(self, wh: Warehouse, file: str, schema: str, name: str) -> str:
        if self.patterns.found_in(file):
            return self.graph.add(Node(f"personal:{wh.name}:{schema.lower()}.{name.lower()}", "file", PERSONAL,
                                       (End(BROKEN_END, f"loaded from {PERSONAL}", "personal"),), personal=True))
        folder, _, base = file.replace("\\", "/").rpartition("/")
        key = f"file:{wh.name}:{self._hash(folder) + ':' if folder else ''}{base.lower()}"
        shown = self.safe(base)
        self.graph.add(Node(key, "loaded file", shown, (End(RECORDED, f"a load record says {shown} was loaded"),),
                            fingerprint(["loaded file", wh.name, base.lower()])))
        entry = self.declared_for(None, loaded_file=base, warehouse=wh.name)
        if entry is not None:
            self.declare(entry, key)                                     # shown behind the file; the record is the evidence
        return key

    @staticmethod
    def _hash(text: str) -> str:
        return sha256_text(text.replace("\\", "/").strip("/").lower())[len("sha256:"):][:12]

    def dbt(self, wh: Warehouse, uid: str, source: str | None = None) -> str:
        """One dbt item and everything it is built from."""
        def key_of(u: str) -> str:
            return self._dbt_key(wh, u)
        waiting, start = [uid], key_of(uid)
        done: set[str] = set()
        while waiting:
            one = waiting.pop()
            if one in done:
                continue
            done.add(one)
            key, node = key_of(one), wh.nodes.get(one)
            if node is None:
                self.graph.add(Node(key, "dbt item", self.safe(one),
                                    (End(UNKNOWN_END, f"the dbt manifest names {self.safe(one)} but doesn't describe it"),)))
                continue
            kind = node["resource_type"]
            schema = str(node.get("schema") or "")
            name = str(node.get("identifier") or node.get("alias") or node.get("name"))
            shown = f"{self.safe(schema + '.' + name)} in {wh.label}"
            checksum = (node.get("checksum") or {}).get("checksum") if isinstance(node.get("checksum"), dict) else None
            self.graph.add(Node(key, DBT_KINDS[kind], shown, fingerprint=fingerprint(["dbt", one, checksum]),
                                source=source if one == uid else None))
            if wh.read is not None and kind != "source" and (node.get("config") or {}).get("materialized") != "ephemeral":
                self._dbt_built[key] = (wh, one)
            above = [u for u in ((node.get("depends_on") or {}).get("nodes") or []) if isinstance(u, str)]
            if kind == "source":
                self._loaded(wh, key, schema, name, shown, None, "dbt reads it as a source, and no load record fills it",
                             self._database_of(wh, node))
            elif kind == "seed":
                self.graph.end(key, End(RECORDED, f"a dbt seed: {self.safe(name)} is a file kept with the dbt project"))
            elif not above:
                self.graph.end(key, End(BROKEN_END, f"reached {shown}; the dbt {kind} names nothing it is built from", "table"))
            for u in above:
                self.graph.link(key_of(u), key, "builds", BY_RECORD, "dbt manifest")
                waiting.append(u)
        return start

    @staticmethod
    def _database_of(wh: Warehouse, node: dict) -> str:
        """The database a dbt source is in. Its name differs from machine to machine, so one the reader doesn't read is the main one."""
        named = str(node.get("database") or "")
        return "" if not wh.databases else named if named.lower() in (d.lower() for d in wh.databases) else wh.databases[0]

    # ---- one source of one Power BI table
    def origin(self, o: m_source.Origin, table_key: str, other_model=None) -> tuple[str | None, End | None]:
        """(the node it comes from, None) or (None, how the branch ends at the table itself). other_model: how a query on
        another model is followed, when it isn't one of the model folders (lineage_service: a scanned model)."""
        if o.kind == m_source.ENTERED:
            return None, End(TYPED, o.reason or "typed in")
        if any(self.patterns.found_in(t) for t in o.texts):
            return self._personal(table_key), None
        if o.kind == m_source.UNKNOWN:
            return None, End(UNKNOWN_END, self.safe(o.reason or "its source couldn't be worked out"))
        details = {k: v for k, v in (("server", o.server), ("database", o.database), ("url", o.url), ("path", o.path)) if v}
        ref = source_of({"datasourceType": o.type, "connectionDetails": details}, self.patterns)
        if ref.restricted:
            return self._personal(table_key), None
        if o.kind == m_source.MODEL:
            return (other_model or self._model)(o, ref)
        if o.kind == m_source.DATABASE:
            return self._database(o, ref)
        if o.kind == m_source.FILE:
            return self._file(o, ref, table_key)
        host = self.safe(ref.host or "(no address)")
        key = f"web:{ref.host}:{self._hash(ref.path or '/')}"
        self.graph.add(Node(key, "web", host, fingerprint=fingerprint(["web", ref.host, ref.path]),
                            source=self.source_label(ref, o.type)))
        entry = self.declared_for(ref)
        if entry is not None:
            self.declare(entry, key)
        else:
            self.graph.end(key, End(BROKEN_END, f"a web address on {host} that nobody declared", "web"))
        return key, None

    def _personal(self, table_key: str) -> str:
        return self.graph.add(Node(f"personal:{table_key}", "personal location", PERSONAL,
                                   (End(BROKEN_END, f"it comes from {PERSONAL}", "personal"),), personal=True))

    def _database(self, o: m_source.Origin, ref: SourceRef) -> tuple[str | None, End | None]:
        if not o.schema:
            return None, End(UNKNOWN_END, f"the query names the table {self.safe(o.name or '')} without its schema")
        found = self._by_address(ref, o.type, o.schema, o.name or "", o.database)
        self._drain()
        return found

    def _by_address(self, ref: SourceRef, raw_type: str, schema: str, name: str,
                    database: str | None) -> tuple[str | None, End | None]:
        """A table by its server and database: in one of the configured warehouses, or in one nothing reads."""
        label = self.source_label(ref, raw_type)
        found = [w for w in self.warehouses if any(matches(ref, s) for s in w.sources)]
        if len(found) > 1:
            return None, End(UNKNOWN_END, "its database matches more than one warehouse in settings: "
                                          + ", ".join(sorted(w.label for w in found)))
        if found:
            return self._relation(found[0], schema, name, ref, label, database), None
        shown = f"{self.safe(schema + '.' + name)} in a {label} warehouse"
        key = f"wh:?{self._hash(ref.key)}:{schema.lower()}.{name.lower()}"
        self.graph.add(Node(key, "warehouse table", shown, fingerprint=fingerprint([ref.key, schema.lower(), name.lower()]),
                            source=label))
        self.looked[key] = self._what_built(None)
        entry = self.declared_for(ref, schema=schema, table=name)
        if entry is not None:
            self.declare(entry, key)
        else:
            self.graph.end(key, End(UNKNOWN_END, f"reached {shown}; no reader for that warehouse (none in lineage.warehouses "
                                                 "matches it)", "reader"))
        return key, None

    def _file(self, o: m_source.Origin, ref: SourceRef, table_key: str) -> tuple[str | None, End | None]:
        path = (o.path or "").replace("\\", "/").lower()
        exported = {(w.name, file, relation): w for w in self.warehouses for file, relation in w.exports
                    if path == file or path.endswith("/" + file)}
        base = o.name or "(folder)"
        if len(exported) > 1:
            return None, End(UNKNOWN_END, f"{len(exported)} export records match the file {self.safe(base)}")
        if exported:
            (_, file, (schema, mart)), wh = next(iter(exported.items()))
            key = self.graph.add(Node(f"file:{wh.name}:{file}", "exported file", self.safe(base),
                                      fingerprint=fingerprint(["exported file", wh.name, file]),
                                      source=self.source_label(ref, o.type)))
            self.graph.link(self.relation(wh, schema, mart), key, "exports", BY_RECORD, "export records")
            return key, None
        if ref.personal:                                                 # a local drive: only that computer has it
            return self._personal(table_key), None
        folder = path.rpartition("/")[0]
        key = f"file:{self._hash(folder)}:{base.lower()}"
        self.graph.add(Node(key, "file", self.safe(base), fingerprint=fingerprint(["file", path]),
                            source=self.source_label(ref, o.type)))
        entry = self.declared_for(ref)
        problems = sorted(w.export_problem for w in self.warehouses if w.export_problem)
        if entry is not None:
            self.declare(entry, key)
        elif problems:
            self.graph.end(key, End(UNKNOWN_END, f"the file {self.safe(base)}; {problems[0]}"))
        else:
            self.graph.end(key, End(BROKEN_END, f"the file {self.safe(base)}, which no record names and nobody declared", "file"))
        return key, None

    # ---- another model
    def _model(self, o: m_source.Origin, ref: SourceRef) -> tuple[str | None, End | None]:
        name = self.safe(o.database or "(not named)")
        found = self.by_key.get(model_key(o.database), []) if o.database else []
        if len(found) != 1:
            entry = self.declared_for(ref)
            if not found and entry is not None:
                key = self.graph.add(Node(f"model:{self._hash(ref.key)}", "Power BI model", name,
                                          source=self.source_label(ref, o.type)))
                self.declare(entry, key)
                return key, None
            return None, End(UNKNOWN_END, f"it reads the model {name}, " + (
                "a name more than one model folder has" if found else "which isn't one of the model folders in settings"), "model")
        if o.reason:
            return None, End(UNKNOWN_END, f"it reads the model {name}: {self.safe(o.reason)}")
        model = found[0]
        used, why = ({o.name}, None) if o.name else self.tables_used(model, [o.dax or ""])
        tables = {t.name.lower(): t for t in model.tables}
        if why or not used or any(u.lower() not in tables for u in used):
            return None, End(UNKNOWN_END, f"it reads the model {name}, but which of its tables couldn't be worked out")
        key = self.graph.add(Node(f"query:{model.key}:{self._hash(o.name or o.dax or '')}", "query on another model",
                                  f"the model {name}", source=self.source_label(ref, o.type)))
        for u in sorted(used):
            self.graph.link(self.table_key(tables[u.lower()]), key, "reads", BY_QUERY, "query")
        return key, None

    # ---- a formula's tables
    @staticmethod
    def tables_used(model: Model, formulas: list[str], every_name: bool = False) -> tuple[set[str], str | None]:
        """(names of the model's tables the DAX uses, measures and calculated columns followed; why it couldn't be worked out).
        Never the formula. every_name: a [name] that is no measure, column or name made in the formula is a reason too."""
        tables = {t.name.lower(): t.name for t in model.tables}
        measures = {m.name.lower(): m for m in model.measures}
        columns: dict[str, list] = {}
        for c in model.columns:
            columns.setdefault(c.name.lower(), []).append(c)
        used: set[str] = set()
        waiting, seen = list(formulas), set()
        while waiting:
            try:
                toks = dax_tokens(waiting.pop())
            except DaxUnreadable:
                return used, "its formula couldn't be read"
            made = {text.lower() for kind, text in toks if kind == "S"}
            for i, (kind, text) in enumerate(toks):
                after = toks[i + 1] if i + 1 < len(toks) else ("", "")
                before = toks[i - 1] if i else ("", "")
                if kind == "T":
                    if text.lower() not in tables:
                        return used, "its formula names a table the model doesn't have"
                    used.add(tables[text.lower()])
                elif kind == "I" and after != ("P", "(") and text.lower() in tables:
                    used.add(tables[text.lower()])
                elif kind == "C":
                    of_table = before[1].lower() if before[0] in ("T", "I") and before[1].lower() in tables else None
                    measure = measures.get(text.lower())
                    found = [c for c in columns.get(text.lower(), ()) if of_table in (None, c.table.lower())]
                    if measure is not None and (of_table is None or not found):       # Table[Measure] is allowed too
                        found = [measure]
                    elif not found and every_name and text.lower() not in made:
                        return used, "its formula names something the model doesn't have"
                    for item in found:
                        key = (item is measure, item.table.lower(), text.lower())
                        if (item is measure or item.calculated) and key not in seen:
                            seen.add(key)
                            if not item.expression:
                                return used, "a formula it uses isn't there to read"
                            waiting.append(item.expression)
        return used, None

    # ---- one Power BI table
    def table(self, model: Model, t: Table) -> None:
        key = self.table_key(t)
        self.graph.add(Node(key, PBI_TABLE, f"{self.model_name(model)} / {self.safe(t.name)}", fingerprint=t.fingerprint,
                            native=any(o.native for o in t.origins)))
        if t.kind == CALC_GROUP:
            self.graph.end(key, End(TYPED, "a calculation group"))
        elif t.kind == CALCULATED_TABLE:
            used, why = self.tables_used(model, list(t.expressions)) if t.expressions else (set(), "it has no formula")
            by_name = {x.name: x for x in model.tables}
            for name in sorted(used):
                self.graph.link(self.table_key(by_name[name]), key, "calculated from", BY_QUERY, "formula")
            if why:
                self.graph.end(key, End(UNKNOWN_END, why))
            elif not used:
                self.graph.end(key, End(TYPED, "calculated from nothing else in the model"))
        elif not t.origins:
            self.graph.end(key, End(UNKNOWN_END, self.safe(t.source.reason or "the table has no source")))
        for o in t.origins:
            node, end = self.origin(o, key)
            if node is not None:
                self.graph.link(node, key, "reads", BY_QUERY, "query")
            if end is not None:
                self.graph.end(key, end)
        if t.source_restricted:                                          # a person inside its query, wherever it sits
            self.graph.add(replace(self.graph.nodes[key], personal=True))

    def model_name(self, model: Model) -> str:
        name = model.folder.name
        return self.safe(name[:-len(".SemanticModel")] if name.lower().endswith(".semanticmodel") else name)


def build(project: Project, now: dt.datetime | None = None) -> Built:
    """Read everything the settings name and build the graph. now: how old a saved warehouse read is. Raises SettingsError on a
    broken setting."""
    from .service_scan import identity_patterns_for
    block = load_setting(project, "lineage")
    plan = models_from_settings(project)
    if not block["enabled"]:
        return Built(Graph(), [], {}, {}, [], {}, plan.adapter, "lineage.enabled is false")
    extra = [] if plan.adapter == "none" else [(f, resolve_folder(project, f)) for f in block["extra_folders"]]
    folders = plan.folders + extra
    patterns = identity_patterns_for(project)
    max_depth = load_setting(project, "model_checks.lineage.max_reference_depth")
    models = [read_model(c, f, plan.max_bytes, patterns, max_depth=max_depth, ending_rule=plan.ending_rule) for c, f in folders]
    builder = _Builder(project, block, patterns, models, max_depth, now)
    reads = {w.name: w.read.read_at for w in builder.warehouses if w.read is not None}
    if not folders:
        return Built(builder.graph, [], {}, {}, sorted(n for w in builder.warehouses for n in w.notes), {}, plan.adapter,
                     plan.problem, builder=builder, reads=reads)
    problems: dict[str, str] = {}
    for model in models:
        if len(builder.by_key[model.key]) > 1:
            problems[model.key] = "two model folders have this name, so their tables can't be told apart"
        elif model.problem:
            problems[model.key] = ("the model couldn't be read (reason not shown: a person is inside it)"
                                   if patterns.found_in(model.problem) else f"the model couldn't be read: {model.problem}")
        else:
            for t in model.tables:
                builder.table(model, t)
    builder.settle()
    inputs = {f"{w.name}: {rel}": at for w in builder.warehouses for rel, at in w.inputs.items()}
    notes = sorted(n for w in builder.warehouses for n in w.notes)
    return Built(builder.graph, [(builder.model_name(m), m) for m in models],
                 {m.key: plan.entries.get(c) or {} for (c, _), m in zip(folders, models)}, problems, notes, inputs, plan.adapter,
                 keys={(m.key, t.name): builder.table_key(t) for m in models if m.key not in problems for t in m.tables},
                 builder=builder, reads=reads)
