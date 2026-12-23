"""Signed links between Power BI measures and catalog metrics (Connectors C8c; docs/plans/catalog_links.md): what sign.py signs,
each link's status, and what the catalog checks need to know about signatures. Only a person's side of Countersign loads this.

Item ID: pbilink:<model>:<lineageTag>, so renaming a measure voids nothing. Two choices (R-057): "this measure is that catalog
metric", or "this is a supporting measure". What a signature covers is in metric_link.py.

    load_catalog(project)          the newest saved read, as links need it, or why it can't be used
    statuses(project, models, ...) every signed link and every annotation found in a model, each with its status:
        signed            and the model's annotation says so
        not in model yet  signed; the model has no annotation, or one without this signature
        changed           the model's annotation names something other than what was signed
        not signed        an annotation nobody signed; revoked: one whose signature was withdrawn
        not checked       no such measure any more, a shared lineageTag, an unreadable annotation, no usable catalog read,
                          or the metric isn't in the catalog
    to_sign(...)                   one link as it would be signed, every refusal and warning worked out
    propose(...)                   what a batch offers for a measure: the metric with the same words as its name, among those the
                                   catalog lists for the model, or "supporting" by the convention. No AI, and nothing else guessed
    endings(...)                   the metric ending of every linked measure: in the model, missing, out of date, without a
                                   signed link, waiting for a signed description, or not checked. It is built from the signed
                                   link and the newest read (expected_ending); nobody signs it, and it never voids a signature
    facts(project)                 the same statuses as plain data, for catalog_rules.py, which may not read the ledger

A link never waits for, or changes, the metric's status in the catalog. A made-up catalog (stand_in) can be read and checked, but
nothing can be signed against it, or written from it, outside a test run in a temporary project.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from . import catalog_store, dbt_state, ledger, metric_ending, metric_link, model_drafting as md, pbi_items, rules, snapshots
from .catalog import catalog_key_for
from .fingerprint import fingerprint
from .items import Item
from .ledger_store import ledger_store
from .metric_ending import EndingRule
from .metric_link import Fact, Facts
from .model_rules import supporting_by_convention
from .pbip_model import Measure
from .project import DEFAULT_ROOT, Project
from .scan_store import ScanStoreError
from .settings import load_setting

NOT_IN_MODEL = pbi_items.NOT_IN_MODEL
CHANGED_IN_MODEL = "the link in the model isn't the signed one"
NOT_CHECKED = pbi_items.NOT_CHECKED
STATUSES = (ledger.SIGNED, NOT_IN_MODEL, CHANGED_IN_MODEL, ledger.REVOKED, ledger.UNSIGNED, NOT_CHECKED)
STANDING = (ledger.SIGNED, NOT_IN_MODEL)
NO_ID = "no ID yet"
STAND_IN = ("the newest catalog read is the made-up catalog, so nothing can be signed against it: read the real one first "
            "(python scripts/scan_catalog.py --read --live)")
STAND_IN_WRITE = STAND_IN.replace("signed against", "written from")
ENDING_RIGHT, ENDING_MISSING, ENDING_OLD = "metric ending in model", "metric ending missing", "metric ending out of date"
ENDING_UNSIGNED, ENDING_WAITS = "metric ending without a signed link", "metric ending waits for the signed description"
ENDING_NOT_CHECKED = "metric ending not checked"
ENDING_RESULT = {ENDING_RIGHT: rules.PASSED, ENDING_MISSING: rules.FAILED, ENDING_OLD: rules.FAILED,
                 ENDING_UNSIGNED: rules.FAILED, ENDING_WAITS: rules.NOT_CHECKED, ENDING_NOT_CHECKED: rules.NOT_CHECKED}


# ---------------------------------------------------------------- the catalog, as links need it

@dataclass
class Catalog:
    problem: str | None = None                        # why the newest read can't be used
    key: str | None = None
    run_id: str | None = None
    metrics: dict[str, dict] = field(default_factory=dict)          # stable ID -> the saved metric
    covered: dict[str, list[str]] = field(default_factory=dict)     # model key -> stable IDs the catalog lists for it
    stand_in: bool = False
    complete: bool = False
    named: bool = False                               # catalog.id is set, so a link can hold the catalog's key
    statuses: Mapping[str, str] = field(default_factory=dict)
    level: str = "restricted"                         # catalog.sensitivity
    saved: Mapping[str, Any] | None = None            # the whole saved read (catalog entries need its properties and time)

    def label(self, uid: str | None) -> str:
        metric = self.metrics.get(uid) if uid else None
        if metric is None:
            return str(uid)
        return f"{metric.get('display_id') or NO_ID} {metric.get('display_name') or metric.get('name') or '(name withheld)'}"

    def find(self, wanted: str) -> list[str]:
        """The stable IDs a person's text could mean: a display ID (capitals don't matter) or a stable ID."""
        return [u for u, m in self.metrics.items()
                if u == wanted or (m.get("display_id") or "").casefold() == wanted.casefold()]


def load_catalog(project: Project, now: dt.datetime | None = None) -> Catalog:
    """The newest saved read of the configured catalog. Raises SettingsError on a broken setting; calls no catalog."""
    adapter = load_setting(project, "adapters.governance_catalog")
    block = load_setting(project, "catalog")
    found = Catalog(named=block["id"] is not None, statuses=block["statuses"], level=block["sensitivity"])
    if adapter == "none":
        found.problem = "no catalog is configured (adapters.governance_catalog is none)"
        return found
    try:
        saved = catalog_store.latest_for(project, adapter)
    except ScanStoreError as e:
        found.problem = str(e)
        return found
    if saved is not None:
        found.saved = saved
        found.key, found.run_id = saved.get("catalog_key"), saved.get("run_id")
        found.stand_in, found.complete = bool(saved.get("stand_in")), saved.get("complete") is True
    stale = catalog_store.freshness(saved, int(block["max_age_hours"]), now)
    part = ((saved or {}).get("parts") or {}).get("metrics") or {}
    if stale:
        found.problem = stale.removeprefix("not checked: ")
    elif block["id"] is not None and found.key != catalog_key_for(block["id"], adapter, ""):
        found.problem = f"read {found.run_id} was saved under another catalog.id: run python scripts/scan_catalog.py --read"
    elif part.get("state") != catalog_store.PRESENT:
        found.problem = f"its metrics are {part.get('state', 'missing')} in read {found.run_id}"
    if found.problem:
        return found
    read = saved["read"]
    found.metrics = {m["uid"]: m for m in read.get("metrics") or []}
    found.covered = {r["model_key"]: list(r.get("metrics") or []) for r in read.get("models") or [] if r.get("model_key")}
    return found


def stand_in_accepted(project: Project) -> bool:
    """Only a test run in a temporary project may sign against the made-up catalog, as with stand-in build results."""
    return dbt_state.stand_ins_accepted() and project.root.resolve() != DEFAULT_ROOT.resolve()


# ---------------------------------------------------------------- statuses

@dataclass
class LinkStatus:
    item: str                                         # pbilink:<model>:<lineageTag>; "" when the measure has no lineageTag
    status: str
    model: str
    measure: str | None = None                        # the measure's item key (pbi:...), when it is in the model
    entry: dict | None = None
    definition: dict | None = None                    # the signed definition, when there is a readable one
    reason: str = ""
    target: str = ""                                  # what it links, in words: "MET-0101 Net revenue", "supporting measure"
    shown: str = ""                                   # the measure's item key, safe to print; "" when it isn't in the model
    note: str = ""                                    # the catalog's status, when a person should know it. Never blocks

    @property
    def counts_as_signed(self) -> bool:
        return self.status == ledger.SIGNED


def latest_entries(project: Project) -> dict[str, dict]:
    return {k: e for k, e in ledger.latest_by_item(ledger.entries(ledger_store(project))).items() if metric_link.is_link(k)}


def _measures(models: pbi_items.Models) -> dict[str, tuple[md.ModelRun, md.Target]]:
    return {k: v for k, v in models.items.items() if isinstance(v[1].item, Measure)}


def _by_tag(models: pbi_items.Models) -> dict[tuple[str, str], list[str]]:
    found: dict[tuple[str, str], list[str]] = {}
    for key, (run, target) in _measures(models).items():
        if target.item.lineage_tag:
            found.setdefault((run.key, target.item.lineage_tag), []).append(key)
    return found


def signed_before(project: Project, item: str) -> set[str]:
    """The fingerprint of everything ever signed for one link: what the writer may have put in the model."""
    return {e["fingerprint"] for e in ledger.entries(ledger_store(project)) if e["item"] == item and e.get("action") == "sign"}


def fingerprint_of(annotation: Mapping[str, Any], item: str) -> str | None:
    """The fingerprint a signature for exactly this annotation has; None when the annotation doesn't carry it."""
    definition = metric_link.definition(metric_link.model_of(item) or "", item.split(":", 2)[-1],
                                        catalog=annotation["catalog"], metric=annotation["metric"])
    found = fingerprint(definition)
    return found if annotation["signed"] == metric_link.short(found) else None


