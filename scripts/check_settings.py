"""Check the organization settings file, governance/organization.yml, and its starter template.

Prints every setting, its value and what it does today:
    built; read from step N    the feature exists; Countersign starts reading the setting in that step
    not built: must stay ...   the feature doesn't exist yet, so only its default is accepted
    recorded only              validated and kept, but nothing uses it yet

Every key is required. A missing file, missing key, unknown key, duplicate key, wrong type or bad value
is listed, and the script exits with code 1, so run_pipeline.ps1 and CI stop. The starter template,
governance/templates/organization.yml, is checked with the same rules.

Usage (from the project root):
    python scripts/check_settings.py
"""

from __future__ import annotations

import json
import sys

from countersign_core.project import Project
from countersign_core.settings import SettingsError, load_settings, settings_problems, describe


def _show(value) -> str:
    if isinstance(value, str):
        return value
    text = json.dumps(value)
    if len(text) > 60 and isinstance(value, (dict, list)):          # a long map (the catalog's attribute map) as a count
        return f"({len(value)} {'entries' if isinstance(value, dict) else 'items'})"
    return text


def main() -> int:
    project = Project()
    failed = False

    try:
        settings = load_settings(project)
    except SettingsError as e:
        print(e)
        failed = True
    else:
        rows = describe(settings)
        width = max(len(path) for path, _, _ in rows)
        value_width = max(len(_show(value)) for _, value, _ in rows)
        print(f"Organization settings ({project.rel(project.settings)}): all {len(rows)} settings present and valid\n")
        for path, value, note in rows:
            print(f"  {path.ljust(width)}  {_show(value).ljust(value_width)}  {note}")

    template = project.rel(project.settings_template)
    if not project.settings_template.exists():
        print(f"\n{template} is missing: new organizations start from it")
        failed = True
    else:
        problems = settings_problems(project.settings_template, project)
        if problems:
            print(f"\n{template} has {len(problems)} problem(s):")
            print("\n".join(f"  - {p}" for p in problems))
            failed = True
        else:
            print(f"\nStarter template ({template}): valid")

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
