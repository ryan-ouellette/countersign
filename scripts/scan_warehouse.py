"""Read what a warehouse says about its own objects (lineage step L2, R-051): what exists, what each view reads, what wrote or loaded
each table (Snowflake), and which procedures could change one (SQL Server). Names, kinds and counts only: never a query's text, a view's or procedure's code, an error message or a row
(R-100). It reads made-up, recorded answers, and files that a warehouse's own admin exported. There is no code here, or anywhere in
Countersign, that connects to a warehouse: a live read is a later step, which only the owner will run.

Usage (from the project root):
    python scripts/scan_warehouse.py --read            read each warehouse in lineage.warehouses whose read.from is recorded, save the
                                                       read in the git-ignored scans/warehouse/, and print counts only
    python scripts/scan_warehouse.py --export-sql      what a warehouse's admin can run by hand instead, so that Countersign needs no login:
                                                       a note for the admin, how to save the results, and the SQL. Connects to nothing
    python scripts/scan_warehouse.py --import --where NAME
                                                       check the files the admin sent, in the git-ignored scans/warehouse_files/NAME/,
                                                       and save them as one dated read. The owner runs this, by hand; never in CI.
                                                       Needs read.from: saved. One bad file, and nothing is saved
    python scripts/scan_warehouse.py --dry-run         the exact statements a live read would send, the host and the limits.
                                                       Connects to nothing, and .env isn't opened
    python scripts/scan_warehouse.py --setup-sql       what the warehouse's admin runs once, so that Countersign's account can see
                                                       names and never rows
    python scripts/scan_warehouse.py --counts          tables built by dbt, by other recorded SQL, from files and from shares, and those
                                                       with nothing recorded, for each warehouse. Numbers, dates and fixed words only,
                                                       never a name, so it can be passed on. Saves nothing
    python scripts/scan_warehouse.py --list            saved reads, newest first
        --where NAME                                   one warehouse, by its name in settings (not with --list)
        --if-configured                                for the pipeline: nothing to read exits 0

Exit code 1 when the settings are invalid, nothing is configured (without --if-configured), or an answer can't be read or saved. A
part that was refused or cut off isn't an error (0): it is said, and every table that needs it is "couldn't check".
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from countersign_core import (lineage_outside, lineage_readers, lineage_rules, runtime, scan_store, warehouse, warehouse_files,  # noqa: E402
                              warehouse_sql, warehouse_store)
from countersign_core.project import Project  # noqa: E402
from countersign_core.service_scan import identity_patterns_for  # noqa: E402
from countersign_core.settings import SettingsError, load_setting  # noqa: E402

HEADER = "Warehouse reads (names, kinds and counts only; no network, nothing sent to AI or the ledger)"


def _plural(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"


def summary(label: str, read: warehouse.WarehouseRead) -> list[str]:
    """What one read holds. The middle lines, facts(), name nothing."""
    snow = read.reader == "snowflake"
    shares = f", of which {_plural(read.counts()['shares'], 'share')}" if snow else ""
    return [f"{label} ({warehouse.READER_NAMES[read.reader]}, {read.mark()}{f', {read.window_line()}' if snow else ''}): "
            f"{_plural(len(read.databases), 'database')}{shares}, {'complete' if read.complete else 'not complete'}",
            *facts(read), *(f"  Not checked: {problem}" for problem in read.problems()), *([f"  {read.caution()}"] if read.caution() else [])]


def facts(read: warehouse.WarehouseRead) -> list[str]:
    """Numbers and fixed words only."""
    c = read.counts()
    if read.reader == "snowflake":
        return [f"  Objects: {_plural(c['tables'], 'table')}, {_plural(c['views'], 'view')}, {_plural(c['dynamic_tables'], 'dynamic table')}, "
                f"{_plural(c['external_tables'], 'external table')}, {_plural(c['others'], 'other')}",
                f"  What it reads is recorded for {c['views_with_reads']} of {c['views'] + c['dynamic_tables']} views and dynamic tables",
                f"  In the history: {_plural(c['tables_written'], 'table')} written, {_plural(c['tables_loaded'], 'table')} loaded from "
                f"{_plural(c['stages'], 'stage')}"]
    return [f"  Objects: {_plural(c['tables'], 'table')}, {_plural(c['views'], 'view')}, {_plural(c['functions'], 'function')}, "
            f"{_plural(c['synonyms'], 'synonym')}",
            f"  What it reads is recorded for {c['views_and_functions_with_reads']} of {c['views'] + c['functions']} views and functions",
            f"  Possible builders: {read.procedures_line()}" + ("" if read.how == warehouse.EXPORTED else       # a 0 would look like an answer
            f". Tables a procedure's code changes: {c['tables_a_procedure_changes']}. That one ran isn't recorded")]


def read(project: Project, entries: list[dict], if_configured: bool, keep: int) -> int:
    print(HEADER)
    done = failed = 0
    person = identity_patterns_for(project).found_in
    for entry in entries:
        if entry["read"]["from"] != "recorded":
            print(f"{entry['label']}: skipped: its settings ask for a saved read, which --import makes from an admin's export. A live read isn't "
                  "built yet")
            continue
        try:
            with warehouse_store.lock(project):
                found = warehouse.recorded(entry, lambda rel: lineage_readers.read_json(project, rel), person)
                saved = warehouse_store.save(project, warehouse_store.record_of(entry["name"], found, stand_in=True))
                warehouse_store.prune(project, keep)
        except (lineage_readers.RecordProblem, ValueError, scan_store.ScanStoreError) as e:
            print(f"{entry['label']}: not read: {e}")
            failed += 1
            continue
        print("\n".join(summary(entry["label"], found)))
        print(f"  Saved: {project.rel(saved)}")
        done += 1
    if not done and not failed:
        print("Nothing to read")
    return 1 if failed or not (done or if_configured) else 0


def import_files(project: Project, entry: dict, listed: list[dict], keep: int) -> int:
    """One warehouse's exported files, checked and saved as one read. Prints numbers and fixed words, never what a file holds."""
    print(HEADER)
    if entry["read"]["from"] != "saved":
        print(f"{entry['label']}: not imported: its settings read made-up answers. Set read.from to saved first, or the import wouldn't be used")
        return 1
    folder = project.root / warehouse_files.FILES_DIR / entry["name"]
    if not scan_store.is_git_ignored(project, folder / "x.csv"):
        print(f"{entry['label']}: not imported: {project.rel(folder)} is not git-ignored, and the files name an organization's tables. "
              "Add scans/ to .gitignore")
        return 1
    others = [w for w in listed if w["reader"] != "none" and w["name"] != entry["name"]]
    try:
        found, files = warehouse_files.read(folder, entry, others, identity_patterns_for(project).found_in)
        with warehouse_store.lock(project):
            newest = warehouse_store.latest_for(project, entry["reader"], entry["name"])
            if warehouse_store.newer_than(newest, found):
                was = warehouse.moment(newest["read"].get("newest") or newest["read"]["read_at"])
                print(f"{entry['label']}: not imported: this export is older than the read that is already saved ({found.mark()}; the saved "
                      f"one is of {was:%Y-%m-%d %H:%M} UTC)")
                return 1
            record = warehouse_store.record_of(entry["name"], found, stand_in=False)
            if newest is not None and newest.get("content_fingerprint") == record["content_fingerprint"]:
                print(f"{entry['label']}: these files are already imported ({found.mark()}). Nothing to save")
                return 0
            saved = warehouse_store.save(project, record)
            warehouse_store.prune(project, keep)
    except (warehouse_files.FileProblem, scan_store.ScanStoreError) as e:
        print(f"{entry['label']}: not imported, and nothing was saved: {e}")
        return 1
    print("\n".join(summary(entry["label"], found)))
    print(f"  Files: {files} checked. Saved: {project.rel(saved)}")
    _, old = warehouse_store.usable(record, entry["read"]["max_age_hours"], found.databases)
    if old:
        print(f"  Lineage won't use it: {old}")
    print(f"  You can delete the files in {project.rel(folder)} now. Countersign never deletes them")
    return 0


