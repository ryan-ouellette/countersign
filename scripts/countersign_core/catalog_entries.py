"""Catalog entries (Connectors C8d, commit 2; docs/catalog_writes.md): a person's side of "these fields of this catalog metric
should hold these values". Only a person's side of Countersign loads this. It calls no catalog and no AI.

    load(project)                  everything an entry is checked against, read once: the Power BI models, the newest saved
                                   read, the settings and the catalog write log
    prepare(state, metric, ...)    writes an entry file into drafts/catalog/ (git-ignored) from text a person signed already: a dbt
                                   metric, or a Power BI measure's description; or an empty one for the person to fill in
    to_sign(state, ref, signer)    one prepared entry as it would be signed, every refusal and warning worked out
    statuses(state)                every signed entry, and field by field whether the catalog holds the value:
        signed                     the catalog holds every signed value (spacing may differ)
        not in the catalog yet     signed, and not written, or written and undone since
        changed in the catalog     Countersign wrote it, and the catalog holds something else now
        revoked; not checked       no fresh complete read, the metric is gone, a value is withheld, no snapshot
    facts(project)                 the same as plain data, for the catalog checks, which may not read the ledger

An edit in the catalog never voids a signature, and neither does a change to the text's source: that is a note. Who may sign:
an owner of a configured Power BI model that the catalog lists for the metric. Only a public catalog and public models for now,
because signed text is kept in git.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from . import catalog_entry, catalog_evidence, catalog_rules, catalog_write_log, ledger, metric_ending, model_drafting as md, model_write_log
from . import pbi_items, pbi_links, rules, snapshots
from .catalog_entry import AI_DRAFT, DBT, FIELDS, FROM_AI, MEASURE, TYPED, clean, same_words
from .catalog_entry_file import EntryError, current as _current, entry_path, logged_draft, read_entry, signable, write_entry
from .catalog import missing_property_for
from .catalog_openmetadata import case_words
from .catalog_store import _when
from .catalog_write_log import value_sha
from .dbt_state import dbt_access
from .fingerprint import fingerprint
from .identity import Identity, acting
from .items import Item, load_items
from .ledger_store import ledger_store
from .pbip_model import Measure
from .project import Project
from .rubric import load_rubric, rubric_version
from .service_scan import identity_patterns_for
from .settings import load_setting

IN_CATALOG = ledger.SIGNED
NOT_IN_CATALOG = "signed, not in the catalog yet"
CHANGED_IN_CATALOG = "changed in the catalog since it was written"
TAKEN_OUT = "written, and undone since"                   # one field; the entry then says "not in the catalog yet"
NOT_CHECKED = pbi_items.NOT_CHECKED
STATUSES = (IN_CATALOG, NOT_IN_CATALOG, CHANGED_IN_CATALOG, ledger.REVOKED, NOT_CHECKED)
SIGNABLE_LEVEL = pbi_items.SIGNABLE_LEVEL
PERSON = "a person is inside its text"
STAND_IN = pbi_links.STAND_IN
# What a dbt metric can give each field. A dbt metric has nothing for exclusion_rules.
DBT_FIELDS = {"description": lambda d: d.get("description"), "numerator": lambda d: _part(d.get("numerator")),
              "denominator": lambda d: _part(d.get("denominator")),
              "data_source": lambda d: ((d.get("config") or {}).get("meta") or d.get("meta") or {}).get("source_data")}


def _part(value: Any) -> Any:
    return value.get("name") if isinstance(value, Mapping) else value


# ---------------------------------------------------------------- everything an entry is checked against

@dataclass
class State:
    project: Project
    models: pbi_items.Models
    catalog: pbi_links.Catalog
    block: Mapping[str, Any]
    patterns: Any
    ending_rule: metric_ending.EndingRule
    log: list[dict]
    log_problem: str | None
    _dbt: tuple | None = None
    _links: list | None = None
    _pbi: dict | None = None

    def field_name(self, attribute: str) -> str | None:
        rule = self.block["attribute_map"].get(attribute)
        return rule["name"] if rule else None

    def runs(self, uid: str) -> list[md.ModelRun]:
        """The configured Power BI models the catalog lists for a metric."""
        return [r for r in self.models.runs if uid in self.catalog.covered.get(r.key, [])]

    def dbt(self) -> tuple[dict, dict, Any]:
        """(items, their statuses, the dbt access), read only when an entry needs them."""
        if self._dbt is None:
            from .signing import item_statuses
            items = load_items(self.project)
            self._dbt = items, item_statuses(self.project, items), dbt_access(self.project)
        return self._dbt

    def links(self) -> list[pbi_links.LinkStatus]:
        if self._links is None:
            self._links = pbi_links.statuses(self.project, self.models, self.catalog)
        return self._links

    def pbi(self) -> dict[str, pbi_items.PbiStatus]:
        if self._pbi is None:
            self._pbi = pbi_items.statuses(self.project, self.models)
        return self._pbi


def load(project: Project, now: dt.datetime | None = None, models: pbi_items.Models | None = None) -> State:
    """Raises SettingsError on a broken setting."""
    block = load_setting(project, "catalog")
    log, problem = catalog_write_log.read_log(project)
    return State(project, models or pbi_items.load(project), pbi_links.load_catalog(project, now), block,
                 identity_patterns_for(project), metric_ending.rule_from(block, model_write_log.endings_written(project)),
                 log, problem)


def latest(project: Project, wanted) -> dict[str, dict]:
    """Each item's newest ledger entry. wanted: catalog_entry.is_entry or is_shell."""
    return {k: e for k, e in ledger.latest_by_item(ledger.entries(ledger_store(project))).items() if wanted(k)}


