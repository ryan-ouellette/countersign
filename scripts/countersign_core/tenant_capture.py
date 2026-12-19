"""The tenant capture (Connectors step C4b, commit 1): what a Power BI and Fabric tenant says about itself, saved for the
rules that come next (R-070, R-079 names, R-083). Read only, metadata only, captured on its own (never inside a
Service scan), saved in the git-ignored scans/tenant/, never in the ledger (decision N11), never sent to AI.

Seven parts, each switched in organization.yml (tenant_capture):

    tenant_settings   Fabric admin: every tenant setting (security group names and IDs: restricted)
    connections       Fabric: named connections shared with the scanner only (credential details never saved)
    gateways          Fabric: gateways shared with the scanner only (public keys never saved)
    capacities        Power BI admin: capacities (admins: restricted)
    pipelines         Power BI admin: deployment pipelines with users and stages (users: restricted)
    apps              Power BI admin: apps (publisher: restricted)
    app_users         Power BI admin: each app's users (restricted), at most tenant_capture.max_app_user_calls

    FixtureTenant          the made-up tenant in fixtures/powerbi_service/contoso/tenant/ (no network)
    run_capture(...)       sign in for Power BI, then read each requested part; a part that fails is "missing" with
                           its reason and never an empty list, and the others carry on. One record
    save(project, record)  scans/tenant/RUN_ID.json, refused unless git ignores it and no secret is in it
    pieces(data, ...)      every text value with its level: restricted by where it sits or by an identity pattern
    counts(data, ...)      every count shown, worked out here by code
    summary_lines(saved)   what scan_service.py --tenant prints: counts, parts, people found; never a value

The real client is scripts/powerbi_admin_api.py (the one module on the network); scan_service.py builds it. Nothing
here imports a network library, the AI gateway or the MCP server.
"""

from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from . import scan_store
from .project import Project
from .service_scan import (FIXTURE_DIR, FIXTURE_TENANT, RESTRICTED, IdentityPatterns, Refused, ScanError,
                           iso, tenant_key_of, utc_now)

CAPTURE_FORMAT = 1
TENANT_DIR = scan_store.TENANT_DIR
FIXTURE_TENANT_DIR = FIXTURE_DIR / "tenant"
PARTS = ("tenant_settings", "connections", "gateways", "capacities", "pipelines", "apps", "app_users")
LIST_PARTS = PARTS[:-1]
FABRIC_PARTS = ("tenant_settings", "connections", "gateways")
PRESENT, PARTIAL, MISSING = "present", "partial", "missing"
LABELS = {"tenant_settings": "tenant settings", "connections": "connections", "gateways": "gateways",
          "capacities": "capacities", "pipelines": "pipelines", "apps": "apps", "app_users": "app users"}
SHARED_ONLY = ("connections", "gateways")          # Microsoft returns only what is shared with the caller
NEVER_SAVED = {"connections": ("credentialDetails",), "gateways": ("publicKey",)}
SHOWN_PROPERTY_TYPES = ("Boolean", "Integer")        # tenant setting property values that aren't restricted
SETTING_GROUP_KEYS = ("enabledSecurityGroups", "excludedSecurityGroups")
APP_USER_SHOWN = ("principalType", "appUserAccessRight")
FINGERPRINT_KEYS = ("capture_format", "adapter", "stand_in", "complete", "requested", "parts", "counts", "removed",
                    "data")
LIKELY = {
    "fabric": ('"Service principals can call Fabric public APIs" is off, or not applied to the scanner\'s security '
               'group; tenant settings may also need "Service principals can access read-only admin APIs" for that '
               "group. Settings can take a while to apply: wait and run again"),
    "powerbi": ('"Service principals can access read-only admin APIs" is off, or not applied to the scanner\'s '
                "security group. Settings can take a while to apply: wait and run again"),
}
SETUP = "docs/setup/powerbi-trial-tenant.md, 9g"


# ---------------------------------------------------------------- the fixture tenant

