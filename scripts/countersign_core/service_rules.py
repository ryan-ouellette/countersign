"""The Service rule runner and the row-level security rules (Connectors step C3, R-072, R-075 to R-078).

Runs automatic rules on the newest saved Power BI Service scan of the configured adapter. Every rule goes through
rules.run, so a rule whose access is missing is "not checked", never "passed" (R-072). Access is worked out per
workspace and per model, not only for the whole tenant: one model Microsoft couldn't read, or one stale workspace,
leaves the rest of the tenant checked.

    load_rulebook(project)        the service_rules block of organization.yml, plus the two other settings rules read
    evaluate(saved, adapter, book, now)   every rule on one saved scan: a RulesReport (no files read)
    run(project, run_id=None, now=None)   the same on the newest saved scan of adapters.service_scanner
    report_lines(report, where)   what scan_service.py --rules prints: counts, then findings
    expected_rows / differences   the results against fixtures/powerbi_service/contoso/expected_rules.json

Rules built (commit 1): service.rls.has_role (R-075), service.rls.members_are_groups (R-076).

Results are worked out each time they are read, never stored. A finding names workspaces, models and roles (and their
counts, levels and member types) and never a person: no name, email, member ID, group name or filter text. A name with a
person inside it (an identity pattern matches) isn't shown, and a personal workspace is never named. Nothing here
imports the AI side or writes the ledger: findings never reach AI or the ledger (decision N11).
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import rules
from . import scan_changed
from . import service_scan as scan
from .project import Project
from .rules import Access, AccessReport, Result, Rule
from .settings import load_setting

NOTHING = "nothing to check"                 # a rule with no subject here (a model with no roles): never passed
HAS_ROLE = "service.rls.has_role"
MEMBERS = "service.rls.members_are_groups"
REQUIREMENT = {HAS_ROLE: "R-075", MEMBERS: "R-076"}
SETTING = {HAS_ROLE: "service_rules.rls.has_role.enabled", MEMBERS: "service_rules.rls.members_are_groups.enabled"}
EXPECTED_FILE = scan.FIXTURE_DIR / "expected_rules.json"

MAX_NAME = 120
NAME_HIDDEN = "(name not shown: a person is inside it)"
PERSONAL = "(personal workspace)"
NO_NAME = "(no name)"
APP_TYPES = ("app", "serviceprincipal", "service principal")


# ---------------------------------------------------------------- the rulebook (organization.yml for now, R-066 later)

@dataclass(frozen=True)
class Rulebook:
    labels: dict[str, str]                   # label ID, lowercased -> level
    unclassified_as: str
    full_scan_every_hours: int
    enabled: dict[str, bool]                 # rule ID -> switched on
    levels_needing_role: tuple[str, ...]
    allowed_member_types: tuple[str, ...]    # lowercased
    patterns: scan.IdentityPatterns


def load_rulebook(project: Project) -> Rulebook:
    """Raises SettingsError with every problem; nothing falls back to a default."""
    block = load_setting(project, "service_rules")
    rls = block["rls"]
    return Rulebook(
        labels={str(k).lower(): v for k, v in block["sensitivity_labels"].items()},
        unclassified_as=load_setting(project, "sensitivity.unclassified_as"),
        full_scan_every_hours=int(load_setting(project, "service_scan.full_scan_every_hours")),
        enabled={HAS_ROLE: rls["has_role"]["enabled"], MEMBERS: rls["members_are_groups"]["enabled"]},
        levels_needing_role=tuple(rls["has_role"]["levels_needing_role"]),
        allowed_member_types=tuple(str(t).lower() for t in rls["members_are_groups"]["allowed_member_types"]),
        patterns=scan.identity_patterns_for(project),
    )


# ---------------------------------------------------------------- findings and the report

@dataclass
class Subject:
    """What a check looks at, and where it notes why (reason codes, for the expected-results comparison) and what it
    wants said beside a result (notes, which never block)."""
    book: Rulebook
    workspace: dict
    model: dict | None = None
    role: dict | None = None
    codes: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    note_codes: list[str] = field(default_factory=list)

    def note(self, text: str, code: str) -> None:
        self.notes.append(text)
        self.note_codes.append(code)


@dataclass(frozen=True)
class Finding:
    rule_id: str
    kind: str                                # what the subject is: model or role
    workspace: str                           # names already made safe to show
    model: str | None
    role: str | None
    result: Result | None                    # None: nothing to check
    codes: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    note_codes: tuple[str, ...] = ()
    where: str = ""                          # a JSON path into the saved scan, for the owner to look up by hand

    @property
    def requirement(self) -> str:
        return REQUIREMENT[self.rule_id]

    @property
    def status(self) -> str:
        return NOTHING if self.result is None else self.result.status

    @property
    def subject(self) -> str:
        parts = [self.workspace] + ([self.model] if self.model is not None else [])
        if self.role is not None:
            parts.append(f'role "{self.role}"')
        return " / ".join(parts)

    def lines(self) -> list[str]:
        if self.result is None:
            return [f"{self.subject}: {NOTHING}"]
        return [f"{self.subject}: {r}" for r in self.result.reasons]


@dataclass
class RulesReport:
    adapter: str | None
    run_id: str | None = None
    stand_in: bool = False
    kind: str | None = None
    complete: bool | None = None
    access_as_of: str | None = None
    gate: str | None = None                  # why no Service rule could run anywhere
    findings: list[Finding] = field(default_factory=list)
    roles_unreported: int = 0                # models whose RLS flag says roles exist but the scan listed none

    @property
    def overall(self) -> Result:
        if self.gate:
            return rules.not_checked(self.gate)
        ran = [f.result for f in self.findings if f.result is not None]
        if not ran:
            return rules.not_checked("nothing was checked: the scan has no semantic model with anything to check")
        return rules.combine(ran)

    def of(self, rule_id: str) -> list[Finding]:
        return [f for f in self.findings if f.rule_id == rule_id]


RULE_ORDER = (HAS_ROLE, MEMBERS)


# ---------------------------------------------------------------- the scan: tenant gate, roles, levels, access

def _parse_time(value: Any) -> dt.datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def only_stale(saved: dict) -> bool:
    """True when the snapshot is incomplete only because some workspaces are stale (C2: an older copy kept): every
    workspace is in it, and no part is unknown. Then rules run on the rest and the stale ones are not checked."""
    fresh = scan_changed.freshness_of(saved)
    result = saved.get("result") or {}
    return (any(f.get("stale") for f in fresh.values())
            and int(saved.get("missing_workspaces") or 0) == 0
            and not saved.get("needs_full")
            and all(k in scan.KNOWN_PARTS for k in result))


def gate(saved: dict | None, adapter: str | None) -> str | None:
    """Why no Service rule can run anywhere, or None. Today's reasons (service_scan.service_access), except that a scan
    incomplete only because of stale workspaces passes: those workspaces are not checked one by one."""
    if adapter == "none":
        return "no Power BI Service scan is configured (adapters.service_scanner is none)"
    if saved is None:
        return "no saved Power BI Service scan yet: run python scripts/scan_service.py"
    if saved.get("complete") is not True and not only_stale(saved):
        return (f"the latest Service scan ({saved.get('run_id', 'the latest scan')}) is incomplete: some workspaces "
                "weren't scanned")
    return None


LISTED, NO_ROLES, UNKNOWN = "listed", "none", "unknown"


def roles_state(model: dict) -> tuple[str, list, str | None, str | None]:
    """(state, roles, why not known, code). Microsoft's scanner sometimes leaves roles out of a model that has them
    (docs/plans/service_rules_rls.md, section 1d), so an absent or empty list counts as "no roles" only when
    isEffectiveIdentityRolesRequired, Power BI's own "RLS is defined" flag, is false."""
    roles = model.get("roles")
    if isinstance(roles, list) and roles:
        return LISTED, roles, None, None
    if roles is not None and not isinstance(roles, list):
        return UNKNOWN, [], "the scan's roles came back in a form Countersign doesn't read", "roles_unreadable"
    flag = model.get("isEffectiveIdentityRolesRequired")
    if flag is True:
        return UNKNOWN, [], "Power BI says this model has RLS roles, but the scan listed none", "roles_unreported"
    if flag is False:
        return NO_ROLES, [], None, None
    return UNKNOWN, [], "the scan listed no roles and didn't say whether RLS is defined", "rls_flag_missing"