def latest_entries(project: Project) -> dict[str, dict]:
    return latest(project, catalog_entry.is_entry)


def fields_countersign_fills(block: Mapping[str, Any]) -> list[str]:
    """Every attribute Countersign may fill in, the names aside: what "1 of 8 fields" counts."""
    return [a for a, r in block["attribute_map"].items() if r["filled_by"] == "ai_drafts" and a not in ("name", "display_name")]


def not_set_up(state: State, attribute: str) -> str | None:
    prop = missing_property_for(state.catalog.saved or {}, state.field_name(attribute) or "")
    if not prop:
        return None
    hint = case_words(state.catalog.saved or {}, "metric", prop)
    return f"{attribute}: not set up: the catalog has no {prop} custom property on metrics" + (f" ({hint})" if hint else "")


# ---------------------------------------------------------------- where a value comes from

@dataclass
class Source:
    text: str | None = None
    label: str | None = None                          # a dbt metric's label, to compare with the catalog's name
    problem: str | None = None
    not_checked: str | None = None


def source_now(state: State, origin: str, attribute: str) -> Source:
    """What a signed source says now. Only text that is signed now, and public, is ever copied."""
    if origin.startswith(DBT):
        return _from_dbt(state, origin.removeprefix(DBT), attribute)
    if origin.startswith(MEASURE):
        return _from_measure(state, origin.removeprefix(MEASURE), attribute)
    return Source(problem=f"{attribute}: \"from\" must be {DBT}<metric>, {MEASURE}<item ID> or {TYPED}")


def _from_dbt(state: State, name: str, attribute: str) -> Source:
    items, found, access = state.dbt()
    item = items.get(f"metric:{name}")
    if item is None:
        return Source(problem="there is no dbt metric with this name")
    if not found[item.id].counts_as_signed:
        return Source(problem=f"{item.id} isn't signed now ({found[item.id].status}): sign it first")
    if access.manifest is None:
        return Source(not_checked="how sensitive the dbt metric is can't be told: run dbt parse inside fec_semantic")
    uid = next((u for u, m in access.manifest["metrics"].items() if m["name"] == name), None)
    level = md._metric_level(access.manifest, uid) if uid else None
    if level != SIGNABLE_LEVEL:
        return Source(problem=f"{item.id} is {level or 'unclassified'}: only a public definition can go into an entry")
    get = DBT_FIELDS.get(attribute)
    text = get(item.definition) if get else None
    if not isinstance(text, str) or not text.strip():
        return Source(problem=f"{item.id} has nothing for {attribute}")
    return Source(clean(text), item.definition.get("label"))


def _from_measure(state: State, key: str, attribute: str) -> Source:
    if attribute != "description":
        return Source(problem=f"a measure has a description only, nothing for {attribute}")
    run, target, why = state.models.find(key) if pbi_items.is_pbi(key) else (None, None, "name the measure by its item ID "
                                                                             "(pbi:<model>:measure:<table>:<measure>)")
    if target is None:
        return Source(not_checked=why.removeprefix("not checked: ")) if why.startswith("not checked: ") else Source(problem=why)
    if not isinstance(target.item, Measure):
        return Source(problem="only a measure's description can be copied")
    if run.level != SIGNABLE_LEVEL:
        return Source(problem=f"the measure's model is {run.level}: only a public description can go into an entry")
    s = state.pbi()[key]
    if s.status not in pbi_items.STANDING or s.definition is None:
        return Source(problem=f"the measure's description isn't signed now ({s.reason or s.status}): sign it first")
    return Source(clean(s.definition["description"]))


