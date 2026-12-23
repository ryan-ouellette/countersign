"""Sign governed items into the sign-off ledger (governance/signoffs.jsonl), and check the ledger.

A thin command line over scripts/countersign_core; the review app will call the same core.

Usage (from the project root):
    python scripts/sign.py status                      # every item and its sign-off status; for items not
                                                       # signed, whether they are ready, fail or are not checked
    python scripts/sign.py verify                      # check the chain and report edited items
    python scripts/sign.py verify --strict             # same, but exit 1 on a broken chain or edited item
    python scripts/sign.py verify --strict-ledger      # exit 1 on a broken chain, invalid entry or damaged
                                                       # snapshot; edited items only warn (CI and run_pipeline)
    python scripts/sign.py sign metric:total_independent_expenditures --signer <signer-id>
    python scripts/sign.py sign fct_independent_expenditures --signer <signer-id> --dry-run
    python scripts/sign.py status --kind pbi           # every Power BI item (Connectors C6)
    python scripts/sign.py sign "pbi:fec:column:Candidates:party" --signer <signer-id>   # a reviewed AI draft
        --confirm-best-guess                           # needed when a draft cites no evidence, even with --yes
        --from-model                                   # sign the description the model already holds, not a draft; with
                                                       # --batch too
    python scripts/sign.py sign --batch --model fec --kind column --signer <signer-id>   # many items at once (R-093):
        --status unsigned                              # unsigned, edited, older-rubric, changed-in-model (the default
                                                       # four) or revoked
        --include "<item>"                             # add back one item that needs a closer look; repeat for each
                                                       # shows every item, then asks for "reviewed" and the count
    python scripts/sign.py sign --link "pbi:fec:measure:Independent Expenditures:Candidates Targeted" --metric MET-0003
        --signer <signer-id>                           # which catalog metric a measure is (C8c); or --supporting instead of
                                                       # --metric. scan_catalog.py --metrics lists the metrics
    python scripts/sign.py sign --batch --kind link --model fec --signer <signer-id>     # every measure whose name is the
                                                       # name of a metric the catalog lists for the model
    python scripts/sign.py status --kind link          # every metric link and its status
    python scripts/sign.py sign --catalog MET-0003 --signer <signer-id>     # a prepared catalog entry (Connectors C8d;
                                                       # review_catalog.py prepare); many: --batch --kind catalog-entry
    python scripts/sign.py sign --catalog "pbi:<model>:measure:<table>:<measure>" --signer <signer-id>
                                                       # a prepared new metric (review_catalog.py shell), named by its measure;
                                                       # many: --batch --kind catalog-shell
    python scripts/sign.py status --kind catalog       # every catalog entry, and whether the catalog holds it
    python scripts/sign.py revoke metric:candidates_targeted --signer <signer-id> --reason "..."
    python scripts/sign.py backfill-snapshots --dry-run   # one-time: store the definitions of imported entries
    python scripts/sign.py check-append                # read only: every committed version of the ledger, and
                                                       # the working file, only added lines (run_pipeline, CI)
    python scripts/sign.py check-append --rev <sha>    # the same, for that commit's history (pull requests)

Run `dbt build` inside fec_semantic first: signing checks the tests from the last build. A check that
can't run (no manifest, no real build results, files changed since the build) is "not checked", and that
blocks signing just like a failure.
Who is signing comes from the identity source (scripts/countersign_core/identity.py: git and
governance/signers.yml today), never from typed text. The signer's role comes from governance/signers.yml
and is recorded in each new entry; which roles may sign is signing.allowed_roles in
governance/organization.yml. --role is optional on sign and revoke; when given, it must match that role.
"""

from __future__ import annotations

import argparse
import os
import sys

import yaml

from countersign_core import catalog_entries, catalog_shells, ledger, metric_link, pbi_items, pbi_links, rules, snapshots
from countersign_core.items import load_items
from countersign_core.ledger_store import append_only_problems, ledger_store
from countersign_core.project import Project
from countersign_core.review import diff, signed_definition
from countersign_core.settings import SettingsError
from countersign_core.signing import (BULK_DEFAULT, BULK_KINDS, BULK_STATUSES, LINK, BatchFilters, BatchPlan, SignPlan, commit,
                                      commit_batch, item_statuses, plan_batch, plan_catalog, plan_link, plan_sign, readiness, revoke, same_name, verify)

LABELS = {
    ledger.SIGNED: "SIGNED",
    ledger.OLDER_RUBRIC: "OLD RUBRIC",
    ledger.EDITED: "EDITED",
    ledger.REVOKED: "REVOKED",
    ledger.UNSIGNED: "unsigned",
}
PBI_LABELS = {**LABELS, ledger.SIGNED: "IN MODEL", pbi_items.NOT_IN_MODEL: "NOT IN MODEL YET",
              pbi_items.CHANGED_IN_MODEL: "CHANGED IN MODEL", pbi_items.NOT_CHECKED: "NOT CHECKED"}