def in_words(link: Mapping[str, Any], catalog: Catalog) -> str:
    return "supporting measure" if link["classification"] == metric_link.SUPPORTING else catalog.label(link["metric"])


def catalog_note(metric: Mapping[str, Any], catalog: Catalog) -> tuple[str, bool]:
    """(what to say about the metric's status in the catalog, whether a person should look closer)."""
    word, meaning = metric.get("status"), metric.get("meaning")
    if word is None:
        return "no status in the catalog", False
    if meaning is None:
        return f"status {word} isn't in catalog.statuses", True
    if meaning == "retired":
        return f"{word} in the catalog: retired", True
    if meaning != "accepted":
        return f"{word} in the catalog. A link doesn't need an approved metric", False
    return "", False


def _status_of(project: Project, models: pbi_items.Models, catalog: Catalog, item: str, entry: dict | None,
               keys: list[str]) -> LinkStatus:
    """One link. keys: the measures with this lineageTag."""
    result = LinkStatus(item, NOT_CHECKED, metric_link.model_of(item) or "", keys[0] if len(keys) == 1 else None, entry)
    measure = models.items[keys[0]][1].item if len(keys) == 1 else None
    result.shown = shown_measure(models, result.measure) if result.measure else ""
    annotation = measure.metric_link if measure is not None else None
    if entry is not None and entry.get("action") == "sign":
        try:
            result.definition = snapshots.read_snapshot(project, entry["fingerprint"])
        except snapshots.SnapshotError as e:
            result.reason = str(e)
            return result
        if result.definition is None:
            result.reason = "its signed definition isn't in governance/signed/"
            return result
        result.target = in_words(result.definition, catalog)
    elif annotation is not None:
        result.target = in_words(annotation, catalog)
    if entry is not None and entry.get("action") == "revoke" and annotation is None and (measure is None or not measure.link_problem):
        result.status = ledger.REVOKED
        return result
    if len(keys) > 1:
        result.reason = f"{len(keys)} measures share this lineageTag"
        return result
    if measure is None:
        run = next((r for r in models.runs if r.key == result.model), None)
        result.reason = (models.problem or (run.refused if run is not None else None)
                         or "no measure in the model has this lineageTag any more")
        return result
    if measure.link_problem:
        result.reason = f"the Countersign_MetricLink annotation isn't valid ({measure.link_problem})"
        return result
    if entry is None or entry.get("action") == "revoke":
        result.status = ledger.UNSIGNED if entry is None else ledger.REVOKED
        result.reason = "nobody signed the link in the model" if entry is None else "its annotation is still in the model"
        return result
    signed = result.definition
    if annotation is None:
        result.status = NOT_IN_MODEL
        return result
    if not metric_link.same_target(annotation, signed):
        if fingerprint_of(annotation, item) in signed_before(project, item):
            result.status = NOT_IN_MODEL
            result.reason = f"the model still says {in_words(annotation, catalog)}, which was signed before"
            return result
        result.status = CHANGED_IN_MODEL
        result.reason = f"the model says {in_words(annotation, catalog)}"
        return result
    if annotation["signed"] != metric_link.short(entry["fingerprint"]):
        result.status, result.reason = NOT_IN_MODEL, "the model names it without this signature"
        return result
    if signed["classification"] == metric_link.SUPPORTING:
        result.status = ledger.SIGNED
        return result
    if catalog.problem:
        result.reason = catalog.problem
    elif catalog.key != signed["catalog"]:
        result.reason = f"it names another catalog ({signed['catalog']}), not the one read ({catalog.key})"
    elif signed["metric"] not in catalog.metrics:
        result.reason = f"metric {signed['metric']} is no longer in the catalog (read {catalog.run_id})"
    else:
        result.status = ledger.SIGNED
        result.note = catalog_note(catalog.metrics[signed["metric"]], catalog)[0]
    return result


