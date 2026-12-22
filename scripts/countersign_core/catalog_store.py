"""Where catalog reads are saved (Connectors C8a, commit 2; docs/plans/catalog.md section 8): scans/catalog/, one JSON
file per read, git-ignored like the Service scans, through the same store (scan_store, where=CATALOG_DIR).

    record_of(read, started_at, finished_at, settings)   the saved form of one read: parts, counts, the read (people
                                   already only hashed refs), a fingerprint per item, the settings it was read with
    changes_since(record, previous)  what changed since the newest earlier read of the same adapter and catalog
                                   (R-063): per item kind, changed (with the fields), added, removed, and stamp only
                                   (the catalog's version or modified time moved, nothing governed did: a note)
    save(project, record)          refused unless git ignores the file, or when a secret or token is in the text
    runs, load, latest_for, resolve, prune(keep)   as the Service store; prune keeps `keep` reads per adapter and
                                   catalog, and each one's newest complete read
    freshness(saved, max_age_hours, now)   None, or why a read can't be used by the catalog checks ("not checked: ...")
    summary_lines(saved, model_keys)   what scan_catalog.py --read and --show print: counts only

Never the ledger (decision N11) and never AI: a read is metadata from a catalog, kept on this machine. Every count shown
comes from the saved file's "counts", which catalog.counts() computed.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import scan_store
from .catalog import MEANINGS, PARTS, CatalogRead, counts
from .project import Project

CATALOG_DIR = Path("scans") / "catalog"
READ_FORMAT = 1
KINDS = {"metrics": "metric", "terms": "term", "models": "model record"}
STAMP_FIELDS = ("version", "modified")              # the catalog's own stamps: never a governed change
PRESENT = "present"


class CatalogStoreError(scan_store.ScanStoreError):
    """A catalog read can't be saved or loaded. Nothing was written."""


# ---------------------------------------------------------------- the saved form

def _governed(item: Mapping[str, Any]) -> dict:
    """An item's governed fields: everything but its stamps, with each list of people replaced by how many there are
    (owners are counted by role, never compared by who)."""
    out = {}
    for key, value in item.items():
        if key in STAMP_FIELDS:
            continue
        if key == "attributes" and isinstance(value, dict):
            value = {f: (f"{len(v)} people" if _people_list(v) else v) for f, v in value.items()}
        elif key == "owners" and isinstance(value, list):
            value = f"{len(value)} people"
        out[key] = value
    return out


def _people_list(value: Any) -> bool:
    return (isinstance(value, list) and bool(value)
            and all(isinstance(x, str) and x.split(":", 1)[0] in ("user", "team") for x in value))


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]