LINK_LABELS = {ledger.SIGNED: "LINK SIGNED", pbi_links.NOT_IN_MODEL: "LINK NOT IN MODEL YET",
               pbi_links.CHANGED_IN_MODEL: "LINK CHANGED IN MODEL", ledger.REVOKED: "LINK REVOKED",
               ledger.UNSIGNED: "LINK NOT SIGNED", pbi_links.NOT_CHECKED: "LINK NOT CHECKED"}
CATALOG_LABELS = {catalog_entries.IN_CATALOG: "SIGNED, IN CATALOG", catalog_entries.NOT_IN_CATALOG: "SIGNED, NOT IN CATALOG YET",
                  catalog_entries.CHANGED_IN_CATALOG: "CHANGED IN CATALOG", ledger.REVOKED: "REVOKED",
                  catalog_entries.NOT_CHECKED: "NOT CHECKED", catalog_shells.NOT_CREATED: "SIGNED, NOT CREATED YET",
                  catalog_shells.CREATED: "CREATED IN CATALOG"}


def show_plan(plan: SignPlan, verb: str) -> None:
    print(f"{verb} as {plan.signer}, role {plan.signer_role or '(none)'} "
          f"({plan.identity_shown}), rubric version {plan.rubric_version}\n")
    for c in plan.checks:
        mark = "FAIL" if c.problems else ("NOT CHECKED" if c.not_checked else "ok  ")
        extra = f"  (with {c.added_with})" if c.added_with else ""
        warn = f", {len(c.tests_warned)} warned ({', '.join(c.tests_warned)})" if c.tests_warned else ""
        tests = "" if c.pbi is not None or c.link is not None or c.catalog is not None else f"; {len(c.tests_passed)} tests passed{warn}"
        print(f"  {mark} {c.item.id}  signed on {c.signed_on}{tests}{extra}")
        for p in c.problems:
            print(f"         - {p}")
        for n in c.not_checked:
            print(f"         - not checked: {n}")
        if c.link is not None:
            show_link(c.link, c.link.attention)
        if c.catalog is not None:
            show_link(c.catalog, c.catalog.attention)
        if c.pbi is not None:
            show_draft(c.pbi)
            for line in c.pbi.attention:
                if line.startswith("warning: "):
                    print(f"         {line}")
    for s in plan.skipped:
        print(f"  skip {s}")
    for n in plan.notes:
        print(f"  note {n}")
    for p in plan.problems:
        print(f"\n  Cannot sign: {p}")
    if plan.not_checked_count:
        print(f"\n  Cannot sign: {plan.not_checked_count} item(s) not checked. \"Not checked\" blocks signing just "
              f"like a failure. Do what each line above says (usually: run dbt build inside fec_semantic), "
              f"then sign again.")
    print()


def show_draft(ready) -> None:
    """A Power BI item's draft, or the model's own description, exactly as it would be signed, for the person to read before
    confirming."""
    definition = ready.item.definition
    before = ready.status.definition if ready.status.status in (
        *pbi_items.STANDING, pbi_items.CHANGED_IN_MODEL) else None
    if before is not None and before["description"] != definition["description"]:
        print(f"         replaces the signed text: {before['description']}")
    if ready.current_description and not ready.from_model:
        print(f"         in the model now: {' '.join(ready.current_description.split())}")
    shown = definition["description"].replace("\n", "\n" + " " * 22)
    print(f"         description: {shown}"
          + ("  (edited by a person)" if definition["edited_by_person"] else ""))
    if definition["basis"] == "best_guess":
        print("         BEST GUESS: no evidence cited")
    if ready.from_model:
        print("         SIGNED FROM THE MODEL: no draft, no evidence cited")
    for e in (ready.saved or {}).get("evidence") or []:
        print(f"         evidence {e['id']}: {e['excerpt']}")
    for note in ready.notes:
        print(f"         note: {note}")


def show_link(ready: pbi_links.ToSign | catalog_entries.ToSign, look_closer: list[str]) -> None:
    """A measure beside the metric it would be linked to, or a catalog entry's values beside what the catalog holds, for the
    person to compare before confirming."""
    for line in ready.shown:
        print(f"         {line}")
    for note in ready.notes:
        print(f"         note: {note}")
    for reason in look_closer:
        print(f"         look closer: {reason}")


def ask(prompt: str) -> str | None:
    """What the person typed, or None when there is no one at a terminal."""
    if not sys.stdin.isatty():
        print("Not signed: no one to confirm (stdin is not a terminal).")
        return None
    try:
        return input(prompt).strip()
    except EOFError:
        return None


