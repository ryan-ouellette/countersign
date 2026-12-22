"""The catalog checks (Connectors C8a, commit 3; docs/plans/catalog.md, docs/catalog_checks.md), on the newest saved
catalog read (catalog_store) and the configured Power BI models (pbip_model), with no catalog call.

    run(project, now=None, where=None, links=...)   CatalogReport: every check, for every configured model and catalog metric

Model checks, one line per model, measure or covered metric:
    catalog.metric_table (R-061)                    a model with business-metric measures has a table holding
                                                    catalog.metric_table.id_column (and, if set, named metric_table.name)
    catalog.model_shell (R-061, C8b)                the same for a catalog record with no model on disk, from the
                                                    record alone: its tables (or a true or false property,
                                                    catalog.model_metric_table). No such table fails only when the
                                                    record covers metrics; covering none is a note
    catalog.link.signed (R-056, C8c)                each link in the model, and each signed one, is signed and in the model
    catalog.link.ending (R-056, C8c)                the metric ending under a linked measure's description is the one its
                                                    signed link and the catalog give
    catalog.coverage.unlinked_metric (R-060 1)      each metric the catalog says the model covers has a signed link in the
                                                    model; a link nobody signed doesn't count
    catalog.coverage.unknown_to_catalog (R-060 2)   each measure's link names a metric the catalog lists for the model
    catalog.coverage.definition_fit (R-060 3)       a linked measure's formula and format fit the metric's calculation type
                                                    and unit (formula_fit.py). Only a clear mismatch fails
    catalog.coverage.definition_words (R-060 3)     reserved: whether the definition's words match the formula stays with a
                                                    person. Always "not built", left out of the roll-up
    catalog.coverage.one_metric_two_measures (R-060 4)  a metric is linked from one measure only
Metric checks, one line per catalog metric:
    catalog.metric.status (R-052)                   its status is in catalog.statuses (a status not in it: not checked). A metric
                                                    Countersign created that the catalog called approved by itself fails until a
                                                    saved read saw its status change (catalog_default.py)
    catalog.metric.required_attributes (R-059)      every required attribute is filled in (required_for_ratios: when its
                                                    calculation type is a ratio), from in progress on; candidates and
                                                    retired metrics have nothing to check
    catalog.metric.description (R-053)              rubric.yml's metrics description rule and the vague phrases
And what changed since the read before (R-063, catalog.metric.changed): notes, never passed or failed.

A link is a measure's Countersign_MetricLink annotation, read by pbip_model. Checks 2 and 4 look at every link as it stands.
Whether a link is signed is in the ledger, which nothing here may read: the caller passes it in as plain data (links, a
metric_link.Facts from pbi_links.facts), and without it those lines are not checked. Not checked never counts as passed: no read, a read
older than catalog.max_age_hours, a part that wasn't read, a status not in the map, a model with no catalog record, a
record with no model on disk, an annotation that can't be read, two measures sharing a lineageTag, a link to another
catalog or to a metric no longer in it. Findings name models, tables, measures and metrics (their ID and name), never a
person, a description or an expression. Nothing here goes to AI or the ledger (decision N11).
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import catalog, catalog_default, catalog_entry, catalog_store, catalog_write_log, formula_fit, metric_link, rules
from .catalog import missing_property_for
from .catalog_openmetadata import case_words, coverage_gap
from .project import Project
from .rubric import check_rule, load_rubric
from .settings import load_setting

METRIC_TABLE = "catalog.metric_table"
MODEL_SHELL = "catalog.model_shell"
LINK_SIGNED = "catalog.link.signed"
LINK_ENDING = "catalog.link.ending"
UNLINKED = "catalog.coverage.unlinked_metric"
UNKNOWN = "catalog.coverage.unknown_to_catalog"
FIT = "catalog.coverage.definition_fit"
FIT_WORDS = "catalog.coverage.definition_words"
TWO = "catalog.coverage.one_metric_two_measures"
STATUS = "catalog.metric.status"
REQUIRED = "catalog.metric.required_attributes"
DESCRIPTION = "catalog.metric.description"
CHANGED = "catalog.metric.changed"
HELD = "catalog.entry.held"
MODEL_RULES = (METRIC_TABLE, LINK_SIGNED, LINK_ENDING, UNLINKED, UNKNOWN, FIT, TWO)
METRIC_RULES = (STATUS, REQUIRED, DESCRIPTION)
RULE_ORDER = (METRIC_TABLE, MODEL_SHELL, *MODEL_RULES[1:], *METRIC_RULES, HELD)
REQUIREMENT = {METRIC_TABLE: "R-061", MODEL_SHELL: "R-061", LINK_SIGNED: "R-056", LINK_ENDING: "R-056",
               UNLINKED: "R-060 1", UNKNOWN: "R-060 2", FIT: "R-060 3", FIT_WORDS: "R-060 3", TWO: "R-060 4",
               STATUS: "R-052", REQUIRED: "R-059", DESCRIPTION: "R-053", CHANGED: "R-063",
               HELD: "R-049, R-063"}
SWITCH = {METRIC_TABLE: "metric_table", MODEL_SHELL: "metric_table", UNLINKED: "consistency", UNKNOWN: "consistency", FIT: "definition_fit",
          TWO: "consistency",
          REQUIRED: "required_attributes", DESCRIPTION: "weak_descriptions"}
NOTHING = "nothing to check"
STATUSES = (rules.PASSED, rules.FAILED, rules.NOT_CHECKED, NOTHING)
RATIO = re.compile(r"ratio", re.I)
FIXTURE_EXPECTED = Path("fixtures") / "catalog" / "contoso" / "expected_checks.json"


@dataclass
class Finding:
    rule_id: str
    group: str                                   # "model contoso-sales", or "metrics"
    subject: str
    status: str
    reasons: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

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
        return {"rule": self.rule_id, "group": self.group, "subject": self.subject, "status": self.status,
                "reasons": list(self.reasons), "notes": list(self.notes)}


@dataclass
class CatalogReport:
    adapter: str
    problem: str | None                          # why no check could run (no catalog, no usable read, settings)
    read_run: str | None
    findings: list[Finding] = field(default_factory=list)
    link_lines: list[str] = field(default_factory=list)      # per model: links found, signed
    change_lines: list[str] = field(default_factory=list)    # R-063 notes
    checked_at: str = ""

    @property
    def not_built(self) -> list[str]:
        return [f"{FIT_WORDS} ({REQUIREMENT[FIT_WORDS]}): reserved, not built (a person compares the words when signing a "
                "link); not in the roll-up"]

    def counts(self, rule_id: str | None = None, group: str | None = None) -> dict[str, int]:
        found = {s: 0 for s in STATUSES}
        for f in self.findings:
            if (rule_id is None or f.rule_id == rule_id) and (group is None or f.group == group):
                found[f.status] += 1
        return found

    @property
    def overall(self) -> str:
        if self.problem:
            return rules.NOT_CHECKED
        c = self.counts()
        if c[rules.FAILED]:
            return rules.FAILED
        if c[rules.NOT_CHECKED]:
            return rules.NOT_CHECKED
        return rules.PASSED if c[rules.PASSED] else rules.NOT_CHECKED

    def rollup_line(self) -> str:
        if self.problem:
            return f"Catalog checks: not checked: {self.problem}"
        c = self.counts()
        return (f"Catalog checks: {c[rules.PASSED]} passed, {c[rules.FAILED]} failed, {c[rules.NOT_CHECKED]} not checked, "
                f"{c[NOTHING]} nothing to check (1 reserved check not built: not counted). Not checked never counts as "
                "passing.")

    def groups(self) -> list[str]:
        seen: list[str] = []
        for f in self.findings:
            if f.group not in seen:
                seen.append(f.group)
        return seen

    def rule_line(self, rule_id: str, group: str | None = None) -> str:
        c = self.counts(rule_id, group)
        shown = ", ".join(f"{n} {s}" for s, n in c.items() if n) or "nothing"
        return f"{rule_id} ({REQUIREMENT[rule_id]}): {shown}"

    def lines(self) -> list[str]:
        """What scan_catalog.py --checks prints."""
        out = [f"Catalog checks: {self.adapter}, read {self.read_run or 'none'}"]
        if self.problem:
            return out + [self.rollup_line()]
        for group in self.groups():
            out.append(group[0].upper() + group[1:])
            for rule_id in RULE_ORDER:
                mine = [f for f in self.findings if f.group == group and f.rule_id == rule_id]
                if not mine:
                    continue
                out.append("  " + self.rule_line(rule_id, group))
                out += ["    " + f.line() for f in mine if f.status in (rules.FAILED, rules.NOT_CHECKED)]
            if group.startswith("model ") and any(f.rule_id == UNKNOWN and f.group == group for f in self.findings):
                out.append(f"  {self.not_built[0]}")
            out += [f"  {line}" for line in self.link_lines if line.startswith(group[len('model '):] + ":")]
        out += self.change_lines
        out.append(self.rollup_line())
        return out

    def rows(self) -> list[dict[str, Any]]:
        return [f.as_row() for f in self.findings]


# ---------------------------------------------------------------- one model

def _link_ok(measure, read_key: str, uids: set[str]) -> bool:
    link = measure.metric_link
    return bool(link) and link["catalog"] == read_key and link["metric"] in uids


def _metric_label(metric: Mapping[str, Any] | None, uid: str) -> str:
    if metric is None:
        return uid
    name = metric.get("display_name") or metric.get("name") or "(no name)"
    return f"{metric.get('display_id') or 'no ID yet'} {name}"


def _model_findings(model, book, block: Mapping[str, Any], read: Mapping[str, Any], saved: Mapping[str, Any],
                    switches: Mapping[str, bool], facts: metric_link.Facts) -> tuple[list[Finding], str | None]:
    from .model_rules import is_supporting
    group = f"model {model.key}"
    out: list[Finding] = []
    if model.problem:
        for rule_id in MODEL_RULES:
            out.append(Finding(rule_id, group, model.key, rules.NOT_CHECKED, [f"the model couldn't be read: {model.problem}"]))
        return out, None

    # R-061: the metric table
    table_spec = block["metric_table"]
    if not switches["metric_table"]:
        out.append(Finding(METRIC_TABLE, group, model.key, rules.NOT_CHECKED, ["catalog.checks.metric_table is false"]))
    elif not table_spec.get("id_column"):
        out.append(Finding(METRIC_TABLE, group, model.key, rules.NOT_CHECKED, ["catalog.metric_table.id_column isn't set"]))
    else:
        business = [m for m in model.measures if not is_supporting(book, m)]
        column = table_spec["id_column"].lower()
        tables = [t for t in model.tables
                  if (table_spec.get("name") is None or t.name.lower() == table_spec["name"].lower())
                  and any(c.name.lower() == column for c in t.columns)]
        if not business:
            out.append(Finding(METRIC_TABLE, group, model.key, NOTHING, [], ["no business-metric measures"]))
        elif tables:
            out.append(Finding(METRIC_TABLE, group, model.key, rules.PASSED, [],
                               [f"table {model.shown(tables[0].name)}, column {table_spec['id_column']}"]))
        else:
            named = f" named {table_spec['name']}" if table_spec.get("name") else ""
            out.append(Finding(METRIC_TABLE, group, model.key, rules.FAILED,
                               [f"{len(business)} business-metric measures, no table{named} with a "
                                f"{table_spec['id_column']} column. Countersign never adds one: the model's developer "
                                "does (docs/catalog_checks.md)"]))

    shown = lambda m: f"{model.shown(m.table)}[{model.shown(m.name)}]"            # noqa: E731
    linked = [m for m in model.measures if m.metric_link or m.link_problem]
    mine = [f for f in facts.links if f.model == model.key]
    names = {m.key: shown(m) for m in model.measures}
    out += _signed_findings(group, model.key, facts, mine, linked, names)
    out += _ending_findings(group, model, facts, linked, names)

    out += _fit_findings(group, model, read, saved, switches, linked, names)

    # R-060: the links against the catalog's coverage
    signed = "not looked up" if facts.problem else sum(1 for f in mine if f.result == rules.PASSED)
    link_line = f"{model.key}: links: {len(linked)} found in the model, {signed} signed and in the model" if linked or mine else None
    if not switches["consistency"]:
        for rule_id in (UNLINKED, UNKNOWN, TWO):
            out.append(Finding(rule_id, group, model.key, rules.NOT_CHECKED, ["catalog.checks.consistency is false"]))
        return out, link_line
    parts = saved.get("parts") or {}
    bad_parts = [f"part {p} is {(parts.get(p) or {}).get('state', 'missing')}"
                 + (f" ({parts[p]['why']})" if (parts.get(p) or {}).get("why") else "")
                 for p in ("metrics", "models") if (parts.get(p) or {}).get("state") != catalog_store.PRESENT]
    record = next((r for r in read.get("models") or [] if r.get("model_key") == model.key), None)
    gap = coverage_gap(saved, block)                 # C8b: the property that says what a model covers isn't there
    why = ("; ".join(bad_parts) if bad_parts
           else gap if gap
           else None if record else f"the catalog has no record for model {model.key}")
    if why:
        for rule_id in (UNLINKED, UNKNOWN, TWO):
            out.append(Finding(rule_id, group, model.key, rules.NOT_CHECKED, [why]))
        return out, link_line

    metrics = {m["uid"]: m for m in read.get("metrics") or []}
    read_key = saved.get("catalog_key")
    tags: dict[str, int] = {}
    for m in linked:
        if m.lineage_tag:
            tags[m.lineage_tag] = tags.get(m.lineage_tag, 0) + 1
    usable = []
    links = [m for m in linked if not _supporting(m)]                    # a supporting measure links no metric
    for m in links:                                                      # check 2, one line per link
        link = m.metric_link
        if m.link_problem:
            out.append(Finding(UNKNOWN, group, shown(m), rules.NOT_CHECKED,
                               [f"the Countersign_MetricLink annotation isn't valid ({m.link_problem})"]))
        elif not m.lineage_tag:
            out.append(Finding(UNKNOWN, group, shown(m), rules.NOT_CHECKED, ["the measure has no lineageTag"]))
        elif tags[m.lineage_tag] > 1:
            out.append(Finding(UNKNOWN, group, shown(m), rules.NOT_CHECKED,
                               [f"two measures share lineageTag {m.lineage_tag}"]))
        elif link["catalog"] != read_key:
            out.append(Finding(UNKNOWN, group, shown(m), rules.NOT_CHECKED,
                               [f"it names another catalog ({link['catalog']}), not the one read ({read_key})"]))
        elif link["metric"] not in metrics:
            out.append(Finding(UNKNOWN, group, shown(m), rules.NOT_CHECKED,
                               [f"metric {link['metric']} is no longer in the catalog (read {saved.get('run_id')})"]))
        else:
            usable.append(m)
            label = _metric_label(metrics[link["metric"]], link["metric"])
            if link["metric"] in (record.get("metrics") or []):
                out.append(Finding(UNKNOWN, group, shown(m), rules.PASSED, [], [f"links {label}"]))
            else:
                out.append(Finding(UNKNOWN, group, shown(m), rules.FAILED,
                                   [f"links {label}, which the catalog doesn't list for {model.key}"]))
    if not links:
        out.append(Finding(UNKNOWN, group, model.key, NOTHING, [], ["no measure links to a catalog metric"]))

    covered = list(record.get("metrics") or [])                          # check 1, one line per covered metric
    for uid in covered:
        metric = metrics.get(uid)
        label = _metric_label(metric, uid)
        if metric is None:
            out.append(Finding(UNLINKED, group, label, rules.NOT_CHECKED, ["the catalog's coverage names a metric it doesn't hold"]))
        elif metric.get("meaning") == "retired":
            out.append(Finding(UNLINKED, group, label, NOTHING, [], ["retired"]))
        elif facts.problem and any(m.metric_link["metric"] == uid for m in usable):
            out.append(Finding(UNLINKED, group, label, rules.NOT_CHECKED, [facts.problem]))
        elif any(f.metric == uid and f.result == rules.PASSED for f in mine):
            out.append(Finding(UNLINKED, group, label, rules.PASSED))
        elif any(f.metric == uid and f.waiting for f in mine):
            out.append(Finding(UNLINKED, group, label, rules.FAILED, ["its link is signed, but not in the model yet"]))
        elif any(m.metric_link["metric"] == uid for m in usable):
            out.append(Finding(UNLINKED, group, label, rules.FAILED, ["a measure links to it, but nobody signed that link"]))
        else:
            out.append(Finding(UNLINKED, group, label, rules.FAILED,
                               [f"the catalog says {model.key} covers it, but no measure links to it"]))
    if not covered:
        out.append(Finding(UNLINKED, group, model.key, NOTHING, [], ["the catalog lists no metrics for this model"]))

    by_metric: dict[str, list] = {}                                      # check 4, one line per linked metric
    for m in usable:
        by_metric.setdefault(m.metric_link["metric"], []).append(m)
    for uid, measures in by_metric.items():
        label = _metric_label(metrics.get(uid), uid)
        if len(measures) > 1:
            out.append(Finding(TWO, group, label, rules.FAILED,
                               [f"linked from {len(measures)} measures: {', '.join(shown(m) for m in measures)}"]))
        else:
            out.append(Finding(TWO, group, label, rules.PASSED, [], [f"linked from {shown(measures[0])}"]))
    if not by_metric:
        out.append(Finding(TWO, group, model.key, NOTHING, [], ["no usable link"]))
    return out, link_line


def _supporting(measure) -> bool:
    return bool(measure.metric_link) and measure.metric_link["classification"] == metric_link.SUPPORTING


def _fit_findings(group: str, model, read: Mapping[str, Any], saved: Mapping[str, Any], switches: Mapping[str, bool],
                  linked: list, shown: Mapping[str, str]) -> list[Finding]:
    """R-060 check 3: one line per link, signed or not. It needs the catalog's metrics only, not what a model covers."""
    links = [m for m in linked if not _supporting(m)]
    part = (saved.get("parts") or {}).get("metrics") or {}
    why = ("catalog.checks.definition_fit is false" if not switches["definition_fit"]
           else None if part.get("state") == catalog_store.PRESENT
           else f"part metrics is {part.get('state', 'missing')}" + (f" ({part['why']})" if part.get("why") else ""))
    if why:
        return [Finding(FIT, group, model.key, rules.NOT_CHECKED, [why])]
    if not links:
        return [Finding(FIT, group, model.key, NOTHING, [], ["no measure links to a catalog metric"])]
    metrics = {m["uid"]: m for m in read.get("metrics") or []}
    tags = [m.lineage_tag for m in linked]
    out = []
    for m in links:
        metric = metrics.get(m.metric_link["metric"]) if m.metric_link else None
        if (metric is None or m.metric_link["catalog"] != saved.get("catalog_key") or not m.lineage_tag
                or tags.count(m.lineage_tag) > 1):
            out.append(Finding(FIT, group, shown[m.key], rules.NOT_CHECKED, [f"its link can't be used: see {UNKNOWN}"]))
            continue
        attrs = metric.get("attributes") or {}
        found = formula_fit.fit(model, m, attrs.get("calculation_type"), attrs.get("unit"))
        label = _metric_label(metric, metric["uid"])
        if found.wrong:
            out.append(Finding(FIT, group, shown[m.key], rules.FAILED, [f"links {label}", *found.wrong], found.unclear))
        elif found.unclear:
            out.append(Finding(FIT, group, shown[m.key], rules.NOT_CHECKED, [f"links {label}", *found.unclear]))
        else:
            out.append(Finding(FIT, group, shown[m.key], rules.PASSED, [], [f"links {label}: {', '.join(found.right)}"]))
    return out


