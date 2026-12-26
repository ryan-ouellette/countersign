"""Trace every Power BI table back to where its data comes from, and list what uses each model (lineage step L1, R-051). Reads
files on disk only: the model and report folders, dbt manifests, load records and export records named in
governance/organization.yml, and the newest saved Service scan, tenant capture, activity capture and catalog read. No network, no
data file, and nothing is sent to AI or written to the ledger.

Usage (from the project root):
    python scripts/scan_lineage.py                 the same as --build
    python scripts/scan_lineage.py --build         build the graph, print each model's counts, and save it in the git-ignored
                                                   scans/lineage/ when it says something new
    python scripts/scan_lineage.py --checks        the same, and every table that failed or couldn't be checked
        --expect-fixture                           compare the demo models' rows with fixtures/lineage/contoso/
                                                   expected_lineage.json (the pipeline); a difference exits 3
    python scripts/scan_lineage.py --checks --where NAME    one model: every table, its owner and what to do about each gap
                                                   A scanned model's name works too
    python scripts/scan_lineage.py --scan-counts [RUN_ID]   one saved Service scan's lineage in numbers only: never a name, an ID
                                                   or a path. Without RUN_ID, the newest scan of adapters.service_scanner; a
                                                   named scan is judged as of its own time (scan_service.py --list)
    python scripts/scan_lineage.py --view [--where NAME]    draw it all as one page, scans/lineage/view.html (git-ignored). The
                                                   page loads nothing from the network. Open it in a browser
    python scripts/scan_lineage.py --svg NAME      draw one public model as docs/lineage/<name>_lineage.svg, which may be
                                                   committed. Any other model is refused
        --check                                    write nothing; exit 3 when the committed picture is out of date
    python scripts/scan_lineage.py --list          saved graphs, newest first
    python scripts/scan_lineage.py --if-configured for the pipeline: with no model configured, say so and exit 0

Statuses: traced, declared source, partly traced, broken chain, no source, couldn't check (docs/lineage.md). Couldn't check is
"not checked", which never counts as passed.

Exit code 1 when the settings are invalid, nothing is configured (without --if-configured) or the graph can't be saved; 3 when
--expect-fixture or --svg --check finds a difference; 4 when a Power BI data file is tracked or staged. Findings aren't errors (0).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from countersign_core import lineage_draw, lineage_outside, lineage_rules, lineage_store, lineage_view, model_levels, rules, scan_store  # noqa: E402
from countersign_core.pbip_model import models_from_settings  # noqa: E402
from countersign_core.project import Project  # noqa: E402
from countersign_core.quiet_write import write_text_if_changed  # noqa: E402
from countersign_core.settings import SettingsError, load_setting  # noqa: E402
from scan_model import data_file_guard  # noqa: E402

HEADER = "Lineage (files on disk only; no network, nothing sent to AI or the ledger)"


def _links(project: Project):
    """Which metric links are signed: in the ledger, which is loaded only here, to read it."""
    from countersign_core import pbi_links
    return pbi_links.facts(project)


def _seen_words(seen) -> str:
    if seen.problem:
        return seen.problem
    text = "  ".join(f"{k} {n}" for k, n in {**seen.counts, **seen.access}.items())
    return text + "".join(f"  {name} {n} (not mapped)" for name, n in sorted(seen.unmapped.items()))


def print_usage(usage) -> None:
    print(f"What uses {usage.model}")
    print("  Built on it" + ("" if usage.built else ": nothing found"))
    for u in usage.built:
        print(f"    {u.line()}")
    if usage.declared:
        print("  Declared in settings")
        for u in usage.declared:
            print(f"    {u.line()}. Owner: {u.owner}")
    s = usage.seen
    if s.problem:
        print(f"  Seen using it: {s.problem}")
    else:
        print(f"  Seen using it: {lineage_days(s)}\n    all of it: {_seen_words(s)}")
        for name, one in usage.seen_by_report:
            print(f"    report {name}: {_seen_words(one)}")
    if usage.seen_only:
        print(f"  Not in these lists: Reports in the activity log but not in the scan: {usage.seen_only}. A report nobody opened "
              "stays unknown")
    for line in usage.not_listed:
        print(f"  Not in these lists: {line}")
    for note in usage.notes:
        print(f"  Note: {note}")


def lineage_days(s) -> str:
    days = s.complete + s.partial + s.missing
    return (f"{days} days to {s.until} ({s.complete} captured, {s.partial} partly, {s.missing} missing). A missing day is never "
            "counted as zero use")


def scan_counts(project: Project, run_id: str | None) -> int:
    try:
        report = lineage_rules.run(project, scan_run=run_id)
    except SettingsError as e:
        print(f"Settings problem, nothing counted:\n{e}")
        return 1
    except scan_store.ScanStoreError:
        print("That saved scan can't be read. Saved scans: python scripts/scan_service.py --list")
        return 1
    if report.scanned is None:
        print("Not checked: lineage.enabled is false")
        return 1
    if report.scanned.stand_in:
        print("This is the made-up fixture tenant. For a real scan give its run ID: python scripts/scan_service.py --list")
    lines = lineage_rules.count_lines(report)
    print("\n".join(lines))
    return 1 if report.scanned.problem else 0


def public_models(project: Project, report) -> set[str]:
    """The keys of the models whose names may leave this computer: public in model_source.folders, with nothing wrong with that
    level. A model with no level, one from lineage.extra_folders and a scanned one never are."""
    plan = models_from_settings(project)
    read = {configured: model for (configured, _), (_, model) in zip(plan.folders, report.built.models)}
    return {read[configured].key for configured, level in model_levels.levels(project, plan, read).items()
            if level.effective == "public" and level.problem is None}


def view(project: Project, where: str | None) -> int:
    try:
        report = lineage_rules.run(project, links=_links(project))
    except SettingsError as e:
        print(f"Settings problem, nothing drawn:\n{e}")
        return 1
    if report.problem:
        print(f"Not checked: {report.problem}")
        return 1
    drawn = lineage_view.build(report, where)
    if not drawn.models:
        print(f"No configured model folder or scanned model is named {where}")
        return 1
    public = not report.scan_rows and all(c.known_only for c in drawn.built) and {r.model_key for r in report.rows} <= public_models(project, report)
    try:
        saved = lineage_store.save_view(project, lineage_draw.page(drawn, public))
    except lineage_store.LineageStoreError as e:
        print(f"Not saved: {e}")
        return 1
    print(HEADER)
    print(f"View saved: {project.rel(saved)}. {len(drawn.models)} models, {sum(len(m.tables) for m in drawn.models)} tables, "
          f"{len(drawn.sources)} sources, {len(drawn.consumers)} consumers. Open it in a browser")
    for line in drawn.left_out:
        print(f"  Not in it: {line}")
    if not public:
        print("  It can name your organization's tables. Git ignores it; think before you send it to anyone")
    return 0


def svg(project: Project, name: str, check: bool) -> int:
    """The one picture that may be committed."""
    try:
        report = lineage_rules.run(project)
    except SettingsError as e:
        print(f"Settings problem, nothing drawn:\n{e}")
        return 1
    if report.problem:
        print(f"Not checked: {report.problem}")
        return 1
    rows = [r for r in report.rows if lineage_view.named(r, name)]
    keys = {r.model_key for r in rows}
    if len(keys) != 1:
        print(f"No configured model folder is named {name}" if not keys else f"More than one model folder is named {name}")
        return 1
    key, public = keys.pop(), public_models(project, report)
    from countersign_core import pbi_links               # which links are signed: in the ledger, which is only read
    drawn = lineage_view.committed(report, key, pbi_links.signed_in_files(project))
    if key not in public or drawn is None:
        print(f"Refused: {rows[0].model} " + ("isn't a public model (model_source.folders), and this picture is committed" if key not in public
                                              else "couldn't be read"))
        return 1
    others = {r.model for r in report.rows if r.key in drawn.boxes and r.model_key not in public}
    if others:
        print(f"Refused: it reads {', '.join(sorted(others))}, which isn't a public model, and this picture is committed")
        return 1
    path = project.root / "docs" / "lineage" / f"{key}_lineage.svg"
    text = lineage_draw.story(drawn) + "\n"
    if check:
        if lineage_store.same_text(path, text):
            print(f"{project.rel(path)} is up to date.")
            return 0
        print(f"{project.rel(path)} is out of date, or isn't there. Draw it again: python scripts/scan_lineage.py --svg {name}")
        return 3
    print(f"{project.rel(path)}: " + ("written" if write_text_if_changed(path, text) else "unchanged"))
    return 0


def run(project: Project, checks: bool, where: str | None, if_configured: bool, expect_fixture: bool) -> int:
    guard = data_file_guard(project)
    if guard is not None:
        return guard
    try:
        report = lineage_rules.run(project, where=where, links=_links(project))
        keep = load_setting(project, "lineage.keep_runs")
    except SettingsError as e:
        print(f"Settings problem, nothing traced:\n{e}")
        return 1
    print(HEADER)
    if report.problem:
        print(f"Not checked: {report.problem}")
        return 0 if if_configured else 1
    if where and not report.models and not report.scan_rows:
        print(f"No configured model folder or scanned model is named {where}")
        return 1
    for name, automatic in report.models:
        print("  " + lineage_rules.model_line(name, automatic, report.rows))
    for note in report.notes:
        print(f"  Note: {note}")
    if report.rows or not where:
        print(report.rollup_line())
    scanned = report.scanned
    if scanned.problem:
        print(f"Service models: not checked: {scanned.problem}")
    elif report.scan_rows or not where:
        print(f"Models in the Service scan of {scanned.as_of}" + (" (made up)" if scanned.stand_in else ""))
        shown = {r.model_key for r in report.scan_rows}
        for m in scanned.models:
            if m.key in shown:
                print("  " + lineage_rules.model_line(m.label, 0, report.scan_rows, m.key))
        print(report.rollup_line(scan=True))
    if not where:
        print("What uses each model")
        for usage in report.usage.values():
            print(f"  {usage.line()}")
        for line in scanned.unseen:
            print(f"  Not in these lists: {line}")
        print("Tables built outside dbt, for each warehouse")
        for one in lineage_outside.count(report.built, scanned):
            for line in one.lines():
                print(f"  {line}")
    if checks:
        for row in report.rows + report.scan_rows:
            if where or row.status != rules.PASSED:
                print(row.line())
                for line in row.builders + row.remarks:
                    print(f"    {line}")
            if where:
                print(f"    Owner: {row.owner}" + (f". Comes from: {', '.join(row.sources)}" if row.sources else ""))
                for card in row.todo:
                    print("    To do: " + card.replace("\n", "\n        "))
        if where:
            for usage in report.usage.values():
                print_usage(usage)
            if report.scan_rows:
                for line in scanned.unseen:
                    print(f"  Not in these lists: {line}")
        if not where and any(r.todo for r in report.rows + report.scan_rows):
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
        expected = lineage_store.expected(project)
        catalog_is_made_up = load_setting(project, "adapters.governance_catalog") == "fixture"
        differences = lineage_rules.compare_expected(report.rows, expected["rows"], () if catalog_is_made_up else ("owner",))
        if load_setting(project, "adapters.service_scanner") == "fixture":
            differences += [f"scanned models: {scanned.problem}"] if scanned.problem else \
                lineage_rules.compare_expected(report.scan_rows, expected["scan_rows"])
            differences += lineage_rules.compare_usage(report.usage, expected["used_by"])
        else:
            print("The scanned models weren't compared: adapters.service_scanner isn't fixture.")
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
    parser.add_argument("--scan-counts", nargs="?", const="", metavar="RUN_ID", help="one saved scan in numbers only")
    parser.add_argument("--view", action="store_true", help="draw it all as one page, scans/lineage/view.html")
    parser.add_argument("--svg", metavar="NAME", help="draw one public model as docs/lineage/<name>_lineage.svg")
    parser.add_argument("--check", action="store_true", help="with --svg: write nothing; exit 3 when the committed picture is out of date")
    parser.add_argument("--list", action="store_true", help="saved graphs, newest first")
    parser.add_argument("--if-configured", action="store_true", help="for the pipeline: nothing configured exits 0")
    args = parser.parse_args()
    if sum((args.build, args.checks, args.list, args.view, args.scan_counts is not None, args.svg is not None)) > 1:
        parser.error("--build, --checks, --scan-counts, --view, --svg and --list are separate runs")
    if args.check and args.svg is None:
        parser.error("--check goes with --svg")
    if args.expect_fixture and (not args.checks or args.where):
        parser.error("--expect-fixture goes with --checks, for every model")
    project = Project()
    if args.scan_counts is not None:
        sys.exit(scan_counts(project, args.scan_counts or None))
    if args.view or args.svg is not None:
        guard = data_file_guard(project)
        sys.exit(guard if guard is not None else view(project, args.where) if args.view else svg(project, args.svg, args.check))
    if args.list:
        found = lineage_store.runs(project)
        print("\n".join(found) if found else "No saved lineage graphs yet: python scripts/scan_lineage.py --build")
        sys.exit(0)
    sys.exit(run(project, args.checks, args.where, args.if_configured, args.expect_fixture))


if __name__ == "__main__":
    main()
