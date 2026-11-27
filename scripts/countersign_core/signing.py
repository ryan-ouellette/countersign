"""Signing: check an item at sign-off, then write the ledger.

Every sign-off is two steps, so a caller can always show the person what is about to happen:
    plan = plan_sign(...)        # or plan_import_yaml(...); checks everything, writes nothing
    commit(plan)                 # stores each signed definition (snapshots.py), then writes one
                                 # ledger entry per item, only if every check passed

Checks at sign-off, per item:
    the signer is listed in governance/signers.yml and git user.name/user.email match them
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
from .identity import GitIdentity, git_identity, identity_problems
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
    """A model counts as signed only when it and every one of its dimensions and entities are."""
    model = statuses.get(f"model:{model_name}")
    if model is None or not model.counts_as_signed:
        return False
    return all(statuses[c].counts_as_signed for c in model.item.children if c in statuses)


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
    method: str                          # "sign" or "imported"
    checks: list[ItemCheck]
    problems: list[str]                  # problems with the whole plan (identity, ledger, dbt state)
    skipped: list[str]                   # items left out, with the reason, e.g. already signed
    rubric_version: int
    rubric_hash: str

    @property
    def ok(self) -> bool:
        return bool(self.checks) and not self.problems and not any(c.problems for c in self.checks)


def _context(project: Project, signer: str, identity: GitIdentity | None):
    identity = identity or git_identity(project)
    rubric = load_rubric(project)
    problems = identity_problems(project, signer, identity)
    problems += [f"ledger: {p}" for p in ledger.verify_chain(project.ledger)]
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
              today: dt.date | None = None) -> SignPlan:
    project = project or Project()
    items = load_items(project)
    statuses = item_statuses(project, items)
    identity, rubric, problems, state, rubric_results = _context(project, signer, identity)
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

    if not checks and not problems:
        problems.append("nothing to sign")
    return SignPlan(project, signer, identity, "sign", checks, problems, skipped,
                    rubric_version(rubric), rubric_hash(rubric))


def plan_import_yaml(project: Project | None, signer: str, *, identity: GitIdentity | None = None) -> SignPlan:
    """Turn the old in-file signatures (certified_by/certified_on, reviewed_by/reviewed_on) into ledger
    entries, for items signed by `signer` that have no ledger entry yet. Dimensions and entities take
    their model's signature. Each entry keeps the original sign-off date and is marked as imported."""
    project = project or Project()
    items = load_items(project)
    statuses = item_statuses(project, items)
    identity, rubric, problems, state, rubric_results = _context(project, signer, identity)

    checks, skipped = [], []
    for item_id, item in items.items():
        sig = item.yaml_signature
        if sig is None:
            continue
        if statuses[item_id].entry is not None:
            skipped.append(f"{item_id}: already in the ledger")
            continue
        if sig["signer"] != signer:
            skipped.append(f"{item_id}: signed in the file by {sig['signer']}, not {signer}")
            continue
        check = ItemCheck(item, statuses[item_id].status, sig["signed_on"],
                          added_with=f"model:{item.model}" if item.kind in ("dimension", "entity") else None)
        _check_item(check, signer, project, state, rubric_results)
        checks.append(check)

    if not checks and not problems:
        problems.append("no in-file signatures left to import")
    return SignPlan(project, signer, identity, "imported", checks, problems, skipped,
                    rubric_version(rubric), rubric_hash(rubric))


# ---------------------------------------------------------------- writing

def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def commit(plan: SignPlan) -> list[dict]:
    """Write one ledger entry per item in the plan. Refuses unless every check passed."""
    if not plan.ok:
        raise ledger.LedgerError("Not signed: the plan has problems. Fix them and plan again.")
    problems = ledger.verify_chain(plan.project.ledger)
    if problems:
        raise ledger.LedgerError("The ledger chain is broken, so nothing was written: " + "; ".join(problems))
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
            "method": plan.method,
            "fingerprint": check.item.fingerprint,
            "signer": plan.signer,
            "git_name": plan.identity.name,
            "git_email": plan.identity.email,
            "signed_on": check.signed_on,
            "signed_at": signed_at,
            "rubric_version": plan.rubric_version,
            "rubric_hash": plan.rubric_hash,
            "tests_passed": check.tests_passed,
            "tests_warned": check.tests_warned,
        }
        if plan.method == "imported":
            entry["note"] = "imported from the signature fields in the source file"
        new.append(entry)
    return ledger.append(plan.project.ledger, new)


def revoke(project: Project | None, ref: str, signer: str, reason: str, *,
           identity: GitIdentity | None = None) -> dict:
    """Withdraw a signature without editing the item. Only the owner (or, for reviews, a listed signer)."""
    project = project or Project()
    items = load_items(project)
    item_id = resolve(items, ref)
    item = items[item_id]
    identity = identity or git_identity(project)
    problems = identity_problems(project, signer, identity)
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
        "item": item_id, "kind": item.kind, "action": "revoke", "method": "revoke",
        "fingerprint": item.fingerprint, "signer": signer,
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

    def by_status(self, status: str) -> list[ItemStatus]:
        return [s for s in self.statuses.values() if s.status == status]

    @property
    def strict_ok(self) -> bool:
        """What --strict fails on: a broken chain, an altered or missing snapshot, or an item edited since signing."""
        return not self.chain_problems and self.snapshots.ok and not self.by_status(ledger.EDITED)


def verify(project: Project | None = None) -> VerifyResult:
    project = project or Project()
    return VerifyResult(ledger.verify_chain(project.ledger), item_statuses(project),
                        len(ledger.read_lines(project.ledger)), snapshots.verify_snapshots(project))