def level_of(model: dict, book: Rulebook) -> tuple[str, str | None]:
    """The model's level and, when its label isn't in the map, a note. No label, or an unknown one, counts as
    sensitivity.unclassified_as (never lower than confidential)."""
    label = model.get("sensitivityLabel")
    label_id = label.get("labelId") if isinstance(label, dict) else None
    if isinstance(label_id, str) and label_id.strip():
        level = book.labels.get(label_id.strip().lower())
        if level:
            return level, None
        return book.unclassified_as, (f"its sensitivity label isn't in service_rules.sensitivity_labels, so it counts "
                                      f"as {book.unclassified_as}")
    return book.unclassified_as, None


class Context:
    """One saved scan, read for rules: the parts, each workspace's freshness, and when access was last read in full."""

    def __init__(self, saved: dict, book: Rulebook, now: dt.datetime):
        self.saved, self.book, self.now = saved, book, now
        self.parts = saved.get("parts") or {}
        self.fresh = scan_changed.freshness_of(saved)
        self.full_at = _parse_time(saved.get("full_scan_started_at") or saved.get("server_started_at")
                                   or saved.get("started_at"))

    @property
    def access_as_of(self) -> str | None:
        return scan.iso(self.full_at) if self.full_at else None

    def access(self, workspace: dict, model: dict | None) -> tuple[AccessReport, dict[Access, str]]:
        """What a rule on this workspace (and model) can read: an AccessReport with this subject's own reasons, and a
        reason code for each missing access."""
        available: set[Access] = {Access.SERVICE_ADMIN_SCAN}
        missing: dict[Access, str] = {}
        codes: dict[Access, str] = {}

        def lack(access: Access, reason: str, code: str) -> None:
            available.discard(access)
            if access not in missing:
                missing[access], codes[access] = reason, code

        for part, access in scan.PARTS.items():
            if part == "workspaces":
                continue
            info = self.parts.get(part) or {"status": scan.MISSING, "reason": "not recorded in the scan"}
            if info.get("status") in (scan.PRESENT, scan.PARTIAL):     # partial: decided below, item by item
                available.add(access)
            else:
                lack(access, f"the Service scan's {part} part is {info.get('status')}: {info.get('reason', '')}",
                     f"part_missing_{part}")

        stale = self.fresh.get(workspace.get("id"), {})
        if stale.get("stale"):
            reason = (f"stale since {stale.get('scanned_at') or 'an unknown time'}: the rescan failed "
                      f"({stale.get('reason') or 'no reason recorded'}); an older copy is kept")
            for access in scan.SERVICE_ACCESS:
                lack(access, reason, "stale")
            return AccessReport(frozenset(available), missing), codes

        if model is not None and Access.SERVICE_SCAN_SCHEMA in available:
            if model.get("schemaRetrievalError"):
                lack(Access.SERVICE_SCAN_SCHEMA, "Microsoft couldn't read this model's schema (schemaRetrievalError)",
                     "schema_error")
            elif "tables" not in model:
                lack(Access.SERVICE_SCAN_SCHEMA, f"this model came back without tables; {scan.UNKNOWN_CAUSE}",
                     "no_tables")
            elif model.get("schemaMayNotBeUpToDate"):
                lack(Access.SERVICE_SCAN_SCHEMA, "Microsoft says this model's schema may not be up to date",
                     "schema_outdated")

        if Access.SERVICE_SCAN_USERS in available:
            if "users" not in workspace:
                lack(Access.SERVICE_SCAN_USERS, "this workspace came back without a users list", "no_users_list")
            elif self.full_at is None:
                lack(Access.SERVICE_SCAN_USERS, "the scan doesn't say when its access data was read: run a full scan",
                     "old_access")
            elif self.now - self.full_at >= dt.timedelta(hours=self.book.full_scan_every_hours):
                # Permission changes may not mark a workspace as modified, so members and users are only as fresh as
                # the last full scan (docs/plans/service_rules_rls.md, section 4).
                lack(Access.SERVICE_SCAN_USERS,
                     f"access as of {scan.iso(self.full_at)}, older than service_scan.full_scan_every_hours "
                     f"({self.book.full_scan_every_hours}): run a full scan", "old_access")
        return AccessReport(frozenset(available), missing), codes


