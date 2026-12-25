"""Scan the Power BI Service, read only (Connectors steps C1a and C1b, R-073), and save the result in scans/service/.

The adapter comes only from governance/organization.yml (adapters.service_scanner); no option or environment
variable changes it. Built: none (no scan), fixture (a made-up tenant in fixtures/powerbi_service/, no network) and
powerbi_admin_api (Microsoft's admin scanner APIs, through scripts/powerbi_admin_api.py).

A real tenant is reached only when all of these are true: the adapter is powerbi_admin_api, offline mode is off
(never in CI), the three POWERBI_ keys are in .env, and you run this yourself with --live. Without --live the real
adapter only does a dry run. The pipeline (--if-configured) never scans a real tenant.

The scan never reads data rows and never writes to Power BI. People's names and emails in it are classified
restricted, and nothing from it is sent to AI. Every count printed comes from the saved scan.

Usage (from the project root):
    python scripts/scan_service.py                   scan with the adapter in organization.yml
    python scripts/scan_service.py --live            the real adapter: scan the tenant (needed on every real run)
    python scripts/scan_service.py --dry-run         say what it would call; call, read and save nothing
    python scripts/scan_service.py --changed         scan only the workspaces that changed since the newest saved
                                                     scan of this tenant, and merge them into it (C2); a full scan
                                                     instead, with the reason, when that can't be done safely
    python scripts/scan_service.py --no-users        turn an option off for this run (also --no-lineage,
                                                     --no-datasource-details, --no-schema, --no-expressions)
    python scripts/scan_service.py --list            saved runs, newest first
    python scripts/scan_service.py --show RUN_ID     one saved run's summary
    python scripts/scan_service.py --identities      people inside text in the newest real-tenant scan (or name a
                                                     RUN_ID): counts and field paths only, never a value
    python scripts/scan_service.py --compare-fixture the newest real-tenant scan's shape against the fixture (or name
                                                     a RUN_ID): field paths, types and counts only, never a value
    python scripts/scan_service.py --rules           the Service rules (C3) on the newest saved scan of the configured
                                                     adapter (or name a RUN_ID): counts, then findings, never a person.
                                                     --where adds each finding's path in the saved scan; with
                                                     --expect-fixture a fixture scan is compared with the fixture's
                                                     expected results (exit 3 on a difference). The rules on the
                                                     tenant capture (C4b: tenant settings, connections, gateways,
                                                     capacities, pipelines, apps) judge the newest saved capture of the
                                                     same adapter. --rules --tenant-run RUN_ID shows only those rules,
                                                     on that capture, as of its own time: no Service rule on a scan is
                                                     run, and workspaces are looked up only in a saved scan of the same
                                                     tenant (the one nearest the capture), so a fixture scan and a real
                                                     capture are never mixed
    python scripts/scan_service.py --if-configured   for the pipeline: with adapter none, say so and exit 0; with
                                                     the real adapter, say it runs only by hand and exit 0

The tenant capture (Connectors C4b), on its own, never inside a scan; saved in scans/tenant/ (git-ignored):
    python scripts/scan_service.py --tenant --dry-run        the calls a real capture would make; none made
    python scripts/scan_service.py --tenant --live           capture the real tenant: tenant settings, connections and
                                                             gateways shared with the scanner, capacities, pipelines,
                                                             apps and app users (needed on every real run)
    python scripts/scan_service.py --tenant                  with the fixture adapter: capture the made-up tenant
    python scripts/scan_service.py --tenant --list           saved captures, newest first (--show RUN_ID: one of them)
    python scripts/scan_service.py --tenant --compare-fixture [RUN_ID]
                                                             a capture's shape against the fixture: field paths, types
                                                             and counts only, never a value
    python scripts/scan_service.py --tenant --setting-names [RUN_ID]
                                                             Microsoft's setting catalogue in a capture: names, titles,
                                                             groups, property names and types; never state or a value
    python scripts/scan_service.py --tenant --set-baseline [RUN_ID]
                                                             make a real capture's tenant settings the baseline (R-070):
                                                             scans/tenant/baseline.json, git-ignored; the newest real
                                                             capture with its tenant settings present by default
The activity capture (lineage step L1), on its own; counts only, saved in scans/activity/ (git-ignored):
    python scripts/scan_service.py --activity --dry-run          the calls a real capture would make; none made
    python scripts/scan_service.py --activity --live [--days 28] read the real tenant's activity log and keep daily counts
                                                             by item and activity (needed on every real run); people
                                                             are never read or saved. --days: 1 to 28, today included
    python scripts/scan_service.py --activity                with the fixture adapter: read the made-up log
    python scripts/scan_service.py --activity --list         saved captures, newest first (--show RUN_ID: one of them)
    python scripts/scan_service.py --activity --activity-names [RUN_ID]
                                                             Microsoft's activity names in a capture, with counts
    python scripts/scan_service.py --activity --compare-fixture [RUN_ID]
                                                             the answers' shape against the recorded one: field names
                                                             and types only, never a value
    python scripts/scan_service.py --activity --if-configured    for the pipeline: never reaches a real tenant
A capture's RUN_ID may be given whole or as its last six characters (for example a6a1a0).
    python scripts/scan_service.py --tenant --if-configured  for the pipeline: never reaches a real tenant

Exit code 1 when the settings are invalid, no scan is configured (without --if-configured), the scan stopped, or
the scan is incomplete.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Mapping

sys.path.insert(0, str(Path(__file__).resolve().parent))
from countersign_core import activity_capture  # noqa: E402
from countersign_core import scan_changed  # noqa: E402
from countersign_core import scan_store  # noqa: E402
from countersign_core import service_scan as scan  # noqa: E402
from countersign_core import tenant_capture  # noqa: E402
from countersign_core.project import Project  # noqa: E402
from countersign_core.settings import SettingsError, load_setting  # noqa: E402

TURN_OFF = {"no_lineage": "lineage", "no_datasource_details": "datasource_details", "no_schema": "dataset_schema",
            "no_expressions": "dataset_expressions", "no_users": "artifact_users"}
ADAPTER_LABEL = {"fixture": "fixture (a made-up tenant, no network)",
                 "powerbi_admin_api": "powerbi_admin_api (real tenant, read only)"}
REAL = "powerbi_admin_api"


def summary(saved: dict, project: Project) -> list[str]:
    batches = saved.get("batches") or []
    state = "complete" if saved.get("complete") is True else "INCOMPLETE"
    lines = [f"Run {saved['run_id']}: {len(batches)} batch{'' if len(batches) == 1 else 'es'}, {state}"
             f" ({saved['started_at']} to {saved['finished_at']})"]
    lines.append(f"Kind: {scan_changed.kind_line(saved)}")
    changes = scan_changed.changes_line(saved)
    if changes:
        lines.append(changes)
    lines += scan_changed.stale_lines(saved)
    if saved.get("stand_in"):
        lines.append("Stand-in: the made-up fixture tenant, not a real Power BI tenant")
    missing = int(saved.get("missing_workspaces") or 0)
    if missing:
        lines.append(f"Missing: {missing} workspace{'' if missing == 1 else 's'} weren't scanned, so every Service "
                     "rule on this scan shows \"not checked\"")
    lines.append(f"Scanned {scan.counts_line(saved['counts'])}")
    lines.append(f"People found: {saved['counts']['people']}, classified restricted (never sent to AI)")
    lines.append(text_identity_summary(saved, project))
    lines += scan.parts_lines(saved.get("parts") or {})
    for b in batches:
        if b.get("status") != scan.SUCCEEDED:
            label = f"batch {b['batch']}" if b.get("batch") else "batch"
            lines.append(f"Failed {label} of {b['workspaces']} workspaces: {b.get('reason', 'no reason recorded')}")
    counts = (saved.get("calls") or {}).get("counts") or {}
    if counts and saved.get("adapter") == REAL:
        lines.append("Calls this run: " + ", ".join(f"{k} {v}" for k, v in counts.items())
                     + " (all inside Microsoft's hourly limits)")
    return lines


def text_identity_summary(saved: dict, project: Project) -> str:
    """Values with a person inside their text, worked out now from the saved result with today's patterns (C1c), so
    a scan saved earlier is covered too. Field paths only, never a value."""
    try:
        patterns = scan.identity_patterns_for(project)
    except SettingsError as e:
        return (f"Values with a person inside text: not checked ({e.problems[0] if e.problems else e}); "
                "fix service_scan.identity_patterns in organization.yml")
    return scan.text_identity_line(scan.text_identities(saved.get("result") or {}, patterns))


def identities_report(project: Project, run_id: str | None) -> list[str]:
    """--identities: what today's patterns find in a saved scan, for checking a real tenant's scan by hand. Prints
    counts, Microsoft's field paths, pattern names and data source types only: never a value, never a name. With no
    run ID, the newest real-tenant scan (the pipeline saves a fixture scan on every run), else the newest scan."""
    found_runs = scan_store.runs(project)
    if run_id is None:
        real = [r for r in found_runs if f"-{REAL}-" in r]
        run_id = (real or found_runs or [None])[0]
    if run_id is None:
        return ["No saved Service scans yet: run python scripts/scan_service.py first."]
    saved = scan_store.load(project, run_id)
    patterns = scan.identity_patterns_for(project)
    result = saved.get("result") or {}
    kind = "real tenant" if saved.get("adapter") == REAL else "stand-in" if saved.get("stand_in") else "saved"
    lines = [f"Run {saved.get('run_id', run_id)} ({saved.get('adapter')}, {kind}), checked with today's patterns: "
             + ", ".join(patterns.names)]
    lines.append(f"People found: {saved.get('counts', {}).get('people', 0)}, classified restricted (never sent to AI)")
    found = scan.text_identities(result, patterns)
    lines.append(f"Values with a person inside text: {len(found)}"
                 + (", all classified restricted" if found else ""))
    by_path: dict[str, list] = {}
    for path, names in found:
        entry = by_path.setdefault(scan.shown_path(path), [0, set()])
        entry[0] += 1
        entry[1].update(names)
    width = max((len(p) for p in by_path), default=0)
    for path, (n, names) in by_path.items():
        lines.append(f"  {path.ljust(width)}  {n}  ({', '.join(sorted(names))})")
    types = sorted({str(d.get("datasourceType")) for d in result.get("datasourceInstances") or []
                    if any(patterns.found_in(t) for t in _texts(d))
                    and scan.shown_path(str(d.get("datasourceType"))) == str(d.get("datasourceType"))})
    if types:
        lines.append(f"Data source types with a person inside text: {', '.join(types)}")
    unrestricted = sum(1 for _, text, level in scan.pieces(result, "confidential", patterns)
                       if level != scan.RESTRICTED and patterns.found_in(text))
    lines.append(f"Values that match a pattern but are not restricted: {unrestricted}")
    lines.append("No value was printed.")
    return lines


def compare_report(project: Project, run_id: str | None) -> tuple[list[str], int]:
    """--compare-fixture (Connectors C2, Part A): a saved scan's shape against the fixture tenant and the recorded
    responses. Prints only words from fixtures/powerbi_service/field_names.json, fixed labels, type words and counts
    (countersign_core/scan_shape.py), plus the run ID and adapter. With no run ID, the newest real-tenant scan."""
    from countersign_core import scan_shape
    found_runs = scan_store.runs(project)
    if run_id is None:
        run_id = next((r for r in found_runs if f"-{REAL}-" in r), None)
        if run_id is None:
            return ["No saved real-tenant scan to compare: run python scripts/scan_service.py --live first "
                    "(docs/setup/powerbi-trial-tenant.md)."], 1
    saved = scan_store.load(project, run_id)
    vocabulary = scan_shape.load_vocabulary(project.root)
    fixture_file = project.root / scan.FIXTURE_DIR / "scan_result.json"
    fixture = json.loads(fixture_file.read_text(encoding="utf-8"))
    kind = "real tenant" if saved.get("adapter") == REAL else "stand-in" if saved.get("stand_in") else "saved"
    lines = [f"Structure check: run {saved.get('run_id', run_id)} ({saved.get('adapter')}, {kind}) against "
             f"{project.rel(fixture_file)}",
             "Field paths, types and counts only. No value, name or ID is printed; a key that isn't in "
             f"{scan_shape.VOCABULARY_FILE.as_posix()} shows as {scan_shape.UNLISTED}.", ""]
    lines += scan_shape.compare_lines(scan_shape.shape(saved.get("result") or {}, vocabulary),
                                      scan_shape.shape(fixture, vocabulary))
    lines += ["", f"Responses against {scan_shape.RESPONSES_FILE.as_posix()}:"]
    lines += scan_shape.responses_lines(saved, project.root, vocabulary)
    lines += ["", "No value was printed."]
    return lines, 0


def _texts(node) -> list[str]:
    if isinstance(node, dict):
        return [t for v in node.values() for t in _texts(v)]
    if isinstance(node, list):
        return [t for v in node for t in _texts(v)]
    return [node] if isinstance(node, str) else []


def _recent_saved(project: Project) -> list[dict]:
    """Saved real-tenant scans, tenant captures (C4b) and activity captures (L1), newest first, for the call budget (only
    their call times are read)."""
    found = []
    for where in (scan_store.SCANS_DIR, scan_store.TENANT_DIR, scan_store.ACTIVITY_DIR):
        for run_id in scan_store.runs(project, where)[:20]:
            if f"-{REAL}-" in run_id:
                try:
                    found.append(scan_store.load(project, run_id, where))
                except scan_store.ScanStoreError:
                    continue
    return found


def saved_of(project: Project, adapter: str) -> list[dict]:
    """This adapter's saved scans, newest first, for finding the base of a changed-only run (unreadable ones left out)."""
    found = []
    for run_id in scan_store.runs(project):
        if f"-{adapter}-" not in run_id:
            continue
        try:
            found.append(scan_store.load(project, run_id))
        except scan_store.ScanStoreError:
            continue
    return found


