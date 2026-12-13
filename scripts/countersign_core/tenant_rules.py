"""The tenant settings rules (Connectors step C4b, commit 2): the baseline (R-070) and the rulebook (R-083), judged on a
saved tenant capture. No Microsoft call: a capture taken while a tenant existed can be judged later, as of its own time.

    service.tenant.baseline   each tenant setting against the baseline: unchanged passes, changed fails; a setting
                              Microsoft added is a note (or a failure: new_settings: fail), one the baseline has that is
                              no longer returned is counted on a tenant row (removed_settings)
    service.tenant.settings   each setting the rulebook names (service_rules.tenant_settings.expected): on or off, for
                              the whole organization or for security groups, excluded groups, who may override it

    set_baseline(project, run_id)   scans/tenant/baseline.json from one saved capture (git-ignored; the previous one is
                                    kept once as baseline.previous.json). The fixture's baseline is committed instead:
                                    fixtures/powerbi_service/contoso/tenant/baseline.json
    load_input(project, adapter, run_id)   the capture (the newest of the adapter, or a named one) and its baseline
    evaluate(inp, book, now, enabled)      rows for service_rules.py to show; reads no file

Findings name Microsoft's settingName and title only, and count security groups: never a group's name or graphId, and
never a property value unless its type is Boolean or Integer. Nothing here reaches AI or the ledger (decision N11), and
nothing imports the network client, the AI gateway or Streamlit.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from . import rules
from . import scan_store
from . import tenant_capture
from .project import Project
from .rules import Result
from .service_scan import IdentityPatterns, iso

BASELINE = "service.tenant.baseline"
SETTINGS = "service.tenant.settings"
TENANT_RULES = (BASELINE, SETTINGS)
BASELINE_FORMAT = 1
BASELINE_FILE = "baseline.json"
PREVIOUS_FILE = "baseline.previous.json"
FIXTURE_BASELINE = tenant_capture.FIXTURE_TENANT_DIR / BASELINE_FILE
REAL = "powerbi_admin_api"
PART = "tenant_settings"

SCOPES = ("whole_organization", "specific_groups", "any")
EXCLUDED_CHOICES = ("allowed", "not_allowed")
DELEGATION_KEYS = {"capacity": "delegateToCapacity", "domain": "delegateToDomain", "workspace": "delegateToWorkspace"}
DELEGATION_WHO = {"capacity": "capacity admins", "domain": "domain admins", "workspace": "workspace admins"}
CHANGE_CHOICES = ("note", "fail")
MAX_EXPECTED = 500
SHOWN_VALUE = re.compile(r"-?\d{1,18}|true|false|True|False")
NAME_HIDDEN = "(name not shown)"
SET_BASELINE = "python scripts/scan_service.py --tenant --set-baseline"


class BaselineError(Exception):
    """A baseline can't be set or read. Nothing was written."""


# ---------------------------------------------------------------- the rulebook part (organization.yml, service_rules)

@dataclass(frozen=True)
class Expectation:
    setting: str
    enabled: bool
    scope: str = "any"                        # whole_organization | specific_groups | any (only when enabled)
    excluded_groups: str = "allowed"          # allowed | not_allowed (only when enabled)
    delegation: tuple[tuple[str, bool], ...] = ()   # (capacity|domain|workspace, may be turned on)


@dataclass(frozen=True)
class TenantBook:
    baseline_enabled: bool = True
    new_settings: str = "note"
    removed_settings: str = "note"
    expected: tuple[Expectation, ...] = ()
    max_age_hours: int = 168


def book_from(block: Mapping, max_age_hours: int) -> TenantBook:
    """service_rules.tenant_settings (already checked by settings.py) and tenant_capture.max_age_hours."""
    base = block["baseline"]
    return TenantBook(
        baseline_enabled=bool(base["enabled"]), new_settings=base["new_settings"],
        removed_settings=base["removed_settings"], max_age_hours=int(max_age_hours),
        expected=tuple(Expectation(setting=str(e["setting"]), enabled=bool(e["enabled"]),
                                   scope=e.get("scope", "any"), excluded_groups=e.get("excluded_groups", "allowed"),
                                   delegation=tuple((k, bool(v)) for k, v in (e.get("delegation") or {}).items()))
                       for e in block["expected"]))


