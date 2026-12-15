"""Signing: check an item at sign-off, then write the ledger.

Every sign-off is two steps, so a caller can always show the person what is about to happen:
    plan = plan_sign(...)        # checks everything, writes nothing
    commit(plan)                 # stores each signed definition (snapshots.py), then writes one
                                 # ledger entry per item, only if every check passed and the
                                 # ledger's head is still the one the plan was made on

Checks at sign-off, per item:
    the identity source (identity.py; git and governance/signers.yml today) confirms this is the signer
    the signer's role is in signing.allowed_roles in governance/organization.yml (a role typed on the
    command must match it); the role is recorded in each entry as signer_role, with "schema": 3 and
    "section": "metadata"
    the signer is the item's owner (dimensions and entities: the model's owner; reviews: anyone listed)
    the item passes the rubric's rules (scripts/check_governance.py shows the same results)
    the item's dbt tests passed in the last dbt build, and its files have not changed since
    the ledger chain is intact
Each check is a countersign_core.rules result. "Not checked" (no manifest, no real build results, files
changed since the build) blocks signing exactly like "failed", and the plan says why and what to do.
Signing a model also signs its dimensions and entities that are not already signed, as separate
entries, so editing one of them later voids only that one.

Power BI items (pbi:...; pbi_items.py) go through the same plan, commit and revoke. What is checked is their draft, not
the dbt rubric rules and tests: see pbi_items.to_sign. A best guess needs confirm_best_guess.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from . import ledger, pbi_items, rules, snapshots
from .ledger_store import LedgerStore, ledger_store
from .dbt_state import DbtAccess, dbt_access, tests_result
from .identity import Acting, GitIdentity, Identity, IdentitySource, Signer, acting, signer_for  # noqa: F401
from .items import Item, load_items, resolve
from .project import Project
from .rubric import load_rubric, rubric_hash, rubric_version, rubric_results
from .rules import Access, Result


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
    latest = ledger.latest_by_item(ledger.entries(ledger_store(project)))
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
    not_checked: list[str] = field(default_factory=list)   # checks that couldn't run: they block too
    pbi: pbi_items.ToSign | None = None  # a Power BI item: the draft being signed, for the person to read

    @property
    def ok(self) -> bool:
        return not self.problems and not self.not_checked


@dataclass
class SignPlan:
    project: Project
    signer: str
    identity: Identity | None
    method: str                          # "sign" (the 46 entries imported in 2026 say "imported")
    checks: list[ItemCheck]
    problems: list[str]                  # problems with the whole plan (identity, ledger, dbt state)
    skipped: list[str]                   # items left out, with the reason, e.g. already signed
    rubric_version: int
    rubric_hash: str
    notes: list[str] = field(default_factory=list)   # not blocking: e.g. reviews the model waits on
    signer_role: str | None = None       # from the identity source; recorded in every entry
    acting: Acting | None = None         # who is signing, worked out once; every entry copies entry_fields()
    ledger_head: str | None = None       # the ledger's head when planned: commit appends only onto that head
    confirmed_best_guess: bool = False   # Power BI items: the person confirmed signing a best guess

    @property
    def identity_shown(self) -> str:
        """The identity for the plan's header: name and email only when they match the signer."""
        return self.acting.shown_as() if self.acting is not None else "identity: unknown"

    @property
    def ok(self) -> bool:
        return bool(self.checks) and not self.problems and all(c.ok for c in self.checks)

    @property
    def not_checked_count(self) -> int:
        return sum(1 for c in self.checks if c.not_checked)


def _ledger_problems(store: LedgerStore) -> list[str]:
    return ledger.verify_chain(store) + ledger.verify_entries(store)


# ---------------------------------------------------------------- readiness: the item checks at sign-off

