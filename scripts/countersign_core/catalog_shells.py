"""Shells (Connectors C8d, commit 3; docs/catalog_writes.md): a person's side of "make a new catalog metric from this measure".
Only a person's side of Countersign loads this. It calls no catalog and no AI, and it never makes a metric itself.

    unmatched(state, model)            every business measure with no signed metric, beside the catalog's metrics with the same or a
                                       near name (metric_match.py)
    prepare(state, measure, not_these) writes a shell file into drafts/catalog/ (git-ignored). Refused while a metric has the same
                                       name, or a near one hasn't been turned down by its ID
    to_sign(state, ref)                a shell as it would be signed: the file holds the two names and the IDs turned down, and
                                       everything else is read again from the measure: its signed description, its calculation, unit
                                       and formula
    statuses(state)                    every signed shell: not created yet, created (the write log ties it to the metric's stable
                                       ID), revoked, not checked
    writable(state, status)            whether a signed shell can still be created as it was signed

A shell needs a whole, fresh and real read: a page that is missing could hide the metric. Only a public model and a public catalog for
now, because signed text is kept in git. Once its metric is made a shell is done: it is never offered or created again.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import yaml

from . import catalog_entries, catalog_entry, catalog_write_log, formula_fit, ledger, metric_link, metric_match, model_drafting as md, pbi_items, pbi_links
from . import snapshots
from .catalog_entries import EntryError, SIGNABLE_LEVEL, State, ToSign, _from_measure, _safe, usable_catalog, value_problems
from .catalog_entry import FORMULA, MEASURE, TYPED
from .catalog_store import _when
from .fingerprint import fingerprint
from .identity import Identity, acting
from .items import Item
from .project import Project
from .model_pieces import STRIP_COMMENTS, strip_expression

NOT_CREATED = "signed, not created in the catalog yet"
CREATED = "created in the catalog"
NOT_CHECKED = pbi_items.NOT_CHECKED
STATUSES = (NOT_CREATED, CREATED, ledger.REVOKED, NOT_CHECKED)
NAME = re.compile(r"[a-z][a-z0-9_]{0,127}")
# What the measure's calculation and format are called in the catalog. A unit that isn't here is left out.
TYPE_WORDS = {k: k for k in (formula_fit.SUM, formula_fit.COUNT, formula_fit.AVERAGE, formula_fit.MIN, formula_fit.MAX, formula_fit.RATIO)}
UNIT_WORDS = {formula_fit.DOLLARS: "DOLLARS", formula_fit.PERCENT: "PERCENTAGE"}
SHOWN = {"name": "name", "display_name": "display name", "description": "definition", "calculation_type": "calculation", "unit": "unit",
         "methodology": "formula"}


# ---------------------------------------------------------------- the match check

@dataclass
class MeasureMatch:
    key: str                                           # the measure's item key
    shown: str                                         # the same or its name, safe to print
    found: metric_match.Match
    created: str | None = None                         # the metric its shell made: only the link is missing


@dataclass
class ModelMatch:
    key: str
    problem: str | None = None
    measures: list[MeasureMatch] = field(default_factory=list)


@dataclass
class Unmatched:
    problem: str | None                                # nothing can be matched, and why
    models: list[ModelMatch] = field(default_factory=list)


def read_problem(state: State) -> str | None:
    """Why the newest read can't tell whether a metric is missing: it must be whole, fresh and real."""
    catalog = state.catalog
    if catalog.problem:
        return catalog.problem
    if not catalog.complete:
        return f"catalog read {catalog.run_id} is incomplete, and a missing part could hide the metric: read it again"
    if catalog.stand_in and not pbi_links.stand_in_accepted(state.project):
        return "the newest read is the made-up catalog: read the real one first (python scripts/scan_catalog.py --read --live)"
    return None


def _decided(state: State) -> set[str]:
    """The measures with a signed link or a signed supporting choice."""
    return {s.measure for s in state.links() if s.measure and s.entry is not None and s.status != ledger.REVOKED}