# ---------------------------------------------------------------- the rules

def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def _has_role(s: Subject) -> Result:
    """R-075: a model at a level that needs RLS has at least one role."""
    level, label_note = level_of(s.model, s.book)
    if label_note:
        s.note(label_note, "unknown_label")
    if level not in s.book.levels_needing_role:
        s.note(f"no role needed at level {level}", "not_required")
        return rules.passed()
    state, _roles, why, code = roles_state(s.model)
    if state == LISTED:
        return rules.passed()
    if state == UNKNOWN:
        s.codes.append(code)
        return rules.not_checked(why)
    s.codes.append("no_role")
    return rules.failed(f"no RLS role (level {level})")


def _members_are_groups(s: Subject) -> Result:
    """R-076, for one role: it has members, and every member is of an allowed type (a group by default). A member is
    counted once by its ID; the ID never leaves this function."""
    members = s.role.get("members")
    if not isinstance(members, list) or not members:
        s.codes.append("no_members")
        return rules.failed("no members")
    individual, app, unknown = set(), set(), set()
    for i, m in enumerate(members):
        if not isinstance(m, dict):
            unknown.add(f"#{i}")
            continue
        kind = str(m.get("memberType") or "").strip().lower()
        if kind and kind in s.book.allowed_member_types:
            continue
        who = str(m.get("memberId") or m.get("memberName") or f"#{i}").strip().lower()
        (individual if kind == "user" else app if kind in APP_TYPES else unknown).add(who)
    problems = []
    if individual:
        s.codes.append("individual_member")
        problems.append(f"{_plural(len(individual), 'individual member')} (members must be groups)")
    if app:
        s.codes.append("app_member")
        problems.append(f"{_plural(len(app), 'app or service principal member')} (members must be groups)")
    if unknown:
        s.codes.append("unknown_member_type")
        problems.append(f"{_plural(len(unknown), 'member')} of an unrecognised type (members must be groups)")
    return rules.from_problems(problems)


