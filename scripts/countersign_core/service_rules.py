"""The Service rule runner and its rules (Connectors steps C3 and C4a: R-072, R-075 to R-080).

Runs automatic rules on the newest saved Power BI Service scan of the configured adapter. Every rule goes through
rules.run, so a rule whose access is missing is "not checked", never "passed" (R-072). Access is worked out per
workspace and per model, not only for the whole tenant: one model Microsoft couldn't read, or one stale workspace,
leaves the rest of the tenant checked.

    load_rulebook(project)        the service_rules block of organization.yml, plus the two other settings rules read
    evaluate(saved, adapter, book, now)   every rule on one saved scan: a RulesReport (no files read)
    run(project, run_id=None, now=None)   the same on the newest saved scan of adapters.service_scanner
    report_lines(report, where)   what scan_service.py --rules prints: counts, then findings
    expected_rows / differences   the results against fixtures/powerbi_service/contoso/expected_rules.json

Rules built: service.rls.has_role (R-075), service.rls.members_are_groups (R-076), service.rls.filters (R-077),
service.rls.bypass (R-078), service.connections.environment (R-079, the properties half: which environment each data
source is in, from source_key.py and the environment map) and service.connections.production_only (R-080: certified
models read only production data sources, their upstream dataflows' included). R-077 reads DAX filter text with a small reader (no parser, nothing evaluated): it refuses
to guess, and shows "not checked" when quotes or brackets don't balance. Filter text is restricted: no finding quotes it.

Results are worked out each time they are read, never stored. A finding names workspaces, models, roles and data sources (a
data source by its type, server or host and database only: never a path or a URL past its host), with counts, levels
and member types, and never a person: no name, email, member ID, group name or filter text. A name with a
person inside it (an identity pattern matches) isn't shown, and a personal workspace is never named. Nothing here
imports the AI side or writes the ledger: findings never reach AI or the ledger (decision N11).
"""

from __future__ import annotations

import datetime as dt
import fnmatch
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import rules
from . import scan_changed
from . import service_scan as scan
from . import source_key
from .project import Project
from .rules import Access, AccessReport, Result, Rule
from .settings import IDENTITY_FUNCTIONS, MODEL_RIGHTS, WORKSPACE_RIGHTS, load_setting
from .source_key import SourceRef

NOTHING = "nothing to check"                 # a rule with no subject here (a model with no roles): never passed
HAS_ROLE = "service.rls.has_role"
MEMBERS = "service.rls.members_are_groups"
FILTERS = "service.rls.filters"
BYPASS = "service.rls.bypass"
ENVIRONMENT = "service.connections.environment"
PRODUCTION_ONLY = "service.connections.production_only"
RLS_RULES = (HAS_ROLE, MEMBERS, FILTERS, BYPASS)
REQUIREMENT = {HAS_ROLE: "R-075", MEMBERS: "R-076", FILTERS: "R-077", BYPASS: "R-078", ENVIRONMENT: "R-079",
               PRODUCTION_ONLY: "R-080"}
SETTING = {HAS_ROLE: "service_rules.rls.has_role.enabled", MEMBERS: "service_rules.rls.members_are_groups.enabled",
           FILTERS: "service_rules.rls.filters.enabled", BYPASS: "service_rules.rls.bypass.enabled",
           ENVIRONMENT: "service_rules.connections.environment.enabled",
           PRODUCTION_ONLY: "service_rules.connections.production_only.enabled"}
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
    identity_functions: tuple[str, ...] = ()           # upper case
    other_identity_functions: str = "fail"
    static_filters: str = "pass_with_note"
    person_columns: re.Pattern = re.compile(r"(?!)")   # matched against the whole column name
    access_rights: tuple[str, ...] = ()                 # lowercased
    model_write_rights: tuple[str, ...] = ()            # lowercased
    individuals: str = "fail"
    owning_teams: tuple[tuple[tuple[str, ...], frozenset[str]], ...] = ()   # (workspace patterns, groups), lowercased
    environments: tuple[tuple[str, tuple[dict, ...]], ...] = ()           # (name, source entries), in map order
    production: frozenset[str] = frozenset({"production"})                # lowercased
    unknown_sources: str = "fail"
    personal_storage: str = "fail"
    endorsements_checked: tuple[str, ...] = ("certified",)                # lowercased
    no_sources: str = "not_checked"