def unmatched(state: State, model: str | None = None) -> Unmatched:
    problem = state.models.problem or read_problem(state)
    if problem:
        return Unmatched(problem)
    decided, result = _decided(state), Unmatched(None)
    for run in state.models.runs:
        if model is not None and model.casefold() != run.key.casefold():
            continue
        if run.context is None:
            result.models.append(ModelMatch(run.key, run.refused))
            continue
        here = ModelMatch(run.key)
        for key, (item_run, target) in pbi_links._measures(state.models).items():
            if item_run is not run or target.supporting or key in decided:
                continue
            measure, hidden = target.item, pbi_items.person_inside(run.context, target)
            found = metric_match.match([measure.name], metric_match.measure(run.context.model, measure), state.catalog.metrics)
            made = _made(state, catalog_entry.shell_id(run.key, measure.lineage_tag))[1] if measure.lineage_tag else None
            here.measures.append(MeasureMatch(key, md.HIDDEN_ITEM if hidden else measure.name, found, made))
        result.models.append(here)
    return result


# ---------------------------------------------------------------- shell files: drafts/catalog/<catalog key>/shells/

def shell_path(state: State, model_key: str, lineage_tag: str) -> Path:
    safe = [re.sub(r"[^A-Za-z0-9-]", "_", x) for x in (state.catalog.key or "none", model_key, lineage_tag)]
    return state.project.catalog_drafts_dir / safe[0] / "shells" / f"{safe[1]}.{safe[2]}.yml"


def read_shell(path: Path) -> dict | None:
    if not path.exists():
        return None
    broken = EntryError(f"{path.name} can't be read as a shell: prepare it again")
    try:
        data = yaml.safe_load(path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        raise broken from None
    texts = ("catalog", "model", "measure", "name", "display_name")
    if not isinstance(data, dict) or set(data) != {*texts, "turned_down"} or not all(isinstance(data[k], str) for k in texts) \
            or not isinstance(data["turned_down"], list) or not all(isinstance(x, str) for x in data["turned_down"]):
        raise broken
    return data


def technical_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")[:128]


def sentence_case(name: str) -> str:
    """Independent Expenditures Supporting -> Independent expenditures supporting. Words such as PAC and FedEx stay."""
    first, *rest = name.split() or [""]
    return " ".join([first[:1].upper() + first[1:], *(w.lower() if w[1:] == w[1:].lower() else w for w in rest)])


def find_measure(state: State, ref: str) -> tuple[str | None, str | None]:
    """(the measure's item key, why there is none). ref: its item ID or its shell's."""
    if catalog_entry.is_shell(ref):
        model_key, tag = catalog_entry.parse_shell(ref) or ("", "")
        ref = metric_link.link_id(model_key, tag)
    key, why = pbi_links._find(state.models, ref)
    return key, why


def shell_of(state: State, ref: str) -> str | None:
    """The shell ID a person means, by the measure or the shell, when one is signed."""
    signed = latest_shells(state)
    if ref in signed:
        return ref
    key, _ = find_measure(state, ref)
    if key is None:
        return None
    run, target = state.models.items[key]
    shell = catalog_entry.shell_id(run.key, target.item.lineage_tag or "")
    return shell if shell in signed else None


def _measure_of(state: State, ref: str) -> tuple[str, md.ModelRun, md.Target]:
    if state.models.problem:
        raise EntryError(f"not checked: {state.models.problem}")
    key, why = find_measure(state, ref)
    if key is None:
        raise EntryError(why or "there is no such measure")
    run, target = state.models.items[key]
    if pbi_items.person_inside(run.context, target):
        raise EntryError(pbi_items.PERSON_INSIDE)
    if not target.item.lineage_tag:
        raise EntryError("it has no lineageTag, which a shell is signed on: save the model in Desktop first")
    if len(pbi_links._by_tag(state.models)[(run.key, target.item.lineage_tag)]) > 1:
        raise EntryError("not checked: two measures share its lineageTag: give one a new one first")
    return key, run, target


@dataclass
class Prepared:
    path: Path
    ready: ToSign
    notes: list[str]


def prepare(state: State, ref: str, not_these: list[str]) -> Prepared:
    """Write a shell file. Raises EntryError when the measure can't become a new metric."""
    key, run, target = _measure_of(state, ref)
    problem = read_problem(state)
    if problem:
        raise EntryError(f"not checked: {problem}")
    turned_down, notes = [], []
    for wanted in dict.fromkeys(not_these):
        found = state.catalog.find(wanted)
        if len(found) != 1:
            raise EntryError(f"--not {'(an ID)' if len(wanted) > 64 or state.patterns.found_in(wanted) else wanted}: catalog read "
                             f"{state.catalog.run_id} has {'no metric' if not found else f'{len(found)} metrics'} with this ID")
        turned_down += found
    measure = target.item
    path = shell_path(state, run.key, measure.lineage_tag)
    waiting = read_shell(path)
    name = waiting["name"] if waiting else technical_name(measure.name)
    display = waiting["display_name"] if waiting else sentence_case(measure.name)
    near = _matches(state, run, measure, name, display).near
    for uid in turned_down:
        if uid not in near:
            notes.append(f"{state.catalog.label(uid)} isn't a near match, so it is left out of --not")
    turned_down = [uid for uid in turned_down if uid in near]
    ready = _build(state, key, name, display, turned_down)
    blocking = [p for p in ready.problems if p.startswith(BLOCKS)]
    if blocking:
        raise EntryError("\n".join(blocking))
    data = {"catalog": state.catalog.key, "model": run.key, "measure": measure.lineage_tag, "name": name, "display_name": display,
            "turned_down": turned_down}
    header = [f"A new catalog metric from the measure {key}. Not signed: signing is sign.py sign --catalog with the measure's item ID.",
              "You may change name (small letters, digits, underscores) and display_name. The definition, calculation, unit and formula "
              "are read from the measure."]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((md._header(header) + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=110)).encode("utf-8"))
    return Prepared(path, ready, notes)