# ---------------------------------------------------------------- what is shown

def shown_name(value: Any) -> str:
    return value if isinstance(value, str) and tenant_capture.SETTING_WORD.match(value) else NAME_HIDDEN


def shown_item(setting: Mapping, patterns: IdentityPatterns | None = None) -> str:
    """settingName ("title"): Microsoft's words, the same in every tenant. A name that isn't a plain word, or a title
    that isn't plain printable text (or has a person inside it), isn't shown."""
    name = shown_name(setting.get("settingName"))
    title = setting.get("title")
    if (isinstance(title, str) and tenant_capture.SETTING_TITLE.match(title)
            and not (patterns and patterns.found_in(title))):
        return f'{name} ("{title}")'
    return name


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


class Unreadable(Exception):
    """A setting came back in a form Countersign doesn't read: not checked, never a guess."""


def _group_ids(setting: Mapping, key: str) -> list[str]:
    """The security groups of one list, as IDs to compare in memory (never shown). Absent means none."""
    groups = setting.get(key)
    if groups is None:
        return []
    if not isinstance(groups, list):
        raise Unreadable(f"its {key} came back in a form Countersign doesn't read")
    out = []
    for g in groups:
        if not isinstance(g, dict):
            raise Unreadable(f"its {key} came back in a form Countersign doesn't read")
        out.append(str(g.get("graphId") or g.get("name") or "").strip().lower())
    return out


def _enabled(setting: Mapping) -> bool:
    value = setting.get("enabled")
    if not isinstance(value, bool):
        raise Unreadable("Microsoft didn't say whether it is on")
    return value


def scope_text(setting: Mapping) -> str:
    """off; enabled for the whole organization; enabled for N security groups; plus excluded groups when there are."""
    if not _enabled(setting):
        return "off"
    groups = _group_ids(setting, "enabledSecurityGroups")
    text = "enabled for " + (_plural(len(groups), "security group") if groups else "the whole organization")
    excluded = _group_ids(setting, "excludedSecurityGroups")
    if excluded:
        text += f", excluding {_plural(len(excluded), 'security group')}"
    return text


def _who(groups: list[str]) -> str:
    return _plural(len(groups), "security group") if groups else "the whole organization"


def _yes(value: Any) -> str:
    return "yes" if value is True else "no" if value is False else "not given"


def _properties(setting: Mapping) -> dict[str, Mapping]:
    props = setting.get("properties")
    if props is None:
        return {}
    if not isinstance(props, list) or not all(isinstance(p, dict) for p in props):
        raise Unreadable("its properties came back in a form Countersign doesn't read")
    return {str(p.get("name")): p for p in props}


def _shown_value(prop: Mapping) -> str | None:
    value = prop.get("value")
    if prop.get("type") in tenant_capture.SHOWN_PROPERTY_TYPES and isinstance(value, str) \
            and SHOWN_VALUE.fullmatch(value.strip()):
        return value.strip()
    return None


# ---------------------------------------------------------------- R-070: what changed since the baseline