# ---------------------------------------------------------------- entry files (catalog_entry_file.py)

def find_metric(state: State, wanted: str) -> str:
    """The stable ID a person means: an entry's item ID, the ID people see, or the stable ID. Raises EntryError."""
    if state.catalog.problem:
        raise EntryError(f"not checked: the catalog: {state.catalog.problem}")
    parsed = catalog_entry.parse_id(wanted)
    if parsed and parsed[0] != state.catalog.key:
        raise EntryError("this entry is for another catalog than the one read")
    found = state.catalog.find(parsed[1] if parsed else wanted)
    if len(found) != 1:
        raise EntryError(f"catalog read {state.catalog.run_id} has {'no metric' if not found else f'{len(found)} metrics'} with "
                         "this ID (python scripts/scan_catalog.py --metrics lists them)")
    return found[0]


@dataclass
class Prepared:
    uid: str
    label: str
    path: Path
    fields: dict[str, dict]
    notes: list[str]


def prepare(state: State, wanted: str, attributes: list[str], origin: str) -> Prepared:
    """Write an entry file, or add fields to the one that is waiting. Fields a signed entry has already are carried over: a new
    signature replaces the whole entry. origin: dbt:<metric>, measure:<item ID> or typed."""
    uid = find_metric(state, wanted)
    if not state.catalog.named:
        raise EntryError("catalog.id isn't set in organization.yml: an entry holds the catalog's name, so give it one first")
    metric, label, notes = state.catalog.metrics[uid], state.catalog.label(uid), []
    path = entry_path(state.project, state.catalog.key, uid)
    waiting = read_entry(path)
    fields = dict(waiting["fields"]) if waiting else _carried(state, uid, notes)
    for attribute in dict.fromkeys(attributes):
        if not signable(attribute, state.block):
            raise EntryError(f"{attribute} can't be written to the catalog: only {', '.join(f for f in FIELDS if signable(f, state.block))}")
        missing = not_set_up(state, attribute)
        if missing:
            raise EntryError(missing)
        current = _current(metric, attribute)
        if origin == TYPED:
            text = current or ""
            notes.append(f"{attribute}: write the text in the file, then run review_catalog.py check")
        else:
            source = source_now(state, origin, attribute)
            if source.text is None:
                raise EntryError(source.problem or f"not checked: {source.not_checked}")
            if state.patterns.found_in(source.text):
                raise EntryError(f"{attribute}: {PERSON}")
            text = source.text
            shown = metric.get("display_name") or metric.get("name")
            if source.label and shown and not same_words(source.label.casefold(), shown.casefold()):
                notes.append(f"the dbt label is \"{source.label}\", the catalog says \"{shown}\". Countersign never changes a name")
            if same_words(current, text):
                notes.append(f"{attribute}: the catalog already holds this text")
        fields[attribute] = {"from": origin, "value": text}
    notes = list(dict.fromkeys(notes))
    write_entry(path, state.catalog.key, uid, fields, f"{label} ({metric.get('status') or 'no status'})")
    return Prepared(uid, label, path, fields, notes)


def _signed_fields(state: State, uid: str) -> dict[str, dict]:
    """The fields of the entry that is signed now, as an entry file holds them. Raises EntryError when it can't be read."""
    entry = latest_entries(state.project).get(catalog_entry.entry_id(state.catalog.key, uid))
    if entry is None or entry.get("action") != "sign":
        return {}
    try:
        signed = snapshots.read_snapshot(state.project, entry["fingerprint"])
    except snapshots.SnapshotError:
        signed = None
    if signed is None:
        raise EntryError("not checked: its signed entry can't be read, so its fields can't be carried over")
    return {a: {k: f[k] for k in ("from", "value", "evidence") if k in f} for a, f in signed["fields"].items()}


def _carried(state: State, uid: str, notes: list[str]) -> dict[str, dict]:
    kept = _signed_fields(state, uid)
    if kept:
        notes.append(f"kept from the signed entry: {', '.join(kept)}")
    return kept


def prepared(state: State) -> list[str]:
    """The metrics (stable IDs) with an entry file waiting for this catalog."""
    if state.catalog.key is None:
        return []
    folder = entry_path(state.project, state.catalog.key, "x").parent
    names = {p.stem for p in folder.glob("*.yml")} if folder.is_dir() else set()
    return [uid for uid in state.catalog.metrics if entry_path(state.project, state.catalog.key, uid).stem in names]


def reject(state: State, wanted: str, reason: str, *, identity: Identity | None = None, now: dt.datetime | None = None) -> str:
    """Move an entry file to rejected/. Who comes from the identity source. Returns the new path."""
    return reject_file(state, entry_path(state.project, state.catalog.key, find_metric(state, wanted)), reason, identity=identity, now=now)


