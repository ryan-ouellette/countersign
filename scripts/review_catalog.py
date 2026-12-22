"""Prepare what a person signs for the catalog, and look at it (Connectors C8d). A person's tool: it loads no AI, calls nothing, and
can't sign or write to the catalog.

Usage (from the project root, with the virtual environment active):
    python scripts/review_catalog.py prepare MET-0003 --field description --from-dbt candidates_targeted
    python scripts/review_catalog.py prepare MET-0004 --field denominator --from-dbt share_of_spending_opposing
    python scripts/review_catalog.py prepare MET-0003 --field description --from-measure "pbi:fec:measure:<table>:<measure>"
    python scripts/review_catalog.py prepare MET-0003 --field description --typed     # then write the text in the file
    python scripts/review_catalog.py review MET-0003             # beside what the catalog holds now
    python scripts/review_catalog.py check MET-0003              # after editing the file
    python scripts/review_catalog.py reject MET-0003 --reason "why"

prepare copies text a person signed already (a dbt metric, or a Power BI measure's description) into an entry file in drafts/catalog/
(git-ignored); more fields can be added with another prepare. A metric is named by the ID the catalog shows
(scan_catalog.py --metrics). Sign with scripts/sign.py sign --catalog MET-0003, or --batch --kind catalog-entry; then
scripts/apply_catalog.py writes it. docs/catalog_writes.md explains all of it.

Exit code 0 when the entry can be signed (or was prepared or rejected); 1 otherwise.
"""

from __future__ import annotations

import argparse
import sys

from countersign_core import catalog_entries as ce, catalog_entry
from countersign_core.project import Project
from countersign_core.settings import SettingsError


def print_check(ready: ce.ToSign) -> bool:
    ok = ready.item is not None and not ready.problems and not ready.not_checked
    print(f"Check: {'PASS' if ok else 'FAIL'}")
    for word, lines in (("ERROR", ready.problems), ("NOT CHECKED (never counts as passed)", ready.not_checked),
                        ("LOOK CLOSER", ready.attention), ("Note", ready.notes)):
        for line in lines:
            print(f"  {word}: {line}")
    return ok


def cmd_prepare(args, project: Project, now) -> int:
    origin = f"{catalog_entry.DBT}{args.from_dbt}" if args.from_dbt else \
        f"{catalog_entry.MEASURE}{args.from_measure}" if args.from_measure else catalog_entry.TYPED
    state = ce.load(project, now)
    done = ce.prepare(state, args.metric, args.field, origin)
    print(f"Prepared: {done.label}: {', '.join(done.fields)}\n  File: {project.rel(done.path)}")
    for note in done.notes:
        print(f"  Note: {note}")
    if origin != catalog_entry.TYPED:
        print(f"Next: python scripts/review_catalog.py review {args.metric}")
    return 0


def cmd_review(args, project: Project, now) -> int:
    ready = ce.to_sign(ce.load(project, now), args.metric)
    print(f"{ready.key}\n  Signed: {ready.status}{' (as it stands)' if ready.already else ''}")
    for line in ready.shown:
        print(f"  {line}")
    print()
    ok = print_check(ready)
    if ok and not ready.already:
        print(f"To sign: python scripts/sign.py sign --catalog {args.metric} --signer {' or '.join(ready.owners)}")
    return 0 if ok else 1


def cmd_check(args, project: Project, now) -> int:
    return 0 if print_check(ce.to_sign(ce.load(project, now), args.metric)) else 1


def cmd_reject(args, project: Project, now) -> int:
    moved = ce.reject(ce.load(project, now), args.metric, args.reason)
    print(f"Rejected. The entry is kept in {moved}.")
    return 0


def main(argv: list[str] | None = None, project: Project | None = None, now=None) -> int:
    """project and now: tests only."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func, text in (("prepare", cmd_prepare, "Write an entry file from text that is signed already, or to type in"),
                             ("review", cmd_review, "Show an entry beside what the catalog holds (reads only)"),
                             ("check", cmd_check, "Check an entry again, after editing its file"),
                             ("reject", cmd_reject, "Reject an entry, with a reason")):
        p = sub.add_parser(name, help=text)
        p.add_argument("metric", help="the metric's ID in the catalog, for example MET-0003")
        if name == "prepare":
            p.add_argument("--field", action="append", required=True, choices=catalog_entry.FIELDS, help="repeatable")
            origin = p.add_mutually_exclusive_group(required=True)
            origin.add_argument("--from-dbt", metavar="METRIC", help="a signed dbt metric's name")
            origin.add_argument("--from-measure", metavar="ITEM", help="a signed measure's item ID, in quotes")
            origin.add_argument("--typed", action="store_true", help="write the text yourself, in the file")
        if name == "reject":
            p.add_argument("--reason", required=True)
        p.set_defaults(func=func)
    args = parser.parse_args(argv)
    try:
        return args.func(args, project or Project(), now)
    except (ce.EntryError, SettingsError) as e:
        print(e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