def load_rulebook(project: Project) -> Rulebook:
    """Raises SettingsError with every problem; nothing falls back to a default."""
    block = load_setting(project, "service_rules")
    rls, conn = block["rls"], block["connections"]
    return Rulebook(
        labels={str(k).lower(): v for k, v in block["sensitivity_labels"].items()},
        unclassified_as=load_setting(project, "sensitivity.unclassified_as"),
        full_scan_every_hours=int(load_setting(project, "service_scan.full_scan_every_hours")),
        enabled={HAS_ROLE: rls["has_role"]["enabled"], MEMBERS: rls["members_are_groups"]["enabled"],
                 FILTERS: rls["filters"]["enabled"], BYPASS: rls["bypass"]["enabled"],
                 ENVIRONMENT: conn["environment"]["enabled"], PRODUCTION_ONLY: conn["production_only"]["enabled"]},
        levels_needing_role=tuple(rls["has_role"]["levels_needing_role"]),
        allowed_member_types=tuple(str(t).lower() for t in rls["members_are_groups"]["allowed_member_types"]),
        patterns=scan.identity_patterns_for(project),
        identity_functions=tuple(str(f).upper() for f in rls["filters"]["identity_functions"]),
        other_identity_functions=rls["filters"]["other_identity_functions"],
        static_filters=rls["filters"]["static_filters"],
        person_columns=re.compile(rls["filters"]["person_columns"]),
        access_rights=tuple(str(r).lower() for r in rls["bypass"]["access_rights"]),
        model_write_rights=tuple(str(r).lower() for r in rls["bypass"]["model_write_rights"]),
        individuals=rls["bypass"]["individuals"],
        owning_teams=tuple((tuple(str(w).lower() for w in team["workspaces"]),
                            frozenset(str(g).strip().lower() for g in team["groups"]))
                           for team in block["owning_teams"]),
        environments=tuple((str(env["name"]), tuple({k: str(v).strip().lower() for k, v in entry.items()}
                                                     for entry in env["sources"]))
                           for env in conn["environments"]),
        production=frozenset(str(p).lower() for p in conn["production"]),
        unknown_sources=conn["environment"]["unknown"],
        personal_storage=conn["environment"]["personal_storage"],
        endorsements_checked=tuple(str(e).lower() for e in conn["production_only"]["endorsements_checked"]),
        no_sources=conn["production_only"]["no_sources"],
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
    info: dict = field(default_factory=dict)  # what the runner worked out for a workspace rule (R-078)
    codes: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    note_codes: list[str] = field(default_factory=list)

    def note(self, text: str, code: str) -> None:
        self.notes.append(text)
        self.note_codes.append(code)


@dataclass(frozen=True)
class Finding:
    rule_id: str
    kind: str                                # what the subject is: model, role or workspace
    workspace: str                           # names already made safe to show
    model: str | None
    role: str | None
    result: Result | None                    # None: nothing to check
    codes: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    note_codes: tuple[str, ...] = ()
    where: str = ""                          # a JSON path into the saved scan, for the owner to look up by hand
    item: str | None = None                  # a data source as it may be shown (C4a); later a report name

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
        if self.item is not None:
            parts.append(self.item)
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
    endorsed: int = 0                        # semantic models and reports the scan says are promoted or certified
    environments: list[tuple[str, str, str]] = field(default_factory=list)   # (data source shown, where it points, path)

    @property
    def overall(self) -> Result:
        if self.gate:
            return rules.not_checked(self.gate)
        ran = [f.result for f in self.findings if f.result is not None]
        if not ran:
            return rules.not_checked("nothing was checked: the scan has nothing any rule could look at")
        return rules.combine(ran)

    def of(self, rule_id: str) -> list[Finding]:
        return [f for f in self.findings if f.rule_id == rule_id]


RULE_ORDER = (*RLS_RULES, ENVIRONMENT, PRODUCTION_ONLY)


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


def _has_dax_text(model: dict) -> bool:
    """The same test the scan's parts use (service_scan.work_out_parts): a table's query or a measure's DAX came back."""
    return any("source" in t or any("expression" in m for m in t.get("measures") or [])
               for t in model.get("tables") or [] if isinstance(t, dict))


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

    def _parts(self):
        """The access the scan's parts give, before anything about one subject: (available, missing, codes, lack)."""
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
        return available, missing, codes, lack

    def _stale_reason(self, workspace_id: Any) -> str | None:
        stale = self.fresh.get(workspace_id, {})
        if not stale.get("stale"):
            return None
        return (f"stale since {stale.get('scanned_at') or 'an unknown time'}: the rescan failed "
                f"({stale.get('reason') or 'no reason recorded'}); an older copy is kept")

    def source_access(self, used_by: set[str] | None) -> tuple[AccessReport, dict[Access, str]]:
        """What R-079 can read about one data source. A data source used only by stale workspaces is not checked; when
        the scan can't say who uses it (no lineage) and any workspace is stale, it isn't either."""
        available, missing, codes, lack = self._parts()
        stale_ids = [i for i, f in self.fresh.items() if f.get("stale")]
        if used_by is None and stale_ids:
            lack(Access.SERVICE_SCAN_DATASOURCES, "can't tell which workspaces use this data source (the scan's lineage "
                 "part is missing) and a workspace is stale", "stale_usage_unknown")
        elif used_by and all(self._stale_reason(i) for i in used_by):
            reason = self._stale_reason(sorted(used_by)[0])
            for access in scan.SERVICE_ACCESS:
                lack(access, f"used only by stale workspaces: {reason}", "stale")
        return AccessReport(frozenset(available), missing), codes

    def access(self, workspace: dict, model: dict | None) -> tuple[AccessReport, dict[Access, str]]:
        """What a rule on this workspace (and model) can read: an AccessReport with this subject's own reasons, and a
        reason code for each missing access."""
        available, missing, codes, lack = self._parts()

        reason = self._stale_reason(workspace.get("id"))
        if reason:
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

        if (model is not None and Access.SERVICE_SCAN_EXPRESSIONS in available
                and (self.parts.get("dataset_expressions") or {}).get("status") == scan.PARTIAL
                and not _has_dax_text(model)):
            lack(Access.SERVICE_SCAN_EXPRESSIONS, "this model came back without DAX text", "no_dax_text")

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


def _outcome(problems: list[str], skipped: list[str]) -> Result:
    """Failed when anything failed (with what couldn't be checked kept beside it), else not checked when anything
    couldn't be, else passed: rules.combine decides."""
    parts = ([rules.failed(*problems)] if problems else []) + ([rules.not_checked(*skipped)] if skipped else [])
    return rules.combine(parts) if parts else rules.passed()


# ---------------------------------------------------------------- R-077: reading DAX filters without a parser

MAX_FILTER = 20_000                          # characters; longer filters are not checked rather than guessed at
ALWAYS_TRUE = frozenset({"TRUE()", "TRUE", "1=1", "1", "NOT(FALSE())", "NOTFALSE()"})
KNOWN_IDENTITY_FUNCTIONS = frozenset(IDENTITY_FUNCTIONS)
GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
SIGN_IN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]*\\[A-Za-z0-9._$-]+")      # DOMAIN\name
_WORD_TOKEN = re.compile(r"[\w.]+")
COMPARE = ("=", "==", "<>")


