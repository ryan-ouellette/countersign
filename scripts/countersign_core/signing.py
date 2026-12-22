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
the dbt rubric rules and tests: see pbi_items.to_sign. A best guess needs confirm_best_guess. With from_model (C7) the person
signs the description the model already holds instead of a draft.

A Power BI measure's metric link, or the choice that it is a supporting measure (pbilink:...; pbi_links.py, C8c), is planned
with plan_link and goes through the same commit, batch and revoke. So is a catalog entry (catalogentry:...;
catalog_entries.py, C8d), with plan_catalog: which values a catalog metric's fields should hold; or, a shell (catalogshell:...;
catalog_shells.py), a new metric to make from a measure.

Many items at once (R-093): plan_batch and commit_batch, further down, with the same item checks.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from . import catalog_entries, catalog_entry, catalog_shells, ledger, metric_link, pbi_items, pbi_links, rules, snapshots
from .ledger_store import LedgerStore, ledger_store
from .dbt_state import DbtAccess, dbt_access, tests_result
from .identity import Acting, GitIdentity, Identity, IdentitySource, Signer, acting, signer_for  # noqa: F401
from .items import Item, load_items, resolve
from .project import Project
from .rubric import load_rubric, rubric_hash, rubric_version, rubric_results
from .rules import Access, Result
from .settings import load_setting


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
    link: pbi_links.ToSign | None = None  # a metric link: what the person reads before confirming
    catalog: catalog_entries.ToSign | None = None  # a catalog entry: what the person reads before confirming
    exception: bool = False              # in a batch: the person added it back by name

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
    from_model: bool = False             # Power BI items: the text signed is the model's own, not a draft
    wish: pbi_links.Wish | None = None   # plan_link: what the person asked to link
    now: dt.datetime | None = None       # plan_catalog, tests only: the time a catalog read's age is told by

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
                confirm_best_guess: bool, from_model: bool = False) -> tuple[list[ItemCheck], list[str], list[str]]:
    """(checks, problems, skipped) for Power BI items."""
    checks, problems, skipped = [], [], []
    models = pbi_items.load(project)
    for key in dict.fromkeys(keys):
        ready = pbi_items.to_sign(project, models, key, confirm_best_guess=confirm_best_guess, from_model=from_model)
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


def _link_check(ready: pbi_links.ToSign, signer: str, signed_on: str) -> ItemCheck:
    check = ItemCheck(ready.item, ready.status, signed_on, list(ready.problems), link=ready, not_checked=list(ready.not_checked))
    if ready.item.owner and ready.item.owner != signer:
        check.problems.append(f"the owner is {ready.item.owner}; only the owner can sign it")
    return check


def plan_link(project: Project | None, wish: pbi_links.Wish, signer: str, *, identity: Identity | None = None,
              today: dt.date | None = None, role: str | None = None, source: IdentitySource | None = None) -> SignPlan:
    """One measure's metric, or the choice that it is a supporting measure (C8c). Checks everything, writes nothing.
    identity and source: tests only."""
    project = project or Project()
    head = ledger_store(project).head()
    who, problems, ctx = _context(project, signer, identity, role, {}, source)
    ready = pbi_links.to_sign(project, pbi_items.load(project), pbi_links.load_catalog(project), wish)
    checks, skipped = [], []
    if ready.already:
        skipped.append(f"{ready.key}: already signed")
        problems.append("nothing to sign")
    elif ready.item is None:
        problems += [f"{ready.key}: {p}" for p in ready.problems] + [f"{ready.key}: not checked: {n}" for n in ready.not_checked]
    else:
        checks.append(_link_check(ready, signer, (today or dt.date.today()).isoformat()))
    return SignPlan(project, signer, who.identity, "sign", checks, problems, skipped, rubric_version(ctx.rubric),
                    rubric_hash(ctx.rubric), [], who.signer.role if who.signer is not None else None, who, head, wish=wish)


def _is_shell_ref(ref: str) -> bool:
    """A shell is named by its measure: the metric has no ID yet."""
    return catalog_entry.is_shell(ref) or pbi_items.is_pbi(ref)


def _to_sign_catalog(state: catalog_entries.State, ref: str, signer: str, known: list) -> catalog_entries.ToSign:
    return catalog_shells.to_sign(state, ref) if _is_shell_ref(ref) else catalog_entries.to_sign(state, ref, signer, known)


