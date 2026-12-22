"""What was written to the catalog: reading governance/catalog_writes.jsonl (Connectors C8d). Reads only.

One JSON line per metric for each write or undo, one per refusal and one for what was left out of a real attempt. It is committed
to git, so it holds metric IDs, signed fingerprints and hashes of values: never a text, a name, a formula or a person in the
catalog. catalog_writes.py is the only code that adds lines. This module is apart from it so that the Status screen can read the
log without loading the writer.

    read_log(project)              (entries, why the log can't be read)
    last_change(entries, metric, field)   the newest write or undo of one field, or None
    last_write(project)            one line for the Status screen
    created(entries, catalog)      the metrics Countersign's own creates made: stable ID -> when, and the status word the catalog
                                   gave. That word is the one plain text in the log: the checks need it to tell a status the
                                   catalog gave by default from one a person set
    last_shell(entries, catalog, shell)   what became of one signed shell, or None
    counts(entries)                the numbers the AI exposure report shows
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass
from typing import Any

from .fingerprint import sha256_text
from .project import Project

WRITTEN, UNDONE, REFUSED, LEFT_OUT, NOT_KNOWN = "written", "undone", "refused", "left_out", "not_known"
CREATED = "created"
EVENTS = (WRITTEN, CREATED, UNDONE, REFUSED, LEFT_OUT, NOT_KNOWN)
CHANGES = (WRITTEN, CREATED, UNDONE, NOT_KNOWN)                 # events after which the catalog may hold something else


def value_sha(value: str | None) -> str | None:
    """None for an empty field, so "it was empty" can be told apart."""
    return sha256_text(value) if value else None


def when(at: str) -> dt.datetime | None:
    try:
        found = dt.datetime.fromisoformat(at)
    except (TypeError, ValueError):
        return None
    return found if found.tzinfo is not None else None


def _item_ok(item: Any, event: str) -> bool:
    if not isinstance(item, dict) or not isinstance(item.get("metric", item.get("shell")), str):
        return False
    if event == CREATED and not (isinstance(item.get("metric"), str) and isinstance(item.get("shell"), str)
                                 and isinstance(item.get("status"), (str, type(None)))):
        return False
    if event not in CHANGES:
        return True
    fields = item.get("fields")
    return isinstance(fields, dict) and all(isinstance(v, list) and len(v) == 2 and all(x is None or isinstance(x, str) for x in v)
                                            for v in fields.values())


def _readable(entry: Any) -> bool:
    return (isinstance(entry, dict) and entry.get("event") in EVENTS and when(entry.get("at")) is not None
            and isinstance(entry.get("items"), list) and all(_item_ok(i, entry["event"]) for i in entry["items"]))


def read_log(project: Project) -> tuple[list[dict], str | None]:
    """Every entry, oldest first. A line that can't be read is a problem: never skipped quietly."""
    path = project.catalog_writes_log
    if not path.exists():
        return [], None
    try:
        lines = path.read_bytes().decode("utf-8").split("\n")
    except (OSError, UnicodeDecodeError):
        return [], f"{project.rel(path)} can't be read"
    entries = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            entry = None
        if not _readable(entry):
            return [], f"{project.rel(path)} line {number} can't be read as a catalog write log entry"
        entries.append(entry)
    return entries, None


@dataclass(frozen=True)
class Change:
    event: str
    at: dt.datetime
    before: str | None                                 # hashes; None: the field was empty
    after: str | None
    backup_id: str | None


def last_change(entries: list[dict], catalog: str, metric: str, field: str) -> Change | None:
    for entry in reversed(entries):
        if entry["event"] not in CHANGES or entry.get("catalog") != catalog:
            continue
        for item in entry["items"]:
            if item.get("metric") == metric and field in item["fields"]:
                return Change(entry["event"], when(entry["at"]), *item["fields"][field], entry.get("backup_id"))
    return None


@dataclass(frozen=True)
class Created:
    at: dt.datetime
    metric: str | None                                 # None: no answer came, so its ID isn't known
    status: str | None                                 # the catalog's own word; None: not known
    name_sha: str | None                               # finds it by name when its ID isn't known
    shell: str = ""


def _made(entry: dict, item: dict) -> Created:
    return Created(when(entry["at"]), item.get("metric"), item.get("status"), item.get("name"), item["shell"])


def creates(entries: list[dict], catalog: str | None) -> list[Created]:
    """Every create that happened or may have, oldest first."""
    return [_made(e, i) for e in entries if e["event"] in (CREATED, NOT_KNOWN) and e.get("catalog") == catalog
            for i in e["items"] if i.get("shell")]


def last_shell(entries: list[dict], catalog: str | None, shell: str) -> Created | None:
    return next((c for c in reversed(creates(entries, catalog)) if c.shell == shell), None)


def created(entries: list[dict], catalog: str | None, metrics: list[dict]) -> dict[str, Created]:
    """Stable ID -> its create, among the metrics of a read. One whose answer never came is found by its name."""
    by_name = {value_sha(m.get("name")): m["uid"] for m in metrics}
    found = {c.metric or by_name.get(c.name_sha): c for c in creates(entries, catalog)}
    return {uid: c for uid, c in found.items() if uid is not None}


def counts(entries: list[dict]) -> dict[str, int]:
    """Runs counted by their backup (one per run); metrics and fields by item."""
    def of(event: str) -> list[dict]:
        return [e for e in entries if e["event"] == event]

    def metrics(event: str) -> int:
        return sum(len(e["items"]) for e in of(event))

    return {"writes": len({e.get("backup_id") for e in of(WRITTEN)}), "metrics": metrics(WRITTEN),
            "fields": sum(len(i["fields"]) for e in of(WRITTEN) for i in e["items"]), "created": metrics(CREATED),
            "undos": len({e.get("backup_id") for e in of(UNDONE)}), "put_back": sum(len(i["fields"]) for e in of(UNDONE) for i in e["items"]),
            "refusals": len(of(REFUSED)), "not_known": metrics(NOT_KNOWN)}


def last_write(project: Project) -> str:
    entries, problem = read_log(project)
    if problem:
        return f"Last write to the catalog: not checked: {problem}"
    done = [e for e in entries if e["event"] in CHANGES]
    if not done:
        return "Last write to the catalog: none yet"
    last = done[-1]
    run = [e for e in done if e.get("backup_id") == last["backup_id"]] if last.get("backup_id") else [last]
    total = sum(len(e["items"]) for e in run if e["event"] != NOT_KNOWN)
    unknown = sum(len(e["items"]) for e in run if e["event"] == NOT_KNOWN)
    new = sum(len(e["items"]) for e in run if e["event"] == CREATED)
    undo = any(e["event"] == UNDONE or e.get("undoes") for e in run)
    return (f"Last write to the catalog: {total} metric(s) {'put back' if undo else 'written'}"
            + (f", {new} of them new," if new else "") + f" on {last['at'][:10]} by "
            f"{last.get('run_by')}" + (f"; not checked: whether {unknown} more changed isn't known" if unknown else ""))
