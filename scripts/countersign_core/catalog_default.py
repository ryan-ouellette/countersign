"""Whether a metric's status is only what the catalog gave it when Countersign created it (Connectors C8d, commit 3;
docs/plans/catalog_writes.md section 6). Countersign never presents such a status as a person's approval.

    carry(project, record, previous)   when a read is saved: for each metric Countersign created, the status it was given and
                                       whether a saved read has seen it in another one that isn't accepted. The certified count
                                       leaves out what nobody approved
    states(entries, catalog, read)     the same for a read as it is now, from the write log and what the read carried over
    verdict(state, metric, statuses)   PROBLEM, NOT_KNOWN, CLEARED, or None: nothing special about this metric

A PROBLEM stays until a saved read, taken after the create, shows the metric in a status other than the one it was given and that
doesn't count as accepted. Each read carries over what the one before saw, because old reads are pruned; if they are lost, the
problem comes back. The read-back right after a create isn't a saved read, so it never clears anything. Countersign sees that a
status changed, never who changed it.

It reads the write log (governance/catalog_writes.jsonl), never the ledger, a catalog or AI, so any part may load it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from . import catalog_write_log
from .project import Project

WORDS = "{status} by catalog default, nobody signed off"
CLEARED_WORDS = "its status changed since Countersign created it; who approved it isn't recorded"
UNKNOWN_WORDS = ("Countersign created it, and no read saw its status change to {status}: whether a person or the catalog approved it "
                 "can't be told")
UNAPPROVED_TEXT = "nobody has approved the new text in the catalog"
NEXT = "in the catalog, set it to In Review by hand, then read the catalog once while it's In Review"
PROBLEM, NOT_KNOWN, CLEARED = "problem", "not_known", "cleared"
ACCEPTED = "accepted"


@dataclass(frozen=True)
class Created:
    given: str | None                                  # the status it was given; None: not known
    moved: bool = False                                # a saved read saw another status, one that isn't accepted


def _meaning(status: str | None, statuses: Mapping[str, str]) -> str | None:
    return statuses.get(status) if isinstance(status, str) else None


def states(entries: list[dict], record: Mapping[str, Any], earlier: Mapping[str, Any] | None = None) -> dict[str, Created]:
    """Stable ID -> Created, for the metrics of one read that Countersign created. earlier: the read saved before it."""
    from .catalog_store import _when
    metrics = {m["uid"]: m for m in (record.get("read") or {}).get("metrics") or []}
    statuses = (record.get("settings") or {}).get("statuses") or {}
    started, found = _when(record.get("started_at")), {}
    for uid, made in catalog_write_log.created(entries, record.get("catalog_key"), list(metrics.values())).items():
        metric = metrics.get(uid)
        if metric is None:
            continue
        before = ((earlier or {}).get("created") or {}).get(uid) or (record.get("created") or {}).get(uid) or {}
        status, after = metric.get("status"), started is not None and started >= made.at
        given = made.status or before.get("given") or (status if after else None)
        moved = before.get("moved") is True or (after and status is not None and given is not None
                                                and status.casefold() != given.casefold()
                                                and _meaning(status, statuses) not in (None, ACCEPTED))
        found[uid] = Created(given, moved)
    return found


def verdict(state: Created | None, metric: Mapping[str, Any], statuses: Mapping[str, str]) -> str | None:
    if state is None or metric.get("meaning") != ACCEPTED:
        return None
    if state.moved:
        return CLEARED
    return PROBLEM if state.given is None or _meaning(state.given, statuses) == ACCEPTED else NOT_KNOWN


def words(found: str, status: str | None) -> str:
    return {PROBLEM: WORDS, NOT_KNOWN: UNKNOWN_WORDS, CLEARED: CLEARED_WORDS}[found].format(status=status or "Accepted")


def given_problem(status: str | None, statuses: Mapping[str, str]) -> str | None:
    """What to say right after a create: the problem's words when the catalog gave the metric an accepted status."""
    return WORDS.format(status=status) if _meaning(status, statuses) == ACCEPTED else None


def carry(project: Project, record: dict, previous: Mapping[str, Any] | None) -> None:
    """Add to a read about to be saved what is known of the metrics Countersign created, and leave a status nobody is known to
    have chosen out of the certified count."""
    entries, problem = catalog_write_log.read_log(project)
    settings, counts = record.get("settings") or {}, record["counts"]
    metrics = (record.get("read") or {}).get("metrics") or []
    if problem:                                        # what is known is kept, and nothing counts as certified
        record["created"] = dict((previous or {}).get("created") or {})
        record["created_problem"] = problem
        if settings.get("certified_by") == "status":
            counts["metrics_certified"] = 0
        return
    found = states(entries, record, previous)
    kept = {uid: dict(s) for uid, s in ((previous or {}).get("created") or {}).items()}      # a metric this read doesn't show
    kept.update({uid: {"given": s.given, "moved": s.moved} for uid, s in found.items()})
    if not kept:
        return
    record["created"] = kept
    unproven = [m for m in metrics if verdict(found.get(m["uid"]), m, settings.get("statuses") or {}) in (PROBLEM, NOT_KNOWN)]
    counts["metrics_not_approved"] = len(unproven)
    if settings.get("certified_by") == "status":
        counts["metrics_certified"] -= sum(1 for m in unproven if m.get("certified"))


def summary_line(record: Mapping[str, Any]) -> str | None:
    if record.get("created_problem"):
        return f"  Certified: not checked: {record['created_problem']}"
    n = (record.get("counts") or {}).get("metrics_not_approved") or 0
    if not n:
        return None
    return (f"  PROBLEM: {n} metric{'' if n == 1 else 's'} Countersign created {'has' if n == 1 else 'have'} an accepted status "
            "that no person is known to have set (scan_catalog.py --checks says which); not counted as certified")
