"""Signing: check an item at sign-off, then write the ledger.

Every sign-off is two steps, so a caller can always show the person what is about to happen:
    plan = plan_sign(...)        # checks everything, writes nothing
    commit(plan)                 # stores each signed definition (snapshots.py), then writes one
                                 # ledger entry per item, only if every check passed

Checks at sign-off, per item:
    the signer is listed in governance/signers.yml and git user.name/user.email match them
    the signer's role in signers.yml is one of the allowed roles (a role typed on the command must
    match it); the role is recorded in each entry as signer_role, with "schema": 2
    the signer is the item's owner (dimensions and entities: the model's owner; reviews: anyone listed)
    the item passes the rubric's rules (scripts/check_governance.py shows the same results)
    the item's dbt tests passed in the last dbt build, and its files have not changed since
    the ledger chain is intact
Signing a model also signs its dimensions and entities that are not already signed, as separate
entries, so editing one of them later voids only that one.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from . import ledger, snapshots
from .dbt_state import DbtState, DbtStateError, load_state, stale_files, test_check
from .identity import (GitIdentity, Signer, git_identity, identity_problems, role_problems,  # noqa: F401
                       signer_for, signer_role)
from .items import Item, load_items, resolve
from .project import Project
from .rubric import load_rubric, rubric_hash, rubric_version, rules_problems


# ---------------------------------------------------------------- status of every item

@dataclass
class ItemStatus:
    item: Item
    status: str
    entry: dict | None          # the latest ledger entry for this item, if any

    @property
    def counts_as_signed(self) -> bool:
        return self.status in ledger.COUNTS_AS_SIGNED


def item_statuses(project: Project | None = None, items: dict[str, Item] | None = None) -> dict[str, ItemStatus]:
    project = project or Project()
    items = items if items is not None else load_items(project)
    version = rubric_version(load_rubric(project))
    latest = ledger.latest_by_item(ledger.entries(project.ledger))
    return {item_id: ItemStatus(item, ledger.status_of(item.fingerprint, latest.get(item_id), version),
                                latest.get(item_id))
            for item_id, item in items.items()}


def model_is_signed(statuses: dict[str, ItemStatus], model_name: str) -> bool:
    """A model counts as signed only when it, every one of its dimensions and entities, and every row of
    every row-signed seed upstream of it (the filing reviews) are signed."""
    return not unsigned_parts(statuses, model_name, include_model=True)


def unsigned_parts(statuses: dict[str, ItemStatus], model_name: str, include_model: bool = False) -> list[str]:
    """The items that keep a model from counting as signed, each with its status."""
    model = statuses.get(f"model:{model_name}")
    if model is None:
        return [f"model:{model_name} ({ledger.UNSIGNED})"]
    parts = [model.item.id] if include_model else []
    parts += model.item.children + model.item.reviews
    return [f"{p} ({statuses[p].status})" for p in parts if p in statuses and not statuses[p].counts_as_signed]


# ---------------------------------------------------------------- planning a sign-off

@dataclass
class ItemCheck:
    item: Item
    status_before: str
    signed_on: str
    problems: list[str] = field(default_factory=list)
    tests_passed: list[str] = field(default_factory=list)
    tests_warned: list[str] = field(default_factory=list)
    added_with: str | None = None       # set when a model's sign-off pulled this item in


@dataclass
class SignPlan:
    project: Project
    signer: str
    identity: GitIdentity
    method: str                          # "sign" (the 46 entries imported in 2026 say "imported")
    checks: list[ItemCheck]
    problems: list[str]                  # problems with the whole plan (identity, ledger, dbt state)
    skipped: list[str]                   # items left out, with the reason, e.g. already signed
    rubric_version: int
    rubric_hash: str
    notes: list[str] = field(default_factory=list)   # not blocking: e.g. reviews the model waits on
    signer_role: str | None = None       # from signers.yml; recorded in every entry

    @property
    def ok(self) -> bool:
        return bool(self.checks) and not self.problems and not any(c.problems for c in self.checks)


def _ledger_problems(project: Project) -> list[str]:
    return ledger.verify_chain(project.ledger) + ledger.verify_entries(project.ledger)


def _context(project: Project, signer: str, identity: GitIdentity | None, role: str | None = None):
    identity = identity or git_identity(project)
    rubric = load_rubric(project)
    problems = identity_problems(project, signer, identity)
    problems += role_problems(project, signer, role)
    problems += [f"ledger: {p}" for p in _ledger_problems(project)]
    state: DbtState | None = None
    rubric_results: dict[str, list[str]] = {}
    try:
        state = load_state(project)
        rubric_results = rules_problems(state.manifest, rubric)
    except DbtStateError as e:
        problems.append(str(e))
    return identity, rubric, problems, state, rubric_results


def _check_item(check: ItemCheck, signer: str, project: Project, state: DbtState | None,
                rubric_results: dict[str, list[str]]) -> None:
    item = check.item
    if item.owner and item.owner != signer:
        check.problems.append(f"the owner is {item.owner}; only the owner can sign it")
    if state is None:
        return
    stale = stale_files(item, state, project)
    if stale:
        check.problems.append(f"changed since the last dbt build ({', '.join(stale)}); run dbt build first")
    if item.kind != "review":
        if item.id not in rubric_results:
            check.problems.append("not found in the dbt manifest; run dbt build first")
        else:
            check.problems += [f"rubric: {p}" for p in rubric_results[item.id]]
    passed, warned, test_problems = test_check(item, state)
    check.tests_passed, check.tests_warned = passed, warned
    check.problems += test_problems


def plan_sign(project: Project | None, refs: list[str], signer: str, *, identity: GitIdentity | None = None,
              today: dt.date | None = None, role: str | None = None) -> SignPlan:
    """role: optional; when given it must match the signer's role in signers.yml."""
    project = project or Project()
    items = load_items(project)
    statuses = item_statuses(project, items)
    identity, rubric, problems, state, rubric_results = _context(project, signer, identity, role)
    signed_on = (today or dt.date.today()).isoformat()

    wanted: list[tuple[str, str | None]] = []
    for ref in refs:
        try:
            item_id = resolve(items, ref)
        except KeyError as e:
            problems.append(str(e))
            continue
        wanted.append((item_id, None))
        for child in items[item_id].children:
            wanted.append((child, item_id))

    checks, skipped, seen = [], [], set()
    for item_id, parent in wanted:
        if item_id in seen:
            continue
        seen.add(item_id)
        status = statuses[item_id].status
        if status == ledger.SIGNED:
            skipped.append(f"{item_id}: already signed")
            continue
        check = ItemCheck(items[item_id], status, signed_on, added_with=parent)
        _check_item(check, signer, project, state, rubric_results)
        checks.append(check)

    # A model that depends on filing reviews counts as signed only once every review is signed. Reviews
    # are decisions about filings, so they are signed on their own, never along with the model.
    notes = []
    for item_id, parent in wanted:
        if parent is None and items[item_id].reviews:
            waiting = [r for r in items[item_id].reviews if not statuses[r].counts_as_signed and r not in seen]
            notes += [f"{r} is {statuses[r].status}: sign it on its own; {item_id} counts as signed only "
                      f"once every review is" for r in waiting]

    if not checks and not problems:
        problems.append("nothing to sign")
    return SignPlan(project, signer, identity, "sign", checks, problems, skipped,
                    rubric_version(rubric), rubric_hash(rubric), notes, signer_role(project, signer))