def statuses(project: Project, models: pbi_items.Models, catalog: Catalog) -> list[LinkStatus]:
    """Every link the ledger has an entry for, and every annotation in a model, in the models' order."""
    latest, by_tag = latest_entries(project), _by_tag(models)
    found, seen = [], set()
    for key, (run, target) in _measures(models).items():
        measure = target.item
        if not measure.lineage_tag:
            if measure.metric_link or measure.link_problem:
                found.append(LinkStatus("", NOT_CHECKED, run.key, key, shown=shown_measure(models, key),
                                        reason="the measure has no lineageTag"))
            continue
        item = metric_link.link_id(run.key, measure.lineage_tag)
        if item in seen or not (item in latest or measure.metric_link or measure.link_problem):
            continue
        seen.add(item)
        found.append(_status_of(project, models, catalog, item, latest.get(item), by_tag[(run.key, measure.lineage_tag)]))
    return found + [_status_of(project, models, catalog, k, e, []) for k, e in latest.items() if k not in seen]


def shown_measure(models: pbi_items.Models, key: str) -> str:
    """A measure's item key, safe to print."""
    run, target = models.items[key]
    return md.HIDDEN_ITEM if pbi_items.person_inside(run.context, target) else key


@dataclass
class ModelReport:
    name: str                                         # safe to show
    key: str
    counts: dict[str, int]
    undecided: int = 0                                # visible business measures with no signed link and no signed choice
    endings: dict[str, int] = field(default_factory=dict)      # metric endings by status

    def line(self) -> str:
        words = {ledger.SIGNED: "signed and in the model", ledger.UNSIGNED: "in the model but not signed",
                 ledger.REVOKED: "revoked", CHANGED_IN_MODEL: "changed in the model since signing"}
        always = (ledger.SIGNED, NOT_IN_MODEL)
        return (f"{self.name}: " + "; ".join(f"{self.counts.get(s, 0)} {words.get(s, s)}" for s in STATUSES
                                             if s in always or self.counts.get(s))
                + f"; {self.undecided} business measure(s) with no signed link")

    def ending_line(self) -> str | None:
        """None when no measure has a metric ending or should have one."""
        if not self.endings:
            return None
        words = {ENDING_RIGHT: "in the model", ENDING_MISSING: "missing", ENDING_OLD: "out of date",
                 ENDING_UNSIGNED: "without a signed link", ENDING_WAITS: "waiting for the signed description",
                 ENDING_NOT_CHECKED: "not checked"}
        return f"{self.name}: metric endings: " + "; ".join(f"{self.endings.get(s, 0)} {w}" for s, w in words.items()
                                                            if self.endings.get(s) or s in (ENDING_RIGHT, ENDING_MISSING))