class DaxUnreadable(Exception):
    """The filter text can't be read safely (quotes, brackets or a comment don't close, or a character Countersign
    doesn't expect). The rule then shows "not checked", never a guess."""


def dax_tokens(text: str) -> list[tuple[str, str]]:
    """(kind, text) tokens: S a string literal, T a quoted table name, C a [column], O an operator, P punctuation,
    I a word (a function, table, keyword or number). Comments are dropped."""
    out: list[tuple[str, str]] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif text.startswith("//", i) or text.startswith("--", i):
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                raise DaxUnreadable("a comment doesn't close")
            i = j + 2
        elif c in "\"'[":
            close, kind = {'"': ('"', "S"), "'": ("'", "T"), "[": ("]", "C")}[c]
            j, buf = i + 1, []
            while True:
                if j >= n:
                    raise DaxUnreadable("a quote or bracket doesn't close")
                if text[j] == close:
                    if j + 1 < n and text[j + 1] == close:       # "" '' ]] stand for the character itself
                        buf.append(close)
                        j += 2
                        continue
                    break
                buf.append(text[j])
                j += 1
            out.append((kind, "".join(buf)))
            i = j + 1
        elif text[i:i + 2] in ("==", "<>", ">=", "<=", "&&", "||"):
            out.append(("O", text[i:i + 2]))
            i += 2
        elif c in "=<>&+-*/^":
            out.append(("O", c))
            i += 1
        elif c in "(){},;":
            out.append(("P", c))
            i += 1
        elif (m := _WORD_TOKEN.match(text, i)):
            out.append(("I", m.group()))
            i = m.end()
        else:
            raise DaxUnreadable("an unexpected character")
    for opening, closing in (("(", ")"), ("{", "}")):
        depth = 0
        for kind, value in out:
            if kind == "P":
                depth += (value == opening) - (value == closing)
                if depth < 0:
                    raise DaxUnreadable("brackets don't balance")
        if depth:
            raise DaxUnreadable("brackets don't balance")
    return out


def dax_functions(tokens: list[tuple[str, str]]) -> set[str]:
    return {v.upper() for (k, v), nxt in zip(tokens, tokens[1:] + [("", "")]) if k == "I" and nxt == ("P", "(")}


def always_true(tokens: list[tuple[str, str]]) -> bool:
    return "".join(v for k, v in tokens if k != "S").upper() in ALWAYS_TRUE and not any(k == "S" for k, _ in tokens)


def compared_column(tokens: list[tuple[str, str]], at: int) -> str | None:
    """The column a string literal is compared with: [Col] = "x", "x" = 'T'[Col], or [Col] IN {"x", "y"}."""
    j = at - 1
    while j >= 0 and (tokens[j] == ("P", ",") or tokens[j][0] == "S"):
        j -= 1
    if j >= 0 and tokens[j] == ("P", "{"):
        j = j - 2 if j >= 1 and tokens[j - 1][0] == "I" and tokens[j - 1][1].upper() == "IN" else -1
    elif j >= 0 and tokens[j][0] == "O" and tokens[j][1] in COMPARE:
        j -= 1
    else:
        j = -1
    if j >= 0 and tokens[j][0] == "C":
        return tokens[j][1]
    k = at + 1
    if k < len(tokens) and tokens[k][0] == "O" and tokens[k][1] in COMPARE:
        k += 1
        if k + 1 < len(tokens) and tokens[k][0] in ("T", "I") and tokens[k + 1][0] == "C":
            k += 1
        if k < len(tokens) and tokens[k][0] == "C":
            return tokens[k][1]
    return None