# ---------------------------------------------------------------- writing

def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def commit(plan: SignPlan) -> list[dict]:
    """Write one ledger entry per item in the plan. Refuses unless every check passed."""
    if not plan.ok:
        raise ledger.LedgerError("Not signed: the plan has problems. Fix them and plan again.")
    problems = _ledger_problems(plan.project)
    if problems:
        raise ledger.LedgerError("The ledger has problems, so nothing was written: " + "; ".join(problems))
    # Snapshots first, ledger second, so an entry never points at a missing snapshot.
    for check in plan.checks:
        snapshots.write_snapshot(plan.project, check.item)
    signed_at = _now()
    new = []
    for check in plan.checks:
        entry = {
            "item": check.item.id,
            "kind": check.item.kind,
            "action": "sign",
            "schema": ledger.SCHEMA,
            "method": plan.method,
            "fingerprint": check.item.fingerprint,
            "signer": plan.signer,
            "signer_role": plan.signer_role,
            "git_name": plan.identity.name,
            "git_email": plan.identity.email,
            "signed_on": check.signed_on,
            "signed_at": signed_at,
            "rubric_version": plan.rubric_version,
            "rubric_hash": plan.rubric_hash,
            "tests_passed": check.tests_passed,
            "tests_warned": check.tests_warned,
        }
        new.append(entry)
    return ledger.append(plan.project.ledger, new)