def changes(before: Mapping, after: Mapping) -> list[tuple[str, str]]:
    """(what changed, code) between a baseline setting and the captured one, in a fixed order. Titles are ignored
    (Microsoft rewords them). Group lists are compared by ID in memory and shown as counts only; property values are
    shown only for Boolean and Integer properties. Raises Unreadable."""
    out: list[tuple[str, str]] = []
    if _enabled(before) != _enabled(after):
        out.append((f"enabled {str(_enabled(before)).lower()} -> {str(_enabled(after)).lower()}", "changed_enabled"))
    for key, label, code in (("enabledSecurityGroups", "scope", "changed_scope"),
                             ("excludedSecurityGroups", "excluded security groups", "changed_excluded")):
        a, b = _group_ids(before, key), _group_ids(after, key)
        if sorted(a) == sorted(b):
            continue
        if len(a) == len(b):
            what = "security groups" if key == "enabledSecurityGroups" else "excluded security groups"
            out.append((f"{what} changed ({len(a)} -> {len(b)})", "changed_groups" if key == "enabledSecurityGroups"
                        else code))
        elif key == "enabledSecurityGroups":
            out.append((f"{label} {_who(a)} -> {_who(b)}", code))
        else:
            out.append((f"{label} {len(a)} -> {len(b)}", code))
    if before.get("canSpecifySecurityGroups") != after.get("canSpecifySecurityGroups"):
        out.append((f"can be limited to security groups: {_yes(before.get('canSpecifySecurityGroups'))} -> "
                    f"{_yes(after.get('canSpecifySecurityGroups'))}", "changed_can_specify"))
    for short, key in DELEGATION_KEYS.items():
        if before.get(key) != after.get(key):
            out.append((f"{DELEGATION_WHO[short]} may override it: {_yes(before.get(key))} -> {_yes(after.get(key))}",
                        "changed_delegation"))
    a_group, b_group = before.get("tenantSettingGroup"), after.get("tenantSettingGroup")
    if a_group != b_group:
        shown = (f" ({shown_name(a_group)} -> {shown_name(b_group)})"
                 if NAME_HIDDEN not in (shown_name(a_group), shown_name(b_group)) else "")
        out.append((f"moved to another settings group{shown}", "changed_settings_group"))
    a_props, b_props = _properties(before), _properties(after)
    for name in sorted(set(a_props) | set(b_props)):
        label = f"property {shown_name(name)}"
        pa, pb = a_props.get(name), b_props.get(name)
        if pa is None:
            out.append((f"{label} added", "changed_property"))
        elif pb is None:
            out.append((f"{label} removed", "changed_property"))
        elif pa.get("type") != pb.get("type"):
            out.append((f"{label} type {shown_name(pa.get('type'))} -> {shown_name(pb.get('type'))}",
                        "changed_property"))
        elif pa.get("value") != pb.get("value"):
            va, vb = _shown_value(pa), _shown_value(pb)
            out.append((f"{label} {va} -> {vb}" if va is not None and vb is not None
                        else f"{label} changed (value not shown)", "changed_property"))
    return out


# ---------------------------------------------------------------- R-083: the rulebook

def judge_expectation(setting: Mapping, e: Expectation) -> tuple[Result, list[str]]:
    """(result, codes) for one setting against what the rulebook expects of it. Raises Unreadable."""
    problems, skipped, codes = [], [], []
    on = _enabled(setting)
    if not e.enabled:
        if on:
            problems.append(f"{scope_text(setting)} (the rulebook expects it off)")
            codes.append("enabled")
    elif not on:
        problems.append("off (the rulebook expects it on)")
        codes.append("disabled")
    else:
        groups = _group_ids(setting, "enabledSecurityGroups")
        if e.scope == "specific_groups" and not groups:
            problems.append("enabled for the whole organization (the rulebook expects specific security groups)")
            codes.append("whole_organization")
        elif e.scope == "whole_organization" and groups:
            problems.append(f"enabled for {_plural(len(groups), 'security group')} only (the rulebook expects the "
                            "whole organization)")
            codes.append("specific_groups")
        excluded = _group_ids(setting, "excludedSecurityGroups")
        if e.excluded_groups == "not_allowed" and excluded:
            problems.append(f"excludes {_plural(len(excluded), 'security group')} (not allowed by the rulebook)")
            codes.append("excluded_groups")
    for short, may in e.delegation:
        if may:
            continue
        value = setting.get(DELEGATION_KEYS[short])
        if value is True:
            problems.append(f"{DELEGATION_WHO[short]} may override it (delegation not allowed by the rulebook)")
            codes.append(f"delegation_{short}")
        elif value is not False:
            skipped.append(f"Microsoft didn't say whether {DELEGATION_WHO[short]} may override it")
            codes.append("delegation_unknown")
    parts = ([rules.failed(*problems)] if problems else []) + ([rules.not_checked(*skipped)] if skipped else [])
    return (rules.combine(parts) if parts else rules.passed()), codes