class FixtureTenant:
    """Answers like Microsoft's tenant calls, from a made-up tenant on disk (fixtures/powerbi_service/contoso/tenant/).
    Each file holds Microsoft's answers in order ("answers"; a Fabric list call's pages are joined by its
    continuationToken), so the same files feed the real client's tests through tests/fake_powerbi.py. No network."""

    name = "fixture"
    stand_in = True
    FILES = {"tenant_settings": "tenantsettings.json", "connections": "connections.json", "gateways": "gateways.json",
             "capacities": "capacities.json", "pipelines": "pipelines.json", "apps": "apps.json"}

    def __init__(self, folder: Path):
        self.folder = folder
        self.answers = {part: read_answers(folder / file) for part, file in self.FILES.items()}
        self.app_users = json.loads((folder / "app_users.json").read_text(encoding="utf-8"))["by_app"]
        self.server_started_at: str | None = None
        self.calls: dict[str, int] = {}

    def tenant_key(self) -> str:
        return tenant_key_of(FIXTURE_TENANT)

    def secrets(self) -> list[str]:
        return []

    def begin(self) -> None:
        self.server_started_at = iso(utc_now())

    def _count(self, name: str) -> None:
        self.calls[name] = self.calls.get(name, 0) + 1

    def fetch_tenant_part(self, part: str, max_pages: int, page_size: int = 1000) -> tuple[list, int, str | None]:
        pages = self.answers[part]
        items: list = []
        for n, answer in enumerate(pages[:max_pages]):
            self._count(part)
            items += copy.deepcopy(answer.get("value") or [])
            if not answer.get("continuationToken"):
                return items, n + 1, None
        return items, min(max_pages, len(pages)), f"stopped after {max_pages} pages (tenant_capture.max_pages)"

    def fetch_app_users(self, app_id: str) -> list:
        self._count("app_users")
        answer = self.app_users.get(app_id)
        if answer is None:
            raise ScanError("the fixture has no users for this app", "refused")
        return copy.deepcopy(answer.get("value") or [])

    def call_record(self) -> dict:
        return {"counts": dict(sorted(self.calls.items()))}