@dataclass
class Report:
    problem: str | None
    models: list[ModelReport]
    links: list[LinkStatus]

    @property
    def lines(self) -> list[str]:
        return [f"Not checked: {self.problem}"] if self.problem else [
            line for m in self.models for line in (m.line(), m.ending_line()) if line]

    @property
    def changed(self) -> list[LinkStatus]:
        """Signed, and the model now names something else: an edited item, to verify."""
        return [s for s in self.links if s.status == CHANGED_IN_MODEL]

    @property
    def missing(self) -> list[LinkStatus]:
        return [s for s in self.links if s.status == NOT_CHECKED and s.entry is not None]


def report(project: Project, models: pbi_items.Models | None = None, now: dt.datetime | None = None) -> Report:
    """Read only. For sign.py and the Status screen."""
    models = models or pbi_items.load(project)
    if models.problem:
        return Report(models.problem, [], [])
    catalog = load_catalog(project, now)
    found = statuses(project, models, catalog)
    held = endings(project, models, catalog, found)
    decided = {s.measure for s in found if s.status in (*STANDING, CHANGED_IN_MODEL) or (s.status == NOT_CHECKED and s.entry)}
    reports = []
    for run in models.runs:
        if run.context is None:
            continue
        counts: dict[str, int] = {}
        for s in found:
            if s.model == run.key:
                counts[s.status] = counts.get(s.status, 0) + 1
        undecided = sum(1 for key, (item_run, target) in _measures(models).items()
                        if item_run is run and not target.supporting and key not in decided)
        per_ending: dict[str, int] = {}
        for e in held:
            if e.model == run.key:
                per_ending[e.status] = per_ending.get(e.status, 0) + 1
        reports.append(ModelReport(run.name, run.key, counts, undecided, per_ending))
    return Report(None, reports, found)


# ---------------------------------------------------------------- what the catalog checks need

