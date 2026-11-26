"""dbt test definitions, read from the source files, so each item's fingerprint covers its tests.

A test's definition includes its severity, so changing a test from error to warn (or loosening its
arguments, or editing a singular test's SQL) changes the fingerprint of every item the test covers.
That voids those signatures.

Which tests cover which item (these match the tests checked at sign-off, see dbt_state.tests_for):
    model      generic tests on the model itself and on its columns that are not dimensions or
               entities, plus every singular test that ref()s the model
    dimension  generic tests on its column; entity: the same
    metric     the tests named in its meta.tests (singular by file name, generic by dbt's name)
    review     generic tests on the filing_reviews seed, plus every singular test that ref()s it

What a test's definition holds:
    generic    the test entry as written (arguments and config, including severity), and the code
               of the test macro when it is one of this project's own generic tests
    singular   the code of its SQL file (where config(severity=...) lives), any property entry for
               it in a YAML file, the code of project macros it calls, and the values of var()s it reads
Project-wide test settings in dbt_project.yml (data_tests:, tests:) count for every item with tests.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .fingerprint import code_fingerprint
from .lineage import macro_files, macros_called, refs_in
from .project import Project

VAR = re.compile(r"""\bvar\(\s*['"]([A-Za-z0-9_]+)['"]""")


@dataclass
class GenericTest:
    test: str                 # e.g. not_null, accepted_values, or a project generic test
    parent: str               # model or seed name
    column: str | None        # None for a test on the whole model
    spec: object              # the entry as written in the YAML
    source: Path
    macro_code: dict[str, str] = field(default_factory=dict)

    @property
    def name_prefix(self) -> str:
        """dbt names generic tests <test>_<parent>_<column>, then any arguments after '__'."""
        return f"{self.test}_{self.parent}" + (f"_{self.column}" if self.column else "")

    def definition(self) -> dict:
        return {"type": "generic", "test": self.test, "on": self.parent, "column": self.column,
                "spec": self.spec, "macro_code": self.macro_code}


@dataclass
class SingularTest:
    name: str
    path: Path
    code: str
    refs: set[str]
    properties: object | None
    macro_code: dict[str, str]
    vars: dict

    def definition(self, project: Project) -> dict:
        return {"type": "singular", "name": self.name, "path": project.rel(self.path), "code": self.code,
                "properties": self.properties, "macro_code": self.macro_code, "vars": self.vars}


@dataclass
class TestIndex:
    generic: list[GenericTest]
    singular: dict[str, SingularTest]
    project_config: dict
    dbt_project_file: Path

    def generic_on(self, parent: str, columns: set[str] | None, model_level: bool) -> list[GenericTest]:
        return [t for t in self.generic if t.parent == parent
                and ((t.column is None and model_level) or (t.column is not None and columns is not None
                                                             and t.column in columns))]

    def singular_refing(self, name: str) -> list[SingularTest]:
        return [t for _, t in sorted(self.singular.items()) if name in t.refs]

    def by_name(self, name: str) -> GenericTest | SingularTest | None:
        if name in self.singular:
            return self.singular[name]
        matches = [t for t in self.generic if name == t.name_prefix or name.startswith(t.name_prefix + "__")]
        return max(matches, key=lambda t: len(t.name_prefix)) if matches else None


def _test_entries(block: dict) -> list:
    return list(block.get("data_tests") or []) + list(block.get("tests") or [])


def _test_type(entry) -> str | None:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict) and entry:
        if "test_name" in entry:
            return str(entry["test_name"])
        return str(next(iter(entry)))
    return None


def _macro_closure(text: str, macros: dict[str, Path], project: Project, start: set[str] | None = None) -> dict[str, str]:
    pending = set(start or set()) | macros_called(text, macros)
    seen, out = set(), {}
    while pending:
        name = pending.pop()
        if name in seen or name not in macros:
            continue
        seen.add(name)
        body = macros[name].read_text(encoding="utf-8")
        out[project.rel(macros[name])] = code_fingerprint(body)
        pending |= macros_called(body, macros) - seen
    return dict(sorted(out.items()))


def load_test_index(project: Project) -> TestIndex:
    macros = macro_files(project)
    dbt_project_file = project.dbt_dir / "dbt_project.yml"
    dbt_project = yaml.safe_load(dbt_project_file.read_text(encoding="utf-8")) if dbt_project_file.exists() else {}
    dbt_project = dbt_project or {}
    project_vars = dbt_project.get("vars") or {}
    project_config = {k: dbt_project[k] for k in ("data_tests", "tests") if k in dbt_project}

    generic: list[GenericTest] = []
    singular_props: dict[str, object] = {}
    yml_files = sorted(project.dbt_dir.rglob("*.yml"))
    for path in yml_files:
        if "target" in path.relative_to(project.dbt_dir).parts or path.name == "dbt_project.yml":
            continue
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for section in ("models", "seeds", "snapshots"):
            for node in doc.get(section) or []:
                for entry in _test_entries(node):
                    generic.append(GenericTest(_test_type(entry), node["name"], None, entry, path))
                for col in node.get("columns") or []:
                    for entry in _test_entries(col):
                        generic.append(GenericTest(_test_type(entry), node["name"], col["name"], entry, path))
        for section in ("data_tests", "tests"):          # property entries for singular tests
            for entry in doc.get(section) or []:
                if isinstance(entry, dict) and "name" in entry:
                    singular_props[entry["name"]] = entry

    for t in generic:
        if t.test in macros:                              # one of this project's own generic tests
            t.macro_code = _macro_closure("", macros, project, start={t.test})

    singular: dict[str, SingularTest] = {}
    tests_dir = project.dbt_dir / "tests"
    if tests_dir.exists():
        for path in sorted(tests_dir.rglob("*.sql")):
            text = path.read_text(encoding="utf-8")
            used_vars = {v: project_vars.get(v) for v in sorted(set(VAR.findall(text)))}
            singular[path.stem] = SingularTest(path.stem, path, code_fingerprint(text), refs_in(text),
                                               singular_props.get(path.stem), _macro_closure(text, macros, project),
                                               used_vars)
    return TestIndex(generic, singular, project_config, dbt_project_file)


def tests_section(index: TestIndex, project: Project, kind: str, *, parent: str | None = None,
                  columns: set[str] | None = None, listed: list[str] | None = None) -> tuple[dict, list[Path]]:
    """The tests part of an item's definition, and the files it was read from (for freshness checks)."""
    found: list = []
    unresolved: list[str] = []
    if kind == "metric":
        for name in listed or []:
            t = index.by_name(str(name))
            if t is None:
                unresolved.append(str(name))
            else:
                found.append(t)
    elif kind in ("dimension", "entity"):
        found += index.generic_on(parent, columns, model_level=False)
    elif kind in ("model", "review"):
        found += index.generic_on(parent, columns, model_level=True)
        found += index.singular_refing(parent)

    definitions, files = [], []
    for t in found:
        if isinstance(t, SingularTest):
            definitions.append(t.definition(project))
            files.append(t.path)
            if t.vars:
                files.append(index.dbt_project_file)
        else:
            definitions.append(t.definition())
            files.append(t.source)
    if definitions and index.project_config:
        files.append(index.dbt_project_file)
    section = {"tests": definitions, "unresolved_tests": unresolved,
               "project_test_config": index.project_config if definitions else {}}
    return section, sorted(set(files))