def read_answers(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    answers = data.get("answers")
    if not (isinstance(answers, list) and answers and all(isinstance(a, dict) for a in answers)):
        raise ValueError(f"{path.name} must hold a non-empty list of answers")
    return answers


def source_for(project: Project, adapter: str) -> FixtureTenant | None:
    """The fixture tenant, or None for "none". The real client is built by scan_service.py (powerbi_admin_api)."""
    if adapter == "none":
        return None
    if adapter == "fixture":
        return FixtureTenant(project.root / FIXTURE_TENANT_DIR)
    raise ValueError(f"adapters.service_scanner: {adapter} is built by scan_service.py (powerbi_admin_api.connect)")


# ---------------------------------------------------------------- running a capture

def _scope_of(part: str) -> str:
    return "fabric" if part in FABRIC_PARTS else "powerbi"


def _refused_reason(part: str, error: Refused) -> str:
    short = getattr(error, "short", None)
    if short:                                             # 403, or 401 twice: Microsoft said no to this call
        return f"{short}. Likely cause: {LIKELY[_scope_of(part)]} (see {SETUP})"
    return str(error)                                     # a refused sign-in: its message names the likely causes


def _strip(part: str, items: list[dict]) -> int:
    """Remove what is never saved (credential details, gateway public keys) from each item, in memory, before
    anything else sees it. Returns how many items had it."""
    removed = 0
    for item in items:
        found = False
        for key in NEVER_SAVED.get(part, ()):
            if key in item:
                del item[key]
                found = True
        removed += found
    return removed


def run_capture(source, requested: Mapping[str, bool], *, max_pages: int, max_app_user_calls: int,
                patterns: IdentityPatterns, unclassified_as: str = "confidential",
                started: dt.datetime | None = None, notify: Callable[[str], None] | None = None) -> dict:
    """One tenant capture. source.begin() signs in for Power BI first: if that is refused (Refused or any other
    ScanStopped), the whole capture stops and nothing is saved. After that, a part Microsoft refuses or can't answer
    is missing with its reason, and the others carry on. A part is never saved as an empty list when it failed."""
    say = notify or (lambda _m: None)
    started = started or utc_now()
    source.begin()
    data: dict[str, Any] = {}
    parts: dict[str, dict] = {}
    removed = {key: 0 for keys in NEVER_SAVED.values() for key in keys}
    for part in LIST_PARTS:
        if not requested.get(part):
            parts[part] = {"state": MISSING, "reason": f"not requested (tenant_capture.{part} is false)"}
            continue
        try:
            items, pages, partial = source.fetch_tenant_part(part, max_pages)
        except Refused as e:
            parts[part] = {"state": MISSING, "reason": _refused_reason(part, e)}
            say(f"{LABELS[part].capitalize()}: missing ({parts[part]['reason']})")
            continue
        except ScanError as e:
            parts[part] = {"state": MISSING, "reason": str(e)}
            say(f"{LABELS[part].capitalize()}: missing ({e})")
            continue
        for key in NEVER_SAVED.get(part, ()):
            removed[key] += _strip(part, items)
        data[part] = items
        parts[part] = {"state": PARTIAL if partial else PRESENT, "pages": pages}
        if partial:
            parts[part]["reason"] = partial
    _capture_app_users(source, requested, data, parts, max_app_user_calls, say)
    complete = all(parts[p]["state"] == PRESENT for p in PARTS if requested.get(p))
    record_calls = getattr(source, "call_record", None)
    record_responses = getattr(source, "responses_seen", None)
    extra = {"responses_seen": record_responses()} if record_responses else {}
    by_scope = getattr(source, "sign_ins_by_scope", None)
    return {
        "capture_format": CAPTURE_FORMAT,
        "adapter": source.name,
        "stand_in": bool(source.stand_in),
        "tenant_key": source.tenant_key(),
        "started_at": iso(started),
        "server_started_at": getattr(source, "server_started_at", None),
        "finished_at": iso(utc_now()),
        "complete": complete,
        "requested": {p: bool(requested.get(p)) for p in PARTS},
        "limits": {"max_pages": int(max_pages), "max_app_user_calls": int(max_app_user_calls)},
        "parts": parts,
        "counts": counts(data, patterns),
        "removed": removed,
        "calls": record_calls() if record_calls else {},
        **({"sign_ins": dict(sorted(by_scope.items()))} if by_scope else {}),
        "sensitivity": {"default": unclassified_as,
                        "note": "security group names and IDs, capacity admins, pipeline and app users, app publishers, "
                                "tenant setting values that aren't Boolean or Integer, and any value with a person "
                                "inside its text (an identity pattern matches) are restricted and never sent to AI; "
                                "credential details and gateway public keys are never saved. Readers classify again "
                                "with today's patterns (tenant_capture.pieces), never from this note"},
        "data": data,
        **extra,
    }


def _capture_app_users(source, requested, data, parts, max_calls: int, say) -> None:
    if not requested.get("app_users"):
        parts["app_users"] = {"state": MISSING, "reason": "not requested (tenant_capture.app_users is false)"}
        return
    if "apps" not in data:
        parts["app_users"] = {"state": MISSING, "reason": "needs the apps part, which is missing"}
        return
    apps = data["apps"]
    users: dict[str, list] = {}
    failed = 0
    for app in apps[:max_calls]:
        app_id = app.get("id")
        try:
            users[str(app_id)] = source.fetch_app_users(app_id)
        except (Refused, ScanError) as e:
            failed += 1
            if failed == 1:
                say(f"App users: one app's users couldn't be read ({getattr(e, 'short', None) or e})")
    data["app_users"] = users
    read, total = len(users), len(apps)
    if read == total:
        parts["app_users"] = {"state": PRESENT, "apps": total}
        if apps and parts["apps"]["state"] == PARTIAL:
            parts["app_users"] = {"state": PARTIAL, "apps": total, "reason": "the apps part is partial"}
        return
    why = []
    if total > max_calls:
        why.append(f"limit of {max_calls} calls (tenant_capture.max_app_user_calls)")
    if failed:
        why.append(f"{failed} failed")
    state = MISSING if read == 0 and failed else PARTIAL
    parts["app_users"] = {"state": state, "apps": total,
                          "reason": f"users read for {read} of {total} apps ({'; '.join(why)})"}
    if state == MISSING:
        del data["app_users"]


# ---------------------------------------------------------------- classification (R-037) and counts

def pieces(data: Mapping, unclassified_as: str, patterns: IdentityPatterns) -> list[tuple[str, str, str, tuple]]:
    """(path, text, level, pattern names) for every text value in a capture's data. Restricted by where it sits
    (security groups in tenant settings, a setting property whose type isn't Boolean or Integer, capacity admins and
    users, pipeline users, app publishers and users, app users except their type and access, anything under a part this version
    doesn't know) or by what it contains (an identity pattern matches anywhere in it: the whole value; the pattern
    names are given only then). Paths are Microsoft's keys; list positions and app IDs never appear."""
    out: list[tuple[str, str, str, tuple]] = []

    def add(path: tuple[str, ...], text: str, restricted: bool) -> None:
        if restricted:
            out.append(("/".join(path), text, RESTRICTED, ()))
            return
        found = patterns.found_in(text)
        out.append(("/".join(path), text, RESTRICTED if found else unclassified_as, found))

    def walk(node: Any, path: tuple[str, ...], restricted: bool) -> None:
        if isinstance(node, dict):
            if path[:1] == ("tenant_settings",) and path[-1:] == ("properties",):
                shown = node.get("type") in SHOWN_PROPERTY_TYPES
                for key, value in node.items():
                    walk(value, path + (str(key),), restricted or (key == "value" and not shown))
                return
            for key, value in node.items():
                walk(value, path + (str(key),), restricted or _restricted_key(path, str(key)))
        elif isinstance(node, list):
            for item in node:
                walk(item, path, restricted)
        elif isinstance(node, str):
            add(path, node, restricted)

    for part, value in data.items():
        if part == "app_users":
            for users in (value or {}).values():
                for user in users or []:
                    for key, field in (user.items() if isinstance(user, dict) else ()):
                        walk(field, ("app_users", str(key)), key not in APP_USER_SHOWN)
        else:
            walk(value, (str(part),), part not in LIST_PARTS)
    return out


def _restricted_key(path: tuple[str, ...], key: str) -> bool:
    part = path[0] if path else ""
    return ((part == "tenant_settings" and key in SETTING_GROUP_KEYS)
            or (part == "capacities" and len(path) == 1 and key in ("admins", "users"))
            or (part == "pipelines" and len(path) == 1 and key == "users")
            or (part == "apps" and len(path) == 1 and key in ("publishedBy", "users")))


ALIAS_KEYS = ("graphId", "identifier", "emailAddress")     # forms of one principal that can be matched safely


def _aliases(user: Mapping) -> set[str]:
    """The forms of one principal that identify it: Microsoft's graph ID, its identifier (a sign-in name or an object
    ID) and its address. Never a display name: two people can share one."""
    return {v.strip().lower() for k in ALIAS_KEYS if isinstance(v := user.get(k), str) and v.strip()}


def _distinct(entries: list[set[str]]) -> int:
    """How many principals a list of alias sets stands for: two entries sharing any alias are one (merged in memory,
    never saved)."""
    groups: list[set[str]] = []
    for aliases in entries:
        if not aliases:
            continue
        joined = [g for g in groups if g & aliases]
        merged = set(aliases).union(*joined)
        groups = [g for g in groups if not any(g is j for j in joined)] + [merged]
    return len(groups)


def people_and_groups(data: Mapping) -> tuple[int, int]:
    """Distinct people and groups in a capture's data, worked out in memory. People: capacity admins, app publishers,
    and pipeline and app users of type User; groups: tenant settings' security groups, and pipeline and app users of
    type Group. The same person written as a graph ID, a sign-in name or an address in different parts (an app user
    is listed with all three; a pipeline user and a capacity admin with one) is counted once. A publisher or admin
    given only as a display name can't be matched safely, so it may be counted again."""
    people: list[set[str]] = []
    groups: list[set[str]] = []
    for capacity in data.get("capacities") or []:
        if isinstance(capacity, dict):
            people += [{a.strip().lower()} for a in capacity.get("admins") or [] if isinstance(a, str) and a.strip()]
    for app in data.get("apps") or []:
        if isinstance(app, dict) and isinstance(app.get("publishedBy"), str) and app["publishedBy"].strip():
            people.append({app["publishedBy"].strip().lower()})
    principals = [u for p in data.get("pipelines") or [] if isinstance(p, dict) for u in p.get("users") or []
                  if isinstance(u, dict)]
    principals += [u for users in (data.get("app_users") or {}).values() for u in users or [] if isinstance(u, dict)]
    for user in principals:
        aliases = _aliases(user) or ({f"name:{user['displayName'].strip().lower()}"}
                                     if isinstance(user.get("displayName"), str) and user["displayName"].strip() else set())
        if user.get("principalType") == "Group":
            groups.append(aliases)
        elif user.get("principalType") == "User":
            people.append(aliases)
    for setting in data.get("tenant_settings") or []:
        for list_key in SETTING_GROUP_KEYS:
            for group in (setting.get(list_key) or []) if isinstance(setting, dict) else []:
                if isinstance(group, dict):
                    groups.append(_aliases(group) or ({f"name:{group['name'].strip().lower()}"}
                                                      if isinstance(group.get("name"), str) and group["name"].strip()
                                                      else set()))
    return _distinct(people), _distinct(groups)


def counts(data: Mapping, patterns: IdentityPatterns) -> dict[str, int]:
    """Every count a capture shows. People and groups: people_and_groups. Distinct, never named. A part that wasn't
    captured has no count at all (never 0, which would read as "none found")."""
    people, groups = people_and_groups(data)
    app_users = data.get("app_users") or {}
    users = {"app_users": sum(len(v or []) for v in app_users.values()), "apps_with_users_read": len(app_users)}
    return {
        **{part: len(data.get(part) or []) for part in LIST_PARTS if part in data},
        **(users if "app_users" in data else {}),
        "people": people,
        "groups": groups,
        "people_in_text": sum(1 for *_, found in pieces(data, "confidential", patterns) if found),
    }


def content_fingerprint(record: Mapping) -> str:
    """What a capture found, without when it ran or how (times, calls and shapes left out)."""
    content = {k: record.get(k) for k in FINGERPRINT_KEYS}
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]


