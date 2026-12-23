"""Power BI report files on disk (*.Report, the PBIR format), read for one thing: which model a report reads, and which of its
tables, columns and measures each page names (lineage step L1).

    read_report(configured, folder, max_bytes)     Report

Every file is opened through model_files.read_model_file, from the report allow-list there. Only names are taken: a table, and
the column, measure or hierarchy after it. A filter's value is never looked at, because it can hold a person's name; the walk
doesn't go into a literal. A page or visual that can't be read is a problem on that page, never "uses nothing". The older
single-file format (report.json beside definition.pbir) isn't read: its fields are not checked.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .model_files import ModelFileRefused, read_model_file, walk

SUFFIX = ".Report"
COLUMN, MEASURE = "column", "measure"
_FIELD_KINDS = {"Column": COLUMN, "Measure": MEASURE}
_NOT_ENTERED = {"Literal", "literal"}                     # where a value sits
_MODEL_ID = re.compile(r"semanticmodelid\s*=\s*([0-9a-fA-F-]{36})", re.I)
_MAX_DEPTH = 200


@dataclass(frozen=True, order=True)
class Field:
    table: str
    name: str
    kind: str                                              # column or measure


@dataclass
class Page:
    name: str                                              # its folder's name
    label: str                                             # what people see; raw: the caller decides what may be shown
    fields: set[Field] = field(default_factory=set)
    visuals: int = 0
    problems: list[str] = field(default_factory=list)      # fixed words, no names


@dataclass
class Report:
    configured: str
    folder: Path
    name: str
    model_path: Path | None = None                         # the model folder it reads, when it is on disk
    model_id: str | None = None                            # the Service model it reads
    problem: str | None = None                             # nothing about its fields can be said
    pages: list[Page] = field(default_factory=list)


class _Unreadable(Exception):
    pass


def _entity(node: Any, aliases: dict[str, str]) -> str | None:
    """The table a field expression starts from: {"SourceRef": {"Entity": ...}}, or {"Source": alias} inside a filter."""
    for _ in range(20):
        if not isinstance(node, dict):
            return None
        ref = node.get("SourceRef")
        if isinstance(ref, dict):
            name = ref.get("Entity") or aliases.get(str(ref.get("Source")))
            return name if isinstance(name, str) and name else None
        node = next((node[k] for k in ("Expression", "PropertyVariationSource", "Hierarchy") if k in node), None)
    return None


def _date_property(node: Any) -> str | None:
    """The column a hierarchy hangs on ({"PropertyVariationSource": {..., "Property": "Date"}})."""
    for _ in range(20):
        if not isinstance(node, dict):
            return None
        source = node.get("PropertyVariationSource")
        if isinstance(source, dict):
            return source.get("Property") if isinstance(source.get("Property"), str) else None
        node = next((node[k] for k in ("Expression", "Hierarchy") if k in node), None)
    return None


def fields_in(data: Any) -> set[Field]:
    """Every table and field a page, visual or report file names. Raises _Unreadable for a field that can't be placed."""
    found: set[Field] = set()

    def visit(node: Any, aliases: dict[str, str], depth: int) -> None:
        if depth > _MAX_DEPTH:
            raise _Unreadable
        if isinstance(node, list):
            for item in node:
                visit(item, aliases, depth + 1)
            return
        if not isinstance(node, dict):
            return
        if isinstance(node.get("From"), list):
            aliases = {**aliases, **{str(f.get("Name")): f["Entity"] for f in node["From"]
                                     if isinstance(f, dict) and isinstance(f.get("Entity"), str)}}
        for key, value in node.items():
            if key in _NOT_ENTERED:
                continue
            if key in _FIELD_KINDS and isinstance(value, dict) and "Property" in value:
                table, name = _entity(value.get("Expression"), aliases), value["Property"]
                if table is None or not isinstance(name, str):
                    raise _Unreadable
                found.add(Field(table, name, _FIELD_KINDS[key]))
            elif key == "Hierarchy" and isinstance(value, dict) and "Expression" in value:
                table = _entity(value["Expression"], aliases)
                if table is None:
                    raise _Unreadable
                found.add(Field(table, _date_property(value["Expression"]) or "", COLUMN))     # "": a hierarchy's own table
            else:
                visit(value, aliases, depth + 1)
    visit(data, {}, 0)
    return found


