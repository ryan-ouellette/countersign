"""Write signed descriptions, metric endings and metric links into a Power BI model's files (PBIP/TMDL), or undo it (Connectors C7
and C8c). A person's tool: it loads no AI, makes no network call, and can't sign. Only /// description lines and a measure's one
Countersign_MetricLink annotation change.

Usage (from the project root, with the virtual environment active):
    python scripts/apply_model.py --model fec                    # dry run: the exact lines, what is left out, the summary
    python scripts/apply_model.py --model fec --write            # the same, then asks for the count, backs up and writes
    python scripts/apply_model.py --backups                      # what can be undone
    python scripts/apply_model.py --undo <backup ID>             # dry run of an undo; add --write to do it

    --table Candidates, --kind column, --item "<item>", --limit 5     narrow the set
    --include "<item>"      add back an item that was written before and taken out since; or put right a metric link or ending
                            in the model that nobody signed

A signed metric link writes the measure's annotation and, under its signed description, the metric ending ("Metric: Net revenue
(MET-0101)") with the catalog's current name; run it again after a rename. A revoked link's ending and annotation are taken out.

Close Power BI Desktop first and keep it closed until the write is done: it reads a project only when it opens it. Nothing is
written while it runs. Backups are in backups/model/ (git-ignored); governance/model_writes.jsonl records each write (hashes
only). An undo needs no signature and takes none away: the items are then signed, not yet in the model.
docs/model_drafting.md explains all of it.

Exit code 0 when the dry run or the write finished; 1 when anything was refused.
"""

from __future__ import annotations

import argparse
import sys

from countersign_core import model_writeback as mw, pbi_items
from countersign_core.ledger import LedgerError
from countersign_core.pbip_model import LINK_ANNOTATION
from countersign_core.project import Project
from countersign_core.settings import SettingsError