# ---------------------------------------------------------------- the store (scans/tenant/, git-ignored)

def save(project: Project, record: dict, secrets: Iterable[str] = ()) -> Path:
    """Write one capture whole (temporary file, then rename). Refused unless git ignores the file, and when a secret
    or anything shaped like a bearer token is in the text. Adds run_id to `record`."""
    started = dt.datetime.strptime(record["started_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    run_id = scan_store.new_run_id(record["adapter"], scan_store.after_saved(project, started, TENANT_DIR))
    folder = scan_store.scans_dir(project, TENANT_DIR)
    target = folder / f"{run_id}.json"
    if not scan_store.is_git_ignored(project, target):
        raise scan_store.ScanStoreError(f"{project.rel(target)} is not git-ignored, so the capture was not saved: it "
                                        "is a tenant's metadata and must never be committed. Add scans/ to .gitignore")
    out = {"capture_format": record.get("capture_format", CAPTURE_FORMAT), "run_id": run_id,
           **{k: v for k, v in record.items() if k not in ("capture_format", "run_id")}}
    text = json.dumps(out, indent=1, ensure_ascii=False) + "\n"
    problems = scan_store.secret_problems(text, secrets)
    if problems:
        raise scan_store.ScanStoreError("the capture was not saved because " + " and ".join(problems))
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / f".{run_id}.json.part"
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, target)
    record["run_id"] = run_id
    return target


def runs(project: Project) -> list[str]:
    return scan_store.runs(project, TENANT_DIR)


def load(project: Project, run_id: str) -> dict:
    return scan_store.load(project, run_id, TENANT_DIR)


def latest_for(project: Project, adapter: str) -> dict | None:
    return scan_store.latest_for(project, adapter, TENANT_DIR)


def prune(project: Project, keep: int, protect: Iterable[str] = ()) -> list[str]:
    """Keep the newest `keep` captures of each adapter and tenant (and each one's newest complete capture), and every
    run in `protect` (the captures a tenant settings baseline was set from: tenant_rules.protected_runs)."""
    return scan_store.prune(project, keep, TENANT_DIR, per_group=True, protect=protect)


# ---------------------------------------------------------------- what is printed

def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def counts_line(c: Mapping[str, int], parts: Mapping[str, dict] | None = None) -> str:
    def shown(part: str, text: str) -> str:
        if parts is not None and (parts.get(part) or {}).get("state") == MISSING:
            return f"{LABELS[part]} not captured"
        return text
    return ", ".join([
        shown("tenant_settings", f"tenant settings {c.get('tenant_settings', 0)}"),
        shown("connections", f"connections {c.get('connections', 0)} (shared with the scanner only)"),
        shown("gateways", f"gateways {c.get('gateways', 0)} (shared with the scanner only)"),
        shown("capacities", f"capacities {c.get('capacities', 0)}"),
        shown("pipelines", f"pipelines {c.get('pipelines', 0)}"),
        shown("apps", f"apps {c.get('apps', 0)}"),
        shown("app_users", f"app users {c.get('app_users', 0)} (of {c.get('apps_with_users_read', 0)} apps read)"),
    ])


def parts_lines(parts: Mapping[str, dict]) -> list[str]:
    missing = [f"{LABELS.get(p, p)} ({i.get('reason', '')})" for p, i in parts.items() if i.get("state") == MISSING
               and not str(i.get("reason", "")).startswith("not requested")]
    off = [LABELS.get(p, p) for p, i in parts.items() if str(i.get("reason", "")).startswith("not requested")]
    partial = [f"{LABELS.get(p, p)} ({i.get('reason', '')})" for p, i in parts.items() if i.get("state") == PARTIAL]
    lines = [f"Missing parts: {'; '.join(missing) if missing else 'none'}",
             f"Partial parts: {'; '.join(partial) if partial else 'none'}"]
    if off:
        lines.append(f"Not requested: {', '.join(off)}")
    return lines


def summary_lines(saved: Mapping) -> list[str]:
    """Counts, parts, people and calls of a saved capture. Never a value, a name, a group or a path."""
    state = "complete" if saved.get("complete") is True else "INCOMPLETE"
    c = saved.get("counts") or {}
    removed = saved.get("removed") or {}
    lines = [f"Run {saved.get('run_id')}: {state} ({saved.get('started_at')} to {saved.get('finished_at')})"]
    if saved.get("stand_in"):
        lines.append("Stand-in: the made-up fixture tenant, not a real tenant")
    lines.append(f"Captured: {counts_line(c, saved.get('parts'))}")
    lines += parts_lines(saved.get("parts") or {})
    people, groups = (people_and_groups(saved["data"]) if isinstance(saved.get("data"), dict)
                      else (c.get("people", 0), c.get("groups", 0)))
    lines.append(f"People found: {people} (classified restricted; one person written as a graph ID, sign-in name or "
                 f"address in several places is counted once). Groups found: {groups}. "
                 f"Values with a person inside text: {c.get('people_in_text', 0)}")
    lines.append(f"Never saved: credential details removed from {_plural(removed.get('credentialDetails', 0), 'connection')}; "
                 f"public keys removed from {_plural(removed.get('publicKey', 0), 'gateway')}")
    calls = (saved.get("calls") or {}).get("counts") or {}
    if calls and saved.get("adapter") != "fixture":
        sign_ins = saved.get("sign_ins") or {}
        signed = f"sign-in {calls.get('token', 0)}" + (
            f" (Power BI {sign_ins.get('powerbi', 0)}, Fabric {sign_ins.get('fabric', 0)})" if sign_ins else "")
        lines.append("Calls: " + ", ".join([signed] + [f"{k} {v}" for k, v in calls.items() if k != "token"])
                     + " (all inside Microsoft's limits)")
    lines.append(f"Content fingerprint: {content_fingerprint(saved)}")
    if saved.get("complete") is not True:
        lines.append("Every rule that needs a missing or partial part shows \"not checked\" on this capture.")
    return lines


# ---------------------------------------------------------------- Microsoft's setting catalogue (--setting-names)

SETTING_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_.\-]{0,127}\Z")
SETTING_TITLE = re.compile(r"[ -~]{1,200}\Z")          # printable ASCII only


