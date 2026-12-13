"""The rules on the rest of a tenant capture (Connectors step C4b, commit 3): connection names (R-079, names half) and
capacities, deployment pipelines, apps and gateways (R-083), plus the reserved security groups line. Judged on a saved
capture with no Microsoft call, like the tenant settings rules (tenant_rules.py), so a capture taken while a tenant
existed can be judged later, as of its own time.

    service.connections.names   each connection shared with the scanner: its name's environment (by the naming
                                patterns) is the environment it points at (by C4a's environment map)
    service.gateway.setup       each gateway shared with the scanner: not personal; on-premises clusters have enough
                                member gateways
    service.capacity.state      each capacity is Active
    service.capacity.admins     each capacity lists enough admins (plain text: groups can't be told from people)
    service.pipeline.users      each deployment pipeline has users, and (by default) every user is a group
    service.pipeline.stages     each assigned stage's workspace is in the scan of the same tenant
    service.app.users           each app's users are groups (guests always fail); its workspace is in the scan
    service.security_groups     reserved: always not checked (needs Microsoft Graph, which Countersign doesn't use)

Connections and gateways are only those shared with the scanner: Microsoft returns nothing else, and nothing here
counts what it can't see as passed. The stage and app rules look workspaces up in a scan of the same tenant (tenant_key):
with plain --rules the scan being judged, with --rules --tenant-run the saved scan nearest the capture in time. That scan
is used for workspace IDs, names, stale marks and data sources only: its own rules aren't run or shown.

Findings name connections, gateways, capacities, pipelines, apps and workspaces (hidden when a person is inside the
name), and count people and groups: never a person's name, address or ID, a capacity admin, an app publisher, a
connection path or a credential. Nothing here reaches AI or the ledger (decision N11), and nothing imports the network
client, the AI gateway or Streamlit.
"""

from __future__ import annotations

import datetime as dt
import fnmatch
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from . import rules
from . import scan_changed
from . import scan_store
from . import source_key
from . import tenant_capture
from .project import Project
from .rules import Result
from .service_scan import IdentityPatterns
from .tenant_rules import Row, TenantBook, TenantInput, capture_gate

NAMES = "service.connections.names"
GATEWAY_SETUP = "service.gateway.setup"
CAPACITY_STATE = "service.capacity.state"
CAPACITY_ADMINS = "service.capacity.admins"
PIPELINE_USERS = "service.pipeline.users"
PIPELINE_STAGES = "service.pipeline.stages"
APP_USERS = "service.app.users"
SECURITY_GROUPS = "service.security_groups"
CAPTURE_RULES = (NAMES, GATEWAY_SETUP, CAPACITY_STATE, CAPACITY_ADMINS, PIPELINE_USERS, PIPELINE_STAGES, APP_USERS,
                 SECURITY_GROUPS)
PART_OF = {NAMES: "connections", GATEWAY_SETUP: "gateways", CAPACITY_STATE: "capacities",
           CAPACITY_ADMINS: "capacities", PIPELINE_USERS: "pipelines", PIPELINE_STAGES: "pipelines",
           APP_USERS: "app_users"}
UNDER = {"connections": "(connections)", "gateways": "(gateways)", "capacities": "(capacities)",
         "pipelines": "(pipelines)", "app_users": "(apps)"}
KIND = {"connections": "connection", "gateways": "gateway", "capacities": "capacity", "pipelines": "pipeline",
        "app_users": "app"}
SECURITY_GROUPS_REASON = ("needs directory access (Microsoft Graph with admin consent, which Countersign doesn't use): "
                          "reserved, not built")
NAME_HIDDEN = "(name not shown: a person is inside it)"
NO_NAME = "(no name)"
PERSONAL_GATEWAY = "(personal gateway)"
MAX_NAME = 120
ACTIVE = "active"
FAILING_STATES = ("suspended", "deleted", "provisionfailed", "invalid")
PERSONAL_GATEWAY_TYPE = "onpremisespersonal"
CLUSTER_TYPE = "onpremises"
VIRTUAL_TYPES = ("virtualnetwork", "streamingvirtualnetwork")
WORD = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")


@dataclass(frozen=True)
class CaptureBook:
    """service_rules.connections.names, capacities, pipelines, apps and gateways (already checked by settings.py)."""
    name_patterns: tuple[tuple[str, tuple[str, ...]], ...] = ()   # (environment, patterns as written), in map order
    no_pattern: str = "fail"
    min_capacity_admins: int = 2
    pipeline_users_must_be_groups: bool = True
    app_users_must_be_groups: bool = True
    allow_personal_gateways: bool = False
    min_gateway_members: int = 2


