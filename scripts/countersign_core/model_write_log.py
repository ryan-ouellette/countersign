"""What was written into Power BI model files: reading governance/model_writes.jsonl (Connectors C7). Reads only.

One JSON line per file for each write or undo, and one per refusal of a real attempt. It is committed to git, so it holds item
IDs, hashes and the signer, never a description, a metric ending or a link; for a model that isn't public, no item IDs. model_writeback.py is the only
code that adds lines. This module is apart from it so that the Status screen can read the log without loading the writer.

    read_log(project)      (entries, why the log can't be read)
    last_write(project)    one line for the Status screen
    endings_written(project)   the hashes of the metric endings written so far, so the reader still knows one after its
                           template changes (metric_ending.py)
    counts(entries)        the numbers the AI exposure report shows
"""

from __future__ import annotations

import json
from typing import Any

from .project import Project

WRITTEN, UNDONE, REFUSED, LEFT_OUT = "written", "undone", "refused", "left_out"
EVENTS = (WRITTEN, UNDONE, REFUSED, LEFT_OUT)


def _readable(entry: Any) -> bool:
    if not isinstance(entry, dict) or entry.get("event") not in EVENTS or not isinstance(entry.get("at"), str):
        return False
    items = entry.get("items", [])
    return isinstance(entry.get("count"), int) and isinstance(items, list) and all(isinstance(i, dict) for i in items)


def read_log(project: Project) -> tuple[list[dict], str | None]:
    """Every entry, oldest first. A line that can't be read is a problem: never skipped quietly."""
    path = project.model_writes_log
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
            return [], f"{project.rel(path)} line {number} can't be read as a write log entry"
        entries.append(entry)
    return entries, None


def endings_written(project: Project) -> set[str]:
    """Empty when the log can't be read: the Status screen says so, and nothing is written then."""
    return {i["ending_after"] for e in read_log(project)[0] if e["event"] in (WRITTEN, UNDONE) for i in e.get("items", [])
            if isinstance(i.get("ending_after"), str)}


def _changed(entry: dict, part: str) -> int:
    """How many items had one part changed: "" (the description), "ending_" or "link_" (from C8c). An entry that lists no items
    (a model that isn't public) holds descriptions only."""
    items = entry.get("items", [])
    moved = sum(i.get(f"{part}before") != i.get(f"{part}after") for i in items)
    if part:
        return moved
    only_others = sum(i.get("before") == i.get("after") and ("ending_after" in i or "link_after" in i) for i in items)
    return entry["count"] - only_others


def counts(entries: list[dict]) -> dict[str, int]:
    """Writes and undos counted by their backup (one per run); descriptions, metric endings and links by item."""
    def of(event: str) -> list[dict]:
        return [e for e in entries if e["event"] == event]

    def runs(event: str) -> int:
        return len({e.get("backup_id") for e in of(event)})

    def moved(event: str, part: str) -> int:
        return sum(_changed(e, part) for e in of(event))

    return {"writes": runs(WRITTEN), "descriptions": moved(WRITTEN, ""), "undos": runs(UNDONE), "put_back": moved(UNDONE, ""),
            "refusals": len(of(REFUSED)), "endings": moved(WRITTEN, "ending_"), "links": moved(WRITTEN, "link_"),
            "endings_put_back": moved(UNDONE, "ending_"), "links_put_back": moved(UNDONE, "link_")}


def last_write(project: Project) -> str:
    entries, problem = read_log(project)
    if problem:
        return f"Last write to a model file: not checked: {problem}"
    done = [e for e in entries if e["event"] in (WRITTEN, UNDONE)]
    if not done:
        return "Last write to a model file: none yet"
    last = done[-1]
    run = [e for e in done if e.get("backup_id") == last.get("backup_id")]
    total = sum(e["count"] for e in run)
    word = "measure(s) or other item(s)" if any(_changed(e, p) for e in run for p in ("ending_", "link_")) else "description(s)"
    what = "written to" if last["event"] == WRITTEN else "put back in"
    return (f"Last write to a model file: {total} {word} {what} {last.get('model')} on {last['at'][:10]} by "
            f"{last.get('run_by')}")