def _fact(s: LinkStatus) -> Fact:
    named = s.definition or {}
    signed_as = f"signed as {s.target}"
    if s.status == ledger.SIGNED:
        return Fact(s.model, s.measure, s.item, named.get("metric"), rules.PASSED,
                    note=signed_as + (f"; {s.note}" if s.note else ""))
    if s.status == NOT_CHECKED:
        return Fact(s.model, s.measure, s.item, named.get("metric"), rules.NOT_CHECKED, s.reason)
    why = {NOT_IN_MODEL: f"{signed_as}, but not in the model yet",
           CHANGED_IN_MODEL: f"{signed_as}, but {s.reason}",
           ledger.REVOKED: f"its signature was revoked, but the model still links {s.target}",
           ledger.UNSIGNED: f"the model says {s.target}, and nobody signed that"}[s.status]
    return Fact(s.model, s.measure, s.item, named.get("metric"), rules.FAILED, why, waiting=s.status == NOT_IN_MODEL)


def facts(project: Project, now: dt.datetime | None = None, models: pbi_items.Models | None = None) -> Facts:
    """Which links and choices are signed. Raises SettingsError on a broken setting."""
    store = ledger_store(project)
    broken = ledger.verify_chain(store) + ledger.verify_entries(store)
    if broken:
        return Facts(f"the sign-off ledger has problems: {broken[0]}")
    models = models or pbi_items.load(project)
    if models.problem:
        return Facts(models.problem)
    catalog = load_catalog(project, now)
    links = statuses(project, models, catalog)
    held = tuple(Fact(e.model, e.measure, "", None, ENDING_RESULT[e.status], "" if e.status == ENDING_RIGHT else e.words)
                 for e in endings(project, models, catalog, links))
    links = [s for s in links if not (s.status == ledger.REVOKED and not s.reason)]
    return Facts(None, tuple(map(_fact, links)), held, pbi_items.signed_choices(project))


def signed_in_files(project: Project) -> set[str]:
    """The measures whose link in the model file is the one a person signed: the ledger, its signed definitions and the model files
    only, so it says the same on every computer. Whether the metric is still in the catalog is facts()'s to say."""
    store = ledger_store(project)
    models = pbi_items.load(project)
    if ledger.verify_chain(store) + ledger.verify_entries(store) or models.problem:
        return set()
    by_tag, entries, found = _by_tag(models), latest_entries(project), set()
    for (model, tag), keys in by_tag.items():
        item = metric_link.link_id(model, tag)
        entry, annotation = entries.get(item), models.items[keys[0]][1].item.metric_link
        if len(keys) != 1 or entry is None or entry.get("action") != "sign" or annotation is None:
            continue
        try:
            signed = snapshots.read_snapshot(project, entry["fingerprint"])
        except snapshots.SnapshotError:
            continue
        if signed and metric_link.same_target(annotation, signed) and annotation["signed"] == metric_link.short(entry["fingerprint"]):
            found.add(keys[0])
    return found


# ---------------------------------------------------------------- the metric ending (section 7)

@dataclass
class EndingStatus:
    model: str
    measure: str                                      # its item key
    shown: str                                        # the same, safe to print
    status: str
    reason: str = ""

    @property
    def words(self) -> str:
        return self.status + (f": {self.reason}" if self.reason else "")


def expected_ending(catalog: Catalog, signed: Mapping[str, Any], rule: EndingRule) -> tuple[str | None, str]:
    """(the ending a signed link gives, why there can't be one)."""
    if catalog.problem:
        return None, catalog.problem
    if catalog.key != signed["catalog"]:
        return None, f"its link names another catalog ({signed['catalog']}), not the one read ({catalog.key})"
    metric = catalog.metrics.get(signed["metric"])
    if metric is None:
        return None, f"metric {signed['metric']} is no longer in the catalog (read {catalog.run_id})"
    if {"display_name", "metric_id", *(() if metric.get("display_name") else ("name",))} & set(metric.get("withheld") or {}):
        return None, "the metric's name or ID is withheld: a person is inside it"
    name = metric.get("display_name") or metric.get("name")
    if not metric.get("display_id") or not name:
        return None, f"the metric has {'no ID' if name else 'no name'} yet in the catalog"
    ending, why = rule.build(name, metric["display_id"])
    return ending, why or ""


