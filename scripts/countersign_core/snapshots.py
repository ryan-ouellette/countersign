"""Signed-definition snapshots: the exact definition behind each signature, stored by its fingerprint.

The ledger holds only fingerprints. To show what changed since an item was signed, the signed
definition itself is kept in governance/signed/<hex>.json, where <hex> is the fingerprint without
its "sha256:" prefix (colons are not allowed in Windows file names).

Each file holds exactly the canonical JSON the fingerprint hashes, with no trailing newline, so the
SHA-256 of the file's bytes equals its name. Canonical JSON has no line breaks, so git's line-ending
conversion cannot alter it. Identical definitions share one file.

Writing order: signing.commit() writes snapshots first and appends to the ledger second, so a ledger
entry never points at a missing snapshot. Revoke entries need no snapshot.

The one-time backfill (plan_backfill / backfill) stores snapshots for the entries imported from the
old in-file signatures. It writes a file only when the item's current definition hashes to the
entry's existing fingerprint, and it never writes, edits or adds a ledger entry.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from . import ledger
from .fingerprint import canonical
from .items import Item, load_items
from .project import Project

PREFIX = "sha256:"


class SnapshotError(RuntimeError):
    pass


def _hex(fp: str) -> str:
    if not isinstance(fp, str) or not fp.startswith(PREFIX) or len(fp) != len(PREFIX) + 64:
        raise SnapshotError(f"not a sha256 fingerprint: {fp!r}")
    return fp[len(PREFIX):]


def snapshot_path(project: Project, fp: str) -> Path:
    return project.signed_dir / f"{_hex(fp)}.json"


def _bytes_hash(data: bytes) -> str:
    return PREFIX + hashlib.sha256(data).hexdigest()


def snapshot_bytes(item: Item) -> bytes:
    """The bytes stored for an item: the canonical JSON its fingerprint hashes."""
    return canonical(item.definition).encode("utf-8")


def write_snapshot(project: Project, item: Item) -> Path:
    """Store the item's definition under its fingerprint. Safe to call again: an existing file is checked."""
    data = snapshot_bytes(item)
    fp = item.fingerprint
    if _bytes_hash(data) != fp:      # cannot happen unless fingerprinting changes; refuse rather than guess
        raise SnapshotError(f"{item.id}: its definition does not hash to its fingerprint")
    path = snapshot_path(project, fp)
    if path.exists():
        if _bytes_hash(path.read_bytes()) != fp:
            raise SnapshotError(f"{project.rel(path)} exists but does not match its name; it has been altered")
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    if _bytes_hash(path.read_bytes()) != fp:
        path.unlink()
        raise SnapshotError(f"{project.rel(path)} did not read back correctly, so it was removed")
    return path


def read_snapshot(project: Project, fp: str) -> dict | None:
    """The signed definition for a fingerprint, or None when there is no snapshot. Refuses an altered file."""
    path = snapshot_path(project, fp)
    if not path.exists():
        return None
    data = path.read_bytes()
    if _bytes_hash(data) != fp:
        raise SnapshotError(f"{project.rel(path)} does not match its name; it has been altered")
    return json.loads(data.decode("utf-8"))


# ---------------------------------------------------------------- verify

@dataclass
class SnapshotReport:
    altered: list[str] = field(default_factory=list)     # files whose hash does not match their name
    missing: list[str] = field(default_factory=list)     # non-imported sign entries with no snapshot
    unreferenced: list[str] = field(default_factory=list)  # snapshots no entry refers to (not a failure)
    imported_without: list[str] = field(default_factory=list)  # imported entries still on the git fallback
    count: int = 0

    @property
    def ok(self) -> bool:
        return not self.altered and not self.missing


def _sign_entries(project: Project) -> list[dict]:
    return [e for e in ledger.entries(project.ledger) if e.get("action") == "sign"]


def verify_snapshots(project: Project | None = None) -> SnapshotReport:
    project = project or Project()
    report = SnapshotReport()
    files = sorted(project.signed_dir.glob("*.json")) if project.signed_dir.exists() else []
    report.count = len(files)
    on_disk = set()
    for f in files:
        name = PREFIX + f.stem
        on_disk.add(name)
        if _bytes_hash(f.read_bytes()) != name:
            report.altered.append(project.rel(f))
    referenced = set()
    for e in _sign_entries(project):
        fp = e.get("fingerprint")
        referenced.add(fp)
        if fp in on_disk:
            continue
        if e.get("method") == "imported":
            report.imported_without.append(e.get("item", "?"))
        else:
            report.missing.append(f"{e.get('item', '?')} ({fp})")
    report.unreferenced = sorted(project.rel(project.signed_dir / f"{n[len(PREFIX):]}.json")
                                 for n in on_disk - referenced)
    return report


# ---------------------------------------------------------------- one-time backfill

@dataclass
class BackfillPlan:
    project: Project
    to_write: list[tuple[str, Item]]       # (fingerprint, item) whose current definition matches the entry
    skipped: list[str]                     # entries left on the git fallback, with the reason
    already: list[str]                     # entries that already have their snapshot
    ledger_hash: str                       # SHA-256 of the ledger file when planned


def _file_hash(path: Path) -> str:
    return _bytes_hash(path.read_bytes()) if path.exists() else "missing"


def plan_backfill(project: Project | None = None) -> BackfillPlan:
    """Which imported entries can get an exact snapshot today. Writes nothing."""
    project = project or Project()
    items = load_items(project)
    to_write, skipped, already, planned = [], [], [], set()
    for e in _sign_entries(project):
        if e.get("method") != "imported":
            continue
        item_id, fp = e.get("item", "?"), e.get("fingerprint")
        if snapshot_path(project, fp).exists():
            already.append(item_id)
            continue
        item = items.get(item_id)
        if item is None:
            skipped.append(f"{item_id}: no longer exists")
            continue
        if _bytes_hash(snapshot_bytes(item)) != fp:
            skipped.append(f"{item_id}: edited since it was imported, so its signed definition is not on disk")
            continue
        if fp not in planned:
            planned.add(fp)
            to_write.append((fp, item))
        else:
            already.append(f"{item_id} (same definition as another entry)")
    return BackfillPlan(project, to_write, skipped, already, _file_hash(project.ledger))


def backfill(plan: BackfillPlan) -> list[Path]:
    """Write the planned snapshots. Never touches the ledger, and refuses if the ledger changed since planning."""
    project = plan.project
    if _file_hash(project.ledger) != plan.ledger_hash:
        raise SnapshotError("The ledger changed since the backfill was planned; plan again. Nothing written.")
    written = []
    for fp, item in plan.to_write:
        if _bytes_hash(snapshot_bytes(item)) != fp:
            raise SnapshotError(f"{item.id} changed since the backfill was planned; plan again. "
                                f"{len(written)} snapshot(s) were written before this.")
        written.append(write_snapshot(project, item))
    if _file_hash(project.ledger) != plan.ledger_hash:   # belt and braces: the backfill must never touch it
        raise SnapshotError("The ledger changed while the backfill ran. Check governance/signoffs.jsonl.")
    return written