def _signed_findings(group: str, key: str, facts: metric_link.Facts, mine: list[metric_link.Fact], linked: list,
                     shown: Mapping[str, str]) -> list[Finding]:
    """R-056: one line per link or choice, signed or found in the model."""
    if facts.problem:
        return [Finding(LINK_SIGNED, group, key, rules.NOT_CHECKED if linked else NOTHING, [facts.problem] if linked else [],
                        [] if linked else ["no link in the model"])]
    if not mine:
        return [Finding(LINK_SIGNED, group, key, NOTHING, [], ["no link signed or in the model"])]
    return [Finding(LINK_SIGNED, group, shown.get(f.measure, f.item or key), f.result, [f.why] if f.why else [],
                    [f.note] if f.note else []) for f in mine]


def _ending_findings(group: str, model, facts: metric_link.Facts, linked: list, shown: Mapping[str, str]) -> list[Finding]:
    """The metric ending: one line per measure that has one, or has a signed metric."""
    if facts.problem and (linked or any(m.ending for m in model.measures)):
        return [Finding(LINK_ENDING, group, model.key, rules.NOT_CHECKED, [facts.problem])]
    mine = [f for f in facts.endings if f.model == model.key]
    if not mine:
        return [Finding(LINK_ENDING, group, model.key, NOTHING, [], ["no metric signed for a measure, and no metric ending"])]
    return [Finding(LINK_ENDING, group, shown[f.measure], f.result, [f.why] if f.why else []) for f in mine]