def reject_file(state: State, path: Path, reason: str, *, identity: Identity | None = None, now: dt.datetime | None = None) -> str:
    reason = catalog_entry.one_line(reason or "")
    if not reason:
        raise EntryError("Give a reason for rejecting the entry")
    if not path.exists():
        raise EntryError("nothing is prepared for it")
    who = acting(state.project, identity=identity)
    if not who.ok:
        raise EntryError("Not rejected: " + "; ".join(who.problems))
    now = now or dt.datetime.now()
    folder = path.parent / "rejected"
    folder.mkdir(exist_ok=True)
    target, n = folder / f"{path.stem}.{now:%Y%m%dT%H%M%S}.yml", 1
    while target.exists():
        n += 1
        target = folder / f"{path.stem}.{now:%Y%m%dT%H%M%S}-{n}.yml"
    target.write_bytes(md._header([f"REJECTED by {who.signer.id} on {now.date()}: {reason}"]).encode("utf-8") + path.read_bytes())
    path.unlink()
    return state.project.rel(target)


# ---------------------------------------------------------------- one entry, ready to sign

@dataclass
class ToSign:
    key: str
    item: Item | None = None
    label: str = ""
    status: str = ledger.UNSIGNED
    already: bool = False
    owners: tuple[str, ...] = ()                      # who may sign it
    problems: list[str] = field(default_factory=list)
    not_checked: list[str] = field(default_factory=list)
    attention: list[str] = field(default_factory=list)       # it can be signed; a batch leaves it out until it is added back
    notes: list[str] = field(default_factory=list)
    shown: list[str] = field(default_factory=list)           # what the person reads before confirming


def value_problems(state: State, attribute: str, value: str) -> list[str]:
    """Why a value may not be signed or written, whatever its source. Never repeats it."""
    if not value:
        return [f"{attribute} is empty"]
    found = []
    if len(value) > catalog_entry.MAX_TEXT:
        found.append(f"{attribute} is longer than {catalog_entry.MAX_TEXT} characters")
    if pbi_items.has_control_character(value):
        found.append(f"{attribute} has a tab or an invisible character")
    if state.patterns.found_in(value):
        found.append(f"{attribute}: {PERSON}")
    if state.ending_rule.ends_like(value):
        found.append(f"{attribute}: {metric_ending.REFUSED}")
    if attribute == "description":
        phrases = catalog_rules.vague_phrases(load_setting(state.project, "model_checks.descriptions.vague"))
        found += [f"rubric: {p}" for p in
                  catalog_rules.description_problems(value, catalog_rules.metric_description_rule(state.project), phrases)]
    return found


def cited_now(state: State, uid: str, eid: str) -> tuple[str | None, str | None, str | None]:
    """(what a source an AI draft cites says now, its level, why that can't be checked), from the models the metric is for."""
    why = None
    for run in state.runs(uid):
        if run.context is None:
            continue
        text, problem = md.source_now(run.context, eid)
        if text is not None:
            return text, md.source_level(run.context, eid), None
        why = why or problem
    return None, None, why


def _since_signing(state: State, uid: str, cited: Mapping[str, Any], signed: Mapping[str, Mapping[str, Any]]) -> tuple[str | None, str | None]:
    """(what happened to a source that a signed AI draft cites, why that can't be checked). (None, None): it says the same. When the
    source is the metric's own catalog text, writing this entry changed it, and that alone is no change worth a look."""
    text, _, why = cited_now(state, uid, cited["id"])
    if why:
        return None, why
    if text is not None and value_sha(text) == cited["excerpt_sha256"]:
        return None, None
    metric = state.catalog.metrics.get(uid)
    if text is not None and metric is not None and catalog_evidence.names(metric, cited["id"]):
        ours = [a for a in ("description", "exclusion_rules") if a in signed and same_words(_current(metric, a), signed[a]["value"])]
        if any(value_sha(catalog_evidence.text_without(metric, some) or "") == cited["excerpt_sha256"]
               for some in ([a] for a in ours)) or value_sha(catalog_evidence.text_without(metric, ours) or "") == cited["excerpt_sha256"]:
            return None, None
        if "description" in ours:                                  # what it said before this entry replaced it isn't kept
            return "is the metric's own text, and this entry replaced part of it", None
    return "changed", None


