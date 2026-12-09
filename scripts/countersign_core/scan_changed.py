"""Changed-only Power BI Service scans (Connectors step C2, N-013): scan only the workspaces that changed since the last
saved snapshot, and merge them into it, so every saved scan stays a complete picture of the tenant.

    find_base(saved, adapter, tenant)  the newest saved snapshot of this adapter and tenant that a run can build on
    decide(base, options, hours, now)  changed, full (with the reason) or wait ("nothing to do yet")
    run_changed(scanner, base, ...)    list today's workspaces, ask which changed since the base started (less 30
                                       minutes), scan those plus new and stale ones, merge, and return one snapshot
    merge(base, new, ...)              each rescanned workspace's whole entry replaced, dropped ones removed, data
                                       sources kept, replaced or dropped by who uses them

The time used is Microsoft's (the real client's sign-in Date; the fixture's own clock), never guessed. Anything a
changed-only run can't do safely becomes a full scan, with the reason saved in kind_reason. A workspace whose rescan
failed keeps its older copy, marked stale with the reason, and the snapshot is incomplete, so every Service rule shows
"not checked" until a later run rescans it. Counts and parts are worked out again from the merged result; nothing is
added up. No network, nothing from the AI side.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Callable, Iterable

from . import service_scan as scan

OVERLAP = dt.timedelta(minutes=30)        # Microsoft: changes take up to 30 minutes to take effect
TOO_OLD = scan.SINCE_OLDEST - dt.timedelta(hours=1)   # keep off Microsoft's 30-day edge
MERGED_PARTS = scan.KNOWN_PARTS          # any other top-level part can't be merged: incomplete, next run full
USAGE_KEY = {"datasourceInstances": "datasourceUsages",
             "misconfiguredDatasourceInstances": "misconfiguredDatasourceUsages"}
WAIT, FULL, CHANGED = "wait", "full", "changed"


def parse_time(value) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except (TypeError, ValueError):
        return None


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


# ---------------------------------------------------------------- which snapshot to build on

def unusable_because(saved: dict, adapter: str, tenant_key: str | None) -> str | None:
    """Why a saved scan can't be a base, or None when it can."""
    if saved.get("adapter") != adapter:
        return "it is another adapter's scan"
    if scan.tenant_of(saved) is None or int(saved.get("scan_format") or 1) < 2:
        return "it was saved before changed-only scans (no tenant recorded)"
    if saved.get("tenant_key") != tenant_key:
        return "it is another tenant's scan"
    if not isinstance(saved.get("result"), dict) or not isinstance(saved["result"].get("workspaces"), list):
        return "it has no scan result"
    if parse_time(saved.get("server_started_at")) is None:
        return "it doesn't record Microsoft's start time"
    return None


def find_base(saved_scans: Iterable[dict], adapter: str, tenant_key: str | None) -> dict | None:
    """The newest usable snapshot; saved_scans newest first."""
    return next((s for s in saved_scans if unusable_because(s, adapter, tenant_key) is None), None)


def options_record(options: dict[str, bool], filters: dict[str, bool]) -> dict[str, bool]:
    return {**{k: bool(options[k]) for k in scan.OPTIONS}, **{k: bool(filters[k]) for k in scan.WORKSPACE_FILTERS}}


@dataclass(frozen=True)
class Decision:
    kind: str                              # changed, full or wait
    reason: str | None = None              # why full, or why wait
    since: dt.datetime | None = None       # modifiedSince, for changed
    base_started: dt.datetime | None = None


def decide(base: dict | None, options: dict[str, bool], full_every_hours: int, now: dt.datetime) -> Decision:
    """What a changed-only run should do, judged at `now` (Microsoft's time when known)."""
    if base is None:
        return Decision(FULL, "No earlier scan of this tenant to build on, so this is a full scan.")
    if base.get("needs_full"):
        return Decision(FULL, f"The last scan asked for a full scan next: {base['needs_full']}")
    if base.get("options") != options:
        return Decision(FULL, "The scan options or workspace filters changed since the last scan, so this is a full "
                              "scan.")
    started = parse_time(base.get("server_started_at"))
    if now - started < OVERLAP:
        ready = started + OVERLAP
        return Decision(WAIT, f"Nothing to do yet: the last scan started {int((now - started).total_seconds() // 60)} "
                              "minutes ago, and changes take up to 30 minutes to show. Run again after "
                              f"{ready.strftime('%H:%M')} UTC.", base_started=started)
    full_started = parse_time(base.get("full_scan_started_at")) or started
    hours = (now - full_started).total_seconds() / 3600
    if hours >= full_every_hours:
        return Decision(FULL, f"A full scan is due: the last one started {int(hours)} hours ago "
                              f"(service_scan.full_scan_every_hours is {full_every_hours}).")
    since = started - OVERLAP
    if since < now - TOO_OLD:
        return Decision(FULL, f"The last scan of this tenant is {int((now - started).total_seconds() // 86400)} days "
                              "old; Microsoft answers which workspaces changed only for the last 30 days, so this is "
                              "a full scan.")
    return Decision(CHANGED, since=since, base_started=started)


