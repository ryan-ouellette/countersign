"""Write signed catalog entries into the catalog, make signed new metrics, or undo a write (Connectors C8d). A person's tool: it loads
no AI and can't sign, and only a person runs a real write. Only signed fields change; Countersign never sets a status and never deletes a
metric. When the catalog calls a new metric approved by itself, that is a problem to settle by hand, never an approval.

Usage (from the project root, with the virtual environment active):
    python scripts/apply_catalog.py                              # dry run against the newest saved read. Nothing is sent
    python scripts/apply_catalog.py --write                      # the same, then asks for the count, backs up and writes
    python scripts/apply_catalog.py --backups                    # what can be undone
    python scripts/apply_catalog.py --undo <backup ID>           # dry run of an undo; add --write to do it

    --item MET-0003         only this metric; repeatable. A new metric is named by its measure: "pbi:<model>:measure:<table>:<measure>"
    --limit 1               at most this many metrics
    --include MET-0004      add back a metric whose signed text was changed or undone in the catalog since it was written

Read the catalog first (scan_catalog.py --read --live) and again afterwards: the diff, and whether the catalog holds what was signed,
come from the newest saved read. Each metric is read right before its write, and refused alone when it moved. The writer bot's own
token (OPENMETADATA_WRITE_JWT in .env) is read only for --write. Backups are in backups/catalog/ (git-ignored);
governance/catalog_writes.jsonl records each write (IDs and hashes only). docs/catalog_writes.md explains all of it.

Exit code 0 when the dry run or the write finished; 1 when anything was refused, stopped or isn't known, or when a new metric was
called approved by the catalog.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from typing import Any

from countersign_core import catalog_default, catalog_openmetadata_write as shape, catalog_writes as cw, runtime
from countersign_core.catalog import config_for
from countersign_core.catalog_store import _when
from countersign_core.ledger import LedgerError
from countersign_core.project import Project
from countersign_core.settings import SettingsError, load_setting


def counted(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


class OpenMetadataTarget:
    """What catalog_writes.py needs from OpenMetadata. The client is loaded only here, for a real write."""

    def __init__(self, project: Project, catalog_key: str, **connection: Any):
        import openmetadata_write_api as api
        self._api, self._key = api, catalog_key
        self._config, self._answers = config_for(project), {}
        self._client = self._stops(lambda: api.connect(project, load_setting(project, "catalog"), **connection))

    def _stops(self, call):
        try:
            return call()
        except self._api.PartFailed as e:
            raise cw.TargetFailed(e.why) from None
        except self._api.ReadStopped as e:
            raise cw.TargetStopped(str(e)) from None

    def check(self) -> str | None:
        return self._stops(self._client.preflight)

    def read(self, metric: str) -> dict | None:
        answer = self._stops(lambda: self._client.metric(metric))
        self._answers[metric] = answer
        return None if answer is None else shape.metric_now(answer, self._config, self._key)

    def named(self, name: str) -> dict | None:
        answer = self._stops(lambda: self._client.metric_named(name))
        return None if answer is None else shape.metric_now(answer, self._config, self._key)

    def create(self, new: cw.NewMetric) -> dict:
        try:
            answer = self._stops(lambda: self._client.create(shape.create_body(new.fields)))
        except (shape.CannotPatch, self._api.WriteRefused, self._api.NotAllowedCall) as e:
            raise cw.TargetRefused(str(e)) from None
        except self._api.WriteUnknown as e:
            raise cw.TargetUnknown(str(e)) from None
        try:
            made = shape.metric_now(answer, self._config, self._key)
        except Exception:                                              # it was made: only the answer can't be read
            made = {}
        if not made.get("uid"):
            raise cw.TargetUnknown("OpenMetadata's answer couldn't be read")
        return made

    def write(self, metric: str, changes: list[cw.FieldChange], undo: bool) -> None:
        try:
            body = shape.patch(changes, self._client.paths, self._answers[metric], undo)
            self._stops(lambda: self._client.patch(metric, body, undo=undo))
        except (shape.CannotPatch, self._api.WriteRefused, self._api.NotAllowedCall) as e:
            raise cw.TargetRefused(str(e)) from None
        except self._api.WriteUnknown as e:
            raise cw.TargetUnknown(str(e)) from None


# ---------------------------------------------------------------- what the person reads

def _text(plan: cw.Plan, sign: str, value: str | None) -> None:
    for i, line in enumerate(plan.safe(value).split("\n")):
        print(f"    {sign if i == 0 or line else ' '} {line}".rstrip())


def show(plan: cw.Plan, write: bool, now: dt.datetime) -> None:
    what = f"Undo of {plan.undoes}" if plan.undo else "Catalog writes"
    print(f"{what} (adapter {plan.adapter}, catalog {plan.catalog_name or 'not named'})" + ("" if write else ": DRY RUN, nothing is sent"))
    if plan.catalog.run_id:
        finished = _when((plan.catalog.saved or {}).get("finished_at"))
        age = f", {(now - finished).total_seconds() / 3600:.1f} hours old" if finished else ""
        print(f"Read {plan.catalog.run_id}{age}")
    for m in plan.metrics:
        print(f"\n{m.label}        {m.saved.get('status') or 'no status'}, version {m.saved.get('version') or 'not known'}")
        for c in m.changes:
            print(f"  {c.attribute:<15} " + ("put back from the backup" if plan.undo else f"signed {m.signed_on}, from {c.origin}"))
            _text(plan, "-", c.before)
            _text(plan, "+", c.after)
    for n in plan.creates:
        print(f"\n{n.label}        a NEW metric, signed {n.signed_on}")
        for attribute, f in n.fields.items():
            print(f"  {attribute}")
            _text(plan, "+", f["value"])
        print(f"  near matches turned down: {'; '.join(n.turned_down) or 'none'}")
    if plan.left_out:
        print("\nLeft out:")
        for o in plan.left_out:
            print(f"  {o.label}: {o.reason.text}")
    if not plan.problems:
        why: dict[str, int] = {}
        for o in plan.left_out:
            why[o.reason.code] = why.get(o.reason.code, 0) + 1
        words = " (" + ", ".join(f"{n} {cw.LEFT_OUT_WORDS[c]}" for c, n in why.items()) + ")" if why else ""
        new = f"{counted(len(plan.creates), 'new metric')}"
        changed = f"{counted(len(plan.metrics), 'metric')}, {counted(plan.fields, 'field')}"
        print(f"\n{changed + '; ' + new if plan.creates and plan.metrics else new if plan.creates else changed}."
              + ("" if plan.undo else f" Already right: {counted(plan.already, 'field')}.") + f" Left out: {len(plan.left_out)}{words}."
              + (f" {plan.over_limit} more not in this run (--limit)." if plan.over_limit else ""))
        print("Status: Countersign never sets one. Workflow approval is up to the catalog.")
        if plan.creates:
            print("The catalog chooses a new metric's status. If it calls it approved, nobody signed that off.")
    for p in plan.problems:
        print(f"\nRefused: {p.text}")
    for p in plan.write_problems:
        print(f"\n{'Refused' if write else 'A write would be refused now'}: {p.text}")


def ask_count(count: int) -> bool:
    if not sys.stdin.isatty():
        print("Nothing sent: no one to confirm (stdin is not a terminal).")
        return False
    try:
        typed = input("Type the number of metrics to write them, or anything else to stop: ").strip()
    except EOFError:
        typed = ""
    if typed != str(count):
        print("That isn't the number of metrics. Nothing was sent.")
    return typed == str(count)


def _status_line(before: str | None, after: str | None, new_text: bool = False) -> str:
    if new_text:
        return _status_line(before, after) + f"; {catalog_default.UNAPPROVED_TEXT}"
    if before == after:
        return f"Status: {after or 'none'} (unchanged)"
    return f"Status: the catalog changed it from {before or 'none'} to {after or 'none'} by itself"


def print_endings(project: Project) -> None:
    """Whether a metric renamed in the catalog left a metric ending out of date in a model (C8c), by the newest saved read."""
    from countersign_core import pbi_links
    found = pbi_links.report(project)
    old = {m.key: m.endings.get(pbi_links.ENDING_OLD, 0) for m in found.models}
    if found.problem:
        print(f"Metric endings: not checked: {found.problem}")
    elif any(old.values()):
        for key, n in old.items():
            if n:
                print(f"Metric endings: {n} out of date in the model {key}. After the next read: python scripts\\apply_model.py --model {key}")
    else:
        print("Metric endings: none is out of date, by the newest read.")


def _show_made(plan: cw.Plan, d: cw.Done) -> None:
    line = f"{d.change.label}: {'created (no ID yet)' if d.result == cw.CREATED else d.result.replace('_', ' ')}."
    if d.versions[1] is not None:
        line += f" Version {d.versions[1]}."
    if d.statuses[1] is not None and not d.problem:
        line += f" Status: {d.statuses[1]}, given by the catalog."
    print(line + (f" ({d.why})" if d.why else ""))
    if d.problem:
        print(f"PROBLEM: {d.problem}. Countersign never sets a status: {catalog_default.NEXT}.")


def show_result(plan: cw.Plan, result: cw.Outcome) -> None:
    if result.warning:
        print(f"Note: {result.warning}")
    for d in result.done:
        if d.made:
            _show_made(plan, d)
            continue
        line = f"{d.change.label}: {'put back' if d.result == cw.UNDONE else d.result.replace('_', ' ')}."
        if d.versions[1] is not None:
            line += f" Version {d.versions[0]} -> {d.versions[1]}. {_status_line(*d.statuses, d.new_text)}"
        print(line + (f" ({d.why})" if d.why else ""))
    for note in result.notes:
        print(f"LOOK: {note}")
    if result.stopped:
        print(f"Stopped. {counted(len(result.not_reached), 'metric')} not reached. What is done stays done and is in "
              f"{plan.project.rel(plan.project.catalog_writes_log)}.")
    changed = [d for d in result.done if d.result in (cw.CREATED, cw.WRITTEN, cw.UNDONE, cw.NOT_KNOWN, cw.NOT_RIGHT)]
    if not changed:
        print("Nothing was written.")
        return
    waiting = [d.change.label.split(" ")[0] for d in changed if d.result == cw.WRITTEN and not d.made and d.change.saved.get("meaning") != "accepted"]
    if waiting:
        print(f"Submit for approval in the catalog by hand: {', '.join(waiting)}. Countersign never sets a status.")
    print_endings(plan.project)
    print("Read the catalog again: python scripts\\scan_catalog.py --read --live")
    if any(d.made for d in changed):
        print("Then, by hand on the new metric's page: its ID, its models and its owner. Its link is signed after the next read.")
    if result.backup_id and any(not d.made for d in changed):
        print(f"To undo this, after that read: python scripts\\apply_catalog.py --undo {result.backup_id} --write")


# ---------------------------------------------------------------- the command

def run(args: argparse.Namespace, project: Project, *, transport=None, env=None, clock=None, now: dt.datetime | None = None) -> int:
    if args.backups:
        found = cw.backups(project)
        for b in found:
            print(f"  {b.backup_id}  {b.line}")
        print(f"{counted(len(found), 'backup')} in {project.rel(project.catalog_backups_dir)}.")
        return 0
    filters = cw.Filters(tuple(args.item), args.limit)
    if args.undo:
        plan = cw.plan_undo(project, args.undo, filters, now=now)
    else:
        plan = cw.plan_write(project, filters, tuple(args.include), now=now)
    if args.write and transport is None and runtime.offline():
        plan.write_problems.append(cw.Reason("offline", f"offline mode is on ({runtime.offline_reason()})"))
    show(plan, args.write, now or dt.datetime.now(dt.timezone.utc))
    if not args.write:
        if not plan.problems:
            again = f" --undo {args.undo}" if args.undo else ""
            print("Nothing was sent." + (f" To write: python scripts/apply_catalog.py{again} --write" if plan.total else ""))
        return 1 if plan.problems else 0
    if plan.stops:
        cw.log_refusal(plan, (lambda: now) if now is not None else cw._now)
        print("Nothing was sent.")
        return 1
    if not plan.total:
        print("Nothing to write.")
        return 0
    if not ask_count(plan.total):
        return 1
    try:
        target = OpenMetadataTarget(project, plan.catalog.key, transport=transport, env=env, clock=clock, now=now, notify=print)
        result = cw.run(plan, plan.total, target, (lambda: now) if now is not None else cw._now)
    except (cw.TargetStopped, cw.TargetFailed) as e:                   # before the first metric: nothing was written
        print(f"{e}")
        print("Nothing was written.")
        return 1
    show_result(plan, result)
    return 0 if result.ok else 1


def positive(text: str) -> int:
    number = int(text)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def main(argv: list[str] | None = None, project: Project | None = None, **hooks: Any) -> int:
    """hooks: tests only (transport, env, clock, now)."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--write", action="store_true", help="Write after showing the diff; you type the count")
    parser.add_argument("--item", action="append", default=[], metavar="METRIC", help="Only this metric, by its ID; repeatable")
    parser.add_argument("--limit", type=positive, help="At most this many metrics")
    parser.add_argument("--include", action="append", default=[], metavar="METRIC",
                        help="Add back a metric whose signed text was changed or undone in the catalog since it was written; repeatable")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--backups", action="store_true", help="List what can be undone")
    mode.add_argument("--undo", metavar="BACKUP_ID", help="Put back what one write or undo replaced")
    args = parser.parse_args(argv)
    if args.undo and args.include:
        parser.error("--include goes with a write, not with --undo")
    if args.backups and (args.write or args.item or args.limit or args.include):
        parser.error("--backups only lists")
    try:
        return run(args, project or Project(), **hooks)
    except (cw.WritesError, SettingsError, LedgerError) as e:
        print(f"{e}\nNothing was written.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