RULES = {
    HAS_ROLE: Rule(HAS_ROLE, frozenset({Access.SERVICE_ADMIN_SCAN, Access.SERVICE_SCAN_SCHEMA}), _has_role,
                   description="R-075: models at a level that needs RLS (confidential by default) have at least one role"),
    MEMBERS: Rule(MEMBERS, frozenset({Access.SERVICE_ADMIN_SCAN, Access.SERVICE_SCAN_SCHEMA, Access.SERVICE_SCAN_USERS}),
                  _members_are_groups,
                  description="R-076: no empty roles, and every member is a group, not an individual"),
}


# ---------------------------------------------------------------- running them

def safe_name(text: Any, book: Rulebook) -> str:
    """A name as a finding may show it: one line, at most 120 characters, and hidden when a person is inside it."""
    if not isinstance(text, str) or not text.strip():
        return NO_NAME
    if book.patterns.found_in(text):
        return NAME_HIDDEN
    one_line = re.sub(r"\s+", " ", text).strip()
    return one_line if len(one_line) <= MAX_NAME else one_line[:MAX_NAME - 3] + "..."


def _not_checked_by_access(rule: Rule, access: AccessReport, codes: dict[Access, str]) -> tuple[Result, list[str]]:
    lacking = [a for a in Access if a in rule.needs and not access.has(a)]
    reasons = dict.fromkeys(access.lacking(rule.needs))          # one stale reason covers every access: show it once
    return rules.not_checked(*reasons), list(dict.fromkeys(codes.get(a, "no_access") for a in lacking))


def _run_one(rule: Rule, access: AccessReport, codes: dict[Access, str], subject: Subject) -> tuple[Result, list[str]]:
    """One rule on one subject: switched off first, then access, then the check (rules.run). A check that raises fails
    without its message (which could quote scan text)."""
    if not subject.book.enabled[rule.id]:
        return rules.not_checked(f"switched off in the rulebook ({SETTING[rule.id]} is false)"), ["switched_off"]
    if access.lacking(rule.needs):
        return _not_checked_by_access(rule, access, codes)
    result = rules.run(rule, access, subject)
    if result.status == rules.FAILED and any(p.startswith(f"{rule.id} could not run") for p in result.problems):
        return rules.failed(f"{rule.id} could not run (an error in the check; run the tests)"), ["check_error"]
    return result, list(subject.codes)