def reject(state: State, ref: str, reason: str, *, identity: Identity | None = None, now: dt.datetime | None = None) -> str:
    _, run, target = _measure_of(state, ref)
    return catalog_entries.reject_file(state, shell_path(state, run.key, target.item.lineage_tag), reason, identity=identity, now=now)


# ---------------------------------------------------------------- one shell, ready to sign

SAME, NEAR = "the catalog has a metric with this name already", "near a metric that nobody turned down"
LINKED, SUPPORTING, DONE = "it is linked to a metric already", "it is a supporting measure", "its metric was created already"
BLOCKS = (SAME, NEAR, LINKED, SUPPORTING, DONE)                   # a shell isn't even prepared


def _matches(state: State, run: md.ModelRun, measure, name: str, display: str) -> metric_match.Match:
    return metric_match.match([n for n in (measure.name, name, display) if n], metric_match.measure(run.context.model, measure),
                              state.catalog.metrics)


def _formula(expression: str) -> str:
    """The measure's own DAX: comments out, spaces for tabs, nothing at the ends."""
    return "\n".join(line.rstrip() for line in strip_expression(expression.expandtabs(4), STRIP_COMMENTS).split("\n")).strip()


def _build(state: State, key: str, name: str, display: str, turned_down: list[str]) -> ToSign:
    """The shell a measure gives now, with every refusal. Used to show it, to sign it and again before creating it."""
    run, target = state.models.items[key]
    measure = target.item
    result = ToSign(catalog_entry.shell_id(run.key, measure.lineage_tag), label=f"new metric {_safe(state, display)}")
    result.owners = (run.owner,) if run.owner else ()
    usable_catalog(state, result)
    problem = read_problem(state)
    if problem:
        if not (result.problems or result.not_checked):
            result.not_checked.append(problem)
        return result
    if run.level != SIGNABLE_LEVEL:
        result.problems.append(f"the model {run.name} is {run.level}: only a public model's measures can become metrics for now")
    if run.context.level.problem:
        result.not_checked.append(run.context.level.problem)
    if not run.owner:
        result.problems.append("the measure's Power BI model has no owner: set owner: on its entry in model_source.folders")
    link = next((s for s in state.links() if s.measure == key and s.entry is not None and s.status != ledger.REVOKED), None)
    made, uid, why = _made(state, result.key)
    if made == CREATED:
        result.problems.append(f"{DONE} ({state.catalog.label(uid)}): sign its link, and change its text with a catalog entry")
    elif made == NOT_CHECKED:
        result.not_checked.append(why)
    if target.supporting:
        result.problems.append(f"{SUPPORTING}, not a business metric")
    elif link is not None:
        result.problems.append(f"{LINKED} ({link.target})")
    found = _matches(state, run, measure, name, display)
    if made != CREATED:
        result.problems += [f"{SAME}: {state.catalog.label(u)}. Sign the link instead, or give this one another name" for u in found.same]
        result.problems += [f"{NEAR}: {state.catalog.label(u)} ({w}). Link it, or name it in --not" for u, w in found.near.items()
                            if u not in turned_down]

    fields: dict[str, dict] = {}

    def add(attribute: str, value: str | None, origin: str) -> None:
        if value is None:
            return
        catalog_field = state.field_name(attribute)
        if catalog_field is None:
            result.problems.append(f"{attribute} isn't in catalog.attribute_map, so a new metric can't be given one")
            return
        result.problems += value_problems(state, attribute, value)
        fields[attribute] = {"field": catalog_field, "value": value, "from": origin}

    source = f"{MEASURE}{key}"
    add("name", name, source if name == technical_name(measure.name) else TYPED)
    if not NAME.fullmatch(name):
        result.problems.append("name must be small letters, digits and underscores, starting with a letter: write one in the file")
    add("display_name", display, source if display == sentence_case(measure.name) else TYPED)
    text = _from_measure(state, key, "description")
    if text.not_checked:
        result.not_checked.append(f"description: {text.not_checked}")
    elif text.problem:
        result.problems.append(f"description: {text.problem}")
    add("description", text.text, source)
    measured = metric_match.measure(run.context.model, measure)
    unit = UNIT_WORDS.get(measured.unit) or ("COUNT" if (measured.kind, measured.unit) == (formula_fit.COUNT, formula_fit.WHOLE) else None)
    add("calculation_type", TYPE_WORDS.get(measured.kind), FORMULA)
    add("unit", unit, FORMULA)
    add("methodology", _formula(measure.expression or "") or None, FORMULA)
    for attribute in ("calculation_type", "unit"):
        if attribute not in fields:
            why = "; ".join(measured.unclear) or "the format doesn't say"
            result.attention.append(f"no {SHOWN[attribute]}: {why}. Countersign can set it only while the metric is made, so it would be "
                                    "filled in by hand in the catalog")
    if set(catalog_entry.SHELL_NEEDS) <= set(fields):
        definition = catalog_entry.shell_definition(state.catalog.key, run.key, measure.lineage_tag, fields, turned_down)
        result.item = Item(id=result.key, kind=catalog_entry.SHELL_KIND, name=result.label, model=run.key, owner=run.owner,
                           definition=definition, source_files=[])
    result.shown = [f"new metric, from the measure {key}"]
    for attribute, f in fields.items():
        lines = _safe(state, f["value"]).split("\n")
        result.shown.append(f"  {SHOWN[attribute]:<13} {lines[0]}" + (" (typed)" if f["from"] == TYPED else ""))
        result.shown += [" " * 16 + line for line in lines[1:]]
    result.shown.append("  turned down:  " + ("; ".join(state.catalog.label(u) for u in turned_down) or "no near match"))
    result.notes.append("the catalog chooses the new metric's status, and may call it approved by default: nobody will have signed that off")
    return result