@dataclass
class Readiness:
    """The sign-off checks on one item, apart from who signs: the rubric (not for reviews) and its tests."""
    item_id: str
    rubric: Result | None                # None for filing reviews: the rubric doesn't cover them
    tests: Result
    tests_passed: list[str] = field(default_factory=list)
    tests_warned: list[str] = field(default_factory=list)

    @property
    def result(self) -> Result:
        return rules.combine([r for r in (self.rubric, self.tests) if r is not None])

    @property
    def problems(self) -> list[str]:
        rubric = [f"rubric: {p}" for p in self.rubric.problems] if self.rubric is not None else []
        return rubric + list(self.tests.problems)

    @property
    def not_checked(self) -> list[str]:
        return list(self.result.not_checked)


@dataclass
class SignContext:
    """What every item check in one run shares: the dbt access and the rubric results."""
    project: Project
    dbt: DbtAccess
    rubric: dict
    rubric_by_item: dict[str, Result]


def sign_context(project: Project, items: dict[str, Item] | None = None) -> SignContext:
    items = items if items is not None else load_items(project)
    dbt = dbt_access(project)
    rubric = load_rubric(project)
    by_item = (rubric_results(dbt.manifest, rubric, dbt.access, items=items, project=project,
                              manifest_built_at=dbt.manifest_built_at)
               if dbt.manifest is not None else {})
    return SignContext(project, dbt, rubric, by_item)


def item_readiness(item: Item, ctx: SignContext) -> Readiness:
    rubric = None
    if item.kind != "review":
        rubric = ctx.rubric_by_item.get(item.id)
        if rubric is None:
            rubric = rules.not_checked(ctx.dbt.access.why_missing(Access.MANIFEST)
                                       if not ctx.dbt.access.has(Access.MANIFEST)
                                       else "not in the dbt manifest: run dbt parse inside fec_semantic")
    tests, passed, warned = tests_result(item, ctx.dbt, ctx.project)
    return Readiness(item.id, rubric, tests, passed, warned)


def readiness(project: Project | None = None,
              items: dict[str, Item] | None = None) -> tuple[SignContext, dict[str, Readiness]]:
    """Every item's sign-off checks (rubric and tests), without a signer. Read only: sign.py status uses it."""
    project = project or Project()
    items = items if items is not None else load_items(project)
    ctx = sign_context(project, items)
    return ctx, {item_id: item_readiness(item, ctx) for item_id, item in items.items()}


def _context(project: Project, signer: str, identity: Identity | None, role: str | None = None,
             items: dict[str, Item] | None = None, source: IdentitySource | None = None):
    who = acting(project, signer, role, identity=identity, source=source)
    problems = list(who.problems)
    problems += [f"ledger: {p}" for p in _ledger_problems(ledger_store(project))]
    if items == {}:                        # only Power BI items: the dbt rubric rules and tests don't apply
        return who, problems, SignContext(project, dbt_access(project), load_rubric(project), {})
    return who, problems, sign_context(project, items)


def _pbi_checks(project: Project, keys: list[str], signer: str, signed_on: str,
                confirm_best_guess: bool) -> tuple[list[ItemCheck], list[str], list[str]]:
    """(checks, problems, skipped) for Power BI items."""
    checks, problems, skipped = [], [], []
    models = pbi_items.load(project)
    for key in dict.fromkeys(keys):
        ready = pbi_items.to_sign(project, models, key, confirm_best_guess=confirm_best_guess)
        if ready.already:
            skipped.append(f"{key}: already signed")
            continue
        if ready.item is None:
            problems += [f"{ready.key}: {p}" for p in ready.problems]
            problems += [f"{ready.key}: not checked: {p}" for p in ready.not_checked]
            continue
        check = ItemCheck(ready.item, ready.status.status, signed_on, list(ready.problems), pbi=ready,
                          not_checked=list(ready.not_checked))
        if ready.item.owner and ready.item.owner != signer:
            check.problems.append(f"the owner is {ready.item.owner}; only the owner can sign it")
        checks.append(check)
    return checks, problems, skipped