def _draft_problems(state: State, attribute: str, value: str, written: Mapping[str, Any], metric: Mapping[str, Any], kept: Mapping[str, dict],
                    result: ToSign) -> None:
    """An AI draft is signed as the AI wrote it, citing what it cited, and every source still has to say it. Changed by a person, it
    is the person's text: from: typed."""
    evidence = written["evidence"]
    if (written["from"] == AI_DRAFT) != bool(evidence):
        result.problems.append(f"{attribute}: it must either cite evidence or be a best guess, never both or neither")
        return
    if "drafted_at" not in written:                               # carried over from the signed entry: nothing about it may differ
        if kept.get(attribute) != dict(written):
            result.problems.append(f"{attribute}: it isn't the draft that was signed. Draft it again, or set from: typed")
            return
        for e in evidence:
            what, why = _since_signing(state, metric["uid"], e, kept)
            if why:
                result.not_checked.append(f"{attribute}: {e['id']}: {why}")
            elif what:
                result.attention.append(f"{attribute}: {e['id']} {what} since the draft was signed: read it again")
        return
    logged = logged_draft(state.project, result.key, attribute, written["drafted_at"])
    if logged is None:
        result.not_checked.append(f"{attribute}: the draft log has no line for this draft, so its evidence can't be confirmed: draft it "
                                  "again, or set from: typed")
        return
    if logged.get("text_sha256") != value_sha(value):
        result.problems.append(f"{attribute}: the text isn't the one the AI drafted: set from: typed if you changed it")
    if logged.get("basis") != written["from"] or logged.get("evidence_cited") != [e["id"] for e in evidence]:
        result.problems.append(f"{attribute}: what it cites isn't what the draft log records: draft it again")
    for e in evidence:
        text, level, why = cited_now(state, metric["uid"], e["id"])
        if why:
            result.not_checked.append(f"{attribute}: {e['id']}: {why}")
        elif text is None:
            result.problems.append(f"{attribute}: {e['id']} is gone: draft it again")
        elif text != e["excerpt"]:
            result.problems.append(f"{attribute}: {e['id']} changed since it was drafted: draft it again")
        elif level != SIGNABLE_LEVEL:
            result.problems.append(f"{attribute}: {e['id']} is {level or 'unclassified'}: only public evidence can go into an entry")
    result.attention += [f"{attribute}: a conflict for you to resolve: {_safe(state, c)}" for c in written["conflicts"]]


def _source_problems(state: State, attribute: str, value: str, origin: str, metric: Mapping[str, Any], result: ToSign) -> None:
    if origin == TYPED:
        names = [str(metric.get(k) or "") for k in ("name", "display_name", "display_id")]
        figures = md.unsupported_figures(value, [], names)
        if figures:
            result.attention.append(f"{attribute} states a figure ({', '.join(figures)}) and no source backs it: check it yourself")
        return
    source = source_now(state, origin, attribute)
    if source.not_checked:
        result.not_checked.append(f"{attribute}: {source.not_checked}")
    elif source.problem:
        result.problems.append(f"{attribute}: {source.problem}")
    elif source.text != value:
        result.problems.append(f"{attribute}: the text isn't the one signed in its source. Prepare it again, or set from: typed if "
                               "you changed it")


def usable_catalog(state: State, result: ToSign) -> None:
    """Whether anything may be signed for this catalog, by its name, its level and the newest read."""
    catalog = state.catalog
    if not catalog.named:
        result.problems.append("catalog.id isn't set in organization.yml: an entry holds the catalog's name, so give it one first")
    if not catalog.complete:
        result.not_checked.append(f"catalog read {catalog.run_id} is incomplete: read it again")
    elif catalog.stand_in and not pbi_links.stand_in_accepted(state.project):
        result.problems.append(STAND_IN)
    if catalog.level != SIGNABLE_LEVEL:
        result.problems.append(f"the catalog's level is {catalog.level}: only entries for a public catalog can be signed for now, "
                               "because signed text is kept in git")


def _usable(state: State, uid: str, result: ToSign) -> None:
    """Whether anything may be signed for this metric: the catalog, the read and the models it is for."""
    usable_catalog(state, result)
    if state.models.problem:
        result.not_checked.append(f"who owns the metric: {state.models.problem}")
        return
    runs = state.runs(uid)
    if not runs:
        result.problems.append("the catalog lists no configured Power BI model for this metric, so nobody can sign for it")
    for run in runs:
        if run.level != SIGNABLE_LEVEL:
            result.problems.append(f"the model {run.name} is {run.level}: only entries for a public model can be signed for now")
        elif run.context is not None and run.context.level.problem:
            result.not_checked.append(run.context.level.problem)
    result.owners = tuple(dict.fromkeys(r.owner for r in runs if r.owner))
    if runs and not result.owners:
        result.problems.append("the metric's Power BI model has no owner: set owner: on its entry in model_source.folders")