def to_sign(state: State, ref: str) -> ToSign:
    result = ToSign(ref if (catalog_entry.is_shell(ref) or pbi_items.is_pbi(ref)) and not state.patterns.found_in(ref) else "(this measure)")
    try:
        key, run, target = _measure_of(state, ref)
        result.key = catalog_entry.shell_id(run.key, target.item.lineage_tag)
        data = read_shell(shell_path(state, run.key, target.item.lineage_tag))
        if data is None:
            raise EntryError("no shell is prepared for it: python scripts/review_catalog.py shell")
        if (data["catalog"], data["model"], data["measure"]) != (state.catalog.key, run.key, target.item.lineage_tag):
            raise EntryError("its file is for another measure or catalog: prepare it again")
    except EntryError as e:
        text = str(e)
        (result.not_checked if text.startswith("not checked: ") else result.problems).append(text.removeprefix("not checked: "))
        return result
    ready = _build(state, key, data["name"].strip(), catalog_entry.one_line(data["display_name"]), data["turned_down"])
    entry = latest_shells(state).get(ready.key)
    if entry is not None:
        ready.status = ledger.REVOKED if entry.get("action") == "revoke" else NOT_CREATED
        if entry.get("action") == "sign" and ready.item is not None:
            ready.already = entry["fingerprint"] == fingerprint(ready.item.definition)
            if not ready.already:
                ready.notes.append("replaces the signed shell")
    return ready