def changed_dry_run_plan(project: Project, adapter: str, options: dict, filters: dict, every: int) -> dict:
    """What --changed would do, judged by this computer's clock (the real run uses Microsoft's): kind (changed, full
    or wait), reason, since and base, for the dry run's call list. The tenant is checked only when the run signs in,
    so the newest usable scan of this adapter stands in for the base here."""
    saved = saved_of(project, adapter)
    base = next((s for s in saved if scan_changed.unusable_because(s, adapter, s.get("tenant_key")) is None), None)
    d = scan_changed.decide(base, scan_changed.options_record(options, filters), every, scan.utc_now())
    return {"kind": d.kind, "reason": d.reason, "since": d.since,
            "base": (f"{base['run_id']} (started {base['server_started_at']} by Microsoft's clock)"
                     if base is not None else None)}


def rules_command(project: Project, run_id: str | None, *, where: bool, expect: bool, pipeline: bool,
                  now: dt.datetime | None = None, tenant_run: str | None = None) -> int:
    """--rules (Connectors C3, C4b): the Service rules on a saved scan and the tenant settings rules on a saved tenant
    capture. Reads only, saves nothing, sends nothing to AI, writes nothing to the ledger. Exit 0 when the rules ran
    (findings aren't errors), 1 when the rulebook, the scan or the capture can't be read, 3 when --expect-fixture finds
    a difference from the fixture's expected results."""
    from countersign_core import service_rules
    try:
        adapter = load_setting(project, "adapters.service_scanner")
        if pipeline and adapter == REAL and not run_id:
            print("Service rules on a real tenant run only by hand: python scripts/scan_service.py --rules. "
                  "The pipeline never reads a real scan or capture.")
            return 0
        report = service_rules.run(project, run_id, now=now, tenant_run=tenant_run)
    except SettingsError as e:
        print(f"Service rules not run: the rulebook can't be read.\n{e}", file=sys.stderr)
        return 1
    except scan_store.ScanStoreError as e:
        print(f"Service rules not run: {e}", file=sys.stderr)
        return 1
    for line in service_rules.report_lines(report, where=where):
        print(line)
    if not expect:
        return 0
    saved = scan_store.load(project, report.run_id) if report.run_id else None
    capture = (tenant_capture.load(project, report.tenant.run_id)
               if report.tenant is not None and report.tenant.run_id else None)
    if not service_rules.matches_fixture_defaults(saved) or not service_rules.capture_matches_fixture_defaults(capture):
        print("Expected results not compared: they are for a fixture scan with every option on and the default "
              "workspace filters, and a fixture tenant capture with every part asked for.")
        return 0
    found = service_rules.differences(report, service_rules.load_expected(project.root))
    if found:
        print(f"\nThe Service rules gave {len(found)} result(s) different from "
              f"{service_rules.EXPECTED_FILE.as_posix()}: the rules or the fixture changed.", file=sys.stderr)
        for line in found:
            print(f"  {line}", file=sys.stderr)
        return 3
    print(f"Results match {service_rules.EXPECTED_FILE.as_posix()} (findings on the made-up tenant are expected).")
    return 0


