"""Everything the Review screen shows, for a governed item or a draft. Read only: nothing here writes.

    review_item(project, item_id)    current and signed definition, the diff, rubric problems, tests with
                                     their last results, parts (for a model), ledger history, and the
                                     fingerprints a Sign would cover (`displayed`, for sign_reviewed)
    review_draft(project, name)      the draft, its check result, its evidence grouped by what it supports,
                                     and whether it can be applied
    signed_definition(project, id)   the definition behind the item's latest signature, from its snapshot
    diff(old, new)                   what was added, removed or changed between two definitions

Signed definitions come only from snapshots (governance/signed/). Every ledger entry has one; if a
snapshot is ever missing, Review says so rather than guessing from git history. Upstream SQL and macro
files are stored as fingerprints, so a diff names the file that changed, not the lines.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import drafts, ledger, snapshots
from .dbt_state import DbtStateError, load_state, stale_files, tests_for
from .fingerprint import _normalize
from .items import load_items
from .ledger_store import ledger_store
from .project import Project
from .rubric import load_rubric, rules_problems
from .signing import item_readiness, item_statuses, sign_context

NOT_STORED = "signed definition not stored"


# ---------------------------------------------------------------- diff

@dataclass
class Change:
    kind: str            # "added", "removed" or "changed"
    path: str            # where in the definition, e.g. columns[party].description or code.<file>
    old: object = None
    new: object = None

    @property
    def summary(self) -> str:
        if self.path.startswith("code."):
            return f"{self.path.removeprefix('code.')} {self.kind} since signing"
        return f"{self.path} {self.kind}"


def _named(values) -> bool:
    return isinstance(values, list) and values and all(isinstance(v, dict) and "name" in v for v in values)


def diff(old, new, path: str = "") -> list[Change]:
    """What changed between two definitions. Lists of named blocks (columns, metrics) are matched by name."""
    if isinstance(old, dict) and isinstance(new, dict):
        out = []
        for key in sorted(set(old) | set(new), key=str):
            p = f"{path}.{key}" if path else str(key)
            if key not in old:
                out.append(Change("added", p, None, new[key]))
            elif key not in new:
                out.append(Change("removed", p, old[key], None))
            else:
                out += diff(old[key], new[key], p)
        return out
    if _named(old) and _named(new):
        before, after = {v["name"]: v for v in old}, {v["name"]: v for v in new}
        out = []
        for key in sorted(set(before) | set(after)):
            p = f"{path}[{key}]"
            if key not in before:
                out.append(Change("added", p, None, after[key]))
            elif key not in after:
                out.append(Change("removed", p, before[key], None))
            else:
                out += diff(before[key], after[key], p)
        return out
    return [] if old == new else [Change("changed", path, old, new)]


# ---------------------------------------------------------------- signed definitions

def _entries_for(project: Project, item_id: str) -> list[dict]:
    return [e for e in ledger.entries(ledger_store(project)) if e.get("item") == item_id]


def signed_definition(project: Project | None, item_id: str) -> tuple[dict | None, str | None]:
    """(definition, None) from the snapshot of the item's latest sign entry, or (None, why not)."""
    project = project or Project()
    signs = [e for e in _entries_for(project, item_id) if e.get("action") == "sign"]
    if not signs:
        return None, "never signed"
    try:
        found = snapshots.read_snapshot(project, signs[-1]["fingerprint"])
    except snapshots.SnapshotError as e:
        return None, str(e)
    return (found, None) if found is not None else (None, NOT_STORED)


# ---------------------------------------------------------------- a governed item

@dataclass
class TestResult:
    name: str
    status: str          # pass, warn, fail, error, skipped, or "not run"