def to_sign(state: State, wanted: str, signer: str | None = None, known: list[EntryStatus] | None = None) -> ToSign:
    """Everything that must be true of one prepared entry. Whether the signer is an owner is signing.py's job."""
    result = ToSign(wanted if catalog_entry.is_entry(wanted) or re.fullmatch(r"[A-Za-z0-9-]{1,64}", wanted) else "(this metric)")
    try:
        uid = find_metric(state, wanted)
        data = read_entry(entry_path(state.project, state.catalog.key, uid))
    except EntryError as e:
        text = str(e)
        (result.not_checked if text.startswith("not checked: ") else result.problems).append(text.removeprefix("not checked: "))
        return result
    result.key, result.label = catalog_entry.entry_id(state.catalog.key, uid), state.catalog.label(uid)
    if data is None:
        result.problems.append("nothing is prepared for it: python scripts/review_catalog.py prepare")
        return result
    if (data["catalog"], data["metric"]) != (state.catalog.key, uid):
        result.problems.append("its file is for another metric or catalog: prepare it again")
        return result
    metric = state.catalog.metrics[uid]
    _usable(state, uid, result)
    try:
        kept = _signed_fields(state, uid)
    except EntryError as e:
        kept = {}
        result.not_checked.append(str(e).removeprefix("not checked: "))
    absent = {a: f for a, f in kept.items() if a not in data["fields"]}
    if absent:                                                     # a new signature replaces the whole entry
        result.notes.append(f"kept from the signed entry: {', '.join(absent)} (to drop a field, revoke the entry first)")
    fields: dict[str, dict] = {}
    for attribute, written in {**absent, **data["fields"]}.items():
        value = clean(written["value"] or "")
        if not signable(attribute, state.block):
            result.problems.append(f"{attribute} can't be written to the catalog")
            continue
        missing = not_set_up(state, attribute)
        if missing:
            result.not_checked.append(missing)
        if attribute in (metric.get("withheld") or {}):
            result.not_checked.append(f"{attribute}: what the catalog holds now is withheld: a person is inside it")
        result.problems += value_problems(state, attribute, value)
        fields[attribute] = {"field": state.field_name(attribute), "value": value, "from": written["from"]}
        if written["from"] in FROM_AI:
            _draft_problems(state, attribute, value, written, metric, kept, result)
            fields[attribute]["evidence"] = [{"id": e["id"], "excerpt_sha256": e.get("excerpt_sha256") or value_sha(e["excerpt"])}
                                             for e in written["evidence"]]
        else:
            _source_problems(state, attribute, value, written["from"], metric, result)
    if not fields:
        return result
    definition = catalog_entry.definition(state.catalog.key, uid, fields)
    runs = state.runs(uid)
    model = next((r.key for r in runs if signer is not None and r.owner == signer), runs[0].key if runs else None)
    result.item = Item(id=result.key, kind=catalog_entry.KIND, name=result.label, model=model,
                       owner=result.owners[0] if len(result.owners) == 1 else None, definition=definition, source_files=[])
    known = statuses(state) if known is None else known
    before = next((s for s in known if s.item == result.key), None)
    if before is not None:
        result.status = before.status
        if before.status != ledger.REVOKED and before.definition is not None:
            result.already = fingerprint(before.definition) == fingerprint(definition)
            if not result.already:
                result.notes.append(f"replaces the signed entry ({', '.join(before.definition['fields'])})")
    _look_closer(state, metric, result)
    result.shown = _shown(state, metric, fields)
    return result


def _look_closer(state: State, metric: Mapping[str, Any], result: ToSign) -> None:
    word, meaning = metric.get("status"), metric.get("meaning")
    if word is not None and meaning is None:
        result.attention.append(f"status {word} isn't in catalog.statuses")
    elif meaning == "retired":
        result.attention.append(f"{word} in the catalog: retired")
    elif meaning == "accepted":
        result.notes.append(f"{word} in the catalog. A change may make the catalog ask for approval again; Countersign never sets a "
                            "status")


def _safe(state: State, text: str | None) -> str:
    if not text:
        return "(empty)"
    return "(not shown: a person is inside it)" if state.patterns.found_in(text) else text


WHERE_FROM = {TYPED: "a person (typed)", AI_DRAFT: "an AI draft", catalog_entry.BEST_GUESS: "an AI draft with no evidence: a BEST GUESS"}