# ---------------------------------------------------------------- the input: a capture and its baseline

@dataclass
class TenantInput:
    adapter: str | None
    capture: dict | None = None
    baseline: dict | None = None
    baseline_problem: str | None = None       # the baseline file exists but can't be read
    named: bool = False                       # a capture named on the command line: judged as of its own time
    scan: Any = None                          # commit 3: a capture_rules.ScanView to look workspaces up in (set for
                                              # --tenant-run); None: the scan being judged, when it is of this tenant


def baseline_path(project: Project, adapter: str | None) -> Path:
    """Where an adapter's baseline lives: the fixture's is committed (made up), a real tenant's is git-ignored."""
    if adapter == "fixture":
        return project.root / FIXTURE_BASELINE
    return scan_store.scans_dir(project, scan_store.TENANT_DIR) / BASELINE_FILE


def read_baseline(path: Path) -> dict | None:
    """The baseline, None when there is none. Raises BaselineError when it can't be read."""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise BaselineError(f"the baseline file is not valid JSON ({e.msg})") from None
    if not isinstance(data, dict) or data.get("baseline_format") != BASELINE_FORMAT \
            or not isinstance(data.get("settings"), list):
        raise BaselineError(f"the baseline file isn't a baseline Countersign reads (baseline_format {BASELINE_FORMAT})")
    return data


def resolve_capture(project: Project, text: str) -> str:
    """A capture's run ID from the whole ID or its last six characters (the part after the adapter)."""
    text = text.strip()
    if scan_store.RUN_ID.fullmatch(text):
        return text
    if re.fullmatch(r"[0-9a-f]{6}", text):
        found = [r for r in tenant_capture.runs(project) if r.endswith("-" + text)]
        if len(found) == 1:
            return found[0]
        if len(found) > 1:
            raise scan_store.ScanStoreError(f"{len(found)} saved captures end in {text}: give the whole run ID")
        raise scan_store.ScanStoreError(f"no saved capture ends in {text} (python scripts/scan_service.py --tenant "
                                        "--list shows them)")
    raise scan_store.ScanStoreError(f"{text!r} is not a run ID or the last six characters of one")


def load_input(project: Project, adapter: str | None, run_id: str | None = None) -> TenantInput:
    """The capture to judge (a named one, else the newest of the adapter) and its adapter's baseline."""
    if run_id:
        capture = tenant_capture.load(project, resolve_capture(project, run_id))
        adapter = capture.get("adapter") or adapter
        inp = TenantInput(adapter, capture, named=True)
    else:
        capture = tenant_capture.latest_for(project, adapter) if adapter not in (None, "none") else None
        inp = TenantInput(adapter, capture)
    if adapter not in (None, "none"):
        try:
            inp.baseline = read_baseline(baseline_path(project, adapter))
        except BaselineError as e:
            inp.baseline_problem = str(e)
    return inp


