"""Power BI tables, columns and measures as governed items (Connectors C6, commit 3): what a signature covers, each item's
sign-off status, and the checks a saved draft must pass to be signed. Only a person's side of Countersign loads this.

Item ID: the key the model reader gives it, for example pbi:fec:column:Candidates:party. A signature says "this description
is approved for this item, as the item is now". Its signed definition (the snapshot, governance/signed/) holds:

    definition                 the item as it is in the model files, without its description. A formula (DAX) and Power Query
                               text only as hashes; a measure or calculated column also holds the hash of every measure its
                               formula refers to, followed all the way, so changing a base measure voids what rests on it
    description                the approved text
    basis, evidence            cited or best_guess; each cited ID with the hash of the text it cited
    edited_by_person           whether a person changed the AI's text before signing
    model_description_sha256   the description the model file held when it was signed (null: none)

Statuses: the ledger's, plus "signed, not yet in the model" (the item matches, but the model file doesn't hold the approved
text yet: C7 writes it), which never counts as signed, and "not checked" (the model or the snapshot can't be read).

Snapshots are committed to git, so for now an item can be signed only when its model's level is public and so is every
source its draft cites: a description drafted from an internal document may repeat it.
A cited source that changes later doesn't void a signature; report() counts those items.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import ledger, model_drafting as md, snapshots
from .fingerprint import canonical
from .items import Item
from .ledger_store import ledger_store
from .model_pieces import model_items, strip_expression
from .model_rules import NOTHING, description_result, is_supporting
from .pbip_model import Column, Measure, Model, Table
from .project import Project
from .rubric import load_rubric, rubric_version

PREFIX = "pbi:"
KINDS = {"table": "pbi_table", "column": "pbi_column", "measure": "pbi_measure"}
SIGNABLE_LEVEL = "public"
NOT_IN_MODEL = "signed, not yet in the model"
NOT_CHECKED = "not checked"
STATUSES = (ledger.SIGNED, NOT_IN_MODEL, ledger.OLDER_RUBRIC, ledger.EDITED, ledger.REVOKED, ledger.UNSIGNED, NOT_CHECKED)
STANDING = (ledger.SIGNED, ledger.OLDER_RUBRIC, NOT_IN_MODEL)    # a signature that still holds for the item
PERSON_INSIDE = "a person is inside its name or text, so it can't be signed"
BEST_GUESS_NOTE = "best guess, confirmed by the signer"


def is_pbi(ref: str) -> bool:
    return ref.startswith(PREFIX)


# ---------------------------------------------------------------- what is signed

REFERENCE = re.compile(r"\[((?:[^\]]|\]\])+)\]")


def referenced_measures(model: Model, expression: str | None) -> dict[str, str]:
    """Measure key -> hash of its formula, for every measure a formula refers to, followed all the way down. [Name] may
    also be a column; a measure of the same name is then included too, which can only void a signature too often."""
    by_name = {m.name.lower(): m for m in model.measures}
    found: dict[str, str] = {}
    waiting = [expression or ""]
    while waiting:
        text = strip_expression(waiting.pop(), "strip_literals_and_comments")
        for name in REFERENCE.findall(text):
            m = by_name.get(name.replace("]]", "]").strip().lower())
            if m is not None and m.key not in found:
                found[m.key] = md._sha(m.expression or "")
                waiting.append(m.expression or "")
    return dict(sorted(found.items()))


def item_definition(model: Model, table: Table, item: Table | Column | Measure) -> dict[str, Any]:
    """The item as it is in the model files, without its description. Formulas and Power Query text only as hashes."""
    common = {"name": item.name, "hidden": item.hidden, "synonyms": sorted(item.synonyms)}
    if isinstance(item, Table):
        return {**common, "tableKind": item.kind, "sources": list(item.m_fingerprints)}
    common |= {"table": table.name, "displayFolder": item.display_folder,
               "expression_sha256": md._sha(item.expression) if item.expression else None,
               "referenced_measures": referenced_measures(model, item.expression)}
    if isinstance(item, Measure):
        return {**common, "formatString": item.format_string}
    return {**common, "dataType": item.data_type, "summarizeBy": item.summarize_by}


def text_sha(text: str | None) -> str | None:
    """The hash of a description, spacing aside; None when there is none."""
    tidy = md._one_line(text or "")
    return md._sha(tidy) if tidy else None


def signed_definition(model: Model, target: md.Target, saved: dict) -> dict[str, Any]:
    text = md._one_line(saved["description"])
    return {
        "kind": KINDS[target.kind], "item": target.key, "model": model.key,
        "definition": item_definition(model, target.table, target.item),
        "description": text, "basis": saved["basis"],
        "evidence": [{"id": e["id"], "excerpt_sha256": md._sha(e["excerpt"])} for e in saved.get("evidence") or []],
        "edited_by_person": saved.get("drafted_text_sha256") != md._sha(text),
        "model_description_sha256": text_sha(target.item.description),
    }


# ---------------------------------------------------------------- the models, by item

@dataclass
class Models:
    """Every configured model, read once, with its items by key."""
    runs: list[md.ModelRun]
    problem: str | None = None                        # why no model could be read at all
    items: dict[str, tuple[md.ModelRun, md.Target]] = field(default_factory=dict)

    def run_for(self, key: str) -> md.ModelRun | None:
        model_key = key.split(":")[1] if key.count(":") >= 3 else None
        return next((r for r in self.runs if r.key == model_key), None)

    def find(self, key: str) -> tuple[md.ModelRun | None, md.Target | None, str | None]:
        """(the model, the item, why there isn't one)."""
        if key in self.items:
            return (*self.items[key], None)
        run = self.run_for(key)
        if self.problem:
            return None, None, f"not checked: {self.problem}"
        if run is None:
            return None, None, "no configured Power BI model has this item (model_source.folders)"
        if run.refused:
            return run, None, f"not checked: {run.refused}"
        return run, None, "it isn't in the model any more"


def load(project: Project) -> Models:
    """Read every configured model. Raises SettingsError on a broken setting."""
    runs, problem = md.load_models(project, drafting=False)
    keys = [r.key for r in runs]
    for run in runs:
        if run.key != md.HIDDEN_ITEM and keys.count(run.key) > 1:
            run.context, run.refused = None, f"two configured models share the key {run.key}"
    found = Models(runs, problem)
    for run in runs:
        if run.context is None:
            continue
        for table, item in model_items(run.context.model):
            supporting = isinstance(item, Measure) and is_supporting(run.context.book, item)
            found.items[item.key] = (run, md.Target(table, item, supporting))
    return found


def person_inside(ctx: md.Context, target: md.Target) -> bool:
    item = target.item
    texts = [target.key, item.description or "", getattr(item, "expression", None) or "",
             *md._strings(item_definition(ctx.model, target.table, item))]
    return bool({target.table.name, item.name} & ctx.model.restricted_names) or any(ctx.patterns.found_in(t) for t in texts)


# ---------------------------------------------------------------- the checks on a saved draft

@dataclass
class DraftCheck:
    """A saved draft checked again from the beginning. The result saved in the file is never trusted."""
    saved: dict | None
    path: Path
    problems: list[str] = field(default_factory=list)
    not_checked: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    stale: bool = False
    not_public: list[str] = field(default_factory=list)      # cited sources that aren't public: can't be signed

    @property
    def ok(self) -> bool:
        return not self.problems and not self.not_checked

    @property
    def cant_sign(self) -> str | None:
        if not self.not_public:
            return None
        return (f"it cites evidence that isn't public ({', '.join(self.not_public)}): signed text is kept in git, so only "
                "drafts resting on public evidence can be signed for now")


def _evidence_list(saved: dict) -> list[dict] | None:
    found = saved.get("evidence")
    if found is None:
        return []
    fields = ("id", "used_for", "excerpt")
    if not isinstance(found, list) or not all(isinstance(e, dict) and all(isinstance(e.get(f), str) for f in fields)
                                              for e in found):
        return None
    return found


def _logged(project: Project, key: str, drafted_at: Any) -> dict | None:
    """The draft log's line for this draft: what the AI really cited."""
    path = project.draft_log
    if not path.exists():
        return None
    import json
    match = None
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("event") == "drafted" and entry.get("item") == key \
                and entry.get("at") == str(drafted_at):
            match = entry
    return match


def check_draft(ctx: md.Context, target: md.Target) -> DraftCheck:
    """Every rule a draft must pass to be signed, run on the file and the model as they are now."""
    path = md.draft_path(ctx.project, ctx.model.key, target.key)
    result = DraftCheck(None, path)
    if not path.exists():
        result.problems.append("it has no draft: draft it first (scripts/draft_model.py)")
        return result
    saved = md.load_saved(path)
    if saved is None or saved["item"] != target.key:
        result.problems.append(f"its draft file can't be read as a draft of this item: {path.name}")
        return result
    result.saved = saved
    if saved.get("item_fingerprint") != target.item.fingerprint:
        result.stale = True
        result.problems.append("the item changed since it was drafted: draft it again")
    if any(ctx.patterns.found_in(s) for s in md._strings(saved)):
        result.problems.append("the draft has a person inside it")
    text = saved.get("description")
    evidence, basis = _evidence_list(saved), saved.get("basis")
    if not isinstance(text, str) or not text.strip():
        result.problems.append("the draft has no description")
        text = ""
    if evidence is None:
        result.problems.append("the draft's evidence can't be read: draft it again")
    if basis not in ("cited", "best_guess") or (evidence is not None and (basis == "cited") != bool(evidence)):
        result.problems.append("it must either cite evidence or be a best guess, never both or neither")
    if basis == "best_guess" and not ctx.draft_rules.best_guess_instead:
        result.problems.append("best guesses are off (rubric.yml power_bi_drafts)")
    logged = _logged(ctx.project, target.key, saved.get("drafted_at"))
    if logged is None:
        result.not_checked.append("the draft log has no line for this draft, so its evidence can't be confirmed: draft it "
                                  "again")
    elif logged.get("basis") != basis or logged.get("evidence_cited") != [e["id"] for e in evidence or []]:
        result.problems.append("its basis or evidence isn't what the draft log records: only the description may be edited. "
                               "Draft it again")
    for e in evidence or []:
        now, why = md.source_now(ctx, e["id"])
        if why:
            result.not_checked.append(f"its evidence {e['id']} couldn't be checked: {why}")
        elif now != e["excerpt"]:
            result.problems.append(f"its evidence {e['id']} changed since it was drafted: draft it again")
    # The level as it is now, and as it was when drafted (from the log, never from the draft file).
    then = (logged or {}).get("evidence_not_public") or []
    result.not_public = list(dict.fromkeys(
        [f"{e['id']}, {md.source_level(ctx, e['id']) or 'unclassified'}" for e in evidence or []
         if md.source_now(ctx, e["id"])[0] is not None and md.source_level(ctx, e["id"]) != SIGNABLE_LEVEL]
        or [f"{i}, when it was drafted" for i in then]))
    if text:
        problems, warnings = md.check_text(ctx, target, md._one_line(text), [e["excerpt"] for e in evidence or []])
        result.problems += [p.text for p in problems]
        result.warnings += [w.text for w in warnings]
    return result


# ---------------------------------------------------------------- status

@dataclass
class PbiStatus:
    key: str
    status: str
    entry: dict | None = None
    definition: dict | None = None                    # the signed definition, when there is a readable one
    reason: str = ""                                  # why not checked, or why it isn't in the model

    @property
    def counts_as_signed(self) -> bool:
        return self.status in ledger.COUNTS_AS_SIGNED


def latest_entries(project: Project) -> dict[str, dict]:
    return {k: e for k, e in ledger.latest_by_item(ledger.entries(ledger_store(project))).items() if is_pbi(k)}


def status_of(project: Project, models: Models, key: str, entry: dict | None, version: int) -> PbiStatus:
    run, target, why = models.find(key)
    if entry is None:
        return PbiStatus(key, NOT_CHECKED if target is None else ledger.UNSIGNED, reason=why or "")
    if entry.get("action") == "revoke":
        return PbiStatus(key, ledger.REVOKED, entry)
    try:
        signed = snapshots.read_snapshot(project, entry["fingerprint"])
    except snapshots.SnapshotError as e:
        return PbiStatus(key, NOT_CHECKED, entry, reason=str(e))
    if signed is None:
        return PbiStatus(key, NOT_CHECKED, entry, reason="its signed definition isn't in governance/signed/")
    if target is None:
        return PbiStatus(key, NOT_CHECKED, entry, signed, why)
    if canonical(item_definition(run.context.model, target.table, target.item)) != canonical(signed["definition"]):
        return PbiStatus(key, ledger.EDITED, entry, signed, "the item changed since it was signed")
    held = text_sha(target.item.description)
    if held == text_sha(signed["description"]):
        older = int(entry.get("rubric_version") or 0) < version
        return PbiStatus(key, ledger.OLDER_RUBRIC if older else ledger.SIGNED, entry, signed)
    if held is None or held == signed["model_description_sha256"]:
        return PbiStatus(key, NOT_IN_MODEL, entry, signed)
    return PbiStatus(key, ledger.EDITED, entry, signed, "its description in the model was changed after signing")


def statuses(project: Project, models: Models) -> dict[str, PbiStatus]:
    """Every item in the models, and every item the ledger has an entry for that isn't in them."""
    version = rubric_version(load_rubric(project))
    latest = latest_entries(project)
    keys = list(models.items) + [k for k in latest if k not in models.items]
    return {k: status_of(project, models, k, latest.get(k), version) for k in keys}


def listed(models: Models, s: PbiStatus) -> bool:
    """Whether to show an item: everything with a ledger entry, and every item whose description something asks for (not
    hidden columns or Desktop's own date tables)."""
    if s.entry is not None or s.key not in models.items:
        return True
    run, target = models.items[s.key]
    return description_result(run.context.book, target.table, target.item)[0] != NOTHING


def evidence_now(ctx: md.Context, definition: dict) -> tuple[list[str], list[str]]:
    """(cited IDs whose text changed since signing, cited IDs that can't be checked)."""
    changed, unknown = [], []
    for e in definition.get("evidence") or []:
        now, why = md.source_now(ctx, e["id"])
        if why:
            unknown.append(e["id"])
        elif now is None or md._sha(now) != e["excerpt_sha256"]:
            changed.append(e["id"])
    return changed, unknown


@dataclass
class ModelReport:
    name: str                                         # safe to show
    counts: dict[str, int]
    problem: str | None = None
    evidence_changed: list[str] = field(default_factory=list)      # signed items, shown keys
    evidence_unknown: list[str] = field(default_factory=list)

    def line(self) -> str:
        if self.problem:
            return f"{self.name}: not checked: {self.problem}"
        always = (ledger.SIGNED, NOT_IN_MODEL, ledger.UNSIGNED)
        return f"{self.name}: " + "; ".join(f"{self.counts.get(s, 0)} {s}" for s in STATUSES
                                            if s in always or self.counts.get(s))

    def evidence_line(self) -> str | None:
        """None when nothing from this model is signed."""
        standing = sum(self.counts.get(s, 0) for s in STANDING)
        if not standing:
            return None
        line = (f"{self.name}: {len(self.evidence_changed)} of {standing} signed items cite evidence that changed since "
                "signing (a note: the signatures stay valid)")
        return line + (f"; {len(self.evidence_unknown)} couldn't be checked" if self.evidence_unknown else "")


@dataclass
class Report:
    """The sign-off counts of every Power BI model, for sign.py and the Status screen."""
    problem: str | None
    models: list[ModelReport]
    edited: list[PbiStatus]
    missing: list[PbiStatus]                          # signed, but not checked: gone from the model, or unreadable

    @property
    def lines(self) -> list[str]:
        return [f"Not checked: {self.problem}"] if self.problem else [m.line() for m in self.models]


def report(project: Project, models: Models | None = None) -> Report:
    """Read only. Items whose description nothing asks for (hidden columns) are left out unless they are signed."""
    models = models or load(project)
    found = statuses(project, models)
    reports = []
    for run in models.runs:
        r = ModelReport(run.name, {}, run.refused)
        reports.append(r)
        if run.context is None:
            continue
        for key, (item_run, _) in models.items.items():
            s = found[key]
            if item_run is not run or not listed(models, s):
                continue
            r.counts[s.status] = r.counts.get(s.status, 0) + 1
            if s.status in STANDING:
                changed, unknown = evidence_now(run.context, s.definition)
                if changed:
                    r.evidence_changed.append(key)
                elif unknown:
                    r.evidence_unknown.append(key)
    signed = [s for s in found.values() if s.entry is not None]
    return Report(models.problem, reports, [s for s in signed if s.status == ledger.EDITED],
                  [s for s in signed if s.status == NOT_CHECKED])


# ---------------------------------------------------------------- an item ready to sign

@dataclass
class ToSign:
    """One Power BI item as it would be signed: what sign.py shows, and the Item whose fingerprint goes in the ledger."""
    key: str
    item: Item | None
    status: PbiStatus | None
    saved: dict | None = None
    problems: list[str] = field(default_factory=list)
    not_checked: list[str] = field(default_factory=list)
    already: bool = False
    current_description: str | None = None
    attention: list[str] = field(default_factory=list)       # it passes, but bulk sign-off leaves it out (R-093)


def to_sign(project: Project, models: Models, key: str, *, confirm_best_guess: bool = False,
            status: PbiStatus | None = None) -> ToSign:
    """Everything that must be true of the item and its draft. Who signs is signing.py's job. status: the item's status when
    the caller already has it from statuses(), so a batch reads the ledger once."""
    run, target, why = models.find(key)
    if target is None:
        shown = key if run is not None or not models.runs else key.split(":")[0] + ":..."
        problem = ToSign(shown, None, None)
        (problem.not_checked if (why or "").startswith("not checked: ") else problem.problems).append(
            (why or "").removeprefix("not checked: "))
        return problem
    ctx = run.context
    if person_inside(ctx, target):
        return ToSign(md.HIDDEN_ITEM, None, None, problems=[PERSON_INSIDE])
    if status is None:
        status = status_of(project, models, key, latest_entries(project).get(key), rubric_version(load_rubric(project)))
    result = ToSign(key, None, status, current_description=target.item.description)
    if run.level != SIGNABLE_LEVEL:
        result.problems.append(f"the model's level is {run.level}: only items of a public model can be signed for now, "
                               "because signed text is kept in git")
        return result
    if ctx.level.problem:
        result.not_checked.append(ctx.level.problem)
    checked = check_draft(ctx, target)
    result.saved = checked.saved
    if status.status in (ledger.SIGNED, NOT_IN_MODEL) and (checked.saved is None or checked.stale):
        result.already = True                    # nothing newer to sign
        return result
    result.problems += checked.problems
    result.not_checked += checked.not_checked
    if checked.cant_sign:
        result.problems.append(checked.cant_sign)
    if checked.saved is None or not checked.ok or checked.cant_sign:
        return result
    definition = signed_definition(ctx.model, target, checked.saved)
    conflicts = len(checked.saved.get("conflicts") or [])
    result.attention = [*(["a best guess"] if definition["basis"] == "best_guess" else []),
                        *(f"warning: {w}" for w in checked.warnings),
                        *([f"{conflicts} conflict(s) to resolve"] if conflicts else [])]
    result.item = Item(id=key, kind=definition["kind"], name=target.item.name, model=ctx.model.key, owner=run.owner,
                       definition=definition, source_files=[])
    if status.status in (ledger.SIGNED, NOT_IN_MODEL) and all(
            status.definition[f] == definition[f] for f in ("description", "basis", "evidence")):
        result.already = True
    elif definition["basis"] == "best_guess" and not confirm_best_guess:
        result.problems.append("it is a best guess with no evidence: review it, then sign it with --confirm-best-guess")
    return result