def book_from(block: Mapping) -> CaptureBook:
    names = block["connections"]["names"]
    return CaptureBook(
        name_patterns=tuple((str(env).lower(), tuple(str(p).strip() for p in patterns))
                            for env, patterns in (names["patterns"] or {}).items()),
        no_pattern=names["no_pattern"],
        min_capacity_admins=int(block["capacities"]["admins"]["min_admins"]),
        pipeline_users_must_be_groups=bool(block["pipelines"]["users"]["users_must_be_groups"]),
        app_users_must_be_groups=bool(block["apps"]["users"]["users_must_be_groups"]),
        allow_personal_gateways=bool(block["gateways"]["setup"]["allow_personal"]),
        min_gateway_members=int(block["gateways"]["setup"]["min_members"]),
    )


# ---------------------------------------------------------------- the scan of the same tenant (workspaces only)

@dataclass
class ScanView:
    """What the stage and app rules and the two count lines read from a scan of the capture's tenant."""
    run_id: str | None = None
    taken: str | None = None
    complete: bool = False
    workspaces: dict[str, dict] = field(default_factory=dict)     # workspace ID, lowercased -> workspace
    stale: dict[str, str] = field(default_factory=dict)           # workspace ID, lowercased -> why it is stale
    sources: list[dict] = field(default_factory=list)             # datasourceInstances
    problem: str | None = None                                    # why there is no scan to look in


def _id(value: Any) -> str:
    return str(value or "").strip().lower()


def view_of(saved: dict | None, problem: str | None = None) -> ScanView:
    if saved is None:
        return ScanView(problem=problem or "no saved scan of this tenant to look workspaces up in")
    result = saved.get("result") or {}
    workspaces = {_id(w.get("id")): w for w in result.get("workspaces") or [] if isinstance(w, dict)}
    stale = {}
    for wid, fresh in scan_changed.freshness_of(saved).items():
        if fresh.get("stale"):
            stale[_id(wid)] = (f"stale since {fresh.get('scanned_at') or 'an unknown time'} (its rescan failed; an older "
                               "copy is kept)")
    return ScanView(saved.get("run_id"), saved.get("server_started_at") or saved.get("started_at"),
                    saved.get("complete") is True, workspaces, stale,
                    [i for i in result.get("datasourceInstances") or [] if isinstance(i, dict)])


def _time(value: Any) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def scan_for(saved: dict | None, capture: dict | None) -> ScanView:
    """With plain --rules: the scan being judged, used only when it is of the capture's tenant."""
    if capture is None:
        return view_of(None, "no tenant capture")
    if saved is None:
        return view_of(None, "no saved scan to look workspaces up in")
    if not saved.get("tenant_key") or saved.get("tenant_key") != capture.get("tenant_key"):
        return view_of(None, f"the scan ({saved.get('run_id')}) is of another tenant than the capture")
    return view_of(saved)