def export_sql(entries: list[dict]) -> int:
    print("\n\n\n".join(warehouse_sql.export_script(entry) for entry in entries))
    return 0


def counts(project: Project, where: str | None) -> int:
    """Every warehouse in settings, with a reader or not. A warehouse is called by its place in settings, never by its name."""
    try:
        report = lineage_rules.run(project)
        built = report.built or lineage_readers.build(project)
    except SettingsError:                            # its text can quote a setting
        print("Settings problem, nothing counted: python scripts/check_settings.py says what")
        return 1
    if built.builder is None:
        print("Not checked: lineage.enabled is false")
        return 1
    print("Tables built outside dbt (numbers, dates and fixed words only)")
    for one, wh in zip(lineage_outside.count(built, report.scanned), built.builder.warehouses):
        if where in (None, wh.name):
            print("\n".join(one.lines(names=False) + [line for line in (facts(wh.read) if wh.read is not None else [])
                                                           if not (one.procedures and one.procedures in line)]))
    return 0


def dry_run(entries: list[dict]) -> int:
    print("Dry run: nothing is sent, no connection is made and .env isn't opened. A live read isn't built yet")
    for entry in entries:
        settings = entry["read"]
        print(f"\n{entry['label']} ({warehouse.READER_NAMES[entry['reader']]})")
        print(f"  Host: {settings['address'] or 'none in settings, so a live read would be refused'}")
        print(f"  Databases: {', '.join(settings['databases'])}")
        print(f"  Key in .env: {settings['secret'] or 'none in settings, so a live read would be refused'}")
        print(f"  Limits: {settings['max_rows']} rows for each statement (one more is asked for, so that a cut-off answer is noticed), "
              + (f"{settings['max_procedures']} procedures" if entry["reader"] == "sqlserver" else f"{settings['history_days']} days of history"))
        if entry["reader"] == "snowflake":
            print(f"  Through: {'the views its admin made' if settings['through'] == 'views' else 'the system views themselves'}")
            for what in ("warehouse", "role"):
                print(f"  {what.capitalize()}: {settings[what] or 'none in settings, so a live read would be refused'}")
        for statement in warehouse_sql.statements_for(entry["reader"], settings.get("through")).values():
            how = "once" if statement.each == "account" else f"once for each {statement.each}"
            print(f"\n-- {statement.part}: {how}\n{statement.text};")
    return 0


