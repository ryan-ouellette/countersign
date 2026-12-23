"""A Power BI semantic model read from its PBIP files (Connectors C5, R-047): tables, columns, measures, descriptions,
display folders, summarize settings, relationships, each table's own source, synonyms, roles and AI instructions.

    models_from_settings(project)  the configured models (adapters.model_source, model_source.folders), or the reason
                                   none are read (adapter none, no folders): ReadPlan
    read_model(folder, ...)        one model folder -> Model. Opens files only through model_files.read_model_file.
    counts(model)                  the numbers the read command prints

What is kept, for the checks now and for C6 (drafting) and C7 (write-back) later: each table, column and measure with a
stable key (pbi:<model>:<kind>:<table>[:<item>]), its lineageTag, the file and lines it sits on (and its /// description
lines), and a fingerprint of its definition. Partition M text is never kept, only its fingerprint and the source worked
out from it (m_source.py); entered data is never decoded.

Identities (R-037): every text value kept is checked against the identity patterns (service_scan.identity_patterns_for:
the built-in ones plus the organization's); a match restricts the whole value. RLS filter text and role members are
always restricted. A restricted value is never printed or saved; output says where it sat (for example "partition
Targets"), and a restricted name shows as "(name not shown)".

No network, no data library, nothing from the AI side, never the ledger (decision N11).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import m_source, metric_link
from .fingerprint import fingerprint, sha256_text
from .metric_ending import EndingRule, rule_from
from .model_files import MODEL_BIM, PBIM, PLATFORM, ModelFileRefused, read_model_file, walk
from .model_write_log import endings_written
from .project import Project
from .tmdl import Node, TmdlError, parse, parse_name, unquote

SUFFIX = ".SemanticModel"
HIDDEN_NAME = "(name not shown)"
POWER_QUERY = "Power Query"
CALCULATED_TABLE = "calculated"
ENTERED = "entered data"
CALC_GROUP = "calculation group"
NO_PARTITION = "no partition"
TABLE_KINDS = (POWER_QUERY, CALCULATED_TABLE, ENTERED, CALC_GROUP, NO_PARTITION)
NUMERIC_TYPES = ("int64", "double", "decimal")
COPILOT_INSTRUCTIONS = "Copilot/Instructions/instructions.md"
COPILOT_SCHEMA = "Copilot/schema.json"
COPILOT_ANSWERS = "Copilot/VerifiedAnswers/definitions/"
IGNORED_TERM_STATES = ("generated", "suggested", "deleted")   # not synonyms a person chose (to confirm on a real model)


@dataclass(frozen=True)
class Place:
    file: str                                   # relative to the model folder
    line: int
    end_line: int
    description_lines: tuple[int, int] | None   # where the /// block is (None: none yet; it would go above line)


def is_date_only(format_string: str | None) -> bool:
    """True for "Long Date", "Short Date" and custom formats made only of days, months and years (yyyy-mm-dd). "General
    Date" shows a time too. Anything unclear is False."""
    text = (format_string or "").strip().lower()
    if text in ("long date", "medium date", "short date"):
        return True
    letters = re.sub(r"[^a-z]", "", re.sub(r'"[^"]*"|\\.', "", text))
    return bool(letters) and set(letters) <= set("dmy") and bool(set(letters) & set("dy"))


@dataclass
class Column:
    table: str
    name: str
    key: str
    data_type: str | None
    summarize_by: str | None                    # None: not set in the file
    hidden: bool
    display_folder: str | None
    description: str | None
    calculated: bool
    lineage_tag: str | None
    place: Place
    fingerprint: str = ""
    synonyms: tuple[str, ...] = ()
    expression: str | None = None               # DAX of a calculated column: confidential, never printed
    format_string: str | None = None            # only for holds_dates_only; not in the fingerprint, as it never was

    @property
    def holds_dates_only(self) -> bool:
        """A dateTime column whose format shows a date and no time of day."""
        return (self.data_type or "").lower() == "datetime" and is_date_only(self.format_string)

    @property
    def numeric(self) -> bool:
        return (self.data_type or "").lower() in NUMERIC_TYPES