def _best_guesses(item: Item) -> list[str]:
    return [a for a, f in item.definition["fields"].items() if f["from"] == catalog_entry.BEST_GUESS]


def _entry_check(ready: catalog_entries.ToSign, signer: str, signed_on: str) -> ItemCheck:
    check = ItemCheck(ready.item, ready.status, signed_on, list(ready.problems), catalog=ready, not_checked=list(ready.not_checked))
    if ready.owners and signer not in ready.owners:
        check.problems.append(f"the owner of its Power BI model is {' or '.join(ready.owners)}; only the owner can sign it")
    return check


def plan_catalog(project: Project | None, refs: list[str], signer: str, *, identity: Identity | None = None,
                 today: dt.date | None = None, role: str | None = None, source: IdentitySource | None = None,
                 now: dt.datetime | None = None, confirm_best_guess: bool = False) -> SignPlan:
    """Prepared catalog entries (C8d), each named by its metric's ID, and shells, each named by its measure. Checks everything, writes
    nothing, calls no catalog. confirm_best_guess: the person says they reviewed the AI drafts that cite nothing. identity, source and
    now: tests only."""
    project = project or Project()
    head = ledger_store(project).head()
    who, problems, ctx = _context(project, signer, identity, role, {}, source)
    state = catalog_entries.load(project, now)
    known = catalog_entries.statuses(state)
    checks, skipped = {}, []
    for ref in dict.fromkeys(refs):
        ready = _to_sign_catalog(state, ref, signer, known)
        if ready.already:
            skipped.append(f"{ready.key} ({ready.label}): already signed")
        elif ready.item is None:
            problems += [f"{ready.key}: {p}" for p in ready.problems] + [f"{ready.key}: not checked: {n}" for n in ready.not_checked]
        else:
            check = checks[ready.key] = _entry_check(ready, signer, (today or dt.date.today()).isoformat())
            guesses = _best_guesses(ready.item)
            if guesses and not confirm_best_guess:
                check.problems.append(f"{', '.join(guesses)}: a best guess: no evidence cited. Read it, then sign with "
                                      "--confirm-best-guess")
    if not checks and not problems:
        problems.append("nothing to sign")
    return SignPlan(project, signer, who.identity, "sign", list(checks.values()), problems, skipped, rubric_version(ctx.rubric),
                    rubric_hash(ctx.rubric), [], who.signer.role if who.signer is not None else None, who, head, now=now)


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
              source: IdentitySource | None = None, confirm_best_guess: bool = False,
              from_model: bool = False) -> SignPlan:
    """role: optional; when given it must match the signer's role. identity and source: tests only.
    confirm_best_guess: the person says they reviewed the Power BI best guesses among the items.
    from_model: sign the descriptions the Power BI model holds, never a draft."""
    project = project or Project()
    head = ledger_store(project).head()       # the ledger this plan is based on; commit refuses if it moved
    pbi_keys = [r for r in refs if pbi_items.is_pbi(r)]
    refs = [r for r in refs if not pbi_items.is_pbi(r)]
    items = load_items(project) if refs else {}
    statuses = item_statuses(project, items)
    who, problems, ctx = _context(project, signer, identity, role, items, source)
    rubric = ctx.rubric
    signed_on = (today or dt.date.today()).isoformat()
    if from_model and refs:
        problems.append(f"only Power BI items can be signed from the model, not {', '.join(refs)}")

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
        pbi_checks, pbi_problems, pbi_skipped = _pbi_checks(project, pbi_keys, signer, signed_on, confirm_best_guess,
                                                           from_model)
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
                    who.signer.role if who.signer is not None else None, who, head, confirm_best_guess, from_model)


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
        again, _, _ = _pbi_checks(plan.project, list(pbi_planned), plan.signer, "", plan.confirmed_best_guess,
                                  plan.from_model)
        if {c.item.id: c.item.fingerprint for c in again if c.ok} != pbi_planned:
            raise ledger.LedgerConflict("Not signed: a draft, its evidence, its item or its description changed since it was shown. "
                                        "Review it again. Nothing was written.")
    for check in plan.checks:
        if check.link is not None:
            now = pbi_links.to_sign(plan.project, pbi_items.load(plan.project), pbi_links.load_catalog(plan.project), plan.wish)
            if now != check.link:
                raise ledger.LedgerConflict("Not signed: the measure, the model or the catalog's metric changed since it was "
                                            "shown. Look at it again. Nothing was written.")
    entries = [c for c in plan.checks if c.catalog is not None]
    if entries:
        state = catalog_entries.load(plan.project, plan.now)
        known = catalog_entries.statuses(state)
        if any(_to_sign_catalog(state, c.item.id, plan.signer, known) != c.catalog for c in entries):
            raise ledger.LedgerConflict("Not signed: an entry's file, its source, the model or the catalog's metric changed since it "
                                        "was shown. Look at it again. Nothing was written.")
    # Snapshots first, ledger second, so an entry never points at a missing snapshot.
    for check in plan.checks:
        snapshots.write_snapshot(plan.project, check.item)
    signed_at = _now()
    return ledger.append(store, [_sign_entry(plan, check, who, signed_at) for check in plan.checks], plan.ledger_head)


