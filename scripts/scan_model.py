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
    python scripts/scan_model.py --where NAME    only the model whose folder is NAME (with or without .SemanticModel)
    python scripts/scan_model.py --if-configured for the pipeline: with adapter none, say so and exit 0

It refuses to run while git tracks or has staged a Power BI data file (.pbi/, *.abf, localSettings.json).

Exit code 1 when the settings are invalid, no model is configured (without --if-configured), or a model or one of its
files couldn't be read (not checked); 4 when a Power BI data file is tracked or staged.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from countersign_core import m_source  # noqa: E402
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
    print(f"  Queries and parameters: {c['expressions']} ({c['parameters']} parameters)")
    print(f"  Synonyms: {c['synonyms']} on {c['synonym_tables']} tables and {c['synonym_items']} columns and measures "
          f"({c['cultures']} culture{'s' if c['cultures'] != 1 else ''})")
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
        model = pm.read_model(configured, folder, plan.max_bytes, patterns)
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--read", action="store_true", help="counts for each configured model (the default)")
    parser.add_argument("--where", metavar="NAME", help="only the model whose folder is NAME")
    parser.add_argument("--if-configured", action="store_true", help="for the pipeline: adapter none exits 0")
    args = parser.parse_args()
    sys.exit(run(Project(), args.where, args.if_configured))


if __name__ == "__main__":
    main()