# ---------------------------------------------------------------- the merge

def _usages(workspaces: Iterable[dict], usage_key: str) -> set:
    return {u.get("datasourceInstanceId") for w in workspaces for kind in scan.ITEM_LISTS
            for item in w.get(kind) or [] for u in item.get(usage_key) or [] if isinstance(u, dict)}


def merge(base_result: dict, new_result: dict, today: list[str], replaced: set[str]) -> tuple[dict, list[str]]:
    """The merged result, and any top-level parts that can't be merged. Workspaces keep the base's order; new ones
    follow in today's order. A workspace not in `today` is dropped; one in `replaced` takes the new copy whole."""
    base_ws = {w.get("id"): w for w in base_result.get("workspaces") or []}
    new_ws = {w.get("id"): w for w in new_result.get("workspaces") or []}
    listed = set(today)
    order = [i for i in base_ws if i in listed] + [i for i in today if i not in base_ws]
    out = []
    for wid in order:
        if wid in replaced and wid in new_ws:
            out.append(new_ws[wid])
        elif wid in base_ws:
            out.append(base_ws[wid])
    merged: dict = {"workspaces": out}
    gone = [w for i, w in base_ws.items() if i not in listed or (i in replaced and i in new_ws)]
    for key, usage in USAGE_KEY.items():
        if key not in base_result and key not in new_result:
            continue
        by_id: dict = {}
        for d in base_result.get(key) or []:
            by_id[d.get("datasourceId")] = d
        for d in new_result.get(key) or []:
            by_id[d.get("datasourceId")] = d                 # the new copy wins, in the base's place
        used_before, used_now = _usages(gone, usage), _usages(out, usage)
        merged[key] = [d for i, d in by_id.items() if not (i in used_before and i not in used_now)]
    unmerged = sorted(k for k in set(base_result) | set(new_result) if k not in MERGED_PARTS)
    return merged, unmerged


def moved_items(workspaces: list[dict]) -> dict[str, list[str]]:
    """Item IDs (models, reports, dashboards, dataflows, datamarts) found in more than one workspace: id -> workspaces."""
    where: dict[str, list[str]] = {}
    for w in workspaces:
        for kind in scan.ITEM_LISTS:
            for item in w.get(kind) or []:
                if isinstance(item, dict) and item.get("id"):
                    where.setdefault(f"{kind}:{item['id']}", []).append(w.get("id"))
    return {k: v for k, v in where.items() if len(v) > 1}


# ---------------------------------------------------------------- the run

def _own(value, saved: dict):
    """A base's "(this run)" means the base's own run, never the new one (scan_store.save names only this run's)."""
    return saved.get("run_id") if value == scan.THIS_RUN else value


def freshness_of(saved: dict) -> dict[str, dict]:
    """Per workspace freshness, with a default for snapshots saved before freshness was recorded."""
    have = saved.get("freshness") if isinstance(saved.get("freshness"), dict) else {}
    default = {"scanned_in": saved.get("run_id"), "scanned_at": saved.get("server_started_at") or saved.get("started_at"),
               "stale": False}
    out = {}
    for w in (saved.get("result") or {}).get("workspaces") or []:
        entry = dict(have.get(w.get("id")) or default)
        entry["scanned_in"] = _own(entry.get("scanned_in"), saved)
        out[w.get("id")] = entry
    return out


def _failed_reasons(records: list[dict]) -> dict[str, str]:
    reasons: dict[str, str] = {}
    for r in records:
        if r.get("status") != scan.SUCCEEDED:
            for wid in r.get("workspace_ids") or []:
                reasons[wid] = f"batch {r.get('batch')} failed: {r.get('reason', 'no reason recorded')}"
    return reasons