def _sign_entry(plan: SignPlan, check: ItemCheck, who: dict, signed_at: str) -> dict:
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
    if check.pbi is not None and check.item.definition["basis"] in pbi_items.NOTES:
        entry["note"] = pbi_items.NOTES[check.item.definition["basis"]]
    if check.catalog is not None and _best_guesses(check.item):
        entry["note"] = pbi_items.NOTES["best_guess"]
    return entry


# ---------------------------------------------------------------- many items at once (R-093)
#
#     plan_batch(...)      picks the set with filters, checks every item, writes nothing
#     commit_batch(plan)   checks every item again, drops what changed, and writes the rest in one append
#
# A batch never signs what single sign-off would refuse: both use the same item checks. Items that pass but need a closer
# look (a best guess, a warning, a conflict) are left out, and added back one at a time by name.

BULK_STATUSES = {"unsigned": ledger.UNSIGNED, "edited": ledger.EDITED, "older-rubric": ledger.OLDER_RUBRIC,
                 "changed-in-model": pbi_items.CHANGED_IN_MODEL, "revoked": ledger.REVOKED}
BULK_DEFAULT = ("unsigned", "edited", "older-rubric", "changed-in-model")   # a revoked item was withdrawn on purpose: ask for it
BULK_DBT_KINDS = ("model", "dimension", "entity", "metric")    # never a filing review: each is its own decision
LINK = "link"                              # metric links (C8c): only when asked for, never along with descriptions
CATALOG_ENTRY = "catalog-entry"            # catalog entries (C8d): the same
CATALOG_SHELL = "catalog-shell"            # new catalog metrics from measures (C8d): the same
APART = (LINK, CATALOG_ENTRY, CATALOG_SHELL)
BULK_KINDS = (*pbi_items.KINDS, *APART, *BULK_DBT_KINDS)


@dataclass
class BatchFilters:
    model: str | None = None
    kind: str | None = None
    statuses: tuple[str, ...] = BULK_DEFAULT
    from_model: bool = False             # sign the descriptions the Power BI models hold, not drafts

    def takes(self, name: str | None) -> bool:
        """Whether --model means this model. Capitals don't matter."""
        return self.model is None or same_name(self.model, name)


def same_name(wanted: str, name: str | None) -> bool:
    return name is not None and wanted.casefold() == name.casefold()


@dataclass
class LeftOut:
    item: str                            # safe to show
    reason: str
    can_add: bool = False                # it passes, but a person has to add it back by name


@dataclass
class _Picked:
    """What the filters give right now."""
    who: Acting
    ctx: SignContext
    head: str
    blocking: list[str]                  # problems that stop the whole batch, also at the write
    checks: dict[str, ItemCheck] = field(default_factory=dict)          # every item that could be signed
    attention: dict[str, list[str]] = field(default_factory=dict)       # why some of those are left out
    left_out: list[LeftOut] = field(default_factory=list)
    already: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    known: set[str] = field(default_factory=set)                        # the names --model could mean
    not_owned: dict[tuple[str, str | None], int] = field(default_factory=dict)
    other_status: dict[str, int] = field(default_factory=dict)
    shown_as: dict[str, str] = field(default_factory=dict)              # a link's item ID -> its measure, for a person to read


@dataclass
class BatchPlan:
    plan: SignPlan                       # checks: exactly the items that would be signed
    filters: BatchFilters
    left_out: list[LeftOut]
    already: list[str]
    attention: dict[str, list[str]]
    identity: Identity | None = None     # tests only, like source: who plan_batch was told is signing
    source: IdentitySource | None = None

    @property
    def ok(self) -> bool:
        return self.plan.ok