def _shown(state: State, metric: Mapping[str, Any], fields: dict[str, dict]) -> list[str]:
    lines = [f"metric: {state.catalog.label(metric['uid'])} ({metric.get('status') or 'no status'})"]
    for attribute, new in fields.items():
        now = _current(metric, attribute)
        lines.append(f"{attribute}, from {WHERE_FROM.get(new['from'], new['from'])}")
        same = same_words(now, new["value"])
        lines.append(f"  in the catalog now: {'the same text' if same else catalog_entry.one_line(_safe(state, now))}")
        lines.append("  would be signed:    " + _safe(state, new["value"]).replace("\n", "\n" + " " * 31))
        for e in new.get("evidence", []):
            lines.append(f"  cites {e['id']}: {_safe(state, cited_now(state, metric['uid'], e['id'])[0])}")
    return lines


# ---------------------------------------------------------------- statuses

@dataclass
class FieldStatus:
    attribute: str
    state: str
    value: str                                        # the signed value
    current: str | None = None                        # what the newest read holds
    origin: str = ""
    reason: str = ""


@dataclass
class EntryStatus:
    item: str
    metric: str                                       # the stable ID
    label: str
    status: str
    entry: dict
    definition: dict | None = None
    fields: list[FieldStatus] = field(default_factory=list)
    reason: str = ""
    notes: list[str] = field(default_factory=list)

    def named(self, state: str) -> list[str]:
        return [f.attribute for f in self.fields if f.state == state]


def _field_status(state: State, metric: Mapping[str, Any], attribute: str, signed: Mapping[str, str]) -> FieldStatus:
    current = _current(metric, attribute)
    found = FieldStatus(attribute, NOT_CHECKED, signed["value"], current, signed["from"])
    if state.field_name(attribute) != signed["field"]:
        found.reason = f"{attribute}: catalog.attribute_map names another catalog field than the signed one: sign it again"
    elif not_set_up(state, attribute):
        found.reason = not_set_up(state, attribute)
    elif attribute in (metric.get("withheld") or {}):
        found.reason = f"{attribute}: withheld: a person is inside it"
    elif state.log_problem:
        found.reason = state.log_problem
    if found.reason:
        return found
    last = catalog_write_log.last_change(state.log, state.catalog.key, metric["uid"], attribute)
    finished = _when((state.catalog.saved or {}).get("finished_at"))
    if last is not None and (finished is None or last.at >= finished):
        found.reason = f"{attribute}: it was written after the newest read: read the catalog again"
        return found
    ours = value_sha(signed["value"])
    if same_words(current, signed["value"]):
        found.state = IN_CATALOG
    elif last is None or last.event == catalog_write_log.NOT_KNOWN and value_sha(current) == last.before:
        found.state = NOT_IN_CATALOG
    elif last.event == catalog_write_log.UNDONE and last.before == ours:
        found.state, found.reason = TAKEN_OUT, f"written before and undone on {last.at.date()}"
    elif last.after == ours:
        found.state = CHANGED_IN_CATALOG
    else:
        found.state = NOT_IN_CATALOG
    return found


def _status_of(state: State, item: str, entry: dict) -> EntryStatus:
    catalog_key, uid = catalog_entry.parse_id(item) or ("", "")
    catalog = state.catalog
    label = catalog.label(uid) if catalog.key == catalog_key and uid in catalog.metrics else uid
    result = EntryStatus(item, uid, label, NOT_CHECKED, entry)
    if entry.get("action") == "revoke":
        result.status = ledger.REVOKED
        return result
    try:
        result.definition = snapshots.read_snapshot(state.project, entry["fingerprint"])
    except snapshots.SnapshotError as e:
        result.reason = str(e)
        return result
    if result.definition is None:
        result.reason = "its signed definition isn't in governance/signed/"
    elif catalog.problem:
        result.reason = catalog.problem
    elif catalog.key != catalog_key:
        result.reason = f"it is for another catalog ({catalog_key}), not the one read ({catalog.key})"
    elif not catalog.complete:
        result.reason = f"catalog read {catalog.run_id} is incomplete: read it again"
    elif uid not in catalog.metrics:
        result.reason = f"the metric is no longer in the catalog (read {catalog.run_id})"
    if result.reason:
        return result
    result.fields = [_field_status(state, catalog.metrics[uid], a, f) for a, f in result.definition["fields"].items()]
    held = {f.state for f in result.fields}
    result.status = next(s for s, among in ((NOT_CHECKED, (NOT_CHECKED,)), (CHANGED_IN_CATALOG, (CHANGED_IN_CATALOG,)),
                                            (NOT_IN_CATALOG, (NOT_IN_CATALOG, TAKEN_OUT)), (IN_CATALOG, (IN_CATALOG,)))
                         if held & set(among))
    result.reason = "; ".join(f.reason for f in result.fields if f.reason)
    result.notes = _source_notes(state, result.definition)
    return result