def evaluate(saved: dict | None, adapter: str | None, book: Rulebook, now: dt.datetime | None = None) -> RulesReport:
    """Every built rule on one saved scan. Reads no file: tests and the command give it the scan and the rulebook."""
    now = now or scan.utc_now()
    report = RulesReport(adapter=adapter)
    if saved is not None:
        report.run_id, report.stand_in = saved.get("run_id"), bool(saved.get("stand_in"))
        report.kind, report.complete = scan.scan_kind(saved), saved.get("complete") is True
    report.gate = gate(saved, adapter)
    if report.gate:
        return report
    ctx = Context(saved, book, now)
    report.access_as_of = ctx.access_as_of
    for wi, w in enumerate((saved.get("result") or {}).get("workspaces") or []):
        w_name = PERSONAL if w.get("type") == scan.PERSONAL_WORKSPACE else safe_name(w.get("name"), book)
        for di, model in enumerate(w.get("datasets") or []):
            access, codes = ctx.access(w, model)
            m_name = safe_name(model.get("name"), book)
            where = f"result.workspaces[{wi}].datasets[{di}]"

            def add(rule_id: str, kind: str, result: Result | None, codes_: list[str], s: Subject | None = None,
                    role: str | None = None, at: str = where) -> None:
                report.findings.append(Finding(
                    rule_id, kind, w_name, m_name, role, result, tuple(codes_),
                    tuple(s.notes) if s else (), tuple(s.note_codes) if s else (), at))

            s = Subject(book, w, model)
            result, found = _run_one(RULES[HAS_ROLE], access, codes, s)
            add(HAS_ROLE, "model", result, found, s)
            if access.lacking(RULES[HAS_ROLE].needs) == [] and roles_state(model)[3] == "roles_unreported":
                report.roles_unreported += 1

            # R-076 runs on each role; the model is the subject only when there are no roles to look at.
            rule = RULES[MEMBERS]
            state, roles, why, code = roles_state(model)
            if not book.enabled[MEMBERS]:
                add(MEMBERS, "model", *_run_one(rule, access, codes, Subject(book, w, model)))
            elif access.lacking(rule.needs):
                add(MEMBERS, "model", *_not_checked_by_access(rule, access, codes))
            elif state == UNKNOWN:
                add(MEMBERS, "model", rules.not_checked(why), [code])
            elif state == NO_ROLES:
                add(MEMBERS, "model", None, [])
            else:
                for ri, role in enumerate(roles):
                    role = role if isinstance(role, dict) else {}
                    rs = Subject(book, w, model, role)
                    result, found = _run_one(rule, access, codes, rs)
                    add(MEMBERS, "role", result, found, rs, safe_name(role.get("name"), book), f"{where}.roles[{ri}]")
    return report


def run(project: Project, run_id: str | None = None, now: dt.datetime | None = None) -> RulesReport:
    """The rules on the newest saved scan of adapters.service_scanner (or on one named run). Raises SettingsError when
    the rulebook can't be read and scan_store.ScanStoreError when the scan can't."""
    from . import scan_store
    book = load_rulebook(project)
    adapter = load_setting(project, "adapters.service_scanner")
    if run_id:
        saved = scan_store.load(project, run_id)
        adapter = saved.get("adapter") or adapter
    else:
        saved = scan_store.latest_for(project, adapter) if adapter != "none" else None
    return evaluate(saved, adapter, book, now)


# ---------------------------------------------------------------- lines for the command and the Status screen

KIND_WORDS = {"model": ("model", "models"), "role": ("role", "roles")}