NO_METRICS_NOTE = "no metric table and no metrics linked: needs one only if the model has business metrics"


def _record_only(record: Mapping[str, Any], block: Mapping[str, Any], saved: Mapping[str, Any],
                 switches: Mapping[str, bool]) -> list[Finding]:
    """A catalog record with no model on disk: R-061 from the record alone (catalog.model_shell, C8b), and R-060
    check 1 not checked (there are no measures to look at)."""
    key = record.get("model_key") or "(no model key)"
    group = f"model {key}"
    why = f"{record.get('name') or key} has a catalog record but isn't in model_source.folders"
    return [_model_shell(record, key, group, block, saved, switches),
            Finding(UNLINKED, group, key, rules.NOT_CHECKED, [why])]


def _model_shell(record: Mapping[str, Any], key: str, group: str, block: Mapping[str, Any], saved: Mapping[str, Any],
                 switches: Mapping[str, bool]) -> Finding:
    spec, source = block["metric_table"], block.get("model_metric_table") or {"from": "columns", "property": None}
    if not switches["metric_table"]:
        return Finding(MODEL_SHELL, group, key, rules.NOT_CHECKED, ["catalog.checks.metric_table is false"])
    if not spec.get("id_column"):
        return Finding(MODEL_SHELL, group, key, rules.NOT_CHECKED, ["catalog.metric_table.id_column isn't set"])
    if "tables" in (record.get("withheld") or {}):
        return Finding(MODEL_SHELL, group, key, rules.NOT_CHECKED,
                       ["a table or column name in the catalog's record is withheld: a person is inside it"])
    if source["from"] == "property":
        flag = record.get("metric_table")
        if not isinstance(flag, bool):
            return Finding(MODEL_SHELL, group, key, rules.NOT_CHECKED,
                           [f"the catalog's record has no true or false {source['property']}"])
        found, where = flag, f"{source['property']} is true"
    else:
        tables = record.get("tables") or {}
        if not tables:
            return Finding(MODEL_SHELL, group, key, rules.NOT_CHECKED, ["the catalog's record lists none of the model's tables"])
        column = spec["id_column"].lower()
        holding = [t for t, columns in tables.items()
                   if (spec.get("name") is None or t.lower() == spec["name"].lower())
                   and any(c.lower() == column for c in columns)]
        found, where = bool(holding), (f"table {holding[0]}, column {spec['id_column']}" if holding else "")
    if found:
        return Finding(MODEL_SHELL, group, key, rules.PASSED, [], [f"from the catalog's record: {where}"])
    part = (saved.get("parts") or {}).get("metrics") or {}
    if part.get("state") != catalog_store.PRESENT:
        return Finding(MODEL_SHELL, group, key, rules.NOT_CHECKED,
                       [f"no metric table, and part metrics is {part.get('state', 'missing')}, so whether the model "
                        "covers metrics can't be told"])
    covered = len(record.get("metrics") or [])
    gap = None if covered else coverage_gap(saved, block)
    if gap:
        return Finding(MODEL_SHELL, group, key, rules.NOT_CHECKED, [f"no metric table, and {gap}"])
    if not covered:
        return Finding(MODEL_SHELL, group, key, NOTHING, [], [NO_METRICS_NOTE])
    named = f" named {spec['name']}" if spec.get("name") else ""
    return Finding(MODEL_SHELL, group, key, rules.FAILED,
                   [f"the catalog's record lists {covered} metric{'' if covered == 1 else 's'} but no table{named} with "
                    f"a {spec['id_column']} column. Countersign never adds one: the model's developer does "
                    "(docs/catalog_checks.md)"])