def link_of(links: list[LinkStatus], run: md.ModelRun, key: str, measure: Measure) -> LinkStatus | None:
    """A measure's link among statuses()."""
    item = metric_link.link_id(run.key, measure.lineage_tag) if measure.lineage_tag else None
    return next((s for s in links if (s.item == item if item else s.measure == key)), None)


def _ending_status(run: md.ModelRun, measure: Measure, catalog: Catalog, link: LinkStatus | None,
                   body: pbi_items.PbiStatus) -> tuple[str, str] | None:
    """(status, reason), or None when the measure has no ending and no signed metric. body: its description's status."""
    signed = link.definition if link is not None else None
    if link is not None and link.status == NOT_CHECKED and (signed is None or link.measure is None):
        return (ENDING_NOT_CHECKED, link.reason) if measure.ending or link.entry is not None else None
    uid = (signed or {}).get("metric")
    if not measure.ending and not uid:
        return None
    if body.status in (pbi_items.CHANGED_IN_MODEL, pbi_items.NOT_CHECKED):
        return ENDING_NOT_CHECKED, body.reason or "its description can't be checked"
    if not uid:
        return ENDING_UNSIGNED, f"the model says {_quoted(run, measure.ending)}"
    wanted, why = expected_ending(catalog, signed, run.context.model.ending_rule)
    if wanted is None:
        return ENDING_NOT_CHECKED, why
    if not body.counts_as_signed:
        return ENDING_WAITS, f"the description is {body.status}"
    if not measure.ending:
        return ENDING_MISSING, ""
    if metric_ending.one_line(measure.ending) == wanted:
        return ENDING_RIGHT, ""
    return ENDING_OLD, f"the model says {_quoted(run, measure.ending)}, the catalog says {_quoted(run, wanted)}"


def _quoted(run: md.ModelRun, text: str) -> str:
    return "(not shown: a person is inside it)" if run.context.patterns.found_in(text) else f'"{metric_ending.one_line(text)}"'


def endings(project: Project, models: pbi_items.Models, catalog: Catalog, links: list[LinkStatus],
            bodies: Mapping[str, pbi_items.PbiStatus] | None = None) -> list[EndingStatus]:
    """The metric ending of every measure that has one or should. links: statuses(). bodies: pbi_items.statuses(), when the
    caller already has them."""
    found = []
    for key, (run, target) in _measures(models).items():
        link = link_of(links, run, key, target.item)
        if link is None and not target.item.ending:
            continue
        bodies = pbi_items.statuses(project, models) if bodies is None else bodies
        said = _ending_status(run, target.item, catalog, link, bodies[key])
        if said is not None:
            found.append(EndingStatus(run.key, key, shown_measure(models, key), *said))
    return found


def cannot_write_from(project: Project, catalog: Catalog) -> str | None:
    """Why no metric's name or ID may be written into a model from this read. Only public models are written, and their files
    are in git, so the catalog has to be public too."""
    if catalog.problem:
        return f"the catalog: {catalog.problem}"
    if not catalog.complete:
        return f"catalog read {catalog.run_id} is incomplete: read it again"
    if catalog.stand_in and not stand_in_accepted(project):
        return STAND_IN_WRITE
    if catalog.level != pbi_items.SIGNABLE_LEVEL:
        return f"the catalog's level is {catalog.level}: its metric names can't go into a public model, whose files are in git"
    return None


def annotation_for(signed: Mapping[str, Any], entry: Mapping[str, Any], catalog: Catalog) -> dict[str, Any]:
    """The Countersign_MetricLink value that says what was signed."""
    short = metric_link.short(entry["fingerprint"])
    if signed["classification"] == metric_link.SUPPORTING:
        return {"v": 1, "classification": metric_link.SUPPORTING, "signed": short}
    return {"v": 1, "catalog": signed["catalog"], "metric": signed["metric"],
            "id": catalog.metrics[signed["metric"]].get("display_id"), "signed": short}


# ---------------------------------------------------------------- one link, ready to sign

@dataclass(frozen=True)
class Wish:
    """What the person asked to sign: a measure (its item key, or its link's item ID), and a metric or "supporting"."""
    measure: str
    metric: str | None = None                         # a display ID or a stable ID
    supporting: bool = False


@dataclass
class ToSign:
    key: str                                          # the link's item ID, or the measure safe to show
    item: Item | None = None
    status: str = ledger.UNSIGNED
    already: bool = False
    problems: list[str] = field(default_factory=list)
    not_checked: list[str] = field(default_factory=list)
    attention: list[str] = field(default_factory=list)       # it can be signed; a batch leaves it out until it is added back
    notes: list[str] = field(default_factory=list)
    shown: list[str] = field(default_factory=list)           # what the person reads before confirming