@dataclass
class Measure:
    table: str
    name: str
    key: str
    expression: str | None                      # DAX: confidential, never printed
    description: str | None                     # without its metric ending (C8c): what a person signs
    display_folder: str | None
    format_string: str | None
    hidden: bool
    lineage_tag: str | None
    place: Place
    fingerprint: str = ""
    synonyms: tuple[str, ...] = ()
    metric_link: dict | None = None             # its Countersign_MetricLink annotation (C8a): in no fingerprint
    link_problem: str | None = None             # why that annotation can't be read (the link is then not checked)
    ending: str | None = None                   # the metric ending under its description (C8c): never signed, never sent to AI
    full_description: str | None = None         # the description and the ending, as the file holds them: only for the writer


@dataclass
class Table:
    name: str
    key: str
    kind: str                                   # one of TABLE_KINDS
    description: str | None
    hidden: bool
    lineage_tag: str | None
    place: Place
    source: m_source.Source
    source_restricted: bool = False             # a person is inside its source (path, address, query text)
    m_fingerprints: tuple[str, ...] = ()        # fingerprints of its partitions' M text (the text isn't kept)
    origins: tuple[m_source.Origin, ...] = ()   # every source of every partition (L1); in no fingerprint, and empty for
                                                # calculated tables. Addresses are confidential: never printed from here
    expressions: tuple[str, ...] = ()           # a calculated table's DAX (L1): read for the tables it uses, never shown
    automatic: bool = False                     # one of Desktop's own auto date/time tables (L1)
    columns: list[Column] = field(default_factory=list)
    measures: list[Measure] = field(default_factory=list)
    fingerprint: str = ""
    synonyms: tuple[str, ...] = ()


@dataclass(frozen=True)
class Restricted:
    where: str                                  # "partition Targets", "role Region Managers": never the value
    why: tuple[str, ...]                        # identity pattern names, or "RLS filter", "role member"


@dataclass
class Copilot:
    instructions_chars: int | None = None       # None: no instructions file
    schema: bool = False
    verified_answers: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def present(self) -> bool:
        return self.instructions_chars is not None or self.schema or self.verified_answers > 0


@dataclass
class Model:
    configured: str                             # the folder as written in organization.yml
    folder: Path
    key: str
    name: str
    problem: str | None = None                  # the whole model is not checked, and why
    logical_id: str | None = None
    pbism_version: str | None = None
    files_read: list[str] = field(default_factory=list)
    not_checked: list[tuple[str, str]] = field(default_factory=list)   # (file, reason)
    left_alone: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    relationships: list[tuple[str, str, str, str]] = field(default_factory=list)   # from table, column, to table, column
    expressions: dict[str, str] = field(default_factory=dict)          # name -> "parameter" or "query"
    roles: list[tuple[str, int]] = field(default_factory=list)         # name, table permissions
    cultures: list[str] = field(default_factory=list)
    synonym_problems: list[str] = field(default_factory=list)
    copilot: Copilot = field(default_factory=Copilot)
    restricted: list[Restricted] = field(default_factory=list)
    restricted_names: set[str] = field(default_factory=set)            # names with a person inside: never shown
    content_fingerprint: str = ""
    ending_rule: EndingRule = EndingRule()                             # what a metric ending looks like (catalog.ending)

    @property
    def columns(self) -> list[Column]:
        return [c for t in self.tables for c in t.columns]

    @property
    def measures(self) -> list[Measure]:
        return [m for t in self.tables for m in t.measures]

    def shown(self, name: str) -> str:
        """A name safe to print: the name, or "(name not shown)" when a person is inside it."""
        return HIDDEN_NAME if name in self.restricted_names else name


# ---------------------------------------------------------------- the configured models

@dataclass
class ReadPlan:
    adapter: str
    folders: list[tuple[str, Path]]             # (as configured, resolved)
    max_bytes: int
    problem: str | None = None                  # why no model is read at all (not checked)
    entries: dict[str, dict] = field(default_factory=dict)   # folder as configured -> its entry (settings.model_entry):
                                                # sensitivity, lowered_because, owner (C6)
    ending_rule: EndingRule = EndingRule()      # what a metric ending looks like (catalog.ending, C8c)