def main(argv: list[str] | None = None, *, transport=None, env: Mapping[str, str] | None = None,
         clock: scan.Clock | None = None) -> int:
    """transport, env and clock exist for tests only (a fake transport, fake keys, a simulated clock); the
    command line can't set them."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="say what would be called; call, read and save nothing")
    parser.add_argument("--live", action="store_true", help="with powerbi_admin_api: really scan the tenant")
    parser.add_argument("--changed", action="store_true",
                        help="scan only what changed since the newest saved scan of this tenant, and merge it in")
    for flag, option in TURN_OFF.items():
        parser.add_argument(f"--{flag.replace('_', '-')}", action="store_true", help=f"don't ask for {option} this run")
    parser.add_argument("--list", action="store_true", help="list saved runs, newest first")
    parser.add_argument("--show", metavar="RUN_ID", help="show one saved run")
    parser.add_argument("--identities", nargs="?", const="", metavar="RUN_ID",
                        help="what today's identity patterns find in a saved scan (the newest real-tenant one by "
                             "default): counts and field paths, never a value")
    parser.add_argument("--compare-fixture", nargs="?", const="", metavar="RUN_ID",
                        help="a saved scan's shape (the newest real-tenant one by default) against the fixture: field "
                             "paths, types and counts, never a value")
    parser.add_argument("--rules", nargs="?", const="", metavar="RUN_ID",
                        help="run the Service rules on the newest saved scan of the configured adapter (or name a "
                             "RUN_ID): counts, then findings; never a person")
    parser.add_argument("--tenant-run", metavar="RUN_ID",
                        help="with --rules: only the rules on this saved tenant capture (whole run ID or its last six "
                             "characters), as of the capture's own time; no Service rule on a scan is run, and "
                             "workspaces are looked up only in the same tenant's saved scan nearest the capture")
    parser.add_argument("--where", action="store_true",
                        help="with --rules: add each finding's path in the saved scan, to look it up yourself")
    parser.add_argument("--expect-fixture", action="store_true",
                        help="with --rules: on a fixture scan, compare with the fixture's expected results; exit 3 on a "
                             "difference")
    parser.add_argument("--if-configured", action="store_true",
                        help="for run_pipeline.ps1: never scans a real tenant; with none, exit 0")
    parser.add_argument("--tenant", action="store_true",
                        help="the tenant capture (C4b) instead of a scan: tenant settings, connections, gateways, "
                             "capacities, pipelines, apps; saved in scans/tenant/")
    parser.add_argument("--set-baseline", nargs="?", const="", metavar="RUN_ID",
                        help="with --tenant: make a real capture's tenant settings the baseline for "
                             "service.tenant.baseline (R-070); saved in scans/tenant/baseline.json (git-ignored)")
    parser.add_argument("--setting-names", nargs="?", const="", metavar="RUN_ID",
                        help="with --tenant: Microsoft's setting catalogue in a capture (names, titles, groups, property "
                             "names and types); never state, scope, groups or values")
    parser.add_argument("--activity", action="store_true",
                        help="the activity capture (L1) instead of a scan: how often each item was used, counts only; "
                             "saved in scans/activity/")
    parser.add_argument("--days", type=int, metavar="N",
                        help="with --activity: UTC days to read, today included, 1 to 28 (activity_capture.days otherwise)")
    parser.add_argument("--activity-names", nargs="?", const="", metavar="RUN_ID",
                        help="with --activity: Microsoft's activity names in a capture, with counts")
    args = parser.parse_args(argv)
    project = Project()

    if args.activity:
        return activity_command(project, args, transport=transport, env=env, clock=clock)
    if args.days is not None or args.activity_names is not None:
        print("--days and --activity-names go with --activity.", file=sys.stderr)
        return 1
    if args.tenant:
        return tenant_command(project, args, transport=transport, env=env, clock=clock)
    if args.setting_names is not None or args.set_baseline is not None:
        print("--setting-names and --set-baseline go with --tenant.", file=sys.stderr)
        return 1

    if args.rules is not None:
        if args.tenant_run and (args.rules or args.expect_fixture):
            print("--tenant-run shows only the rules on a tenant capture: it can't be used with a scan RUN_ID after "
                  "--rules or with --expect-fixture.", file=sys.stderr)
            return 1
        return rules_command(project, args.rules or None, where=args.where, expect=args.expect_fixture,
                             pipeline=args.if_configured, tenant_run=args.tenant_run)
    if args.where or args.expect_fixture or args.tenant_run:
        print("--where, --expect-fixture and --tenant-run go with --rules.", file=sys.stderr)
        return 1

    if args.identities is not None:
        try:
            for line in identities_report(project, args.identities or None):
                print(line)
            return 0
        except (scan_store.ScanStoreError, SettingsError) as e:
            print(e, file=sys.stderr)
            return 1

    if args.compare_fixture is not None:
        from countersign_core.scan_shape import VocabularyError
        try:
            lines, code = compare_report(project, args.compare_fixture or None)
        except (scan_store.ScanStoreError, VocabularyError) as e:
            print(e, file=sys.stderr)
            return 1
        for line in lines:
            print(line)
        return code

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
        patterns = scan.identity_patterns_for(project)         # a broken pattern stops the scan before anything is read
    except SettingsError as e:
        print(f"Power BI Service scan stopped before anything was read.\n{e}", file=sys.stderr)
        return 1

    if adapter == "none":
        print("No Power BI Service scan is configured (adapters.service_scanner is none in "
              f"{project.rel(project.settings)}), so every Service rule shows \"not checked\".")
        return 0 if args.if_configured else 1

    turned_off = [f"--{flag.replace('_', '-')}" for flag in TURN_OFF if getattr(args, flag)]
    if args.changed and turned_off:
        print(f"--changed can't be used with {', '.join(turned_off)}: a changed-only run merges into the last scan, "
              "so it must ask for the same options. Run a full scan with those flags instead.", file=sys.stderr)
        return 1
    options = {o: bool(block[o]) for o in scan.OPTIONS}
    for flag, option in TURN_OFF.items():
        if getattr(args, flag):
            options[option] = False                  # a run can turn an option off, never on
    filters = {f: bool(block[f]) for f in scan.WORKSPACE_FILTERS}
    timing = {"poll_seconds": int(block["poll_seconds"]), "batch_minutes": int(block["batch_minutes"]),
              "in_flight": int(block["scans_in_flight"])}
    label = ADAPTER_LABEL.get(adapter, adapter)
    every = int(block["full_scan_every_hours"])

    if adapter == REAL and args.if_configured:
        print(f"Adapter {label}: real tenant scans run only by hand: python scripts/scan_service.py --live. "
              "The pipeline never reaches a tenant.")
        return 0

    if adapter == REAL and (args.dry_run or not args.live):
        import powerbi_admin_api as api            # imported only for the real adapter; no call in a dry run
        plan = changed_dry_run_plan(project, adapter, options, filters, every) if args.changed else None
        for line in api.dry_run_lines(project, options, filters, changed=plan, **timing):
            print(line)
        if not args.dry_run:
            print("Nothing was scanned: a real tenant is scanned only with --live.")
        return 0

    if args.dry_run:
        on = [scan.API_OPTIONS[o] for o in scan.OPTIONS if options[o]]
        off = [scan.API_OPTIONS[o] for o in scan.OPTIONS if not options[o]]
        plan = changed_dry_run_plan(project, adapter, options, filters, every) if args.changed else None
        kind = plan["kind"] if plan else None
        print(f"Dry run, adapter {label}{', changed-only' if plan else ''}: nothing will be read or saved.")
        if plan and plan["base"]:
            print(f"Base: {plan['base']}")
        if kind == scan_changed.WAIT:
            print(f"Nothing would be asked: {plan['reason']}")
            return 0
        if kind == scan_changed.FULL:
            print(f"It would run a full scan: {plan['reason']}")
        print("It would ask, in order (the fixture answers these itself; no network):")
        print(f"  list workspaces          excludePersonalWorkspaces={str(filters['exclude_personal_workspaces']).lower()}, "
              f"excludeInActiveWorkspaces={str(filters['exclude_inactive_workspaces']).lower()}"
              + (" (today's list)" if kind == scan_changed.CHANGED else ""))
        if kind == scan_changed.CHANGED:
            print(f"  list changed workspaces  the same, plus modifiedSince={scan.iso(plan['since'])} (what changed)")
        print(f"  start a scan             "
              + ("only for workspaces changed, new or stale: " if kind == scan_changed.CHANGED else "")
              + f"once per {scan.BATCH_SIZE} workspaces, up to {timing['in_flight']} at a time; "
              f"on: {', '.join(on) or 'none'}; off: {', '.join(off) or 'none'}")
        print(f"  scan status              every {timing['poll_seconds']} seconds until {scan.SUCCEEDED}, at most "
              f"{timing['batch_minutes']} minutes per batch")
        print("  scan result              once per batch, right after Succeeded")
        print(f"It would save to {project.rel(scan_store.scans_dir(project))}/ (git-ignored) and keep the newest "
              f"{block['keep_runs']} runs. Nothing is sent to AI.")
        return 0

    print(f"Power BI Service scan, adapter {label}")
    if adapter == REAL:
        import powerbi_admin_api as api
        real_clock = clock or scan.Clock()
        prior = api.prior_calls_from(_recent_saved(project), dt.datetime.now(dt.timezone.utc), real_clock.now())
        try:
            scanner = api.connect(project, transport=transport, env=env, clock=real_clock, notify=print,
                                  prior_calls=prior, max_budget_wait=timing["batch_minutes"] * 60)
        except scan.ScanStopped as e:
            print(f"Power BI Service scan stopped: {api.scrub(str(e))}", file=sys.stderr)
            return 1
        secrets_of = scanner.secrets
        scrub = api.scrub
    else:
        scanner = scan.scanner_for(project, adapter)
        real_clock = clock
        secrets_of = lambda: []  # noqa: E731
        scrub = lambda text, _secrets=(): text  # noqa: E731
    kwargs = dict(unclassified_as=unclassified_as, clock=real_clock, identity_pattern_names=patterns.names,
                  deadline_seconds=timing["batch_minutes"] * 60, poll_seconds=timing["poll_seconds"],
                  in_flight=timing["in_flight"], notify=lambda m: print(scrub(m, secrets_of())))
    try:
        if adapter == REAL:
            with scan_store.run_lock(project):          # one real scan at a time: never two runs on one base
                return _scan_and_save(project, scanner, args, options, filters, every, kwargs, block, scrub,
                                      secrets_of)
        return _scan_and_save(project, scanner, args, options, filters, every, kwargs, block, scrub, secrets_of)
    except scan_store.ScanStoreError as e:
        print(f"Power BI Service scan stopped before anything was read: {e}", file=sys.stderr)
        return 1


def _scan_and_save(project, scanner, args, options, filters, every, kwargs, block, scrub, secrets_of) -> int:
    try:
        if args.changed:
            key = scanner.tenant_key()
            base = scan_changed.find_base(saved_of(project, scanner.name), scanner.name, key)
            result = scan_changed.run_changed(scanner, base, options, filters, full_every_hours=every, **kwargs)
            if isinstance(result, scan_changed.Decision):
                print(result.reason)
                return 0
        else:
            result = scan.run_scan(scanner, options, filters, **kwargs)
    except scan.ScanStopped as e:
        print(f"Power BI Service scan stopped: {scrub(str(e), secrets_of())}\nNothing was saved.", file=sys.stderr)
        return 1
    secrets = secrets_of()
    try:
        path = scan_store.save(project, result, secrets=secrets)
    except scan_store.ScanStoreError as e:
        print(f"Power BI Service scan finished but was not saved: {e}", file=sys.stderr)
        return 1
    saved = scan_store.load(project, result["run_id"])           # every count printed comes from the saved file
    for line in summary(saved, project):
        print(scrub(line, secrets))
    removed = scan_store.prune(project, block["keep_runs"])
    print(f"Saved {project.rel(path)} (git-ignored). Nothing was sent to AI."
          + (f" Removed {len(removed)} older run{'' if len(removed) == 1 else 's'} (keep_runs {block['keep_runs']})."
             if removed else ""))
    return 0 if saved.get("complete") is True else 1


# ---------------------------------------------------------------- the tenant capture (Connectors C4b)

TENANT_ONLY_WITH_SCAN = ("changed", "identities", "rules", "where", "expect_fixture", "tenant_run") + tuple(TURN_OFF)


def _newest_real_capture(project: Project) -> str | None:
    return next((r for r in tenant_capture.runs(project) if f"-{REAL}-" in r), None)


def tenant_compare_report(project: Project, run_id: str | None) -> tuple[list[str], int]:
    """--tenant --compare-fixture: a saved capture's shape against the fixture capture, part by part, and its answers
    against the recorded responses. Only words from field_names.json, fixed labels, type words and counts."""
    from countersign_core import scan_shape
    run_id = run_id or _newest_real_capture(project)
    if run_id is None:
        return ["No saved real-tenant capture to compare: run python scripts/scan_service.py --tenant --live first "
                "(docs/setup/powerbi-trial-tenant.md, 9g)."], 1
    saved = tenant_capture.load(project, run_id)
    vocabulary = scan_shape.load_vocabulary(project.root)
    fixture = tenant_capture.run_capture(tenant_capture.FixtureTenant(project.root / tenant_capture.FIXTURE_TENANT_DIR),
                                         {p: True for p in tenant_capture.PARTS}, max_pages=500, max_app_user_calls=1000,
                                         patterns=scan.identity_patterns(), started=scan.utc_now())
    kind = "real tenant" if saved.get("adapter") == REAL else "stand-in" if saved.get("stand_in") else "saved"
    lines = [f"Structure check: capture {saved.get('run_id', run_id)} ({saved.get('adapter')}, {kind}) against "
             f"{tenant_capture.FIXTURE_TENANT_DIR.as_posix()}",
             "Field paths, types and counts only. No value, name or ID is printed; a key that isn't in "
             f"{scan_shape.VOCABULARY_FILE.as_posix()} shows as {scan_shape.UNLISTED}."]
    real_data, fixture_data = saved.get("data") or {}, fixture["data"]
    for part in tenant_capture.PARTS:
        state = ((saved.get("parts") or {}).get(part) or {}).get("state", "not recorded")
        lines += ["", f"{tenant_capture.LABELS[part].capitalize()} (real: {state}):"]
        real_part, fixture_part = real_data.get(part), fixture_data.get(part)
        if part == "app_users":                      # keyed by app ID: compare the users, never the IDs
            real_part = [u for users in (real_part or {}).values() for u in users or []]
            fixture_part = [u for users in (fixture_part or {}).values() for u in users or []]
        lines += scan_shape.compare_lines(scan_shape.shape(real_part or [], vocabulary),
                                          scan_shape.shape(fixture_part or [], vocabulary))
    lines += ["", f"Responses against {scan_shape.RESPONSES_FILE.as_posix()}:"]
    lines += scan_shape.responses_lines(saved, project.root, vocabulary, calls=scan_shape.TENANT_CALLS)
    lines += ["", "No value was printed."]
    return lines, 0


def tenant_command(project: Project, args, *, transport=None, env: Mapping[str, str] | None = None,
                   clock: scan.Clock | None = None) -> int:
    """--tenant: capture, dry run, list, show, compare or the setting catalogue. A real tenant is reached only with
    the real adapter, --live, offline mode off and the .env keys, run by hand; the pipeline never reaches one."""
    used = [f"--{name.replace('_', '-')}" for name in TENANT_ONLY_WITH_SCAN
            if getattr(args, name, None) not in (None, False)]
    if used:
        print(f"{', '.join(used)} can't be used with --tenant.", file=sys.stderr)
        return 1
    from countersign_core import tenant_rules
    try:
        if args.set_baseline is not None:
            return set_baseline_command(project, args.set_baseline or None)
        if args.setting_names is not None:
            run_id = args.setting_names or _newest_real_capture(project)
            if run_id is None:
                print("No saved real-tenant capture yet: run python scripts/scan_service.py --tenant --live first.")
                return 1
            run_id = tenant_rules.resolve_capture(project, run_id)
            for line in tenant_capture.setting_names_lines(tenant_capture.load(project, run_id)):
                print(line)
            return 0
        if args.compare_fixture is not None:
            run_id = tenant_rules.resolve_capture(project, args.compare_fixture) if args.compare_fixture else None
            lines, code = tenant_compare_report(project, run_id)
            for line in lines:
                print(line)
            return code
        if args.show:
            run_id = tenant_rules.resolve_capture(project, args.show)
            for line in tenant_capture.summary_lines(tenant_capture.load(project, run_id)):
                print(line)
            return 0
        if args.list:
            found = tenant_capture.runs(project)
            if not found:
                print("No saved tenant captures yet.")
            for run_id in found:
                saved = tenant_capture.load(project, run_id)
                missing = [tenant_capture.LABELS.get(p, p) for p, i in (saved.get("parts") or {}).items()
                           if i.get("state") != tenant_capture.PRESENT]
                print(f"{run_id}  {'complete' if saved.get('complete') is True else 'INCOMPLETE'}  "
                      f"tenant settings {(saved.get('counts') or {}).get('tenant_settings', 0)}  "
                      f"not present: {', '.join(missing) if missing else 'none'}")
            return 0
    except scan_store.ScanStoreError as e:
        print(e, file=sys.stderr)
        return 1
    except Exception as e:                                   # the vocabulary or a fixture file can't be read
        from countersign_core.scan_shape import VocabularyError
        if isinstance(e, VocabularyError):
            print(e, file=sys.stderr)
            return 1
        raise

    try:
        adapter = load_setting(project, "adapters.service_scanner")
        block = load_setting(project, "tenant_capture")
        unclassified_as = load_setting(project, "sensitivity.unclassified_as")
        patterns = scan.identity_patterns_for(project)
    except SettingsError as e:
        print(f"Tenant capture stopped before anything was read.\n{e}", file=sys.stderr)
        return 1
    if adapter == "none":
        print("No tenant capture is configured (adapters.service_scanner is none in "
              f"{project.rel(project.settings)}).")
        return 0 if args.if_configured else 1
    requested = {p: bool(block[p]) for p in tenant_capture.PARTS}
    limits = {"max_pages": int(block["max_pages"]), "max_app_user_calls": int(block["max_app_user_calls"])}
    label = ADAPTER_LABEL.get(adapter, adapter)
    if adapter == REAL and args.if_configured:
        print(f"Adapter {label}: real tenant captures run only by hand: python scripts/scan_service.py --tenant "
              "--live. The pipeline never reaches a tenant.")
        return 0
    if adapter == REAL and (args.dry_run or not args.live):
        import powerbi_admin_api as api            # imported only for the real adapter; no call in a dry run
        for line in api.tenant_dry_run_lines(project, requested, **limits):
            print(line)
        if not args.dry_run:
            print("Nothing was captured: a real tenant is captured only with --live.")
        return 0
    if args.dry_run:
        asked = [tenant_capture.LABELS[p] for p in tenant_capture.PARTS if requested[p]]
        print(f"Dry run, tenant capture, adapter {label}: nothing will be read or saved.")
        print(f"It would read (the fixture answers these itself; no network): {', '.join(asked) or 'nothing'}; at most "
              f"{limits['max_pages']} pages per call and {limits['max_app_user_calls']} app user calls.")
        print(f"It would save to {project.rel(scan_store.scans_dir(project, scan_store.TENANT_DIR))}/ (git-ignored) "
              f"and keep the newest {block['keep_runs']} captures of each adapter and tenant. Nothing is sent to AI.")
        return 0

    print(f"Tenant capture, adapter {label}")
    if adapter == REAL:
        import powerbi_admin_api as api
        real_clock = clock or scan.Clock()
        prior = api.prior_calls_from(_recent_saved(project), dt.datetime.now(dt.timezone.utc), real_clock.now())
        try:
            source = api.connect(project, transport=transport, env=env, clock=real_clock, notify=print,
                                 prior_calls=prior, max_budget_wait=600)
        except scan.ScanStopped as e:
            print(f"Tenant capture stopped: {api.scrub(str(e))}", file=sys.stderr)
            return 1
        secrets_of, scrub = source.secrets, api.scrub
    else:
        source = tenant_capture.source_for(project, adapter)
        secrets_of = lambda: []  # noqa: E731
        scrub = lambda text, _secrets=(): text  # noqa: E731
    try:
        if adapter == REAL:
            with scan_store.run_lock(project):           # one real scan or capture at a time
                return _capture_and_save(project, source, requested, limits, block, unclassified_as, patterns,
                                         scrub, secrets_of)
        return _capture_and_save(project, source, requested, limits, block, unclassified_as, patterns, scrub,
                                 secrets_of)
    except scan_store.ScanStoreError as e:
        print(f"Tenant capture stopped before anything was read: {e}", file=sys.stderr)
        return 1


def set_baseline_command(project: Project, run_id: str | None) -> int:
    """--tenant --set-baseline (C4b, R-070): copy one real capture's tenant settings into the git-ignored
    scans/tenant/baseline.json. Reads a saved capture only: no Microsoft call, nothing to AI, no ledger entry."""
    from countersign_core import tenant_rules
    try:
        adapter = load_setting(project, "adapters.service_scanner")
    except SettingsError as e:
        print(f"No baseline was set: the settings can't be read.\n{e}", file=sys.stderr)
        return 1
    try:
        record, path = tenant_rules.set_baseline(project, run_id, adapter)
    except (tenant_rules.BaselineError, scan_store.ScanStoreError) as e:
        print(f"No baseline was set: {e}", file=sys.stderr)
        return 1
    print(f"Tenant settings baseline set from capture {record['run_id']} (taken {record['captured_at']}): "
          f"{len(record['settings'])} settings.")
    print(f"Saved {project.rel(path)} (git-ignored); a previous baseline, if any, is kept as "
          f"{tenant_rules.PREVIOUS_FILE}. The capture it came from is never pruned. Nothing was sent to AI. Nothing "
          "was written to the ledger.")
    print("Judge a capture against it: python scripts/scan_service.py --rules --tenant-run RUN_ID")
    return 0


def _capture_and_save(project, source, requested, limits, block, unclassified_as, patterns, scrub, secrets_of) -> int:
    try:
        record = tenant_capture.run_capture(source, requested, patterns=patterns, unclassified_as=unclassified_as,
                                            notify=lambda m: print(scrub(m, secrets_of())), **limits)
    except scan.ScanStopped as e:
        print(f"Tenant capture stopped: {scrub(str(e), secrets_of())}\nNothing was saved.", file=sys.stderr)
        return 1
    secrets = secrets_of()
    try:
        path = tenant_capture.save(project, record, secrets=secrets)
    except scan_store.ScanStoreError as e:
        print(f"Tenant capture finished but was not saved: {e}", file=sys.stderr)
        return 1
    saved = tenant_capture.load(project, record["run_id"])      # every count printed comes from the saved file
    for line in tenant_capture.summary_lines(saved):
        print(scrub(line, secrets))
    from countersign_core import tenant_rules
    removed = tenant_capture.prune(project, int(block["keep_runs"]), protect=tenant_rules.protected_runs(project))
    print(f"Saved {project.rel(path)} (git-ignored). Nothing was sent to AI."
          + (f" Removed {len(removed)} older capture{'' if len(removed) == 1 else 's'} (keep_runs {block['keep_runs']})."
             if removed else ""))
    return 0 if saved.get("complete") is True else 1


# ---------------------------------------------------------------- the activity capture (lineage step L1)

NOT_WITH_ACTIVITY = TENANT_ONLY_WITH_SCAN + ("tenant", "setting_names", "set_baseline")


def _resolve_activity(project: Project, run_id: str | None) -> str:
    """A saved activity capture, whole or by its last six characters; without one, the newest real tenant's."""
    found = activity_capture.runs(project)
    if not run_id:
        newest = next((r for r in found if f"-{REAL}-" in r), None)
        if newest is None:
            raise scan_store.ScanStoreError("No saved real-tenant activity capture yet: run python scripts/scan_service.py "
                                            "--activity --live first (docs/setup/powerbi-trial-tenant.md, 9h), or name a "
                                            "RUN_ID.")
        return newest
    ending = [r for r in found if r.endswith("-" + run_id)]
    if len(ending) > 1:
        raise scan_store.ScanStoreError(f"{len(ending)} saved activity captures end in {run_id}; give the whole run ID")
    return ending[0] if ending else run_id