def setup_sql(entries: list[dict]) -> int:
    for entry in entries:
        print(f"-- {entry['label']}: for its admin" + (f", in {', '.join(entry['read']['databases'])}" if entry["reader"] == "sqlserver" else ""))
        if entry["read"].get("through") == "account_usage":
            print("-- Settings say through: account_usage. These views are the safer choice: change it to views once they are there")
        print(warehouse_sql.GRANTS[entry["reader"]])
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--read", action="store_true", help="read the recorded answers, save them and print counts")
    what.add_argument("--dry-run", action="store_true", help="print the exact statements, host and limits; connect to nothing")
    what.add_argument("--setup-sql", action="store_true", help="print what the warehouse's admin runs once")
    what.add_argument("--export-sql", action="store_true", help="print what the warehouse's admin can run by hand and send as files")
    what.add_argument("--import", dest="import_files", action="store_true", help="check and save the files an admin sent (with --where)")
    what.add_argument("--counts", action="store_true", help="tables built outside dbt, in numbers and fixed words only")
    what.add_argument("--list", action="store_true", help="saved reads, newest first")
    parser.add_argument("--where", metavar="NAME", help="only the warehouse with this name in settings")
    parser.add_argument("--if-configured", action="store_true", help="for the pipeline: nothing to read exits 0")
    args = parser.parse_args()
    project = Project()
    if args.list:
        if args.where:
            parser.error("--where goes with --read, --dry-run, --setup-sql, --export-sql, --import or --counts")
        found = warehouse_store.runs(project)
        print("\n".join(found) if found else "No saved warehouse reads yet: python scripts/scan_warehouse.py --read")
        sys.exit(0)
    if args.import_files and not args.where:
        parser.error("--import needs --where NAME: one warehouse at a time")
    if args.import_files and runtime.in_ci():
        print("Not imported: this is CI, and only the owner imports files, by hand")
        sys.exit(1)
    try:
        listed, keep = load_setting(project, "lineage.warehouses"), load_setting(project, "lineage.keep_runs")
    except SettingsError as e:
        print("Settings problem, nothing counted: python scripts/check_settings.py says what" if args.counts else
              f"Settings problem, nothing read:\n{e}")
        sys.exit(1)
    if args.counts and any(args.where in (None, w["name"]) for w in listed):
        sys.exit(counts(project, args.where))
    entries = [w for w in listed if w["reader"] != "none" and args.where in (None, w["name"])]
    if not entries:
        print(f"No warehouse named {args.where} has a reader in lineage.warehouses" if args.where else
              "No warehouse in lineage.warehouses has a reader (reader: none)")
        sys.exit(0 if args.if_configured and not args.where else 1)
    if args.import_files:
        sys.exit(import_files(project, entries[0], listed, keep))
    sys.exit(read(project, entries, args.if_configured, keep) if args.read else dry_run(entries) if args.dry_run
             else export_sql(entries) if args.export_sql else setup_sql(entries))


if __name__ == "__main__":
    main()