def resolve_folder(project: Project, configured: str) -> Path:
    path = Path(configured)
    return path if path.is_absolute() or configured.startswith("\\\\") else project.root / configured


def models_from_settings(project: Project) -> ReadPlan:
    """Which model folders to read. Raises SettingsError on a broken setting (nothing falls back)."""
    from .settings import load_setting
    adapter = load_setting(project, "adapters.model_source")
    block = load_setting(project, "model_source")
    max_bytes = int(block["max_file_kb"]) * 1024
    if adapter == "none":
        return ReadPlan(adapter, [], max_bytes, "adapters.model_source is none: no Power BI model files are read")
    from .settings import model_entry
    entries = [model_entry(e) for e in block["folders"]]
    folders = [(e["folder"], resolve_folder(project, e["folder"])) for e in entries]
    if not folders:
        return ReadPlan(adapter, [], max_bytes, "model_source.folders is empty: add a *.SemanticModel folder")
    return ReadPlan(adapter, folders, max_bytes, entries={e["folder"]: e for e in entries},
                    ending_rule=rule_from(load_setting(project, "catalog"), endings_written(project)))


# ---------------------------------------------------------------- reading one model

def model_key(folder_name: str) -> str:
    base = folder_name[:-len(SUFFIX)] if folder_name.lower().endswith(SUFFIX.lower()) else folder_name
    return "-".join(base.lower().split())


def _flag(node: Node, name: str) -> bool:
    value = node.prop(name)
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _text(node: Node, name: str) -> str | None:
    value = node.prop(name)
    return unquote(value) if isinstance(value, str) and value.strip() else None


def _place(node: Node) -> Place:
    return Place(node.file, node.line, node.end_line, node.description_lines)


def _column_ref(value: str, file: str, line: int) -> tuple[str, str] | None:
    """'Sales Table'.'Customer ID' or Sales.CustomerID -> (table, column)."""
    value = value.strip()
    try:
        if value.startswith("'"):
            table, rest = parse_name(value, file, line)
        elif "." in value:
            table, rest = value.split(".", 1)
            rest = "." + rest
        else:
            return None
        if not rest.startswith("."):
            return None
        column, after = parse_name(rest[1:], file, line)
        return (table, column) if not after.strip() else None
    except TmdlError:
        return None