def hard_coded(literal: str, column: str | None, book: Rulebook) -> tuple[str, str] | None:
    """(what, code) when a string literal is a person: an identity pattern matches it (C1c's, the organization's
    included), it is an object ID or a DOMAIN\\name, or it is compared with a person column (the whole column name
    matches service_rules.rls.filters.person_columns). Never the value itself."""
    text = literal.strip()
    found = book.patterns.found_in(literal)
    if found:
        if "email" in found:
            return "a hard-coded address", "hardcoded_address"
        return f"a hard-coded person ({found[0]} pattern)", "hardcoded_person"
    if GUID.fullmatch(text):
        return "a hard-coded object ID", "hardcoded_object_id"
    if SIGN_IN_NAME.fullmatch(text):
        return "a hard-coded sign-in name", "hardcoded_sign_in"
    if text and column is not None and book.person_columns.fullmatch(column.strip()):
        return "a hard-coded user name", "hardcoded_user_name"
    return None


def _filters(s: Subject) -> Result:
    """R-077, for one role: it filters something, with approved identity functions, and holds no hard-coded person.
    Filter text never leaves this function; findings name the table only."""
    book = s.book
    perms = s.role.get("tablePermissions")
    if not isinstance(perms, list) or not perms:
        s.codes.append("filters_nothing")
        return rules.failed("filters nothing (no table permissions)")
    problems: list[str] = []
    skipped: list[str] = []
    filtering, identity_used, static_tables = 0, set(), []
    for perm in perms:
        if not isinstance(perm, dict):
            skipped.append("a table permission came back in a form Countersign doesn't read")
            s.codes.append("filter_unreadable")
            continue
        table = safe_name(perm.get("name"), book)
        text = perm.get("filterExpression")
        if not isinstance(text, str):
            skipped.append(f"filter text for table {table} wasn't returned")
            s.codes.append("filter_missing")
            continue
        try:
            if len(text) > MAX_FILTER:
                raise DaxUnreadable("too long")
            tokens = dax_tokens(text)
        except DaxUnreadable:
            skipped.append(f"couldn't read the filter on table {table}")
            s.codes.append("filter_unreadable")
            continue
        if not tokens or always_true(tokens):
            continue
        filtering += 1
        used = dax_functions(tokens) & KNOWN_IDENTITY_FUNCTIONS
        identity_used |= used
        if not used:
            static_tables.append(table)
        for fn in sorted(used - set(book.identity_functions)):
            what = f"filter on table {table} uses {fn}(), not on the approved list"
            if book.other_identity_functions == "fail":
                problems.append(what)
                s.codes.append("unapproved_function")
            else:
                s.note(what, "unapproved_function")
        kinds = []
        for i, (kind, value) in enumerate(tokens):
            if kind == "S" and (found := hard_coded(value, compared_column(tokens, i), book)) and found not in kinds:
                kinds.append(found)
        for what, code in kinds:
            problems.append(f"filter on table {table} holds {what}")
            s.codes.append(code)
    if not filtering:
        if skipped:
            return rules.not_checked(*skipped)
        s.codes.append("filters_nothing")
        return rules.failed("filters nothing (every filter is blank or always true)")
    if static_tables and not identity_used:
        what = f"static filter on table{'s' if len(static_tables) > 1 else ''} {', '.join(static_tables)} (no identity function)"
        if book.static_filters == "fail":
            problems.append(what)
            s.codes.append("static_filter")
        elif not problems:
            s.note(what, "static_filter")
    return _outcome(problems, skipped)


# ---------------------------------------------------------------- R-078: who can skip RLS

KIND_ORDER = ("guest", "individual", "app", "group")
KIND_WORDS_078 = {"guest": ("guest user", "guest users"), "individual": ("individual", "individuals"),
                  "app": ("app", "apps"), "group": ("group outside the owning team", "groups outside the owning team")}
_RIGHT = {r.lower(): r for r in (*WORKSPACE_RIGHTS, *MODEL_RIGHTS)}


def principal_kind(user: dict) -> str:
    """guest, individual, app or group. A principal of no known type counts as an individual (fails closed)."""
    p = str(user.get("principalType") or "").strip().lower()
    if p == "group":
        return "group"
    if p == "app":
        return "app"
    if str(user.get("userType") or "").strip().lower() == "guest":
        return "guest"
    return "individual"


def principal_keys(user: dict) -> set[str]:
    return {str(user.get(k)).strip().lower() for k in ("displayName", "identifier", "graphId", "emailAddress")
            if isinstance(user.get(k), str) and user.get(k).strip()}


def owners_of(workspace_name: Any, book: Rulebook) -> frozenset[str] | None:
    """The owning groups of a workspace: every owning_teams entry whose pattern matches its name. None: no entry does."""
    name = str(workspace_name or "").strip().lower()
    found = [groups for patterns, groups in book.owning_teams if any(fnmatch.fnmatchcase(name, p) for p in patterns)]
    return frozenset().union(*found) if found else None


def _n(count: int, kind: str) -> str:
    word, words = KIND_WORDS_078[kind]
    return f"{count} {word if count == 1 else words}"