def set_baseline(project: Project, run_id: str | None, adapter: str) -> tuple[dict, Path]:
    """Copy one capture's tenant settings into scans/tenant/baseline.json (the previous baseline kept once as
    baseline.previous.json). Refused for the fixture, for a capture whose tenant settings part isn't present, and when
    git doesn't ignore the file. Asks nothing of AI and writes no ledger entry."""
    if run_id:
        capture = tenant_capture.load(project, resolve_capture(project, run_id))
    else:
        if adapter != REAL:
            raise BaselineError(f"a baseline is set from a real tenant's capture (adapters.service_scanner is "
                                f"{adapter}): name its run ID, or see {FIXTURE_BASELINE.as_posix()} for the fixture's")
        capture = next((c for c in (tenant_capture.load(project, r) for r in tenant_capture.runs(project)
                                    if f"-{REAL}-" in r)
                        if ((c.get("parts") or {}).get(PART) or {}).get("state") == tenant_capture.PRESENT), None)
        if capture is None:
            raise BaselineError("no saved real-tenant capture has its tenant settings part present: run python "
                                "scripts/scan_service.py --tenant --live first")
    if capture.get("adapter") != REAL:
        raise BaselineError(f"capture {capture.get('run_id')} is of the {capture.get('adapter')} adapter: the "
                            f"fixture's baseline is committed ({FIXTURE_BASELINE.as_posix()}), never set from scans/")
    part = (capture.get("parts") or {}).get(PART) or {}
    if part.get("state") != tenant_capture.PRESENT:
        raise BaselineError(f"capture {capture.get('run_id')}'s tenant settings part is {part.get('state', 'not recorded')}"
                            + (f" ({part['reason']})" if part.get("reason") else "")
                            + ": a baseline needs every setting")
    settings = (capture.get("data") or {}).get(PART)
    if not isinstance(settings, list):
        raise BaselineError(f"capture {capture.get('run_id')} has no tenant settings to copy")
    path = baseline_path(project, REAL)
    if not scan_store.is_git_ignored(project, path):
        raise BaselineError(f"{project.rel(path)} is not git-ignored, so no baseline was set: it is a tenant's "
                            "metadata and must never be committed. Add scans/ to .gitignore")
    record = {"baseline_format": BASELINE_FORMAT, "tenant_key": capture.get("tenant_key"),
              "adapter": capture.get("adapter"), "run_id": capture.get("run_id"),
              "captured_at": capture.get("server_started_at") or capture.get("started_at"),
              "set_at": iso(dt.datetime.now(dt.timezone.utc)), "settings": settings}
    text = json.dumps(record, indent=1, ensure_ascii=False) + "\n"
    problems = scan_store.secret_problems(text)
    if problems:
        raise BaselineError("no baseline was set because " + " and ".join(problems))
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        os.replace(path, path.with_name(PREVIOUS_FILE))
    temporary = path.with_name(f".{BASELINE_FILE}.part")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)
    return record, path


def protected_runs(project: Project) -> list[str]:
    """Captures a baseline was set from: pruning never deletes them."""
    found = []
    for name in (BASELINE_FILE, PREVIOUS_FILE):
        try:
            data = read_baseline(scan_store.scans_dir(project, scan_store.TENANT_DIR) / name)
        except BaselineError:
            continue
        if data and isinstance(data.get("run_id"), str):
            found.append(data["run_id"])
    return found


# ---------------------------------------------------------------- judging

@dataclass(frozen=True)
class Row:
    rule_id: str
    kind: str                                 # setting or tenant
    item: str | None
    result: Result | None                     # None: nothing to check
    codes: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    note_codes: tuple[str, ...] = ()
    where: str = ""
    under: str | None = None                  # what a finding shows before the item: (connections), (apps), ...;
                                              # None: (tenant)


@dataclass
class TenantReport:
    rows: list[Row] = field(default_factory=list)
    run_id: str | None = None
    adapter: str | None = None
    stand_in: bool = False
    complete: bool | None = None
    captured_at: str | None = None
    judged_as_of: str | None = None           # set when a named capture is judged as of its own time
    baseline_run: str | None = None
    baseline_captured_at: str | None = None
    new_settings: int | None = None
    removed_settings: int | None = None