# ---------------------------------------------------------------- the metrics

def _present(value: Any) -> bool:
    return not (value is None or (isinstance(value, (str, list, dict)) and len(value) == 0)
                or (isinstance(value, str) and not value.strip()))


def vague_phrases(vague: Mapping[str, Any]) -> set[str]:
    """model_checks.descriptions.vague, as plain letters and digits."""
    return {re.sub(r"[^0-9a-z]+", "", p.lower()) for p in vague["phrases"]} - {""}


def description_problems(text: str | None, rubric_rule: dict, phrases: set[str]) -> list[str]:
    """Why a metric's description isn't good enough (R-053). Never repeats it."""
    problems = check_rule("description", rubric_rule, text, {})
    if text and re.sub(r"[^0-9a-z]+", "", text.lower()) in phrases:
        problems.append("the description is a placeholder: it says nothing")
    return problems


def metric_description_rule(project: Project) -> dict:
    return dict(((load_rubric(project).get("metrics") or {}).get("rules") or {}).get("description") or {})


def _metric_findings(read: Mapping[str, Any], saved: Mapping[str, Any], block: Mapping[str, Any], rubric_rule: dict,
                     vague: Mapping[str, Any], switches: Mapping[str, bool],
                     log: tuple[list[dict], str | None]) -> list[Finding]:
    out: list[Finding] = []
    created = catalog_default.states(log[0], saved)
    part = (saved.get("parts") or {}).get("metrics") or {}
    if part.get("state") != catalog_store.PRESENT:
        why = f"part metrics is {part.get('state', 'missing')}" + (f" ({part['why']})" if part.get("why") else "")
        return [Finding(rule_id, "metrics", "every metric", rules.NOT_CHECKED, [why]) for rule_id in METRIC_RULES]
    attribute_map = block["attribute_map"]
    phrases = vague_phrases(vague)
    for metric in read.get("metrics") or []:
        subject = _metric_label(metric, metric["uid"])
        withheld = metric.get("withheld") or {}
        status, meaning = metric.get("status"), metric.get("meaning")
        unmapped = None
        if status is None:
            unmapped = "it has no status in the catalog"
        elif meaning is None:
            unmapped = f"status {json.dumps(status)} isn't in catalog.statuses: add it to the map"
        out.append(_status_finding(metric, subject, unmapped, created.get(metric["uid"]), log[1], block))

        if not switches["required_attributes"]:
            out.append(Finding(REQUIRED, "metrics", subject, rules.NOT_CHECKED, ["catalog.checks.required_attributes is false"]))
        elif unmapped:
            out.append(Finding(REQUIRED, "metrics", subject, rules.NOT_CHECKED, [unmapped]))
        elif meaning in ("retired", "candidate"):
            why = "retired" if meaning == "retired" else "a candidate: its attributes are filled in as it is defined"
            out.append(Finding(REQUIRED, "metrics", subject, NOTHING, [], [why]))
        else:
            attrs = metric.get("attributes") or {}
            ratio = bool(RATIO.search(str(attrs.get("calculation_type") or "")))
            missing, undefined = [], []
            for name, entry in attribute_map.items():
                needed = entry["rule"] == "required" or (entry["rule"] == "required_for_ratios" and ratio)
                if needed and not _present(attrs.get(name)) and name not in withheld:
                    prop = missing_property_for(saved, entry["name"])      # C8b: a property the catalog doesn't have
                    if prop:
                        hint = case_words(saved, "metric", prop)
                        undefined.append(f"{name} (the catalog has no {prop} custom property on metrics"
                                         + (f"; {hint}" if hint else "") + ")")
                    else:
                        missing.append(name + (" (a ratio)" if entry["rule"] == "required_for_ratios" else ""))
            if missing:
                out.append(Finding(REQUIRED, "metrics", subject, rules.FAILED, [f"empty: {', '.join(missing)}"],
                                   [f"not set up: {'; '.join(undefined)}"] if undefined else []))
            elif undefined:
                out.append(Finding(REQUIRED, "metrics", subject, rules.NOT_CHECKED, [f"not set up: {'; '.join(undefined)}"]))
            else:
                out.append(Finding(REQUIRED, "metrics", subject, rules.PASSED))

        if not switches["weak_descriptions"]:
            out.append(Finding(DESCRIPTION, "metrics", subject, rules.NOT_CHECKED, ["catalog.checks.weak_descriptions is false"]))
        elif meaning == "retired":
            out.append(Finding(DESCRIPTION, "metrics", subject, NOTHING, [], ["retired"]))
        elif "description" in withheld:
            out.append(Finding(DESCRIPTION, "metrics", subject, rules.NOT_CHECKED,
                               ["the description is withheld: a person is inside it"]))
        else:
            problems = description_problems(metric.get("description"), rubric_rule, phrases)
            out.append(Finding(DESCRIPTION, "metrics", subject, rules.FAILED if problems else rules.PASSED, problems))
    return out