def counted(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def description_lines(e: mw.Edit) -> list[tuple[str, str]]:
    """(sign, text) for each /// line to show."""
    if e.keep:
        return []
    old, new = ((text.split("\n") if text else []) for text in (e.old_text, e.new_text))
    same = 0
    if not e.body_changes:
        while same < min(len(old), len(new)) and old[same] == new[same]:
            same += 1
    return [*((" ", x) for x in old[:same]), *(("-", x) for x in old[same:]), *(("+", x) for x in new[same:])]


def parts_line(changes: list[tuple[str | None, str | None]], undo: bool) -> str:
    """"1 to add, 0 to replace, 2 to remove"."""
    add = sum(not old for old, _ in changes)
    remove = sum(not new for _, new in changes)
    return f"{add} to {'put back' if undo else 'add'}, {len(changes) - add - remove} to replace, {remove} to remove"


def show_diff(plan: mw.Plan) -> None:
    """Only the description lines and link annotations: the lines around them may hold a formula. Every item gets at least one
    line under its @@, and indents are shown as spaces, so nothing depends on how a terminal draws tabs. When only the metric
    ending changes, the description's own lines are shown without a sign."""
    for f in plan.files:
        print(f"--- {plan.shown(f.file)}\n+++ {plan.shown(f.file)}")
        for e in f.edits:
            first, last = (e.link_lines if e.keep else e.old_lines) or (None, None)
            where = f"after line {e.end_line}" if first is None and e.keep else f"above line {e.line}" if first is None else f"line {first}" if first == last else f"lines {first}-{last}"
            print(f"@@ {where} @@ {plan.shown(e.key, mw.HIDDEN_ITEM)}")
            indent = "" if e.key.split(":")[2] == "table" else "    "
            for sign, line in description_lines(e):
                shown = plan.shown(line, "(not shown: a person is inside it)")
                print(f"{sign}{indent}///{' ' + shown if shown else ''}")
            for sign, value in (("-", e.old_link), ("+", e.new_link)) if e.links else ():
                if value:
                    print(f"{sign}{indent}    annotation {LINK_ANNOTATION} = {plan.shown(value, '(not shown: a person is inside it)')}")
            if not (e.old_text or e.new_text or e.links):
                print(" (no description before or after)")


def summary(plan: mw.Plan) -> str:
    edits, undo = plan.edits, plan.event == mw.UNDONE
    if plan.has_links:
        said = {"Descriptions": [(e.old_body, e.new_body) for e in edits if e.body_changes],
                "Endings": [(e.old_ending, e.new_ending) for e in edits if e.ending_changes],
                "Links": [(e.old_link, e.new_link) for e in edits if e.links]}
        parts = ". ".join(f"{what}: {parts_line(changes, undo)}" for what, changes in said.items())
    elif undo:
        out = sum(not e.new_text for e in edits)
        parts = f"{out} to take out, {len(edits) - out} to put back"
    else:
        new = sum(not e.old_text for e in edits)
        parts = f"{new} to add, {len(edits) - new} to replace"
    by_code: dict[str, int] = {}
    for o in plan.left_out:
        by_code[o.code] = by_code.get(o.code, 0) + 1
    why = " (" + ", ".join(f"{n} {mw.LEFT_OUT_WORDS[c]}" for c, n in by_code.items()) + ")" if by_code else ""
    text = f"{counted(len(edits), plan.noun)} in {counted(len(plan.files), 'file')}{'.' if plan.has_links else ':'} {parts}. {len(plan.left_out)} left out{why}."
    if not undo:
        text += f" {plan.already} already in the model."
    if plan.over_limit:
        text += f" {plan.over_limit} more not in this run (--limit)."
    return text


def show(plan: mw.Plan, write: bool) -> None:
    title = f"Undo {plan.undoes} in {plan.model}" if plan.event == mw.UNDONE else f"Write descriptions to {plan.model}"
    print(title + ("" if write else " (dry run: nothing is written)"))
    show_diff(plan)
    for rel, reason in plan.refused_files:
        print(f"\nRefused file {plan.shown(rel)}: {reason.text}")
    if plan.left_out:
        print("\nLeft out:")
        for o in plan.left_out:
            print(f"  {o.item}: {o.text}")
    if not plan.problems:
        print(f"\nSummary: {summary(plan)}")
    for p in plan.problems:
        print(f"\nRefused: {p.text}")
    for p in plan.write_problems:
        print(f"\n{'Refused' if write else 'A write would be refused now'}: {p.text}")


def ask_count(count: int, noun: str) -> bool:
    if not sys.stdin.isatty():
        print("Nothing written: no one to confirm (stdin is not a terminal).")
        return False
    try:
        typed = input(f"Type the number of {noun}s to write them, or anything else to stop: ").strip()
    except EOFError:
        typed = ""
    if typed != str(count):
        print(f"That isn't the number of {noun}s. Nothing written.")
    return typed == str(count)


def show_result(project: Project, plan: mw.Plan, result: mw.Outcome) -> None:
    for _, reason in result.refused_files:
        print(f"Refused: {plan.shown(reason.text, '(reason not shown: a person is inside it)')}")
    if not result.written:
        print("Nothing written.")
        return
    what = f"{counted(result.count, plan.noun)} in {counted(len(result.written), 'file')}"
    print((f"Undone: {what} put back" if plan.event == mw.UNDONE else f"Written: {what}") + f" (backup {result.backup_id}).")
    for f in result.written:
        print(f"  {plan.shown(f.file)}: {len(f.edits)}")
    for note in result.notes:
        print(f"  LOOK: {note}")
    for m in pbi_items.report(project).models:
        if m.name == plan.folder.name:
            print(f"Now: {m.line()}")
    print(f"To undo this: python scripts\\apply_model.py --undo {result.backup_id} --write")


def run(args: argparse.Namespace) -> int:
    project = Project()
    if args.backups:
        found = mw.backups(project, args.model)
        for b in found:
            print(f"  {b.backup_id}  {b.line}")
        print(f"{counted(len(found), 'backup')} in {project.rel(project.model_backups_dir)}.")
        return 0
    if args.undo:
        plan = mw.plan_undo(project, args.undo)
    else:
        plan = mw.plan_write(project, args.model, mw.Filters(args.table, args.kind, tuple(args.item), args.limit),
                             tuple(args.include))
    show(plan, args.write)
    if not args.write:
        if not plan.problems:
            print("Dry run: nothing written." + (" To write: add --write" if plan.files else ""))
        return 1 if plan.problems or plan.refused_files else 0
    if plan.stops:
        mw.log_refusal(plan)
        print("Nothing written.")
        return 1
    if not plan.files:
        print("Nothing to write.")
        return 1 if plan.refused_files else 0
    if not ask_count(plan.count, plan.noun):
        return 1
    result = mw.write_plan(plan, plan.count)
    show_result(project, plan, result)
    return 0 if result.written and not result.refused_files and not result.notes else 1


def positive(text: str) -> int:
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", help="The Power BI model's key, for example fec")
    parser.add_argument("--write", action="store_true", help="Write after showing the diff; you type the count")
    parser.add_argument("--table", help="Only one table and its columns and measures")
    parser.add_argument("--kind", choices=mw.KINDS)
    parser.add_argument("--item", action="append", default=[], help="Only this item; repeatable")
    parser.add_argument("--limit", type=positive, help="At most this many items")
    parser.add_argument("--include", action="append", default=[], metavar="ITEM",
                        help="Add back an item that was written before and taken out since, or put right a metric link or "
                             "ending nobody signed; repeatable")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--backups", action="store_true", help="List what can be undone")
    mode.add_argument("--undo", metavar="BACKUP_ID", help="Put back what one write or undo replaced")
    args = parser.parse_args()
    narrowed = args.table or args.kind or args.item or args.limit or args.include
    if args.undo and (args.model or narrowed):
        parser.error("--undo takes a backup ID, not --model or a filter")
    if args.backups and (args.write or narrowed):
        parser.error("--backups only lists; it goes with --model at most")
    if not (args.undo or args.backups or args.model):
        parser.error("name the model, for example --model fec")
    try:
        sys.exit(run(args))
    except (mw.WritebackError, SettingsError, LedgerError) as e:
        print(f"{e}\nNothing written.")
        sys.exit(1)


if __name__ == "__main__":
    main()