def _time(value: Any) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def capture_gate(inp: TenantInput, book: TenantBook, now: dt.datetime, part_name: str = PART) -> tuple[str, str] | None:
    """(why, code) when no rule on this part of the capture can judge it, else None. Never a pass."""
    if inp.adapter == "none":
        return "no Service scanner configured (adapters.service_scanner is none)", "no_adapter"
    if inp.capture is None:
        live = " --live" if inp.adapter == REAL else ""
        return f"no tenant capture yet: run python scripts/scan_service.py --tenant{live}", "no_capture"
    label = tenant_capture.LABELS.get(part_name, part_name)
    part = (inp.capture.get("parts") or {}).get(part_name) or {"state": tenant_capture.MISSING,
                                                                "reason": "not recorded in the capture"}
    if part.get("state") == tenant_capture.MISSING:
        reason = str(part.get("reason") or "no reason recorded")
        return (f"the tenant capture's {label} part is missing: {reason}",
                "part_not_requested" if reason.startswith("not requested") else "part_missing")
    if part.get("state") not in (tenant_capture.PRESENT, tenant_capture.PARTIAL):
        return f"the tenant capture's {label} part is in a state Countersign doesn't read", "part_unreadable"
    shape = dict if part_name == "app_users" else list
    if not isinstance((inp.capture.get("data") or {}).get(part_name), shape):
        return f"the tenant capture's {label} part can't be read", "part_unreadable"
    taken = _time(inp.capture.get("server_started_at") or inp.capture.get("started_at"))
    if taken is None:
        return "the tenant capture doesn't say when it was taken: capture again", "capture_time_unknown"
    as_of = taken if inp.named else now
    if as_of - taken > dt.timedelta(hours=book.max_age_hours):
        return (f"the newest tenant capture is from {iso(taken)}, older than tenant_capture.max_age_hours "
                f"({book.max_age_hours}): capture again", "capture_old")
    return None


def _baseline_gate(inp: TenantInput) -> tuple[str, str] | None:
    if inp.baseline_problem:
        return (f"the tenant settings baseline can't be read ({inp.baseline_problem}): set one with {SET_BASELINE}",
                "baseline_unreadable")
    if inp.baseline is None:
        return f"no tenant settings baseline: set one with {SET_BASELINE}", "no_baseline"
    if inp.baseline.get("tenant_key") != (inp.capture or {}).get("tenant_key"):
        return f"the baseline is of another tenant: set one with {SET_BASELINE}", "baseline_other_tenant"
    return None


def _by_name(settings: list) -> tuple[dict[str, dict], list[int], list[str]]:
    """Settings by settingName, the positions of ones without a usable name, and names listed more than once."""
    found: dict[str, dict] = {}
    nameless, twice = [], []
    for i, s in enumerate(settings):
        name = s.get("settingName") if isinstance(s, dict) else None
        if not isinstance(name, str) or not name.strip():
            nameless.append(i)
        elif name in found:
            twice.append(name)
        else:
            found[name] = s
    return found, nameless, twice


def _safely(rule_id: str, judge, *args) -> tuple[Result, list[str], list[str], list[str]]:
    """(result, codes, notes, note codes) of one check. A check that raises fails, without its message."""
    try:
        return judge(*args)
    except Unreadable as e:
        return rules.not_checked(str(e)), ["unreadable"], [], []
    except Exception:  # noqa: BLE001 - a broken check must never pass, and its message could quote a value
        return rules.failed(f"{rule_id} could not run (an error in the check; run the tests)"), ["check_error"], [], []


