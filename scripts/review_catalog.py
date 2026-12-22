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
    python scripts/review_catalog.py match [--model fec]         # measures with no signed metric, beside the catalog's (R-058)
    python scripts/review_catalog.py shell "pbi:fec:measure:<table>:<measure>" --not MET-0001 MET-0002     # a new metric

    python scripts/review_catalog.py person                      # the hash of a catalog user, for catalog.approvals.signers

prepare copies text a person signed already (a dbt metric, or a Power BI measure's description) into an entry file in drafts/catalog/
(git-ignored); more fields can be added with another prepare. A metric is named by the ID the catalog shows
(scan_catalog.py --metrics). Sign with scripts/sign.py sign --catalog MET-0003, or --batch --kind catalog-entry; then
scripts/apply_catalog.py writes it. docs/catalog_writes.md explains all of it.

match compares names and formulas, with no AI. shell prepares a new metric from a measure with a signed description; it is refused while
the catalog has a metric with the same name, or a near one you haven't turned down with --not. review, check and reject take the
measure's item ID for a shell, and so does sign.py sign --catalog.

Exit code 0 when the entry can be signed (or was prepared or rejected); 1 otherwise.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys

from countersign_core import catalog_approvals, catalog_entries as ce, catalog_entry, catalog_shells as shells, pbi_items
from countersign_core.catalog_store import _when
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


def _ready(args, project: Project, now) -> ce.ToSign:
    """An entry, by its metric's ID, or a shell, by its measure."""
    state = ce.load(project, now)
    is_shell = catalog_entry.is_shell(args.metric) or pbi_items.is_pbi(args.metric)
    return shells.to_sign(state, args.metric) if is_shell else ce.to_sign(state, args.metric)


def cmd_match(args, project: Project, now) -> int:
    state = ce.load(project, now)
    found = shells.unmatched(state, args.model)
    if found.problem:
        print(f"Not checked: {found.problem}. No new metric can be prepared.")
        return 1
    if args.model and not found.models:
        print(f"No Power BI model is called {args.model} (known: {', '.join(r.key for r in state.models.runs) or 'none'}).")
        return 1
    catalog, bad = state.catalog, False
    for model in found.models:
        if model.problem:
            bad = True
            print(f"{model.key}: not checked: {model.problem}")
            continue
        n = len(model.measures)
        print(f"{model.key}: {n} business measure{' has' if n == 1 else 's have'} no signed metric")
        for m in model.measures:
            same = [("SAME NAME", uid, "") for uid in m.found.same]
            rows = same or [("NEAR", uid, f": {why}") for uid, why in m.found.near.items()] or [("NO MATCH", None, "")]
            for i, (word, uid, why) in enumerate(rows):
                metric = f"{catalog.label(uid)} ({catalog.metrics[uid].get('status') or 'no status'}){why}" if uid else ""
                print(f"  {m.shown if i == 0 else '':<38} {word:<10} {metric}".rstrip())
            ids = " ".join(catalog.metrics[uid].get("display_id") or uid for uid in m.found.near)
            if m.created:
                print(f"      Next: sign the link to {catalog.label(m.created)}, which was made from this measure.")
            elif same:
                print("      Next: sign the link. A new metric is refused.")
            elif ids:
                print(f"      Next: link one of them, or shell \"...\" --not {ids}")
            else:
                print("      Next: shell \"...\"")
            print(f"      Item: {m.key}" if m.shown != shells.md.HIDDEN_ITEM else "      Item: not shown: a person is inside its name or text")
    finished = _when((catalog.saved or {}).get("finished_at"))
    age = ((now or dt.datetime.now(dt.timezone.utc)) - finished).total_seconds() / 3600
    print(f"Compared with {len(catalog.metrics)} metrics in read {catalog.run_id} (complete, {age:.1f} hours old)")
    return 1 if bad else 0


def cmd_shell(args, project: Project, now) -> int:
    done = shells.prepare(ce.load(project, now), args.metric, args.turned_down)
    print(f"Prepared: {done.ready.label}\n  File: {project.rel(done.path)}")
    for note in done.notes:
        print(f"  Note: {note}")
    for line in done.ready.shown:
        print(f"  {line}")
    print()
    if print_check(done.ready):
        print(f"To sign: python scripts/sign.py sign --catalog \"{args.metric}\" --signer {' or '.join(done.ready.owners)}")
        return 0
    return 1


def cmd_review(args, project: Project, now) -> int:
    ready = _ready(args, project, now)
    print(f"{ready.key}\n  Signed: {ready.status}{' (as it stands)' if ready.already else ''}")
    for line in ready.shown:
        print(f"  {line}")
    print()
    ok = print_check(ready)
    if ok and not ready.already:
        named = f'"{args.metric}"' if ":" in args.metric else args.metric
        print(f"To sign: python scripts/sign.py sign --catalog {named} --signer {' or '.join(ready.owners)}")
    return 0 if ok else 1


def cmd_check(args, project: Project, now) -> int:
    return 0 if print_check(_ready(args, project, now)) else 1


def cmd_reject(args, project: Project, now) -> int:
    is_shell = catalog_entry.is_shell(args.metric) or pbi_items.is_pbi(args.metric)
    moved = (shells if is_shell else ce).reject(ce.load(project, now), args.metric, args.reason)
    print(f"Rejected. The entry is kept in {moved}.")
    return 0


def cmd_person(args, project: Project, now) -> int:
    """Asked for in the terminal, so the ID never lands in the shell's history. Nothing is saved."""
    try:
        ref = catalog_approvals.ref_for(input("The catalog's own ID for this person (from their page in the catalog): "))
    except (ValueError, EOFError) as e:
        print(f"No hash made: {e or 'nothing was typed'}. Nothing was saved.")
        return 1
    print(f"{ref}\nFor governance/organization.yml, catalog.approvals.signers: <signer ID>: {ref}\nNothing was saved.")
    return 0


def main(argv: list[str] | None = None, project: Project | None = None, now=None) -> int:
    """project and now: tests only."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func, text in (("prepare", cmd_prepare, "Write an entry file from text that is signed already, or to type in"),
                             ("review", cmd_review, "Show an entry beside what the catalog holds (reads only)"),
                             ("check", cmd_check, "Check an entry again, after editing its file"),
                             ("reject", cmd_reject, "Reject an entry, with a reason"),
                             ("shell", cmd_shell, "Prepare a new metric from a measure")):
        p = sub.add_parser(name, help=text)
        p.add_argument("metric", help="the measure's item ID, in quotes (review_catalog.py match shows it)" if name == "shell" else
                       "the metric's ID in the catalog, for example MET-0003" + ("" if name == "prepare" else "; or a measure's item ID"))
        if name == "shell":
            p.add_argument("--not", dest="turned_down", nargs="+", action="extend", default=[], metavar="METRIC",
                           help="near matches you looked at and turned down, by their IDs")
        if name == "prepare":
            p.add_argument("--field", action="append", required=True, choices=catalog_entry.FIELDS, help="repeatable")
            origin = p.add_mutually_exclusive_group(required=True)
            origin.add_argument("--from-dbt", metavar="METRIC", help="a signed dbt metric's name")
            origin.add_argument("--from-measure", metavar="ITEM", help="a signed measure's item ID, in quotes")
            origin.add_argument("--typed", action="store_true", help="write the text yourself, in the file")
        if name == "reject":
            p.add_argument("--reason", required=True)
        p.set_defaults(func=func)
    p = sub.add_parser("match", help="Measures with no signed metric, beside the catalog's metrics with the same or a near name")
    p.add_argument("--model", help="only one model, by its key (fec)")
    p.set_defaults(func=cmd_match)
    p = sub.add_parser("person", help="The hash of a catalog user's ID, for catalog.approvals.signers (asks for the ID, saves nothing)")
    p.set_defaults(func=cmd_person)
    args = parser.parse_args(argv)
    try:
        return args.func(args, project or Project(), now)
    except (ce.EntryError, SettingsError) as e:
        print(e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
