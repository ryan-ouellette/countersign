"""Sign governed items into the sign-off ledger (governance/signoffs.jsonl), and check the ledger.

A thin command line over scripts/countersign_core; the review app will call the same core.

Usage (from the project root):
    python scripts/sign.py status                      # every item and its sign-off status
    python scripts/sign.py verify                      # check the chain and report edited items
    python scripts/sign.py verify --strict             # same, but exit 1 on a broken chain or edited item
    python scripts/sign.py sign metric:total_independent_expenditures --signer ryan-ouellette
    python scripts/sign.py sign fct_independent_expenditures --signer ryan-ouellette --dry-run
    python scripts/sign.py revoke metric:candidates_targeted --signer ryan-ouellette --reason "..."
    python scripts/sign.py import-yaml --signer ryan-ouellette   # one-time: bring in the old signatures
    python scripts/sign.py backfill-snapshots --dry-run          # one-time: store the imported definitions

Run `dbt build` inside fec_semantic first: signing checks the tests from the last build.
"""

from __future__ import annotations

import argparse
import sys

from countersign_core import ledger, snapshots
from countersign_core.items import load_items
from countersign_core.project import Project
from countersign_core.signing import SignPlan, commit, item_statuses, plan_import_yaml, plan_sign, revoke, verify

LABELS = {
    ledger.SIGNED: "SIGNED",
    ledger.OLDER_RUBRIC: "OLD RUBRIC",
    ledger.EDITED: "EDITED",
    ledger.REVOKED: "REVOKED",
    ledger.UNSIGNED: "unsigned",
}


def show_plan(plan: SignPlan, verb: str) -> None:
    print(f"{verb} as {plan.signer} (git: {plan.identity.name} <{plan.identity.email}>), "
          f"rubric version {plan.rubric_version}\n")
    for c in plan.checks:
        mark = "ok  " if not c.problems else "FAIL"
        extra = f"  (with {c.added_with})" if c.added_with else ""
        warn = f", {len(c.tests_warned)} warned ({', '.join(c.tests_warned)})" if c.tests_warned else ""
        print(f"  {mark} {c.item.id}  signed on {c.signed_on}; {len(c.tests_passed)} tests passed{warn}{extra}")
        for p in c.problems:
            print(f"         - {p}")
    for s in plan.skipped:
        print(f"  skip {s}")
    for p in plan.problems:
        print(f"\n  Cannot sign: {p}")
    print()


def confirm(prompt: str) -> bool:
    if not sys.stdin.isatty():
        print("Not signed: no one to confirm (stdin is not a terminal).")
        return False
    try:
        return input(prompt).strip().lower() == "yes"
    except EOFError:
        return False


def cmd_status(args) -> int:
    statuses = item_statuses(Project())
    for item_id, s in statuses.items():
        if args.kind and s.item.kind != args.kind:
            continue
        who = f"  by {s.entry['signer']} on {s.entry['signed_on']}" if s.entry else ""
        print(f"  {LABELS[s.status]:<10} {item_id}{who}")
    return 0


def cmd_verify(args) -> int:
    project = Project()
    result = verify(project)
    print(f"Sign-off ledger: {project.rel(project.ledger)} ({result.entry_count} entries)")
    if result.chain_problems:
        print("  Chain: BROKEN")
        for p in result.chain_problems:
            print(f"    - {p}")
    else:
        print("  Chain: intact" if result.entry_count else "  Chain: empty (nothing signed in the ledger yet)")
    counts = ", ".join(f"{len(result.by_status(s))} {s}" for s in ledger.STATUSES)
    print(f"  Items: {counts}")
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
    if not result.strict_ok:
        if args.strict:
            print("Ledger check failed (--strict).")
            return 1
        print("Warning: the ledger needs attention (run with --strict to make this a failure).")
    return 0


def cmd_sign(args) -> int:
    plan = plan_sign(Project(), args.items, args.signer)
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
    written = commit(plan)
    print(f"Signed {len(written)} item(s) into {plan.project.rel(plan.project.ledger)}.")
    return 0


def cmd_import(args) -> int:
    plan = plan_import_yaml(Project(), args.signer)
    show_plan(plan, "Import the signatures in the source files into the ledger")
    if not plan.ok:
        print("Nothing written.")
        return 1
    print("Each entry keeps the original sign-off date and is marked as imported. Dimensions and entities\n"
          "take their model's signature. By confirming, you sign each of these items as they are today.")
    if not confirm(f"Type yes to write {len(plan.checks)} ledger entries: "):
        print("Nothing written.")
        return 1
    written = commit(plan)
    print(f"Imported {len(written)} signature(s) into {plan.project.rel(plan.project.ledger)}.")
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


def cmd_revoke(args) -> int:
    try:
        entry = revoke(Project(), args.item, args.signer, args.reason)
    except (ledger.LedgerError, KeyError) as e:
        print(e)
        return 1
    print(f"Revoked {entry['item']}. It no longer counts as signed.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("status", help="Every governed item and its sign-off status")
    p.add_argument("--kind", choices=["model", "dimension", "entity", "metric", "review"])
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("verify", help="Check the ledger chain and report items edited since signing")
    p.add_argument("--strict", action="store_true", help="Exit 1 on a broken chain or an edited item")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("sign", help="Check items and sign them into the ledger")
    p.add_argument("items", nargs="+", help="Item IDs (metric:name) or names that are unique")
    p.add_argument("--signer", required=True)
    p.add_argument("--dry-run", action="store_true", help="Run every check, write nothing")
    p.add_argument("--yes", action="store_true", help="Skip the confirmation prompt")
    p.set_defaults(func=cmd_sign)

    p = sub.add_parser("revoke", help="Withdraw a signature without editing the item")
    p.add_argument("item")
    p.add_argument("--signer", required=True)
    p.add_argument("--reason", required=True)
    p.set_defaults(func=cmd_revoke)

    p = sub.add_parser("import-yaml", help="One time: bring the signatures in the source files into the ledger")
    p.add_argument("--signer", required=True)
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("backfill-snapshots",
                       help="One time: store the definitions of imported entries whose items are unchanged")
    p.add_argument("--dry-run", action="store_true", help="Show what would be written, write nothing")
    p.set_defaults(func=cmd_backfill)

    args = parser.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