@dataclass
class BatchResult:
    written: list[dict]
    dropped: list[LeftOut]
    batch_id: str | None


def _bulk_problems(project: Project, who: Acting) -> tuple[list[str], int]:
    """(why this person can't sign in bulk, the largest batch)."""
    bulk = load_setting(project, "signing.bulk")
    if not bulk["enabled"]:
        return ["bulk sign-off is off (signing.bulk.enabled in organization.yml)"], bulk["max_items"]
    if who.signer is not None and who.signer.role not in bulk["roles"]:
        return [f"the role {who.signer.role} may not sign in bulk (signing.bulk.roles in organization.yml)"], bulk["max_items"]
    return [], bulk["max_items"]


def _pick(project: Project, signer: str, filters: BatchFilters, signed_on: str, identity: Identity | None,
          role: str | None, source: IdentitySource | None) -> _Picked:
    """Every item the filters pick, checked as single sign-off checks it."""
    head = ledger_store(project).head()
    items = {} if filters.from_model or filters.kind in (*pbi_items.KINDS, *APART) else load_items(project)
    who, problems, ctx = _context(project, signer, identity, role, items, source)
    picked = _Picked(who, ctx, head, problems + _bulk_problems(project, who)[0])
    picked.known = {i.name for i in items.values() if i.kind == "model"}
    wanted = {BULK_STATUSES[s] for s in filters.statuses}
    _pick_dbt(picked, items, signer, filters, signed_on, wanted)
    if filters.kind is None or filters.kind in pbi_items.KINDS:
        _pick_pbi(picked, signer, filters, signed_on, wanted)
    if filters.kind == LINK:
        _pick_links(picked, signer, filters, signed_on, wanted)
    if filters.kind == CATALOG_ENTRY:
        _pick_entries(picked, signer, filters, signed_on, wanted)
    if filters.kind == CATALOG_SHELL:
        _pick_shells(picked, signer, filters, signed_on, wanted)
    for (model, owner), count in picked.not_owned.items():
        why = f"the owner is {owner}" if owner else "the model has no owner, so each item is signed on its own"
        picked.left_out.append(LeftOut(f"{count} item(s) of {model}", why))
    option = {status: name for name, status in BULK_STATUSES.items()}
    picked.notes += [f"{count} item(s) {status}: not picked (--status {option[status]} picks them)"
                     for status, count in picked.other_status.items()]
    return picked


def _pick_dbt(picked: _Picked, items: dict[str, Item], signer: str, filters: BatchFilters, signed_on: str,
              wanted: set[str]) -> None:
    statuses = item_statuses(picked.ctx.project, items)
    chosen: dict[str, str | None] = {}                            # item -> the model that brought it along
    for item_id, item in items.items():
        if item.kind not in BULK_DBT_KINDS or filters.kind not in (None, item.kind) \
                or not filters.takes(item.model):
            continue
        status = statuses[item_id].status
        if status == ledger.SIGNED:
            picked.already.append(item_id)
        elif item.owner != signer:
            key = (item.model or item_id, item.owner)
            picked.not_owned[key] = picked.not_owned.get(key, 0) + 1
        elif status not in wanted:
            picked.other_status[status] = picked.other_status.get(status, 0) + 1
        else:
            chosen[item_id] = None
    for item_id in [i for i in chosen if items[i].kind == "model"]:
        for child in items[item_id].children:
            if statuses[child].status != ledger.SIGNED:
                chosen.setdefault(child, item_id)
    checks = {}
    for item_id, parent in chosen.items():
        check = checks[item_id] = ItemCheck(items[item_id], statuses[item_id].status, signed_on, added_with=parent)
        _check_item(check, signer, picked.ctx)
        if check.status_before == ledger.REVOKED and ledger.REVOKED not in wanted:
            check.problems.append("it was revoked: --status revoked picks it")
    for item_id, check in checks.items():                         # a model never goes in without its parts
        check.problems += [f"its part {c} can't be signed" for c in items[item_id].children if c in checks and not checks[c].ok]
    for item_id, check in checks.items():                         # and parts that only came along never go in without it
        if check.added_with and check.ok and not checks[check.added_with].ok:
            check.problems.append(f"it came along with {check.added_with}, which is left out")
    for item_id, check in checks.items():
        if not check.ok:
            picked.left_out.append(LeftOut(item_id, _why(check.problems, check.not_checked)))
            continue
        picked.checks[item_id] = check
        picked.notes += [f"{r} is {statuses[r].status}: sign it on its own; {item_id} counts as signed only once every review is"
                         for r in items[item_id].reviews if not statuses[r].counts_as_signed]