def _status_finding(metric: Mapping[str, Any], subject: str, unmapped: str | None, created: catalog_default.Created | None,
                    log_problem: str | None, block: Mapping[str, Any]) -> Finding:
    if unmapped:
        return Finding(STATUS, "metrics", subject, rules.NOT_CHECKED, [unmapped])
    status, meaning = metric.get("status"), metric.get("meaning")
    if log_problem and meaning == catalog_default.ACCEPTED:
        return Finding(STATUS, "metrics", subject, rules.NOT_CHECKED, [f"whether Countersign created it can't be told: {log_problem}"])
    found = catalog_default.verdict(created, metric, block["statuses"])
    words = [catalog_default.words(found, status)] if found else []
    if found in (catalog_default.PROBLEM, catalog_default.NOT_KNOWN):
        result = rules.FAILED if found == catalog_default.PROBLEM else rules.NOT_CHECKED
        return Finding(STATUS, "metrics", subject, result, words, [f"{status}: {meaning}", catalog_default.NEXT])
    return Finding(STATUS, "metrics", subject, rules.PASSED, [], [f"{status}: {meaning}", *words])


def _held_findings(entries: catalog_entry.Facts) -> list[Finding]:
    """Whether the catalog holds what a person signed for it (C8d): one line per signed entry, none while nothing is signed."""
    if entries.problem:
        return [Finding(HELD, "metrics", "every signed entry", rules.NOT_CHECKED, [entries.problem])]
    return [Finding(HELD, "metrics", e.label, e.result, [e.why] if e.why else [], [e.note] if e.note else [])
            for e in entries.entries]