def read_model(configured: str, folder: Path, max_bytes: int, patterns, max_depth: int = 5,
               instead: dict[str, str] | None = None, ending_rule: EndingRule = EndingRule()) -> Model:
    """One PBIP semantic model folder. Problems are recorded on the Model (not checked), never raised. instead: the text to
    read in place of some files (C7 checks what it is about to write this way, before anything is written). ending_rule: what
    to split off a measure's description as its metric ending (the plan's, from catalog.ending)."""
    model = Model(configured, folder, model_key(folder.name), folder.name, ending_rule=ending_rule)
    from .model_files import is_link
    if is_link(folder):
        model.problem = f"the folder is a link, which isn't followed: {configured}"
        return model
    if not folder.is_dir():
        model.problem = f"folder not found: {configured}"
        return model
    listing = walk(folder)
    model.left_alone, model.links = listing.left_alone, listing.links
    has_definition = any(f.lower().startswith("definition/") for f in listing.files)
    if listing.model_bim and not has_definition:
        model.problem = (f"this model is saved as {MODEL_BIM} (TMSL), which Countersign doesn't read: in Power BI Desktop, "
                         "turn on the TMDL format and save again")
        return model
    if PBIM not in [f.lower() for f in listing.files]:
        model.problem = f"not a PBIP semantic model folder: {PBIM} is missing"
        return model
    if not has_definition:
        model.problem = "the definition/ folder has no .tmdl files"
        return model

    def read(rel: str) -> str | None:
        try:
            text = instead[rel] if instead and rel in instead else read_model_file(folder, rel, max_bytes)
        except ModelFileRefused as e:
            model.not_checked.append((rel, str(e)))
            return None
        model.files_read.append(rel)
        return text

    for rel in listing.links:
        model.not_checked.append((rel, f"{rel}: a link isn't followed"))

    pbism = read(next(f for f in listing.files if f.lower() == PBIM))
    if pbism is not None:
        try:
            model.pbism_version = str((json.loads(pbism) or {}).get("version") or "") or None
        except (json.JSONDecodeError, AttributeError):
            model.not_checked.append((PBIM, f"{PBIM}: not valid JSON"))
    platform_file = next((f for f in listing.files if f.lower() == PLATFORM), None)
    if platform_file:
        platform = read(platform_file)
        try:
            data = json.loads(platform) if platform else {}
            model.logical_id = ((data.get("config") or {}).get("logicalId")) or None
            model.name = ((data.get("metadata") or {}).get("displayName")) or model.name
        except (json.JSONDecodeError, AttributeError):
            model.not_checked.append((PLATFORM, f"{PLATFORM}: not valid JSON"))

    nodes: list[Node] = []
    for rel in [f for f in listing.files if f.lower().endswith(".tmdl")]:
        text = read(rel)
        if text is None:
            continue
        try:
            nodes += parse(text, rel)
        except TmdlError as e:
            model.files_read.remove(rel)
            model.not_checked.append((rel, str(e)))

    _build(model, nodes, patterns, max_depth)
    _copilot(model, listing.files, read, patterns)
    model.content_fingerprint = _content_fingerprint(model)
    return model


def _check(model: Model, where: str, text: str | None, patterns) -> bool:
    """Record a restricted value when an identity pattern matches; True when it did."""
    if not text:
        return False
    found = patterns.found_in(text)
    if found:
        model.restricted.append(Restricted(where, found))
        return True
    return False


def _name(model: Model, kind: str, name: str, patterns) -> None:
    if patterns.found_in(name):
        model.restricted_names.add(name)
        model.restricted.append(Restricted(f"{kind} name", patterns.found_in(name)))


def _build(model: Model, nodes: list[Node], patterns, max_depth: int = 5) -> None:
    tables = [n for n in nodes if n.kind == "table" and n.name]
    expressions = [n for n in nodes if n.kind == "expression" and n.name]

    # shared expressions and parameters
    params: dict[str, str] = {}
    queries: dict[str, str] = {}
    for e in expressions:
        _name(model, "expression", e.name, patterns)
        text = e.value or ""
        value = m_source.parameter_value(text)
        if value is not None:
            params[e.name] = value
            model.expressions[e.name] = "parameter"
        else:
            queries[e.name] = text
            model.expressions[e.name] = "query"
        _check(model, f"expression {model.shown(e.name)}", text, patterns)
        _check(model, f"expression {model.shown(e.name)} description", e.description, patterns)
    for t in tables:
        for p in t.child("partition"):
            if (p.value or "").strip().lower() == "m" and isinstance(p.prop("source"), str):
                queries.setdefault(t.name, p.prop("source"))

    for node in tables:
        _name(model, "table", node.name, patterns)
        model.tables.append(_table(model, node, queries, params, patterns, max_depth))

    # relationships
    for r in (n for n in nodes if n.kind == "relationship"):
        start, end = r.prop("fromColumn"), r.prop("toColumn")
        a = _column_ref(start, r.file, r.line) if isinstance(start, str) else None
        b = _column_ref(end, r.file, r.line) if isinstance(end, str) else None
        if a and b:
            model.relationships.append((a[0], a[1], b[0], b[1]))
        else:
            model.not_checked.append((r.file, f"{r.file} line {r.line}: a relationship without readable columns"))

    # roles: filter text and members are always restricted
    for role in (n for n in nodes if n.kind == "role" and n.name):
        _name(model, "role", role.name, patterns)
        permissions = role.child("tablePermission")
        model.roles.append((role.name, len(permissions)))
        if any(p.value for p in permissions):
            model.restricted.append(Restricted(f"role {model.shown(role.name)}", ("RLS filter",)))
        if role.child("member"):
            model.restricted.append(Restricted(f"role {model.shown(role.name)} members", ("role member",)))
        _check(model, f"role {model.shown(role.name)} description", role.description, patterns)

    _synonyms(model, nodes, patterns)
    for t in model.tables:
        t.fingerprint = _table_fingerprint(t)
        for c in t.columns:
            c.fingerprint = fingerprint(_column_definition(c))
        for m in t.measures:
            m.fingerprint = fingerprint(_measure_definition(m))