@dataclass
class ItemReview:
    item_id: str
    kind: str
    status: str
    owner: str | None
    definition: dict
    signed: dict | None
    signed_note: str | None              # why there is no signed definition to compare with, if any
    changes: list[Change]
    rubric_problems: list[str]
    tests: list[TestResult]
    test_problems: list[str]
    stale_files: list[str]               # changed since the last dbt build: signing is refused until rebuilt
    parts: list[tuple[str, str]]         # models: (dimension, entity or review ID, status)
    history: list[dict]                  # ledger entries, oldest first, with the role shown
    displayed: dict[str, str] = field(default_factory=dict)   # what a Sign would cover: item ID -> fingerprint
    problems: list[str] = field(default_factory=list)         # e.g. no dbt build yet
    not_checked: list[str] = field(default_factory=list)      # sign-off checks that couldn't run (they block signing)


def _history(entries: list[dict]) -> list[dict]:
    return [{
        "action": e.get("action"), "signer": e.get("signer"),
        "role": e.get("signer_role") or "role not recorded", "signed_on": e.get("signed_on"),
        "rubric_version": e.get("rubric_version"), "tests_warned": e.get("tests_warned") or [],
        "reason": e.get("reason"), "fingerprint": e.get("fingerprint"),
    } for e in entries]


def review_item(project: Project | None, item_id: str) -> ItemReview:
    project = project or Project()
    items = load_items(project)
    if item_id not in items:
        raise KeyError(f"No governed item called {item_id!r}.")
    statuses = item_statuses(project, items)
    status = statuses[item_id]
    item = status.item

    signed, note = signed_definition(project, item_id)
    current = _normalize(item.definition)
    changes = diff(signed, current) if signed is not None and status.status == ledger.EDITED else []

    problems, rubric, tests, test_problems, stale = [], [], [], [], []
    try:
        state = load_state(project)
        stale = stale_files(item, state, project)
        if item.kind != "review":
            rubric = rules_problems(state.manifest, load_rubric(project)).get(item_id, [])
        found, test_problems = tests_for(item, state)
        results = state.results_by_id
        tests = [TestResult(name, results.get(uid, "not run")) for name, uid in found]
    except DbtStateError as e:
        problems.append(str(e))

    parts = [(p, statuses[p].status) for p in item.children + item.reviews if p in statuses]
    # A Sign covers the item and, for a model, its parts not already signed (reviews are signed on their own)
    displayed = {item_id: item.fingerprint}
    displayed.update({c: statuses[c].item.fingerprint for c in item.children
                      if c in statuses and statuses[c].status != ledger.SIGNED})

    not_checked = item_readiness(item, sign_context(project, items)).not_checked

    return ItemReview(item_id, item.kind, status.status, item.owner, current, signed, note, changes, rubric, tests,
                      test_problems, stale, parts, _history(_entries_for(project, item_id)), displayed, problems,
                      not_checked)


# ---------------------------------------------------------------- a draft

@dataclass
class DraftReview:
    name: str
    text: str
    metric: dict | None
    errors: list[str]
    warnings: list[str]
    conflicts: list[str]
    evidence: dict[str, list[dict]]      # what each piece supports -> the cited pieces (id, location, excerpt)
    can_apply: bool
    drafted: str | None                  # the "Drafted by ... on ..." line from the draft header


def _header_line(text: str, prefix: str) -> str | None:
    for line in text.splitlines():
        if not line.startswith("#"):
            break
        if line.removeprefix("#").strip().startswith(prefix):
            return line.removeprefix("#").strip()
    return None


def review_draft(project: Project | None, name: str) -> DraftReview:
    project = project or Project()
    text = drafts.load_draft(name, project)
    result = drafts.check_draft(text, project)
    metric = result["metric"]
    grouped: dict[str, list[dict]] = {}
    meta = ((metric or {}).get("config") or {}).get("meta") or {}
    for piece in meta.get("evidence") or []:
        if isinstance(piece, dict):
            grouped.setdefault(str(piece.get("used_for") or "(no use given)"), []).append(
                {k: piece.get(k) for k in ("id", "kind", "location", "excerpt")})
    return DraftReview(name, text, metric, result["errors"], result["warnings"], result["conflicts"], grouped,
                       metric is not None and not result["errors"], _header_line(text, "Drafted by"))
