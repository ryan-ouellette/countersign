"""The Inbox: everything waiting on a person, in one list. Read only: nothing here writes.

    build_inbox(project) -> Inbox

Rows come from:
    draft          drafts waiting for review (drafts/*.yml), with their check result
    edited         signed items edited since signing
    rubric         items failing the rubric's rules
    unsigned       items with no signature (a new review row, a newly approved metric)
    revoked        items whose signature was withdrawn
    older rubric   items signed under a lower rubric version
An item can appear under more than one kind. Banners sit above the list for problems that affect
everything: a broken or invalid ledger, an altered or missing snapshot, dbt build results older than
the files (or no build at all), and old in-file signature fields.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from . import drafts, ledger, snapshots
from .dbt_state import DbtStateError, load_state, stale_files
from .items import load_items, old_signature_fields
from .ledger_store import ledger_store
from .project import Project
from .rubric import load_rubric, rules_problems
from .signing import item_statuses

DRAFT, EDITED, RUBRIC, UNSIGNED, REVOKED, OLDER_RUBRIC = "draft", "edited", "rubric", "unsigned", "revoked", "older rubric"
KINDS = (DRAFT, EDITED, RUBRIC, UNSIGNED, REVOKED, OLDER_RUBRIC)
STATUS_KIND = {ledger.EDITED: EDITED, ledger.UNSIGNED: UNSIGNED, ledger.REVOKED: REVOKED,
               ledger.OLDER_RUBRIC: OLDER_RUBRIC}
DRAFTED_ON = re.compile(r"^#\s*Drafted by .* on (\d{4}-\d{2}-\d{2})", re.MULTILINE)


@dataclass
class Row:
    kind: str
    ref: str             # an item ID, or a draft name
    reason: str          # in plain words
    date: str | None
    opens: str           # "item" or "draft": which Review screen opens it


@dataclass
class Inbox:
    rows: list[Row]
    banners: list[str] = field(default_factory=list)

    @property
    def counts(self) -> dict[str, int]:
        return {k: sum(r.kind == k for r in self.rows) for k in KINDS}

    def of(self, kind: str) -> list[Row]:
        return [r for r in self.rows if r.kind == kind]


def _draft_rows(project: Project, banners: list[str]) -> list[Row]:
    names = drafts.list_drafts(project)
    if not names:
        return []
    try:
        layer = drafts.load_layer(project)
    except drafts.DraftError as e:
        banners.append(f"Drafts can't be checked: {e}")
        layer = None
    rows = []
    for name in names:
        path = project.drafts_dir / f"{name}.yml"
        text = path.read_text(encoding="utf-8")
        found = DRAFTED_ON.search(text)
        date = found.group(1) if found else dt.date.fromtimestamp(path.stat().st_mtime).isoformat()
        if layer is None:
            reason = "draft waiting for review (not checked: no dbt manifest)"
        else:
            result = drafts.check_draft(text, project, layer)
            errors = result["errors"]
            if errors:
                more = f" (and {len(errors) - 1} more)" if len(errors) > 1 else ""
                reason = f"draft waiting for review; check fails, so it can't be approved yet: {errors[0]}{more}"
            else:
                reason = "draft waiting for review; check passes"
            if result["conflicts"]:
                reason += f"; {len(result['conflicts'])} conflict(s) for the owner to resolve"
        rows.append(Row(DRAFT, name, reason, date, "draft"))
    return rows


def _item_reason(kind: str, entry: dict | None) -> str:
    if kind == EDITED:
        return f"edited since {entry['signer']} signed it; the signature no longer counts"
    if kind == REVOKED:
        return f"signature withdrawn by {entry['signer']}: {entry.get('reason') or 'no reason recorded'}"
    if kind == OLDER_RUBRIC:
        return f"signed under rubric version {entry.get('rubric_version')}; sign again under the current rubric"
    return "not signed yet"


def build_inbox(project: Project | None = None) -> Inbox:
    project = project or Project()
    banners: list[str] = []

    store = ledger_store(project)
    chain = ledger.verify_chain(store)
    entries = ledger.verify_entries(store)
    if chain:
        banners.append("The sign-off ledger chain is broken: " + "; ".join(chain))
    if entries:
        banners.append("The sign-off ledger has invalid entries: " + "; ".join(entries))
    snap = snapshots.verify_snapshots(project)
    for f in snap.altered:
        banners.append(f"Snapshot {f} no longer matches its name: a signed definition was altered")
    for m in snap.missing:
        banners.append(f"Signed definition not stored for {m}")
    old = old_signature_fields(project)
    if old:
        banners.append("Old signature fields found (they don't count; remove them): " + "; ".join(old))

    rows = _draft_rows(project, banners)

    items = load_items(project)
    statuses = item_statuses(project, items)
    for item_id, s in statuses.items():
        kind = STATUS_KIND.get(s.status)
        if kind:
            rows.append(Row(kind, item_id, _item_reason(kind, s.entry), s.entry.get("signed_on") if s.entry else None,
                            "item"))

    try:
        state = load_state(project)
    except DbtStateError as e:
        banners.append(str(e))
    else:
        stale = sorted({f for it in items.values() for f in stale_files(it, state, project)})
        if stale:
            shown = ", ".join(stale[:3]) + (f" and {len(stale) - 3} more" if len(stale) > 3 else "")
            banners.append(f"dbt build results are older than the files ({shown}): run dbt build before signing")
        for item_id, problems in sorted(rules_problems(state.manifest, load_rubric(project)).items()):
            if problems:
                more = f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""
                rows.append(Row(RUBRIC, item_id, f"fails the rubric: {problems[0]}{more}", None, "item"))

    order = {k: i for i, k in enumerate(KINDS)}
    rows.sort(key=lambda r: (order[r.kind], r.ref))
    return Inbox(rows, banners)
