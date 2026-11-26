"""Code a dbt model depends on: its own SQL, every upstream model it reaches through ref(), and every
project macro any of that SQL calls (including macros called by macros).

Read straight from the files, so a model's fingerprint does not depend on a fresh dbt parse.
Changing the amendment rule in int_ie__current_filings therefore changes the fingerprint of
fct_independent_expenditures, which voids its signature.
"""

from __future__ import annotations

import re
from pathlib import Path

from .fingerprint import code_fingerprint
from .project import Project

REF = re.compile(r"""\bref\(\s*['"]([A-Za-z0-9_]+)['"]\s*(?:,\s*['"]([A-Za-z0-9_]+)['"]\s*)?\)""")
MACRO_DEF = re.compile(r"\{%-?\s*(?:macro|test)\s+([A-Za-z0-9_]+)\s*\(")


def model_sql_files(project: Project) -> dict[str, Path]:
    return {p.stem: p for p in sorted(project.models_dir.rglob("*.sql"))}


def macro_files(project: Project) -> dict[str, Path]:
    """Macro name -> file that defines it."""
    found = {}
    if project.macros_dir.exists():
        for path in sorted(project.macros_dir.rglob("*.sql")):
            for name in MACRO_DEF.findall(path.read_text(encoding="utf-8")):
                found[name] = path
    return found


def refs_in(sql: str) -> set[str]:
    return {second or first for first, second in REF.findall(sql)}


def macros_called(text: str, known: dict[str, Path]) -> set[str]:
    if not known:
        return set()
    pattern = re.compile(r"\b(" + "|".join(map(re.escape, sorted(known))) + r")\s*\(")
    return set(pattern.findall(text))


def upstream_code(project: Project, model_name: str) -> dict[str, str]:
    """Relative path -> code fingerprint for the model's SQL, upstream model SQL and macros used.

    Refs to seeds are not followed: seed rows are data (filing reviews are signed on their own).
    """
    sql_files = model_sql_files(project)
    macros = macro_files(project)
    if model_name not in sql_files:
        return {}

    files: dict[Path, str] = {}
    pending_models = [model_name]
    seen_models: set[str] = set()
    pending_macros: set[str] = set()
    while pending_models:
        name = pending_models.pop()
        if name in seen_models or name not in sql_files:
            continue
        seen_models.add(name)
        text = sql_files[name].read_text(encoding="utf-8")
        files[sql_files[name]] = text
        pending_models += sorted(refs_in(text) - seen_models)
        pending_macros |= macros_called(text, macros)

    seen_macros: set[str] = set()
    while pending_macros:
        name = pending_macros.pop()
        if name in seen_macros:
            continue
        seen_macros.add(name)
        text = macros[name].read_text(encoding="utf-8")
        files[macros[name]] = text
        pending_macros |= macros_called(text, macros) - seen_macros

    return {project.rel(path): code_fingerprint(text) for path, text in sorted(files.items())}


def upstream_paths(project: Project, model_name: str) -> list[Path]:
    return [project.root / rel for rel in upstream_code(project, model_name)]