def confirm(prompt: str) -> bool:
    return (ask(prompt) or "").lower() == "yes"


PLURALS = {"entity": "entities", "best guess": "best guesses", "catalog entry": "catalog entries"}


def _counted(count: int, word: str) -> str:
    return f"{count} {word if count == 1 else PLURALS.get(word, word + 's')}"


def show_batch(batch: BatchPlan) -> None:
    """Every item that would be signed, in full, then every item left out, then the summary counted from those lists."""
    plan = batch.plan
    for c in plan.checks:
        extra = f"  (with {c.added_with})" if c.added_with else "  (added back by you)" if c.exception else ""
        print(f"  {c.item.id}  [{c.status_before}]{extra}")
        if c.link is not None:
            show_link(c.link, batch.attention.get(c.item.id, []))
            continue
        if c.catalog is not None:
            show_link(c.catalog, batch.attention.get(c.item.id, []))
            continue
        if c.status_before != ledger.UNSIGNED:
            before, why = signed_definition(plan.project, c.item.id)
            changes = "; ".join(x.summary for x in diff(before, c.item.definition)) if before is not None else why
            print(f"         changed since signing: {changes or 'nothing'}")
        if c.pbi is not None:
            show_draft(c.pbi)
            for reason in batch.attention.get(c.item.id, []):
                print(f"         look closer: {reason}")
            for conflict in (c.pbi.saved or {}).get("conflicts") or []:
                print(f"         CONFLICT: {' '.join(str(conflict).split())}")
            continue
        for line in yaml.safe_dump(c.item.definition, sort_keys=False, allow_unicode=True, width=110).splitlines():
            print(f"         {line}")
        print(f"         tests passed: {', '.join(c.tests_passed) or 'none'}"
              + (f"; warned: {', '.join(c.tests_warned)}" if c.tests_warned else ""))
    can, cannot = ([o for o in batch.left_out if o.can_add is wanted] for wanted in (True, False))
    for title, found in (("Left out; each can be added back with --include", can), ("Left out; can't be signed", cannot)):
        if found:
            print(f"\n  {title}:")
            for o in found:
                print(f"    {o.item}: {o.reason}")
    print(f"\nBulk sign-off for {plan.signer} ({plan.signer_role or 'no role'}; {plan.identity_shown}): "
          f"{_counted(len(plan.checks), 'item')}")
    models: dict[str, dict[str, int]] = {}
    for c in plan.checks:
        kinds, kind = models.setdefault(c.item.model or "(no model)", {}), c.item.kind.removeprefix("pbi_").replace("_", " ")
        kinds[kind] = kinds.get(kind, 0) + 1
    for model, kinds in models.items():
        print(f"  {model}: " + ", ".join(_counted(n, kind) for kind, n in kinds.items()))
    drafts = [c for c in plan.checks if c.pbi is not None and not c.pbi.from_model]
    from_model = sum(c.pbi is not None and c.pbi.from_model for c in plan.checks)
    if drafts:
        guesses = sum(c.item.definition["basis"] == "best_guess" for c in drafts)
        print(f"  Evidence: {len(drafts) - guesses} cited, {_counted(guesses, 'best guess')}")
    links = [c for c in plan.checks if c.link is not None]
    if links:
        supporting = sum(c.item.definition["classification"] == metric_link.SUPPORTING for c in links)
        print(f"  Metric links: {len(links) - supporting}; supporting measures: {supporting}")
    if from_model:
        print(f"  Signed from the model, no evidence cited: {from_model}")
    print(f"  Added back by you: {sum(c.exception for c in plan.checks)}")
    print(f"  Left out: {len(can)} can be added back; "
          + (f"can't be signed: {_counted(len(cannot), 'line')} above" if cannot else "nothing was refused"))
    print(f"  Already signed: {len(batch.already)}")
    for n in plan.notes:
        print(f"  Note: {n}")
    for p in plan.problems:
        print(f"\n  Cannot sign: {p}")
    print()


def cmd_batch(args) -> int:
    try:
        batch = plan_batch(Project(), args.signer, BatchFilters(args.model, args.kind, tuple(args.status or BULK_DEFAULT),
                                                                   args.from_model), args.include, role=args.role)
    except (SettingsError, ledger.LedgerError) as e:
        print(f"{e}\nNothing written.")
        return 1
    show_batch(batch)
    if not batch.ok:
        print("Nothing written.")
        return 1
    if args.dry_run:
        print("Dry run: nothing written.")
        return 0
    count = len(batch.plan.checks)
    if (ask("Type reviewed if you have read every item above: ") or "").lower() != "reviewed":
        print("Nothing written.")
        return 1
    if ask("Type the number of items to sign them, or anything else to stop: ") != str(count):
        print("That isn't the number of items. Nothing written.")
        return 1
    try:
        result = commit_batch(batch, reviewed=True, count=count)
    except (SettingsError, ledger.LedgerError) as e:
        print(e)
        return 1
    if result.written:
        print(f"Signed {_counted(len(result.written), 'item')} into {ledger_store(batch.plan.project).location()} as "
              f"{result.batch_id}.")
    else:
        print("Nothing signed.")
    for d in result.dropped:
        print(f"  dropped {d.item}: {d.reason}")
    return 1 if result.dropped else 0