def evaluate(inp: TenantInput, book: TenantBook, now: dt.datetime, enabled: Mapping[str, bool],
             patterns: IdentityPatterns | None = None, switches: Mapping[str, str] | None = None) -> TenantReport:
    """Both tenant settings rules on one capture. Reads no file. A rule that can't judge anything gives one tenant
    row, not checked with its reason; every subject it can judge gives its own row."""
    report = TenantReport(adapter=inp.adapter)
    capture = inp.capture
    if capture is not None:
        report.run_id, report.stand_in = capture.get("run_id"), bool(capture.get("stand_in"))
        report.complete = capture.get("complete") is True
        report.captured_at = capture.get("server_started_at") or capture.get("started_at")
        if inp.named:
            report.judged_as_of = report.captured_at
    switches = switches or {}
    gate = capture_gate(inp, book, now)

    def tenant_row(rule_id: str, result: Result | None, codes: tuple[str, ...], notes=(), note_codes=()) -> None:
        report.rows.append(Row(rule_id, "tenant", None, result, codes, tuple(notes), tuple(note_codes),
                               "data.tenant_settings"))

    def off(rule_id: str) -> bool:
        if enabled.get(rule_id, True):
            return False
        why = (f"switched off in the rulebook ({switches.get(rule_id, rule_id)} is false)" if rule_id == BASELINE
               else "switched off (service.tenant.settings has no switch in organization.yml: only code turns it off)")
        tenant_row(rule_id, rules.not_checked(why), ("switched_off",))
        return True

    if not off(BASELINE):
        if gate:
            tenant_row(BASELINE, rules.not_checked(gate[0]), (gate[1],))
        elif (bg := _baseline_gate(inp)):
            tenant_row(BASELINE, rules.not_checked(bg[0]), (bg[1],))
        else:
            _baseline_rows(report, inp, book, patterns)
    if not off(SETTINGS):
        if gate:
            if book.expected:
                tenant_row(SETTINGS, rules.not_checked(gate[0]), (gate[1],))
        else:
            _settings_rows(report, inp, book, patterns)
    return report


def _partial_reason(capture: Mapping) -> str | None:
    part = (capture.get("parts") or {}).get(PART) or {}
    if part.get("state") == tenant_capture.PARTIAL:
        return f"the tenant capture's tenant settings part is partial: {part.get('reason') or 'no reason recorded'}"
    return None


def _baseline_rows(report: TenantReport, inp: TenantInput, book: TenantBook, patterns) -> None:
    capture, base = inp.capture or {}, inp.baseline or {}
    report.baseline_run = base.get("run_id")
    report.baseline_captured_at = base.get("captured_at")
    now_list = [s for s in (capture.get("data") or {}).get(PART) or []]
    then_list = [s for s in base.get("settings") or []]
    now_by, nameless, twice = _by_name(now_list)
    then_by, _then_nameless, _then_twice = _by_name(then_list)
    partial = _partial_reason(capture)
    where = "data.tenant_settings"
    new = removed = 0
    for i, setting in enumerate(now_list):
        at = f"{where}[{i}]"
        if not isinstance(setting, dict):
            report.rows.append(Row(BASELINE, "setting", NAME_HIDDEN, rules.not_checked(
                "a setting came back in a form Countersign doesn't read"), ("unreadable",), where=at))
            continue
        name = setting.get("settingName")
        item = shown_item(setting, patterns)
        if i in nameless:
            report.rows.append(Row(BASELINE, "setting", item, rules.not_checked("Microsoft returned a setting without "
                                                                               "a name"), ("no_name",), where=at))
            continue
        if name in twice and now_by.get(name) is not setting:
            report.rows.append(Row(BASELINE, "setting", item, rules.not_checked(
                "Microsoft listed this setting more than once"), ("listed_twice",), where=at))
            continue
        before = then_by.get(name)
        if before is None:
            new += 1
            try:
                state = "enabled" if _enabled(setting) else "off"
            except Unreadable as e:
                report.rows.append(Row(BASELINE, "setting", item, rules.not_checked(str(e)), ("unreadable",), where=at))
                continue
            what = f"new since the baseline (Microsoft added it, or the baseline is older than it): {state}"
            if book.new_settings == "fail":
                report.rows.append(Row(BASELINE, "setting", item, rules.failed(what), ("new_setting",), where=at))
            else:
                report.rows.append(Row(BASELINE, "setting", item, rules.passed(), (), (what,), ("new_setting",), at))
            continue

        def judge(b=before, s=setting):
            found = changes(b, s)
            if not found:
                return rules.passed(), [], [], []
            return (rules.failed(*[f"changed since the baseline: {what}" for what, _ in found]),
                    list(dict.fromkeys(code for _, code in found)), [], [])

        result, codes, notes, note_codes = _safely(BASELINE, judge)
        report.rows.append(Row(BASELINE, "setting", item, result, tuple(codes), tuple(notes), tuple(note_codes), at))
    gone = [s for n, s in then_by.items() if n not in now_by]
    report.new_settings = new
    if partial:
        report.removed_settings = None
        if gone:
            report.rows.append(Row(BASELINE, "tenant", None, rules.not_checked(
                f"{partial}, so {_plural(len(gone), 'baseline setting')} not returned can't be judged"),
                ("part_partial",), where=where))
        return
    removed = len(gone)
    report.removed_settings = removed
    if removed:
        what = (f"{_plural(removed, 'setting')} in the baseline {'isn' if removed == 1 else 'aren'}'t returned any more"
                f" ({', '.join(sorted(shown_name(s.get('settingName')) for s in gone)[:10])}"
                f"{' and more' if removed > 10 else ''})")
        if book.removed_settings == "fail":
            report.rows.append(Row(BASELINE, "tenant", None, rules.failed(what), ("removed_settings",), where=where))
        else:
            report.rows.append(Row(BASELINE, "tenant", None, rules.passed(), (), (what,), ("removed_settings",), where))