AUTOMATIC_DATE_TABLES = ("__PBI_TemplateDateTable", "__PBI_LocalDateTable")      # Desktop's marks on the tables it makes


def _origins(partitions: list[Node], name: str, queries: dict[str, str], params: dict[str, str],
             max_depth: int) -> tuple[m_source.Origin, ...]:
    """Every source of every partition (L1). A partition that isn't Power Query is one that couldn't be worked out."""
    found: dict[m_source.Origin, None] = {}
    for p in partitions:
        text, kind = p.prop("source"), (p.value or "").strip().lower()
        shared = _text(p, "expressionSource") or next((_text(c, "expressionSource") for c in p.child("source")
                                                       if _text(c, "expressionSource")), None)
        if kind == "m" and isinstance(text, str):
            for origin in m_source.sources_of(text, queries, params, max_depth, _seen=(name,)):
                found[origin] = None
        elif kind == "entity" and shared in queries:
            holder = next((n for n in (p, *p.child("source")) if _text(n, "entityName")), p)
            for origin in m_source.entity_source(queries[shared], _text(holder, "entityName") or name,
                                                 _text(holder, "schemaName"), queries, params, max_depth):
                found[origin] = None
        else:
            found[m_source.Origin(m_source.UNKNOWN, reason="the partition's source isn't Power Query (M) text")] = None
    return tuple(found)


