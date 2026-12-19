"""The fixture's expected model check results and the git-ignored results store (Connectors C5, commit 2). Kept apart
from model_rules.py so the model reader's modules open no file except through model_files.read_model_file.

    expected_rows(project)                  fixtures/powerbi_model/contoso/expected_checks.json
    compare_expected(result, rows)          differences from those rows (empty when they match)
    save_results(project, report, keep)     scans/model/<time>.json, only when the results changed; keeps the newest
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .fingerprint import canonical
from .model_rules import ModelReport, ModelResult
from .project import Project
from .quiet_write import write_json_if_changed

FIXTURE_EXPECTED = Path("fixtures") / "powerbi_model" / "contoso" / "expected_checks.json"
RESULTS_DIR = ("scans", "model")
RESULT_NAME = re.compile(r"(?P<stamp>\d{8}T\d{6}Z)(?:-(?P<n>\d+))?")


def expected_rows(project: Project) -> list[dict[str, Any]]:
    return json.loads((project.root / FIXTURE_EXPECTED).read_text(encoding="utf-8"))["rows"]


def compare_expected(result: ModelResult, rows: list[dict[str, Any]]) -> list[str]:
    """Differences between one model's findings and the expected rows (rule, subject, status, and optionally reasons
    and notes). Empty when they match exactly."""
    got = {(f.rule_id, f.subject): f for f in result.findings}
    want = {(r["rule"], r["subject"]): r for r in rows}
    diffs = []
    for key in sorted(set(got) | set(want)):
        g, w = got.get(key), want.get(key)
        if g is None:
            diffs.append(f"missing: {key[0]} {key[1]} (expected {w['status']})")
        elif w is None:
            diffs.append(f"unexpected: {key[0]} {key[1]} ({g.status})")
        elif g.status != w["status"]:
            diffs.append(f"{key[0]} {key[1]}: {g.status}, expected {w['status']}")
        else:
            for part in ("reasons", "notes"):
                if part in w and list(getattr(g, part)) != list(w[part]):
                    diffs.append(f"{key[0]} {key[1]}: {part} {getattr(g, part)}, expected {w[part]}")
    return diffs


def results_dir(project: Project) -> Path:
    return project.root.joinpath(*RESULTS_DIR)


def save_results(project: Project, report: ModelReport, keep_runs: int) -> Path | None:
    """Save the report as scans/model/<time>.json unless it says the same as the newest saved one (the time aside).
    Keeps the newest keep_runs files. Returns the file written, or None when nothing changed."""
    folder = results_dir(project)
    folder.mkdir(parents=True, exist_ok=True)
    data = report.as_dict()
    saved = _saved(folder)
    if saved:
        try:
            newest = json.loads(saved[-1].read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            newest = None
        if newest is not None and canonical({k: v for k, v in newest.items() if k != "checked_at"}) == \
                canonical({k: v for k, v in data.items() if k != "checked_at"}):
            return None
    stamp = report.checked_at.replace(":", "").replace("-", "").replace("+0000", "Z")[:15] + "Z"
    path = folder / f"{_new_name(saved, stamp)}.json"
    write_json_if_changed(path, data, ignore_keys=("checked_at",))
    for old in _saved(folder)[:-keep_runs]:
        old.unlink()
    return path


def _order(path: Path) -> tuple[str, int]:
    """A saved result's place in time: its stamp, then its number within that second (the plain name is 1; "-2" and
    "-002" are both 2, so older names still sort right)."""
    match = RESULT_NAME.fullmatch(path.stem)
    return match.group("stamp"), int(match.group("n") or 1)


def _saved(folder: Path) -> list[Path]:
    """Every saved result, oldest first. Only files named like one."""
    return sorted((p for p in folder.glob("*.json") if RESULT_NAME.fullmatch(p.stem)), key=_order)


def _new_name(saved: list[Path], stamp: str) -> str:
    """A name that sorts after every saved result: the plain stamp for the first in a second, then "-002", "-003" ...
    above the highest number already used in that second (a name freed by pruning is never used again). If the newest
    saved result's stamp is later than this one, its stamp is used."""
    if not saved:
        return stamp
    newest_stamp, newest_number = _order(saved[-1])
    if newest_stamp < stamp:
        return stamp
    return f"{newest_stamp}-{newest_number + 1:03d}"