def _pick_pbi(picked: _Picked, signer: str, filters: BatchFilters, signed_on: str, wanted: set[str]) -> None:
    project = picked.ctx.project
    models = pbi_items.load(project)
    picked.known |= {run.key for run in models.runs}
    if models.problem and (filters.model is None or filters.kind):
        picked.left_out.append(LeftOut("every Power BI item", f"not checked: {models.problem}"))
    statuses = pbi_items.statuses(project, models)
    newer = 0
    for run in models.runs:
        if not filters.takes(run.key):
            continue
        if run.context is None:
            picked.left_out.append(LeftOut(run.name, f"not checked: {run.refused}"))
            continue
        for key, (item_run, target) in models.items.items():
            status = statuses[key]
            if item_run is not run or filters.kind not in (None, target.kind) or not pbi_items.listed(models, status):
                continue
            signed = status.status in (ledger.SIGNED, pbi_items.NOT_IN_MODEL)
            if not signed and run.owner != signer:
                picked.not_owned[(run.name, run.owner)] = picked.not_owned.get((run.name, run.owner), 0) + 1
                continue
            if not signed and status.status != pbi_items.NOT_CHECKED and status.status not in wanted:
                picked.other_status[status.status] = picked.other_status.get(status.status, 0) + 1
                continue
            ready = pbi_items.to_sign(project, models, key, confirm_best_guess=True, status=status,
                                      from_model=filters.from_model)
            if signed or ready.already:
                picked.already.append(key)
                newer += signed and not ready.already and ready.item is not None
            elif ready.item is None or ready.problems or ready.not_checked:
                picked.left_out.append(LeftOut(ready.key, _why(ready.problems, ready.not_checked)))
            else:
                picked.checks[key] = ItemCheck(ready.item, status.status, signed_on, pbi=ready)
                if ready.attention:
                    picked.attention[key] = ready.attention
    if newer:
        picked.notes.append(f"{newer} signed item(s) have " + ("another description in the model" if filters.from_model else
                                                               "a newer draft") + ": sign those on their own")


def _pick_links(picked: _Picked, signer: str, filters: BatchFilters, signed_on: str, wanted: set[str]) -> None:
    """Every measure with one clear proposal (pbi_links.propose). A measure that has a signed link is never given another here."""
    project = picked.ctx.project
    models, catalog = pbi_items.load(project), pbi_links.load_catalog(project)
    picked.known |= {run.key for run in models.runs}
    if models.problem:
        picked.left_out.append(LeftOut("every metric link", f"not checked: {models.problem}"))
        return
    picked.left_out += [LeftOut(run.name, f"not checked: {run.refused}") for run in models.runs
                        if run.context is None and filters.takes(run.key)]
    found = pbi_links.statuses(project, models, catalog)
    for run, measure, status, wish, why in pbi_links.offers(models, catalog, found):
        if not filters.takes(run.key):
            continue
        entry = status.entry if status is not None else None
        if entry is not None and entry.get("action") == "sign":
            picked.already.append(status.item)
            if status.status not in (ledger.SIGNED, pbi_items.NOT_IN_MODEL):
                picked.notes.append(f"{measure} is signed as {status.target or 'a link that can no longer be read'}, but "
                                    f"{status.reason or status.status}: look at it on its own")
            continue
        if run.owner != signer:
            picked.not_owned[(run.name, run.owner)] = picked.not_owned.get((run.name, run.owner), 0) + 1
            continue
        state = ledger.REVOKED if entry is not None else ledger.UNSIGNED
        if state not in wanted:
            picked.other_status[state] = picked.other_status.get(state, 0) + 1
            continue
        if wish is None:
            picked.left_out.append(LeftOut(measure, why))
            continue
        ready = pbi_links.to_sign(project, models, catalog, wish, found)
        if ready.item is None or ready.problems or ready.not_checked:
            picked.left_out.append(LeftOut(measure, _why(ready.problems, ready.not_checked)))
            continue
        picked.checks[ready.key] = _link_check(ready, signer, signed_on)
        picked.shown_as[ready.key] = measure
        if ready.attention:
            picked.attention[ready.key] = list(ready.attention)
    same: dict[tuple[str, str], list[str]] = {}                   # two measures whose names are the same words
    for key, check in picked.checks.items():
        if check.link is not None and check.item.definition.get("metric"):
            same.setdefault((check.item.model, check.item.definition["metric"]), []).append(key)
    for keys in same.values():
        for key in keys if len(keys) > 1 else []:
            picked.attention.setdefault(key, []).append(f"{len(keys)} measures in this set would link the same metric")