def _check_item(check: ItemCheck, signer: str, ctx: SignContext) -> None:
    item = check.item
    if item.owner and item.owner != signer:
        check.problems.append(f"the owner is {item.owner}; only the owner can sign it")
    ready = item_readiness(item, ctx)
    check.tests_passed, check.tests_warned = ready.tests_passed, ready.tests_warned
    check.problems += ready.problems
    check.not_checked += ready.not_checked


def plan_sign(project: Project | None, refs: list[str], signer: str, *, identity: Identity | None = None,
              today: dt.date | None = None, role: str | None = None,
              source: IdentitySource | None = None, confirm_best_guess: bool = False) -> SignPlan:
    """role: optional; when given it must match the signer's role. identity and source: tests only.
    confirm_best_guess: the person says they reviewed the Power BI best guesses among the items."""
    project = project or Project()
    head = ledger_store(project).head()       # the ledger this plan is based on; commit refuses if it moved
    pbi_keys = [r for r in refs if pbi_items.is_pbi(r)]
    refs = [r for r in refs if not pbi_items.is_pbi(r)]
    items = load_items(project) if refs else {}
    statuses = item_statuses(project, items)
    who, problems, ctx = _context(project, signer, identity, role, items, source)
    rubric = ctx.rubric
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
        _check_item(check, signer, ctx)
        checks.append(check)
    if pbi_keys:
        pbi_checks, pbi_problems, pbi_skipped = _pbi_checks(project, pbi_keys, signer, signed_on, confirm_best_guess)
        checks += pbi_checks
        problems += pbi_problems
        skipped += pbi_skipped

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
    return SignPlan(project, signer, who.identity, "sign", checks, problems, skipped,
                    rubric_version(rubric), rubric_hash(rubric), notes,
                    who.signer.role if who.signer is not None else None, who, head, confirm_best_guess)


# ---------------------------------------------------------------- writing

def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def commit(plan: SignPlan) -> list[dict]:
    """Write one ledger entry per item in the plan. Refuses unless every check passed."""
    if not plan.ok or plan.acting is None or not plan.acting.ok or plan.acting.signer.id != plan.signer:
        raise ledger.LedgerError("Not signed: the plan has problems or checks that weren't run "
                                 "(not checked blocks signing like a failure). Fix them and plan again.")
    who = plan.acting.entry_fields()                     # signer, signer_role and the source's fields
    store = ledger_store(plan.project)
    if plan.ledger_head is None or store.head() != plan.ledger_head:
        raise ledger.LedgerConflict("Not signed: the ledger changed since this sign-off was planned (another "
                                    "entry was written). Plan again. Nothing was written.")
    problems = _ledger_problems(store)
    if problems:
        raise ledger.LedgerError("The ledger has problems, so nothing was written: " + "; ".join(problems))
    # A Power BI draft or item edited since the plan was shown is not what the person read.
    pbi_planned = {c.item.id: c.item.fingerprint for c in plan.checks if c.pbi is not None}
    if pbi_planned:
        again, _, _ = _pbi_checks(plan.project, list(pbi_planned), plan.signer, "", plan.confirmed_best_guess)
        if {c.item.id: c.item.fingerprint for c in again if c.ok} != pbi_planned:
            raise ledger.LedgerConflict("Not signed: a draft, its evidence or its item changed since it was shown. Review it "
                                        "again. Nothing was written.")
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
            "section": ledger.METADATA,
            "method": plan.method,
            "fingerprint": check.item.fingerprint,
            **who,
            "signed_on": check.signed_on,
            "signed_at": signed_at,
            "rubric_version": plan.rubric_version,
            "rubric_hash": plan.rubric_hash,
            "tests_passed": check.tests_passed,
            "tests_warned": check.tests_warned,
        }
        if check.pbi is not None and check.item.definition["basis"] == "best_guess":
            entry["note"] = pbi_items.BEST_GUESS_NOTE
        new.append(entry)
    return ledger.append(store, new, plan.ledger_head)