def _bypass(s: Subject) -> Result:
    """R-078, for one workspace holding RLS models: nobody outside the owning team holds a right that skips RLS
    (workspace Admin, Member or Contributor, or Write on an RLS model). People are counted, never named."""
    book, info = s.book, s.info
    skipped = []
    if not info["rls"]:
        unknown = info["unknown"]
        names = ", ".join(unknown[:5]) + (f" and {len(unknown) - 5} more" if len(unknown) > 5 else "")
        skipped.append(f"{len(unknown)} semantic model{'' if len(unknown) == 1 else 's'}' roles are unknown ({names})"
                       if len(unknown) > 1 else f"1 semantic model's roles are unknown ({names})")
        s.codes.append("roles_unknown")
    owners = info["owners"]
    if owners is None:
        skipped.append("no owning team configured for this workspace (service_rules.owning_teams)")
        s.codes.append("no_owning_team")
    if skipped:
        return rules.not_checked(*skipped)

    access: dict[tuple[str, str], set[str]] = {}          # (kind, right) -> people, by key
    write: dict[str, dict[str, set[str]]] = {}            # kind -> person -> model names
    for user in s.workspace.get("users") or []:
        if not isinstance(user, dict):
            continue
        right = str(user.get("groupUserAccessRight") or "").lower()
        if right not in book.access_rights:
            continue
        kind, keys = principal_kind(user), principal_keys(user)
        if kind == "group" and keys & owners:
            continue
        access.setdefault((kind, _RIGHT.get(right, right)), set()).add(min(keys) if keys else f"#{id(user)}")
    for model_name, model in info["rls"]:
        for user in model.get("users") or []:
            if not isinstance(user, dict) or str(user.get("datasetUserAccessRight") or "").lower() not in book.model_write_rights:
                continue
            kind, keys = principal_kind(user), principal_keys(user)
            if kind == "group" and keys & owners:
                continue
            write.setdefault(kind, {}).setdefault(min(keys) if keys else f"#{id(user)}", set()).add(model_name)

    problems = []
    rights_order = {r: i for i, r in enumerate(WORKSPACE_RIGHTS)}
    for kind in KIND_ORDER:
        for (k, right), people in sorted(access.items(), key=lambda kv: rights_order.get(kv[0][1], 99)):
            if k != kind:
                continue
            what = f"{_n(len(people), kind)} with {right} access"
            _judge(s, kind, what, problems, skipped, "access")
    for kind in KIND_ORDER:
        people = write.get(kind)
        if not people:
            continue
        models = sorted(set().union(*people.values()))
        what = (f"{_n(len(people), kind)} with write permission on {len(models)} semantic model"
                f"{'' if len(models) == 1 else 's'} ({', '.join(models)})")
        _judge(s, kind, what, problems, skipped, "write")
    return _outcome(problems, skipped)


def _judge(s: Subject, kind: str, what: str, problems: list[str], skipped: list[str], where: str) -> None:
    if kind == "guest":
        problems.append(f"{what} (guests are always flagged)")
    elif kind == "group":
        problems.append(what)
    elif s.book.individuals == "fail":
        problems.append(f"{what} (access should come through an owning group)")
    else:
        skipped.append(f"can't tell whether the owning team includes {what} (group membership isn't in the scan)")
        s.codes.append("individual_unknown_team")
        return
    s.codes.append(f"{'other_group' if kind == 'group' else kind}_{where}")


# ---------------------------------------------------------------- data sources and environments (C4a: R-079, R-080)

DATA_SOURCES = "(data sources)"             # the "workspace" data source findings sit under: they belong to the tenant
PERSONAL_STORAGE = "personal storage"
KNOWN_ENDORSEMENTS = ("none", "promoted", "certified")
PRODUCTION_RULE = "certified models must use production sources"


def environment_of(ref: SourceRef, book: Rulebook) -> str | None:
    """Where a data source points: "personal storage" (checked first, so no pattern can make it production), the
    first environment whose sources match, or None (matches none)."""
    if ref.personal:
        return PERSONAL_STORAGE
    for name, entries in book.environments:
        if any(source_key.matches(ref, entry) for entry in entries):
            return name
    return None


def endorsement_of(item: dict) -> str | None:
    """none, promoted or certified, lowercased; None when present but not a value Countersign knows. A missing
    endorsementDetails means not endorsed: the scanner leaves it out of every unendorsed item (plan section 1a)."""
    details = item.get("endorsementDetails")
    if details is None:
        return "none"
    if not isinstance(details, dict):
        return None
    value = details.get("endorsement")
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    return value if value in KNOWN_ENDORSEMENTS else None


def _environment(s: Subject) -> Result:
    """R-079 (properties), for one data source: it points at a known environment, never personal storage."""
    book, ref, env = s.book, s.info["ref"], s.info["environment"]
    if env == PERSONAL_STORAGE:
        what, code, choice = "points at personal storage", "personal_storage", book.personal_storage
    elif not book.environments:
        s.codes.append("no_environment_map")
        return rules.not_checked("no environment map (service_rules.connections.environments is empty)")
    elif env is None:
        what, code, choice = ("matches no environment in service_rules.connections.environments", "unknown_environment",
                              book.unknown_sources)
    else:
        return rules.passed()
    if choice == "note":
        s.note(what, code)
        return rules.passed()
    s.codes.append(code)
    return rules.failed(what)


