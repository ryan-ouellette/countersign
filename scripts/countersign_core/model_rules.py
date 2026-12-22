"""Checks on Power BI model files (Connectors C5, commit 2): descriptions (R-047, R-057), ID and year columns set to Sum
(R-074) and each table's own source (R-051, first phase), on models read by pbip_model.py.

    run(project)                    every configured model, read and checked: ModelReport
    check_model(model, book, ...)   one model's findings
The fixture's expected results and the results store are in model_results.py, so this module opens no file itself
(the model files are opened only through model_files.read_model_file).

Rules, each one line per item:
    model.read                    every allow-listed file read and parsed (a file that wasn't: not checked)
    model.table.description       visible tables: rubric.yml power_bi_tables, and not vague
    model.column.description      visible columns (hidden ones too if hidden_columns_need_description)
    model.measure.description     business metrics: power_bi_measures; supporting measures (R-057: hidden, or in a
                                  folder of model_checks.supporting_measures.display_folders): supporting_min_length
    model.id_columns.summarize    ID columns (name patterns, relationship columns) and year columns (year patterns) that
                                  can be summed: Don't summarize passes; Sum fails; summarizeBy missing is NOT CHECKED,
                                  because Power BI's default applies (usually Sum for a number). Text, date and other
                                  columns that can't be summed have nothing to check
    model.table.source            traced to a database table, native SQL, a file or web: passed (with the dbt model of
                                  the same name, as a note); calculated or entered data: a note (or fail); a person inside
                                  the source's path: fail (or note); couldn't check: NOT CHECKED with the reason

Each result is passed, failed, not checked or nothing to check (left out of the roll-up). Not checked never counts as
passed (R-072). A switched-off check shows not checked. Findings name tables, columns and measures (a name with a person
inside it shows as "(name not shown)"), never a description, expression, path or filter. Nothing here goes to AI or the
ledger (decision N11).
"""

from __future__ import annotations

import datetime as dt
import fnmatch
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from . import m_source, rules
from .dbt_state import dbt_access
from .metric_link import SUPPORTING
from .pbip_model import NUMERIC_TYPES, Column, Measure, Model, Table, models_from_settings, read_model
from .project import Project
from .rubric import check_rule, load_rubric
from .rules import Access, AccessReport
from .settings import load_setting

READ = "model.read"
TABLE_DESC = "model.table.description"
COLUMN_DESC = "model.column.description"
MEASURE_DESC = "model.measure.description"
ID_COLUMNS = "model.id_columns.summarize"
SOURCE = "model.table.source"
RULE_ORDER = (READ, TABLE_DESC, COLUMN_DESC, MEASURE_DESC, ID_COLUMNS, SOURCE)
REQUIREMENT = {READ: "R-047", TABLE_DESC: "R-047", COLUMN_DESC: "R-047", MEASURE_DESC: "R-047, R-057",
               ID_COLUMNS: "R-074", SOURCE: "R-051"}
RUBRIC_SECTION = {TABLE_DESC: "power_bi_tables", COLUMN_DESC: "power_bi_columns", MEASURE_DESC: "power_bi_measures"}
NOTHING = "nothing to check"
STATUSES = (rules.PASSED, rules.FAILED, rules.NOT_CHECKED, NOTHING)
SUMMARIZE_SHOWN = {"none": "Don't summarize", "sum": "Sum", "average": "Average", "min": "Minimum", "max": "Maximum",
                   "count": "Count", "distinctcount": "Count (Distinct)"}
KNOWN_RUBRIC_CHECKS = ("required", "min_length")