def scan_near(project: Project, capture: dict | None, hours: int) -> ScanView:
    """With --rules --tenant-run: the saved scan of the capture's adapter and tenant taken nearest the capture, within
    `hours` (service_scan.full_scan_every_hours) either side. Only scans of the same tenant_key are ever used."""
    if capture is None:
        return view_of(None, "no tenant capture")
    taken = _time(capture.get("server_started_at") or capture.get("started_at"))
    if taken is None:
        return view_of(None, "the capture doesn't say when it was taken")
    near = []
    for run_id in scan_store.runs(project):
        m = scan_store.RUN_ID.fullmatch(run_id)
        if not m or m.group("adapter") != capture.get("adapter"):
            continue
        at = dt.datetime.strptime(m.group("at"), "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc)
        gap = abs(at - taken)
        if gap <= dt.timedelta(hours=hours):
            near.append((gap, run_id))
    for _gap, run_id in sorted(near):
        try:
            saved = scan_store.load(project, run_id)
        except scan_store.ScanStoreError:
            continue
        if saved.get("tenant_key") and saved.get("tenant_key") == capture.get("tenant_key"):
            return view_of(saved)
    return view_of(None, f"no saved scan of this tenant within {hours} hours of the capture "
                         "(service_scan.full_scan_every_hours)")


# ---------------------------------------------------------------- what is shown

def shown_name(value: Any, patterns: IdentityPatterns | None) -> str:
    if not isinstance(value, str) or not value.strip():
        return NO_NAME
    if patterns is not None and patterns.found_in(value):
        return NAME_HIDDEN
    line = re.sub(r"\s+", " ", value).strip()
    return line if len(line) <= MAX_NAME else line[:MAX_NAME - 3] + "..."


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def _word(value: Any) -> str:
    return value if isinstance(value, str) and WORD.fullmatch(value) else "(not shown)"


KIND_ORDER = ("guest", "individual", "app", "group")
KIND_WORDS = {"guest": ("guest", "guests"), "individual": ("individual", "individuals"), "app": ("app", "apps"),
              "group": ("group", "groups")}


def principal_kind(user: Mapping) -> str:
    """guest, individual, app or group. Like service_rules.principal_kind (an unknown type counts as an individual, so
    it fails closed), and a user whose identifier is an external (#EXT#) account is a guest."""
    p = str(user.get("principalType") or "").strip().lower()
    if p == "group":
        return "group"
    if p == "app":
        return "app"
    if (str(user.get("userType") or "").strip().lower() == "guest"
            or "#ext#" in str(user.get("identifier") or "").lower()):
        return "guest"
    return "individual"


def _who(found: dict[str, int], noun: str) -> str:
    """"1 individual user", "2 guest users", "1 guest and 1 individual among its users"."""
    kinds = [k for k in KIND_ORDER if found.get(k)]
    words = [f"{found[k]} {KIND_WORDS[k][0 if found[k] == 1 else 1]}" for k in kinds]
    if len(words) == 1:
        n = found[kinds[0]]
        return f"{n} {KIND_WORDS[kinds[0]][0]} {noun if n == 1 else noun + 's'}"
    return ", ".join(words[:-1]) + " and " + words[-1] + f" among its {noun}s"


def _users_outcome(users: list, must_be_groups: bool, noun: str, why: str) -> tuple[list[str], list[str]]:
    """(problems, codes) for a list of pipeline or app users. Guests always fail; individuals and apps fail when users
    must be groups."""
    found: dict[str, int] = {}
    for u in users:
        if isinstance(u, dict):
            kind = principal_kind(u)
            found[kind] = found.get(kind, 0) + 1
    flagged = {k: n for k, n in found.items() if k == "guest" or (must_be_groups and k in ("individual", "app"))}
    if not flagged:
        return [], []
    return ([f"{_who(flagged, noun)} ({why})"], [f"{k}_user" for k in KIND_ORDER if k in flagged])


# ---------------------------------------------------------------- the checks, one subject each

Judged = tuple[Result | None, list[str], list[str], list[str]]


def _outcome(problems: list[str], skipped: list[str]) -> Result:
    parts = ([rules.failed(*problems)] if problems else []) + ([rules.not_checked(*skipped)] if skipped else [])
    return rules.combine(parts) if parts else rules.passed()


def judge_name(conn: Mapping, book: CaptureBook, patterns: IdentityPatterns,
               env_of: Callable[[source_key.SourceRef], str | None]) -> Judged:
    details = conn.get("connectionDetails") if isinstance(conn.get("connectionDetails"), dict) else {}
    ref = source_key.source_of_connection(details.get("type"), details.get("path"), patterns)
    name = str(conn.get("displayName") or "").strip().lower()
    said = next((env for env, pats in book.name_patterns
                 if any(fnmatch.fnmatchcase(name, p.lower()) for p in pats)), None)
    problems, skipped, codes, notes, note_codes = [], [], [], [], []
    env = None
    if ref.personal:
        problems.append(f"points at personal storage: {ref.shown}")
        codes.append("personal_storage")
    else:
        env = env_of(ref)
        if env is None:
            skipped.append(f"can't tell which environment it points at: {ref.shown} matches no environment in "
                           "service_rules.connections.environments")
            codes.append("environment_unknown")
    if said is None:
        expected = [p for e, pats in book.name_patterns if env is None or e == env for p in pats]
        what = (f"the name matches no naming pattern (expected one of {', '.join(expected)})" if expected
                else f"the name matches no naming pattern, and no pattern is set for {env}")
        if book.no_pattern == "fail":
            problems.append(what)
            codes.append("no_pattern")
        else:
            notes.append(what)
            note_codes.append("no_pattern")
    elif env is not None and said != env:
        problems.append(f"the name says {said}, but it points at {env} ({ref.shown})")
        codes.append("wrong_environment")
    return _outcome(problems, skipped), codes, notes, note_codes


def judge_gateway(g: Mapping, book: CaptureBook) -> Judged:
    kind = str(g.get("type") or "").strip().lower()
    if kind == PERSONAL_GATEWAY_TYPE:
        if book.allow_personal_gateways:
            return rules.passed(), [], [], []
        return rules.failed("personal gateways aren't allowed (service_rules.gateways.setup.allow_personal is "
                            "false)"), ["personal_gateway"], [], []
    if kind in VIRTUAL_TYPES:
        return rules.passed(), [], [], []
    if kind != CLUSTER_TYPE:
        return rules.not_checked(f"gateway type {_word(g.get('type'))} isn't one Countersign judges"), \
            ["unknown_type"], [], []
    members = g.get("numberOfMemberGateways")
    if isinstance(members, bool) or not isinstance(members, int):
        return rules.not_checked("Microsoft didn't say how many member gateways it has"), ["members_unknown"], [], []
    if members < book.min_gateway_members:
        return rules.failed(f"{_plural(members, 'member gateway')} in the cluster (at least "
                            f"{book.min_gateway_members})"), ["few_members"], [], []
    return rules.passed(), [], [], []


def judge_capacity_state(c: Mapping, _book: CaptureBook) -> Judged:
    state = str(c.get("state") or "").strip()
    if state.lower() == ACTIVE:
        return rules.passed(), [], [], []
    if state.lower() in FAILING_STATES:
        return rules.failed(f"state {state}"), ["state_" + state.lower()], [], []
    return rules.not_checked(f"state {_word(c.get('state'))} isn't one Countersign judges"), ["state_not_judged"], [], []


def judge_capacity_admins(c: Mapping, book: CaptureBook) -> Judged:
    admins = c.get("admins")
    if not isinstance(admins, list):
        return rules.not_checked("Microsoft didn't list its admins"), ["admins_unknown"], [], []
    n = sum(1 for a in admins if isinstance(a, str) and a.strip())
    if n == 0:
        # Every capacity has at least one admin, so an empty list means Microsoft didn't report them, not that there
        # are none (the owner's trial capacity, 2026-12-13).
        return rules.not_checked("Microsoft listed no admins for this capacity (trial capacities may not report "
                                 "them)"), ["admins_not_listed"], [], []
    if n < book.min_capacity_admins:
        return rules.failed(f"{_plural(n, 'admin')} listed (at least {book.min_capacity_admins})"), \
            ["few_admins"], [], []
    return rules.passed(), [], [], []


def judge_pipeline_users(p: Mapping, book: CaptureBook) -> Judged:
    users = p.get("users")
    if not isinstance(users, list):
        return rules.not_checked("Microsoft didn't list its users"), ["users_unknown"], [], []
    if not users:
        return rules.failed("no users (an orphaned pipeline: nobody can manage it)"), ["orphaned"], [], []
    problems, codes = _users_outcome(users, book.pipeline_users_must_be_groups, "user",
                                     "pipeline users must be groups" if book.pipeline_users_must_be_groups
                                     else "guests are always flagged")
    return _outcome(problems, []), codes, [], []


def _workspace_skip(workspace_id: Any, view: ScanView, what: str) -> tuple[str, str] | None:
    """(why, code) when a workspace can't be looked up in the scan of this tenant, else None."""
    if view.problem:
        return f"can't look {what} up: {view.problem}", "no_scan"
    wid = _id(workspace_id)
    if wid not in view.workspaces:
        return f"{what} isn't in the scan of this tenant ({view.run_id})", "workspace_not_in_scan"
    if wid in view.stale:
        return f"{what} is {view.stale[wid]}", "workspace_stale"
    return None


def judge_pipeline_stages(p: Mapping, view: ScanView) -> Judged:
    stages = p.get("stages")
    if not isinstance(stages, list):
        return rules.not_checked("Microsoft didn't list its stages"), ["stages_unknown"], [], []
    assigned = [s for s in stages if isinstance(s, dict) and _id(s.get("workspaceId"))]
    unassigned = len(stages) - len(assigned)
    notes = [f"{_plural(unassigned, 'stage')} with no workspace assigned"] if unassigned else []
    note_codes = ["unassigned_stage"] if unassigned else []
    if not assigned:
        return None, [], notes, note_codes
    skipped, codes = [], []
    for s in assigned:
        order = s.get("order")
        label = str(order) if isinstance(order, int) and not isinstance(order, bool) else "?"
        skip = _workspace_skip(s.get("workspaceId"), view, f"the workspace of stage {label}")
        if skip:
            skipped.append(skip[0])
            codes.append(skip[1])
    return _outcome([], skipped), list(dict.fromkeys(codes)), notes, note_codes


def judge_app_users(app: Mapping, users: list | None, book: CaptureBook, view: ScanView) -> Judged:
    if users is None:
        return rules.not_checked("users weren't read for this app (tenant_capture.max_app_user_calls)"), \
            ["users_not_read"], [], []
    if not users:
        return None, [], [], []
    problems, codes = _users_outcome(users, book.app_users_must_be_groups, "user",
                                     "app users must be groups" if book.app_users_must_be_groups
                                     else "guests are always flagged")
    skipped = []
    skip = _workspace_skip(app.get("workspaceId"), view, "its workspace")
    if skip:
        skipped.append(skip[0])
        codes.append(skip[1])
    return _outcome(problems, skipped), codes, [], []


# ---------------------------------------------------------------- running them

@dataclass
class CaptureReport:
    rows: list[Row] = field(default_factory=list)
    scan: ScanView = field(default_factory=ScanView)
    unseen_sources: int | None = None          # data sources in the scan using a gateway or connection not shared
    unseen_why: str | None = None
    off_list_capacity: int | None = None        # workspaces in the scan on a capacity the capacity list doesn't show
    off_list_why: str | None = None


def _safely(rule_id: str, judge, *args) -> Judged:
    try:
        return judge(*args)
    except Exception:  # noqa: BLE001 - a broken check must never pass, and its message could quote a value
        return rules.failed(f"{rule_id} could not run (an error in the check; run the tests)"), ["check_error"], [], []


def _part_partial(capture: Mapping, part: str) -> str | None:
    info = (capture.get("parts") or {}).get(part) or {}
    if info.get("state") == tenant_capture.PARTIAL:
        return f"the tenant capture's {tenant_capture.LABELS.get(part, part)} part is partial: " \
               f"{info.get('reason') or 'no reason recorded'}"
    return None


def evaluate(inp: TenantInput, book: CaptureBook, tenant_book: TenantBook, now: dt.datetime,
             enabled: Mapping[str, bool], patterns: IdentityPatterns,
             env_of: Callable[[source_key.SourceRef], str | None], view: ScanView,
             switches: Mapping[str, str] | None = None) -> CaptureReport:
    """Every capture rule on one capture. Reads no file. A rule that can't judge anything gives one tenant row, not
    checked with its reason; every subject it can judge gives its own row; a rule with no subject gives none."""
    report = CaptureReport(scan=view)
    switches = switches or {}
    capture = inp.capture or {}
    data = capture.get("data") or {}

    def tenant_row(rule_id: str, result: Result | None, codes: tuple[str, ...], where: str = "data") -> None:
        report.rows.append(Row(rule_id, "tenant", None, result, codes, where=where))

    def item_rows(rule_id: str, part: str, items: list, name_of, judge) -> None:
        for i, item in enumerate(items):
            item = item if isinstance(item, dict) else {}
            result, codes, notes, note_codes = _safely(rule_id, judge, item)
            report.rows.append(Row(rule_id, KIND[part], name_of(item), result, tuple(dict.fromkeys(codes)),
                                   tuple(notes), tuple(note_codes), f"data.{part}[{i}]", UNDER[part]))

    for rule_id in CAPTURE_RULES:
        if rule_id == SECURITY_GROUPS:
            tenant_row(rule_id, rules.not_checked(SECURITY_GROUPS_REASON), ("not_built",))
            continue
        part = PART_OF[rule_id]
        where = f"data.{part}"
        if not enabled.get(rule_id, True):
            tenant_row(rule_id, rules.not_checked(f"switched off in the rulebook ({switches.get(rule_id, rule_id)} "
                                                  "is false)"), ("switched_off",), where)
            continue
        if rule_id == NAMES and not book.name_patterns:
            continue                                     # nothing to check: rule_line says why
        gate = capture_gate(inp, tenant_book, now, part)
        if gate is None and rule_id == APP_USERS:
            gate = capture_gate(inp, tenant_book, now, "apps")
        if gate:
            tenant_row(rule_id, rules.not_checked(gate[0]), (gate[1],), where)
            continue
        partial = _part_partial(capture, "apps" if rule_id == APP_USERS else part) or (
            _part_partial(capture, part) if rule_id == APP_USERS else None)
        if rule_id == NAMES:
            items = data["connections"]
            if not items and not partial:
                tenant_row(rule_id, rules.not_checked("no connections are shared with the scanner, so none could be "
                                                      "judged"), ("none_shared",), where)
                continue
            item_rows(rule_id, part, items, lambda c: shown_name(c.get("displayName"), patterns),
                      lambda c: judge_name(c, book, patterns, env_of))
        elif rule_id == GATEWAY_SETUP:
            items = data["gateways"]
            if not items and not partial:
                tenant_row(rule_id, rules.not_checked("no gateways are shared with the scanner, so none could be "
                                                      "judged"), ("none_shared",), where)
                continue
            item_rows(rule_id, part, items, lambda g: (
                PERSONAL_GATEWAY if str(g.get("type") or "").lower() == PERSONAL_GATEWAY_TYPE and not g.get("displayName")
                else shown_name(g.get("displayName"), patterns)), lambda g: judge_gateway(g, book))
        elif rule_id in (CAPACITY_STATE, CAPACITY_ADMINS):
            judge = judge_capacity_state if rule_id == CAPACITY_STATE else judge_capacity_admins
            item_rows(rule_id, part, data["capacities"], lambda c: shown_name(c.get("displayName"), patterns),
                      lambda c, j=judge: j(c, book))
        elif rule_id == PIPELINE_USERS:
            item_rows(rule_id, part, data["pipelines"], lambda p: shown_name(p.get("displayName"), patterns),
                      lambda p: judge_pipeline_users(p, book))
        elif rule_id == PIPELINE_STAGES:
            item_rows(rule_id, part, data["pipelines"], lambda p: shown_name(p.get("displayName"), patterns),
                      lambda p: judge_pipeline_stages(p, view))
        elif rule_id == APP_USERS:
            by_app = data["app_users"]
            item_rows(rule_id, part, data["apps"], lambda a: shown_name(a.get("name"), patterns),
                      lambda a: judge_app_users(a, by_app.get(str(a.get("id"))), book, view))
        if partial:
            tenant_row(rule_id, rules.not_checked(f"{partial}, so some weren't judged"), ("part_partial",), where)
    _count_lines(report, inp, view)
    return report


def _count_lines(report: CaptureReport, inp: TenantInput, view: ScanView) -> None:
    """Two counts, never rules: data sources in the scan whose gateway or connection the scanner can't see, and
    workspaces on a capacity the capacity list doesn't show."""
    capture = inp.capture
    parts = (capture or {}).get("parts") or {}
    data = (capture or {}).get("data") or {}

    def why_not(needed: tuple[str, ...]) -> str | None:
        if capture is None:
            return "no tenant capture"
        for part in needed:
            if (parts.get(part) or {}).get("state") != tenant_capture.PRESENT:
                return f"the capture's {tenant_capture.LABELS[part]} part isn't complete"
        if view.problem:
            return view.problem
        if not view.complete:
            return f"the scan ({view.run_id}) is incomplete"
        return None

    report.unseen_why = why_not(("connections", "gateways"))
    if report.unseen_why is None:
        connections = {_id(c.get("id")) for c in data.get("connections") or [] if isinstance(c, dict)}
        gateways = {_id(g.get("id")) for g in data.get("gateways") or [] if isinstance(g, dict)}
        report.unseen_sources = sum(1 for s in view.sources if _id(s.get("gatewayId"))
                                    and _id(s.get("datasourceId")) not in connections
                                    and _id(s.get("gatewayId")) not in gateways)
    report.off_list_why = why_not(("capacities",))
    if report.off_list_why is None:
        listed = {_id(c.get("id")) for c in data.get("capacities") or [] if isinstance(c, dict)}
        report.off_list_capacity = sum(1 for w in view.workspaces.values()
                                       if _id(w.get("capacityId")) and _id(w.get("capacityId")) not in listed)


def count_lines(report: CaptureReport) -> list[str]:
    """What --rules prints after the roll-up: the scan used for workspaces, and the two counts."""
    v = report.scan
    lines = [f"Workspaces looked up in scan {v.run_id} (same tenant, taken {v.taken}; IDs, names and data sources only)"
             if not v.problem else f"Workspaces looked up in: no scan ({v.problem})"]
    lines.append("Data sources in the scan that use a gateway or connection the scanner can't see: "
                 + (str(report.unseen_sources) if report.unseen_why is None else f"not worked out ({report.unseen_why})"))
    lines.append("Workspaces in the scan on a capacity the capacity list doesn't show: "
                 + (str(report.off_list_capacity) if report.off_list_why is None
                    else f"not worked out ({report.off_list_why})"))
    return lines
