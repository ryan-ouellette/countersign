"""Where Power BI Service scans are saved (Connectors step C1a): scans/service/, one JSON file per run.

Not the ledger: the ledger holds only decisions people make (decision N11). A scan is a customer's metadata,
so the whole scans/ folder is git-ignored, fixture runs included, and save() refuses to write anywhere git
doesn't ignore. A file is written whole (temporary file, then rename), so a crash never leaves half a scan.

    new_run_id(adapter, started)   20261204T143005Z-fixture-3f9a1c: sorting names sorts by time
    save(project, scan, secrets)   adds run_id, checks the folder is ignored and that no secret or bearer token
                                   is in the text, writes; returns the path
    runs(project)                  saved run IDs, newest first
    load(project, run_id)          one saved scan
    latest(project)                the newest saved scan, or None
    latest_for(project, adapter)   the newest saved scan of one adapter, chosen by run ID without opening others (C3)
    prune(project, keep)           deletes all but the newest `keep` runs, never the newest complete run or the
                                   newest run of each adapter and tenant, and never a file whose name isn't a run ID
    run_lock(project)              one real scan at a time (scans/service/.lock); a lock older than 2 hours is
                                   left over from a crash and is taken over (C2). A tenant capture takes it too (C4b);
                                   a catalog read takes its own, in scans/catalog/ (C8a)

From Connectors C4b, tenant captures (countersign_core/tenant_capture.py) are kept in scans/tenant/ the same way:
runs, load, latest_for and prune take `where=TENANT_DIR`; prune(per_group=True) keeps `keep` runs per adapter and
tenant, so fixture pipeline runs can never push out a real tenant's captures. From C8a, catalog reads
(countersign_core/catalog_store.py) are kept in scans/catalog/ the same way, grouped by adapter and catalog_key. From L1,
activity captures (countersign_core/activity_capture.py) are kept in scans/activity/, pruned by day instead of by run;
they and the tenant captures are written by save_capture().

Counts shown anywhere come from a saved file's "counts", which service_scan.count() computed. Nothing here
reaches the network or the AI side.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import secrets as _random
import subprocess
import time
from pathlib import Path
from typing import Iterable

from .project import Project

SCANS_DIR = Path("scans") / "service"
TENANT_DIR = Path("scans") / "tenant"     # tenant captures (C4b)
ACTIVITY_DIR = Path("scans") / "activity"  # activity captures (L1)
RUN_ID = re.compile(r"(?P<at>\d{8}T\d{6}Z)-(?P<adapter>[a-z][a-z0-9_]{0,31})-(?P<tag>[0-9a-f]{6})")
# A bearer token (a JWT) as Microsoft sign-in issues: three base64url parts, the first starting eyJ.
TOKEN_SHAPED = re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]*")


class ScanStoreError(Exception):
    """A scan can't be saved or read. Nothing was written."""


def scans_dir(project: Project, where: Path = SCANS_DIR) -> Path:
    return project.root / where


def new_run_id(adapter: str, started: dt.datetime) -> str:
    stamp = started.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = f"{stamp}-{adapter}-{_random.token_hex(3)}"
    if not RUN_ID.fullmatch(run_id):
        raise ScanStoreError(f"not a valid run name for adapter {adapter!r}")
    return run_id