def _settings_rows(report: TenantReport, inp: TenantInput, book: TenantBook, patterns) -> None:
    capture = inp.capture or {}
    settings = (capture.get("data") or {}).get(PART) or []
    by_name, _nameless, twice = _by_name(settings)
    positions = {id(s): i for i, s in enumerate(settings)}
    partial = _partial_reason(capture)
    for e in book.expected:
        setting = by_name.get(e.setting)
        if setting is None:
            reason, code = ((f"{partial}, and this setting wasn't among the pages read", "part_partial") if partial
                            else ("the tenant doesn't return this setting", "setting_not_returned"))
            report.rows.append(Row(SETTINGS, "setting", shown_name(e.setting), rules.not_checked(reason), (code,),
                                   where="data.tenant_settings"))
            continue
        item = shown_item(setting, patterns)
        at = f"data.tenant_settings[{positions[id(setting)]}]"
        if e.setting in twice:
            report.rows.append(Row(SETTINGS, "setting", item, rules.not_checked(
                "Microsoft listed this setting more than once"), ("listed_twice",), where=at))
            continue

        def judge(s=setting, x=e):
            result, codes = judge_expectation(s, x)
            return result, codes, [], []

        result, codes, notes, note_codes = _safely(SETTINGS, judge)
        report.rows.append(Row(SETTINGS, "setting", item, result, tuple(codes), tuple(notes), tuple(note_codes), at))


def header_lines(report: TenantReport) -> list[str]:
    """What --rules prints about the capture judged: which run, when, and the baseline. Counts only."""
    if report.adapter == "none":
        return []
    if report.run_id is None:
        return ["Tenant capture: none saved yet"]
    bits = [str(report.adapter)] + (["stand-in"] if report.stand_in else [])
    bits.append("complete" if report.complete else "incomplete")
    line = f"Tenant settings rules on capture {report.run_id} ({', '.join(bits)}; taken {report.captured_at})"
    if report.judged_as_of:
        line += f"; judged as of {report.judged_as_of[:10]}, not today"
    lines = [line]
    if report.baseline_run:
        lines.append(f"Baseline: capture {report.baseline_run} (taken {report.baseline_captured_at})")
    if report.new_settings is not None:
        removed = ("not worked out (the capture's tenant settings part is partial)" if report.removed_settings is None
                   else str(report.removed_settings))
        lines.append(f"Settings new since the baseline: {report.new_settings}. Settings in the baseline not returned "
                     f"any more: {removed}")
    return lines