def _readiness_note(ready) -> str:
    """For an item that isn't signed: can it be signed now, as far as the item checks go (not who signs)?"""
    result = ready.result
    if result.status == rules.PASSED:
        return "ready to sign"
    if result.status == rules.FAILED:
        first = ready.problems[0] if ready.problems else result.problems[0]
        more = len(result.problems) - 1 + len(result.not_checked)
        return f"fails: {first}" + (f" (and {more} more)" if more else "")
    more = len(result.not_checked) - 1
    return f"not checked: {result.not_checked[0]}" + (f" (and {more} more)" if more else "")


def cmd_status(args) -> int:
    project = Project()
    if args.kind == "pbi":
        return _pbi_status(project, args.model)
    if args.kind == LINK:
        return _link_status(project, args.model)
    if args.kind == "catalog":
        return _entry_status(project, args.model)
    statuses = item_statuses(project)
    dbt_models = sorted({s.item.name for s in statuses.values() if s.item.kind == "model"})
    args.model = next((m for m in dbt_models if args.model and same_name(args.model, m)), args.model)
    if args.model and args.model not in dbt_models:
        if not args.kind:
            return _pbi_status(project, args.model, dbt_models)
        print(f"No dbt model is called {args.model} (known: {', '.join(dbt_models) or 'none'}).")
        return 1
    ctx, ready = readiness(project, {i: s.item for i, s in statuses.items()})
    print(f"Checks this machine can run: {ctx.dbt.access.describe()}")
    for item_id, s in statuses.items():
        if (args.kind and s.item.kind != args.kind) or (args.model and s.item.model != args.model):
            continue
        role = (s.entry.get("signer_role") or "role not recorded") if s.entry else ""
        who = f"  by {s.entry['signer']} ({role}) on {s.entry['signed_on']}{ledger.batch_note(s.entry)}" if s.entry else ""
        note = f"  [{_readiness_note(ready[item_id])}]" if s.status != ledger.SIGNED else ""
        print(f"  {LABELS[s.status]:<10} {item_id}{who}{note}")
    if not args.kind and not args.model:
        _print_pbi(_pbi_report(project))
        _print_links(_link_report(project))
        _print_entries(_entry_report(project))
    return 0


def _pbi_report(project: Project):
    """The Power BI sign-off counts, or why they can't be worked out."""
    try:
        return pbi_items.report(project)
    except SettingsError as e:
        return pbi_items.Report(f"the settings can't be read: {e.problems[0] if e.problems else e}", [], [], [])


def _print_pbi(found) -> None:
    print("  Power BI items (sign.py status --kind pbi lists them):")
    for line in found.lines:
        print(f"    {line}")
    for m in found.models:
        if m.evidence_line():
            print(f"    {m.evidence_line()}")


def _link_report(project: Project) -> pbi_links.Report:
    try:
        return pbi_links.report(project)
    except SettingsError as e:
        return pbi_links.Report(f"the settings can't be read: {e.problems[0] if e.problems else e}", [], [])


def _print_links(found: pbi_links.Report) -> None:
    print("  Metric links (sign.py status --kind link lists them):")
    for line in found.lines:
        print(f"    {line}")


def _entry_report(project: Project) -> catalog_entries.Report:
    try:
        return catalog_entries.report(project)
    except SettingsError as e:
        return catalog_entries.Report(f"the settings can't be read: {e.problems[0] if e.problems else e}", [])


def _shell_report(project: Project) -> catalog_shells.Report:
    try:
        return catalog_shells.report(project)
    except SettingsError as e:
        return catalog_shells.Report(f"the settings can't be read: {e.problems[0] if e.problems else e}", [])


def _print_entries(found: catalog_entries.Report) -> None:
    print("  Catalog entries (sign.py status --kind catalog lists them):")
    for line in found.lines:
        print(f"    {line}")