def _production_only(s: Subject) -> Result:
    """R-080, for one certified model: every data source it reads, and those of its upstream dataflows, is in a
    production environment. Unknown and personal storage are never production."""
    book, refs, skipped = s.book, s.info["sources"], list(s.info["skipped"])
    s.codes.extend(s.info["skipped_codes"])
    if not refs and not skipped:
        if book.no_sources == "pass_with_note":
            s.note("the scan lists no data sources for this model", "no_sources")
            return rules.passed()
        s.codes.append("no_sources")
        return rules.not_checked("the scan lists no data sources for this model")
    tally: dict[str, int] = {}
    unjudged = 0
    for ref in refs:
        env = environment_of(ref, book)
        if env != PERSONAL_STORAGE and not book.environments:
            unjudged += 1
            continue
        if env is not None and env != PERSONAL_STORAGE and env.lower() in book.production:
            continue
        tally[env if env is not None else ""] = tally.get(env if env is not None else "", 0) + 1
    if unjudged:
        skipped.append("no environment map (service_rules.connections.environments is empty)")
        s.codes.append("no_environment_map")
    problems = []
    for env, n in tally.items():
        ds = _plural(n, "data source")
        if env == PERSONAL_STORAGE:
            problems.append(f"reads {ds} in personal storage ({PRODUCTION_RULE})")
            s.codes.append("personal_storage")
        elif env == "":
            problems.append(f"reads {ds} that match{'es' if n == 1 else ''} no environment ({PRODUCTION_RULE})")
            s.codes.append("unknown_environment")
        else:
            problems.append(f"reads {ds} in {env} ({PRODUCTION_RULE})")
            s.codes.append("non_production_source")
    return _outcome(problems, skipped)


def _id(value: Any) -> str:
    return str(value or "").strip().lower()


def model_sources(model: dict, instances: dict[str, dict], dataflows: dict[str, tuple[dict, dict]], ctx: "Context",
                  book: Rulebook) -> tuple[list[SourceRef], list[str], list[str]]:
    """(data sources a model reads, parts that couldn't be followed, their codes): its own datasourceUsages, plus those
    of each upstream dataflow in the scan (one hop). Another semantic model upstream is the lineage step's (later)."""
    found: dict[str, SourceRef] = {}
    not_described = 0

    def take(item: dict) -> None:
        nonlocal not_described
        for usage in item.get("datasourceUsages") or []:
            key = _id(usage.get("datasourceInstanceId") if isinstance(usage, dict) else None)
            instance = instances.get(key)
            if instance is None:
                not_described += 1
            elif key not in found:
                found[key] = source_key.source_of(instance, book.patterns)

    take(model)
    flows_missing = flows_stale = 0
    for flow in model.get("upstreamDataflows") or []:
        hit = dataflows.get(_id(flow.get("targetDataflowId") if isinstance(flow, dict) else None))
        if hit is None:
            flows_missing += 1
        elif ctx._stale_reason(hit[1].get("id")):
            flows_stale += 1
        else:
            take(hit[0])
    others = len(model.get("upstreamDatasets") or []) + len(model.get("upstreamDatamarts") or [])
    misconfigured = len(model.get("misconfiguredDatasourceUsages") or [])

    skipped, codes = [], []
    if not_described:
        skipped.append(f"{_plural(not_described, 'data source')} {'isn' if not_described == 1 else 'aren'}'t "
                       "described in the scan")
        codes.append("source_not_described")
    if misconfigured:
        skipped.append(f"{_plural(misconfigured, 'misconfigured data source')}")
        codes.append("misconfigured_source")
    if flows_missing:
        skipped.append(f"{_plural(flows_missing, 'upstream dataflow')} {'isn' if flows_missing == 1 else 'aren'}'t "
                       "in this scan")
        codes.append("dataflow_not_in_scan")
    if flows_stale:
        skipped.append(f"{_plural(flows_stale, 'upstream dataflow')} in a stale workspace")
        codes.append("dataflow_stale")
    if others:
        skipped.append(f"reads {_plural(others, 'other semantic model')}; {'its' if others == 1 else 'their'} sources "
                       "are checked by the lineage step (later)")
        codes.append("upstream_model")
    return list(found.values()), skipped, codes