def setting_names_lines(saved: Mapping) -> list[str]:
    """Microsoft's own catalogue of tenant settings from a capture, the same in every tenant: settingName, title,
    tenantSettingGroup, and each property's name and type. Never enabled, scope, groups, delegation or a property
    value. A name that isn't a plain word, or a title that isn't plain printable text, is not shown."""
    settings = (saved.get("data") or {}).get("tenant_settings")
    if settings is None:
        return [f"Run {saved.get('run_id')}: the tenant settings part is missing, so there is no catalogue to show."]
    lines = [f"Run {saved.get('run_id')}: {len(settings)} tenant settings (Microsoft's names, titles, groups and "
             "property names and types only; no state, scope, group or value)", ""]
    for s in sorted(settings, key=lambda x: (str(x.get("tenantSettingGroup")), str(x.get("settingName")))):
        name = s.get("settingName")
        title = s.get("title")
        group = s.get("tenantSettingGroup")
        shown_name = name if isinstance(name, str) and SETTING_WORD.match(name) else "(name not shown)"
        shown_title = title if isinstance(title, str) and SETTING_TITLE.match(title) else "(title not shown)"
        shown_group = group if isinstance(group, str) and SETTING_WORD.match(group) else "(group not shown)"
        props = []
        for p in s.get("properties") or []:
            pname, ptype = (p.get("name"), p.get("type")) if isinstance(p, dict) else (None, None)
            props.append(f"{pname if isinstance(pname, str) and SETTING_WORD.match(pname) else '(name not shown)'}:"
                         f"{ptype if isinstance(ptype, str) and SETTING_WORD.match(ptype) else '(type not shown)'}")
        lines.append(f"{shown_group}  {shown_name}  \"{shown_title}\"" + (f"  [{', '.join(props)}]" if props else ""))
    lines += ["", "No state, scope, group, delegation or value was printed."]
    return lines