def _entry_status(project: Project, model: str | None) -> int:
    """Every signed catalog entry, then what is prepared and waiting."""
    try:
        state = catalog_entries.load(project)
    except SettingsError as e:
        print(f"Catalog entries: not checked: {e}")
        return 1
    models = [r.key for r in state.models.runs]
    if model and not any(same_name(model, m) for m in models):
        print(f"No Power BI model is called {model} (known: {', '.join(models) or 'none'}).")
        return 1
    if state.catalog.problem:
        print(f"Catalog: not checked: {state.catalog.problem}")
    found = catalog_entries.statuses(state)
    total = len(catalog_entries.fields_countersign_fills(state.block))
    for s in found:
        if model and not any(same_name(model, r.key) for r in state.runs(s.metric)):
            continue
        fields = list((s.definition or {}).get("fields") or [])
        print(f"  {CATALOG_LABELS[s.status]:<27} {s.label}  {len(fields)} of {total} fields signed"
              + (f" ({', '.join(fields)})" if fields else "")
              + f"  by {s.entry['signer']} ({s.entry['signer_role']}) on {s.entry['signed_on']}{ledger.batch_note(s.entry)}")
        for line in [*([s.reason] if s.reason else []), *(f"note: {n}" for n in s.notes)]:
            print(f"  {'':<27} {line}")
        print(f"  {'':<27} {s.item}")
    for uid, ready in catalog_entries.waiting(state, found):
        if model and not any(same_name(model, r.key) for r in state.runs(uid)):
            continue
        why = "; ".join(ready.problems + [f"not checked: {n}" for n in ready.not_checked])
        print(f"  {'prepared, not signed':<27} {ready.label or ready.key}" + (f"  [{why}]" if why else ""))
    _shell_status(state, model)
    print("Only \"signed, in catalog\" counts: signed, and the newest read of the catalog holds every signed value.")
    return 0


def _shell_status(state: catalog_entries.State, model: str | None) -> None:
    """The new metrics: signed, then prepared and waiting."""
    def here(shell: str) -> bool:
        return not model or same_name(model, shell.split(":")[1])

    for s in catalog_shells.statuses(state):
        if here(s.item):
            print(f"  {CATALOG_LABELS[s.status]:<27} {s.label}  by {s.entry['signer']} ({s.entry['signer_role']}) on "
                  f"{s.entry['signed_on']}{ledger.batch_note(s.entry)}")
            print(f"  {'':<27} " + (f"{s.reason}; " if s.reason else "") + s.item)
    for shell, ready in catalog_shells.waiting(state):
        if here(shell):
            why = "; ".join(ready.problems + [f"not checked: {n}" for n in ready.not_checked])
            print(f"  {'prepared, not signed':<27} {ready.label or ready.key}" + (f"  [{why}]" if why else ""))


def _link_line(s: pbi_links.LinkStatus) -> str:
    said = "; ".join(x for x in (s.reason, s.note) if x)
    return f"{s.shown or s.item}" + (f" -> {s.target}" if s.target else "") + (f"  [{said}]" if said else "")


def _link_status(project: Project, model: str | None) -> int:
    """Every metric link signed or found in a model, or one model's."""
    found = _link_report(project)
    if found.problem:
        print(f"Metric links: not checked: {found.problem}")
        return 1
    if model and not any(same_name(model, m.key) for m in found.models):
        print(f"No Power BI model is called {model} (known: {', '.join(m.key for m in found.models) or 'none'}).")
        return 1
    links = [s for s in found.links if not model or same_name(model, s.model)]
    for s in links:
        who = f"  by {s.entry['signer']} ({s.entry['signer_role']}) on {s.entry['signed_on']}{ledger.batch_note(s.entry)}" \
            if s.entry else ""
        print(f"  {LINK_LABELS[s.status]:<21} {_link_line(s)}{who}")
        if s.item:
            print(f"  {'':<21} {s.item}")
    for m in found.models:
        if not model or same_name(model, m.key):
            print(m.line())
    print("Only \"link signed\" counts: signed, and the model's annotation says the same.")
    return 0