@dataclass
class Finding:
    rule_id: str
    subject: str                                 # a shown name: Sales, Sales[CustomerID]
    status: str                                  # passed, failed, not checked, nothing to check
    reasons: list[str] = field(default_factory=list)   # why it failed or wasn't checked
    notes: list[str] = field(default_factory=list)

    @property
    def requirement(self) -> str:
        return REQUIREMENT[self.rule_id]

    def line(self) -> str:
        label = {rules.PASSED: "PASS", rules.FAILED: "FAIL", rules.NOT_CHECKED: "NOT CHECKED",
                 NOTHING: "NOTHING TO CHECK"}[self.status]
        line = f"[{label}] {self.rule_id}  {self.subject}"
        if self.reasons:
            line += ": " + "; ".join(self.reasons)
        if self.notes:
            line += (" (" if self.reasons else ": ") + "; ".join(self.notes) + (")" if self.reasons else "")
        return line

    def as_row(self) -> dict[str, Any]:
        return {"rule": self.rule_id, "subject": self.subject, "status": self.status, "reasons": list(self.reasons),
                "notes": list(self.notes)}


@dataclass
class ModelResult:
    name: str                                    # the folder name, or "(name not shown)"
    key: str
    content_fingerprint: str
    problem: str | None
    findings: list[Finding]
    restricted: int

    def counts(self) -> dict[str, int]:
        found = {s: 0 for s in STATUSES}
        for f in self.findings:
            found[f.status] += 1
        return found


@dataclass
class ModelReport:
    adapter: str
    problem: str | None                          # why no model was checked at all
    models: list[ModelResult]
    checked_at: str

    def counts(self) -> dict[str, int]:
        found = {s: 0 for s in STATUSES}
        for m in self.models:
            for k, v in m.counts().items():
                found[k] += v
        return found

    @property
    def overall(self) -> str:
        if self.problem or not self.models:
            return rules.NOT_CHECKED
        c = self.counts()
        if c[rules.FAILED]:
            return rules.FAILED
        if c[rules.NOT_CHECKED]:
            return rules.NOT_CHECKED
        return rules.PASSED if c[rules.PASSED] else rules.NOT_CHECKED

    def rollup_line(self) -> str:
        if self.problem:
            return f"Model checks: not checked: {self.problem}"
        c = self.counts()
        return (f"Model checks: {c[rules.PASSED]} passed, {c[rules.FAILED]} failed, {c[rules.NOT_CHECKED]} not checked, "
                f"{c[NOTHING]} nothing to check. Not checked never counts as passing.")

    def as_dict(self) -> dict[str, Any]:
        return {"about": "Power BI model checks (Connectors C5). Names only: never a description, expression, path or "
                         "filter. Never sent to AI or written to the ledger.",
                "checked_at": self.checked_at, "adapter": self.adapter, "problem": self.problem,
                "overall": self.overall, "counts": self.counts(),
                "models": [{"name": m.name, "key": m.key, "content_fingerprint": m.content_fingerprint,
                            "problem": m.problem, "restricted_values": m.restricted, "counts": m.counts(),
                            "findings": [f.as_row() for f in m.findings]} for m in self.models]}


# ---------------------------------------------------------------- the rulebook

@dataclass(frozen=True)
class Book:
    rubric: dict[str, dict]                      # section -> {"description": {...}}
    checks: dict[str, Any]                       # organization.yml model_checks
    choices: Mapping[tuple[str, str], str] = field(default_factory=dict)   # (model key, lineageTag) -> the signed choice,
                                                 # business metric or supporting measure (R-057, C8c); given by the caller,
                                                 # since this module never reads the ledger


def load_book(project: Project, choices: Mapping[tuple[str, str], str] | None = None) -> Book:
    """The rubric sections and the model_checks settings. Raises SettingsError on a broken setting."""
    rubric = load_rubric(project)
    sections = {s: ((rubric.get(s) or {}).get("rules") or {}) for s in RUBRIC_SECTION.values()}
    return Book(sections, load_setting(project, "model_checks"), dict(choices or {}))


