"""Read Power BI semantic models from their PBIP files on disk, read only (Connectors step C5, R-047).

Which folders comes only from governance/organization.yml (adapters.model_source, model_source.folders); no option or
environment variable changes it. Built: none (nothing read) and pbip_folder (*.SemanticModel folders on disk, such as a
clone of a team's repository, whichever service hosts it). Nothing here calls GitHub, Azure DevOps, Fabric or any other
service, and nothing is sent to AI or written to the ledger.

Only allow-listed files are opened (definition.pbism, .platform, definition/**/*.tmdl and the Copilot/ files; see
countersign_core/model_files.py). .pbi/ (the model's data cache and per-user settings) is never opened, no link is
followed, and entered data is never decoded. People inside any text (a C:\\Users\\<name> path, a OneDrive address, an
email in an RLS filter) are classified restricted and never printed.

Usage (from the project root):
    python scripts/scan_model.py                 counts for each configured model (the same as --read)
    python scripts/scan_model.py --read          counts only: tables, columns, measures, descriptions, synonyms,
                                                 roles, AI instructions and tables by source kind; never a name or value
    python scripts/scan_model.py --checks        the checks (countersign_core/model_rules.py): descriptions (rubric.yml
                                                 power_bi_* sections), ID and year columns set to Sum, each table's
                                                 source. Names tables, columns and measures only; results saved in the
                                                 git-ignored scans/model/ when they change
        --expect-fixture                         the made-up model's results are compared with its
                                                 expected_checks.json (the pipeline); a difference exits 3
    python scripts/scan_model.py --where NAME    only the model whose folder is NAME (with or without .SemanticModel)
    python scripts/scan_model.py --if-configured for the pipeline: with adapter none, say so and exit 0

It refuses to run while git tracks or has staged a Power BI data file (.pbi/, *.abf, localSettings.json).

Exit code 1 when the settings are invalid, no model is configured (without --if-configured), or (with --read) a model
or one of its files couldn't be read (not checked); 4 when a Power BI data file is tracked or staged. With --checks,
findings aren't errors (0), and 3 when --expect-fixture finds a difference.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from countersign_core import m_source  # noqa: E402
from countersign_core import model_results, model_rules  # noqa: E402
from countersign_core import pbip_model as pm  # noqa: E402
from countersign_core.model_files import staged_or_tracked_data_files  # noqa: E402
from countersign_core.project import Project  # noqa: E402
from countersign_core.service_scan import identity_patterns_for  # noqa: E402
from countersign_core.settings import SettingsError  # noqa: E402

HEADER = "Power BI model files (adapters.model_source: {adapter}; read only, no network, nothing sent to AI)"
SHOWN_PLACES = 5


def data_file_guard(project: Project) -> int | None:
    """Exit code 4, with what to do, when git tracks or has staged a Power BI data file; None when clean."""
    found, problem = staged_or_tracked_data_files(project.root)
    if problem:
        print(f"Data-file guard: git couldn't be asked ({problem}); the reader still never opens .pbi/")
        return None
    if found:
        print("A Power BI data file is tracked or staged for commit. It holds the model's data or a person's settings, "
              "so Countersign won't run until it is out of git:")
        for path in found:
            print(f"    {path}")
        print("Unstage it with: git restore --staged PATH (or git rm --cached PATH if it was committed), and check "
              ".gitignore has **/.pbi/ and *.abf.")
        return 4
    return None


def _shown_files(model: pm.Model, paths: list[str], patterns) -> list[str]:
    out = []
    for p in paths:
        out.append("(name not shown)" if patterns.found_in(p) else p)
    return out


def _n(count: int, one: str, many: str | None = None) -> str:
    return f"{count} {one if count == 1 else (many or one + 's')}"


def print_counts(model: pm.Model, patterns) -> None:
    c = pm.counts(model)
    name = "(name not shown)" if patterns.found_in(model.folder.name) else model.folder.name
    print(f"Model: {name}  (TMDL, {c['files_read']} files read, {c['files_not_checked']} not read)")
    kinds = c["tables_by_kind"]
    kind_text = ", ".join(f"{n} {k}" for k, n in kinds.items() if n)
    print(f"  Tables: {c['tables']}" + (f" ({kind_text})" if kind_text else ""))
    print(f"  Columns: {c['columns']} ({c['columns_visible']} visible, {c['columns_hidden']} hidden); described "
          f"{c['columns_described']}, not described {c['columns'] - c['columns_described']}")
    print(f"  Measures: {c['measures']}; described {c['measures_described']}, not described "
          f"{c['measures'] - c['measures_described']}; in display folders {c['measures_in_folders']}")
    print(f"  Relationships: {c['relationships']}")
    print(f"  Queries and parameters: {c['expressions']} ({_n(c['parameters'], 'parameter')})")
    where = [w for w in (_n(c['synonym_tables'], 'table') if c['synonym_tables'] else "",
                         _n(c['synonym_items'], 'column or measure', 'columns and measures') if c['synonym_items'] else "")
             if w]
    print(f"  Synonyms: {c['synonyms']}" + (f" on {' and '.join(where)}" if where else "")
          + f" ({_n(len(model.cultures), 'culture')})")
    for problem in model.synonym_problems:
        print(f"    - not checked: {problem}")
    print(f"  Roles: {c['roles']} ({c['role_permissions']} table permission{'s' if c['role_permissions'] != 1 else ''}; filter text "
          "restricted)")
    cp = model.copilot
    if cp.present:
        instructions = (f"present ({cp.instructions_chars:,} characters)" if cp.instructions_chars is not None
                        else "not set")
        print(f"  AI instructions: {instructions}; AI data schema: {'present' if cp.schema else 'not set'}; "
              f"verified answers: {cp.verified_answers}")
    else:
        print("  AI instructions: not set (no Copilot/ folder): not checked")
    for problem in cp.problems:
        print(f"    - not checked: {problem}")
    sources = ", ".join(f"{k} {n}" for k, n in c["sources"].items() if n)
    print(f"  Tables by source: {sources or 'none'}")
    places = list(dict.fromkeys(r.where for r in model.restricted))
    more = f" and {len(places) - SHOWN_PLACES} more" if len(places) > SHOWN_PLACES else ""
    where = f" ({', '.join(places[:SHOWN_PLACES])}{more})" if places else ""
    print(f"  Values with a person inside text: {c['restricted']}, classified restricted{where}")
    for rel, reason in model.not_checked:
        shown = "(file name not shown)" if patterns.found_in(rel) else rel
        text = reason if not patterns.found_in(reason) else "(reason not shown: a person is inside it)"
        print(f"  Not checked: {shown}: {text.replace(rel, shown)}")
    left = _shown_files(model, model.left_alone, patterns)
    if left:
        labelled = [f"{p} (data cache and local settings)" if p.lower() == ".pbi/" else p for p in left]
        print(f"  Files left alone on purpose: {', '.join(labelled)}")


def run(project: Project, where: str | None, if_configured: bool) -> int:
    guard = data_file_guard(project)
    if guard is not None:
        return guard
    try:
        plan = pm.models_from_settings(project)
        patterns = identity_patterns_for(project)
    except SettingsError as e:
        print(f"Settings problem, nothing read:\n{e}")
        return 1
    print(HEADER.format(adapter=plan.adapter))
    if plan.problem:
        print(f"Not checked: {plan.problem}")
        return 0 if if_configured else 1
    folders = plan.folders
    if where:
        wanted = where.lower().removesuffix(pm.SUFFIX.lower())
        folders = [(c, f) for c, f in folders if f.name.lower().removesuffix(pm.SUFFIX.lower()) == wanted]
        if not folders:
            print(f"No configured model folder is named {where}")
            return 1
    trouble = False
    for configured, folder in folders:
        model = pm.read_model(configured, folder, plan.max_bytes, patterns, ending_rule=plan.ending_rule)
        if model.problem:
            shown = "(folder name not shown)" if patterns.found_in(configured) else configured
            print(f"Model: {shown}  not checked: {model.problem.replace(configured, shown)}")
            trouble = True
            continue
        print_counts(model, patterns)
        trouble |= bool(model.not_checked)
    if trouble:
        print("Not checked never counts as passing: fix what each line above says, then run this again.")
    return 1 if trouble else 0


def _signed_choices(project: Project) -> dict:
    """The signed business or supporting choices (R-057). They are in the ledger, which is loaded only here, to read them
    (a safety check holds scan_model.py to that)."""
    from countersign_core import pbi_items
    return pbi_items.signed_choices(project)


def run_checks(project: Project, where: str | None, if_configured: bool, expect_fixture: bool) -> int:
    guard = data_file_guard(project)
    if guard is not None:
        return guard
    try:
        report = model_rules.run(project, where=where, choices=_signed_choices(project))
        keep = pm_setting(project, "model_source.keep_runs")
    except SettingsError as e:
        print(f"Settings problem, nothing checked:\n{e}")
        return 1
    print(HEADER.format(adapter=report.adapter).replace("Power BI model files", "Power BI model checks"))
    if report.problem:
        print(f"Not checked: {report.problem}")
        return 0 if if_configured else 1
    if where and not report.models:
        print(f"No configured model folder is named {where}")
        return 1
    differences = []
    for m in report.models:
        c = m.counts()
        print(f"Model: {m.name}  {c['passed']} passed, {c['failed']} failed, {c['not checked']} not checked, "
              f"{c[model_rules.NOTHING]} nothing to check")
        if m.problem:
            print(f"  not checked: {m.problem}")
        for rule_id in model_rules.RULE_ORDER:
            lines = [f for f in m.findings if f.rule_id == rule_id]
            if not lines:
                continue
            counts = {s: sum(1 for f in lines if f.status == s) for s in model_rules.STATUSES}
            print(f"  {rule_id} ({model_rules.REQUIREMENT[rule_id]}): {counts['passed']} passed, {counts['failed']} "
                  f"failed, {counts['not checked']} not checked")
            for f in lines:
                if f.status in ("failed", "not checked"):
                    print(f"    {f.line()}")
        if expect_fixture and m.key == FIXTURE_KEY:
            differences += model_results.compare_expected(m, model_results.expected_rows(project))
    print(report.rollup_line())
    saved = model_results.save_results(project, report, keep)
    print(f"Results saved: {saved.relative_to(project.root).as_posix()}" if saved else
          "Results unchanged since the last saved check: nothing new saved")
    if expect_fixture:
        if not any(m.key == FIXTURE_KEY for m in report.models):
            print("--expect-fixture: the made-up model isn't configured, so there is nothing to compare")
        elif differences:
            print("The made-up model's results differ from fixtures/powerbi_model/contoso/expected_checks.json:")
            for d in differences:
                print(f"  {d}")
            return 3
        else:
            print("The made-up model's results match expected_checks.json.")
    return 0


FIXTURE_KEY = "contoso-sales"


def pm_setting(project: Project, dotted: str):
    from countersign_core.settings import load_setting
    return load_setting(project, dotted)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--read", action="store_true", help="counts for each configured model (the default)")
    parser.add_argument("--checks", action="store_true", help="run the checks and save the results")
    parser.add_argument("--expect-fixture", action="store_true",
                        help="with --checks: compare the made-up model's results with expected_checks.json")
    parser.add_argument("--where", metavar="NAME", help="only the model whose folder is NAME")
    parser.add_argument("--if-configured", action="store_true", help="for the pipeline: adapter none exits 0")
    args = parser.parse_args()
    if args.read and args.checks:
        parser.error("--read and --checks are separate runs")
    if args.expect_fixture and not args.checks:
        parser.error("--expect-fixture goes with --checks")
    if args.checks:
        sys.exit(run_checks(Project(), args.where, args.if_configured, args.expect_fixture))
    sys.exit(run(Project(), args.where, args.if_configured))


if __name__ == "__main__":
    main()