def _table(model: Model, node: Node, queries: dict[str, str], params: dict[str, str], patterns,
           max_depth: int = 5) -> Table:
    name = node.name
    shown = model.shown(name)
    partitions = node.child("partition")
    m_texts = [p.prop("source") for p in partitions if isinstance(p.prop("source"), str)]
    kinds = [(p.value or "").strip().lower() for p in partitions]
    if node.child("calculationGroup") or "calculationgroup" in kinds:
        kind, source = CALC_GROUP, m_source.Source(m_source.CALCULATED)
    elif "calculated" in kinds:
        kind, source = CALCULATED_TABLE, m_source.Source(m_source.CALCULATED)
    elif not partitions:
        kind, source = NO_PARTITION, m_source.Source(m_source.UNKNOWN, reason="the table has no partition")
    else:
        texts = [p.prop("source") for p in partitions if (p.value or "").strip().lower() == "m"]
        if not texts or not all(isinstance(t, str) for t in texts):
            kind = POWER_QUERY
            source = m_source.Source(m_source.UNKNOWN, reason="the partition's source isn't Power Query (M) text")
        else:
            source = m_source.source_of(texts[0], queries, params, max_depth, _seen=(name,))
            kind = ENTERED if source.kind == m_source.ENTERED else POWER_QUERY
            for extra in texts[1:]:                     # more than one partition: every one must agree
                other = m_source.source_of(extra, queries, params, max_depth, _seen=(name,))
                if (other.kind, other.objects) != (source.kind, source.objects):
                    source = m_source.Source(m_source.UNKNOWN, reason="its partitions read different sources")
                    break
    origins = _origins(partitions, name, queries, params, max_depth) if kind in (POWER_QUERY, ENTERED) else ()
    restricted = False
    if source.kind != m_source.ENTERED:                 # entered data's text is never looked at
        for text in m_texts:
            restricted |= _check(model, f"partition {shown}", text, patterns)
        if not restricted:
            for address in source.addresses + source.objects:
                if _check(model, f"partition {shown} source", address, patterns):
                    restricted = True
                    break
    _check(model, f"table {shown} description", node.description, patterns)
    table = Table(name, f"pbi:{model.key}:table:{name}", kind, node.description, _flag(node, "isHidden"),
                  _text(node, "lineageTag"), _place(node), source, restricted,
                  tuple(sha256_text(t) for t in m_texts), origins,
                  tuple(t for t in m_texts if isinstance(t, str)) if kind == CALCULATED_TABLE else (),
                  any(a.name in AUTOMATIC_DATE_TABLES for a in node.child("annotation")))

    for c in node.child("column"):
        if not c.name:
            continue
        _name(model, "column", c.name, patterns)
        column = Column(name, c.name, f"pbi:{model.key}:column:{name}:{c.name}",
                        (_text(c, "dataType") or "").lower() or None,
                        (_text(c, "summarizeBy") or None), _flag(c, "isHidden"), _text(c, "displayFolder"),
                        c.description, bool(c.value) or (_text(c, "type") or "").lower() == "calculated",
                        _text(c, "lineageTag"), _place(c), expression=c.value)
        column.format_string = _text(c, "formatString")
        where = f"column {shown}[{model.shown(c.name)}]"
        _check(model, f"{where} description", c.description, patterns)
        _check(model, f"{where} expression", c.value, patterns)
        _check(model, f"{where} display folder", column.display_folder, patterns)
        table.columns.append(column)
    for m in node.child("measure"):
        if not m.name:
            continue
        _name(model, "measure", m.name, patterns)
        body, ending = model.ending_rule.split(m.description)
        measure = Measure(name, m.name, f"pbi:{model.key}:measure:{name}:{m.name}", m.value, body,
                          _text(m, "displayFolder"), _text(m, "formatString"), _flag(m, "isHidden"),
                          _text(m, "lineageTag"), _place(m), ending=ending, full_description=m.description)
        where = f"measure {shown}[{model.shown(m.name)}]"
        _check(model, f"{where} description", m.description, patterns)
        _check(model, f"{where} expression", m.value, patterns)
        _check(model, f"{where} display folder", measure.display_folder, patterns)
        measure.metric_link, measure.link_problem = metric_link_of(m)
        if measure.metric_link and _check(model, f"{where} metric link", json.dumps(measure.metric_link), patterns):
            measure.metric_link, measure.link_problem = None, "a person is inside it"
        table.measures.append(measure)
    return table