def _norm(text: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", text.lower())


def _description(book: Book, rule_id: str, name: str, description: str | None,
                 min_length: int | None = None) -> tuple[str, list[str], list[str]]:
    """(status, problems, notes) for one item's description, from the rubric section and the vague settings."""
    spec = dict(book.rubric[RUBRIC_SECTION[rule_id]].get("description") or {})
    if not spec:
        return rules.NOT_CHECKED, [f"rubric.yml has no {RUBRIC_SECTION[rule_id]} description rule"], []
    unknown = sorted(k for k in spec if k not in KNOWN_RUBRIC_CHECKS)
    if unknown:
        return rules.NOT_CHECKED, [f"the rubric check {', '.join(unknown)} is unknown for Power BI items"], []
    if min_length is not None:
        spec["min_length"] = min_length
    problems = check_rule("description", spec, description, {})
    notes: list[str] = []
    if description:
        vague = book.checks["descriptions"]["vague"]
        if _norm(description) in {_norm(p) for p in vague["phrases"] if _norm(p)}:
            problems.append("the description is a placeholder: it says nothing")
        elif _norm(description) == _norm(name):
            if vague["same_as_name"] == "fail":
                problems.append("the description only repeats the name")
            else:
                notes.append("the description only repeats the name")
    return (rules.FAILED if problems else rules.PASSED), problems, notes


def is_supporting(book: Book, m: Measure) -> bool:
    """R-057: the signed choice when there is one (C8c), otherwise the convention."""
    chosen = book.choices.get((m.key.split(":")[1], m.lineage_tag)) if m.lineage_tag else None
    return chosen == SUPPORTING if chosen else supporting_by_convention(book, m)


def supporting_by_convention(book: Book, m: Measure) -> bool:
    """Hidden, or in one of the supporting folders."""
    sup = book.checks["supporting_measures"]
    if sup["hidden"] and m.hidden:
        return True
    folder = (m.display_folder or "").lower()
    return bool(folder) and any(fnmatch.fnmatchcase(folder, p.lower()) for p in sup["display_folders"])


def description_result(book: Book, table: Table, item: Table | Column | Measure) -> tuple[str, list[str], list[str]]:
    """(status, problems, notes) for an item's description as it is in the file. The checks and the drafter (C6) both
    use it, so a draft is offered for exactly the items the checks fail."""
    desc = book.checks["descriptions"]
    if not desc["enabled"]:
        return rules.NOT_CHECKED, ["model_checks.descriptions.enabled is false"], []
    hidden = item.hidden if isinstance(item, Table) else isinstance(item, Column) and (item.hidden or table.hidden)
    if hidden and not desc["hidden_columns_need_description"]:
        return NOTHING, [], ["hidden"]
    return text_result(book, item, item.description)


def text_result(book: Book, item: Table | Column | Measure, text: str | None) -> tuple[str, list[str], list[str]]:
    """The same description rules on another text, such as a draft."""
    if isinstance(item, Measure):
        supporting = is_supporting(book, item)
        status, problems, notes = _description(
            book, MEASURE_DESC, item.name, text,
            book.checks["supporting_measures"]["supporting_min_length"] if supporting else None)
        return status, problems, ["supporting measure" if supporting else "business metric"] + notes
    return _description(book, TABLE_DESC if isinstance(item, Table) else COLUMN_DESC, item.name, text)


def _id_kind(book: Book, column: Column, related: set[tuple[str, str]]) -> str | None:
    """"ID column", "year column" or None."""
    ids = book.checks["id_columns"]
    if any(re.search(p, column.name) for p in ids["name_patterns"]):
        return "ID column"
    if ids["relationship_columns"] and (column.table, column.name) in related:
        return "ID column"
    if any(re.search(p, column.name) for p in ids["year_patterns"]):
        return "year column"
    return None


def _a(kind: str) -> str:
    return ("an " if kind[0] in "aeiouAEIOU" or kind.startswith("ID") else "a ") + kind


def _dbt_models(project: Project) -> tuple[dict[str, str] | None, str | None]:
    """dbt model names and aliases (lowercased) -> model name, or the reason the manifest can't be used."""
    access = dbt_access(project)
    if access.manifest is None:
        return None, access.access.why_missing(Access.MANIFEST)
    names: dict[str, str] = {}
    for node in access.manifest.get("nodes", {}).values():
        if node.get("resource_type") == "model":
            names[node["name"].lower()] = node["name"]
            if node.get("alias"):
                names[str(node["alias"]).lower()] = node["name"]
    return names, None


# ---------------------------------------------------------------- one model

def model_access(model: Model) -> AccessReport:
    if model.problem:
        return AccessReport(frozenset({Access.PROJECT_FILES}), {Access.MODEL_FILES: model.problem})
    return AccessReport(frozenset({Access.PROJECT_FILES, Access.MODEL_FILES}))


def _safe(text: str, patterns, instead: str) -> str:
    return instead if patterns is not None and patterns.found_in(text) else text


def check_model(model: Model, book: Book, dbt_names: dict[str, str] | None, dbt_problem: str | None,
                patterns=None) -> list[Finding]:
    access = model_access(model)
    if not access.has(Access.MODEL_FILES):
        why = _safe(access.why_missing(Access.MODEL_FILES), patterns, "(reason not shown: a person is inside it)")
        return [Finding(r, _safe(model.name, patterns, "(name not shown)"), rules.NOT_CHECKED, [why])
                for r in RULE_ORDER]
    out: list[Finding] = []
    # model.read
    if model.not_checked:
        out.append(Finding(READ, model.shown(model.name), rules.NOT_CHECKED,
                           [f"{_safe(rel, patterns, '(file name not shown)')}: "
                            f"{_safe(reason, patterns, '(reason not shown: a person is inside it)')}"
                            for rel, reason in model.not_checked]))
    else:
        out.append(Finding(READ, model.shown(model.name), rules.PASSED, notes=[f"{len(model.files_read)} files"]))

    def described(rule_id: str, subject: str, table: Table, item: Table | Column | Measure) -> None:
        status, problems, notes = description_result(book, table, item)
        out.append(Finding(rule_id, subject, status, problems, notes))

    for t in model.tables:
        described(TABLE_DESC, model.shown(t.name), t, t)
    for t in model.tables:
        for c in t.columns:
            described(COLUMN_DESC, f"{model.shown(t.name)}[{model.shown(c.name)}]", t, c)
    for t in model.tables:
        for m in t.measures:
            described(MEASURE_DESC, f"{model.shown(t.name)}[{model.shown(m.name)}]", t, m)

    # ID and year columns
    ids = book.checks["id_columns"]
    related = {(a, b) for a, b, _, _ in model.relationships} | {(c, d) for _, _, c, d in model.relationships}
    for t in model.tables:
        for c in t.columns:
            kind = _id_kind(book, c, related)
            if kind is None:
                continue
            subject = f"{model.shown(t.name)}[{model.shown(c.name)}]"
            if not ids["enabled"]:
                out.append(Finding(ID_COLUMNS, subject, rules.NOT_CHECKED, ["model_checks.id_columns.enabled is false"]))
                continue
            if (c.data_type or "").lower() not in NUMERIC_TYPES:
                out.append(Finding(ID_COLUMNS, subject, NOTHING,
                                   notes=[f"{_a(kind)} of type {c.data_type or 'unknown'}: it can't be summed"]))
                continue
            setting = c.summarize_by
            allowed = [a.lower() for a in ids["summarize_allowed"]]
            if setting is None:
                out.append(Finding(ID_COLUMNS, subject, rules.NOT_CHECKED, [
                    f"{_a(kind)} whose summarizeBy isn't set in the file, so Power BI's default applies (usually Sum "
                    "for a number). Set Summarize by to Don't summarize in Desktop and save"]))
            elif setting.lower() in allowed:
                out.append(Finding(ID_COLUMNS, subject, rules.PASSED,
                                   notes=[f"{_a(kind)} set to {SUMMARIZE_SHOWN.get(setting.lower(), setting)}"]))
            elif setting.lower() in SUMMARIZE_SHOWN:
                out.append(Finding(ID_COLUMNS, subject, rules.FAILED, [
                    f"{_a(kind)} set to {SUMMARIZE_SHOWN[setting.lower()]}: set Summarize by to Don't summarize"]))
            else:
                out.append(Finding(ID_COLUMNS, subject, rules.NOT_CHECKED,
                                   [f"{_a(kind)} with a summarize setting Countersign doesn't know"]))

    # each table's own source
    lineage = book.checks["lineage"]
    for t in model.tables:
        out.append(_source(model, t, lineage, dbt_names, dbt_problem))
    return out


def _source(model: Model, t: Table, lineage: dict, dbt_names: dict[str, str] | None,
            dbt_problem: str | None) -> Finding:
    subject = model.shown(t.name)
    if not lineage["enabled"]:
        return Finding(SOURCE, subject, rules.NOT_CHECKED, ["model_checks.lineage.enabled is false"])
    s = t.source
    if s.kind == m_source.UNKNOWN:
        return Finding(SOURCE, subject, rules.NOT_CHECKED, [f"couldn't check its source: {s.reason}"])
    if s.kind in m_source.NO_SOURCE:
        what = "calculation group" if t.kind == "calculation group" else s.kind
        if lineage["no_source"] == "fail":
            return Finding(SOURCE, subject, rules.FAILED, [f"no source ({what})"])
        return Finding(SOURCE, subject, rules.PASSED, notes=[f"no source ({what})"])
    if t.source_restricted:
        shown = f"{s.kind} (name not shown: a person is inside its path)"
        if lineage["personal_storage"] == "fail":
            return Finding(SOURCE, subject, rules.FAILED, [f"{shown}: personal storage isn't a governed source"])
        return Finding(SOURCE, subject, rules.PASSED, notes=[f"{shown}: personal storage"])
    notes = [m_source.describe(s)]
    if lineage["dbt_link"] == "by_name":
        if dbt_names is None:
            notes.append(f"dbt link not checked: {dbt_problem}")
        else:
            linked = [dbt_names[n.lower()] for n in s.link_names if n.lower() in dbt_names]
            notes.append(f"dbt: {', '.join(dict.fromkeys(linked))}" if linked else "no dbt model of the same name")
    return Finding(SOURCE, subject, rules.PASSED, notes=notes)


# ---------------------------------------------------------------- every configured model

def run(project: Project, now: dt.datetime | None = None, where: str | None = None,
        choices: Mapping[tuple[str, str], str] | None = None) -> ModelReport:
    """Read and check every configured model. choices: the signed R-057 choices. Raises SettingsError on a broken setting."""
    from .service_scan import identity_patterns_for
    plan = models_from_settings(project)
    checked_at = (now or dt.datetime.now(dt.timezone.utc)).isoformat(timespec="seconds")
    if plan.problem:
        return ModelReport(plan.adapter, plan.problem, [], checked_at)
    book = load_book(project, choices)
    patterns = identity_patterns_for(project)
    max_depth = book.checks["lineage"]["max_reference_depth"]
    dbt_names, dbt_problem = _dbt_models(project) if book.checks["lineage"]["dbt_link"] == "by_name" else (None, None)
    results = []
    for configured, folder in plan.folders:
        if where and folder.name.lower().removesuffix(".semanticmodel") != where.lower().removesuffix(".semanticmodel"):
            continue
        model = read_model(configured, folder, plan.max_bytes, patterns, max_depth=max_depth, ending_rule=plan.ending_rule)
        name = "(name not shown)" if patterns.found_in(folder.name) else folder.name
        problem = _safe(model.problem, patterns, "(reason not shown: a person is inside it)") if model.problem else None
        results.append(ModelResult(name, model.key, model.content_fingerprint, problem,
                                   check_model(model, book, dbt_names, dbt_problem, patterns), len(model.restricted)))
    return ModelReport(plan.adapter, None, results, checked_at)
