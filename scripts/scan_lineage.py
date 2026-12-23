"""Trace every Power BI table back to where its data comes from (lineage step L1, R-051). Reads files on disk only: the model
folders, dbt manifests, load records and export records named in governance/organization.yml. No network, no data file, and
nothing is sent to AI or written to the ledger.

Usage (from the project root):
    python scripts/scan_lineage.py                 the same as --build
    python scripts/scan_lineage.py --build         build the graph, print each model's counts, and save it in the git-ignored
                                                   scans/lineage/ when it says something new
    python scripts/scan_lineage.py --checks        the same, and every table that failed or couldn't be checked
        --expect-fixture                           compare the demo models' rows with fixtures/lineage/contoso/
                                                   expected_lineage.json (the pipeline); a difference exits 3
    python scripts/scan_lineage.py --checks --where NAME    one model: every table, its owner and what to do about each gap
    python scripts/scan_lineage.py --list          saved graphs, newest first
    python scripts/scan_lineage.py --if-configured for the pipeline: with no model configured, say so and exit 0

Statuses: traced, declared source, partly traced, broken chain, no source, couldn't check (docs/lineage.md). Couldn't check is
"not checked", which never counts as passed.

Exit code 1 when the settings are invalid, nothing is configured (without --if-configured) or the graph can't be saved; 3 when
--expect-fixture finds a difference; 4 when a Power BI data file is tracked or staged. Findings aren't errors (0).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from countersign_core import lineage_rules, lineage_store, rules  # noqa: E402
from countersign_core.project import Project  # noqa: E402
from countersign_core.settings import SettingsError, load_setting  # noqa: E402
from scan_model import data_file_guard  # noqa: E402

HEADER = "Lineage (files on disk only; no network, nothing sent to AI or the ledger)"


def run(project: Project, checks: bool, where: str | None, if_configured: bool, expect_fixture: bool) -> int:
    guard = data_file_guard(project)
    if guard is not None:
        return guard
    try:
        report = lineage_rules.run(project, where=where)
        keep = load_setting(project, "lineage.keep_runs")
    except SettingsError as e:
        print(f"Settings problem, nothing traced:\n{e}")
        return 1
    print(HEADER)
    if report.problem:
        print(f"Not checked: {report.problem}")
        return 0 if if_configured else 1
    if where and not report.models:
        print(f"No configured model folder is named {where}")
        return 1
    for name, automatic in report.models:
        print("  " + lineage_rules.model_line(name, automatic, report.rows))
    for note in report.notes:
        print(f"  Note: {note}")
    print(report.rollup_line())
    if checks:
        for row in report.rows:
            if where or row.status != rules.PASSED:
                print(row.line())
            if where:
                print(f"    Owner: {row.owner}" + (f". Comes from: {', '.join(row.sources)}" if row.sources else ""))
                for card in row.todo:
                    print("    To do: " + card.replace("\n", "\n        "))
        if not where and any(r.todo for r in report.rows):
            print("What to do about each one: python scripts/scan_lineage.py --checks --where MODEL")
    if where:
        print("One model only: nothing saved")
    else:
        try:
            saved = lineage_store.save(project, report, keep)
        except lineage_store.LineageStoreError as e:
            print(f"Not saved: {e}")
            return 1
        print(f"Graph saved: {project.rel(saved)}" if saved else "Unchanged since the last saved graph: nothing new saved")
    if expect_fixture:
        differences = lineage_rules.compare_expected(report.rows, lineage_store.expected_rows(project))
        if differences:
            print("The demo models' lineage differs from fixtures/lineage/contoso/expected_lineage.json:")
            for d in differences:
                print(f"  {d}")
            return 3
        print("The demo models' lineage matches expected_lineage.json.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--build", action="store_true", help="build the graph and print counts (the default)")
    parser.add_argument("--checks", action="store_true", help="also print every table that failed or couldn't be checked")
    parser.add_argument("--expect-fixture", action="store_true", help="with --checks: compare with expected_lineage.json")
    parser.add_argument("--where", metavar="NAME", help="only the model whose folder is NAME")
    parser.add_argument("--list", action="store_true", help="saved graphs, newest first")
    parser.add_argument("--if-configured", action="store_true", help="for the pipeline: nothing configured exits 0")
    args = parser.parse_args()
    if sum((args.build, args.checks, args.list)) > 1:
        parser.error("--build, --checks and --list are separate runs")
    if args.expect_fixture and (not args.checks or args.where):
        parser.error("--expect-fixture goes with --checks, for every model")
    project = Project()
    if args.list:
        found = lineage_store.runs(project)
        print("\n".join(found) if found else "No saved lineage graphs yet: python scripts/scan_lineage.py --build")
        sys.exit(0)
    sys.exit(run(project, args.checks, args.where, args.if_configured, args.expect_fixture))


if __name__ == "__main__":
    main()