def prepared(state: State) -> list[str]:
    """The shell IDs with a file waiting for this catalog."""
    folder = shell_path(state, "x", "x").parent
    names = {p.stem for p in folder.glob("*.yml")} if folder.is_dir() else set()
    found = []
    for run, target in pbi_links._measures(state.models).values():
        tag = target.item.lineage_tag
        if tag and shell_path(state, run.key, tag).stem in names:
            found.append(catalog_entry.shell_id(run.key, tag))
    return list(dict.fromkeys(found))


# ---------------------------------------------------------------- statuses

@dataclass
class ShellStatus:
    item: str
    label: str
    status: str
    entry: dict
    definition: dict | None = None
    metric: str | None = None                          # the stable ID of the metric it made
    reason: str = ""


def latest_shells(state: State) -> dict[str, dict]:
    return catalog_entries.latest(state.project, catalog_entry.is_shell)


def _made(state: State, shell: str) -> tuple[str, str | None, str]:
    """(CREATED, NOT_CREATED or NOT_CHECKED, the metric's stable ID, why it isn't checked), from the write log and the newest read."""
    if state.log_problem:
        return NOT_CHECKED, None, state.log_problem
    last = catalog_write_log.last_shell(state.log, state.catalog.key, shell)
    if last is None:
        return NOT_CREATED, None, ""
    if last.metric is not None:
        return CREATED, last.metric, ""
    finished = _when((state.catalog.saved or {}).get("finished_at"))
    if state.catalog.problem or finished is None or last.at >= finished:
        return NOT_CHECKED, None, "no answer came when it was created, so whether the metric exists isn't known: read the catalog again"
    there = next((u for u, m in state.catalog.metrics.items() if catalog_write_log.value_sha(m.get("name")) == last.name_sha), None)
    return (CREATED, there, "") if there else (NOT_CREATED, None, "")


def _status_of(state: State, item: str, entry: dict) -> ShellStatus:
    result = ShellStatus(item, item, NOT_CHECKED, entry)
    try:
        result.definition = snapshots.read_snapshot(state.project, entry["fingerprint"])
    except snapshots.SnapshotError as e:
        result.reason = str(e)
    if result.definition is not None:
        result.label = f"new metric {_safe(state, result.definition['fields']['display_name']['value'])}"
    if entry.get("action") == "revoke":
        result.status, result.reason = ledger.REVOKED, ""
        return result
    if result.definition is None:
        result.reason = result.reason or "its signed definition isn't in governance/signed/"
        return result
    if state.catalog.key is not None and result.definition["catalog"] != state.catalog.key:
        result.reason = f"it is for another catalog ({result.definition['catalog']}), not the one read ({state.catalog.key})"
        return result
    result.status, result.metric, result.reason = _made(state, item)
    if result.status == CREATED:
        if result.metric in state.catalog.metrics:
            result.reason = f"it is {state.catalog.label(result.metric)}"
        else:
            result.reason = "the newest read doesn't show the metric: read the catalog again, or it was deleted there"
    return result