def run_changed(scanner, base: dict | None, options: dict[str, bool], filters: dict[str, bool], *,
                full_every_hours: int, local_now: Callable[[], dt.datetime] | None = None,
                notify: Callable[[str], None] | None = None, started: dt.datetime | None = None,
                **scan_kwargs) -> dict | Decision:
    """A changed-only run. Returns the snapshot to save, or a Decision of kind wait (no call was made, or only the list
    call when Microsoft's time disagrees with ours). Falls back to a full scan, with kind_reason, whenever a changed-only
    run can't be done safely. scan_kwargs go to service_scan.run_scan (clock, timing, levels)."""
    say = notify or (lambda _m: None)
    started = started or scan.utc_now()
    opts = options_record(options, filters)
    # Before any call only our own clock is known (the fixture's is its "Microsoft's time"); it decides only "wait".
    fixture_clock = getattr(scanner, "server_now", None) if scanner.stand_in else None
    local = local_now or fixture_clock or scan.utc_now
    first = decide(base, opts, full_every_hours, local() or scan.utc_now())
    if first.kind == WAIT:
        return first                                          # no call made
    personal, inactive = filters["exclude_personal_workspaces"], filters["exclude_inactive_workspaces"]
    today = list(dict.fromkeys(scanner.modified_workspaces(personal, inactive)))   # also signs in: Microsoft's time
    server_now = getattr(scanner, "server_now", None)
    now = server_now() if server_now else None
    if now is None:
        decision = Decision(FULL, "Microsoft's sign-in answer had no readable Date, so Countersign can't ask which "
                                  "workspaces changed without guessing the time; this is a full scan.")
    else:
        decision = decide(base, opts, full_every_hours, now)
        if decision.kind == WAIT:
            return decision
    if decision.kind == FULL:
        say(decision.reason)
        result = scan.run_scan(scanner, options, filters, ids=today, started=started, notify=notify, **scan_kwargs)
        result["kind_reason"] = decision.reason
        return result

    changed = scanner.modified_workspaces(personal, inactive, since=decision.since)
    listed = set(today)
    base_result = base["result"]
    base_ws = {w.get("id"): w for w in base_result.get("workspaces") or []}
    before = freshness_of(base)
    modified = [i for i in dict.fromkeys(changed) if i in listed]
    new = [i for i in today if i not in base_ws]
    carried_stale = [i for i in today if i in base_ws and before.get(i, {}).get("stale")]
    rescan = list(dict.fromkeys(modified + new + carried_stale))
    dropped = [i for i in base_ws if i not in listed]
    say(f"Changed since {scan.iso(decision.since)}: {_plural(len(modified), 'workspace')}; "
        f"{_plural(len(new), 'new workspace')}; {len(carried_stale)} stale from the last run; "
        f"{len(dropped)} gone. Scanning {len(rescan)}.")

    part = scan.run_scan(scanner, options, filters, ids=rescan, started=started, notify=notify, **scan_kwargs)
    records = list(part["batches"])
    ok = {w.get("id") for w in part["result"]["workspaces"]}
    merged, unmerged = merge(base_result, part["result"], today, ok)

    extra = [i for i in dict.fromkeys(w for ids in moved_items(merged["workspaces"]).values() for w in ids)
             if i not in ok and i in listed]
    if extra:
        say(f"An item appears in two workspaces (it may have moved): rescanning {_plural(len(extra), 'more workspace')}.")
        part = scan.run_scan(scanner, options, filters, ids=extra, started=started, notify=notify,
                             first_batch=len(records) + 1, **scan_kwargs)
        records += part["batches"]
        more = {w.get("id") for w in part["result"]["workspaces"]}
        merged, unmerged2 = merge(merged, part["result"], today, more)
        unmerged = sorted(set(unmerged) | set(unmerged2))
        ok |= more
        rescan += [i for i in extra if i not in rescan]

    failed = _failed_reasons(records)
    for wid in rescan:
        if wid not in ok and wid not in failed:
            failed[wid] = "it didn't come back in the scan result"
    for ids in moved_items(merged["workspaces"]).values():
        for wid in ids:
            if wid not in ok:
                failed.setdefault(wid, "an item in it also appears in another workspace and couldn't be rescanned")

    scanned_at = part.get("server_started_at") or scan.iso(started)
    fresh: dict[str, dict] = {}
    for w in merged["workspaces"]:
        wid = w.get("id")
        if wid in ok and wid not in failed:
            fresh[wid] = {"scanned_in": scan.THIS_RUN, "scanned_at": scanned_at, "stale": False}
        elif wid in failed:
            fresh[wid] = {**before.get(wid, {}), "stale": True, "reason": failed[wid]}
        else:
            fresh[wid] = before[wid]
    stale = [wid for wid, f in fresh.items() if f.get("stale")]
    in_snapshot = {w.get("id") for w in merged["workspaces"]}
    missing = [i for i in today if i not in in_snapshot]

    parts = scan.work_out_parts(merged, options, records)
    if stale or missing:
        bits = []
        if stale:
            bits.append(f"{_plural(len(stale), 'workspace')} stale (an older copy is kept)")
        if missing:
            bits.append(f"{_plural(len(missing), 'workspace')} not scanned")
        parts["workspaces"] = {"status": scan.PARTIAL, "reason": "; ".join(bits) + "; the scan is incomplete"}
    needs_full = (f"the scan result has a part Countersign can't merge yet ({', '.join(unmerged)})" if unmerged else None)
    if needs_full:
        parts["workspaces"] = {"status": scan.PARTIAL, "reason": needs_full + "; the scan is incomplete"}

    snapshot = dict(part)
    snapshot.update({
        "kind": CHANGED,
        "kind_reason": None,
        "started_at": scan.iso(started),
        "built_from": base.get("run_id"),
        "full_scan_run": _own(base.get("full_scan_run"), base) or base.get("run_id"),
        "full_scan_started_at": base.get("full_scan_started_at") or base.get("server_started_at"),
        "modified_since": scan.iso(decision.since),
        "changes": {"listed": len(today), "modified": len(modified), "new": len(new), "stale_before": len(carried_stale),
                    "rescanned": len([i for i in rescan if i in ok and i not in failed]), "dropped": len(dropped),
                    "kept": len([i for i in in_snapshot if i not in rescan]), "stale": len(stale),
                    "rescanned_ids": [i for i in rescan if i in ok and i not in failed], "dropped_ids": dropped},
        "freshness": fresh,
        "complete": not stale and not missing and not unmerged,
        "missing_workspaces": len(missing),
        "batches": records,
        "parts": parts,
        "counts": scan.count(merged),
        "result": merged,
    })
    if needs_full:
        snapshot["needs_full"] = needs_full
    return snapshot