def rule_line(report: RulesReport, rule_id: str) -> str:
    """One line of counts for a rule: by subject kind, passed, failed, not checked and nothing to check."""
    label = f"{rule_id} ({REQUIREMENT[rule_id]})"
    if report.gate:
        return f"{label}: not checked: {report.gate}"
    found = report.of(rule_id)
    if not found:
        return f"{label}: nothing to check (no semantic models)"
    chunks = []
    for kind in ("role", "model"):
        of_kind = [f for f in found if f.kind == kind]
        if not of_kind:
            continue
        counted = [f"{n} {status}" for status in (*rules.STATUSES, NOTHING)
                   if (n := sum(1 for f in of_kind if f.status == status))]
        chunks.append(f"{KIND_WORDS[kind][1]}: " + ", ".join(counted))
    return f"{label}: " + "; ".join(chunks)


def header(report: RulesReport) -> str:
    if report.run_id is None:
        return f"Service rules (adapter {report.adapter}): no saved scan"
    bits = [str(report.adapter)] + (["stand-in"] if report.stand_in else [])
    bits.append(f"{report.kind} scan")
    bits.append("complete" if report.complete else "incomplete")
    access = f"; access as of {report.access_as_of}" if report.access_as_of else ""
    return f"Service rules on run {report.run_id} ({', '.join(bits)}{access})"


def report_lines(report: RulesReport, where: bool = False) -> list[str]:
    """What scan_service.py --rules prints. Names of workspaces, models and roles, counts and fixed words only."""
    lines = [header(report)]
    lines += [rule_line(report, r) for r in RULE_ORDER]
    lines.append(f"Tenant: {report.overall.status}")
    if not report.gate:
        lines.append(f"Models whose RLS flag says roles exist but the scan listed none: {report.roles_unreported}")
    for title, status in (("Failed", rules.FAILED), ("Not checked (never counts as passed)", rules.NOT_CHECKED)):
        found = [(f, line) for f in report.findings if f.status == status for line in f.lines()
                 if (status == rules.FAILED) == (": not checked: " not in line)]
        if found:
            lines += ["", f"{title} ({len(found)}):"]
            lines += [f"  {f.rule_id}  {line}" + (f"  [{f.where}]" if where else "") for f, line in found]
    noted = [(f, n) for f in report.findings for n in f.notes]
    if noted:
        lines += ["", f"Notes ({len(noted)}):"]
        lines += [f"  {f.rule_id}  {f.subject}: {n}" + (f"  [{f.where}]" if where else "") for f, n in noted]
    lines += ["", "Nothing was sent to AI. Nothing was written to the ledger."]
    return lines


# ---------------------------------------------------------------- the fixture's expected results

def expected_rows(report: RulesReport) -> list[dict]:
    return [{"rule": f.rule_id, "workspace": f.workspace, "model": f.model, "role": f.role, "status": f.status,
             "codes": sorted(f.codes), "notes": sorted(f.note_codes)} for f in report.findings]


def load_expected(root: Path) -> dict:
    return json.loads((root / EXPECTED_FILE).read_text(encoding="utf-8"))


def differences(report: RulesReport, expected: dict) -> list[str]:
    """Rows that differ from the expected results, as "subject: got X, expected Y". Empty when they match."""
    def key(row: dict) -> tuple:
        return row["rule"], row["workspace"], row["model"] or "", row["role"] or ""

    def show(row: dict | None) -> str:
        return "(missing)" if row is None else f"{row['status']} {row['codes']}" + (
            f" notes {row['notes']}" if row["notes"] else "")

    got = {key(r): r for r in expected_rows(report)}
    want = {key(r): r for r in expected.get("rows", [])}
    out = []
    for k in sorted(set(got) | set(want)):
        g, e = got.get(k), want.get(k)
        same = g is not None and e is not None and all(g[f] == e[f] for f in ("status", "codes", "notes"))
        if not same:
            out.append(f"{k[0]}  {' / '.join(p for p in k[1:] if p)}: got {show(g)}, expected {show(e)}")
    return out


def matches_fixture_defaults(saved: dict | None) -> bool:
    """The expected results assume the fixture adapter, every option on and the default workspace filters."""
    if not saved or saved.get("adapter") != "fixture":
        return False
    options = saved.get("options") or {}
    return all(options.get(o) is True for o in (*scan.OPTIONS, *scan.WORKSPACE_FILTERS))