def statuses(state: State) -> list[ShellStatus]:
    return [_status_of(state, item, entry) for item, entry in latest_shells(state).items()]


def may_act(state: State, status: ShellStatus, signer: str) -> bool:
    model = (catalog_entry.parse_shell(status.item) or ("", ""))[0]
    return signer == status.entry.get("signer") or signer in {r.owner for r in state.models.runs if r.key == model}


def writable(state: State, status: ShellStatus) -> ToSign:
    """The signed shell worked out again from the measure as it is now. It can be created only when nothing is wrong and the result
    is exactly what was signed."""
    try:
        key, _, _ = _measure_of(state, status.item)
    except EntryError as e:
        return ToSign(status.item, not_checked=[str(e).removeprefix("not checked: ")])
    fields = status.definition["fields"]
    ready = _build(state, key, fields["name"]["value"], fields["display_name"]["value"], status.definition["turned_down"])
    if ready.item is not None and fingerprint(ready.item.definition) != status.entry["fingerprint"]:
        ready.problems.append("the measure, its signed description or catalog.attribute_map changed since it was signed: prepare and sign "
                              "it again")
    return ready


def waiting(state: State) -> list[tuple[str, ToSign]]:
    """Prepared shells that aren't signed as they stand, and whose metric isn't there yet."""
    found = [(item, to_sign(state, item)) for item in prepared(state) if _made(state, item)[0] != CREATED]
    return [(item, ready) for item, ready in found if not ready.already]


@dataclass
class Report:
    problem: str | None
    shells: list[ShellStatus]
    waiting: int = 0

    @property
    def lines(self) -> list[str]:
        """Nothing while there is nothing to say: most catalogs never get a new metric this way."""
        if self.problem:
            return [f"New metrics: not checked: {self.problem}"]
        n = {s: sum(1 for x in self.shells if x.status == s) for s in STATUSES}
        if not self.waiting and not any(n.values()):
            return []
        return [f"New metrics from measures: {n[CREATED]} created; {n[NOT_CREATED]} signed, not created yet; {n[NOT_CHECKED]} not checked; "
                f"{self.waiting} prepared and waiting for a signature"]

    @property
    def missing(self) -> list[ShellStatus]:
        return [s for s in self.shells if s.status == NOT_CHECKED]


def report(project: Project, now: dt.datetime | None = None) -> Report:
    """Read only. For sign.py and the Status screen."""
    state = catalog_entries.load(project, now)
    return Report(None, statuses(state), len(waiting(state)))


def signed_facts(project: Project, now: dt.datetime | None = None) -> catalog_entry.Facts:
    """Everything signed for the catalog, as plain data: the entries, and the shells whose metric isn't there yet."""
    found = catalog_entries.facts(project, now)
    signed = catalog_entries.latest(project, catalog_entry.is_shell)
    if found.problem or not signed:
        return found
    return catalog_entry.Facts(None, (*found.entries, *facts(catalog_entries.load(project, now))))


def facts(state: State) -> list[catalog_entry.Fact]:
    """For the catalog checks: a signed shell is a line only until its metric is there. After that the metric has its own."""
    from . import rules
    result = {NOT_CREATED: rules.FAILED, NOT_CHECKED: rules.NOT_CHECKED}
    return [catalog_entry.Fact(s.item, s.label, result[s.status], s.reason or s.status) for s in statuses(state) if s.status in result]