def sign_reviewed(project: Project | None, refs: list[str], expected: dict[str, str], *, confirmed: bool,
                  identity: Identity | None = None, today: dt.date | None = None,
                  source: IdentitySource | None = None) -> list[dict]:
    """Sign exactly what the person was shown: the review app's Sign button.

    expected maps each item ID the screen displayed to the fingerprint it displayed (review_item's
    `displayed`). The signer is whoever the identity source says is at the keyboard; there is no picker.
    Plans again, and refuses unless the person confirmed, every planned item was displayed, no
    fingerprint changed since, and every sign-off check passes. Only then commits.
    """
    project = project or Project()
    if not confirmed:
        raise ledger.LedgerError("Not signed: confirm that you have reviewed the definition, its evidence and its tests")
    who = acting(project, identity=identity, source=source)
    if who.signer is None:
        raise ledger.LedgerError("Not signed: this machine's identity is not a listed signer ("
                                 + "; ".join(who.problems) + ")")
    plan = plan_sign(project, refs, who.signer.id, identity=who.identity, today=today, source=source)
    changed = [c.item.id for c in plan.checks
               if c.item.id not in expected or expected[c.item.id] != c.item.fingerprint]
    if changed:
        raise ledger.LedgerError("Not signed: changed while you were reviewing; reload. (" + ", ".join(changed) + ")")
    if not plan.ok:
        problems = plan.problems + [f"{c.item.id}: {p}" for c in plan.checks for p in c.problems]
        problems += [f"{c.item.id}: not checked: {n}" for c in plan.checks for n in c.not_checked]
        raise ledger.LedgerError("Not signed: " + "; ".join(problems))
    return commit(plan)


def revoke(project: Project | None, ref: str, signer: str, reason: str, *,
           identity: Identity | None = None, role: str | None = None,
           source: IdentitySource | None = None) -> dict:
    """Withdraw a signature without editing the item. Only the owner (or, for reviews, a listed signer)."""
    project = project or Project()
    store = ledger_store(project)
    head = store.head()                       # the ledger the status below is read from
    if pbi_items.is_pbi(ref):                 # works for an item that is gone from the model too
        item_id, latest = ref, pbi_items.latest_entries(project).get(ref)
        run = pbi_items.load(project).run_for(ref)
        owner = run.owner if run is not None else None
        kind, signed_fingerprint = (latest["kind"], latest["fingerprint"]) if latest else ("", "")
        has_signature = latest is not None and latest.get("action") == "sign"
    else:
        items = load_items(project)
        item_id = resolve(items, ref)
        item = items[item_id]
        owner, kind, signed_fingerprint = item.owner, item.kind, item.fingerprint
        status = item_statuses(project, items)[item_id]
        has_signature = status.entry is not None and status.status != ledger.REVOKED
    who = acting(project, signer, role, identity=identity, source=source)
    problems = list(who.problems)
    if owner and owner != signer:
        problems.append(f"the owner is {owner}; only the owner can revoke it")
    if not reason.strip():
        problems.append("a reason is required")
    if not has_signature:
        problems.append("it has no signature to revoke")
    if problems:
        raise ledger.LedgerError("Not revoked: " + "; ".join(problems))
    rubric = load_rubric(project)
    entry = {
        "item": item_id, "kind": kind, "action": "revoke", "schema": ledger.SCHEMA, "section": ledger.METADATA, "method": "revoke",
        "fingerprint": signed_fingerprint, **who.entry_fields(),
        "signed_on": dt.date.today().isoformat(), "signed_at": _now(),
        "rubric_version": rubric_version(rubric), "rubric_hash": rubric_hash(rubric),
        "reason": reason.strip(),
    }
    return ledger.append(store, [entry], head)[0]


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
    store = ledger_store(project)
    return VerifyResult(ledger.verify_chain(store), item_statuses(project),
                        len(store.read_lines()), snapshots.verify_snapshots(project),
                        ledger.verify_entries(store))