def _activity_shape_lines(project: Project, run_id: str) -> list[str]:
    """--activity --compare-fixture: the answers this capture saw against the recorded one. No event is saved, so only
    the shapes recorded while it ran can be compared."""
    from countersign_core import scan_shape
    saved = activity_capture.load(project, run_id)
    lines = [f"Structure check: activity capture {run_id} ({saved.get('adapter')}) against "
             f"{activity_capture.FIXTURE_ACTIVITY_FILE.as_posix()}",
             "Field names and types only. No value, name or ID is printed; a key that isn't in "
             f"{scan_shape.VOCABULARY_FILE.as_posix()} shows as {scan_shape.UNLISTED}.", ""]
    lines += scan_shape.responses_lines(saved, project.root, scan_shape.load_vocabulary(project.root),
                                        calls=scan_shape.ACTIVITY_CALLS)
    return lines + ["", "No value was printed."]


def activity_command(project: Project, args, *, transport=None, env: Mapping[str, str] | None = None,
                     clock: scan.Clock | None = None) -> int:
    """--activity: capture, dry run, list, show, the activity names or the shape check. A real tenant is reached only
    with the real adapter, --live, offline mode off and the .env keys, run by hand; the pipeline never reaches one."""
    used = [f"--{name.replace('_', '-')}" for name in NOT_WITH_ACTIVITY if getattr(args, name, None) not in (None, False)]
    if used:
        print(f"{', '.join(used)} can't be used with --activity.", file=sys.stderr)
        return 1
    if args.days is not None and not 1 <= args.days <= activity_capture.MAX_DAYS:
        print(f"--days must be 1 to {activity_capture.MAX_DAYS}: Microsoft keeps {activity_capture.MAX_DAYS} days, today "
              "included. Nothing was read.", file=sys.stderr)
        return 1
    from countersign_core.scan_shape import VocabularyError
    try:
        lines = None
        if args.activity_names is not None:
            run_id = _resolve_activity(project, args.activity_names)
            lines = activity_capture.activity_names_lines(activity_capture.load(project, run_id))
        elif args.compare_fixture is not None:
            lines = _activity_shape_lines(project, _resolve_activity(project, args.compare_fixture))
        elif args.show:
            lines = activity_capture.summary_lines(activity_capture.load(project, _resolve_activity(project, args.show)))
        elif args.list:
            lines = []
            for run_id in activity_capture.runs(project):
                saved = activity_capture.load(project, run_id)
                days = saved.get("days") or []
                read = sum(1 for d in days if d.get("state") != activity_capture.MISSING)
                lines.append(f"{run_id}  {'complete' if saved.get('complete') is True else 'INCOMPLETE'}  "
                             f"{read} of {len(days)} days read")
            lines = lines or ["No saved activity captures yet."]
        if lines is not None:
            for line in lines:
                print(line)
            return 0
    except (scan_store.ScanStoreError, VocabularyError) as e:
        print(e, file=sys.stderr)
        return 1

    try:
        adapter = load_setting(project, "adapters.service_scanner")
        block = load_setting(project, "activity_capture")
        patterns = scan.identity_patterns_for(project)
    except SettingsError as e:
        print(f"Activity capture stopped before anything was read.\n{e}", file=sys.stderr)
        return 1
    if adapter == "none":
        print("No activity capture is configured (adapters.service_scanner is none in "
              f"{project.rel(project.settings)}).")
        return 0 if args.if_configured else 1
    days, max_calls = args.days or int(block["days"]), int(block["max_calls"])
    label = ADAPTER_LABEL.get(adapter, adapter)
    if adapter == REAL and args.if_configured:
        print(f"Adapter {label}: real activity captures run only by hand: python scripts/scan_service.py --activity "
              "--live. The pipeline never reaches a tenant.")
        return 0
    if adapter == REAL and (args.dry_run or not args.live):
        import powerbi_admin_api as api            # imported only for the real adapter; no call in a dry run
        for line in api.activity_dry_run_lines(project, activity_capture.days_to_read(scan.utc_now(), days),
                                               max_calls=max_calls):
            print(line)
        if not args.dry_run:
            print("Nothing was captured: a real tenant is captured only with --live.")
        return 0
    if args.dry_run:
        print(f"Dry run, activity capture, adapter {label}: nothing will be read or saved.")
        print(f"It would read {days} UTC day{'' if days == 1 else 's'}, today included, with at most {max_calls} calls "
              "(the fixture answers these itself; no network).")
        print(f"It would save daily counts to {project.rel(scan_store.scans_dir(project, scan_store.ACTIVITY_DIR))}/ "
              "(git-ignored). People are never read or saved. Nothing is sent to AI.")
        return 0

    print(f"Activity capture, adapter {label}")
    try:
        if adapter != REAL:
            source = activity_capture.FixtureActivity(project.root / activity_capture.FIXTURE_ACTIVITY_FILE)
            return _read_activity_and_save(project, source, days, max_calls, block, patterns)
        import powerbi_admin_api as api
        real_clock = clock or scan.Clock()
        prior = api.prior_calls_from(_recent_saved(project), dt.datetime.now(dt.timezone.utc), real_clock.now())
        try:
            source = api.connect(project, transport=transport, env=env, clock=real_clock, notify=print,
                                 prior_calls=prior, max_budget_wait=600)
        except scan.ScanStopped as e:
            print(f"Activity capture stopped: {api.scrub(str(e))}", file=sys.stderr)
            return 1
        with scan_store.run_lock(project):               # one real scan or capture at a time
            return _read_activity_and_save(project, source, days, max_calls, block, patterns, api.scrub, source.secrets)
    except scan_store.ScanStoreError as e:
        print(f"Activity capture stopped before anything was read: {e}", file=sys.stderr)
        return 1


