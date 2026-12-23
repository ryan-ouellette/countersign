"""Saved lineage graphs (lineage step L1): scans/lineage/<time>.json, git-ignored, written only when what they say changed.

    save(project, report, keep)     the file written, or None when the newest saved graph says the same
    runs(project)                   saved graphs, newest first
    load(project, run)              one of them
    expected(project)               the made-up models' expected results, committed with their records
    expected_rows(project)          the model files' rows from them

A graph can name an organization's tables, so it is never committed: nothing is saved unless git ignores the file. Times sit
in the inputs part, outside the content fingerprint, so building twice from the same files saves nothing new.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .lineage_rules import LineageReport
from .model_results import _new_name, _order
from .project import Project
from .quiet_write import json_text
from .scan_store import is_git_ignored

LINEAGE_DIR = ("scans", "lineage")
RUN = re.compile(r"\d{8}T\d{6}Z(?:-\d+)?")
EXPECTED = Path("fixtures") / "lineage" / "contoso" / "expected_lineage.json"


class LineageStoreError(RuntimeError):
    pass


def folder(project: Project) -> Path:
    return project.root.joinpath(*LINEAGE_DIR)


def _saved(project: Project) -> list[Path]:
    where = folder(project)
    return sorted((p for p in where.glob("*.json") if RUN.fullmatch(p.stem)), key=_order) if where.is_dir() else []


def runs(project: Project) -> list[str]:
    return [p.stem for p in reversed(_saved(project))]


def load(project: Project, run: str) -> dict:
    if not RUN.fullmatch(run):
        raise LineageStoreError(f"{run!r} isn't a saved lineage graph's name (for example 20270104T090000Z)")
    path = folder(project) / f"{run}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise LineageStoreError(f"no readable saved lineage graph {run}") from None


def save(project: Project, report: LineageReport, keep: int) -> Path | None:
    data = report.as_dict()
    saved = _saved(project)
    if saved:
        try:
            if load(project, saved[-1].stem).get("content_fingerprint") == data["content_fingerprint"]:
                return None
        except (LineageStoreError, AttributeError):
            pass                                                         # unreadable: a new one is saved beside it
    stamp = report.checked_at.replace(":", "").replace("-", "")[:15] + "Z"
    path = folder(project) / f"{_new_name(saved, stamp)}.json"
    if not is_git_ignored(project, path):
        raise LineageStoreError(f"{project.rel(path)} is not git-ignored, so the graph was not saved: it can name your "
                                "organization's tables. Add scans/ to .gitignore")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.stem}.json.part")
    temporary.write_bytes(json_text(data).encode("utf-8"))
    os.replace(temporary, path)
    for old in _saved(project)[:-keep]:
        old.unlink()
    return path


def expected(project: Project) -> dict:
    return json.loads((project.root / EXPECTED).read_text(encoding="utf-8"))


def expected_rows(project: Project) -> list[dict]:
    return expected(project)["rows"]