def sign_reviewed(project: Project | None, refs: list[str], expected: dict[str, str], *, confirmed: bool,
                  identity: GitIdentity | None = None, today: dt.date | None = None) -> list[dict]:
    """Sign exactly what the person was shown: the review app's Sign button.

    expected maps each item ID the screen displayed to the fingerprint it displayed (review_item's
    `displayed`). The signer is whoever this machine's git identity belongs to; there is no picker.
    Plans again, and refuses unless the person confirmed, every planned item was displayed, no
    fingerprint changed since, and every sign-off check passes. Only then commits.
    """
    project = project or Project()
    if not confirmed:
        raise ledger.LedgerError("Not signed: confirm that you have reviewed the definition, its evidence and its tests")
    identity = identity or git_identity(project)
    signer = signer_for(identity, project)
    if signer is None:
        raise ledger.LedgerError(f"Not signed: git identity {identity.name} <{identity.email}> is not a listed signer")
    plan = plan_sign(project, refs, signer.id, identity=identity, today=today)
    changed = [c.item.id for c in plan.checks
               if c.item.id not in expected or expected[c.item.id] != c.item.fingerprint]
    if changed:
        raise ledger.LedgerError("Not signed: changed while you were reviewing; reload. (" + ", ".join(changed) + ")")
    if not plan.ok:
        problems = plan.problems + [f"{c.item.id}: {p}" for c in plan.checks for p in c.problems]
        raise ledger.LedgerError("Not signed: " + "; ".join(problems))
    return commit(plan)


def revoke(project: Project | None, ref: str, signer: str, reason: str, *,
           identity: GitIdentity | None = None, role: str | None = None) -> dict:
    """Withdraw a signature without editing the item. Only the owner (or, for reviews, a listed signer)."""
    project = project or Project()
    items = load_items(project)
    item_id = resolve(items, ref)
    item = items[item_id]
    identity = identity or git_identity(project)
    problems = identity_problems(project, signer, identity) + role_problems(project, signer, role)
    if item.owner and item.owner != signer:
        problems.append(f"the owner is {item.owner}; only the owner can revoke it")
    if not reason.strip():
        problems.append("a reason is required")
    status = item_statuses(project, items)[item_id]
    if status.entry is None or status.status == ledger.REVOKED:
        problems.append("it has no signature to revoke")
    if problems:
        raise ledger.LedgerError("Not revoked: " + "; ".join(problems))
    rubric = load_rubric(project)
    entry = {
        "item": item_id, "kind": item.kind, "action": "revoke", "schema": ledger.SCHEMA, "method": "revoke",
        "fingerprint": item.fingerprint, "signer": signer, "signer_role": signer_role(project, signer),
        "git_name": identity.name, "git_email": identity.email,
        "signed_on": dt.date.today().isoformat(), "signed_at": _now(),
        "rubric_version": rubric_version(rubric), "rubric_hash": rubric_hash(rubric),
        "reason": reason.strip(),
    }
    return ledger.append(project.ledger, [entry])[0]


# ---------------------------------------------------------------- verify

@dataclass
class VerifyResult:
    chain_problems: list[str]
    statuses: dict[str, ItemStatus]
    entry_count: int
    snapshots: snapshots.SnapshotReport
    entry_problems: list[str] = field(default_factory=list)   # schema and signer_role (ledger.verify_entries)

    def by_status(self, status: str) -> list[ItemStatus]:
        return [s for s in self.statuses.values() if s.status == status]

    @property
    def ledger_ok(self) -> bool:
        """What --strict-ledger (CI) fails on: a broken chain, an invalid entry, or an altered or missing snapshot.
        An item edited since signing is only a warning here."""
        return not self.chain_problems and not self.entry_problems and self.snapshots.ok

    @property
    def strict_ok(self) -> bool:
        """What --strict fails on: a broken chain, an invalid entry, an altered or missing snapshot, or an item
        edited since signing."""
        return (not self.chain_problems and not self.entry_problems and self.snapshots.ok
                and not self.by_status(ledger.EDITED))


def verify(project: Project | None = None) -> VerifyResult:
    project = project or Project()
    return VerifyResult(ledger.verify_chain(project.ledger), item_statuses(project),
                        len(ledger.read_lines(project.ledger)), snapshots.verify_snapshots(project),
                        ledger.verify_entries(project.ledger))