def _find(models: pbi_items.Models, ref: str) -> tuple[str | None, str | None]:
    """(the measure's item key, why there is none)."""
    if metric_link.is_link(ref):
        keys = _by_tag(models).get((metric_link.model_of(ref) or "", ref.split(":", 2)[-1]), [])
        return (keys[0], None) if len(keys) == 1 else \
            (None, "no measure has this lineageTag" if not keys else f"{len(keys)} measures share this lineageTag")
    run, target, why = models.find(ref) if pbi_items.is_pbi(ref) else (None, None, "name the measure by its item ID "
                                                                       "(pbi:<model>:measure:<table>:<measure>)")
    if target is None:
        return None, why
    return (ref, None) if isinstance(target.item, Measure) else (None, "only a measure can be linked to a metric")


def to_sign(project: Project, models: pbi_items.Models, catalog: Catalog, wish: Wish,
            found: list[LinkStatus] | None = None) -> ToSign:
    """Everything that must be true of the link. Who signs is signing.py's job. found: statuses(), when already worked out."""
    key, why = _find(models, wish.measure)
    if key is None:
        failed = ToSign(wish.measure if pbi_items.is_pbi(wish.measure) or metric_link.is_link(wish.measure) else "(this item)")
        (failed.not_checked if (why or "").startswith("not checked: ") else failed.problems).append(
            (why or "").removeprefix("not checked: "))
        return failed
    run, target = models.items[key]
    if pbi_items.person_inside(run.context, target):
        return ToSign(md.HIDDEN_ITEM, problems=[pbi_items.PERSON_INSIDE])
    measure = target.item
    result = ToSign(key)
    if run.level != pbi_items.SIGNABLE_LEVEL:
        result.problems.append(f"the model's level is {run.level}: only links in a public model can be signed for now, because "
                               "signed definitions are kept in git")
    if run.context.level.problem:
        result.not_checked.append(run.context.level.problem)
    if (wish.metric is None) == (not wish.supporting):
        result.problems.append("say which metric it is (--metric), or that it is a supporting measure (--supporting)")
    if not measure.lineage_tag:
        result.problems.append("it has no lineageTag, which a link is signed on: save the model in Desktop first")
    elif len(_by_tag(models)[(run.key, measure.lineage_tag)]) > 1:
        result.not_checked.append("two measures share its lineageTag: give one a new one first")
    if result.problems or result.not_checked:
        return result
    item_id = metric_link.link_id(run.key, measure.lineage_tag)
    found = statuses(project, models, catalog) if found is None else found
    before = next((s for s in found if s.item == item_id), None)
    result.status = before.status if before else ledger.UNSIGNED
    uid = None
    if not wish.supporting:
        uid = _metric(project, catalog, wish.metric, result)
        if uid is None:
            return result
    definition = metric_link.definition(run.key, measure.lineage_tag, catalog=catalog.key if uid else None, metric=uid)
    result.key = item_id
    result.item = Item(id=item_id, kind=metric_link.KIND, name=measure.name, model=run.key, owner=run.owner,
                       definition=definition, source_files=[])
    if before is not None and before.definition is not None and before.entry["fingerprint"] == fingerprint(definition):
        result.already = True
        return result
    if before is not None and before.definition is not None:
        result.notes.append(f"replaces the signed choice: {before.target}")
    by_convention = supporting_by_convention(run.context.book, measure)
    if uid is None:
        if not by_convention:
            result.attention.append("it isn't hidden or in a folder for supporting measures, so readers see it as a business metric")
    else:
        _look_closer(run, key, uid, by_convention, catalog, found, result)
    if measure.link_problem:
        result.attention.append(f"the model holds a link that can't be read ({measure.link_problem})")
    elif measure.metric_link and not metric_link.same_target(measure.metric_link, definition):
        result.attention.append(f"the model's annotation says {in_words(measure.metric_link, catalog)}")
    result.shown = _shown(project, models, catalog, key, uid)
    return result