def _pbi_status(project: Project, model: str | None = None, also_known: list[str] = ()) -> int:
    """Every Power BI item, or one model's. also_known: the dbt model names --model could have meant too."""
    try:
        models = pbi_items.load(project)
        every = pbi_items.statuses(project, models)
        found = {k: s for k, s in every.items() if pbi_items.listed(models, s)}
        catalog = pbi_links.load_catalog(project)
        endings = {e.measure: e for e in pbi_links.endings(project, models, catalog, pbi_links.statuses(project, models, catalog),
                                                           every)}
    except SettingsError as e:
        print(e)
        return 1
    if models.problem:
        print(f"Power BI items: not checked: {models.problem}")
    if model:
        known = [r.key for r in models.runs]
        model = next((k for k in known if same_name(model, k)), model)
        found = {k: s for k, s in found.items() if k.split(":")[1] == model}
        if model not in known and not found:
            kind = "model" if also_known else "Power BI model"
            print(f"No {kind} is called {model} (known: {', '.join(sorted([*known, *also_known])) or 'none'}).")
            return 1
    for run in models.runs:
        if run.refused and model in (None, run.key):
            print(f"  {run.name}: not checked: {run.refused}")
    for key, s in found.items():
        run, target, _ = models.find(key)
        if target is not None and pbi_items.person_inside(run.context, target):
            key = pbi_items.md.HIDDEN_ITEM
        who = (f"  by {s.entry['signer']} ({s.entry['signer_role']}) on {s.entry['signed_on']}"
               f"{ledger.batch_note(s.entry)}") if s.entry else ""
        print(f"  {PBI_LABELS[s.status]:<16} {key}{who}" + (f"  [{s.reason}]" if s.reason else ""))
        if s.key in endings:
            print(f"  {'':<16}   {endings[s.key].words}")
    print(f"{len(found)} Power BI items. \"In model\" means signed, and the model file holds the signed text. "
          "\"Not in model yet\" and \"changed in model\" don't count as signed.")
    if any(e.status in (pbi_links.ENDING_MISSING, pbi_links.ENDING_OLD) for k, e in endings.items() if k in found):
        print("A metric ending isn't signed, so the description still counts. To put it right: python scripts\\apply_model.py "
              "--model <model>")
    return 0


def cmd_verify(args) -> int:
    project = Project()
    result = verify(project)
    print(f"Sign-off ledger: {ledger_store(project).location()} ({result.entry_count} entries)")
    if result.chain_problems:
        print("  Chain: BROKEN")
        for p in result.chain_problems:
            print(f"    - {p}")
    else:
        print("  Chain: intact" if result.entry_count else "  Chain: empty (nothing signed in the ledger yet)")
    if result.entry_problems:
        print("  Entries: INVALID")
        for p in result.entry_problems:
            print(f"    - {p}")
    counts = ", ".join(f"{len(result.by_status(s))} {s}" for s in ledger.STATUSES)
    print(f"  Items: {counts}")
    batches = ledger.batch_line(ledger.entries(ledger_store(project)))
    if batches:
        print(f"  {batches}")
    found = _pbi_report(project)
    _print_pbi(found)
    for s in found.edited:
        print(f"    {PBI_LABELS[s.status]:<11} {s.key}  ({s.reason}; the signature no longer counts)")
    for s in found.missing:
        print(f"    NOT CHECKED {s.key}  (signed, but {s.reason})")
    links = _link_report(project)
    _print_links(links)
    for s in (*links.changed, *links.missing):
        print(f"    {LINK_LABELS[s.status]} {_link_line(s)}  ({s.item})")
    entries = _entry_report(project)
    _print_entries(entries)
    for s in (*entries.changed, *entries.missing):
        print(f"    {CATALOG_LABELS[s.status]} {s.label}  ({s.reason or ', '.join(s.named(s.status))}; {s.item})")
    shells = _shell_report(project)
    for line in shells.lines:
        print(f"    {line}")
    for s in shells.missing:
        print(f"    NOT CHECKED {s.label}  ({s.reason}; {s.item})")
    for s in result.by_status(ledger.EDITED):
        print(f"    EDITED      {s.item.id}  (signed by {s.entry['signer']} on {s.entry['signed_on']}; "
              f"the signature no longer counts)")
    for s in result.by_status(ledger.OLDER_RUBRIC):
        print(f"    OLD RUBRIC  {s.item.id}  (signed under rubric version {s.entry['rubric_version']})")
    snap = result.snapshots
    print(f"  Snapshots: {snap.count} in {project.rel(project.signed_dir)}"
          + ("" if snap.ok else " (PROBLEMS)"))
    for f in snap.altered:
        print(f"    ALTERED     {f}  (its contents no longer match its name)")
    for m in snap.missing:
        print(f"    MISSING     {m}  (signed in the ledger, but its definition was not stored)")
    if snap.imported_without:
        print(f"    {len(snap.imported_without)} imported entries have no snapshot yet; the app falls back to git "
              f"for them (python scripts/sign.py backfill-snapshots)")
    if snap.unreferenced:
        print(f"    {len(snap.unreferenced)} snapshot(s) no ledger entry refers to (not a problem)")
    if args.strict_ledger:
        return _strict_ledger_result(result, found, links, entries, shells)
    if not result.strict_ok or found.edited or links.changed:
        if args.strict:
            print("Ledger check failed (--strict).")
            return 1
        print("Warning: the ledger needs attention (run with --strict to make this a failure).")
    return 0