def item_fingerprints(read_data: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    """Per kind, each item's stable ID -> a fingerprint of its governed fields."""
    return {kind: {item["uid"]: _hash(_governed(item)) for item in read_data.get(kind) or []} for kind in KINDS}


def record_of(read: CatalogRead, started_at: str, finished_at: str, settings: Mapping[str, Any],
              *, stand_in: bool = False, fixture_copy: str | None = None) -> dict:
    data = read.as_dict()
    record = {
        "read_format": READ_FORMAT,
        "adapter": read.adapter, "shape": read.shape, "catalog_key": read.catalog_key,
        "stand_in": stand_in,
        "started_at": started_at, "finished_at": finished_at,
        "complete": all(read.parts.get(p, {}).get("state") == PRESENT for p in PARTS),
        "parts": read.parts,
        "counts": counts(read),
        "settings": dict(settings),
        "read": {k: data[k] for k in ("capabilities", "metrics", "terms", "models", "unread_fields")},
        "fingerprints": item_fingerprints(data),
    }
    if read.metric_tags is not None:                # beside the counts: never part of "changed since the last read"
        record["metric_tags"] = read.metric_tags
    if fixture_copy:
        record["fixture_copy"] = fixture_copy
    record["content_fingerprint"] = content_fingerprint(record)
    return record


def content_fingerprint(record: Mapping[str, Any]) -> str:
    """What a read found, without when it ran: its parts, items and stamps."""
    return _hash({"parts": record.get("parts"), "read": record.get("read")})


def _stamps(record: Mapping[str, Any], kind: str) -> dict[str, tuple]:
    return {item["uid"]: tuple(item.get(f) for f in STAMP_FIELDS) for item in (record.get("read") or {}).get(kind) or []}


def _items(record: Mapping[str, Any], kind: str) -> dict[str, dict]:
    return {item["uid"]: item for item in (record.get("read") or {}).get(kind) or []}


def changed_fields(old: Mapping[str, Any], new: Mapping[str, Any]) -> list[str]:
    """Which governed fields differ; inside attributes, the attribute's own name (description is both, said once)."""
    a, b = _governed(old), _governed(new)
    found = {k for k in set(a) | set(b) if k != "attributes" and a.get(k) != b.get(k)}
    old_attrs, new_attrs = a.get("attributes") or {}, b.get("attributes") or {}
    found |= {k for k in set(old_attrs) | set(new_attrs) if old_attrs.get(k) != new_attrs.get(k)}
    return sorted(found)


def changes_since(record: Mapping[str, Any], previous: Mapping[str, Any] | None) -> dict:
    """What changed since `previous` (R-063). A kind whose part isn't present in both reads is not compared, with why;
    an item is never reported added or removed because a part was only partly read."""
    if previous is None:
        return {"since": None, "why": "no earlier read of this catalog"}
    out: dict[str, Any] = {"since": previous.get("run_id")}
    for kind in KINDS:
        states = {which: (r.get("parts") or {}).get(kind, {}).get("state") for which, r in
                  (("this read", record), ("the earlier read", previous))}
        bad = [f"part {kind} is {state or 'missing'} in {which}" for which, state in states.items() if state != PRESENT]
        if bad:
            out[kind] = {"not_compared": "; ".join(bad)}
            continue
        now_fp = (record.get("fingerprints") or {}).get(kind) or {}
        old_fp = (previous.get("fingerprints") or {}).get(kind) or {}
        now_items, old_items = _items(record, kind), _items(previous, kind)
        now_st, old_st = _stamps(record, kind), _stamps(previous, kind)
        changed = []
        for uid in sorted(set(now_fp) & set(old_fp)):
            if now_fp[uid] != old_fp[uid]:
                changed.append({"uid": uid, "fields": changed_fields(old_items.get(uid, {}), now_items.get(uid, {}))})
        out[kind] = {
            "changed": changed,
            "added": sorted(set(now_fp) - set(old_fp)),
            "removed": sorted(set(old_fp) - set(now_fp)),
            "stamp_only": sorted(uid for uid in set(now_fp) & set(old_fp)
                                 if now_fp[uid] == old_fp[uid] and now_st.get(uid) != old_st.get(uid)),
        }
    return out


# ---------------------------------------------------------------- the store (scans/catalog/, git-ignored)

def save(project: Project, record: dict, secrets: Iterable[str] = ()) -> Path:
    """Write one read whole (temporary file, then rename). Adds run_id to `record`."""
    started = dt.datetime.strptime(record["started_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    run_id = scan_store.new_run_id(record["adapter"], scan_store.after_saved(project, started, CATALOG_DIR))
    folder = scan_store.scans_dir(project, CATALOG_DIR)
    target = folder / f"{run_id}.json"
    if not scan_store.is_git_ignored(project, target):
        raise CatalogStoreError(f"{project.rel(target)} is not git-ignored, so the read was not saved: a catalog read "
                                "is an organization's metadata and must never be committed. Add scans/ to .gitignore")
    out = {"read_format": record.get("read_format", READ_FORMAT), "run_id": run_id,
           **{k: v for k, v in record.items() if k not in ("read_format", "run_id")}}
    text = json.dumps(out, indent=1, ensure_ascii=False) + "\n"
    problems = scan_store.secret_problems(text, secrets)
    if problems:
        raise CatalogStoreError("the read was not saved because " + " and ".join(problems))
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / f".{run_id}.json.part"
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, target)
    record["run_id"] = run_id
    return target


def runs(project: Project) -> list[str]:
    return scan_store.runs(project, CATALOG_DIR)


def load(project: Project, run_id: str) -> dict:
    return scan_store.load(project, run_id, CATALOG_DIR)


def resolve(project: Project, run_id: str) -> str:
    """A full run ID from a full one or its last six characters."""
    found = [r for r in runs(project) if r == run_id or (len(run_id) == 6 and r.endswith(run_id))]
    if len(found) == 1:
        return found[0]
    if not found:
        raise CatalogStoreError(f"no saved catalog read {run_id} in {project.rel(scan_store.scans_dir(project, CATALOG_DIR))}")
    raise CatalogStoreError(f"{run_id} matches {len(found)} saved reads: give the whole run ID")


def latest_for(project: Project, adapter: str, catalog_key: str | None = None) -> dict | None:
    """The newest saved read of one adapter (and catalog, when given), or None. Picked by run ID first, so a read of
    another adapter is never opened."""
    for run_id in runs(project):
        match = scan_store.RUN_ID.fullmatch(run_id)
        if not match or match.group("adapter") != adapter:
            continue
        saved = load(project, run_id)
        if catalog_key is None or saved.get("catalog_key") == catalog_key:
            return saved
    return None


def prune(project: Project, keep: int) -> list[str]:
    return scan_store.prune(project, keep, CATALOG_DIR, per_group=True)


def lock(project: Project):
    """One catalog read of this project at a time (scans/catalog/.lock)."""
    return scan_store.run_lock(project, CATALOG_DIR, "catalog read")


def _when(value: str | None) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def freshness(saved: Mapping[str, Any] | None, max_age_hours: int, now: dt.datetime | None = None) -> str | None:
    """None when the read can be used; otherwise why every catalog check on it is not checked."""
    if saved is None:
        return "not checked: no catalog read yet: run python scripts/scan_catalog.py --read"
    finished = _when(saved.get("finished_at"))
    if finished is None:
        return f"not checked: read {saved.get('run_id')} has no finish time"
    now = now or dt.datetime.now(dt.timezone.utc)
    if now - finished > dt.timedelta(hours=max_age_hours):
        return (f"not checked: no catalog read in the last {max_age_hours} hours (newest: {saved.get('run_id')}): run "
                "python scripts/scan_catalog.py --read")
    return None


# ---------------------------------------------------------------- what is printed (counts only)

def _plural(n: int, word: str, many: str | None = None) -> str:
    return f"{n} {word if n == 1 else (many or word + 's')}"


ADAPTER_LABEL = {"fixture": "fixture", "openmetadata": "OpenMetadata", "collibra": "Collibra"}


def headline(saved: Mapping[str, Any]) -> str:
    om = saved.get("openmetadata")
    if isinstance(om, Mapping):                   # a live read (C8b): the release and the base URL (this machine)
        return (f"Catalog read: OpenMetadata {om.get('version')} ({om.get('base_url')}), catalog "
                f"{saved.get('catalog_key')}, run {saved.get('run_id')}")
    kind = ", stand-in: the made-up catalog" if saved.get("stand_in") else ""
    copy = f", its {saved['fixture_copy']} copy" if saved.get("fixture_copy") else ""
    return (f"Catalog read: {ADAPTER_LABEL.get(saved.get('adapter'), saved.get('adapter'))} ({saved.get('shape')} "
            f"shape{kind}{copy}), catalog {saved.get('catalog_key')}, run {saved.get('run_id')}")


def parts_line(parts: Mapping[str, Mapping[str, Any]]) -> str:
    shown = []
    for part in PARTS:
        info = parts.get(part) or {"state": "missing", "why": "not asked for"}
        why = f" ({info['why']})" if info.get("state") != PRESENT and info.get("why") else ""
        shown.append(f"{part} {info.get('state')}{why}")
    return "Parts: " + ", ".join(shown) + "."


def _change_line(changes: Mapping[str, Any]) -> str:
    if not changes or changes.get("since") is None:
        return f"Changed since the last read: not compared ({(changes or {}).get('why', 'no earlier read')})"
    pieces = []
    for kind, word in KINDS.items():
        c = changes.get(kind) or {}
        if "not_compared" in c:
            pieces.append(f"{word}s not compared ({c['not_compared']})")
            continue
        fields = sorted({f for x in c.get("changed", []) for f in x["fields"]})
        if not any(c.get(k) for k in ("changed", "added", "removed", "stamp_only")):
            continue
        bits = [f"{len(c.get('changed', []))} changed" + (f" ({', '.join(fields)})" if fields else ""),
                f"{len(c.get('added', []))} added", f"{len(c.get('removed', []))} removed"]
        if c.get("stamp_only"):
            bits.append(f"{len(c['stamp_only'])} with only a new version stamp (a note, not a change)")
        pieces.append(f"{word}s: " + ", ".join(bits))
    return (f"Changed since the last read ({changes['since']}): " + ("; ".join(pieces) if pieces else "nothing"))


def summary_lines(saved: Mapping[str, Any], model_keys: set[str] | None = None, model_problem: str | None = None) -> list[str]:
    c = saved.get("counts") or {}
    settings = saved.get("settings") or {}
    by = c.get("metrics_by_meaning") or {}
    meanings = ", ".join(f"{m.replace('_', ' ')} {by.get(m, 0)}" for m in MEANINGS)
    from .catalog_openmetadata import source_lines
    lines = [headline(saved), parts_line(saved.get("parts") or {}), *source_lines(saved)]
    lines.append(f"  Metrics: {c.get('metrics', 0)} ({meanings}; status not in the map "
                 f"{c.get('metrics_status_not_in_map', 0)}; no status {c.get('metrics_no_status', 0)}; certified "
                 f"{c.get('metrics_certified', 0)})")
    from .catalog_default import summary_line
    not_approved = summary_line(saved)
    if not_approved:
        lines.append(not_approved)
    lines.append(f"           {c.get('metrics_with_id', 0)} with an ID, {c.get('metrics_without_id', 0)} with no ID yet")
    tags = saved.get("metric_tags")
    if isinstance(tags, Mapping):                 # none: a read saved before C8b commit 2, or Collibra's shape
        by_source = ", ".join(f"{source} {n}" for source, n in (tags.get("by_source") or {}).items())
        lines.append(f"  Metric tags: {tags.get('tags', 0)} on {_plural(tags.get('metrics', 0), 'metric')}"
                     + (f" ({by_source})" if by_source else ""))
    lines.append(f"  Terms: {c.get('terms', 0)} (kept apart from metrics; {c.get('terms_linked', 0)} linked to a metric)")
    records = [m.get("model_key") for m in (saved.get("read") or {}).get("models") or []]
    if model_keys is None:
        match = f"not compared with model_source.folders: {model_problem}" if model_problem else "not compared"
    else:
        on_disk = sum(1 for k in records if k in model_keys)
        match = (f"{on_disk} match{'es' if on_disk == 1 else ''} a model in model_source.folders, "
                 f"{len(records) - on_disk} {'doesn' if len(records) - on_disk == 1 else 'don'}'t")
    lines.append(f"  Models: {_plural(c.get('models', 0), 'catalog record')} ({match})")
    coverage = settings.get("coverage") or {}
    lines.append(f"  Coverage: {_plural(c.get('coverage_pairs', 0), 'metric-to-model pair')}, from "
                 f"{coverage.get('from')} {json.dumps(coverage.get('name'))}")
    lines.append(f"  People: {_plural(c.get('people', 0), 'person', 'people')} and {_plural(c.get('teams', 0), 'team')} "
                 "(owners and other roles): restricted, counted only, never named")
    lines.append(f"  Withheld: {_plural(c.get('values_withheld', 0), 'value')} with a person inside (not kept); "
                 f"{_plural(c.get('unread_fields', 0), 'unknown field')} left out")
    lines.append("  " + _change_line(saved.get("changes") or {}))
    statuses = settings.get("statuses") or {}
    mapped = ", ".join(f"{word} -> {meaning}" for word, meaning in statuses.items())
    certified = ("accepted" if settings.get("certified_by") == "status"
                 else f"the attribute {settings.get('certified_attribute')}")
    lines.append(f"Status map: {_plural(len(statuses), 'catalog status', 'catalog statuses')} mapped ({mapped}). "
                 f"Certified means: {certified}.")
    unmapped = sorted({m.get("status") for m in (saved.get("read") or {}).get("metrics") or []
                       if m.get("status") is not None and m.get("meaning") is None})
    if unmapped:
        lines.append(f"  {_plural(c.get('metrics_status_not_in_map', 0), 'metric has', 'metrics have')} a status not in "
                     f"the map ({', '.join(json.dumps(w) for w in unmapped)}): not checked until it is added to "
                     "catalog.statuses")
    return lines
