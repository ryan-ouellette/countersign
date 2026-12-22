"""Reviewing a Power BI draft (Connectors C6, commit 3): what a person sees, the check after an edit, and the rejection.

    review(project, key)                     the item, its draft, each cited source and whether that source is signed. Reads only
    recheck(project, key)                    every check again; only the draft file's comment block and its check: value change
    reject_powerbi_draft(project, key, why)  move the draft to rejected/, and log who (from the identity source) and why

No AI here: this module and scripts/review_model.py never load the gateway, and no AI-side script loads them. Nothing here
signs; that is scripts/sign.py. Formulas are never shown.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from . import catalog_evidence, ledger, model_drafting as md, pbi_items as pi, pbi_links
from .drafts import DraftError
from .identity import Identity, IdentitySource, acting
from .pbip_model import Table
from .project import Project

NOT_SHOWN = "(not shown: a person is inside it)"


@dataclass
class Source:
    id: str
    used_for: str
    excerpt: str
    location: str
    signed: str = ""                         # a dbt source: whether Countersign holds a signature for it; a catalog
                                             # definition: whether the measure's link to that metric is signed


@dataclass
class ItemReview:
    key: str
    status: pi.PbiStatus
    facts: list[str]                         # kind, type, folder, hidden, supporting
    current: str | None                      # the description in the model now
    description: str                         # the draft
    basis: str
    edited: bool
    sources: list[Source]
    conflicts: list[str]
    check: pi.DraftCheck
    sign_command: str
    cant_sign: str | None                    # a reason that has nothing to do with the draft (the model's level)
    drafted: str = ""
    evidence_changed: list[str] = field(default_factory=list)      # of the earlier signature


def _find(project: Project, key: str) -> tuple[pi.Models, md.ModelRun, md.Target]:
    models = pi.load(project)
    run, target, why = models.find(key)
    if target is None:
        raise DraftError(why)
    if pi.person_inside(run.context, target):
        raise DraftError(pi.PERSON_INSIDE.replace("signed", "reviewed here"))
    return models, run, target


def _dbt_signed(project: Project, ids: list[str]) -> dict[str, str]:
    """For each cited dbt source, the sign-off status of the dbt item that holds its description."""
    if not any(i.startswith("dbt:") for i in ids):
        return {}
    from .signing import item_statuses
    statuses = item_statuses(project)
    by_column = {f"{s.item.model}.{s.item.column}": s for s in statuses.values() if s.item.column}
    found = {}
    for eid in ids:
        name = eid.removeprefix("dbt:")
        if name.startswith("metric."):
            s = statuses.get(f"metric:{name.removeprefix('metric.')}")
        elif "." in name:                    # a column that is no dimension or entity is signed with its model
            s = by_column.get(name) or statuses.get(f"model:{name.split('.')[0]}")
        else:
            s = statuses.get(f"model:{name}")
        if eid.startswith("dbt:"):
            found[eid] = f"{s.status} in Countersign" if s else "not a governed item"
    return found


def _catalog_signed(project: Project, models: pi.Models, run: md.ModelRun, key: str, ids: list[str]) -> dict[str, str]:
    """For each cited catalog definition, whether this measure's link to that very metric is signed. The AI side can't
    look this up: it takes the annotation as it stands."""
    ids = [i for i in ids if i.startswith(catalog_evidence.PREFIX)]
    if not ids:
        return {}
    signed = {s.definition.get("metric") for s in pbi_links.statuses(project, models, pbi_links.load_catalog(project))
              if s.measure == key and s.counts_as_signed and s.definition}
    found = {}
    for eid in ids:
        definition = run.context.catalog.find(eid)
        found[eid] = ("link not checked" if definition is None
                      else "link signed" if definition.uid in signed else "link not signed")
    return found


def review(project: Project, key: str) -> ItemReview:
    models, run, target = _find(project, key)
    ctx, item = run.context, target.item
    check = pi.check_draft(ctx, target)
    if check.saved is None:
        raise DraftError("; ".join(check.problems))
    saved = check.saved

    def shown(text) -> str:
        return NOT_SHOWN if ctx.patterns.found_in(str(text)) else md._one_line(text)

    facts = [f"{target.kind} in table {target.table.name}" if not isinstance(item, Table) else f"table ({item.kind})"]
    for label, value in (("data type", getattr(item, "data_type", None)), ("display folder",
                         getattr(item, "display_folder", None)), ("format", getattr(item, "format_string", None))):
        if value:
            facts.append(f"{label} {shown(value)}")
    facts.append("hidden" if item.hidden else "visible")
    if target.kind == "measure":
        facts.append("supporting measure" if target.supporting else "business metric")
    evidence = pi._evidence_list(saved) or []
    ids = [e["id"] for e in evidence]
    signed = {**_dbt_signed(project, ids), **_catalog_signed(project, models, run, key, ids)}
    sources = [Source(shown(e["id"]), shown(e["used_for"]), shown(e["excerpt"]), shown(e.get("location") or ""),
                      signed.get(e["id"], "")) for e in evidence]
    text = md._one_line(saved.get("description") or "")
    best_guess = saved.get("basis") == "best_guess"
    status = pi.statuses(project, models)[key]
    changed = pi.evidence_now(ctx, status.definition)[0] if status.definition and status.status in pi.STANDING else []
    command = f'python scripts\\sign.py sign "{key}" --signer {run.owner or "<your signer ID>"}'
    return ItemReview(
        key, status, facts, shown(item.description) if item.description else None, shown(text),
        "best guess" if best_guess else "cited", saved.get("drafted_text_sha256") != md._sha(text), sources,
        [shown(c) for c in saved.get("conflicts") or []], check,
        command + (" --confirm-best-guess" if best_guess else ""),
        check.cant_sign if run.level == pi.SIGNABLE_LEVEL else f"the model's level is {run.level}; only items of a public "
                                                               "model can be signed for now",
        f"by {saved.get('drafted_by')} ({saved.get('drafted_model')}) on {str(saved.get('drafted_at'))[:10]}", changed)


def recheck(project: Project, key: str) -> pi.DraftCheck:
    """Run every check again and write the result into the draft file's comment block and check: value. The rest of the
    file, the person's text included, is kept byte for byte."""
    _, run, target = _find(project, key)
    check = pi.check_draft(run.context, target)
    if check.saved is None:
        raise DraftError("; ".join(check.problems))
    raw = check.path.read_bytes().decode("utf-8")
    start = re.search(r"^(?!#)", raw, re.MULTILINE)
    body = raw[start.start():] if start else raw
    body = re.sub(r"^check: [^\r\n]*", f"check: {'pass' if check.ok else 'fail'}", body, count=1, flags=re.MULTILINE)
    problems = check.problems + [f"not checked: {n}" for n in check.not_checked]
    head = md.draft_header(check.saved, problems, check.warnings, target.item.description)
    if not run.context.patterns.found_in(head):
        check.path.write_bytes((head + body).encode("utf-8"))
    return check