def _strict_ledger_result(result, found, links, entries, shells) -> int:
    """--strict-ledger: fail on a broken chain, an invalid entry or a damaged snapshot; only warn on items
    edited since signing or signed under an older rubric. On GitHub Actions each warning is also printed as
    a ::warning:: line, so it shows on the run's summary page."""
    warnings = ([("Edited since signing", s.item.id) for s in result.by_status(ledger.EDITED)]
                + [("Signed under an older rubric", s.item.id) for s in result.by_status(ledger.OLDER_RUBRIC)]
                + [(s.status[:1].upper() + s.status[1:], s.key) for s in found.edited]
                + [("Signed, but not checked", s.key) for s in found.missing]
                + [(s.status[:1].upper() + s.status[1:], s.item) for s in links.changed]
                + [("Signed link, but not checked", s.item) for s in links.missing]
                + [("Catalog entry changed in the catalog", s.item) for s in entries.changed]
                + [("Signed catalog entry, but not checked", s.item) for s in (*entries.missing, *shells.missing)])
    if os.environ.get("GITHUB_ACTIONS", "").lower() == "true":
        for title, item_id in warnings:
            print(f"::warning title={title}::{item_id}")
    if not result.ledger_ok:
        print("Ledger check failed (--strict-ledger): broken chain, invalid entry, or altered or missing snapshot.")
        return 1
    if warnings:
        print(f"Ledger intact. {len(warnings)} item(s) need attention (a warning, not a failure, with --strict-ledger).")
    else:
        print("Ledger intact.")
    return 0


def cmd_sign(args) -> int:
    try:
        if args.catalog:
            plan = plan_catalog(Project(), args.catalog, args.signer, role=args.role, confirm_best_guess=args.confirm_best_guess)
        elif args.link:
            plan = plan_link(Project(), pbi_links.Wish(args.link, args.metric, args.supporting), args.signer, role=args.role)
        else:
            plan = plan_sign(Project(), args.items, args.signer, role=args.role, confirm_best_guess=args.confirm_best_guess,
                             from_model=args.from_model)
    except SettingsError as e:
        print(f"{e}\nNothing written.")
        return 1
    show_plan(plan, "Sign")
    if not plan.ok:
        print("Nothing written.")
        return 1
    if args.dry_run:
        print("Dry run: nothing written.")
        return 0
    if not args.yes and not confirm(f"Type yes to sign these {len(plan.checks)} item(s): "):
        print("Nothing written.")
        return 1
    try:
        written = commit(plan)
    except ledger.LedgerConflict as e:
        print(e)
        return 1
    print(f"Signed {len(written)} item(s) into {ledger_store(plan.project).location()}.")
    return 0


def cmd_backfill(args) -> int:
    project = Project()
    plan = snapshots.plan_backfill(project)
    print("Store the signed definition of each imported ledger entry whose item is unchanged since import.\n"
          "This writes files to " + project.rel(project.signed_dir) + " only. It writes no ledger entry and "
          "signs nothing.\n")
    for fp, item in plan.to_write:
        print(f"  write {item.id}  ->  {project.rel(snapshots.snapshot_path(project, fp))}")
    for s in plan.skipped:
        print(f"  skip  {s}")
    if plan.already:
        print(f"  {len(plan.already)} entries already have their snapshot")
    print(f"\n{len(plan.to_write)} to write, {len(plan.skipped)} skipped, {len(plan.already)} already stored.")
    if not plan.to_write:
        print("Nothing to write.")
        return 0
    if args.dry_run:
        print("Dry run: nothing written.")
        return 0
    if not confirm(f"Type yes to write {len(plan.to_write)} snapshot file(s): "):
        print("Nothing written.")
        return 1
    try:
        written = snapshots.backfill(plan)
    except snapshots.SnapshotError as e:
        print(e)
        return 1
    print(f"Wrote {len(written)} snapshot(s). The ledger was not changed. "
          f"Commit {project.rel(project.signed_dir)} when you are ready.")
    return 0


def cmd_check_append(args) -> int:
    """Read only: the ledger only ever grew, across git history and in the working file."""
    project = Project()
    store = ledger_store(project)
    if store.name != "jsonl":
        print(f"Append-only: not checked: there is no append-only check for the {store.name} ledger store. "
              f"\"Not checked\" fails like a failure.")
        return 1
    result = append_only_problems(project, args.rev or None)
    print(f"Sign-off ledger {store.location()}: {result.changes} change(s) in {result.commits} commit(s)"
          + (f"; working file {result.working_file}" if result.working_file else ""))
    if result.problems:
        for p in result.problems:
            print(f"  - {p}")
        print("Append-only check failed: a line already in the ledger was changed or removed.")
        return 1
    print("Append-only: every change only added lines.")
    return 0