LINK_ANNOTATION = "Countersign_MetricLink"
LINK_KEYS = {"v", "catalog", "metric", "id", "signed", "classification"}
_CATALOG_KEY = re.compile(r"[0-9a-f]{8}")
_SIGNED = re.compile(r"sha256:[0-9a-f]{8}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def metric_link_of(node: Node) -> tuple[dict | None, str | None]:
    """A measure's Countersign_MetricLink annotation (Connectors C8a; docs/plans/catalog.md section 5): one line of
    JSON, {"v":1,"catalog":<catalog key>,"metric":<the catalog's stable ID>,"id":<display ID>,"signed":<the
    first 8 hex characters of the link's signed fingerprint, or null>}. A supporting measure (R-057, C8c) says
    {"v":1,"classification":"supporting_measure","signed":...} instead, with no catalog, metric or ID; without a classification
    it is a business metric. Returns (link, None), (None, why it can't be read), or (None, None) when the
    measure has none. Read only, and covered by no fingerprint: adding, changing or removing it moves no signature.
    Every other annotation (Desktop's own) is left alone."""
    found = [a for a in node.child("annotation") if a.name == LINK_ANNOTATION]
    if not found:
        return None, None
    if len(found) > 1:
        return None, f"the measure has {len(found)} {LINK_ANNOTATION} annotations"
    return parse_link(found[0].value)


def parse_link(text: str | None) -> tuple[dict | None, str | None]:
    """The annotation's value: (link, None) or (None, why it can't be read)."""
    try:
        value = json.loads((text or "").strip())
    except json.JSONDecodeError:
        return None, "its value isn't JSON"
    if not isinstance(value, dict):
        return None, "its value isn't a JSON object"
    unknown = sorted(set(value) - LINK_KEYS)
    if unknown:
        return None, f"unknown key {', '.join(unknown)}"
    if value.get("v") != 1:
        return None, "v must be 1"
    kind = value.get("classification", metric_link.BUSINESS)
    if kind not in metric_link.CLASSIFICATIONS:
        return None, f"classification must be {' or '.join(metric_link.CLASSIFICATIONS)}"
    signed = value.get("signed")
    if signed is not None and (not isinstance(signed, str) or not _SIGNED.fullmatch(signed)):
        return None, "signed must be null or sha256: and 8 hex characters"
    if kind == metric_link.SUPPORTING:
        if set(value) & {"catalog", "metric", "id"}:
            return None, "a supporting measure links no metric"
        return {"classification": kind, "catalog": None, "metric": None, "id": None, "signed": signed}, None
    if not isinstance(value.get("catalog"), str) or not _CATALOG_KEY.fullmatch(value["catalog"]):
        return None, "catalog must be a catalog key (8 hex characters)"
    metric = value.get("metric")
    if not isinstance(metric, str) or not metric.strip() or len(metric) > 200 or _CONTROL.search(metric):
        return None, "metric must be the catalog's ID for the metric"
    shown = value.get("id")
    if shown is not None and (not isinstance(shown, str) or len(shown) > 200 or _CONTROL.search(shown)):
        return None, "id must be text"
    return {"classification": kind, "catalog": value["catalog"], "metric": metric, "id": shown, "signed": signed}, None


def _synonyms(model: Model, nodes: list[Node], patterns) -> None:
    """Synonyms from each culture's linguistic metadata (JSON): the terms people chose for a table, column or measure,
    not the item's own name and not terms Power BI generated or only suggested."""
    by_item: dict[tuple[str, str | None], list[str]] = {}
    for culture in (n for n in nodes if n.kind == "cultureInfo" and n.name):
        model.cultures.append(culture.name)
        raw = culture.prop("linguisticMetadata")
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            model.synonym_problems.append(f"{culture.file}: the linguistic metadata isn't JSON, so its synonyms "
                                          "aren't read")
            continue
        entities = (data or {}).get("Entities") if isinstance(data, dict) else None
        if not isinstance(entities, dict):
            continue
        for entity in entities.values():
            if not isinstance(entity, dict):
                continue
            binding = ((entity.get("Definition") or {}).get("Binding") or {})
            table = binding.get("ConceptualEntity")
            prop = binding.get("ConceptualProperty")
            if not isinstance(table, str):
                continue
            own = (prop or table).lower()
            for term in entity.get("Terms") or []:
                if not isinstance(term, dict):
                    continue
                for word, detail in term.items():
                    state = str((detail or {}).get("State", "")).lower() if isinstance(detail, dict) else ""
                    if word.lower() == own or state in IGNORED_TERM_STATES:
                        continue
                    if patterns.found_in(word):
                        model.restricted.append(Restricted(f"synonym of {model.shown(table)}", patterns.found_in(word)))
                        continue
                    by_item.setdefault((table, prop), []).append(word)
    for t in model.tables:
        t.synonyms = tuple(by_item.get((t.name, None), ()))
        for c in t.columns:
            c.synonyms = tuple(by_item.get((t.name, c.name), ()))
        for m in t.measures:
            m.synonyms = tuple(by_item.get((t.name, m.name), ()))


def _copilot(model: Model, files: list[str], read, patterns) -> None:
    lower = {f.lower(): f for f in files}
    if COPILOT_INSTRUCTIONS.lower() in lower:
        text = read(lower[COPILOT_INSTRUCTIONS.lower()])
        if text is not None:
            model.copilot.instructions_chars = len(text.strip())
            _check(model, "AI instructions", text, patterns)
    if COPILOT_SCHEMA.lower() in lower:
        text = read(lower[COPILOT_SCHEMA.lower()])
        if text is not None:
            try:
                json.loads(text)
                model.copilot.schema = True
            except json.JSONDecodeError:
                model.copilot.problems.append(f"{COPILOT_SCHEMA}: not valid JSON")
            _check(model, "AI data schema", text, patterns)
    for rel in [f for f in files if f.lower().startswith(COPILOT_ANSWERS.lower())]:
        text = read(rel)
        if text is not None:
            model.copilot.verified_answers += 1
            _check(model, "verified answer", text, patterns)


# ---------------------------------------------------------------- fingerprints

def _column_definition(c: Column) -> dict[str, Any]:
    return {"kind": "column", "table": c.table, "name": c.name, "dataType": c.data_type, "summarizeBy": c.summarize_by,
            "hidden": c.hidden, "displayFolder": c.display_folder, "description": c.description,
            "expression": c.expression, "synonyms": sorted(c.synonyms)}


def _measure_definition(m: Measure) -> dict[str, Any]:
    return {"kind": "measure", "table": m.table, "name": m.name, "expression": m.expression,
            "formatString": m.format_string, "displayFolder": m.display_folder, "hidden": m.hidden,
            "description": m.description, "synonyms": sorted(m.synonyms)}


def _table_fingerprint(t: Table) -> str:
    return fingerprint({"kind": "table", "name": t.name, "tableKind": t.kind, "description": t.description,
                        "hidden": t.hidden, "synonyms": sorted(t.synonyms),
                        "sources": list(t.m_fingerprints)})


def _content_fingerprint(model: Model) -> str:
    """One fingerprint of everything the reader kept: items, relationships, queries, roles and AI parts (not where
    the files sit on disk)."""
    endings = sorted((m.key, m.ending) for m in model.measures if m.ending)      # C8c: in no item's own fingerprint
    items = sorted([(t.key, t.fingerprint) for t in model.tables]
                   + [(c.key, c.fingerprint) for c in model.columns]
                   + [(m.key, m.fingerprint) for m in model.measures])
    return fingerprint({**({"endings": endings} if endings else {}), "items": items, "relationships": sorted(model.relationships),
                        "expressions": sorted(model.expressions.items()), "roles": sorted(model.roles),
                        "cultures": sorted(model.cultures),
                        "copilot": [model.copilot.instructions_chars, model.copilot.schema,
                                    model.copilot.verified_answers],
                        "not_checked": sorted(f for f, _ in model.not_checked)})[len("sha256:"):][:16]


# ---------------------------------------------------------------- counts

def counts(model: Model) -> dict[str, Any]:
    """The numbers the read command prints. Counts only: no names, no values."""
    columns, measures = model.columns, model.measures
    by_kind = {k: sum(1 for t in model.tables if t.kind == k) for k in TABLE_KINDS}
    sources: dict[str, int] = {}
    for t in model.tables:
        kind = t.source.kind
        sources[kind] = sources.get(kind, 0) + 1
    synonyms = sum(len(x.synonyms) for x in [*model.tables, *columns, *measures])
    return {
        "files_read": len(model.files_read), "files_not_checked": len(model.not_checked),
        "tables": len(model.tables), "tables_by_kind": by_kind,
        "columns": len(columns), "columns_visible": sum(1 for c in columns if not c.hidden),
        "columns_hidden": sum(1 for c in columns if c.hidden),
        "columns_described": sum(1 for c in columns if c.description),
        "measures": len(measures), "measures_described": sum(1 for m in measures if m.description),
        "measures_in_folders": sum(1 for m in measures if m.display_folder),
        "relationships": len(model.relationships),
        "synonyms": synonyms,
        "synonym_tables": sum(1 for t in model.tables if t.synonyms),
        "synonym_items": sum(1 for x in [*columns, *measures] if x.synonyms),
        "cultures": len(model.cultures),
        "roles": len(model.roles), "role_permissions": sum(n for _, n in model.roles),
        "expressions": len(model.expressions),
        "parameters": sum(1 for v in model.expressions.values() if v == "parameter"),
        "sources": {k: sources.get(k, 0) for k in m_source.KINDS},
        "restricted": len(model.restricted),
    }