def _pick_entries(picked: _Picked, signer: str, filters: BatchFilters, signed_on: str, wanted: set[str]) -> None:
    """Every prepared catalog entry (review_catalog.py prepare). An entry signed before and prepared again with other values is
    picked too: signing it replaces the signed one."""
    state = catalog_entries.load(picked.ctx.project)
    picked.known |= {run.key for run in state.models.runs}
    if state.catalog.problem:
        picked.left_out.append(LeftOut("every catalog entry", f"not checked: the catalog: {state.catalog.problem}"))
        return
    known = catalog_entries.statuses(state)
    revoked = {s.item for s in known if s.status == ledger.REVOKED}
    for uid in catalog_entries.prepared(state):
        runs = state.runs(uid)
        if filters.model is not None and not any(filters.takes(r.key) for r in runs):
            continue
        _pick_prepared(picked, catalog_entries.to_sign(state, uid, signer, known), revoked, runs[0].name if runs else "", signer, signed_on,
                       wanted)


def _pick_shells(picked: _Picked, signer: str, filters: BatchFilters, signed_on: str, wanted: set[str]) -> None:
    """Every prepared shell (review_catalog.py shell) whose metric wasn't made yet."""
    state = catalog_entries.load(picked.ctx.project)
    picked.known |= {run.key for run in state.models.runs}
    if state.catalog.problem:
        picked.left_out.append(LeftOut("every new metric", f"not checked: the catalog: {state.catalog.problem}"))
        return
    known = {s.item: s.status for s in catalog_shells.statuses(state)}
    names: dict[str, list[str]] = {}
    for shell in catalog_shells.prepared(state):
        model = catalog_entry.parse_shell(shell)[0]
        if not filters.takes(model) or known.get(shell) == catalog_shells.CREATED:
            continue
        ready = catalog_shells.to_sign(state, shell)
        _pick_prepared(picked, ready, {s for s, status in known.items() if status == ledger.REVOKED}, model, signer, signed_on, wanted)
        if shell in picked.checks:
            names.setdefault(ready.item.definition["fields"]["name"]["value"], []).append(shell)
    for same in names.values():
        for shell in same if len(same) > 1 else []:
            picked.attention.setdefault(shell, []).append(f"{len(same)} new metrics in this set have the same name")


def _pick_prepared(picked: _Picked, ready: catalog_entries.ToSign, revoked: set[str], model: str, signer: str, signed_on: str,
                   wanted: set[str]) -> None:
    """One prepared entry or shell, by the rules every item in a batch follows."""
    if ready.already:
        picked.already.append(ready.key)
        return
    if ready.owners and signer not in ready.owners:
        key = (model, " or ".join(ready.owners))
        picked.not_owned[key] = picked.not_owned.get(key, 0) + 1
        return
    status = ledger.REVOKED if ready.key in revoked else ledger.UNSIGNED
    if status not in wanted:
        picked.other_status[status] = picked.other_status.get(status, 0) + 1
        return
    if ready.item is None or ready.problems or ready.not_checked:
        picked.left_out.append(LeftOut(ready.label or ready.key, _why(ready.problems, ready.not_checked)))
        return
    picked.checks[ready.key] = _entry_check(ready, signer, signed_on)
    picked.shown_as[ready.key] = ready.label
    guesses = _best_guesses(ready.item)
    if ready.attention or guesses:
        picked.attention[ready.key] = [*ready.attention, *([f"a best guess: {', '.join(guesses)}"] if guesses else [])]


def _why(problems: list[str], not_checked: list[str]) -> str:
    return "; ".join(problems + [f"not checked: {n}" for n in not_checked])