RULES = {
    HAS_ROLE: Rule(HAS_ROLE, frozenset({Access.SERVICE_ADMIN_SCAN, Access.SERVICE_SCAN_SCHEMA}), _has_role,
                   description="R-075: models at a level that needs RLS (confidential by default) have at least one role"),
    MEMBERS: Rule(MEMBERS, frozenset({Access.SERVICE_ADMIN_SCAN, Access.SERVICE_SCAN_SCHEMA, Access.SERVICE_SCAN_USERS}),
                  _members_are_groups,
                  description="R-076: no empty roles, and every member is a group, not an individual"),
    FILTERS: Rule(FILTERS, frozenset({Access.SERVICE_ADMIN_SCAN, Access.SERVICE_SCAN_SCHEMA,
                                      Access.SERVICE_SCAN_EXPRESSIONS}), _filters,
                  description="R-077: every role filters something, with approved identity functions and no "
                              "hard-coded person"),
    BYPASS: Rule(BYPASS, frozenset({Access.SERVICE_ADMIN_SCAN, Access.SERVICE_SCAN_SCHEMA, Access.SERVICE_SCAN_USERS}),
                 _bypass,
                 description="R-078: nobody outside a workspace's owning team holds rights that skip RLS"),
    ENVIRONMENT: Rule(ENVIRONMENT, frozenset({Access.SERVICE_ADMIN_SCAN, Access.SERVICE_SCAN_DATASOURCES}), _environment,
                      description="R-079 (properties): every data source is in a known environment, never personal "
                                  "storage"),
    PRODUCTION_ONLY: Rule(PRODUCTION_ONLY, frozenset({Access.SERVICE_ADMIN_SCAN, Access.SERVICE_SCAN_LINEAGE,
                                                      Access.SERVICE_SCAN_DATASOURCES}), _production_only,
                          description="R-080: certified models read only production data sources"),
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
    result_ = saved.get("result") or {}
    workspaces = [w for w in result_.get("workspaces") or [] if isinstance(w, dict)]
    instances = {_id(i.get("datasourceId")): i for i in result_.get("datasourceInstances") or [] if isinstance(i, dict)}
    dataflows = {_id(f.get("objectId")): (f, w) for w in workspaces for f in w.get("dataflows") or []
                 if isinstance(f, dict)}
    report.endorsed = sum(1 for w in workspaces for kind in ("datasets", "reports") for item in w.get(kind) or []
                          if isinstance(item, dict) and endorsement_of(item) in ("promoted", "certified"))
    for wi, w in enumerate(workspaces):
        w_name = PERSONAL if w.get("type") == scan.PERSONAL_WORKSPACE else safe_name(w.get("name"), book)
        rls: list[tuple[str, dict]] = []          # the workspace's models with roles, for R-078
        unknown: list[str] = []                   # models whose roles can't be known
        for di, model in enumerate(w.get("datasets") or []):
            access, codes = ctx.access(w, model)
            m_name = safe_name(model.get("name"), book)
            where = f"result.workspaces[{wi}].datasets[{di}]"

            def add(rule_id: str, kind: str, result: Result | None, codes_: list[str], s: Subject | None = None,
                    role: str | None = None, at: str = where) -> None:
                report.findings.append(Finding(
                    rule_id, kind, w_name, m_name, role, result, tuple(dict.fromkeys(codes_)),
                    tuple(s.notes) if s else (), tuple(s.note_codes) if s else (), at))

            s = Subject(book, w, model)
            result, found = _run_one(RULES[HAS_ROLE], access, codes, s)
            add(HAS_ROLE, "model", result, found, s)
            if access.lacking(RULES[HAS_ROLE].needs) == [] and roles_state(model)[3] == "roles_unreported":
                report.roles_unreported += 1

            state, roles, why, code = roles_state(model)
            if access.lacking({Access.SERVICE_SCAN_SCHEMA}) or state == UNKNOWN:
                unknown.append(m_name)
            elif state == LISTED:
                rls.append((m_name, model))

            # R-076 and R-077 run on each role; the model is the subject only when there are no roles to look at.
            for rule_id in (MEMBERS, FILTERS):
                rule = RULES[rule_id]
                if not book.enabled[rule_id]:
                    add(rule_id, "model", *_run_one(rule, access, codes, Subject(book, w, model)))
                elif access.lacking(rule.needs):
                    add(rule_id, "model", *_not_checked_by_access(rule, access, codes))
                elif state == UNKNOWN:
                    add(rule_id, "model", rules.not_checked(why), [code])
                elif state == NO_ROLES:
                    add(rule_id, "model", None, [])
                else:
                    for ri, role in enumerate(roles):
                        role = role if isinstance(role, dict) else {}
                        rs = Subject(book, w, model, role)
                        result, found = _run_one(rule, access, codes, rs)
                        add(rule_id, "role", result, found, rs, safe_name(role.get("name"), book),
                            f"{where}.roles[{ri}]")

            # R-080 runs on each model the organization checks (certified by default); others have nothing to check.
            rule = RULES[PRODUCTION_ONLY]
            ps = Subject(book, w, model)
            endorsement = endorsement_of(model)
            if not book.enabled[PRODUCTION_ONLY] or access.lacking(rule.needs):
                add(PRODUCTION_ONLY, "model", *_run_one(rule, access, codes, ps))
            elif endorsement is None:
                add(PRODUCTION_ONLY, "model", rules.not_checked("endorsement value isn't one Countersign knows"),
                    ["unknown_endorsement"])
            elif endorsement not in book.endorsements_checked:
                add(PRODUCTION_ONLY, "model", None, [])
            else:
                refs, skipped, skipped_codes = model_sources(model, instances, dataflows, ctx, book)
                ps.info = {"sources": refs, "skipped": skipped, "skipped_codes": skipped_codes}
                add(PRODUCTION_ONLY, "model", *_run_one(rule, access, codes, ps), ps)

        # R-078 runs on the workspace, when it holds an RLS model (or might: a model whose roles are unknown).
        access, codes = ctx.access(w, None)
        rule = RULES[BYPASS]
        ws = Subject(book, w, info={"rls": rls, "unknown": unknown, "owners": owners_of(w.get("name"), book)})
        if book.enabled[BYPASS] and not access.lacking(rule.needs) and not rls and not unknown:
            result, found = None, []
        else:
            result, found = _run_one(rule, access, codes, ws)
        report.findings.append(Finding(BYPASS, "workspace", w_name, None, None, result,
                                       tuple(dict.fromkeys(found)), tuple(ws.notes), tuple(ws.note_codes),
                                       f"result.workspaces[{wi}]"))

    _data_sources(report, ctx, book, result_, workspaces)
    return report


def _data_sources(report: RulesReport, ctx: Context, book: Rulebook, result: dict, workspaces: list[dict]) -> None:
    """R-079 on each data source of the scan: tenant-level findings under "(data sources)"."""
    rule = RULES[ENVIRONMENT]
    listed = result.get("datasourceInstances")
    if not isinstance(listed, list) or not listed:
        access, codes = ctx.source_access(set())
        if not book.enabled[ENVIRONMENT] or access.lacking(rule.needs):
            result_, found = _run_one(rule, access, codes, Subject(book, {}))
            report.findings.append(Finding(ENVIRONMENT, "data source", DATA_SOURCES, None, None, result_,
                                           tuple(found), where="result.datasourceInstances"))
        return
    lineage = (ctx.parts.get("lineage") or {}).get("status") in (scan.PRESENT, scan.PARTIAL)
    used_by: dict[str, set[str]] = {}
    for w in workspaces:
        for kind in scan.ITEM_LISTS:
            for item in w.get(kind) or []:
                for usage in (item.get("datasourceUsages") or []) if isinstance(item, dict) else []:
                    if isinstance(usage, dict):
                        used_by.setdefault(_id(usage.get("datasourceInstanceId")), set()).add(w.get("id"))
    for i, instance in enumerate(listed):
        instance = instance if isinstance(instance, dict) else {}
        ref = source_key.source_of(instance, book.patterns)
        env = environment_of(ref, book)
        access, codes = ctx.source_access(used_by.get(_id(instance.get("datasourceId")), set()) if lineage else None)
        s = Subject(book, {}, info={"ref": ref, "environment": env})
        result_, found = _run_one(rule, access, codes, s)
        where = f"result.datasourceInstances[{i}]"
        report.findings.append(Finding(ENVIRONMENT, "data source", DATA_SOURCES, None, None, result_,
                                       tuple(dict.fromkeys(found)), tuple(s.notes), tuple(s.note_codes), where,
                                       ref.shown))
        pointed = (env if env is not None else "matches no environment") if (
            env == PERSONAL_STORAGE or book.environments) else "not judged (no environment map)"
        report.environments.append((ref.shown, pointed, where))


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

KIND_WORDS = {"model": ("model", "models"), "role": ("role", "roles"), "workspace": ("workspace", "workspaces"),
              "data source": ("data source", "data sources")}
NOTHING_AT_ALL = {ENVIRONMENT: "no data sources"}


def rule_line(report: RulesReport, rule_id: str) -> str:
    """One line of counts for a rule: by subject kind, passed, failed, not checked and nothing to check."""
    label = f"{rule_id} ({REQUIREMENT[rule_id]})"
    if report.gate:
        return f"{label}: not checked: {report.gate}"
    found = report.of(rule_id)
    if not found:
        return f"{label}: nothing to check ({NOTHING_AT_ALL.get(rule_id, 'no semantic models')})"
    chunks = []
    for kind in ("role", "model", "workspace", "data source"):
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
        lines.append(f"Endorsed items seen in this scan (promoted or certified models and reports): {report.endorsed}")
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
    if where and report.environments:
        lines += ["", f"Where each data source points ({len(report.environments)}):"]
        lines += [f"  {shown}: {pointed}  [{at}]" for shown, pointed, at in report.environments]
    lines += ["", "Nothing was sent to AI. Nothing was written to the ledger."]
    return lines


# ---------------------------------------------------------------- the fixture's expected results

def expected_rows(report: RulesReport) -> list[dict]:
    return [{"rule": f.rule_id, "workspace": f.workspace, "model": f.model, "role": f.role, "item": f.item,
             "status": f.status, "codes": sorted(f.codes), "notes": sorted(f.note_codes)} for f in report.findings]


def load_expected(root: Path) -> dict:
    return json.loads((root / EXPECTED_FILE).read_text(encoding="utf-8"))


def differences(report: RulesReport, expected: dict) -> list[str]:
    """Rows that differ from the expected results, as "subject: got X, expected Y". Empty when they match."""
    def key(row: dict) -> tuple:
        return row["rule"], row["workspace"], row["model"] or "", row["role"] or "", row.get("item") or ""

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
