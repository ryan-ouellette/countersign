"""Where warehouse reads are saved (lineage step L2): scans/warehouse/, one JSON file per read, git-ignored, through the same store
as the Service scans (scan_store, where=WAREHOUSE_DIR).

    record_of(name, read, stand_in)   the saved form of one read of the warehouse `name`: parts, counts and the read itself
    save(project, record)          refused unless git ignores the file, or when a secret or token is in the text
    latest_for(project, reader, name)   the newest real read of one warehouse. A made-up one is never taken for a real one
    prune(project, keep)           keeps `keep` reads per warehouse, and each one's newest complete read
    usable(saved, max_age_hours, now)   the read, or why lineage can't use it ("not checked", never a guess). Its age is counted
                                   from when the answers were true, not from when they were saved: an old export stays old
    newer_than(saved, read)        whether a saved read holds newer answers than this one

Never the ledger and never AI: a read names an organization's tables, so it stays on this machine.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import scan_store
from .fingerprint import fingerprint
from .project import Project
from .warehouse import EXPORT_AGAIN, WarehouseRead, moment

WAREHOUSE_DIR = Path("scans") / "warehouse"
READ_FORMAT = 3                                      # 2: a Snowflake read's history (L2, commit 2). 3: how it was made
_TIME = "%Y-%m-%dT%H:%M:%SZ"


def now_text(now: dt.datetime | None = None) -> str:
    return (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc).strftime(_TIME)


def record_of(name: str, read: WarehouseRead, *, stand_in: bool, started_at: str | None = None) -> dict:
    data = read.as_dict()
    return {"read_format": READ_FORMAT, "adapter": read.reader, "warehouse": name, "stand_in": stand_in,
            "started_at": started_at or now_text(), "finished_at": now_text(), "complete": read.complete, "counts": read.counts(),
            "content_fingerprint": fingerprint(data), "read": data}


def save(project: Project, record: dict, secrets: Iterable[str] = ()) -> Path:
    return scan_store.save_capture(project, record, WAREHOUSE_DIR, secrets)


def runs(project: Project) -> list[str]:
    return scan_store.runs(project, WAREHOUSE_DIR)


def load(project: Project, run_id: str) -> dict:
    return scan_store.load(project, run_id, WAREHOUSE_DIR)


def latest_for(project: Project, reader: str, name: str, *, stand_in: bool = False) -> dict | None:
    for run_id in runs(project):
        match = scan_store.RUN_ID.fullmatch(run_id)
        if match and match.group("adapter") == reader:
            saved = load(project, run_id)
            if saved.get("warehouse") == name and bool(saved.get("stand_in", True)) == stand_in:
                return saved
    return None


def prune(project: Project, keep: int) -> list[str]:
    return scan_store.prune(project, keep, WAREHOUSE_DIR, per_group=True)


def lock(project: Project):
    return scan_store.run_lock(project, WAREHOUSE_DIR, "warehouse read")


def newer_than(saved: Mapping[str, Any] | None, read: WarehouseRead) -> bool:
    """A saved read whose date can't be told is no reason to refuse a new one."""
    held = saved.get("read") if saved else None
    at = moment(held.get("newest") or held.get("read_at")) if isinstance(held, dict) else None
    new = moment(read.newest or read.read_at)
    return at is not None and new is not None and at > new


def usable(saved: Mapping[str, Any] | None, max_age_hours: int, databases: list[str],
           now: dt.datetime | None = None) -> tuple[WarehouseRead | None, str | None]:
    if saved is None:
        return None, f"it hasn't been read yet: {EXPORT_AGAIN}"
    try:
        if saved["read_format"] != READ_FORMAT:
            raise ValueError
        read = WarehouseRead.from_dict(saved["read"])
        at = moment(read.read_at)
        if at is None:
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        return None, f"its newest read isn't in a form Countersign knows: {EXPORT_AGAIN}"
    if (now or dt.datetime.now(dt.timezone.utc)) - at > dt.timedelta(hours=max_age_hours):
        return None, f"its newest answers are from more than {max_age_hours} hours ago (max_age_hours): {EXPORT_AGAIN}"
    read.databases = list(databases)                 # what settings ask for now: one that wasn't read then is not known
    return read, None