def plan_batch(project: Project | None, signer: str, filters: BatchFilters, include: list[str] | tuple[str, ...] = (), *,
               identity: Identity | None = None, today: dt.date | None = None, role: str | None = None,
               source: IdentitySource | None = None) -> BatchPlan:
    """The set the filters pick, every item checked. include: items that need a closer look, each added back by name.
    identity and source: tests only."""
    project = project or Project()
    signed_on = (today or dt.date.today()).isoformat()
    unknown = ([filters.kind] if filters.kind not in (None, *BULK_KINDS) else []) \
        + [s for s in filters.statuses if s not in BULK_STATUSES]
    if unknown:
        raise ledger.LedgerError(f"Not signed: unknown filter value {', '.join(map(repr, unknown))}")
    if filters.from_model and filters.kind in (*BULK_DBT_KINDS, *APART):
        raise ledger.LedgerError(f"Not signed: only Power BI items can be signed from the model, not a {filters.kind}")
    if filters.model is None and filters.kind is None:
        raise ledger.LedgerError("Not signed: pick the set with --model or --kind")
    picked = _pick(project, signer, filters, signed_on, identity, role, source)
    problems = list(picked.blocking)
    if filters.model is not None and not any(filters.takes(name) for name in picked.known):
        problems.append(f"no model is called {filters.model} (known: {', '.join(sorted(picked.known)) or 'none'})")
    reasons = {o.item: o.reason for o in picked.left_out}
    by_measure = {measure: item_id for item_id, measure in picked.shown_as.items()}
    by_measure |= {name: key for key, c in picked.checks.items() if c.item.kind == catalog_entry.KIND
                   for name in (c.item.definition["metric"], c.catalog.label.split(" ")[0])}
    by_measure |= {c.item.definition["fields"]["name"]["value"]: key for key, c in picked.checks.items()
                   if c.item.kind == catalog_entry.SHELL_KIND}
    for name in dict.fromkeys(by_measure.get(n, n) for n in include):
        if name in picked.attention:
            picked.checks[name].exception = True
        elif name in picked.checks:
            problems.append(f"{name}: it is in the batch already, so it needs no --include")
        else:
            problems.append(f"{name}: it can't be added back: {reasons.get(name, 'it is not in the set the filters pick')}")
    checks = [c for key, c in picked.checks.items() if key not in picked.attention or c.exception]
    left_out = [LeftOut(picked.shown_as.get(key, key), "; ".join(why), True) for key, why in picked.attention.items()
                if not picked.checks[key].exception] + picked.left_out
    largest = _bulk_problems(project, picked.who)[1]
    if len(checks) > largest:
        problems.append(f"{len(checks)} items is more than the largest batch, {largest} (signing.bulk.max_items). Narrow the "
                        "filters: a batch is never cut short")
    if not checks and not problems:
        problems.append("nothing to sign")
    rubric, who = picked.ctx.rubric, picked.who
    plan = SignPlan(project, signer, who.identity, "sign", checks, problems, [], rubric_version(rubric), rubric_hash(rubric),
                    picked.notes, who.signer.role if who.signer is not None else None, who, picked.head)
    return BatchPlan(plan, filters, left_out, picked.already, picked.attention, identity, source)


def commit_batch(batch: BatchPlan, *, reviewed: bool, count: int) -> BatchResult:
    """Sign a batch the person was shown: they said they reviewed it and typed how many items it has. Everything is checked
    again. An item that changed, or was signed meanwhile, is dropped and reported; anything wrong with the whole batch
    refuses all of it. The rest is one append: all entries or none."""
    plan = batch.plan
    if not batch.ok or plan.acting is None or not plan.acting.ok or plan.acting.signer.id != plan.signer:
        raise ledger.LedgerError("Not signed: the batch has problems. Fix them and plan again.")
    if reviewed is not True:
        raise ledger.LedgerError("Not signed: confirm that you have reviewed every item")
    if isinstance(count, bool) or count != len(plan.checks):
        raise ledger.LedgerError(f"Not signed: the batch has {len(plan.checks)} items, and {count} was typed")
    now = _pick(plan.project, plan.signer, batch.filters, plan.checks[0].signed_on, batch.identity, None, batch.source)
    blocking = list(now.blocking)
    if rubric_hash(now.ctx.rubric) != plan.rubric_hash:
        blocking.append("the rubric changed since the summary was shown")
    if len(plan.checks) > _bulk_problems(plan.project, now.who)[1]:
        blocking.append("the batch is larger than signing.bulk.max_items now allows")
    if blocking:
        raise ledger.LedgerError("Not signed, nothing was written: " + "; ".join(blocking))
    dropped, meanwhile = _changed_since(batch, now)
    signing = [(now.checks[c.item.id], c.exception) for c in plan.checks if c.item.id not in dropped]
    result = BatchResult([], [LeftOut(key, why) for key, why in dropped.items()], None)
    if not signing:
        return result
    # Snapshots first, ledger second, so an entry never points at a missing snapshot.
    for check, _ in signing:
        snapshots.write_snapshot(plan.project, check.item)
    signed_at, who = _now(), now.who.entry_fields()
    new = [_sign_entry(plan, check, who, signed_at) for check, _ in signing]
    result.batch_id = ledger.batch_id(now.head, new)
    for entry, (_, exception) in zip(new, signing):
        entry.update(batch_id=result.batch_id, batch_size=len(new))
        if exception:
            entry["batch_exception"] = True
    result.written = ledger.append(ledger_store(plan.project), new, now.head)
    return result