def _change_lines(saved: Mapping[str, Any], read: Mapping[str, Any]) -> list[str]:
    changes = saved.get("changes") or {}
    head = f"{CHANGED} ({REQUIREMENT[CHANGED]}): "
    if changes.get("since") is None:
        return [head + f"not compared ({changes.get('why', 'no earlier read')})"]
    m = changes.get("metrics") or {}
    if "not_compared" in m:
        return [head + f"not compared ({m['not_compared']})"]
    metrics = {x["uid"]: x for x in read.get("metrics") or []}
    lines = [head + f"{len(m.get('changed', []))} changed, {len(m.get('added', []))} added, "
                    f"{len(m.get('removed', []))} removed since read {changes['since']} (notes, not failures)"]
    for c in m.get("changed", []):
        lines.append(f"    [CHANGED] {_metric_label(metrics.get(c['uid']), c['uid'])}: {', '.join(c['fields'])} changed "
                     f"in the catalog since read {changes['since']}")
    lines += [f"    [ADDED] {_metric_label(metrics.get(uid), uid)}" for uid in m.get("added", [])]
    lines += [f"    [REMOVED] {uid}" for uid in m.get("removed", [])]
    return lines


# ---------------------------------------------------------------- everything

def run(project: Project, now: dt.datetime | None = None, where: str | None = None,
        links: metric_link.Facts = metric_link.NOT_LOOKED_UP, entries: catalog_entry.Facts = catalog_entry.Facts()) -> CatalogReport:
    """Every catalog check on the newest saved read. links: which links are signed (pbi_links.facts), and entries: the signed
    catalog entries (catalog_entries.facts), both looked up by the caller.
    Raises SettingsError on a broken setting."""
    from . import pbip_model
    from .model_rules import load_book
    from .service_scan import identity_patterns_for
    now = now or dt.datetime.now(dt.timezone.utc)
    checked_at = now.isoformat(timespec="seconds")
    adapter = load_setting(project, "adapters.governance_catalog")
    block = load_setting(project, "catalog")
    if adapter == "none":
        return CatalogReport(adapter, "adapters.governance_catalog is none: no catalog is read", None, checked_at=checked_at)
    saved = catalog_store.latest_for(project, adapter)
    stale = catalog_store.freshness(saved, int(block["max_age_hours"]), now)
    if stale:
        return CatalogReport(adapter, stale.removeprefix("not checked: "), saved and saved.get("run_id"),
                             checked_at=checked_at)
    switches = block["checks"]
    read = saved.get("read") or {}
    report = CatalogReport(adapter, None, saved.get("run_id"), checked_at=checked_at)

    plan = pbip_model.models_from_settings(project)
    keys_on_disk: set[str] = set()
    if plan.problem:
        report.findings.append(Finding(METRIC_TABLE, "models", "every model", rules.NOT_CHECKED, [plan.problem]))
    else:
        book = load_book(project, links.choices)
        patterns = identity_patterns_for(project)
        for configured, folder in plan.folders:
            key = pbip_model.model_key(folder.name)
            if where and key != where.lower() and folder.name.lower().removesuffix(".semanticmodel") != where.lower():
                continue
            model = pbip_model.read_model(configured, folder, plan.max_bytes, patterns, ending_rule=plan.ending_rule)
            keys_on_disk.add(model.key)
            found, link_line = _model_findings(model, book, block, read, saved, switches, links)
            report.findings += found
            if link_line:
                report.link_lines.append(link_line)
    if not where:
        for record in read.get("models") or []:
            if record.get("model_key") not in keys_on_disk and not plan.problem:
                report.findings += _record_only(record, block, saved, switches)
        rubric_rule = metric_description_rule(project)
        vague = load_setting(project, "model_checks.descriptions.vague")
        report.findings += _metric_findings(read, saved, block, rubric_rule, vague, switches, catalog_write_log.read_log(project))
        report.findings += _held_findings(entries)
        if switches["changed_since_last_read"]:
            report.change_lines = _change_lines(saved, read)
        else:
            report.change_lines = [f"{CHANGED} ({REQUIREMENT[CHANGED]}): switched off (catalog.checks.changed_since_last_read)"]
    return report


# ---------------------------------------------------------------- the fixture's expected results

def expected_rows(project: Project) -> dict[str, Any]:
    return json.loads((project.root / FIXTURE_EXPECTED).read_text(encoding="utf-8"))


def compare_expected(report: CatalogReport, expected: Mapping[str, Any], groups: Iterable[str]) -> list[str]:
    """Differences between the report's findings in `groups` and the expected rows (every field). The R-063 notes depend
    on the reads saved before, so they are never compared."""
    wanted = {(r["rule"], r["group"], r["subject"]): r for r in expected["rows"]}
    got = {(f.rule_id, f.group, f.subject): f.as_row() for f in report.findings if f.group in set(groups)}
    diffs = []
    for key in sorted(set(wanted) | set(got)):
        w, g = wanted.get(key), got.get(key)
        if g is None:
            diffs.append(f"missing: {' '.join(key)} (expected {w['status']})")
        elif w is None:
            diffs.append(f"unexpected: {' '.join(key)} ({g['status']})")
        else:
            for part in ("status", "reasons", "notes"):
                if g[part] != w[part]:
                    diffs.append(f"{' '.join(key)}: {part} {g[part]}, expected {w[part]}")
    return diffs