def _source_notes(state: State, definition: Mapping[str, Any]) -> list[str]:
    """Which signed values no longer say what their source says. The entry stays signed."""
    found = []
    for attribute, signed in definition["fields"].items():
        if signed["from"] == TYPED:
            continue
        if signed["from"] in FROM_AI:
            for e in signed["evidence"]:
                what, why = _since_signing(state, definition["metric"], e, definition["fields"])
                if why:
                    found.append(f"{attribute}: whether {e['id']} changed isn't checked")
                elif what:
                    found.append(f"{attribute}: {e['id']} {what} since signing")
            continue
        source = source_now(state, signed["from"], attribute)
        if source.not_checked:
            found.append(f"{attribute}: whether its source changed isn't checked")
        elif source.text != signed["value"]:
            found.append(f"{attribute}: its source changed since signing")
    return found


def statuses(state: State) -> list[EntryStatus]:
    return [_status_of(state, item, entry) for item, entry in latest_entries(state.project).items()]


def may_act(state: State, status: EntryStatus, signer: str) -> bool:
    """Whether this person may write or revoke an entry: they signed it, or own a configured model it is for."""
    return signer == status.entry.get("signer") or signer in {r.owner for r in state.runs(status.metric)}


@dataclass
class Report:
    problem: str | None
    entries: list[EntryStatus]
    waiting: int = 0                                  # prepared, and not signed as they stand

    @property
    def lines(self) -> list[str]:
        if self.problem:
            return [f"Not checked: {self.problem}"]
        n = {s: sum(1 for e in self.entries if e.status == s) for s in STATUSES}
        words = {IN_CATALOG: "signed and in the catalog", NOT_IN_CATALOG: "not in the catalog yet",
                 CHANGED_IN_CATALOG: "changed in the catalog since written", ledger.REVOKED: "revoked", NOT_CHECKED: "not checked"}
        return ["; ".join(f"{n[s]} {words[s]}" for s in STATUSES if n[s] or s in (IN_CATALOG, NOT_IN_CATALOG))
                + f"; {self.waiting} prepared and waiting for a signature"]

    @property
    def changed(self) -> list[EntryStatus]:
        return [e for e in self.entries if e.status == CHANGED_IN_CATALOG]

    @property
    def missing(self) -> list[EntryStatus]:
        return [e for e in self.entries if e.status == NOT_CHECKED]


def waiting(state: State, known: list[EntryStatus]) -> list[tuple[str, ToSign]]:
    """Prepared entries that aren't signed as they stand."""
    found = [(uid, to_sign(state, uid, known=known)) for uid in prepared(state)]
    return [(uid, ready) for uid, ready in found if not ready.already]


def report(project: Project, now: dt.datetime | None = None) -> Report:
    """Read only. For sign.py and the Status screen."""
    state = load(project, now)
    found = statuses(state)
    return Report(None, found, len(waiting(state, found)))


# ---------------------------------------------------------------- what the catalog checks need

def _fact(s: EntryStatus) -> catalog_entry.Fact:
    note = "; ".join(s.notes)
    if s.status == IN_CATALOG:
        return catalog_entry.Fact(s.metric, s.label, rules.PASSED,
                                  note="; ".join(x for x in (f"holds the signed {', '.join(f.attribute for f in s.fields)}", note) if x))
    if s.status == NOT_CHECKED:
        return catalog_entry.Fact(s.metric, s.label, rules.NOT_CHECKED, s.reason, note)
    parts = [(CHANGED_IN_CATALOG, "changed in the catalog since Countersign wrote it"), (NOT_IN_CATALOG, "signed, not in the catalog yet"),
             (TAKEN_OUT, "signed, written and undone since")]
    why = "; ".join(f"{', '.join(s.named(state))}: {words}" for state, words in parts if s.named(state))
    return catalog_entry.Fact(s.metric, s.label, rules.FAILED, why, note)


def facts(project: Project, now: dt.datetime | None = None) -> catalog_entry.Facts:
    """Which entries are signed and held. Raises SettingsError on a broken setting."""
    store = ledger_store(project)
    broken = ledger.verify_chain(store) + ledger.verify_entries(store)
    if broken:
        return catalog_entry.Facts(f"the sign-off ledger has problems: {broken[0]}")
    if not latest_entries(project):
        return catalog_entry.Facts()
    return catalog_entry.Facts(None, tuple(_fact(s) for s in statuses(load(project, now)) if s.status != ledger.REVOKED))


def rubric_now(project: Project) -> int:
    return rubric_version(load_rubric(project))