def _changed_since(batch: BatchPlan, now: _Picked) -> tuple[dict[str, str], set[str]]:
    """(item -> why it can't be signed as shown, the ones among them that were signed meanwhile)."""
    checks = batch.plan.checks
    reasons = {o.item: o.reason for o in now.left_out}
    dropped: dict[str, str] = {}
    meanwhile = set()
    for check in checks:
        key, again = check.item.id, now.checks.get(check.item.id)
        if key in now.already:
            dropped[key] = "already signed since the summary was shown"
            meanwhile.add(key)
        elif again is None:
            dropped[key] = reasons.get(key, "it is no longer in the set the filters pick")
        elif again.item.fingerprint != check.item.fingerprint:
            dropped[key] = "it changed since the summary was shown"
        elif now.attention.get(key, []) != batch.attention.get(key, []) \
                or (check.pbi is not None and again.pbi.saved != check.pbi.saved):
            dropped[key] = "its draft or what needs a closer look changed since the summary was shown"
        elif check.link is not None and again.link != check.link:
            dropped[key] = "the measure or the catalog's metric changed since the summary was shown"
        elif check.catalog is not None and again.catalog != check.catalog:
            dropped[key] = "its file, its source or the catalog's metric changed since the summary was shown"
    for check in checks:                                          # a model never goes in without its parts
        lost = [c for c in check.item.children if c in dropped and c not in meanwhile]
        if lost and check.item.id not in dropped:
            dropped[check.item.id] = f"its part {lost[0]} was dropped"
    for check in checks:                                          # and parts that only came along never go in without it
        if check.added_with in dropped and check.added_with not in meanwhile and check.item.id not in dropped:
            dropped[check.item.id] = f"it came along with {check.added_with}, which was dropped"
    return dropped, meanwhile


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
    if pbi_items.is_pbi(ref) or metric_link.is_link(ref):     # works for an item that is gone from the model too
        source_of = pbi_links if metric_link.is_link(ref) else pbi_items
        item_id, latest = ref, source_of.latest_entries(project).get(ref)
        run = next((r for r in pbi_items.load(project).runs if r.key == ref.split(":")[1]), None) if ref.count(":") >= 2 else None
        owner = run.owner if run is not None else None
        kind, signed_fingerprint = (latest["kind"], latest["fingerprint"]) if latest else ("", "")
        has_signature = latest is not None and latest.get("action") == "sign"
    elif catalog_entry.is_entry(ref):                         # needs no catalog read: whoever signed it may always withdraw it
        item_id, latest = ref, catalog_entries.latest_entries(project).get(ref)
        kind, signed_fingerprint = (latest["kind"], latest["fingerprint"]) if latest else ("", "")
        has_signature = latest is not None and latest.get("action") == "sign"
        state = catalog_entries.load(project)
        parsed = catalog_entry.parse_id(ref)
        owners = {r.owner for r in state.runs(parsed[1])} if parsed and parsed[0] == state.catalog.key else set()
        may = {*owners, latest["signer"]} - {None} if latest else set()
        owner = None if not may or signer in may else " or ".join(sorted(may))
    elif catalog_entry.is_shell(ref):                         # the same. A metric that was made stays in the catalog
        item_id, latest = ref, catalog_entries.latest(project, catalog_entry.is_shell).get(ref)
        kind, signed_fingerprint = (latest["kind"], latest["fingerprint"]) if latest else ("", "")
        has_signature = latest is not None and latest.get("action") == "sign"
        model = (catalog_entry.parse_shell(ref) or ("",))[0]
        may = {*(r.owner for r in pbi_items.load(project).runs if r.key == model), latest["signer"]} - {None} if latest else set()
        owner = None if not may or signer in may else " or ".join(sorted(may))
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