def after_saved(project: Project, started: dt.datetime, where: Path = SCANS_DIR) -> dt.datetime:
    """The time a new run ID is made from: when the run started, or one second after the newest saved run in `where`
    if that is as late, so a new run ID always sorts after every earlier one (two runs in one second would otherwise be
    ordered by their random tags, and "the newest" could be the wrong one). Used by scans, tenant captures and catalog
    reads."""
    for run_id in runs(project, where):
        match = RUN_ID.fullmatch(run_id)
        if match:
            newest = dt.datetime.strptime(match.group("at"), "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc)
            return newest + dt.timedelta(seconds=1) if newest >= started else started
    return started


def is_git_ignored(project: Project, path: Path) -> bool:
    """True only when git confirms the path is ignored in this project's repository."""
    try:
        rel = path.resolve().relative_to(project.root.resolve()).as_posix()
    except ValueError:
        return False
    try:
        run = subprocess.run(["git", "-C", str(project.root), "check-ignore", "-q", "--", rel],
                             capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return run.returncode == 0


def secret_problems(text: str, secrets: Iterable[str] = ()) -> list[str]:
    """Why this text must not be saved. Never repeats the secret or token it found."""
    problems = []
    if any(s and len(s) >= 8 and s in text for s in secrets):
        problems.append("it contains a sign-in secret")
    if TOKEN_SHAPED.search(text):
        problems.append("it contains something shaped like a bearer token")
    return problems


def save(project: Project, scan: dict, secrets: Iterable[str] = ()) -> Path:
    started = dt.datetime.strptime(scan["started_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    run_id = new_run_id(scan["adapter"], after_saved(project, started))
    folder = scans_dir(project)
    target = folder / f"{run_id}.json"
    if not is_git_ignored(project, target):
        raise ScanStoreError(f"{project.rel(target)} is not git-ignored, so the scan was not saved: a scan is a "
                             f"tenant's metadata and must never be committed. Add scans/ to .gitignore")
    record = {"scan_format": scan.get("scan_format", 1), "run_id": run_id,
              **{k: v for k, v in scan.items() if k not in ("scan_format", "run_id")}}
    _name_this_run(record, run_id)
    text = json.dumps(record, indent=1, ensure_ascii=False) + "\n"
    problems = secret_problems(text, secrets)
    if problems:
        raise ScanStoreError("the scan was not saved because " + " and ".join(problems))
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / f".{run_id}.json.part"
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, target)
    scan["run_id"] = run_id
    _name_this_run(scan, run_id)
    return target


def save_capture(project: Project, record: dict, where: Path, secrets: Iterable[str] = ()) -> Path:
    """Write one tenant capture (C4b) or activity capture (L1) whole (temporary file, then rename). Refused unless git
    ignores the file, and when a secret or anything shaped like a bearer token is in the text. Adds run_id to `record`."""
    started = dt.datetime.strptime(record["started_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    run_id = new_run_id(record["adapter"], after_saved(project, started, where))
    folder = scans_dir(project, where)
    target = folder / f"{run_id}.json"
    if not is_git_ignored(project, target):
        raise ScanStoreError(f"{project.rel(target)} is not git-ignored, so the capture was not saved: it "
                             "is a tenant's metadata and must never be committed. Add scans/ to .gitignore")
    out = {"capture_format": record.get("capture_format", 1), "run_id": run_id,
           **{k: v for k, v in record.items() if k not in ("capture_format", "run_id")}}
    text = json.dumps(out, indent=1, ensure_ascii=False) + "\n"
    problems = secret_problems(text, secrets)
    if problems:
        raise ScanStoreError("the capture was not saved because " + " and ".join(problems))
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / f".{run_id}.json.part"
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, target)
    record["run_id"] = run_id
    return target


THIS_RUN = "(this run)"          # service_scan.THIS_RUN: the run's own ID before it has one


def _name_this_run(record: dict, run_id: str) -> None:
    """Put the new run ID where a scan said "this run" (C2): each freshness entry it scanned, and full_scan_run when
    it is a full scan."""
    if record.get("full_scan_run") == THIS_RUN:
        record["full_scan_run"] = run_id
    for entry in (record.get("freshness") or {}).values():
        if isinstance(entry, dict) and entry.get("scanned_in") == THIS_RUN:
            entry["scanned_in"] = run_id


LOCK_FILE = ".lock"
LOCK_STALE_SECONDS = 2 * 3600


@contextlib.contextmanager
def run_lock(project: Project, where: Path = SCANS_DIR, what: str = "scan"):
    """Only one real scan of this project at a time, so two runs never build on the same base or race prune(). A
    catalog read (C8a) takes its own lock in scans/catalog/ (`where`), named a "catalog read" (`what`)."""
    folder = scans_dir(project, where)
    created = not folder.exists()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / LOCK_FILE
    for _ in range(2):
        try:
            handle = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                age = time.time() - path.stat().st_mtime
            except FileNotFoundError:
                continue
            if age < LOCK_STALE_SECONDS:
                raise ScanStoreError(f"another {what} is running ({project.rel(path)} is {int(age // 60)} minutes old). "
                                     "Wait for it to finish; if none is running, delete that file") from None
            path.unlink(missing_ok=True)                  # left over from a crash
    else:
        raise ScanStoreError(f"couldn't take {project.rel(path)}; try again")
    os.write(handle, f"a Countersign {what} is running\n".encode("utf-8"))
    os.close(handle)
    try:
        yield
    finally:
        path.unlink(missing_ok=True)
        if created and not any(folder.iterdir()):      # a run that saved nothing leaves nothing behind
            folder.rmdir()


def runs(project: Project, where: Path = SCANS_DIR) -> list[str]:
    folder = scans_dir(project, where)
    if not folder.is_dir():
        return []
    return sorted((p.stem for p in folder.glob("*.json") if RUN_ID.fullmatch(p.stem)), reverse=True)


def load(project: Project, run_id: str, where: Path = SCANS_DIR) -> dict:
    if not RUN_ID.fullmatch(run_id):
        raise ScanStoreError(f"{run_id!r} is not a run ID (for example 20261204T143005Z-fixture-3f9a1c)")
    path = scans_dir(project, where) / f"{run_id}.json"
    if not path.is_file():
        what = "capture" if where in (TENANT_DIR, ACTIVITY_DIR) else "scan"
        raise ScanStoreError(f"no saved {what} {run_id} in {project.rel(scans_dir(project, where))}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ScanStoreError(f"{project.rel(path)} is not valid JSON: {e}") from None


def latest(project: Project) -> dict | None:
    found = runs(project)
    return load(project, found[0]) if found else None


def latest_for(project: Project, adapter: str, where: Path = SCANS_DIR) -> dict | None:
    """The newest saved scan of one adapter, or None (Connectors C3: the Service rules read this). Picked by run ID, so
    no other adapter's file is ever opened: with the fixture adapter, a real tenant's scan is never read."""
    found = [r for r in runs(project, where) if (m := RUN_ID.fullmatch(r)) and m.group("adapter") == adapter]
    return load(project, found[0], where) if found else None


def group_of(run_id: str, saved: dict) -> tuple[str, str | None]:
    """Which tenant a saved scan belongs to, for pruning: its adapter, and its tenant_key once scans carry one
    (Connectors C2). A scan without a tenant_key is its adapter's "unknown tenant" group. A catalog read (C8a) is grouped
    by its catalog_key the same way, and a warehouse read (L2) by its warehouse's name in settings."""
    match = RUN_ID.fullmatch(run_id)
    adapter = str(saved.get("adapter") or (match.group("adapter") if match else "?"))
    key = saved.get("tenant_key", saved.get("catalog_key", saved.get("warehouse")))
    return adapter, key if isinstance(key, str) else None


def prune(project: Project, keep: int, where: Path = SCANS_DIR, *, per_group: bool = False,
          protect: Iterable[str] = ()) -> list[str]:
    """Delete all but the newest `keep` runs (with per_group, the newest `keep` of each adapter and tenant: C4b's
    captures). For each adapter and tenant, the newest complete run and the newest run are always kept, so a string
    of failed scans can never leave nothing to check against, and fixture runs (one per pipeline run) can never push
    out a real tenant's scans (Connectors C2). A file that can't be read, and any run in `protect`, is kept. Returns
    the run IDs deleted."""
    if keep < 1:
        raise ScanStoreError("keep must be at least 1")
    found = runs(project, where)
    kept = (set() if per_group else set(found[:keep])) | set(protect)
    per: dict[tuple, int] = {}
    seen_newest: set[tuple] = set()
    seen_complete: set[tuple] = set()
    for run_id in found:                                   # newest first
        try:
            saved = load(project, run_id, where)
        except ScanStoreError:
            kept.add(run_id)
            continue
        group = group_of(run_id, saved)
        if per_group:
            per[group] = per.get(group, 0) + 1
            if per[group] <= keep:
                kept.add(run_id)
        if group not in seen_newest:
            seen_newest.add(group)
            kept.add(run_id)
        if saved.get("complete") is True and group not in seen_complete:
            seen_complete.add(group)
            kept.add(run_id)
    removed = [r for r in found if r not in kept]
    for run_id in removed:
        (scans_dir(project, where) / f"{run_id}.json").unlink()
    return removed