def read_report(configured: str, folder: Path, max_bytes: int) -> Report:
    name = folder.name[:-len(SUFFIX)] if folder.name.lower().endswith(SUFFIX.lower()) else folder.name
    report = Report(configured, folder, name)

    def load(rel: str) -> Any:
        try:
            data = json.loads(read_model_file(folder, rel, max_bytes, report=True))
        except (ModelFileRefused, OSError, ValueError, RecursionError):
            raise _Unreadable from None
        if not isinstance(data, dict):
            raise _Unreadable
        return data

    if not folder.is_dir():
        report.problem = "the report folder doesn't exist"
        return report
    try:
        listing = walk(folder, report=True)
    except OSError:
        report.problem = "the report folder can't be read"
        return report
    try:
        reads = load("definition.pbir").get("datasetReference") or {}
        by_path, by_connection = reads.get("byPath"), reads.get("byConnection")
        if isinstance(by_path, dict) and isinstance(by_path.get("path"), str):
            report.model_path = (folder / by_path["path"]).resolve()
        elif isinstance(by_connection, dict):
            found = _MODEL_ID.search(str(by_connection.get("connectionString") or ""))
            report.model_id = (found.group(1) if found else str(by_connection.get("pbiModelDatabaseName") or "")).lower() or None
    except (_Unreadable, AttributeError, OSError):
        report.problem = "definition.pbir couldn't be read, so its model isn't known"
        return report
    files = {f.lower(): f for f in listing.files}
    if "definition/report.json" not in files:
        report.problem = ("it is in the older single-file format, whose fields aren't read" if "report.json" in files
                          else "it has no definition/report.json")
        return report
    try:
        everywhere = fields_in(load(files["definition/report.json"]))        # a filter on the whole report
        order = load(files["definition/pages/pages.json"]).get("pageOrder") if "definition/pages/pages.json" in files else None
    except _Unreadable:
        report.problem = "its report.json or pages.json couldn't be read"
        return report
    names: dict[str, list[str]] = {}
    linked = set()                                        # pages with a link inside, or that are one
    for link in listing.links:
        parts = link.split("/")
        if len(parts) > 2 and parts[1].lower() == "pages":
            names.setdefault(parts[2], [])
            linked.add(parts[2])
        elif parts[0].lower() == "definition":
            report.problem = "a folder inside it is a link, which isn't followed"
            return report
    for rel in listing.files:
        parts = rel.split("/")
        if len(parts) > 3 and parts[1].lower() == "pages":
            names.setdefault(parts[2], []).append(rel)
    for page_name in sorted(names, key=lambda n: (order.index(n) if isinstance(order, list) and n in order else 10 ** 6, n)):
        page = Page(page_name, page_name, set(everywhere))
        report.pages.append(page)
        if page_name in linked:
            page.problems.append("a folder inside it is a link, which isn't followed")
        own = f"definition/pages/{page_name}/page.json"
        for rel in sorted({own, *names[page_name]}):
            try:
                data = load(rel)
                page.fields |= fields_in(data)
            except _Unreadable:
                page.problems.append("a visual couldn't be read" if rel != own else "its page.json couldn't be read")
                continue
            if rel.lower() == own.lower():
                page.label = data["displayName"] if isinstance(data.get("displayName"), str) else page_name
        page.visuals = sum(1 for rel in names[page_name] if rel.lower().endswith("/visual.json"))
    if isinstance(order, list) and any(p not in names for p in order):
        report.problem = "pages.json lists a page whose files aren't there"
    return report