def _metric(project: Project, catalog: Catalog, wanted: str, result: ToSign) -> str | None:
    """The metric's stable ID, or None with the reason in result."""
    if not catalog.named:
        result.problems.append("catalog.id isn't set in organization.yml: a link holds the catalog's name, so give it one first")
    if catalog.problem:
        result.not_checked.append(f"the catalog: {catalog.problem}")
    elif not catalog.complete:
        result.not_checked.append(f"catalog read {catalog.run_id} is incomplete: read it again")
    elif catalog.stand_in and not stand_in_accepted(project):
        result.problems.append(STAND_IN)
    if result.problems or result.not_checked:
        return None
    uids = catalog.find(wanted)
    if len(uids) != 1:
        result.problems.append(f"catalog read {catalog.run_id} has {'no metric' if not uids else f'{len(uids)} metrics'} with this "
                               "ID (python scripts/scan_catalog.py --metrics lists them)")
        return None
    return uids[0]


def _look_closer(run: md.ModelRun, key: str, uid: str, by_convention: bool, catalog: Catalog, found: list[LinkStatus],
                 result: ToSign) -> None:
    if uid not in catalog.covered.get(run.key, []):
        result.attention.append(f"the catalog doesn't list this metric for {run.key}")
    others = [s for s in found if s.measure not in (None, key) and s.model == run.key and s.status != ledger.REVOKED
              and _links(s, uid)]
    if others:
        result.attention.append(f"{len(others)} other measure(s) in the model link the same metric")
    if by_convention:
        result.attention.append("it is hidden or in a folder for supporting measures")
    note, closer = catalog_note(catalog.metrics[uid], catalog)
    if note:
        (result.attention if closer else result.notes).append(note)
    if not catalog.metrics[uid].get("display_id"):
        result.notes.append("the metric has no ID yet in the catalog")


def _links(s: LinkStatus, uid: str) -> bool:
    return s.definition is not None and s.definition.get("metric") == uid


def _shown(project: Project, models: pbi_items.Models, catalog: Catalog, key: str, uid: str | None) -> list[str]:
    """The measure beside the metric, for the person to compare. Only a public model gets this far."""
    run, target = models.items[key]
    measure = target.item
    lines = [f"measure: {key}", f"formula: {' '.join((measure.expression or '(none)').split())}",
             f"description: {' '.join((measure.description or '(none)').split())}"]
    if uid is None:
        return lines + ["signed as: a supporting measure, no metric"]
    metric = catalog.metrics[uid]
    held = metric.get("attributes") or {}
    withheld = metric.get("withheld") or {}
    said = "(withheld: a person is inside it)" if "description" in withheld else (metric.get("description") or "(none)")
    lines.append(f"signed as: {catalog.label(uid)}")
    lines.append(f"metric's definition: {' '.join(str(said).split())}")
    kind, unit, method = (held.get(f) for f in ("calculation_type", "unit", "methodology"))
    lines.append(f"metric's type and unit: {kind or 'no type'}, {unit or 'no unit'}" + (f"; calculation: {method}" if method else ""))
    return lines


# ---------------------------------------------------------------- what a batch offers

def _words(text: str | None) -> str:
    return re.sub(r"[\s_]+", " ", text or "").strip().casefold()


def propose(run: md.ModelRun, measure: Measure, key: str, catalog: Catalog) -> tuple[Wish | None, str]:
    """(what to sign for a measure, or why nothing is offered)."""
    if supporting_by_convention(run.context.book, measure):
        return Wish(key, supporting=True), ""
    if catalog.problem:
        return None, f"not checked: the catalog: {catalog.problem}"
    same = [u for u in catalog.covered.get(run.key, []) if u in catalog.metrics and _words(measure.name) in (
        _words(catalog.metrics[u].get("display_name")), _words(catalog.metrics[u].get("name")))]
    if len(same) != 1:
        return None, (f"no proposal: {'no metric' if not same else f'{len(same)} metrics'} the catalog lists for {run.key} "
                      f"{'has' if not same else 'have'} its name. Sign it on its own with --link and --metric")
    return Wish(key, metric=same[0]), ""


def offers(models: pbi_items.Models, catalog: Catalog, links: list[LinkStatus]):
    """For a batch: (run, measure key safe to show, its link's status or None, the wish or None, why there is none) for every
    measure of every model. links: statuses()."""
    found = {s.item: s for s in links if s.item}
    for key, (run, target) in _measures(models).items():
        tag = target.item.lineage_tag
        status = found.get(metric_link.link_id(run.key, tag)) if tag else None
        wish, why = propose(run, target.item, key, catalog)
        yield run, shown_measure(models, key), status, wish, why
