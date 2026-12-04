"""Scan the Power BI Service, read only (Connectors step C1a, R-073), and save the result in scans/service/.

The adapter comes only from governance/organization.yml (adapters.service_scanner); no option or environment
variable changes it. Built today: none (no scan) and fixture (a made-up tenant in fixtures/powerbi_service/,
no network). Microsoft's admin scanner APIs (powerbi_admin_api) come in step C1b.

The scan never reads data rows and never writes to Power BI. People's names and emails in it are classified
restricted, and nothing from it is sent to AI. Every count printed comes from the saved scan.

Usage (from the project root):
    python scripts/scan_service.py                   scan with the adapter in organization.yml
    python scripts/scan_service.py --dry-run         say what it would ask for; read and save nothing
    python scripts/scan_service.py --no-users        turn an option off for this run (also --no-lineage,
                                                     --no-datasource-details, --no-schema, --no-expressions)
    python scripts/scan_service.py --list            saved runs, newest first
    python scripts/scan_service.py --show RUN_ID     one saved run's summary
    python scripts/scan_service.py --if-configured   for the pipeline: with adapter none, say so and exit 0

Exit code 1 when the settings are invalid, no scan is configured (without --if-configured), or the scan is
incomplete.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from countersign_core import scan_store  # noqa: E402
from countersign_core import service_scan as scan  # noqa: E402
from countersign_core.project import Project  # noqa: E402
from countersign_core.settings import SettingsError, load_setting  # noqa: E402

TURN_OFF = {"no_lineage": "lineage", "no_datasource_details": "datasource_details", "no_schema": "dataset_schema",
            "no_expressions": "dataset_expressions", "no_users": "artifact_users"}
ADAPTER_LABEL = {"fixture": "fixture (a made-up tenant, no network)"}


def summary(saved: dict, project: Project) -> list[str]:
    batches = saved.get("batches") or []
    state = "complete" if saved.get("complete") is True else "INCOMPLETE"
    lines = [f"Run {saved['run_id']}: {len(batches)} batch{'' if len(batches) == 1 else 'es'}, {state}"
             f" ({saved['started_at']} to {saved['finished_at']})"]
    if saved.get("stand_in"):
        lines.append("Stand-in: the made-up fixture tenant, not a real Power BI tenant")
    lines.append(f"Scanned {scan.counts_line(saved['counts'])}")
    lines.append(f"People found: {saved['counts']['people']}, classified restricted (never sent to AI)")
    lines += scan.parts_lines(saved.get("parts") or {})
    for b in batches:
        if b.get("status") != scan.SUCCEEDED:
            lines.append(f"Failed batch of {b['workspaces']} workspaces: {b.get('reason', 'no reason recorded')}")
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="say what would be asked for; read and save nothing")
    for flag, option in TURN_OFF.items():
        parser.add_argument(f"--{flag.replace('_', '-')}", action="store_true", help=f"don't ask for {option} this run")
    parser.add_argument("--list", action="store_true", help="list saved runs, newest first")
    parser.add_argument("--show", metavar="RUN_ID", help="show one saved run")
    parser.add_argument("--if-configured", action="store_true",
                        help="with adapters.service_scanner none, say so and exit 0 (for run_pipeline.ps1)")
    args = parser.parse_args()
    project = Project()

    if args.list or args.show:
        try:
            if args.show:
                for line in summary(scan_store.load(project, args.show), project):
                    print(line)
                return 0
            found = scan_store.runs(project)
            if not found:
                print("No saved Service scans yet.")
            for run_id in found:
                saved = scan_store.load(project, run_id)
                missing = [p for p, i in (saved.get("parts") or {}).items() if i.get("status") != scan.PRESENT]
                print(f"{run_id}  {'complete' if saved.get('complete') is True else 'INCOMPLETE'}  "
                      f"{saved['counts']['workspaces']} workspaces  "
                      f"not present: {', '.join(missing) if missing else 'none'}")
            return 0
        except scan_store.ScanStoreError as e:
            print(e, file=sys.stderr)
            return 1

    try:
        adapter = load_setting(project, "adapters.service_scanner")
        block = load_setting(project, "service_scan")
        unclassified_as = load_setting(project, "sensitivity.unclassified_as")
    except SettingsError as e:
        print(f"Power BI Service scan stopped before anything was read.\n{e}", file=sys.stderr)
        return 1

    if adapter == "none":
        print("No Power BI Service scan is configured (adapters.service_scanner is none in "
              f"{project.rel(project.settings)}), so every Service rule shows \"not checked\".")
        return 0 if args.if_configured else 1

    options = {o: bool(block[o]) for o in scan.OPTIONS}
    for flag, option in TURN_OFF.items():
        if getattr(args, flag):
            options[option] = False                  # a run can turn an option off, never on
    filters = {f: bool(block[f]) for f in scan.WORKSPACE_FILTERS}
    label = ADAPTER_LABEL.get(adapter, adapter)

    if args.dry_run:
        on = [scan.API_OPTIONS[o] for o in scan.OPTIONS if options[o]]
        off = [scan.API_OPTIONS[o] for o in scan.OPTIONS if not options[o]]
        print(f"Dry run, adapter {label}: nothing will be read or saved.")
        print("It would ask, in order (the fixture answers these itself; no network):")
        print(f"  list workspaces          excludePersonalWorkspaces={str(filters['exclude_personal_workspaces']).lower()}, "
              f"excludeInActiveWorkspaces={str(filters['exclude_inactive_workspaces']).lower()}")
        print(f"  start a scan             once per {scan.BATCH_SIZE} workspaces; on: {', '.join(on) or 'none'}; "
              f"off: {', '.join(off) or 'none'}")
        print(f"  scan status              until {scan.SUCCEEDED}, at most {scan.DEADLINE_SECONDS // 60} minutes per batch")
        print("  scan result              once per batch")
        print(f"It would save to {project.rel(scan_store.scans_dir(project))}/ (git-ignored) and keep the newest "
              f"{block['keep_runs']} runs. Nothing is sent to AI.")
        return 0

    scanner = scan.scanner_for(project, adapter)
    print(f"Power BI Service scan, adapter {label}")
    try:
        result = scan.run_scan(scanner, options, filters, unclassified_as=unclassified_as)
    except scan.ScanStopped as e:
        print(f"Power BI Service scan stopped: {e}\nNothing was saved.", file=sys.stderr)
        return 1
    try:
        path = scan_store.save(project, result)
    except scan_store.ScanStoreError as e:
        print(f"Power BI Service scan finished but was not saved: {e}", file=sys.stderr)
        return 1
    saved = scan_store.load(project, result["run_id"])           # every count printed comes from the saved file
    for line in summary(saved, project):
        print(line)
    removed = scan_store.prune(project, block["keep_runs"])
    print(f"Saved {project.rel(path)} (git-ignored). Nothing was sent to AI."
          + (f" Removed {len(removed)} older run{'' if len(removed) == 1 else 's'} (keep_runs {block['keep_runs']})."
             if removed else ""))
    return 0 if saved.get("complete") is True else 1


if __name__ == "__main__":
    sys.exit(main())