def reject_powerbi_draft(project: Project, key: str, reason: str, *, identity: Identity | None = None,
                         source: IdentitySource | None = None, now: dt.datetime | None = None) -> str:
    """Move a draft to rejected/ and log it. Who comes from the identity source, never from typed text (R-021).
    Works for a stale or unreadable draft too. Returns the new path. identity, source and now: tests only."""
    reason = md._one_line(reason or "")
    if not reason:
        raise DraftError("Give a reason for rejecting the draft")
    models = pi.load(project)
    run = models.run_for(key)
    if run is None:
        raise DraftError(models.problem or "no configured Power BI model has this item (model_source.folders)")
    path = md.draft_path(project, run.key, key)
    if not path.exists():
        raise DraftError("it has no draft")
    from .service_scan import identity_patterns_for
    patterns = identity_patterns_for(project)
    if patterns.found_in(reason):
        raise DraftError("Not rejected: the reason has a person inside it. The log is kept in git: say why without naming "
                         "anyone")
    who = acting(project, identity=identity, source=source)
    if not who.ok:
        raise DraftError("Not rejected: " + "; ".join(who.problems))
    fields = who.entry_fields()
    now = now or dt.datetime.now()
    folder = path.parent / "rejected"
    folder.mkdir(exist_ok=True)
    stamp = now.strftime("%Y%m%dT%H%M%S")
    target, n = folder / f"{path.stem}.{stamp}.yml", 1
    while target.exists():
        n += 1
        target = folder / f"{path.stem}.{stamp}-{n}.yml"
    target.write_bytes(md._header([f"REJECTED by {fields['signer']} on {now.date()}: {reason}"]).encode("utf-8")
                       + path.read_bytes())
    # The log is committed, so for a model that isn't public, or a draft whose evidence isn't known to be public, the reason
    # (which may quote the draft) is only a hash there; the words stay in the rejected file, which is git-ignored.
    public = run.level == pi.SIGNABLE_LEVEL and run.context is not None and _rests_on_public(run.context, path, key)
    path.unlink()
    md.log_line(project, "rejected", run.key, run.level, now,
                item=md.HIDDEN_ITEM if patterns.found_in(key) else key, draft_file=project.rel(path),
                moved_to=project.rel(target), rejected_by=fields.pop("signer"), **fields,
                **md._texts(public, "reason", reason))
    return project.rel(target)


def _rests_on_public(ctx: md.Context, path, key: str) -> bool:
    """Whether every source a draft cites is public, now and when it was drafted. False when that can't be told."""
    saved = md.load_saved(path)
    evidence = pi._evidence_list(saved) if saved else None
    logged = pi._logged(ctx.project, key, saved.get("drafted_at")) if saved else None
    return evidence is not None and logged is not None and not logged.get("evidence_not_public") and all(
        md.source_level(ctx, i) == pi.SIGNABLE_LEVEL for i in [e["id"] for e in evidence] + logged.get("evidence_cited", []))


__all__ = ["DraftError", "ItemReview", "Source", "ledger", "recheck", "reject_powerbi_draft", "review"]