def _read_activity_and_save(project, source, days, max_calls, block, patterns, scrub=lambda text, _secrets=(): text,
                            secrets_of=lambda: []) -> int:
    try:
        record = activity_capture.run_capture(source, days, max_calls=max_calls,
                                              settle_hours=int(block["settle_hours"]), patterns=patterns,
                                              notify=lambda m: print(scrub(m, secrets_of())))
    except scan.ScanStopped as e:
        print(f"Activity capture stopped: {scrub(str(e), secrets_of())}\nNothing was saved.", file=sys.stderr)
        return 1
    secrets = secrets_of()
    try:
        path = activity_capture.save(project, record, secrets=secrets)
    except scan_store.ScanStoreError as e:
        print(f"Activity capture finished but was not saved: {e}", file=sys.stderr)
        return 1
    saved = activity_capture.load(project, record["run_id"])       # every count printed comes from the saved file
    for line in activity_capture.summary_lines(saved):
        print(scrub(line, secrets))
    keep_days = int(block["keep_days"])
    removed = activity_capture.prune(project, keep_days)
    print(f"Saved {project.rel(path)} (git-ignored). Nothing was sent to AI or the ledger."
          + (f" Removed {len(removed)} capture{'' if len(removed) == 1 else 's'} no longer needed (keep_days {keep_days})."
             if removed else ""))
    return 0 if saved.get("complete") is True else 1


if __name__ == "__main__":
    sys.exit(main())