# ---------------------------------------------------------------- lines for the summary and the Status screen

def kind_line(saved: dict) -> str:
    """One line: what kind of run built this snapshot."""
    if scan.scan_kind(saved) == CHANGED:
        return (f"Changed-only, built from {saved.get('built_from')} (changes since {saved.get('modified_since')}); "
                f"last full scan {saved.get('full_scan_run')}")
    reason = saved.get("kind_reason")
    return "Full scan" + (f" ({reason})" if reason else "")


def changes_line(saved: dict) -> str | None:
    c = saved.get("changes")
    if scan.scan_kind(saved) != CHANGED or not isinstance(c, dict):
        return None
    return (f"Changes: {c.get('listed', 0)} workspaces listed, {c.get('modified', 0)} changed, {c.get('new', 0)} new, "
            f"{c.get('rescanned', 0)} rescanned, {c.get('dropped', 0)} dropped, {c.get('kept', 0)} kept as they were")


def stale_lines(saved: dict) -> list[str]:
    fresh = saved.get("freshness") if isinstance(saved.get("freshness"), dict) else {}
    stale = [f for f in fresh.values() if isinstance(f, dict) and f.get("stale")]
    if not stale:
        return []
    reasons = sorted({str(f.get("reason") or "no reason recorded") for f in stale})
    when = sorted({str(f.get("scanned_at")) for f in stale})
    return [f"Stale: {_plural(len(stale), 'workspace')} couldn't be rescanned ({'; '.join(reasons[:3])}). The older "
            f"cop{'y' if len(stale) == 1 else 'ies'} from {', '.join(when[:3])} are kept and marked stale, so every "
            "Service rule on this scan shows \"not checked\" until a run rescans them. The next changed-only run will."]