def cmd_revoke(args) -> int:
    try:
        entry = revoke(Project(), args.item, args.signer, args.reason, role=args.role)
    except (ledger.LedgerError, KeyError) as e:
        print(e)
        return 1
    print(f"Revoked {entry['item']}. It no longer counts as signed.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("status", help="Every governed item and its sign-off status")
    p.add_argument("--kind", choices=["model", "dimension", "entity", "metric", "review", "pbi", LINK, "catalog"])
    p.add_argument("--model", help="Only one model's items: a Power BI model key (fec) or a dbt model name")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("verify", help="Check the ledger chain and report items edited since signing")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--strict", action="store_true", help="Exit 1 on a broken chain or an edited item")
    mode.add_argument("--strict-ledger", action="store_true",
                      help="Exit 1 on a broken chain, invalid entry or damaged snapshot; edited items only warn")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("sign", help="Check items and sign them into the ledger")
    p.add_argument("items", nargs="*", help="Item IDs (metric:name) or names that are unique; none with --batch")
    p.add_argument("--signer", required=True)
    p.add_argument("--dry-run", action="store_true", help="Run every check, write nothing")
    p.add_argument("--yes", action="store_true", help="Skip the confirmation prompt")
    p.add_argument("--confirm-best-guess", action="store_true",
                   help="AI drafts that cite no evidence: you reviewed them and sign them anyway")
    p.add_argument("--from-model", action="store_true",
                   help="Power BI items: sign the description the model already holds, instead of a draft")
    p.add_argument("--role", help="Optional; must match your role in governance/signers.yml")
    p.add_argument("--link", metavar="MEASURE", help="Say what a Power BI measure is: with --metric or --supporting (C8c)")
    p.add_argument("--metric", metavar="ID", help="With --link: the catalog metric's ID (MET-0003) or its stable ID")
    p.add_argument("--supporting", action="store_true", help="With --link: it is a supporting measure, not a business metric")
    p.add_argument("--catalog", metavar="METRIC", action="append",
                   help="A prepared catalog entry, by its metric's ID (MET-0003), or a prepared new metric, by its measure's item "
                        "ID; repeatable (C8d)")
    p.add_argument("--batch", action="store_true", help="Sign every item the filters pick (R-093); you type the count")
    p.add_argument("--model", help="With --batch: a Power BI model key or a dbt model name")
    p.add_argument("--kind", choices=BULK_KINDS, help="With --batch: one kind of item")
    p.add_argument("--status", action="append", choices=list(BULK_STATUSES),
                   help="With --batch: only items with this status; repeatable (default: all but revoked)")
    p.add_argument("--include", action="append", default=[], metavar="ITEM",
                   help="With --batch: add back one item that needs a closer look; repeatable")
    p.set_defaults(func=cmd_sign)
    sign_parser = p

    p = sub.add_parser("revoke", help="Withdraw a signature without editing the item")
    p.add_argument("item")
    p.add_argument("--signer", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--role", help="Optional; must match your role in governance/signers.yml")
    p.set_defaults(func=cmd_revoke)

    p = sub.add_parser("backfill-snapshots",
                       help="One time: store the definitions of imported entries whose items are unchanged")
    p.add_argument("--dry-run", action="store_true", help="Show what would be written, write nothing")
    p.set_defaults(func=cmd_backfill)

    p = sub.add_parser("check-append",
                       help="Read only: check that every committed version of the ledger only added lines")
    p.add_argument("--rev", action="append", default=[],
                   help="check this commit's history instead of HEAD and the working file (repeatable)")
    p.set_defaults(func=cmd_check_append)

    args = parser.parse_args()
    if args.command == "sign":
        if args.from_model and args.confirm_best_guess:
            sign_parser.error("--confirm-best-guess is about drafts: it doesn't go with --from-model")
        if args.link:
            if args.items or args.batch or args.from_model or args.confirm_best_guess:
                sign_parser.error("--link signs one measure's link on its own")
            if bool(args.metric) == args.supporting:
                sign_parser.error("--link needs either --metric or --supporting")
        if args.catalog and (args.items or args.batch or args.link or args.from_model):
            sign_parser.error("--catalog signs prepared catalog entries on their own")
        if not args.link and (args.metric or args.supporting):
            sign_parser.error("--metric and --supporting go with --link")
        if args.batch:
            if args.items:
                sign_parser.error("--batch takes filters, not item IDs")
            if args.yes or args.confirm_best_guess:
                sign_parser.error("--yes and --confirm-best-guess don't go with --batch: you type the answers yourself, and add "
                                  "each best guess back with --include")
            args.func = cmd_batch
        elif args.model or args.kind or args.status or args.include:
            sign_parser.error("--model, --kind, --status and --include go with --batch")
        elif not args.items and not args.link and not args.catalog:
            sign_parser.error("name at least one item, or use --batch with filters")
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
